from datetime import date, timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .models import (
    AusenciaCobertura, BloqueHorario, Consultorio, EstadoSolicitudExtra, ExcepcionBloque,
    FrecuenciaBloque, SolicitudAgendaExtra, TipoActividad, TipoLista,
)
from .permisos import es_referente_consultorios, puede_aprobar_propuesta_residencia
from .residencia import (
    DATE, HorarioResidenciaForm, controlar_franja, crear_agenda_nominal,
    puede_editar_bloque_residencia, residentes,
)
from .residencia_mail import notificar_consultorios
from .residencia_models import FranjaResidencia, PropuestaBloqueResidencia, PublicacionResidencia
from .services import equipo_para_reutilizacion, ocurrencia_gestionable, residente_disponible_para_reutilizacion

QUEUE = 'consultorios:residencia_propuestas'
MI_COLA = 'consultorios:residencia_mis_propuestas'


class NuevaPropuestaForm(HorarioResidenciaForm):
    consultorio = forms.ModelChoiceField(queryset=Consultorio.objects.activos(), label='Consultorio')
    fecha = forms.DateField(widget=DATE, label='Fecha')
    anio = forms.TypedChoiceField(coerce=int, choices=[(i, f'R{i}') for i in range(1, 5)], label='Año')
    practica = forms.ChoiceField(
        label='Práctica', choices=[(TipoActividad.ECO_GENERAL, 'Ecografía general'),
                                   (TipoActividad.ECO_DOPPLER, 'Doppler')],
    )
    field_order = ('consultorio', 'fecha', 'inicio', 'fin', 'anio', 'practica')


def foto_original(b):
    return dict(
        inicio=b.hora_inicio.isoformat(), fin=b.hora_fin.isoformat(),
        desde=b.fecha_inicio_vigencia.isoformat(),
        hasta=b.fecha_fin_vigencia.isoformat() if b.fecha_fin_vigencia else '',
        referencia=b.fecha_referencia_recurrencia.isoformat() if b.fecha_referencia_recurrencia else '',
        frecuencia=b.frecuencia, dia=b.dia_semana, anio=b.tipo_titular,
        practica=b.tipo_actividad, equipo=b.equipo_id, lista=b.tipo_lista,
    )


def candidato(p, b=None):
    if p.fecha < timezone.localdate():
        raise ValidationError('La fecha de la propuesta ya pasó.')
    if p.inicio >= p.fin:
        raise ValidationError('La hora de fin debe ser posterior a la de inicio.')

    if b:
        if (not puede_editar_bloque_residencia(b) or b.consultorio_id != p.consultorio_id
                or foto_original(b) != p.original or not ocurrencia_gestionable(b, p.fecha)):
            raise ValidationError('El bloque original cambió o ya no es editable. Revisá la grilla.')
        if (AusenciaCobertura.objects.filter(bloque=b, fecha_ausencia__gte=p.fecha).exists()
                or ExcepcionBloque.objects.filter(bloque=b, fecha__gte=p.fecha).exists()):
            raise ValidationError('El bloque tiene ausencias o excepciones futuras. Debe revisarlo Jefatura.')
        if (p.inicio, p.fin) == (b.hora_inicio, b.hora_fin):
            raise ValidationError('El horario propuesto es igual al actual.')
        b.fecha_inicio_vigencia = p.fecha
        if b.frecuencia == FrecuenciaBloque.QUINCENAL:
            b.fecha_referencia_recurrencia = p.fecha
    else:
        b = BloqueHorario(
            consultorio_id=p.consultorio_id, tipo_titular=f'R{p.anio}',
            dia_semana=p.fecha.weekday(), fecha_inicio_vigencia=p.fecha,
            fecha_fin_vigencia=p.fecha, tipo_actividad=p.practica,
            tipo_lista=TipoLista.LISTA_RESIDENTE_POOL,
            permite_cobertura_residente=True, creado_por_id=p.solicitada_por_id,
        )

    b.hora_inicio, b.hora_fin = p.inicio, p.fin
    b.full_clean()
    extras = SolicitudAgendaExtra.objects.filter(
        consultorio_id=p.consultorio_id, fecha_solicitada__gte=p.fecha,
        estado=EstadoSolicitudExtra.APROBADA, hora_inicio__lt=p.fin, hora_fin__gt=p.inicio,
    )
    if b.fecha_fin_vigencia:
        extras = extras.filter(fecha_solicitada__lte=b.fecha_fin_vigencia)
    if any(f.weekday() == b.dia_semana and b.esta_vigente(f)
           for f in extras.values_list('fecha_solicitada', flat=True)):
        raise ValidationError('El horario se cruza con una agenda extra aprobada.')
    if not p.bloque_original_id and not equipo_para_reutilizacion(b, p.fecha):
        raise ValidationError('No figura un ecógrafo disponible para ese día.')
    return b


