"""Recorrido ECO: fuentes elegidas, respaldo y confirmación económica explícita."""
from calendar import monthrange
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q

from eges_import.models import EgesRow, NettermFila, ProduccionValidada
from eges_import.services_conciliacion import _paciente_clave
from .models import (Estudios, GrupoTarifario, HistorialPrecioEstudio, TarifaGrupoTarifario,
    ReglaDescuentoResidencia, RegistroEstudio, RegistroEstudiosPorMedico, SesionContable,
    RevisionCruceEgesRegistro, SolicitudRevisionHorarioRegistro,
    SeleccionLiquidacionConsolidada, RevisionEconomicaConsolidada)
from .services import estudio_aplica_descuento_residencia
from .services_horario_consolidado import (_firma, _permiso, evidencia_horario,
    construir_plan_horario_consolidado, aplicar_horario_consolidado)
from .services_respaldo_fuentes import construir_preview_respaldo_fuentes

TIPOS_ECO = {'ECO', 'DOP', 'ECOCAR'}
POR_PAGINA = 20  # Registros, no líneas: toda la selección visible puede confirmarse.


def seleccion_vigente(sesion):
    return SeleccionLiquidacionConsolidada.objects.filter(sesion=sesion).select_related('produccion').defer('produccion__resultado_json', 'produccion__decisiones_json').order_by('-pk').first()


def _produccion(sesion, produccion_id):
    try:
        produccion_id = int(produccion_id)
    except (TypeError, ValueError):
        raise ValidationError('Seleccioná una consolidación válida.') from None
    produccion = ProduccionValidada.objects.defer('resultado_json', 'decisiones_json').filter(pk=produccion_id).first()
    if not produccion:
        raise ValidationError('La consolidación no está disponible o fue retirada. Seleccioná una fuente vigente.')
    desde, hasta = date(sesion.año, sesion.mes, 1), date(sesion.año, sesion.mes, monthrange(sesion.año, sesion.mes)[1])
    if produccion.fecha_desde > desde or produccion.fecha_hasta < hasta:
        raise ValidationError('Para el circuito mensual elegí una consolidación que cubra todo el mes de la sesión.')
    return produccion


@transaction.atomic
def seleccionar_consolidacion(*, sesion_id, produccion_id, firma, usuario):
    _permiso(usuario)
    sesion = SesionContable.objects.select_for_update().get(pk=sesion_id)
    if sesion.estado not in {'ABIERTA', 'REVISION'}:
        raise ValidationError('La sesión debe estar abierta o en revisión para cambiar la consolidación.')
    produccion = _produccion(sesion, produccion_id)
    if firma != produccion.firma:
        raise ValidationError('La consolidación cambió. Volvé a consultarla antes de seleccionarla.')
    anterior = seleccion_vigente(sesion)
    if anterior and anterior.produccion_id == produccion.pk:
        return anterior
    return SeleccionLiquidacionConsolidada.objects.create(sesion=sesion, produccion=produccion, creado_por=usuario)


def _catalogos(relaciones):
    """Lectura agrupada: cambiar tarifas/reglas invalida sólo los estudios afectados."""
    ids = {rel.estudio_id for rel in relaciones}
    estudios = {row['id']: row for row in Estudios.objects.filter(pk__in=ids).order_by('pk').values()}
    grupos = {row['grupo_tarifario_id'] for row in estudios.values() if row.get('grupo_tarifario_id')}
    precios, tarifas = defaultdict(list), defaultdict(list)
    for row in HistorialPrecioEstudio.objects.filter(estudio_id__in=ids).order_by('pk').values():
        precios[row['estudio_id']].append(row)
    for row in TarifaGrupoTarifario.objects.filter(grupo_tarifario_id__in=grupos).order_by('pk').values():
        tarifas[row['grupo_tarifario_id']].append(row)
    reglas = list(ReglaDescuentoResidencia.objects.filter(Q(estudio_id__in=ids) | Q(grupo_tarifario_id__in=grupos)).order_by('pk').values())
    grupos_datos = {row['id']: row for row in GrupoTarifario.objects.filter(pk__in=grupos).values()}
    return {pk: _firma({'estudio': row, 'precios': precios[pk],
        'grupo': grupos_datos.get(row.get('grupo_tarifario_id')),
        'tarifas': tarifas[row.get('grupo_tarifario_id')],
        'reglas': [regla for regla in reglas if regla['estudio_id'] == pk
                   or (row.get('grupo_tarifario_id') and regla['grupo_tarifario_id'] == row['grupo_tarifario_id'])]})
        for pk, row in estudios.items()}


