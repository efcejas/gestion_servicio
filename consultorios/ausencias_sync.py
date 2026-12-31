import logging

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import AccionEGES, EstadoAusenciaCobertura, EstadoTareaEGES, OrigenTareaEGES, TareaAgendaEGES
from .residencia_models import FranjaResidencia


logger = logging.getLogger(__name__)


_EVENTO_AUSENCIA = 'AUSENCIA_PENDIENTE_COBERTURA'
_EVENTO_CANCELACION = 'AUSENCIA_CANCELADA_RESTAURADA'
_NOTA_REVISION_CANCELACION = (
    'Ausencia cancelada: no se pudo restaurar automáticamente el estado anterior. '
    'Revisar esta agenda y su tarea EGeS antes de cualquier nueva acción.'
)


def _snapshot_tarea(tarea):
    if not tarea:
        return None
    return {
        'id': tarea.pk,
        'accion': tarea.accion,
        'origen': tarea.origen,
        'estado': tarea.estado,
        'notas': tarea.notas,
        'profesional_interno_id': tarea.profesional_interno_id,
        'profesional_externo_id': tarea.profesional_externo_id,
        'fecha_desde': tarea.fecha_desde.isoformat() if tarea.fecha_desde else None,
        'fecha_hasta': tarea.fecha_hasta.isoformat() if tarea.fecha_hasta else None,
        'ejecutado_por_id': tarea.ejecutado_por_id,
        'fecha_ejecucion': tarea.fecha_ejecucion.isoformat() if tarea.fecha_ejecucion else None,
        'notas_ejecucion': tarea.notas_ejecucion,
    }


def _snapshot_franja(franja, tarea):
    return {
        'estado': franja.estado,
        'tarea_eges_id': franja.tarea_eges_id,
        'tarea': _snapshot_tarea(tarea),
    }


def _ausencia_vigente_superpuesta(*, residente_id, desde, hasta, origen, origen_id, using):
    from control_guardias.models import AusenciaResidente
    from .models import AusenciaCobertura

    guardias = AusenciaResidente.objects.using(using).filter(
        residente_id=residente_id,
        fecha_inicio__lte=hasta,
        fecha_fin__gte=desde,
        cancelada=False,
    )
    if origen == 'GUARDIAS':
        guardias = guardias.exclude(pk=origen_id)
    coberturas = AusenciaCobertura.objects.using(using).filter(
        profesional_ausente_interno_id=residente_id,
        fecha_ausencia__range=(desde, hasta),
        archivado_prueba_en__isnull=True,
    ).exclude(estado=EstadoAusenciaCobertura.CANCELADA)
    if origen == 'CONSULTORIOS':
        coberturas = coberturas.exclude(pk=origen_id)
    return guardias.exists() or coberturas.exists()


def _evento_cancelable(franja, origen, origen_id):
    if not franja.historial:
        return None
    return next(
        (
            evento for evento in reversed(franja.historial)
            if evento.get('accion') == _EVENTO_AUSENCIA
            and any(
                afectacion.get('origen') == origen
                and afectacion.get('origen_id') == origen_id
                for afectacion in evento.get('afectaciones', [{
                    'origen': evento.get('origen'),
                    'origen_id': evento.get('origen_id'),
                }])
            )
        ),
        None,
    )


def _evento_sigue_vigente(franja, evento):
    return bool(franja.historial) and franja.historial[-1] is evento


def _marcar_revision_manual(tarea, using, franja):
    if not tarea:
        logger.warning(
            'No se pudo marcar revisión manual para la cancelación de la ocurrencia %s.',
            franja.pk,
        )
        return
    if _NOTA_REVISION_CANCELACION not in (tarea.notas or ''):
        tarea.notas = '\n'.join(filter(None, (tarea.notas, _NOTA_REVISION_CANCELACION)))
        tarea.save(using=using, update_fields=('notas',))