def guardar_propuesta(request, form, bloque=None, anterior=None):
    if request.method != 'POST' or not form.is_valid():
        return False
    d = form.cleaned_data
    existente = anterior is not None
    sala_id = bloque.consultorio_id if bloque else d['consultorio'].pk
    try:
        with transaction.atomic():
            p = None
            if existente:
                p = get_object_or_404(PropuestaBloqueResidencia.objects.select_for_update(),
                                      pk=anterior.pk, solicitada_por=request.user)
                if p.estado not in ('PENDIENTE', 'DEVUELTA'):
                    raise ValidationError('Esta propuesta ya fue resuelta y no se puede editar.')
            Consultorio.objects.activos().select_for_update().get(pk=sala_id)
            if bloque:
                bloque = get_object_or_404(BloqueHorario.objects.activos().select_for_update(), pk=bloque.pk)
                if not puede_editar_bloque_residencia(bloque):
                    raise PermissionDenied
            p = p or PropuestaBloqueResidencia(solicitada_por=request.user)
            p.consultorio_id = sala_id
            p.bloque_original = bloque
            p.fecha, p.inicio, p.fin = d['fecha'], d['inicio'], d['fin']
            p.anio = int(bloque.tipo_titular[1:]) if bloque else d['anio']
            p.practica = bloque.tipo_actividad if bloque else d['practica']
            p.original = foto_original(bloque) if bloque else {}
            p.estado = 'PENDIENTE'
            p.resuelta_en = None
            p.resuelta_por = None
            p.comentario = ''
            if bloque and PropuestaBloqueResidencia.objects.filter(
                bloque_original=bloque, estado='PENDIENTE',
            ).exclude(pk=p.pk).exists():
                raise ValidationError('Ya hay una propuesta pendiente para este bloque; editá esa propuesta.')
            candidato(p, bloque)
            p.save()
    except (ValidationError, Consultorio.DoesNotExist) as exc:
        form.add_error(None, ' '.join(getattr(exc, 'messages', ['El consultorio ya no está activo.'])))
        return False
    messages.success(request, 'Propuesta pendiente de aprobación. La agenda vigente no cambió.')
    return True


@login_required
@require_http_methods(['GET', 'POST'])
def proponer(request):
    if not es_referente_consultorios(request.user):
        raise PermissionDenied
    inicial = dict(consultorio=request.GET.get('sala'), fecha=request.GET.get('fecha'),
                   inicio=request.GET.get('inicio'), fin=request.GET.get('fin'))
    form = NuevaPropuestaForm(request.POST if request.method == 'POST' else None, initial=inicial)
    if guardar_propuesta(request, form):
        return redirect(MI_COLA)
    return render(request, 'consultorios/residencia_propuesta_form.html', {'form': form})


@login_required
@require_http_methods(['GET', 'POST'])
def proponer_edicion(request, pk):
    if not es_referente_consultorios(request.user):
        raise PermissionDenied
    b = get_object_or_404(BloqueHorario.objects.activos(), pk=pk)
    if not puede_editar_bloque_residencia(b):
        raise PermissionDenied
    try:
        fecha = date.fromisoformat(request.GET.get('fecha', ''))
    except ValueError:
        fecha = timezone.localdate()
    form = HorarioResidenciaForm(request.POST if request.method == 'POST' else None,
                                initial=dict(fecha=fecha, inicio=b.hora_inicio, fin=b.hora_fin))
    if guardar_propuesta(request, form, bloque=b):
        return redirect(MI_COLA)
    return render(request, 'consultorios/residencia_propuesta_form.html', {'form': form, 'bloque': b})