def _vigencia(registro, lineas, produccion, catalogos, eges, *, incluir_catalogo=True):
    relaciones = list(registro.registroestudio_set.all())
    return _firma({'produccion': produccion.firma, 'registro': registro.pk,
        'profesional': [registro.medico_id, registro.medico.first_name, registro.medico.last_name, registro.medico.rol],
        'paciente': _paciente_clave(registro.dni_paciente), 'fecha': registro.fecha_del_informe,
        'horario': registro.horario, 'monto': registro.monto_calculado, 'os': registro.tipo_obra_social,
        'override_extra': registro.liquidar_como_extra_residencia, 'modificacion': registro.fecha_modificacion,
        'lineas': [[rel.pk, rel.estudio_id, rel.cantidad, rel.cantidad_liquidable, rel.contexto,
                    catalogos[rel.estudio_id] if incluir_catalogo else None] for rel in relaciones],
        'respaldos': [[linea['relacion_id'], linea['firma_validacion'],
                       _id_validacion_respaldo(linea['validacion_persistida'])]
                      for linea in lineas],
        'cantidades_eges': sorted((item['fila_id'], str(eges[item['fila_id']].cantidad))
            for linea in lineas for item in linea['evidencia'] if item['origen'] == 'EGES' and item['fila_id'] in eges)})


def _id_validacion_respaldo(validacion):
    if not validacion:
        return None
    if isinstance(validacion, dict):
        return validacion.get('resolucion_id') or validacion.get('id')
    return validacion.pk


