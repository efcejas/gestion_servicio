"""Ficha diagnóstica de respaldo: sólo lectura, sin crear vínculos ni aprobaciones."""
from calendar import monthrange
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

from django.core.exceptions import ObjectDoesNotExist, ValidationError
from django.db import transaction
from django.db.models import Case, CharField, IntegerField, Q, Value, When
from django.db.models.fields.json import KeyTextTransform
from django.db.models.functions import Cast, Replace
from django.utils import timezone

from eges_import.models import EgesRow, NettermFila, ProduccionValidada
from eges_import.services_conciliacion import _datos_eges, _datos_netterm, _dni, _paciente_clave
from eges_import.services_evidencia_presentacion import detalle_eges, detalle_netterm
from .models import (
    AnulacionRegistroEstudio,
    Estudios,
    RegistroEstudio,
    RegistroEstudiosPorMedico,
    ResolucionRespaldoRegistro,
    SesionContable,
)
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
    desde = date(sesion.año, sesion.mes, 1)
    hasta = date(sesion.año, sesion.mes, monthrange(sesion.año, sesion.mes)[1])
    if relacion.anulado:
        return dict(
            relacion=relacion,
            practica=relacion.estudio.nombre,
            cantidad_declarada=relacion.cantidad,
            grupos=[
                {'fuente': 'EGES', 'candidatos': [], 'candidatos_principales': [],
                 'candidatos_por_nombre': [], 'truncado': False},
                {'fuente': 'NETTERM', 'candidatos': [], 'candidatos_principales': [],
                 'candidatos_por_nombre': [], 'truncado': False},
            ],
            desde=desde,
            hasta=hasta,
            limite=LIMITE_CANDIDATOS,
        )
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
            diferencias_elegibles = [
                'Fecha de turno distinta de la fecha declarada.',
                'Práctica, código o modalidad no coinciden con lo declarado.',
            ]
            puede_resolver = (
                es_eges and produccion
                and fila.pk in incluidas['EGES']
                and fila.pk not in excluidas['EGES']
                and coincide_documento
                and _medico_coincide(registro.medico, nombres)
                and not fila.es_insumo
                and str(fila.estado_turno or '').strip().casefold() == 'informado'
                and all(diferencia in diferencias_elegibles for diferencia in diferencias)
            )
            try:
                cantidad_valida = fila.cantidad.is_finite() and fila.cantidad > 0 and (
                    fila.cantidad == Decimal(str(relacion.cantidad))
                )
            except (AttributeError, InvalidOperation, ValueError):
                cantidad_valida = False
            puede_resolver = bool(puede_resolver and cantidad_valida)
            puede_confirmar_autoria_jefatura = bool(
                es_eges
                and produccion
                and fila.pk in incluidas['EGES']
                and fila.pk not in excluidas['EGES']
                and coincide_documento
                and cantidad_valida
                and not fila.es_insumo
                and str(fila.estado_turno or '').strip().casefold() == 'informado'
                and diferencias == [
                    'Profesional no coincide en las columnas admitidas de esta fuente.'
                ]
            )
            puede_confirmar_netterm_jefatura = bool(
                not es_eges
                and produccion
                and fila.pk in incluidas['NETTERM']
                and fila.pk not in excluidas['NETTERM']
                and coincide_documento
                and not fila.anulado
                and fila.estado_informe == 'DEFINITIVO'
                and fila.normalizados_json.get('estado_realizacion') != 'PENDIENTE'
                and relacion.cantidad == 1
                and diferencias in (
                    ['Profesional no coincide en las columnas admitidas de esta fuente.'],
                    [],
                )
            )
            confianza = 'MANUAL'
            if puede_resolver:
                confianza = 'CORRECCION_SEGURA' if diferencias else 'AUTOMATICO'
            candidatos.append(dict(fuente=fuente, fila_id=fila.pk, lote_id=lote_id,
                archivo=(fila.batch if es_eges else fila.lote).archivo_nombre,
                paciente=fila.apellido_nombre if es_eges else fila.normalizados_json.get('paciente'),
                documento=fila.dni_paciente if es_eges else fila.normalizados_json.get('documento'),
                practica=datos['practica'], codigo=datos['codigo'], modalidad=datos['modalidad'],
                cantidad=fila.cantidad if es_eges else None,
                pedido='' if es_eges else fila.normalizados_json.get('pedido'),
                informante=nombres[0], otro_profesional=nombres[1], detalle=detalle,
                pertenencia=pertenencia, en_seleccion=en_seleccion,
                diferencias=diferencias, coincide_documento=coincide_documento,
                puede_resolver_jefatura=puede_resolver,
                puede_confirmar_autoria_jefatura=puede_confirmar_autoria_jefatura,
                puede_confirmar_netterm_jefatura=puede_confirmar_netterm_jefatura,
                requiere_correccion=bool(diferencias),
                confianza=confianza,
                observacion='' if es_eges else fila.get_clase_observacion_display()))
        candidatos.sort(key=lambda candidato: (
            not candidato['coincide_documento'],
            candidato['detalle'].get(
                'fecha_turno' if fuente == 'EGES' else 'fecha_realizacion'
            ) != registro.fecha_del_informe,
            len(candidato['diferencias']),
        ))
        relevantes = [candidato for candidato in candidatos if candidato['coincide_documento']]
        resultados.append(dict(
            fuente=fuente,
            candidatos=candidatos,
            candidatos_principales=relevantes or candidatos,
            candidatos_por_nombre=[] if not relevantes else [
                candidato for candidato in candidatos if not candidato['coincide_documento']
            ],
            truncado=len(filas) > LIMITE_CANDIDATOS,
        ))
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
    relaciones = list(
        RegistroEstudio.all_objects.filter(registro=registro)
        .select_related('estudio')
        .order_by('pk')
    )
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
    resoluciones = []
    if produccion:
        resoluciones = list(
            ResolucionRespaldoRegistro.objects.filter(
                registro=registro,
                produccion=produccion,
            ).select_related('linea_estudio__estudio', 'resolvio_por')
        )
        relaciones_por_id = {
            practica['relacion'].pk: practica['relacion']
            for practica in practicas
        }
        resueltas = {
            evento.linea_estudio_id
            for evento in resoluciones
            if resolucion_respaldo_vigente(
                evento,
                registro,
                relaciones_por_id.get(evento.linea_estudio_id),
            )
        }
        for practica in practicas:
            if practica['relacion'].pk not in resueltas:
                continue
            for grupo in practica['grupos']:
                for candidato in grupo['candidatos']:
                    candidato['puede_resolver_jefatura'] = False
                    candidato['puede_confirmar_autoria_jefatura'] = False
                    candidato['puede_confirmar_netterm_jefatura'] = False
    return {
        'registro': registro,
        'practicas': practicas,
        'total_candidatos': total_candidatos,
        'desde': practicas[0]['desde'] if practicas else None,
        'hasta': practicas[0]['hasta'] if practicas else None,
        'limite': LIMITE_CANDIDATOS,
        'produccion': produccion,
        'resoluciones': resoluciones,
    }