def reconciliar_cancelacion_ausencia(
    *, residente_id, desde, hasta, actor, origen, origen_id, using='default',
):
    franjas = FranjaResidencia.objects.using(using).select_for_update().filter(
        propuesta_aprobada__isnull=False,
        fecha__range=(desde, hasta),
    ).order_by('pk')
    for franja in franjas:
        evento = _evento_cancelable(franja, origen, origen_id)
        if not evento:
            continue
        if _ausencia_vigente_superpuesta(
            residente_id=residente_id, desde=franja.fecha, hasta=franja.fecha,
            origen=origen, origen_id=origen_id, using=using,
        ):
            continue
        ultimo = franja.historial[-1]
        if (
            ultimo.get('accion') == _EVENTO_CANCELACION
            and ultimo.get('origen') == origen
            and ultimo.get('origen_id') == origen_id
        ):
            continue
        if not _evento_sigue_vigente(franja, evento):
            _marcar_revision_manual(
                TareaAgendaEGES.objects.using(using).select_for_update().filter(
                    pk=franja.tarea_eges_id,
                ).first(),
                using,
                franja,
            )
            continue
        if not evento.get('antes'):
            _marcar_revision_manual(
                TareaAgendaEGES.objects.using(using).select_for_update().filter(
                    pk=franja.tarea_eges_id,
                ).first(),
                using,
                franja,
            )
            continue

        antes = evento['antes']
        tarea = TareaAgendaEGES.objects.using(using).select_for_update().filter(
            pk=franja.tarea_eges_id,
        ).first()
        tarea_anterior = TareaAgendaEGES.objects.using(using).select_for_update().filter(
            pk=antes.get('tarea_eges_id'),
        ).first()
        despues = evento.get('despues', {})
        tarea_creada_id = despues.get('tarea_creada_id')

        coincide_tarea_actual = tarea and tarea.pk == despues.get('tarea_eges_id')
        if coincide_tarea_actual:
            coincide_tarea_actual = (
                tarea.accion == despues.get('accion')
                and tarea.origen == despues.get('origen')
                and tarea.estado == despues.get('estado')
                and tarea.notas == despues.get('notas')
                and tarea.profesional_interno_id == despues.get('profesional_interno_id')
                and tarea.profesional_externo_id == despues.get('profesional_externo_id')
            )
        if not coincide_tarea_actual or (
            tarea_creada_id and tarea and tarea.estado != EstadoTareaEGES.PENDIENTE
        ):
            _marcar_revision_manual(tarea, using, franja)
            continue

        if tarea_creada_id:
            franja.tarea_eges = tarea_anterior
            franja.save(using=using, update_fields=('tarea_eges',))
            tarea.delete()
        elif tarea_anterior:
            esperado = antes.get('tarea') or {}
            tarea.accion = esperado.get('accion')
            tarea.origen = esperado.get('origen')
            tarea.estado = esperado.get('estado')
            tarea.notas = esperado.get('notas')
            tarea.profesional_interno_id = esperado.get('profesional_interno_id')
            tarea.profesional_externo_id = esperado.get('profesional_externo_id')
            tarea.ejecutado_por_id = esperado.get('ejecutado_por_id')
            tarea.fecha_ejecucion = esperado.get('fecha_ejecucion')
            tarea.notas_ejecucion = esperado.get('notas_ejecucion')
            tarea.save(using=using, update_fields=(
                'accion', 'origen', 'estado', 'notas', 'profesional_interno',
                'profesional_externo', 'ejecutado_por', 'fecha_ejecucion', 'notas_ejecucion',
            ))
            franja.tarea_eges = tarea

        franja.estado = antes.get('estado', 'CONFIRMADA')
        franja.historial = [*franja.historial, {
            'fecha': timezone.now().isoformat(),
            'usuario_id': actor.pk if actor else None,
            'usuario': actor.get_username() if actor else 'Actor no identificado',
            'accion': _EVENTO_CANCELACION,
            'origen': origen,
            'origen_id': origen_id,
            'ausencia_restaurada': evento['fecha'],
        }]
        franja.save(using=using, update_fields=('estado', 'historial', 'tarea_eges'))


