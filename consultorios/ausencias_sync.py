import logging

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import AccionEGES, EstadoAusenciaCobertura, EstadoTareaEGES, OrigenTareaEGES, TareaAgendaEGES
from .residencia_models import FranjaResidencia


logger = logging.getLogger(__name__)


def reconciliar_ausencia(*, residente_id, desde, hasta, actor, origen, origen_id, using='default'):
    franjas = FranjaResidencia.objects.using(using).select_for_update().filter(
        propuesta_aprobada__isnull=False,
        residente_nominal_id=residente_id,
        estado='CONFIRMADA',
        fecha__range=(desde, hasta),
    ).order_by('pk')
    for franja in franjas:
        tarea = None
        if franja.tarea_eges_id:
            tarea = TareaAgendaEGES.objects.using(using).select_for_update().get(pk=franja.tarea_eges_id)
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
            'accion': 'AUSENCIA_PENDIENTE_COBERTURA',
            'residente_id': residente_id,
            'origen': origen,
            'origen_id': origen_id,
        }]
        franja.save(using=using, update_fields=('estado', 'historial', 'tarea_eges'))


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
            reconciliar_ausencia(
                residente_id=vigente.residente_id, desde=vigente.fecha_inicio, hasta=vigente.fecha_fin,
                actor=getattr(ausencia, '_actor_ausencia', None), origen='GUARDIAS', origen_id=vigente.pk,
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
    if ausencia.pk and campos is not None and relevantes.intersection(campos) == {'estado'}:
        if ausencia.estado == EstadoAusenciaCobertura.CANCELADA:
            return guardar(*args, **kwargs)
        previo = modelo.objects.using(using).filter(pk=ausencia.pk).values_list('estado', flat=True).first()
        if previo != EstadoAusenciaCobertura.CANCELADA:
            return guardar(*args, **kwargs)

    with transaction.atomic(using=using):
        anterior = None
        if ausencia.pk:
            anterior = modelo.objects.using(using).filter(pk=ausencia.pk).values_list(
                'profesional_ausente_interno_id', flat=True,
            ).first()
        ids = {ausencia.profesional_ausente_interno_id}
        if anterior:
            ids.add(anterior)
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
            reconciliar_ausencia(
                residente_id=vigente.profesional_ausente_interno_id,
                desde=vigente.fecha_ausencia, hasta=vigente.fecha_ausencia,
                actor=getattr(ausencia, '_actor_ausencia', None) or (vigente.reportado_por if creando else None),
                origen='CONSULTORIOS', origen_id=vigente.pk, using=using,
            )
        return resultado
