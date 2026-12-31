from calendar import monthrange
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import (
    AccionEGES, AusenciaCobertura, BloqueHorario, Consultorio, EstadoAusenciaCobertura, ExcepcionBloque,
    EstadoTareaEGES, FrecuenciaBloque, OrigenTareaEGES, TareaAgendaEGES,
)
from .permisos import es_referente_consultorios
from .residencia_mail import avisar_asignacion
from .residencia_models import FranjaResidencia, PropuestaBloqueResidencia, PublicacionResidencia
from .services import ocurrencia_gestionable, residente_disponible_para_reutilizacion


def prioridad_de_aprobacion(propuesta):
    for entrada in reversed(propuesta.historial):
        if entrada.get('accion') == 'APROBADA':
            return entrada.get('prioridad')
    return None


def plan_del_mes(mes, usuario, *, referente, administracion):
    inicio = mes.replace(day=1)
    fin = inicio.replace(day=monthrange(inicio.year, inicio.month)[1])
    propuestas = list(PropuestaBloqueResidencia.objects.filter(
        estado='APROBADA', bloque_aprobado__isnull=False, fecha__lte=fin,
    ).filter(
        Q(bloque_aprobado__fecha_fin_vigencia__isnull=True)
        | Q(bloque_aprobado__fecha_fin_vigencia__gte=inicio)
        | Q(ocurrencias__fecha__range=(inicio, fin))
    ).select_related('bloque_aprobado__consultorio', 'consultorio').distinct())
    ids = [p.bloque_aprobado_id for p in propuestas]
    franjas = {
        (f.reserva_aprobada_id, f.fecha): f for f in FranjaResidencia.objects.filter(
            reserva_aprobada_id__in=ids, propuesta_aprobada__isnull=False, fecha__range=(inicio, fin),
        ).select_related('residente_nominal', 'publicacion')
    }
    canceladas = set(ExcepcionBloque.objects.filter(
        bloque_id__in=ids, fecha__range=(inicio, fin),
    ).values_list('bloque_id', 'fecha'))
    ausencias = set(AusenciaCobertura.objects.filter(
        bloque_id__in=ids, fecha_ausencia__range=(inicio, fin), archivado_prueba_en__isnull=True,
    ).exclude(estado=EstadoAusenciaCobertura.CANCELADA).values_list('bloque_id', 'fecha_ausencia'))
    anio_usuario = str(getattr(usuario, 'anio_residencia', '')).upper().removeprefix('R')
    candidatos = {}
    if referente:
        for residente in get_user_model().objects.filter(
            is_active=True, rol='medico_residente', estado_residencia='ACTIVO',
        ).order_by('last_name', 'first_name', 'username'):
            anio = str(residente.anio_residencia).upper().removeprefix('R')
            if anio in ('1', '2', '3', '4'):
                candidatos.setdefault(int(anio), []).append(residente)
    filas = []
    for p in propuestas:
        bloque = p.bloque_aprobado
        fecha = inicio + timedelta(days=(p.fecha.weekday() - inicio.weekday()) % 7)
        while fecha <= fin:
            franja = franjas.get((bloque.pk, fecha))
            if franja and franja.propuesta_aprobada_id != p.pk:
                fecha += timedelta(days=7)
                continue
            try:
                validar_reserva(p, bloque, fecha, verificar_incidencias=False)
                vigente = (bloque.pk, fecha) not in canceladas | ausencias
            except ValidationError:
                vigente = False
            if not vigente and not franja:
                fecha += timedelta(days=7)
                continue
            anio = franja.anio if franja else p.anio
            if not (referente or administracion) and str(anio) != anio_usuario:
                fecha += timedelta(days=7)
                continue
            editable = vigente and fecha >= timezone.localdate() and (
                not franja or (not franja.publicacion.cerrada_en
                               and franja.estado in ('RESERVADA', 'CONFIRMADA', 'SIN_COBERTURA'))
            )
            filas.append({
                'propuesta': p, 'bloque': bloque, 'fecha': fecha, 'franja': franja,
                'anio': anio, 'vigente': vigente, 'editable': editable,
                'candidatos': candidatos.get(anio, []),
                'puede_tomar': bool(editable and not (referente or administracion) and anio
                                    and (not franja or (
                                        franja.estado in ('RESERVADA', 'SIN_COBERTURA')
                                        and franja.publicacion.plazo >= timezone.localdate()
                                    ))),
            })
            fecha += timedelta(days=7)
    return sorted(filas, key=lambda fila: (fila['fecha'], fila['bloque'].hora_inicio, fila['bloque'].consultorio.nombre))