def anular_practica_respaldo(*, sesion_id, registro_id, relacion_id, produccion_id, usuario, motivo):
    if not usuario.is_authenticated or not (
            usuario.is_superuser or usuario.rol == 'jefe_servicio'):
        raise ValidationError('Solo jefatura o superusuario puede anular una práctica.')
    motivo = str(motivo or '').strip()
    if len(motivo) < 5 or len(motivo) > 2000:
        raise ValidationError('Indica un motivo entre 5 y 2000 caracteres.')
    with transaction.atomic():
        try:
            sesion = SesionContable.objects.select_for_update().get(pk=sesion_id)
            registro = RegistroEstudiosPorMedico.objects.select_for_update().get(
                pk=registro_id,
                sesion_contable=sesion,
                anulado=False,
            )
            relacion = RegistroEstudio.all_objects.select_for_update().select_related(
                'estudio',
            ).get(pk=relacion_id, registro=registro)
        except ObjectDoesNotExist:
            raise ValidationError('La práctica indicada ya no está disponible.') from None
        if sesion.estado not in {'ABIERTA', 'REVISION'}:
            raise ValidationError('La sesión debe estar ABIERTA o REVISION.')
        if relacion.anulado:
            raise ValidationError('La práctica ya está anulada.')
        activas = list(
            RegistroEstudio.all_objects.select_for_update().filter(
                registro=registro,
                anulado=False,
            )
        )
        if len(activas) <= 1:
            raise ValidationError(
                'Es la última práctica activa. Para retirarla, anulá el registro completo.'
            )
        produccion = None
        if produccion_id:
            produccion = ProduccionValidada.objects.filter(pk=produccion_id).first()
            if not produccion:
                raise ValidationError('La consolidación indicada ya no está disponible.')
        antes = {
            **_snapshot_resolucion(registro, relacion),
            'linea_anulada': False,
            'practicas_activas': len(activas),
        }
        monto_anterior = registro.monto_calculado
        ahora = timezone.now()
        relacion.anulado = True
        relacion.fecha_anulacion = ahora
        relacion.anulado_por = usuario
        relacion.motivo_anulacion = motivo
        relacion.save(update_fields=[
            'anulado',
            'fecha_anulacion',
            'anulado_por',
            'motivo_anulacion',
        ])
        registro.monto_calculado = registro.calcular_monto()
        registro.cantidad_regiones = sum(
            rel.cantidad * rel.estudio.conteo_regiones_default
            for rel in RegistroEstudio.objects.filter(registro=registro).select_related('estudio')
        )
        registro.modificado_por = usuario
        registro.fecha_modificacion = ahora
        registro.motivo_modificacion = (
            f'Práctica #{relacion.pk} anulada desde respaldo: {motivo}'
        )
        registro.save(update_fields=[
            'monto_calculado',
            'cantidad_regiones',
            'modificado_por',
            'fecha_modificacion',
            'motivo_modificacion',
        ])
        despues = {
            **_snapshot_resolucion(registro, relacion),
            'linea_anulada': True,
            'practicas_activas': len(activas) - 1,
        }
        evento = AnulacionRegistroEstudio.objects.create(
            registro=registro,
            linea_estudio=relacion,
            produccion=produccion,
            antes_json=antes,
            despues_json=despues,
            motivo=motivo,
            anulado_por=usuario,
            fecha=ahora,
        )
    return {
        'evento': evento,
        'monto_anterior': Decimal(monto_anterior).quantize(Decimal('0.00')),
        'monto_nuevo': Decimal(registro.monto_calculado).quantize(Decimal('0.00')),
        'cambio_economico': monto_anterior != registro.monto_calculado,
    }