def preparar_circuito(sesion, produccion_id, *, profesional_id=None):
    """Sin escrituras ni recálculos: revalida decisiones y separa pendientes."""
    produccion = _produccion(sesion, produccion_id)
    preview = construir_preview_respaldo_fuentes(sesion=sesion, produccion_validada_id=produccion.pk,
                                                profesional_id=profesional_id)
    filas = [item for item in preview['resultados'] if any(
        rel.estudio.tipo in TIPOS_ECO for rel in item['registro'].registroestudio_set.all())]
    relaciones = [rel for item in filas for rel in item['registro'].registroestudio_set.all()]
    catalogos = _catalogos(relaciones)
    eges_ids = {
        item['fila_id']
        for fila in filas
        for linea in fila['lineas']
        for item in linea['evidencia']
        if item['origen'] == 'EGES'
    }
    netterm_ids = {
        item['fila_id']
        for fila in filas
        for linea in fila['lineas']
        for item in linea['evidencia']
        if item['origen'] == 'NETTERM'
    }
    eges = EgesRow.objects.in_bulk(eges_ids)
    netterm = NettermFila.objects.in_bulk(netterm_ids)
    historial = list(RevisionEconomicaConsolidada.objects.filter(
        produccion=produccion, registro_id__in=[item['registro'].pk for item in filas]).select_related('creado_por').order_by('pk'))
    revisiones = {(rev.registro_id, rev.vigencia): rev for rev in historial}
    ultimas = {rev.registro_id: rev for rev in historial}
    correcciones = {}
    for revision in RevisionCruceEgesRegistro.objects.filter(
            registro_id__in=[item['registro'].pk for item in filas],
            batch_eges_id__in=produccion.lotes_eges_ids, batch_eges__retirado=False
    ).order_by('-fecha_revision', '-pk'):
        correcciones.setdefault(revision.registro_id, revision.estado)
    solicitudes = set(SolicitudRevisionHorarioRegistro.objects.filter(
        registro_id__in=[item['registro'].pk for item in filas]).filter(
        Q(estado=SolicitudRevisionHorarioRegistro.ESTADO_PENDIENTE)
        | Q(estado=SolicitudRevisionHorarioRegistro.ESTADO_APROBADA, fecha_aplicacion__isnull=True)
    ).values_list('registro_id', flat=True))
    for item in filas:
        registro = item['registro']
        item.update(motivos_circuito=[], revision_economica=None)
        if any(rel.estudio.tipo not in TIPOS_ECO for rel in registro.registroestudio_set.all()):
            item['motivos_circuito'].append('Registro mixto con otras modalidades: requiere revisión individual.')
        if correcciones.get(registro.pk) == RevisionCruceEgesRegistro.ESTADO_REQUIERE_CORRECCION:
            item['motivos_circuito'].append('Hay una corrección solicitada que debe resolverse antes de confirmar.')
        if registro.pk in solicitudes:
            item['motivos_circuito'].append('Hay una solicitud horaria pendiente o aprobada sin aplicar. Resolvela antes de confirmar importes.')
        if item['estado_respaldo'] == 'OK_RESPALDO' and all(linea['validacion_persistida'] for linea in item['lineas']):
            try:
                _fuentes_economicas(item, eges)
            except ValidationError as error:
                item['motivos_circuito'].extend(error.messages)
        item['vigencia'] = _vigencia(registro, item['lineas'], produccion, catalogos, eges)
        item['vigencia_base'] = _vigencia(registro, item['lineas'], produccion, catalogos, eges, incluir_catalogo=False)
        item['catalogo_firma'] = _firma(sorted((rel.estudio_id, catalogos[rel.estudio_id])
            for rel in registro.registroestudio_set.all()))
        item['respaldo_firma'] = _firma([(linea['relacion_id'], linea['firma_validacion'],
            _id_validacion_respaldo(linea['validacion_persistida'])) for linea in item['lineas']])
        if item['motivos_circuito']:
            item['etapa'] = 'revisar'
        elif item['estado_respaldo'] != 'OK_RESPALDO':
            item['etapa'] = 'respaldo'
        elif not all(linea['validacion_persistida'] for linea in item['lineas']):
            item['etapa'] = 'confirmar_respaldo'
        else:
            revision = revisiones.get((registro.pk, item['vigencia']))
            if not revision and sesion.estado in {'CERRADA', 'FACTURADA', 'PAGADA'}:
                anterior = ultimas.get(registro.pk)
                if anterior and anterior.snapshot_json.get('vigencia_base_posterior') == item['vigencia_base']:
                    revision = anterior  # Tarifas posteriores no reabren montos ya aprobados y cerrados.
            item.update(etapa='confirmada' if revision else 'economia', revision_economica=revision)
    return {'sesion': sesion, 'produccion': produccion, 'preview': preview,
            'filas': filas, 'eges': eges, 'netterm': netterm,
            'resumen': dict(Counter(item['etapa'] for item in filas))}


def _fuentes_economicas(item, eges):
    relaciones = {rel.pk: rel for rel in item['registro'].registroestudio_set.all()}
    fuentes = []
    for linea in item['lineas']:
        relacion = relaciones[linea['relacion_id']]
        principal = next((e for e in linea['evidencia'] if e['origen'] == linea['fuente']), None)
        if not principal or (principal['origen'] == 'EGES' and principal['fila_id'] not in eges):
            raise ValidationError('Falta el respaldo principal de una práctica.')
        try:
            cantidad = Decimal(str(relacion.cantidad_liquidable if relacion.cantidad_liquidable is not None else relacion.cantidad))
            cantidad_fuente = Decimal(str(eges[principal['fila_id']].cantidad or 0)) if principal['origen'] == 'EGES' else Decimal('1')
            if not cantidad.is_finite() or not cantidad_fuente.is_finite() or cantidad <= 0 or cantidad != cantidad_fuente:
                raise ValidationError('La cantidad liquidable no coincide con la producción respaldada; requiere revisión.')
        except (InvalidOperation, TypeError, ValueError):
            raise ValidationError('La cantidad económica no es confiable; requiere revisión.') from None
        fuentes.append({**principal, 'cantidad': str(cantidad)})
    return fuentes