@login_required
@require_http_methods(['GET', 'POST'])
def editar_propuesta(request, pk):
    if not es_referente_consultorios(request.user):
        raise PermissionDenied
    p = get_object_or_404(PropuestaBloqueResidencia, pk=pk, solicitada_por=request.user,
                          estado__in=('PENDIENTE', 'DEVUELTA'))
    b = p.bloque_original
    cls = HorarioResidenciaForm if b else NuevaPropuestaForm
    form = cls(request.POST if request.method == 'POST' else None,
               initial=dict(fecha=p.fecha, inicio=p.inicio, fin=p.fin, anio=p.anio,
                            practica=p.practica, consultorio=p.consultorio_id))
    if guardar_propuesta(request, form, bloque=b, anterior=p):
        return redirect(MI_COLA)
    return render(request, 'consultorios/residencia_propuesta_form.html',
                  {'form': form, 'bloque': b, 'propuesta': p})


@login_required
@require_GET
def propuestas(request):
    revision = puede_aprobar_propuesta_residencia(request.user)
    if not revision:
        raise PermissionDenied
    return _ver_propuestas(request, revision=True)


@login_required
@require_http_methods(['GET'])
def mis_propuestas(request):
    if not es_referente_consultorios(request.user):
        raise PermissionDenied
    return _ver_propuestas(request, revision=False)


def _ver_propuestas(request, *, revision):
    qs = PropuestaBloqueResidencia.objects.select_related('consultorio', 'solicitada_por', 'bloque_aprobado')
    if not revision:
        qs = qs.filter(solicitada_por=request.user)
    pendientes = list(qs.filter(estado='PENDIENTE')[:100])
    otras = list(qs.exclude(estado='PENDIENTE')[:60])
    for p in otras:
        b = p.bloque_aprobado
        if not (revision or p.estado != 'APROBADA' or p.anio not in (2, 3)
                or not b or p.fecha < timezone.localdate()
                or b.fecha_inicio_vigencia != p.fecha or b.fecha_fin_vigencia != p.fecha
                or not b.esta_vigente(p.fecha) or not puede_editar_bloque_residencia(b)):
            p.puede_activar = not FranjaResidencia.objects.filter(
                reserva_aprobada=b, estado__in=('OFRECIDA', 'RESERVADA'),
                publicacion__plazo__gte=timezone.localdate(),
            ).exists()
            if p.puede_activar:
                p.candidatos = list(residentes(p.anio).order_by('last_name', 'first_name', 'username'))
    return render(request, 'consultorios/residencia_propuestas.html',
                  {'propuestas': pendientes + otras, 'pendientes': pendientes, 'otras': otras,
                   'cantidad_pendientes': qs.filter(estado='PENDIENTE').count(),
                   'puede_revisar': revision})


@login_required
@require_POST
def resolver_propuesta(request, pk):
    if not puede_aprobar_propuesta_residencia(request.user):
        raise PermissionDenied
    accion = request.POST.get('accion')
    comentario = request.POST.get('comentario', '').strip()
    estados = {'aprobar': 'APROBADA', 'devolver': 'DEVUELTA', 'rechazar': 'RECHAZADA'}
    if accion not in estados or len(comentario) > 500 or (accion == 'devolver' and not comentario):
        messages.error(request, 'Revisá la decisión. Para devolver una propuesta, dejá un comentario.')
        return redirect(QUEUE)
    try:
        with transaction.atomic():
            p = get_object_or_404(PropuestaBloqueResidencia.objects.select_for_update(), pk=pk)
            if p.estado != 'PENDIENTE':
                raise ValidationError('La propuesta ya fue resuelta.')
            if accion == 'aprobar':
                Consultorio.objects.activos().select_for_update().get(pk=p.consultorio_id)
                b = (get_object_or_404(BloqueHorario.objects.activos().select_for_update(), pk=p.bloque_original_id)
                     if p.bloque_original_id else None)
                nuevo = candidato(p, b)
                if p.bloque_original_id and p.fecha == date.fromisoformat(p.original['desde']):
                    BloqueHorario.objects.filter(pk=nuevo.pk).update(
                        hora_inicio=p.inicio, hora_fin=p.fin, fecha_modificacion=timezone.now(),
                    )
                else:
                    if p.bloque_original_id:
                        BloqueHorario.objects.filter(pk=p.bloque_original_id).update(
                            fecha_fin_vigencia=p.fecha - timedelta(days=1), fecha_modificacion=timezone.now(),
                        )
                        nuevo.pk = None
                    # Una reserva sin nombre nunca genera trabajo en EGeS.
                    BloqueHorario.objects.bulk_create([nuevo])
                p.bloque_aprobado = nuevo
            p.estado = estados[accion]
            p.resuelta_por = request.user
            p.resuelta_en = timezone.now()
            p.comentario = comentario
            p.save(update_fields=('estado', 'resuelta_por', 'resuelta_en', 'comentario', 'bloque_aprobado'))
    except (ValidationError, Consultorio.DoesNotExist) as exc:
        messages.error(request, ' '.join(getattr(exc, 'messages', ['El consultorio ya no está activo.'])))
    else:
        messages.success(request, p.get_estado_display() + '.')
    return redirect(QUEUE)