def agregar_sugerencias_respaldo(pagina, produccion):
    """Adjunta una única corrección segura por línea visible, sin escribir."""
    resumen = {
        'automaticos': 0,
        'correcciones_seguras': 0,
        'netterm_seguros': 0,
        'casos_manuales': 0,
    }
    if not produccion:
        for item in pagina:
            item['sugerencias_respaldo'] = []
        return resumen
    for item in pagina:
        revision = construir_revision_respaldo_registro(
            registro=item['registro'],
            produccion=produccion,
        )
        sugerencias = []
        for practica in revision['practicas']:
            candidatas = [
                candidato
                for grupo in practica['grupos']
                for candidato in grupo['candidatos']
                if candidato['confianza'] in {'AUTOMATICO', 'CORRECCION_SEGURA'}
                and candidato['puede_resolver_jefatura']
            ]
            netterm = [
                candidato
                for grupo in practica['grupos']
                for candidato in grupo['candidatos']
                if candidato['puede_confirmar_netterm_jefatura']
            ]
            if len(candidatas) != 1:
                if len(netterm) == 1 and item['estado_respaldo'] != 'OK_RESPALDO':
                    candidato = netterm[0]
                    sugerencias.append({
                        'tipo': 'netterm',
                        'relacion_id': practica['relacion'].pk,
                        'fila_id': candidato['fila_id'],
                        'diferencias': candidato['diferencias'],
                        'practica_actual': practica['practica'],
                        'practica_eges': candidato['practica'],
                        'fecha_actual': item['registro'].fecha_del_informe,
                        'fecha_eges': candidato['detalle']['fecha_realizacion'],
                    })
                    resumen['netterm_seguros'] += 1
                if item['estado_respaldo'] != 'OK_RESPALDO':
                    resumen['casos_manuales'] += int(len(netterm) != 1)
                continue
            candidata = candidatas[0]
            for linea in item['lineas']:
                if linea['relacion_id'] == practica['relacion'].pk:
                    linea['resolucion_sugerida'] = {
                        **candidata,
                        'relacion_id': practica['relacion'].pk,
                    }
                    break
            if candidata['confianza'] == 'CORRECCION_SEGURA':
                sugerencias.append({
                    'relacion_id': practica['relacion'].pk,
                    'fila_id': candidata['fila_id'],
                    'diferencias': candidata['diferencias'],
                    'practica_actual': practica['practica'],
                    'practica_eges': candidata['practica'],
                    'fecha_actual': item['registro'].fecha_del_informe,
                    'fecha_eges': candidata['detalle']['fecha_turno'],
                })
                resumen['correcciones_seguras'] += 1
            else:
                resumen['automaticos'] += 1
        item['sugerencias_respaldo'] = sugerencias
    return resumen