def validar_reserva(propuesta, bloque, fecha, *, verificar_incidencias=True):
    prioridad = prioridad_de_aprobacion(propuesta)
    if (propuesta.estado != 'APROBADA' or propuesta.bloque_aprobado_id != bloque.pk
            or prioridad not in ('BLANDO', 'DURO') or bloque.prioridad_residencia != prioridad
            or bloque.consultorio_id != propuesta.consultorio_id
            or bloque.tipo_titular != (f'R{propuesta.anio}' if propuesta.anio else 'RESIDENTE')
            or bloque.profesional_interno_id or bloque.profesional_externo_id
            or bloque.profesional_asignado_temporal_id
            or (bloque.hora_inicio, bloque.hora_fin, bloque.tipo_actividad)
            != (propuesta.inicio, propuesta.fin, propuesta.practica)
            or fecha < propuesta.fecha or fecha.weekday() != bloque.dia_semana
            or not bloque.esta_vigente(fecha)):
        raise ValidationError('La reserva aprobada cambió o no está vigente para esa fecha.')
    if not propuesta.bloque_original_id:
        frecuencia = FrecuenciaBloque.QUINCENAL if propuesta.frecuencia == 'QUINCENAL' else FrecuenciaBloque.SEMANAL
        fin = propuesta.fecha if propuesta.frecuencia == 'UNICA' else propuesta.fecha_fin
        if (bloque.fecha_inicio_vigencia != propuesta.fecha or bloque.fecha_fin_vigencia != fin
                or bloque.frecuencia != frecuencia
                or (frecuencia == FrecuenciaBloque.QUINCENAL
                    and bloque.fecha_referencia_recurrencia != propuesta.fecha)):
            raise ValidationError('La vigencia o frecuencia aprobada cambió.')
    if verificar_incidencias:
        if not ocurrencia_gestionable(bloque, fecha):
            raise ValidationError('La ocurrencia está cancelada.')
        if AusenciaCobertura.objects.filter(
            bloque=bloque, fecha_ausencia=fecha, archivado_prueba_en__isnull=True,
        ).exclude(estado=EstadoAusenciaCobertura.CANCELADA).exists():
            raise ValidationError('La ocurrencia tiene una ausencia que debe resolverse primero.')
    return prioridad


def _registrar(franja, usuario, accion, detalle):
    franja.historial = [*franja.historial, {
        'fecha': timezone.now().isoformat(), 'usuario_id': usuario.pk,
        'usuario': usuario.get_username(), 'accion': accion, **detalle,
    }]


def _actualizar_tarea(franja, residente, usuario):
    tarea = None
    if franja.tarea_eges_id:
        tarea = TareaAgendaEGES.objects.select_for_update().get(pk=franja.tarea_eges_id)
    notas = (
        f'Residencia: {franja.fecha:%d/%m/%Y}, R{franja.anio}. '
        f'Confirmar agenda de {residente.get_full_name() or residente.username}.'
    )
    if tarea and tarea.estado in (EstadoTareaEGES.PENDIENTE, EstadoTareaEGES.SUSPENDIDA) and not tarea.archivado_prueba_en:
        if tarea.estado == EstadoTareaEGES.SUSPENDIDA:
            tarea.estado = EstadoTareaEGES.PENDIENTE
        elif tarea.accion == AccionEGES.DESHABILITAR:
            tarea.accion = AccionEGES.REASIGNAR
            tarea.origen = OrigenTareaEGES.BLOQUE_MODIFICADO
        tarea.profesional_interno = residente
        tarea.notas = (
            notas + ' Cambió el nombre: si ya realizaste la instrucción anterior en EGeS, '
            'corregí la agenda antes de confirmar esta tarea.'
        )
        tarea.save(update_fields=('estado', 'accion', 'origen', 'profesional_interno', 'notas'))
    else:
        tarea = TareaAgendaEGES.objects.create(
            accion=AccionEGES.REASIGNAR if tarea and tarea.estado == EstadoTareaEGES.EJECUTADO else AccionEGES.HABILITAR,
            origen=OrigenTareaEGES.BLOQUE_MODIFICADO if tarea else OrigenTareaEGES.BLOQUE_NUEVO,
            consultorio=franja.consultorio, profesional_interno=residente,
            fecha_afectada=franja.fecha, hora_inicio=franja.inicio, hora_fin=franja.fin,
            creado_por=usuario, notas=notas,
        )
    franja.tarea_eges = tarea