def reconciliar_ausencia(*, residente_id, desde, hasta, actor, origen, origen_id, using='default'):
    franjas = FranjaResidencia.objects.using(using).select_for_update().filter(
        propuesta_aprobada__isnull=False,
        residente_nominal_id=residente_id,
        fecha__range=(desde, hasta),
    ).order_by('pk')
    for franja in franjas:
        if franja.estado == 'SIN_COBERTURA':
            evento = _evento_cancelable(
                franja, origen=origen, origen_id=origen_id,
            )
            if evento is None and franja.historial:
                evento = franja.historial[-1]
                if evento.get('accion') == _EVENTO_AUSENCIA:
                    afectaciones = evento.setdefault('afectaciones', [{
                        'origen': evento.get('origen'),
                        'origen_id': evento.get('origen_id'),
                    }])
                    nueva = {'origen': origen, 'origen_id': origen_id}
                    if nueva not in afectaciones:
                        afectaciones.append(nueva)
                        franja.save(using=using, update_fields=('historial',))
            continue
        if franja.estado != 'CONFIRMADA':
            continue
        tarea = None
        if franja.tarea_eges_id:
            tarea = TareaAgendaEGES.objects.using(using).select_for_update().get(pk=franja.tarea_eges_id)
        antes = _snapshot_franja(franja, tarea)
        if tarea and tarea.archivado_prueba_en:
            logger.error('La tarea %s de la ocurrencia %s está archivada.', tarea.pk, franja.pk)
            tarea = None
        if tarea and tarea.estado == EstadoTareaEGES.PENDIENTE:
            if tarea.accion == AccionEGES.HABILITAR:
                tarea.estado = EstadoTareaEGES.SUSPENDIDA
                tarea.notas = (
                    'Suspendida por ausencia. No confirmar la habilitación; si ya se realizó '
                    'en EGeS, informar a coordinación para revisar la agenda.'
                )
                tarea.save(using=using, update_fields=('estado', 'notas'))
            else:
                tarea.accion = AccionEGES.DESHABILITAR
                tarea.origen = OrigenTareaEGES.AUSENCIA_SIN_COBERTURA
                tarea.notas = (
                    'Ausencia del residente. Revisar la agenda en EGeS y dejarla sin '
                    'profesional hasta confirmar la cobertura. La instrucción anterior '
                    'estaba pendiente: verificar quién figura efectivamente en EGeS.'
                )
                tarea.save(using=using, update_fields=('accion', 'origen', 'notas'))
        elif tarea and tarea.estado == EstadoTareaEGES.EJECUTADO:
            tarea = TareaAgendaEGES.objects.using(using).create(
                accion=AccionEGES.DESHABILITAR, origen=OrigenTareaEGES.AUSENCIA_SIN_COBERTURA,
                consultorio_id=franja.consultorio_id, profesional_interno_id=residente_id,
                fecha_afectada=franja.fecha, hora_inicio=franja.inicio, hora_fin=franja.fin,
                creado_por=actor,
                notas='Ausencia del residente. Revisar y deshabilitar la agenda hasta confirmar cobertura.',
            )
            franja.tarea_eges = tarea
        elif not tarea:
            logger.error('La ocurrencia %s no tiene una tarea EGeS operativa.', franja.pk)
        franja.estado = 'SIN_COBERTURA'
        franja.historial = [*franja.historial, {
            'fecha': timezone.now().isoformat(),
            'usuario_id': actor.pk if actor else None,
            'usuario': actor.get_username() if actor else 'Actor no identificado',
            'accion': _EVENTO_AUSENCIA,
            'residente_id': residente_id,
            'origen': origen,
            'origen_id': origen_id,
            'afectaciones': [{'origen': origen, 'origen_id': origen_id}],
            'antes': antes,
        }]
        franja.save(using=using, update_fields=('estado', 'tarea_eges'))
        evento = franja.historial[-1]
        evento['despues'] = {
            'tarea_eges_id': franja.tarea_eges_id,
            'tarea_creada_id': franja.tarea_eges_id if franja.tarea_eges_id != antes.get('tarea_eges_id') else None,
            'accion': tarea.accion if tarea else None,
            'origen': tarea.origen if tarea else None,
            'estado': tarea.estado if tarea else None,
            'notas': tarea.notas if tarea else None,
            'profesional_interno_id': tarea.profesional_interno_id if tarea else None,
            'profesional_externo_id': tarea.profesional_externo_id if tarea else None,
        }
        franja.save(using=using, update_fields=('historial',))


def guardar_ausencia_guardias(ausencia, guardar, *args, **kwargs):
    campos = kwargs.get('update_fields')
    relevantes = {'residente', 'residente_id', 'fecha_inicio', 'fecha_fin', 'cancelada'}
    if ausencia.pk and campos is not None and not relevantes.intersection(campos):
        return guardar(*args, **kwargs)

    modelo = type(ausencia)
    using = kwargs.get('using') or ausencia._state.db or 'default'
    with transaction.atomic(using=using):
        anterior = None
        if ausencia.pk:
            anterior = modelo.objects.using(using).filter(pk=ausencia.pk).values(
                'residente_id', 'fecha_inicio', 'fecha_fin', 'cancelada',
            ).first()
        ids = {ausencia.residente_id}
        if anterior:
            ids.add(anterior['residente_id'])
        list(get_user_model().objects.using(using).select_for_update().filter(
            pk__in=ids,
        ).order_by('pk').values_list('pk', flat=True))
        if anterior:
            actual = modelo.objects.using(using).select_for_update().get(pk=ausencia.pk)
            if actual.residente_id not in ids:
                raise ValidationError('La ausencia cambió simultáneamente. Volvé a intentarlo.')
        resultado = guardar(*args, **kwargs)
        vigente = modelo.objects.using(using).get(pk=ausencia.pk)
        if not vigente.cancelada:
            if anterior and (
                anterior['residente_id'] != vigente.residente_id
                or anterior['fecha_inicio'] != vigente.fecha_inicio
                or anterior['fecha_fin'] != vigente.fecha_fin
            ):
                reconciliar_cancelacion_ausencia(
                    residente_id=anterior['residente_id'],
                    desde=anterior['fecha_inicio'],
                    hasta=anterior['fecha_fin'],
                    actor=getattr(ausencia, '_actor_ausencia', None),
                    origen='GUARDIAS',
                    origen_id=vigente.pk,
                    using=using,
                )
            reconciliar_ausencia(
                residente_id=vigente.residente_id, desde=vigente.fecha_inicio, hasta=vigente.fecha_fin,
                actor=getattr(ausencia, '_actor_ausencia', None), origen='GUARDIAS', origen_id=vigente.pk,
                using=using,
            )
        elif anterior and not anterior['cancelada']:
            reconciliar_cancelacion_ausencia(
                residente_id=anterior['residente_id'],
                desde=anterior['fecha_inicio'],
                hasta=anterior['fecha_fin'],
                actor=getattr(ausencia, '_actor_ausencia', None),
                origen='GUARDIAS',
                origen_id=vigente.pk,
                using=using,
            )
        return resultado