def preparar_netterm_periodo(preview):
    """Obtiene todos los respaldos Netterm seguros sin reconstruir fichas."""
    sugerencias = []
    for resultado in preview['resultados']:
        for linea in resultado['lineas']:
            candidata = linea.get('netterm_resolucion_jefatura')
            if candidata and linea['estado'] not in {'OK_EGES', 'OK_NETTERM'}:
                sugerencias.append({
                    **candidata,
                    'registro_id': resultado['registro'].pk,
                    'paciente': (
                        f"{resultado['registro'].apellido_paciente}, "
                        f"{resultado['registro'].nombre_paciente}"
                    ),
                })
    return sugerencias


def _codigo_normalizado(valor):
    coincidencia = re.fullmatch(r'([0-9]+)(?:/0)?', str(valor or '').strip())
    return coincidencia.group(1) if coincidencia else str(valor or '').strip()


def _snapshot_resolucion(registro, relacion):
    return {
        'registro_id': registro.pk,
        'fecha': registro.fecha_del_informe.isoformat(),
        'estudio_id': relacion.estudio_id,
        'estudio_codigo': relacion.estudio.codigo,
        'estudio_nombre': relacion.estudio.nombre,
        'cantidad': relacion.cantidad,
        'horario': registro.horario,
        'monto': str(Decimal(str(registro.monto_calculado)).quantize(Decimal('0.00'))),
    }


def resolucion_respaldo_vigente(evento, registro, relacion):
    if not relacion:
        return False
    despues = evento.despues_json
    return (
        registro.fecha_del_informe.isoformat() == despues.get('fecha')
        and relacion.estudio_id == despues.get('estudio_id')
        and relacion.cantidad == despues.get('cantidad')
    )


def preparar_resolucion_respaldo(*, registro, relacion_id, produccion, fila_id):
    revision = construir_revision_respaldo_registro(registro=registro, produccion=produccion)
    for practica in revision['practicas']:
        if practica['relacion'].pk != int(relacion_id):
            continue
        for grupo in practica['grupos']:
            for candidato in grupo['candidatos']:
                if candidato['fuente'] == 'EGES' and candidato['fila_id'] == int(fila_id):
                    if not (
                            candidato['puede_resolver_jefatura']
                            or candidato['puede_confirmar_autoria_jefatura']):
                        raise ValidationError(
                            'Este candidato no permite corrección administrativa por jefatura.'
                        )
                    codigo = _codigo_normalizado(candidato['codigo'])
                    estudios = list(Estudios.objects.filter(
                        Q(codigo=codigo) | Q(codigo=codigo + '/0'),
                        activo=True,
                    ).order_by('pk'))
                    if len(estudios) != 1:
                        raise ValidationError(
                            'No existe un único estudio activo que corresponda al código EGES.'
                        )
                    coincidentes = []
                    fecha_candidata = candidato['detalle']['fecha_turno']
                    for otro_registro in registro.sesion_contable.practicas.filter(
                            anulado=False,
                            fecha_del_informe=fecha_candidata,
                    ).select_related('medico').prefetch_related(
                            'registroestudio_set__estudio'):
                        if _dni(otro_registro.dni_paciente) != _dni(candidato['documento']):
                            continue
                        for otra_relacion in otro_registro.registroestudio_set.all():
                            if _compatible(otra_relacion, candidato):
                                coincidentes.append(otra_relacion.pk)
                    if coincidentes and coincidentes != [practica['relacion'].pk]:
                        raise ValidationError(
                            'La fila EGES también puede corresponder a otra línea declarada; '
                            'no se puede resolver de forma automática.'
                        )
                    return practica['relacion'], candidato, estudios[0]
        break
    raise ValidationError('El candidato EGES seleccionado ya no está disponible.')