@login_required
@require_POST
def activar_propuesta(request, pk):
    if not es_referente_consultorios(request.user):
        raise PermissionDenied
    modo = request.POST.get('accion')
    if modo not in ('ofrecer', 'asignar'):
        raise PermissionDenied
    try:
        with transaction.atomic():
            p = get_object_or_404(PropuestaBloqueResidencia.objects.select_for_update(),
                                  pk=pk, solicitada_por=request.user, estado='APROBADA')
            if p.anio not in (2, 3) or not p.bloque_aprobado_id or p.fecha < timezone.localdate():
                raise ValidationError('Esta franja aprobada no se puede asignar ni ofrecer.')
            Consultorio.objects.activos().select_for_update().get(pk=p.consultorio_id)
            b = get_object_or_404(BloqueHorario.objects.activos().select_for_update(), pk=p.bloque_aprobado_id)
            plazos = forms.DateField(required=modo == 'ofrecer')
            plazo = plazos.clean(request.POST.get('plazo')) if modo == 'ofrecer' else p.fecha
            if not timezone.localdate() <= plazo <= p.fecha:
                raise ValidationError('El plazo debe quedar entre hoy y la fecha de la franja.')
            tanda = PublicacionResidencia.objects.create(
                titulo=f'Residencia · {b.consultorio} · {p.fecha:%d/%m/%Y}', plazo=plazo, publicada_por=request.user,
            )
            f = FranjaResidencia(publicacion=tanda, consultorio=b.consultorio, fecha=p.fecha,
                                 inicio=p.inicio, fin=p.fin, anio=p.anio, practica=p.practica,
                                 estado='RESERVADA', reserva_aprobada=b)
            controlar_franja(f)
            if modo == 'asignar':
                nombre = get_object_or_404(residentes(p.anio).select_for_update(), pk=request.POST.get('residente'))
                from .views import _profesional_ocupado
                if (not residente_disponible_para_reutilizacion(nombre, f.fecha, f.inicio, f.fin)
                        or _profesional_ocupado(f.fecha, f.inicio, f.fin, interno=nombre)):
                    raise ValidationError('El residente no está disponible a esa hora.')
                f.save()
                f.bloque = crear_agenda_nominal(f, nombre)
                f.estado = 'CONFIRMADA'
                f.save(update_fields=('bloque', 'estado'))
            else:
                f.save()
                notificar_consultorios(
                    residentes(p.anio), f'Consultorios: franja ofrecida a R{p.anio}',
                    f'{f.fecha:%d/%m/%Y}, {f.consultorio}, {f.inicio:%H:%M} a {f.fin:%H:%M}. Plazo: {plazo:%d/%m/%Y}.',
                    reverse('consultorios:residencia'),
                )
    except (ValidationError, Consultorio.DoesNotExist, ValueError) as exc:
        messages.error(request, ' '.join(getattr(exc, 'messages', ['Revisá el dato ingresado o si la sala sigue activa.'])))
        return redirect(MI_COLA)
    messages.success(request, 'Franja asignada.' if modo == 'asignar' else 'Franja ofrecida a residentes.')
    return redirect('consultorios:residencia')
