"""
Signals de la app consultorios.

Genera automáticamente TareaAgendaEGES cuando ocurren eventos relevantes:
  - BloqueHorario creado (ACTIVO)       → HABILITAR
  - BloqueHorario desactivado/pausado   → DESHABILITAR
  - BloqueHorario modificado (profesional o franja) → REASIGNAR / HABILITAR
  - AusenciaCobertura sin cobertura confirmada → DESHABILITAR (para la fecha puntual)
  - AusenciaCobertura con cobertura confirmada → REASIGNAR
  - Cobertura cancelada (CANCELADA tras CONFIRMADA) → DESHABILITAR
"""

from datetime import timedelta

from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from .residencia_mail import avisar_asignacion

from .models import (
    AccionEGES,
    AusenciaCobertura,
    BloqueHorario,
    EstadoAusenciaCobertura,
    EstadoBloque,
    EstadoTareaEGES,
    FrecuenciaBloque,
    OrigenTareaEGES,
    TareaAgendaEGES,
)


def _crear_tarea(accion, origen, bloque, fecha_afectada=None, fecha_desde=None,
                 fecha_hasta=None, notas='', profesional_interno=None, profesional_externo=None):
    """Helper interno: crea una TareaAgendaEGES sin duplicados por (accion, origen, consultorio, fecha)."""
    TareaAgendaEGES.objects.create(
        accion=accion,
        origen=origen,
        consultorio=bloque.consultorio,
        profesional_interno=profesional_interno if profesional_interno is not None else bloque.profesional_interno,
        profesional_externo=profesional_externo if profesional_externo is not None else bloque.profesional_externo,
        fecha_afectada=fecha_afectada,
        fecha_desde=fecha_desde,
        fecha_hasta=fecha_hasta,
        hora_inicio=bloque.hora_inicio,
        hora_fin=bloque.hora_fin,
        notas=notas,
    )


# ---------------------------------------------------------------------------
# BloqueHorario
# ---------------------------------------------------------------------------

def _avisar_bloque_residente(bloque):
    fecha = bloque.fecha_inicio_vigencia
    fecha = fecha + timedelta(days=(bloque.dia_semana - fecha.weekday()) % 7)
    if bloque.frecuencia == FrecuenciaBloque.QUINCENAL and bloque.fecha_referencia_recurrencia:
        fecha = bloque.fecha_referencia_recurrencia
    if bloque.fecha_fin_vigencia and fecha > bloque.fecha_fin_vigencia:
        return
    detalle = ''
    if bloque.fecha_fin_vigencia != fecha:
        detalle = f' Repite: {bloque.get_frecuencia_display().lower()}.'
        if bloque.fecha_fin_vigencia:
            detalle += f' Hasta el {bloque.fecha_fin_vigencia:%d/%m/%Y}.'
    avisar_asignacion(bloque.profesional_interno or bloque.profesional_asignado_temporal,
                      fecha, bloque.consultorio, bloque.hora_inicio, bloque.hora_fin, detalle=detalle)


# Estado previo del bloque (capturado en pre_save para comparar en post_save)
_bloque_estado_previo = {}


@receiver(pre_save, sender=BloqueHorario)
def capturar_estado_previo_bloque(sender, instance, **kwargs):
    """Guarda el estado anterior del bloque antes de guardar para comparación."""
    if instance.pk:
        try:
            previo = BloqueHorario.objects.get(pk=instance.pk)
            _bloque_estado_previo[instance.pk] = {
                'estado': previo.estado,
                'profesional_interno_id': previo.profesional_interno_id,
                'profesional_externo_id': previo.profesional_externo_id,
                'hora_inicio': previo.hora_inicio,
                'hora_fin': previo.hora_fin,
            }
        except BloqueHorario.DoesNotExist:
            pass