def resolver_respaldo_jefatura(*, sesion_id, registro_id, relacion_id, produccion_id,
                               fila_id, usuario, motivo):
    if not usuario.is_authenticated or not (
            usuario.is_superuser or usuario.rol == 'jefe_servicio'):
        raise ValidationError('Solo jefatura o superusuario puede resolver respaldos.')
    if sesion_id is None:
        raise ValidationError('La sesión no es válida.')
    motivo = str(motivo or '').strip()
    if len(motivo) < 5 or len(motivo) > 2000:
        raise ValidationError('Indica un motivo entre 5 y 2000 caracteres.')
    try:
        sesion_id = int(sesion_id)
        registro_id = int(registro_id)
        relacion_id = int(relacion_id)
        produccion_id = int(produccion_id)
        fila_id = int(fila_id)
    except (TypeError, ValueError):
        raise ValidationError('La solicitud de resolución no es válida.') from None
    with transaction.atomic():
        try:
            sesion = SesionContable.objects.select_for_update().get(pk=sesion_id)
        except SesionContable.DoesNotExist:
            raise ValidationError('La sesión indicada ya no existe.') from None
        if sesion.estado not in {'ABIERTA', 'REVISION'}:
            raise ValidationError('La sesión debe estar ABIERTA o REVISION.')
        from .services_circuito_consolidado import seleccion_vigente
        seleccion = seleccion_vigente(sesion)
        if not seleccion or seleccion.produccion_id != produccion_id:
            raise ValidationError(
                'La producción ya no es la consolidación vigente de la sesión.'
            )
        try:
            registro = RegistroEstudiosPorMedico.objects.select_for_update().select_related(
                'medico', 'sesion_contable',
            ).get(pk=registro_id, sesion_contable_id=sesion_id, anulado=False)
            relacion = registro.registroestudio_set.select_for_update().select_related(
                'estudio',
            ).get(pk=relacion_id)
            produccion = ProduccionValidada.objects.get(pk=produccion_id)
        except ObjectDoesNotExist:
            raise ValidationError('El registro o la consolidación ya no están disponibles.') from None
        relacion, candidato, estudio = preparar_resolucion_respaldo(
            registro=registro,
            relacion_id=relacion.pk,
            produccion=produccion,
            fila_id=fila_id,
        )
        antes = _snapshot_resolucion(registro, relacion)
        fecha_candidata = candidato['detalle']['fecha_turno']
        if fecha_candidata.month != sesion.mes or fecha_candidata.year != sesion.año:
            raise ValidationError('El candidato no pertenece al mes de la sesión.')
        registro.fecha_del_informe = fecha_candidata
        relacion.estudio = estudio
        campos_relacion = ['estudio'] if relacion.estudio_id != antes['estudio_id'] else []
        if campos_relacion:
            relacion.save(update_fields=campos_relacion)
        monto_anterior = registro.monto_calculado
        monto_nuevo = registro.calcular_monto()
        registro.monto_calculado = monto_nuevo
        registro.modificado_por = usuario
        registro.fecha_modificacion = timezone.now()
        registro.motivo_modificacion = (
            'Resolución de respaldo desde producción consolidada #'
            f'{produccion.pk}, EGES #{candidato["fila_id"]}: {motivo}'
        )
        registro.save(update_fields=[
            'fecha_del_informe',
            'monto_calculado',
            'modificado_por',
            'fecha_modificacion',
            'motivo_modificacion',
        ])
        despues = _snapshot_resolucion(registro, relacion)
        evidencia = {
            'fuente': 'EGES',
            'fila_id': candidato['fila_id'],
            'codigo': candidato['codigo'],
            'practica': candidato['practica'],
            'fecha_turno': candidato['detalle']['fecha_turno'].isoformat(),
            'lote_id': candidato['lote_id'],
            'archivo': str(candidato['archivo']),
            'produccion_id': produccion.pk,
            'firma_produccion': produccion.firma,
            'tipo_resolucion': (
                    'AUTORIA_JEFATURA'
                    if candidato.get('puede_confirmar_autoria_jefatura')
                else 'CORRECCION_DATOS_CANONICOS'
            ),
            'huella': hashlib.sha256(json.dumps(
                [antes, despues, candidato['fuente'], candidato['fila_id']],
                sort_keys=True,
            ).encode()).hexdigest(),
        }
        resolucion = ResolucionRespaldoRegistro.objects.create(
            registro=registro,
            linea_estudio=relacion,
            produccion=produccion,
            fuente='EGES',
            fila_id=candidato['fila_id'],
            antes_json=antes,
            despues_json=despues,
            evidencia_json=evidencia,
            motivo=motivo,
            resolvio_por=usuario,
        )
    return {
        'resolucion': resolucion,
        'registro': registro,
        'monto_anterior': Decimal(monto_anterior).quantize(Decimal('0.00')),
        'monto_nuevo': Decimal(monto_nuevo).quantize(Decimal('0.00')),
        'cambio_economico': monto_anterior != monto_nuevo,
    }


