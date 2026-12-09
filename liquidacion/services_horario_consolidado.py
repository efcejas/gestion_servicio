"""Horario económico explícito desde producción confirmada; nunca desde pedidos."""
import hashlib
import json
from datetime import date, time
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_time

from eges_import.models import EgesRow, NettermFila, ProduccionValidada
from .models import AjusteHorarioConsolidado, RegistroEstudio, RegistroEstudiosPorMedico, SesionContable
from .services import es_fecha_feriado_liquidacion, estudio_aplica_descuento_residencia
from .services_eges import horario_residente_por_hora_inicio_eges
from .services_respaldo_fuentes import construir_preview_respaldo_fuentes


def _permiso(usuario, *, lectura=False):
    if not usuario.is_authenticated or not (usuario.is_superuser or usuario.rol == 'jefe_servicio'
                                           or (lectura and usuario.rol == 'administrativo')):
        raise ValidationError('Solo jefatura o superusuario puede aplicar horarios consolidados.')


def _firma(datos):
    return hashlib.sha256(json.dumps(datos, sort_keys=True, default=str).encode()).hexdigest()


def _estado_registro(registro):
    return {'fecha_estudio': registro.fecha_del_informe.isoformat() if registro.fecha_del_informe else None,
            'profesional_id': registro.medico_id, 'dni': registro.dni_paciente,
            'lineas': json.loads(json.dumps(list(registro.registroestudio_set.order_by('pk').values(
                'pk', 'estudio_id', 'cantidad', 'cantidad_liquidable', 'contexto')), default=str))}


def validar_reversion_consolidada(evento, registro):
    if (evento.revertido or registro.sesion_contable.estado not in {'ABIERTA', 'REVISION'}
            or registro.horario != evento.horario_nuevo or registro.monto_calculado != evento.monto_nuevo
            or (registro.fecha_modificacion and registro.fecha_modificacion > evento.fecha)
            or _estado_registro(registro) != evento.snapshot_json.get('estado_registro')):
        raise ValidationError('El registro o sus prácticas cambiaron, o la sesión está cerrada; requiere revisión manual.')


def evidencia_horario(registro, produccion, *, preview=None,
                      eges_por_id=None, netterm_por_id=None):
    if registro.anulado or not registro.fecha_del_informe or registro.fecha_del_informe < date(2026, 10, 1):
        raise ValidationError('Registro anulado o anterior a la vigencia del control horario.')
    if registro.medico.rol != 'medico_residente':
        raise ValidationError('Este ajuste horario aplica a residentes; los otros roles conservan sus reglas.')
    if preview is None:
        preview = construir_preview_respaldo_fuentes(sesion=registro.sesion_contable,
                                                     produccion_validada_id=produccion.pk, registro_id=registro.pk)
    item = next((item for item in preview['resultados'] if item['registro'].pk == registro.pk), None)
    if not item or item['estado_respaldo'] != 'OK_RESPALDO':
        raise ValidationError('Todas las prácticas deben tener respaldo inequívoco.')
    relaciones = {rel.pk: rel for rel in registro.registroestudio_set.select_related('estudio').all()}
    fuentes, horarios = [], set()
    for linea in item['lineas']:
        rel = relaciones[linea['relacion_id']]
        if not estudio_aplica_descuento_residencia(rel.estudio, registro.medico.rol,
                                                  registro.fecha_del_informe)['aplica']:
            continue
        if rel.estudio.tipo not in {'ECO', 'DOP'}:
            raise ValidationError('Hay prácticas descontables fuera de ecografía y Doppler.')
        if not linea['validacion_persistida']:
            raise ValidationError('Confirmá primero el respaldo de cada práctica descontable.')
        # El respaldo de existencia no certifica cantidades. Sin una comparación
        # económica inequívoca no se aplica un descuento al registro completo.
        cantidad = rel.cantidad_liquidable if rel.cantidad_liquidable is not None else rel.cantidad
        if Decimal(str(cantidad)) != Decimal('1'):
            raise ValidationError('La cantidad económica requiere revisión antes de ajustar el horario.')
        principal = next(e for e in linea['evidencia'] if e['origen'] == linea['fuente'])
        if linea['fuente'] == 'EGES':
            fila = (eges_por_id or {}).get(principal['fila_id'])
            if fila is None:
                fila = EgesRow.objects.get(pk=principal['fila_id'])
            if Decimal(str(fila.cantidad or 0)) != Decimal(str(cantidad)):
                raise ValidationError('La cantidad EGES no coincide con la cantidad liquidable.')
            horario, motivo = horario_residente_por_hora_inicio_eges(
                fila, eco_con_respaldo_confirmado=rel.estudio.tipo == 'ECO')
            fecha, hora = fila.fecha_turno, fila.hora_turno
            origen = 'EGES'
        else:
            fila = (netterm_por_id or {}).get(principal['fila_id'])
            if fila is None:
                fila = NettermFila.objects.get(pk=principal['fila_id'])
            fecha = fila.fecha_realizacion
            hora = fila.normalizados_json.get('hora_realizacion')
            try:
                hora = hora if isinstance(hora, time) else parse_time(hora) if isinstance(hora, str) else None
            except ValueError:
                hora = None
            if not fecha or not hora or hora.tzinfo:
                raise ValidationError('Netterm no tiene fecha y hora de realización local confiables.')
            horario = ('INTRA' if fecha.weekday() < 5 and not es_fecha_feriado_liquidacion(fecha)
                       and time(8) <= hora < time(17) else 'EXTRA')
            motivo, origen = 'Fecha y hora de realización Netterm.', 'NETTERM'
        if horario not in {'INTRA', 'EXTRA'}:
            raise ValidationError(motivo)
        if fecha != registro.fecha_del_informe:
            raise ValidationError(f'La fecha de la práctica en {origen} ({fecha:%d/%m/%Y}) difiere '
                                  f'de la fecha del informe ({registro.fecha_del_informe:%d/%m/%Y}); requiere validación.')
        horarios.add(horario)
        fuentes.append({'linea_id': rel.pk, 'origen': origen, 'fila_id': fila.pk,
                        'fecha': fecha.isoformat(), 'hora': hora.isoformat(), 'motivo': motivo,
                        'horario': horario, 'firma_respaldo': linea['firma_validacion'],
                        'cantidad': str(cantidad), 'contexto': rel.contexto, 'estudio_id': rel.estudio_id})
    if not fuentes or len(horarios) != 1:
        raise ValidationError('No hay un horario único para las prácticas descontables del registro.')
    return {'fuentes': fuentes, 'horario': horarios.pop(), 'profesional_id': registro.medico_id,
            'produccion_id': produccion.pk, 'registro_id': registro.pk}