@receiver(post_save, sender=BloqueHorario)
def bloque_horario_post_save(sender, instance, created, **kwargs):
    """Genera TareaAgendaEGES según el tipo de cambio en el bloque."""

    if created:
        # Bloque nuevo activo → habilitar agenda en EGES
        if instance.estado == EstadoBloque.ACTIVO:
            frecuencia = instance.get_frecuencia_display()
            referencia = ''
            if instance.frecuencia == FrecuenciaBloque.QUINCENAL:
                ancla = instance.fecha_referencia_recurrencia or instance.fecha_inicio_vigencia
                referencia = f' Referencia quincenal: {ancla:%d/%m/%Y}.'
            _crear_tarea(
                accion=AccionEGES.HABILITAR,
                origen=OrigenTareaEGES.BLOQUE_NUEVO,
                bloque=instance,
                fecha_desde=instance.fecha_inicio_vigencia,
                fecha_hasta=instance.fecha_fin_vigencia,
                notas=f'{instance.get_dia_semana_display()} | Frecuencia: {frecuencia}.{referencia}',
            )
            _avisar_bloque_residente(instance)
        return

    previo = _bloque_estado_previo.pop(instance.pk, None)
    if previo is None:
        return

    estado_anterior = previo['estado']
    estado_nuevo = instance.estado

    # Bloque desactivado o pausado desde ACTIVO
    if estado_anterior == EstadoBloque.ACTIVO and estado_nuevo in (EstadoBloque.PAUSADO, EstadoBloque.FINALIZADO):
        _crear_tarea(
            accion=AccionEGES.DESHABILITAR,
            origen=OrigenTareaEGES.BLOQUE_DESACTIVADO,
            bloque=instance,
            notas=(
                f'Bloque {instance.get_estado_display().lower()}: {instance.get_dia_semana_display()} '
                f'{instance.hora_inicio.strftime("%H:%M")}-{instance.hora_fin.strftime("%H:%M")}. '
                f'Deshabilitar agenda de {instance.nombre_profesional()} en EGES.'
            ),
        )
        return

    # Bloque reactivado desde PAUSADO/FINALIZADO
    if estado_anterior != EstadoBloque.ACTIVO and estado_nuevo == EstadoBloque.ACTIVO:
        _crear_tarea(
            accion=AccionEGES.HABILITAR,
            origen=OrigenTareaEGES.BLOQUE_MODIFICADO,
            bloque=instance,
            notas=(
                f'Bloque reactivado: {instance.get_dia_semana_display()} '
                f'{instance.hora_inicio.strftime("%H:%M")}-{instance.hora_fin.strftime("%H:%M")}. '
                f'Habilitar agenda de {instance.nombre_profesional()} en EGES.'
            ),
        )
        _avisar_bloque_residente(instance)
        return

    # Bloque activo con cambio de profesional
    if estado_nuevo == EstadoBloque.ACTIVO:
        profesional_cambio = (
            previo['profesional_interno_id'] != instance.profesional_interno_id
            or previo['profesional_externo_id'] != instance.profesional_externo_id
        )
        horario_cambio = (
            previo['hora_inicio'] != instance.hora_inicio
            or previo['hora_fin'] != instance.hora_fin
        )

        if profesional_cambio or horario_cambio:
            _avisar_bloque_residente(instance)
            _crear_tarea(
                accion=AccionEGES.REASIGNAR,
                origen=OrigenTareaEGES.BLOQUE_MODIFICADO,
                bloque=instance,
                notas=(
                    f'Bloque modificado: {instance.get_dia_semana_display()} '
                    f'{instance.hora_inicio.strftime("%H:%M")}-{instance.hora_fin.strftime("%H:%M")}. '
                    f'Actualizar agenda en EGES para {instance.nombre_profesional()}.'
                ),
            )


# ---------------------------------------------------------------------------
# AusenciaCobertura
# ---------------------------------------------------------------------------

@receiver(pre_save, sender=AusenciaCobertura)
def capturar_estado_previo_ausencia(sender, instance, **kwargs):
    if instance.pk:
        try:
            previo = AusenciaCobertura.objects.get(pk=instance.pk)
            instance._estado_previo_ausencia = {
                'estado': previo.estado,
                'residente_asignado_id': previo.residente_asignado_id,
            }
        except AusenciaCobertura.DoesNotExist:
            pass