def guardar_ausencia_cobertura(ausencia, guardar, *args, **kwargs):
    creando = ausencia._state.adding
    campos = kwargs.get('update_fields')
    relevantes = {'profesional_ausente_interno', 'profesional_ausente_interno_id',
                  'fecha_ausencia', 'estado', 'archivado_prueba_en'}
    if ausencia.pk and campos is not None and not relevantes.intersection(campos):
        return guardar(*args, **kwargs)
    if not ausencia.pk and (
        ausencia.estado == EstadoAusenciaCobertura.CANCELADA
        or ausencia.archivado_prueba_en or not ausencia.profesional_ausente_interno_id
    ):
        return guardar(*args, **kwargs)

    modelo = type(ausencia)
    using = kwargs.get('using') or ausencia._state.db or 'default'
    with transaction.atomic(using=using):
        anterior = None
        if ausencia.pk:
            anterior = modelo.objects.using(using).filter(pk=ausencia.pk).values(
                'profesional_ausente_interno_id', 'fecha_ausencia',
            ).first()
        ids = {ausencia.profesional_ausente_interno_id}
        if anterior:
            ids.add(anterior['profesional_ausente_interno_id'])
        list(get_user_model().objects.using(using).select_for_update().filter(
            pk__in=ids,
        ).order_by('pk').values_list('pk', flat=True))
        if ausencia.pk:
            actual = modelo.objects.using(using).select_for_update().get(pk=ausencia.pk)
            if actual.profesional_ausente_interno_id and actual.profesional_ausente_interno_id not in ids:
                raise ValidationError('La ausencia cambió simultáneamente. Volvé a intentarlo.')
        resultado = guardar(*args, **kwargs)
        vigente = modelo.objects.using(using).get(pk=ausencia.pk)
        if (vigente.estado != EstadoAusenciaCobertura.CANCELADA and not vigente.archivado_prueba_en
                and vigente.profesional_ausente_interno_id):
            if anterior and (
                anterior['profesional_ausente_interno_id'] != vigente.profesional_ausente_interno_id
                or anterior['fecha_ausencia'] != vigente.fecha_ausencia
            ):
                reconciliar_cancelacion_ausencia(
                    residente_id=anterior['profesional_ausente_interno_id'],
                    desde=anterior['fecha_ausencia'],
                    hasta=anterior['fecha_ausencia'],
                    actor=getattr(ausencia, '_actor_ausencia', None),
                    origen='CONSULTORIOS',
                    origen_id=vigente.pk,
                    using=using,
                )
            reconciliar_ausencia(
                residente_id=vigente.profesional_ausente_interno_id,
                desde=vigente.fecha_ausencia, hasta=vigente.fecha_ausencia,
                actor=getattr(ausencia, '_actor_ausencia', None) or (vigente.reportado_por if creando else None),
                origen='CONSULTORIOS', origen_id=vigente.pk, using=using,
            )
        elif vigente.estado == EstadoAusenciaCobertura.CANCELADA and (
            anterior and anterior['profesional_ausente_interno_id']
        ):
            reconciliar_cancelacion_ausencia(
                residente_id=anterior['profesional_ausente_interno_id'],
                desde=anterior['fecha_ausencia'],
                hasta=anterior['fecha_ausencia'],
                actor=getattr(ausencia, '_actor_ausencia', None),
                origen='CONSULTORIOS',
                origen_id=vigente.pk,
                using=using,
            )
        return resultado