def adoptar_franja_anterior(franja_id, usuario):
    referencia = FranjaResidencia.objects.get(pk=franja_id)
    propuestas = list(PropuestaBloqueResidencia.objects.filter(
        bloque_aprobado_id=referencia.reserva_aprobada_id, estado='APROBADA',
    ).values_list('pk', flat=True)[:2])
    if len(propuestas) != 1:
        raise ValidationError('No se puede identificar una aprobación única para esta oferta anterior.')
    propuesta = PropuestaBloqueResidencia.objects.select_for_update().get(pk=propuestas[0])
    Consultorio.objects.activos().select_for_update().get(pk=propuesta.consultorio_id)
    bloque = BloqueHorario.objects.select_for_update().get(pk=referencia.reserva_aprobada_id)
    franja = FranjaResidencia.objects.select_for_update().get(pk=franja_id)
    prioridad = validar_reserva(propuesta, bloque, franja.fecha)
    if (franja.propuesta_aprobada_id or franja.estado != 'RESERVADA'
            or propuesta.anio != franja.anio
            or (franja.consultorio_id, franja.inicio, franja.fin, franja.practica)
            != (bloque.consultorio_id, bloque.hora_inicio, bloque.hora_fin, bloque.tipo_actividad)):
        raise ValidationError('La oferta anterior cambió y requiere revisión.')
    franja.propuesta_aprobada = propuesta
    franja.prioridad_aprobada = prioridad
    _registrar(franja, usuario, 'INCORPORADA', {'anio': franja.anio})
    franja.save(update_fields=('propuesta_aprobada', 'prioridad_aprobada', 'historial'))
    return franja