@receiver(post_save, sender=AusenciaCobertura)
def ausencia_post_save(sender, instance, created, **kwargs):
    """
    Genera tareas EGES según la transición de estado de la ausencia.

    REPORTADA (sin cobertura)  → DESHABILITAR para la fecha afectada
    CONFIRMADA (con cobertura) → REASIGNAR al residente que cubre
    CANCELADA (desde CONFIRMADA) → DESHABILITAR (vuelve a quedar sin profesional)
    """
    bloque = instance.bloque

    if created and (instance.estado == EstadoAusenciaCobertura.CANCELADA or instance.archivado_prueba_en):
        return
    if created:
        # Ausencia recién reportada sin cobertura aún
        _crear_tarea(
            accion=AccionEGES.DESHABILITAR,
            origen=OrigenTareaEGES.AUSENCIA_SIN_COBERTURA,
            bloque=bloque,
            fecha_afectada=instance.fecha_ausencia,
            notas=(
                f'Ausencia reportada: {instance.nombre_profesional_ausente()} — '
                f'{instance.fecha_ausencia}. '
                f'Deshabilitar agenda en EGES hasta confirmar cobertura.'
            ),
            profesional_interno=instance.profesional_ausente_interno,
            profesional_externo=instance.profesional_ausente_externo,
        )
        return

    previo = getattr(instance, "_estado_previo_ausencia", None)
    if previo is None:
        return

    estado_anterior = previo['estado']
    estado_nuevo = instance.estado

    if (estado_anterior == EstadoAusenciaCobertura.CANCELADA
            and estado_nuevo in (EstadoAusenciaCobertura.REPORTADA, EstadoAusenciaCobertura.PROPUESTA,
                                 EstadoAusenciaCobertura.SIN_COBERTURA)
            and not instance.archivado_prueba_en):
        pendiente = TareaAgendaEGES.objects.filter(
            accion=AccionEGES.DESHABILITAR, origen=OrigenTareaEGES.AUSENCIA_SIN_COBERTURA,
            estado=EstadoTareaEGES.PENDIENTE, archivado_prueba_en__isnull=True,
            consultorio=bloque.consultorio, fecha_afectada=instance.fecha_ausencia,
            hora_inicio=bloque.hora_inicio, hora_fin=bloque.hora_fin,
            profesional_interno=instance.profesional_ausente_interno or bloque.profesional_interno,
            profesional_externo=instance.profesional_ausente_externo or bloque.profesional_externo,
        ).exists()
        if not pendiente:
            _crear_tarea(
                accion=AccionEGES.DESHABILITAR,
                origen=OrigenTareaEGES.AUSENCIA_SIN_COBERTURA,
                bloque=bloque, fecha_afectada=instance.fecha_ausencia,
                notas='Ausencia reactivada. Revisar la agenda en EGeS hasta confirmar cobertura.',
                profesional_interno=instance.profesional_ausente_interno,
                profesional_externo=instance.profesional_ausente_externo,
            )

    # Cobertura confirmada
    if (
        estado_anterior != EstadoAusenciaCobertura.CONFIRMADA
        and estado_nuevo == EstadoAusenciaCobertura.CONFIRMADA
        and (instance.residente_asignado_id or instance.reemplazo_interno_id or instance.reemplazo_externo_id)
    ):
        pendientes = TareaAgendaEGES.objects.filter(
            archivado_prueba_en__isnull=True,
            estado=EstadoTareaEGES.PENDIENTE,
            accion=AccionEGES.DESHABILITAR,
            origen=OrigenTareaEGES.AUSENCIA_SIN_COBERTURA,
            consultorio_id=bloque.consultorio_id,
            fecha_afectada=instance.fecha_ausencia,
            hora_inicio=bloque.hora_inicio,
            hora_fin=bloque.hora_fin,
            profesional_interno_id=instance.profesional_ausente_interno_id,
            profesional_externo_id=instance.profesional_ausente_externo_id,
        )
        notas = (
            f'{instance.nombre_reemplazo()} '
            f'cubre a {instance.nombre_profesional_ausente()} el {instance.fecha_ausencia:%d/%m/%Y}. '
            'Reasignar en EGES y verificar que la agenda del reemplazo quede habilitada.'
        )
        avisar_asignacion(instance.residente_asignado or instance.reemplazo_interno,
                          instance.fecha_ausencia, bloque.consultorio,
                          bloque.hora_inicio, bloque.hora_fin, cobertura=True)
        # Una sola instrucción vigente. Una tarea ya ejecutada conserva su historial.
        actualizadas = pendientes.update(
            accion=AccionEGES.REASIGNAR,
            origen=OrigenTareaEGES.AUSENCIA_CON_COBERTURA,
            profesional_interno_id=instance.residente_asignado_id or instance.reemplazo_interno_id,
            profesional_externo_id=instance.reemplazo_externo_id,
            fecha_desde=None,
            fecha_hasta=None,
            notas=notas,
        )
        if not actualizadas:
            TareaAgendaEGES.objects.create(
                accion=AccionEGES.REASIGNAR,
                origen=OrigenTareaEGES.AUSENCIA_CON_COBERTURA,
                consultorio_id=bloque.consultorio_id,
                fecha_afectada=instance.fecha_ausencia,
                hora_inicio=bloque.hora_inicio,
                hora_fin=bloque.hora_fin,
                profesional_interno_id=instance.residente_asignado_id or instance.reemplazo_interno_id,
                profesional_externo_id=instance.reemplazo_externo_id,
                notas=notas,
            )

    # Cobertura cancelada
    elif (
        estado_anterior == EstadoAusenciaCobertura.CONFIRMADA
        and estado_nuevo == EstadoAusenciaCobertura.CANCELADA
    ):
        _crear_tarea(
            accion=AccionEGES.DESHABILITAR,
            origen=OrigenTareaEGES.COBERTURA_CANCELADA,
            bloque=bloque,
            fecha_afectada=instance.fecha_ausencia,
            notas=(
                f'Cobertura cancelada para {instance.fecha_ausencia}. '
                f'Deshabilitar agenda en EGES (sin cobertura activa).'
            ),
            profesional_interno=instance.profesional_ausente_interno,
            profesional_externo=instance.profesional_ausente_externo,
        )