def proponer_economia(contexto, item, usuario):
    """Usa el motor económico existente; sólo se calcula la página consultada."""
    _permiso(usuario, lectura=True)
    if item['etapa'] not in {'economia', 'confirmada'}:
        raise ValidationError('Confirmá el respaldo y resolvé las diferencias antes de revisar el importe.')
    registro, produccion = item['registro'], contexto['produccion']
    if registro.anulado or registro.fecha_del_informe < date(2026, 10, 1):
        raise ValidationError('Registro anulado o anterior a la vigencia del circuito.')
    relaciones = {rel.pk: rel for rel in registro.registroestudio_set.all()}
    fuentes = _fuentes_economicas(item, contexto['eges'])
    actual = registro.calcular_monto().quantize(Decimal('.01'))
    if actual <= 0 or actual != registro.monto_calculado:
        raise ValidationError('El importe guardado difiere del cálculo vigente. Requiere revisión individual.')
    horario, nuevo, plan_horario = registro.horario, actual, None
    descontables = registro.medico.rol == 'medico_residente' and any(
        estudio_aplica_descuento_residencia(rel.estudio, registro.medico.rol, registro.fecha_del_informe)['aplica']
        for rel in relaciones.values())
    evidencia = None
    if descontables:
        evidencia = evidencia_horario(
            registro,
            produccion,
            preview=contexto['preview'],
            eges_por_id=contexto['eges'],
            netterm_por_id=contexto['netterm'],
        )
        horario_anterior = registro.horario
        horario = evidencia['horario']
        registro.horario = horario
        try:
            nuevo = registro.calcular_monto(horario_eges_residente_validado=True).quantize(Decimal('.01'))
        finally:
            registro.horario = horario_anterior
        if horario != registro.horario or nuevo != actual:
            plan_horario = construir_plan_horario_consolidado(registro_id=registro.pk,
                produccion_id=produccion.pk, usuario=usuario, _preview=contexto['preview'])
    datos = {'registro_id': registro.pk, 'produccion_id': produccion.pk, 'vigencia': item['vigencia'],
        'catalogo_firma': item['catalogo_firma'], 'respaldo_firma': item['respaldo_firma'],
        'horario_anterior': registro.horario, 'horario_nuevo': horario,
        'monto_anterior': str(actual), 'monto_nuevo': str(nuevo), 'fuentes': fuentes,
        'evidencia_horario': evidencia, 'firma_horario': plan_horario['firma'] if plan_horario else None}
    return {
        'datos': datos,
        'firma': _firma(datos),
        'cambia': nuevo != actual or horario != registro.horario,
        'diferencia': nuevo - actual,
        'horario_display': dict(registro.HORARIO_CHOICES).get(horario, horario),
        '_plan_horario': plan_horario,
    }


def preparar_aprobacion_profesional(contexto, profesional_id, usuario):
    """Firma todos los registros económicos elegibles del profesional, sin paginar."""
    try:
        profesional_id = int(profesional_id)
    except (TypeError, ValueError):
        raise ValidationError('Elegí un profesional válido antes de aprobar el mes completo.') from None
    elegibles, excluidos, confirmados = [], [], []
    firmas, actual, propuesto = {}, Decimal('0'), Decimal('0')
    planes = {}
    for item in contexto['filas']:
        if item['registro'].medico_id != profesional_id:
            continue
        if item['etapa'] == 'confirmada':
            confirmados.append(item)
        elif item['etapa'] == 'economia':
            try:
                plan = proponer_economia(contexto, item, usuario)
            except ValidationError as error:
                excluidos.append({
                    'registro': item['registro'],
                    'motivo': '; '.join(error.messages),
                })
            else:
                elegibles.append(item)
                firmas[str(item['registro'].pk)] = plan['firma']
                planes[item['registro'].pk] = plan
                actual += Decimal(plan['datos']['monto_anterior'])
                propuesto += Decimal(plan['datos']['monto_nuevo'])
        else:
            excluidos.append({
                'registro': item['registro'],
                'motivo': (
                    '; '.join(item.get('motivos_circuito', []))
                    or item.get('error_economico')
                    or {
                        'respaldo': 'Tiene diferencias de respaldo.',
                        'confirmar_respaldo': 'Debe confirmarse primero el respaldo.',
                        'revisar': 'Requiere revisión individual.',
                    }.get(item['etapa'], 'No está listo para aprobación económica.')
                ),
            })
    return {
        'profesional_id': profesional_id,
        'elegibles': len(elegibles),
        'excluidos': len(excluidos),
        'confirmados': len(confirmados),
        'total': len(elegibles) + len(excluidos) + len(confirmados),
        'monto_actual': actual.quantize(Decimal('.01')),
        'monto_propuesto': propuesto.quantize(Decimal('.01')),
        'diferencia': (propuesto - actual).quantize(Decimal('.01')),
        'firmas': firmas,
        '_planes': planes,
        'exclusiones': excluidos,
    }