def construir_plan_horario_consolidado(*, registro_id, produccion_id, usuario, _preview=None):
    _permiso(usuario, lectura=True)
    registro = RegistroEstudiosPorMedico.objects.select_related('medico', 'sesion_contable').get(pk=registro_id)
    if registro.sesion_contable.estado not in {'ABIERTA', 'REVISION'}:
        raise ValidationError('La sesión debe estar abierta o en revisión.')
    if registro.ajustes_horario_consolidado.filter(revertido=False).exists():
        raise ValidationError('Revertí el ajuste consolidado vigente antes de aplicar otro.')
    if registro.historial_horario_eges_residente.filter(accion='APLICAR', reversiones__isnull=True).exists():
        raise ValidationError('Revertí primero el ajuste horario EGES vigente.')
    produccion = ProduccionValidada.objects.defer('resultado_json', 'decisiones_json').filter(pk=produccion_id).first()
    if not produccion:
        raise ValidationError('La consolidación no existe o fue retirada.')
    evidencia = evidencia_horario(registro, produccion, preview=_preview)
    actual = registro.calcular_monto().quantize(Decimal('.01'))
    if actual != registro.monto_calculado:
        raise ValidationError('El monto guardado difiere del cálculo vigente; revisalo antes de aplicar.')
    anterior = registro.horario
    registro.horario = evidencia['horario']
    try:
        nuevo = registro.calcular_monto(horario_eges_residente_validado=True).quantize(Decimal('.01'))
    finally:
        registro.horario = anterior
    datos = {'evidencia': evidencia, 'horario_anterior': anterior, 'horario_nuevo': evidencia['horario'],
             'estado_registro': _estado_registro(registro),
             'monto_anterior': str(actual), 'monto_nuevo': str(nuevo),
             'modificacion': str(registro.fecha_modificacion), 'sesion_estado': registro.sesion_contable.estado}
    return {'registro': registro, 'produccion': produccion, 'datos': datos, 'firma': _firma(datos)}