def resolver_respaldo_netterm_jefatura(*, sesion_id, registro_id, relacion_id,
                                      produccion_id, fila_id, usuario, motivo):
    if not usuario.is_authenticated or not (
            usuario.is_superuser or usuario.rol == 'jefe_servicio'):
        raise ValidationError('Solo jefatura o superusuario puede confirmar Netterm.')
    motivo = str(motivo or '').strip()
    if len(motivo) < 5 or len(motivo) > 2000:
        raise ValidationError('Indica un motivo entre 5 y 2000 caracteres.')
    with transaction.atomic():
        sesion = SesionContable.objects.select_for_update().get(pk=sesion_id)
        if sesion.estado not in {'ABIERTA', 'REVISION'}:
            raise ValidationError('La sesión debe estar ABIERTA o REVISION.')
        registro = RegistroEstudiosPorMedico.objects.select_for_update().get(
            pk=registro_id,
            sesion_contable=sesion,
            anulado=False,
        )
        produccion = ProduccionValidada.objects.get(pk=produccion_id)
        seleccion = __import__(
            'liquidacion.services_circuito_consolidado',
            fromlist=['seleccion_vigente'],
        ).seleccion_vigente(sesion)
        if not seleccion or seleccion.produccion_id != produccion.pk:
            raise ValidationError(
                'La consolidación ya no es la vigente para esta sesión.'
            )
        revision = construir_revision_respaldo_registro(
            registro=registro,
            produccion=produccion,
        )
        candidato, relacion = None, None
        for practica in revision['practicas']:
            if practica['relacion'].pk != int(relacion_id):
                continue
            relacion = practica['relacion']
            for grupo in practica['grupos']:
                for item in grupo['candidatos']:
                    if (
                            item['fuente'] == 'NETTERM'
                            and item['fila_id'] == int(fila_id)):
                        candidato = item
                        break
            break
        if not candidato or not candidato['puede_confirmar_netterm_jefatura']:
            raise ValidationError(
                'La fila Netterm dejó de ser un respaldo inequívoco elegible.'
            )
        antes = _snapshot_resolucion(registro, relacion)
        despues = dict(antes)
        resolucion = ResolucionRespaldoRegistro.objects.create(
            registro=registro,
            linea_estudio=relacion,
            produccion=produccion,
            fuente='NETTERM',
            fila_id=candidato['fila_id'],
            antes_json=antes,
            despues_json=despues,
            evidencia_json={
                'fuente': 'NETTERM',
                'fila_id': candidato['fila_id'],
                'lote_id': candidato['lote_id'],
                'archivo': str(candidato['archivo']),
                'pedido': candidato['pedido'],
                'practica': candidato['practica'],
                'codigo': candidato['codigo'],
                'tipo_resolucion': 'NETTERM_JEFATURA',
            },
            motivo=motivo,
            resolvio_por=usuario,
        )
    return resolucion