@transaction.atomic
def confirmar_economia(*, sesion_id, produccion_id, firmas, usuario, motivo,
                        alcance_profesional=False, profesional_id=None):
    _permiso(usuario)
    limite = 10000 if alcance_profesional else POR_PAGINA
    if not isinstance(firmas, dict) or not firmas or len(firmas) > limite:
        raise ValidationError(
            'Seleccioná los registros de una página de la propuesta económica.'
            if not alcance_profesional
            else 'La aprobación del profesional supera el límite seguro.'
        )
    try:
        ids = [int(pk) for pk in firmas]
    except (ValueError, TypeError):
        raise ValidationError('La selección de registros no es válida.') from None
    if len(set(ids)) != len(ids) or any(str(pk) not in firmas for pk in ids):
        raise ValidationError('La selección repite un registro.')
    if alcance_profesional:
        try:
            profesional_id = int(profesional_id)
        except (TypeError, ValueError):
            raise ValidationError('Elegí el profesional que querés aprobar.') from None
    motivo = str(motivo or '').strip()
    if not motivo or len(motivo) > 2000:
        raise ValidationError('Indicá un motivo de hasta 2000 caracteres para la confirmación económica.')
    sesion = SesionContable.objects.select_for_update().get(pk=sesion_id)
    if sesion.estado not in {'ABIERTA', 'REVISION'}:
        raise ValidationError('La sesión debe estar abierta o en revisión.')
    seleccion = seleccion_vigente(sesion)
    if not seleccion or seleccion.produccion_id != int(produccion_id):
        raise ValidationError('Cambió la consolidación elegida para esta sesión.')
    ProduccionValidada.all_objects.select_for_update().get(pk=produccion_id)
    list(RegistroEstudiosPorMedico.objects.select_for_update().filter(pk__in=ids).order_by('pk'))
    list(RegistroEstudio.objects.select_for_update().filter(registro_id__in=ids).order_by('pk'))
    contexto = preparar_circuito(sesion, produccion_id)
    por_id = {item['registro'].pk: item for item in contexto['filas']}
    planes_profesional = {}
    if alcance_profesional:
        lote = preparar_aprobacion_profesional(contexto, profesional_id, usuario)
        planes_profesional = lote['_planes']
        if set(firmas) != set(lote['firmas']):
            raise ValidationError(
                'El conjunto elegible del profesional cambió. Volvé a revisar el total completo.'
            )
    if any(pk not in por_id for pk in ids):
        raise ValidationError('Un registro no pertenece al circuito ECO de esta sesión.')
    fuente_eges, fuente_nt = set(), set()
    for pk in ids:
        for linea in por_id[pk]['lineas']:
            for evidencia in linea['evidencia']:
                (fuente_eges if evidencia['origen'] == 'EGES' else fuente_nt).add(evidencia['fila_id'])
    list(EgesRow.objects.select_for_update().filter(pk__in=fuente_eges).order_by('pk'))
    list(NettermFila.objects.select_for_update().filter(pk__in=fuente_nt).order_by('pk'))
    contexto = preparar_circuito(sesion, produccion_id)
    por_id = {item['registro'].pk: item for item in contexto['filas']}
    planes = {}
    for pk in ids:
        plan = planes_profesional.get(pk) or proponer_economia(contexto, por_id[pk], usuario)
        if plan['firma'] != firmas[str(pk)]:
            raise ValidationError('La propuesta económica cambió. Volvé a consultarla antes de confirmar.')
        planes[pk] = plan
    creadas, ajustes = 0, {}
    for pk, plan in planes.items():
        if por_id[pk]['revision_economica']:
            continue
        if plan['cambia']:
            ajustes[pk] = aplicar_horario_consolidado(
                registro_id=pk,
                produccion_id=produccion_id,
                firma=plan['datos']['firma_horario'],
                usuario=usuario,
                motivo=motivo,
                _preview=contexto['preview'],
                _plan=plan['_plan_horario'],
            )
    # Fotografiar el estado posterior a los ajustes, manteniendo el antes y
    # después mostrado. Una falla revierte el lote completo, incluidos ajustes.
    posterior = preparar_circuito(sesion, produccion_id)
    posteriores = {item['registro'].pk: item for item in posterior['filas']}
    for pk, plan in planes.items():
        if por_id[pk]['revision_economica']:
            continue
        if pk not in posteriores:
            raise ValidationError('Un registro cambió de modalidad durante la revisión. Volvé a consultar el lote.')
        if (posteriores[pk]['etapa'] not in {'economia', 'confirmada'}
                or posteriores[pk]['catalogo_firma'] != plan['datos']['catalogo_firma']
                or posteriores[pk]['respaldo_firma'] != plan['datos']['respaldo_firma']):
            raise ValidationError('Las tarifas o el respaldo cambiaron durante la aplicación. Volvé a revisar el lote.')
        _, creada = RevisionEconomicaConsolidada.objects.get_or_create(
            registro_id=pk, produccion_id=produccion_id, vigencia=posteriores[pk]['vigencia'],
            defaults={'firma': plan['firma'], 'snapshot_json': {**plan['datos'],
                      'vigencia_base_posterior': posteriores[pk]['vigencia_base']}, 'motivo': motivo,
                      'creado_por': usuario, 'ajuste': ajustes.get(pk)})
        creadas += int(creada)
    return {'confirmadas': creadas, 'ajustes': len(ajustes), 'total': len(ids)}