@transaction.atomic
def gestionar_ocurrencia(*, propuesta_id, fecha, accion, usuario, anio=None, residente_id=None):
    referente = es_referente_consultorios(usuario)
    if accion not in ('distribuir', 'asignar', 'tomar') or (
        accion in ('distribuir', 'asignar') and not referente
    ):
        raise PermissionDenied
    if accion == 'tomar' and not usuario.es_residente_activo():
        raise PermissionDenied

    if accion in ('asignar', 'tomar'):
        if accion == 'tomar':
            residente_id = usuario.pk
        try:
            residente = get_user_model().objects.select_for_update().get(pk=residente_id)
        except (get_user_model().DoesNotExist, TypeError, ValueError):
            raise ValidationError('Elegí un residente activo del año asignado.') from None

    propuesta = PropuestaBloqueResidencia.objects.select_for_update().get(pk=propuesta_id)
    Consultorio.objects.activos().select_for_update().get(pk=propuesta.consultorio_id)
    if not propuesta.bloque_aprobado_id:
        raise ValidationError('La propuesta no tiene una reserva aprobada.')
    bloque = BloqueHorario.objects.select_for_update().get(pk=propuesta.bloque_aprobado_id)
    prioridad = validar_reserva(propuesta, bloque, fecha)
    if fecha < timezone.localdate():
        raise ValidationError('No se puede modificar una fecha pasada.')

    franja = FranjaResidencia.objects.select_for_update().filter(
        reserva_aprobada=bloque, fecha=fecha, propuesta_aprobada__isnull=False,
    ).first()
    if franja and (franja.propuesta_aprobada_id != propuesta.pk or franja.prioridad_aprobada != prioridad
                   or franja.anio not in (1, 2, 3, 4)
                   or (propuesta.anio and franja.anio != propuesta.anio)
                   or (franja.consultorio_id, franja.inicio, franja.fin, franja.practica)
                   != (bloque.consultorio_id, bloque.hora_inicio, bloque.hora_fin, bloque.tipo_actividad)):
        raise ValidationError('La ocurrencia corresponde a otra aprobación o cambió desde su distribución.')

    if accion == 'distribuir':
        if anio not in (1, 2, 3, 4) or (propuesta.anio and anio != propuesta.anio):
            raise ValidationError('Elegí el año permitido por la reserva aprobada.')
        if franja and franja.residente_nominal_id and franja.anio != anio:
            raise ValidationError('No se puede cambiar el año de una ocurrencia con nombre confirmado.')
    elif not franja:
        if not propuesta.anio:
            raise ValidationError('La referente debe distribuir primero la ocurrencia por año.')
        anio = propuesta.anio
    else:
        anio = franja.anio

    if accion == 'tomar':
        if not get_user_model().objects.filter(
            pk=usuario.pk, is_active=True, rol='medico_residente', estado_residencia='ACTIVO',
            anio_residencia__in=(str(anio), f'R{anio}'),
        ).exists():
            raise PermissionDenied

    from .residencia import controlar_franja
    if not franja:
        if FranjaResidencia.objects.filter(
            reserva_aprobada=bloque, fecha=fecha,
        ).exists():
            raise ValidationError('Esta ocurrencia ya se gestiona en el circuito anterior.')
        publicacion = PublicacionResidencia.objects.create(
            titulo=f'Residencia · {bloque.consultorio} · {fecha:%d/%m/%Y}',
            plazo=fecha, publicada_por=usuario,
        )
        franja = FranjaResidencia(
            publicacion=publicacion, reserva_aprobada=bloque, propuesta_aprobada=propuesta,
            prioridad_aprobada=prioridad, consultorio=bloque.consultorio, fecha=fecha,
            inicio=bloque.hora_inicio, fin=bloque.hora_fin, practica=bloque.tipo_actividad,
            anio=anio, estado='RESERVADA',
        )
    if franja.estado not in ('RESERVADA', 'CONFIRMADA', 'SIN_COBERTURA'):
        raise ValidationError('La ocurrencia ya no está disponible.')
    if accion == 'tomar' and franja.publicacion.plazo < timezone.localdate():
        raise ValidationError('El plazo para tomar esta ocurrencia ya terminó.')
    controlar_franja(franja)

    if accion == 'distribuir':
        if franja.pk and franja.anio == anio:
            return franja
        anterior = franja.anio if franja.pk else None
        if franja.pk:
            franja.descartada_por.clear()
        franja.anio = anio
        _registrar(franja, usuario, 'DISTRIBUIDA', {'anio_anterior': anterior, 'anio': anio})
        franja.save()
        return franja

    if franja.estado == 'CONFIRMADA' and not referente and franja.residente_nominal_id != usuario.pk:
        raise ValidationError('Esta ocurrencia ya tiene un residente confirmado.')
    if not get_user_model().objects.filter(
        pk=residente.pk, is_active=True, rol='medico_residente', estado_residencia='ACTIVO',
        anio_residencia__in=(str(anio), f'R{anio}'),
    ).exists():
        raise ValidationError('Elegí un residente activo del año asignado.')
    from .views import _profesional_ocupado
    if (not residente_disponible_para_reutilizacion(residente, fecha, franja.inicio, franja.fin)
            or _profesional_ocupado(fecha, franja.inicio, franja.fin, interno=residente,
                                    excluir_franja_id=franja.pk)):
        raise ValidationError('El residente tiene una ausencia o agenda incompatible.')
    if franja.estado == 'CONFIRMADA' and franja.residente_nominal_id == residente.pk:
        return franja
    anterior = franja.residente_nominal_id
    franja.residente_nominal = residente
    franja.estado = 'CONFIRMADA'
    _actualizar_tarea(franja, residente, usuario)
    _registrar(franja, usuario, 'ASIGNADA' if anterior is None else 'CAMBIADA', {
        'anio': anio, 'residente_anterior_id': anterior, 'residente_id': residente.pk,
        'residente': residente.get_full_name() or residente.username,
    })
    franja.save()
    avisar_asignacion(residente, fecha, franja.consultorio, franja.inicio, franja.fin)
    return franja