def resolver_respaldo_jefatura_masivo(*, sesion, produccion, seleccionados, usuario, motivo):
    if not usuario.is_authenticated or not (
            usuario.is_superuser or usuario.rol == 'jefe_servicio'):
        raise ValidationError('Solo jefatura o superusuario puede resolver respaldos.')
    if sesion.estado not in {'ABIERTA', 'REVISION'}:
        raise ValidationError('La sesión debe estar ABIERTA o REVISION.')
    motivo = str(motivo or '').strip()
    if len(motivo) < 5 or len(motivo) > 2000:
        raise ValidationError('Indica un motivo entre 5 y 2000 caracteres.')
    seleccionados = list(dict.fromkeys(seleccionados))
    if not seleccionados:
        raise ValidationError('Selecciona al menos una corrección segura.')
    relaciones = {
        relacion.pk: relacion
        for relacion in RegistroEstudio.objects.filter(
            pk__in=seleccionados,
            registro__sesion_contable=sesion,
            registro__anulado=False,
        ).select_related('registro', 'estudio')
    }
    if len(relaciones) != len(seleccionados):
        raise ValidationError('Una o más líneas ya no pertenecen a esta sesión.')
    con_candidato = []
    for relacion_id, relacion in relaciones.items():
        revision = construir_revision_respaldo_registro(
            registro=relacion.registro,
            produccion=produccion,
        )
        candidatos = [
            candidato
            for practica in revision['practicas']
            if practica['relacion'].pk == relacion_id
            for grupo in practica['grupos']
            for candidato in grupo['candidatos']
            if candidato['confianza'] == 'CORRECCION_SEGURA'
            and candidato['puede_resolver_jefatura']
        ]
        if len(candidatos) != 1:
            raise ValidationError(
                f'La línea {relacion_id} dejó de tener una única corrección segura.'
            )
        con_candidato.append((relacion, candidatos[0]))
    filas = [candidato['fila_id'] for _, candidato in con_candidato]
    if len(filas) != len(set(filas)):
        raise ValidationError(
            'La misma fila EGES aparece sugerida para más de una línea; revisa los casos individualmente.'
        )
    from django.db import transaction
    resultados = []
    with transaction.atomic():
        for relacion, candidato in con_candidato:
            resultados.append(resolver_respaldo_jefatura(
                sesion_id=sesion.pk,
                registro_id=relacion.registro_id,
                relacion_id=relacion.pk,
                produccion_id=produccion.pk,
                fila_id=candidato['fila_id'],
                usuario=usuario,
                motivo=motivo,
            ))
    return {
        'total': len(resultados),
        'con_cambio_importe': sum(r['cambio_economico'] for r in resultados),
        'sin_cambio_importe': sum(not r['cambio_economico'] for r in resultados),
    }


def resolver_respaldo_netterm_masivo(*, sesion, produccion, seleccionados, usuario, motivo):
    from .services_respaldo_fuentes import construir_preview_respaldo_fuentes

    if not usuario.is_authenticated or not (
            usuario.is_superuser or usuario.rol == 'jefe_servicio'):
        raise ValidationError('Solo jefatura o superusuario puede resolver respaldos.')
    seleccionados = list(dict.fromkeys(seleccionados))
    if not seleccionados:
        raise ValidationError('Selecciona al menos un respaldo Netterm.')
    preview = construir_preview_respaldo_fuentes(
        sesion=sesion,
        produccion_validada_id=produccion.pk,
    )
    seguros = {
        str(item['relacion_id']): item
        for item in preparar_netterm_periodo(preview)
    }
    relaciones = {
        relacion.pk: relacion
        for relacion in RegistroEstudio.objects.filter(
            pk__in=seleccionados,
            registro__sesion_contable=sesion,
            registro__anulado=False,
        ).select_related('registro', 'estudio')
    }
    if len(relaciones) != len(seleccionados):
        raise ValidationError('Una o más líneas ya no pertenecen a esta sesión.')
    candidatos_por_relacion = {}
    for relacion_id in relaciones:
        candidato = seguros.get(str(relacion_id))
        if not candidato:
            raise ValidationError(
                f'La línea {relacion_id} no tiene un único respaldo Netterm elegible.'
            )
        candidatos_por_relacion[relacion_id] = candidato
    filas = [candidato['fila_id'] for candidato in candidatos_por_relacion.values()]
    if len(filas) != len(set(filas)):
        raise ValidationError(
            'Una fila Netterm fue sugerida para más de una práctica.'
        )
    resueltas = []
    with transaction.atomic():
        for pk in seleccionados:
            relacion = relaciones[int(pk)]
            candidato = candidatos_por_relacion[int(pk)]
            resueltas.append(resolver_respaldo_netterm_jefatura(
                sesion_id=sesion.pk,
                registro_id=relacion.registro_id,
                relacion_id=relacion.pk,
                produccion_id=produccion.pk,
                fila_id=candidato['fila_id'],
                usuario=usuario,
                motivo=motivo,
            ))
    return {'total': len(resueltas)}