def resumen_cierre_consolidado(sesion, seleccion):
    contexto = preparar_circuito(sesion, seleccion.produccion_id)
    filas = contexto['filas']
    return {'total': len(filas), 'pendientes': sum(item['etapa'] != 'confirmada' for item in filas),
            'resueltos': sum(item['etapa'] == 'confirmada' for item in filas),
            'eco_ids': {item['registro'].pk for item in filas}, 'resumen': contexto['resumen']}


def integrar_cierre(sesion, resumen_legacy, tomografia_ids, tomografia_pendiente, tomografia_correccion):
    seleccion = seleccion_vigente(sesion)
    if not seleccion:
        return resumen_legacy
    try:
        resumen = resumen_cierre_consolidado(sesion, seleccion)
    except ValidationError as error:
        return {**resumen_legacy, 'origen': 'CONSOLIDADO', 'produccion_id': seleccion.produccion_id,
            'estado': 'NO_REALIZADO', 'pendientes': max(1, resumen_legacy['pendientes']),
            'desactualizado': True, 'error_consolidado': '; '.join(error.messages)}
    # Las modalidades fuera de ECO conservan sus controles. Un registro mixto
    # figura como excepción ECO y no se cuenta dos veces.
    tc_fuera = tomografia_ids - resumen['eco_ids']
    pendientes_tc = tomografia_pendiente & tc_fuera
    resueltos_tc = tc_fuera - pendientes_tc
    return {**resumen_legacy, 'origen': 'CONSOLIDADO', 'produccion_id': seleccion.produccion_id,
        'estado': 'COMPLETADO', 'desactualizado': False,
        'total': resumen['total'] + len(tc_fuera),
        'ok': resumen['resueltos'] + len(resueltos_tc),
        'resueltos': resumen['resueltos'] + len(resueltos_tc),
        'resueltos_respaldo': resumen['resueltos'] + len(resueltos_tc),
        'pendientes': resumen['pendientes'] + len(pendientes_tc),
        'requieren_correccion': resumen['resumen'].get('revisar', 0) + len(tomografia_correccion & tc_fuera),
        'advertencias': resumen['pendientes'], 'manuales': resumen['resumen'].get('revisar', 0),
        'etapas_consolidadas': resumen['resumen']}