@transaction.atomic
def aplicar_horario_consolidado(*, registro_id, produccion_id, firma, usuario, motivo,
                                _preview=None, _plan=None):
    _permiso(usuario)
    motivo = (motivo or '').strip()
    if not motivo or len(motivo) > 2000:
        raise ValidationError('Indicá un motivo de hasta 2000 caracteres.')
    if _plan is not None:
        if _plan['firma'] != firma:
            raise ValidationError('La propuesta cambió. Consultala nuevamente antes de confirmar.')
        return aplicar_plan_horario_validado(plan=_plan, usuario=usuario, motivo=motivo)
    registro = RegistroEstudiosPorMedico.objects.get(pk=registro_id)
    SesionContable.objects.select_for_update().get(pk=registro.sesion_contable_id)
    RegistroEstudiosPorMedico.objects.select_for_update().get(pk=registro_id)
    produccion = ProduccionValidada.all_objects.select_for_update().filter(pk=produccion_id).first()
    if not produccion or produccion.retirado:
        raise ValidationError('La consolidación fue retirada o ya no está disponible.')
    list(RegistroEstudio.objects.select_for_update().filter(registro_id=registro_id))
    plan = construir_plan_horario_consolidado(registro_id=registro_id, produccion_id=produccion_id, usuario=usuario, _preview=_preview)
    fuentes = plan['datos']['evidencia']['fuentes']
    list(EgesRow.objects.select_for_update().filter(pk__in=[f['fila_id'] for f in fuentes if f['origen'] == 'EGES']))
    list(NettermFila.objects.select_for_update().filter(pk__in=[f['fila_id'] for f in fuentes if f['origen'] == 'NETTERM']))
    plan = construir_plan_horario_consolidado(registro_id=registro_id, produccion_id=produccion_id, usuario=usuario, _preview=_preview)
    if plan['firma'] != firma:
        raise ValidationError('La propuesta cambió. Consultala nuevamente antes de confirmar.')
    datos, registro = plan['datos'], plan['registro']
    evento = AjusteHorarioConsolidado.objects.create(
        registro=registro, produccion=plan['produccion'], snapshot_json=datos,
        horario_anterior=datos['horario_anterior'], horario_nuevo=datos['horario_nuevo'],
        monto_anterior=datos['monto_anterior'], monto_nuevo=datos['monto_nuevo'], motivo=motivo, realizado_por=usuario)
    registro.horario, registro.monto_calculado = evento.horario_nuevo, evento.monto_nuevo
    registro.modificado_por, registro.fecha_modificacion = usuario, evento.fecha
    registro.motivo_modificacion = 'Horario desde producción consolidada: ' + motivo
    registro.save(update_fields=['horario', 'monto_calculado', 'modificado_por', 'fecha_modificacion', 'motivo_modificacion'])
    return evento


def aplicar_plan_horario_validado(*, plan, usuario, motivo):
    """Aplica un plan ya verificado dentro de la transacción del lote externo."""
    datos, registro, produccion = plan['datos'], plan['registro'], plan['produccion']
    evento = AjusteHorarioConsolidado.objects.create(
        registro=registro,
        produccion=produccion,
        snapshot_json=datos,
        horario_anterior=datos['horario_anterior'],
        horario_nuevo=datos['horario_nuevo'],
        monto_anterior=datos['monto_anterior'],
        monto_nuevo=datos['monto_nuevo'],
        motivo=motivo,
        realizado_por=usuario,
    )
    registro.horario = evento.horario_nuevo
    registro.monto_calculado = evento.monto_nuevo
    registro.modificado_por = usuario
    registro.fecha_modificacion = evento.fecha
    registro.motivo_modificacion = 'Horario desde producción consolidada: ' + motivo
    registro.save(update_fields=[
        'horario',
        'monto_calculado',
        'modificado_por',
        'fecha_modificacion',
        'motivo_modificacion',
    ])
    return evento


def ajuste_consolidado_vigente(registro):
    evento = registro.ajustes_horario_consolidado.filter(revertido=False).select_related('produccion').defer(
        'produccion__resultado_json', 'produccion__decisiones_json').first()
    if not evento or evento.produccion.retirado or registro.horario != evento.horario_nuevo:
        return False
    if registro.fecha_modificacion and registro.fecha_modificacion > evento.fecha:
        return False
    if _estado_registro(registro) != evento.snapshot_json.get('estado_registro'):
        return False
    try:
        return evidencia_horario(registro, evento.produccion) == evento.snapshot_json.get('evidencia')
    except (ValidationError, EgesRow.DoesNotExist, NettermFila.DoesNotExist):
        return False


@transaction.atomic
def revertir_horario_consolidado(*, evento_id, usuario, motivo):
    _permiso(usuario)
    motivo = (motivo or '').strip()
    if not motivo or len(motivo) > 2000:
        raise ValidationError('Indicá un motivo de hasta 2000 caracteres.')
    previo = AjusteHorarioConsolidado.objects.get(pk=evento_id)
    registro = RegistroEstudiosPorMedico.objects.get(pk=previo.registro_id)
    SesionContable.objects.select_for_update().get(pk=registro.sesion_contable_id)
    registro = RegistroEstudiosPorMedico.objects.select_for_update().get(pk=registro.pk)
    evento = AjusteHorarioConsolidado.objects.select_for_update().get(pk=evento_id)
    list(RegistroEstudio.objects.select_for_update().filter(registro_id=registro.pk))
    validar_reversion_consolidada(evento, registro)
    evento.revertido = True
    evento.reversion_json = {'motivo': motivo, 'usuario_id': usuario.pk, 'fecha': timezone.now().isoformat()}
    evento.save(update_fields=['revertido', 'reversion_json'])
    registro.horario, registro.monto_calculado = evento.horario_anterior, evento.monto_anterior
    registro.modificado_por, registro.fecha_modificacion = usuario, timezone.now()
    registro.motivo_modificacion = 'Reversión de horario consolidado: ' + motivo
    registro.save(update_fields=['horario', 'monto_calculado', 'modificado_por', 'fecha_modificacion', 'motivo_modificacion'])
    return evento
