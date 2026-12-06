"""Ficha diagnóstica de respaldo: sólo lectura, sin crear vínculos ni aprobaciones."""
from calendar import monthrange
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import Case, CharField, IntegerField, Q, Value, When
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, Replace

from eges_import.models import EgesRow, NettermFila
from eges_import.services_conciliacion import _datos_eges, _datos_netterm, _dni, _paciente_clave
from eges_import.services_evidencia_presentacion import detalle_eges, detalle_netterm
from .services_respaldo_fuentes import _compatible, _medico_coincide

LIMITE_CANDIDATOS = 40


def _criterio_paciente(documento, nombre_campo, documento_campo, registro):
    # Normalizar separadores y padding sin convertir a entero ni perder documentos largos.
    expresion = Cast(documento_campo, CharField())
    for caracter in ('.', ' ', '-', '\t'):
        expresion = Replace(
            expresion,
            Value(caracter),
            Value(''),
            output_field=CharField(),
        )
    criterio = Q(pk__in=[])
    if documento:
        criterio |= Q(documento_busqueda__regex=r'^0*' + documento + r'$')
    # Alternativa por nombre sólo para inspección; jamás acredita identidad.
    apellido = registro.apellido_paciente.split()[0] if registro.apellido_paciente else ''
    nombre = registro.nombre_paciente.split()[0] if registro.nombre_paciente else ''
    if len(apellido) >= 3 and len(nombre) >= 3:
        criterio |= (Q(**{nombre_campo + '__icontains': apellido})
                     & Q(**{nombre_campo + '__icontains': nombre}))
    return expresion, criterio


def _presencia(snapshot):
    incluidas = {'EGES': set(), 'NETTERM': set()}
    for practica in snapshot.get('practicas', []):
        fila = practica.get('fila', {})
        fuente = 'EGES' if 'fecha_turno' in fila else 'NETTERM'
        if fila.get('id') is not None:
            incluidas[fuente].add(fila['id'])
        nt = practica.get('netterm') or (fila if fuente == 'NETTERM' else {})
        if nt.get('id') is not None:
            incluidas['NETTERM'].add(nt['id'])
        incluidas['NETTERM'].update(nt.get('observaciones_ids', []))
    excluidas = snapshot.get('exclusiones_revision', {})
    return incluidas, {'EGES': set(excluidas.get('eges', [])),
                      'NETTERM': set(excluidas.get('netterm', []))}


def construir_revision_respaldo(*, relacion, produccion=None, eges_ids=(), netterm_ids=()):
    registro = relacion.registro
    sesion = registro.sesion_contable
    desde = date(sesion.año, sesion.mes, 1) - timedelta(days=7)
    hasta = date(sesion.año, sesion.mes, monthrange(sesion.año, sesion.mes)[1]) + timedelta(days=7)
    if produccion:
        eges_ids, netterm_ids = produccion.lotes_eges_ids, produccion.lotes_netterm_ids
    seleccion = {'EGES': set(eges_ids), 'NETTERM': set(netterm_ids)}
    incluidas, excluidas = _presencia(produccion.resultado_json if produccion else {})
    documento = _dni(registro.dni_paciente)
    exp, criterio = _criterio_paciente(documento, 'apellido_nombre', 'dni_paciente', registro)
    eg = EgesRow.objects.annotate(documento_busqueda=exp).filter(criterio, fecha_turno__range=(desde, hasta))
    exp, criterio = _criterio_paciente(documento, 'normalizados_json__paciente',
                                     KeyTextTransform('documento', 'normalizados_json'), registro)
    nt = NettermFila.objects.annotate(documento_busqueda=exp).filter(criterio).filter(
        Q(fecha_realizacion__range=(desde, hasta)) | Q(fecha_pedido__range=(desde, hasta))
        | Q(fecha_informe__range=(desde, hasta)))
    resultados = []
    for fuente, consulta, campo_lote, campo_fecha in (
            ('EGES', eg, 'batch_id', 'fecha_turno'), ('NETTERM', nt, 'lote_id', 'fecha_realizacion')):
        consulta = consulta.select_related('batch' if fuente == 'EGES' else 'lote').annotate(
            prioridad=Case(When(**{campo_lote + '__in': seleccion[fuente]}, then=Value(0)),
                           default=Value(1), output_field=IntegerField())
        ).order_by('prioridad', campo_fecha, 'pk')
        filas = list(consulta[:LIMITE_CANDIDATOS + 1])
        candidatos = []
        for fila in filas[:LIMITE_CANDIDATOS]:
            es_eges = fuente == 'EGES'
            datos = _datos_eges(fila) if es_eges else _datos_netterm([fila])
            if datos['modalidad'] in {'ECO_GENERAL', 'DOP', 'ECOCAR'}:
                datos['modalidad'] = 'ECO'
            nombres = (fila.medico_informante, fila.medico_actuante) if es_eges else (
                fila.normalizados_json.get('informante'), fila.normalizados_json.get('tecnico'))
            fecha = fila.fecha_turno if es_eges else fila.fecha_realizacion
            detalle = detalle_eges(dict(fecha_turno=fila.fecha_turno, hora_turno=fila.hora_turno,
                medico_informante=fila.medico_informante, tipo_atencion=fila.tipo_atencion,
                servicio=fila.servicio, estado_turno=fila.estado_turno)) if es_eges else detalle_netterm({
                    **fila.normalizados_json, 'fecha_pedido': fila.fecha_pedido,
                    'fecha_realizacion': fila.fecha_realizacion, 'fecha_informe': fila.fecha_informe,
                    'estado_informe': fila.estado_informe})
            lote_id = getattr(fila, campo_lote)
            en_seleccion = lote_id in seleccion[fuente]
            if not en_seleccion:
                pertenencia = 'Fuera de los lotes seleccionados'
            elif not produccion:
                pertenencia = 'En lotes seleccionados; sin producción confirmada seleccionada'
            elif fila.pk in excluidas[fuente]:
                pertenencia = 'Excluida explícitamente en la consolidación'
            elif fila.pk in incluidas[fuente]:
                pertenencia = 'Incluida como práctica o respaldo en la consolidación'
            else:
                pertenencia = 'No figura como práctica/respaldo en la consolidación; revisar pendiente, agrupación o exclusión'
            diferencias = []
            coincide_documento = bool(_paciente_clave(registro.dni_paciente)
                                       and _paciente_clave(registro.dni_paciente) == datos['paciente_clave'])
            if not coincide_documento:
                diferencias.append('Identidad no acreditada por DNI; el parecido del nombre no confirma que sea la misma persona.')
            if not _compatible(relacion, datos):
                diferencias.append('Práctica, código o modalidad no coinciden con lo declarado.')
            if fecha != registro.fecha_del_informe:
                diferencias.append('Fecha de turno distinta de la fecha declarada.' if es_eges
                                    else 'Fecha de realización ausente o distinta de la declarada.')
            if not _medico_coincide(registro.medico, nombres):
                diferencias.append('Profesional no coincide en las columnas admitidas de esta fuente.')
            if es_eges:
                if fila.es_insumo:
                    diferencias.append('Fila clasificada como material/insumo, no como práctica.')
                if str(fila.estado_turno or '').strip().casefold() != 'informado':
                    diferencias.append('El estado de EGES no acredita informe finalizado.')
                try:
                    if not fila.cantidad.is_finite() or fila.cantidad <= 0:
                        diferencias.append('Cantidad de origen cero o inválida: no acredita una práctica.')
                    elif fila.cantidad != Decimal(str(relacion.cantidad)):
                        diferencias.append('Cantidad de origen distinta de la declarada; revisar sin aprobar cantidad económica.')
                except (AttributeError, InvalidOperation, ValueError):
                    diferencias.append('Cantidad de origen no disponible.')
            elif fila.anulado or fila.estado_informe != 'DEFINITIVO':
                diferencias.append('Netterm está anulado o no tiene informe definitivo.')
            if not es_eges and fila.normalizados_json.get('estado_realizacion') == 'PENDIENTE':
                diferencias.append('La realización figura pendiente en Netterm.')
            candidatos.append(dict(fuente=fuente, fila_id=fila.pk, lote_id=lote_id,
                archivo=(fila.batch if es_eges else fila.lote).archivo_nombre,
                paciente=fila.apellido_nombre if es_eges else fila.normalizados_json.get('paciente'),
                documento=fila.dni_paciente if es_eges else fila.normalizados_json.get('documento'),
                practica=datos['practica'], codigo=datos['codigo'],
                cantidad=fila.cantidad if es_eges else None,
                pedido='' if es_eges else fila.normalizados_json.get('pedido'),
                informante=nombres[0], otro_profesional=nombres[1], detalle=detalle,
                pertenencia=pertenencia, en_seleccion=en_seleccion,
                diferencias=diferencias, coincide_documento=coincide_documento,
                observacion='' if es_eges else fila.get_clase_observacion_display()))
        resultados.append(dict(fuente=fuente, candidatos=candidatos, truncado=len(filas) > LIMITE_CANDIDATOS))
    return dict(
        relacion=relacion,
        practica=relacion.estudio.nombre,
        cantidad_declarada=relacion.cantidad,
        grupos=resultados,
        desde=desde,
        hasta=hasta,
        limite=LIMITE_CANDIDATOS,
    )


def construir_revision_respaldo_registro(*, registro, produccion=None, eges_ids=(), netterm_ids=()):
    relaciones = list(registro.registroestudio_set.select_related('estudio').order_by('pk'))
    practicas = [
        construir_revision_respaldo(
            relacion=relacion,
            produccion=produccion,
            eges_ids=eges_ids,
            netterm_ids=netterm_ids,
        )
        for relacion in relaciones
    ]
    total_candidatos = sum(
        len(grupo['candidatos'])
        for practica in practicas
        for grupo in practica['grupos']
    )
    return {
        'registro': registro,
        'practicas': practicas,
        'total_candidatos': total_candidatos,
        'desde': practicas[0]['desde'] if practicas else None,
        'hasta': practicas[0]['hasta'] if practicas else None,
        'limite': LIMITE_CANDIDATOS,
        'produccion': produccion,
    }
