import logging
from datetime import date, timedelta

from django import forms
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST

from .models import (
    AusenciaCobertura, BloqueHorario, Consultorio, EstadoAusenciaCobertura,
    EstadoSolicitudExtra, ExcepcionBloque, FrecuenciaBloque, SolicitudAgendaExtra, TipoActividad, TipoLista,
)
from .permisos import GRUPO_ADMIN_CONSULTORIOS, GRUPO_REFERENTE_CONSULTORIOS, es_referente_consultorios, puede_operar_coberturas
from .residencia_models import FranjaResidencia, PropuestaBloqueResidencia, PublicacionResidencia
from .residencia_mail import notificar_consultorios
from .services import (BloqueNoCubreError, SinResidentesDisponiblesError, equipo_para_reutilizacion,
                       ocurrencia_gestionable, residente_disponible_para_reutilizacion, sugerir_cobertura)

User = get_user_model()
logger = logging.getLogger(__name__)
INDEX = 'consultorios:residencia'
ANIOS_COBERTURA = (1, 2, 3, 4)
DATE = forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')
TIME = forms.TimeInput(attrs={'type': 'time'}, format='%H:%M')


def puede_editar_bloque_residencia(bloque):
    return (bloque.tipo_titular in {'RESIDENTE', 'R1', 'R2', 'R3', 'R4'}
            and not bloque.profesional_asignado_temporal_id
            and not bloque.profesional_interno_id and not bloque.profesional_externo_id)


class HorarioResidenciaForm(forms.Form):
    fecha = forms.DateField(widget=DATE, label='Aplicar desde esta fecha')
    inicio = forms.TimeField(widget=TIME, label='Desde')
    fin = forms.TimeField(widget=TIME, label='Hasta')


def puede_publicar(user):
    return puede_operar_coberturas(user)


def residentes(anio=None):
    qs = User.objects.filter(is_active=True, rol='medico_residente', estado_residencia='ACTIVO')
    return qs if anio is None else qs.filter(anio_residencia__in=(str(anio), f'R{anio}'))


class PublicarForm(forms.Form):
    ausencia_origen = forms.IntegerField(required=False, widget=forms.HiddenInput)
    titulo = forms.CharField(max_length=100, label='Nombre de la tanda')
    consultorio = forms.ModelChoiceField(queryset=Consultorio.objects.activos(), label='Consultorio')
    fecha = forms.DateField(widget=DATE, label='Primera fecha')
    ultima = forms.DateField(widget=DATE, required=False, label='Hasta (si se repite)')
    frecuencia = forms.TypedChoiceField(coerce=int, choices=[(0, 'Una fecha'), (7, 'Semanal'), (14, 'Quincenal')])
    inicio = forms.TimeField(widget=TIME, label='Desde')
    fin = forms.TimeField(widget=TIME, label='Hasta')
    planta_revisada = forms.BooleanField(label='Revisé primero si podía cubrirlo un médico de planta.')
    practica = forms.ChoiceField(choices=[(TipoActividad.ECO_GENERAL, 'Ecografía general'),
                                          (TipoActividad.ECO_DOPPLER, 'Doppler')], label='Práctica')
    plazo = forms.DateField(widget=DATE, label='Responder hasta')
    verificado = forms.BooleanField(label='Verifiqué que la sala y el equipo permiten esta práctica.')

    def clean(self):
        datos = super().clean()
        if self.errors:
            return datos
        fecha, ultima = datos['fecha'], datos['ultima'] or datos['fecha']
        if datos['frecuencia'] and not datos['ultima']:
            raise ValidationError('Indicá hasta qué fecha se ofrece esta franja recurrente.')
        if not datos['frecuencia'] and datos['ultima'] and ultima != fecha:
            raise ValidationError('Para una sola fecha, dejá vacío el último día.')
        if not timezone.localdate() <= datos['plazo'] <= fecha:
            raise ValidationError('El plazo debe quedar entre hoy y la primera fecha.')
        if not 0 <= (ultima - fecha).days <= 120:
            raise ValidationError('Revisá el rango: podés publicar hasta 120 días por tanda.')
        if datos['inicio'] >= datos['fin']:
            raise ValidationError('La hora de fin debe ser posterior a la de inicio.')
        datos['fechas'] = [fecha + timedelta(days=i) for i in range(0, (ultima-fecha).days+1, datos['frecuencia'] or 1)]
        return datos


def bloque_de_franja(franja, residente=None):
    return BloqueHorario(
        consultorio=franja.consultorio, profesional_interno=residente,
        dia_semana=franja.fecha.weekday(), hora_inicio=franja.inicio, hora_fin=franja.fin,
        fecha_inicio_vigencia=franja.fecha, fecha_fin_vigencia=franja.fecha,
        tipo_actividad=franja.practica, tipo_lista=TipoLista.LISTA_RESIDENTE_POOL,
        permite_cobertura_residente=True,
    )


def crear_agenda_nominal(franja, residente):
    if franja.reserva_aprobada_id:
        raise ValidationError('La reserva aprobada debe asignarse por ocurrencia, sin finalizar el bloque.')
    bloque = bloque_de_franja(franja, residente)
    bloque._franja_residencia_confirmada = franja.pk
    bloque.full_clean()
    bloque.save()
    return bloque


ESTADOS_COBERTURA_ABIERTA = {EstadoAusenciaCobertura.REPORTADA, EstadoAusenciaCobertura.PROPUESTA}


def es_cobertura_pendiente(ausencia):
    return (not ausencia.archivado_prueba_en and ausencia.estado in ESTADOS_COBERTURA_ABIERTA
            and ausencia.bloque.permite_cobertura_residente
            and ocurrencia_gestionable(ausencia.bloque, ausencia.fecha_ausencia))


def controlar_franja(franja):
    bloque = bloque_de_franja(franja)
    choques = BloqueHorario.objects.activos().filter(
        consultorio=franja.consultorio, dia_semana=bloque.dia_semana,
        hora_inicio__lt=franja.fin, hora_fin__gt=franja.inicio,
    )
    if franja.ausencia_origen_id:
        a = franja.ausencia_origen
        b = a.bloque
        compatible = (
            (es_cobertura_pendiente(a) and b.tipo_actividad == franja.practica)
            or (not a.archivado_prueba_en and a.estado == EstadoAusenciaCobertura.SIN_COBERTURA
                and not a.agenda_alternativa_id and a.practica_alternativa == franja.practica)
        )
        if (not compatible or (a.fecha_ausencia, b.consultorio_id, b.hora_inicio, b.hora_fin)
                != (franja.fecha, franja.consultorio_id, franja.inicio, franja.fin)):
            raise ValidationError('La ausencia ya no está disponible para esa práctica.')
        choques = choques.exclude(pk=b.pk)
        bloque = b
    if franja.reserva_aprobada_id:
        reserva = franja.reserva_aprobada
        tipo_valido = reserva.tipo_titular in ('RESIDENTE', f'R{franja.anio}')
        if (not puede_editar_bloque_residencia(reserva) or not ocurrencia_gestionable(reserva, franja.fecha)
                or not tipo_valido
                or (reserva.consultorio_id, reserva.hora_inicio, reserva.hora_fin, reserva.tipo_actividad)
                != (franja.consultorio_id, franja.inicio, franja.fin, franja.practica)):
            raise ValidationError('La reserva aprobada cambió o no corresponde a esta fecha.')
        if not franja.propuesta_aprobada_id and (
            reserva.fecha_inicio_vigencia != franja.fecha or reserva.fecha_fin_vigencia != franja.fecha
        ):
            raise ValidationError('Esta oferta anterior requiere una reserva de fecha única.')
        choques = choques.exclude(pk=reserva.pk)
        bloque = reserva
    if any(b.esta_vigente(franja.fecha) for b in choques) or SolicitudAgendaExtra.objects.filter(
        consultorio=franja.consultorio, fecha_solicitada=franja.fecha, estado=EstadoSolicitudExtra.APROBADA,
        hora_inicio__lt=franja.fin, hora_fin__gt=franja.inicio,
    ).exists():
        raise ValidationError(f'La sala no está libre el {franja.fecha:%d/%m/%Y}.')
    if FranjaResidencia.objects.filter(
        consultorio=franja.consultorio, fecha=franja.fecha, estado__in=('OFRECIDA', 'RESERVADA'),
        inicio__lt=franja.fin, fin__gt=franja.inicio, publicacion__plazo__gte=timezone.localdate(),
    ).exclude(pk=franja.pk).exists():
        raise ValidationError(f'Ya hay una oferta para esa franja el {franja.fecha:%d/%m/%Y}.')
    if not equipo_para_reutilizacion(bloque, franja.fecha):
        raise ValidationError(f'No figura un ecógrafo disponible el {franja.fecha:%d/%m/%Y}.')


@login_required
@require_http_methods(['GET', 'POST'])
def tablero(request):
    admin = puede_publicar(request.user)
    referente = es_referente_consultorios(request.user)
    es_residente = request.user.es_residente_activo()
    if not (admin or referente or es_residente):
        raise PermissionDenied
    origen = None
    origen_id = request.POST.get('ausencia_origen') if request.method == 'POST' else request.GET.get('ausencia')
    if origen_id:
        if not admin:
            raise PermissionDenied
        try:
            origen = get_object_or_404(AusenciaCobertura, pk=int(origen_id))
        except ValueError:
            raise PermissionDenied from None
    inicial = {}
    if origen:
        b = origen.bloque
        inicial = dict(ausencia_origen=origen.pk, consultorio=b.consultorio_id, fecha=origen.fecha_ausencia,
                       inicio=b.hora_inicio, fin=b.hora_fin, practica=b.tipo_actividad if es_cobertura_pendiente(origen) else origen.practica_alternativa)
    form = PublicarForm(request.POST if request.method == 'POST' else None, initial=inicial)
    if request.method == 'POST':
        if not admin:
            raise PermissionDenied
        if form.is_valid():
            d = form.cleaned_data
            try:
                with transaction.atomic():
                    if origen:
                        origen = AusenciaCobertura.objects.select_for_update().get(pk=origen.pk)
                        if d['frecuencia'] or FranjaResidencia.objects.filter(ausencia_origen=origen).exists():
                            raise ValidationError('Una ausencia puntual solo se puede publicar una vez y para esa fecha.')
                    sala = get_object_or_404(Consultorio.objects.activos().select_for_update(), pk=d['consultorio'].pk)
                    tanda = PublicacionResidencia.objects.create(
                        titulo=d['titulo'], plazo=d['plazo'], publicada_por=request.user,
                    )
                    for fecha in d['fechas']:
                        f = FranjaResidencia(publicacion=tanda, consultorio=sala, fecha=fecha, inicio=d['inicio'],
                                             fin=d['fin'], practica=d['practica'], ausencia_origen=origen, planta_revisada=True)
                        controlar_franja(f)
                        f.save()
                    usuarios = User.objects.filter(
                        is_active=True, rol__in=('medico_residente', 'jefe_residentes', 'instructor_residentes'),
                        groups__name=GRUPO_REFERENTE_CONSULTORIOS,
                    )
                    notificar_consultorios(
                        usuarios.distinct(), 'Consultorios: nuevas franjas para residencia',
                        f"{tanda.titulo}: {len(d['fechas'])} fecha(s) para revisar y asignar por año. Plazo: {tanda.plazo:%d/%m/%Y}.",
                        reverse(INDEX),
                    )
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                messages.success(request, 'Tanda publicada para residencia.')
                return redirect(INDEX)
    qs = FranjaResidencia.objects.filter(propuesta_aprobada__isnull=True).select_related(
        'publicacion', 'consultorio', 'bloque__profesional_interno',
        'agenda_extra__profesional_interno', 'ausencia_origen__residente_asignado',
    )
    if not (admin or referente):
        anio = str(request.user.anio_residencia).removeprefix('R')
        qs = qs.filter(anio=int(anio)).exclude(descartada_por=request.user) if anio in map(str, ANIOS_COBERTURA) else qs.none()
    franjas = list(qs.order_by('-publicacion_id', 'fecha', 'inicio')[:250])
    candidatos = {}
    if referente:
        for anio in {f.anio for f in franjas if f.anio in ANIOS_COBERTURA}:
            candidatos[anio] = list(residentes(anio).order_by('last_name', 'first_name', 'username'))
    for f in franjas:
        if not (admin or referente) and f.bloque_id and f.bloque.profesional_interno_id != request.user.pk:
            f.bloque = None  # no mostrar otros residentes en este tablero
        if not (admin or referente) and f.agenda_extra_id and f.agenda_extra.profesional_interno_id != request.user.pk:
            f.agenda_extra = None
        if referente:
            f.candidatos = candidatos.get(f.anio, [])
        f.puede_tomar = es_residente and not (admin or referente) and f.estado == 'RESERVADA'
        f.cobertura_nominal = (
            f.ausencia_origen.residente_asignado if f.ausencia_origen_id and f.estado == 'CONFIRMADA'
            and (admin or referente or f.ausencia_origen.residente_asignado_id == request.user.pk) else None
        )
    try:
        mes = date.fromisoformat((request.GET.get('mes') or timezone.localdate().strftime('%Y-%m')) + '-01')
    except ValueError:
        messages.warning(request, 'El mes indicado no es válido; se muestra el mes actual.')
        mes = timezone.localdate().replace(day=1)
    from .residencia_plan import plan_del_mes
    plan = plan_del_mes(mes, request.user, referente=referente, administracion=admin)
    return render(request, 'consultorios/residencia.html', {
        'form': form, 'admin_residencia': admin, 'gestiona_residencia': referente, 'franjas': franjas,
        'anios_cobertura': ANIOS_COBERTURA,
        'mes_plan': mes, 'plan_mensual': plan,
        'mes_actual': timezone.localdate().replace(day=1),
        'meses_plan': [mes.replace(month=i) for i in range(1, 13)],
        'mes_anterior': (mes - timedelta(days=1)).replace(day=1) if mes > date.min else None,
        'mes_siguiente': (mes + timedelta(days=31)).replace(day=1) if mes < date(9999, 12, 1) else None,
    })


@login_required
@require_POST
def plan_accion(request, pk):
    from .residencia_plan import gestionar_ocurrencia
    if 'prioridad' in request.POST or 'prioridad_residencia' in request.POST:
        raise PermissionDenied
    fecha = None
    try:
        fecha = forms.DateField().clean(request.POST.get('fecha'))
        accion = request.POST.get('accion')
        anio = forms.IntegerField(required=False).clean(request.POST.get('anio'))
        gestionar_ocurrencia(
            propuesta_id=pk, fecha=fecha, accion=accion, usuario=request.user,
            anio=anio, residente_id=request.POST.get('residente'),
        )
    except (ValidationError, Consultorio.DoesNotExist, BloqueHorario.DoesNotExist,
            PropuestaBloqueResidencia.DoesNotExist, IntegrityError, OperationalError) as exc:
        if isinstance(exc, (IntegrityError, OperationalError)):
            logger.exception('Error de concurrencia o base de datos al planificar residencia')
        messages.error(request, ' '.join(getattr(exc, 'messages', [
            'No se pudo actualizar la ocurrencia. Revisá la disponibilidad y volvé a intentar.',
        ])))
    else:
        messages.success(request, 'Ocurrencia actualizada. Las tareas EGeS son internas y requieren gestión administrativa.')
    mes = (fecha or timezone.localdate()).strftime('%Y-%m')
    return redirect(f'{reverse(INDEX)}?mes={mes}')


@login_required
@require_POST
def resolver(request, pk):
    referente = es_referente_consultorios(request.user)
    accion = request.POST.get('accion')
    responde = request.user.es_residente_activo() and accion in ('tomar', 'no_puedo')
    if not (referente or responde):
        raise PermissionDenied
    ref = get_object_or_404(FranjaResidencia, pk=pk)
    if ref.propuesta_aprobada_id or (
        ref.reserva_aprobada_id and accion in ('tomar', 'confirmar', 'reservar')
    ):
        if accion == 'no_puedo' and responde:
            with transaction.atomic():
                f = FranjaResidencia.objects.select_for_update().get(pk=pk)
                if (f.estado != 'RESERVADA' or f.publicacion.cerrada_en
                        or f.publicacion.plazo < timezone.localdate()
                        or not residentes(f.anio).filter(pk=request.user.pk).exists()):
                    raise PermissionDenied
                f.descartada_por.add(request.user)
            messages.success(request, 'Registramos tu respuesta. La franja queda abierta para tu grupo.')
            return redirect(INDEX)
        from .residencia_plan import adoptar_franja_anterior, gestionar_ocurrencia
        acciones = {'tomar': 'tomar', 'confirmar': 'asignar', 'reservar': 'distribuir'}
        if accion not in acciones:
            raise PermissionDenied
        try:
            anio = forms.IntegerField(required=False).clean(request.POST.get('anio'))
            with transaction.atomic():
                if not ref.propuesta_aprobada_id:
                    if accion in ('tomar', 'confirmar'):
                        residente_id = request.user.pk if accion == 'tomar' else request.POST.get('residente')
                        try:
                            get_user_model().objects.select_for_update().get(pk=residente_id)
                        except (get_user_model().DoesNotExist, TypeError, ValueError):
                            raise ValidationError('Elegí un residente activo del año asignado.') from None
                    ref = adoptar_franja_anterior(ref.pk, request.user)
                gestionar_ocurrencia(
                    propuesta_id=ref.propuesta_aprobada_id, fecha=ref.fecha, accion=acciones[accion],
                    usuario=request.user, anio=anio, residente_id=request.POST.get('residente'),
                )
        except (ValidationError, Consultorio.DoesNotExist, BloqueHorario.DoesNotExist,
                PropuestaBloqueResidencia.DoesNotExist, FranjaResidencia.DoesNotExist,
                IntegrityError, OperationalError) as exc:
            if isinstance(exc, (IntegrityError, OperationalError)):
                logger.exception('Error de concurrencia o base de datos al asignar una oferta anterior')
            messages.error(request, ' '.join(getattr(exc, 'messages', ['La reserva ya no está disponible.'])))
        else:
            messages.success(request, 'Ocurrencia actualizada.')
        return redirect(INDEX)
    try:
        with transaction.atomic():
            residente_id = None
            if (accion == 'confirmar' and referente) or (accion == 'tomar' and responde):
                try:
                    residente_id = request.user.pk if accion == 'tomar' else int(request.POST.get('residente', ''))
                    User.objects.select_for_update().get(pk=residente_id)
                except (User.DoesNotExist, TypeError, ValueError):
                    raise ValidationError('Elegí un residente.') from None
            tanda = PublicacionResidencia.objects.select_for_update().get(pk=ref.publicacion_id)
            if ref.ausencia_origen_id:
                AusenciaCobertura.objects.select_for_update().get(pk=ref.ausencia_origen_id)
            Consultorio.objects.activos().select_for_update().get(pk=ref.consultorio_id)
            f = FranjaResidencia.objects.select_for_update().get(pk=pk)
            if tanda.cerrada_en or f.estado not in ('OFRECIDA', 'RESERVADA'):
                raise ValidationError('La franja ya fue resuelta o la tanda está cerrada.')
            if responde and not referente and (f.anio not in ANIOS_COBERTURA or f.estado != 'RESERVADA'
                    or not residentes(f.anio).filter(pk=request.user.pk).exists()):
                raise PermissionDenied
            if accion != 'declinar' and (f.fecha < timezone.localdate() or tanda.plazo < timezone.localdate()):
                raise ValidationError('El plazo de esta publicación ya terminó.')
            if accion == 'no_puedo' and responde:
                f.descartada_por.add(request.user)
                messages.success(request, 'Registramos tu respuesta. La franja queda abierta para tu grupo.')
                return redirect(INDEX)
            if accion == 'reservar' and referente:
                try:
                    anio = int(request.POST.get('anio', ''))
                except ValueError:
                    raise ValidationError('Elegí un año disponible.') from None
                if anio not in ANIOS_COBERTURA:
                    raise ValidationError('El año elegido no está habilitado para coberturas.')
                if f.estado != 'RESERVADA' or f.anio != anio:
                    f.descartada_por.clear()
                    f.anio = anio
                    f.estado = 'RESERVADA'
                    notificar_consultorios(
                        residentes(anio), f'Consultorios: franja ofrecida a R{anio}',
                        f'{f.fecha:%d/%m/%Y}, {f.consultorio}, {f.inicio:%H:%M} a {f.fin:%H:%M}. Plazo: {tanda.plazo:%d/%m/%Y}.',
                        reverse(INDEX),
                    )
            elif accion == 'declinar' and referente:
                f.estado = 'SIN_COBERTURA'
            elif (accion == 'confirmar' and referente) or (accion == 'tomar' and responde):
                if f.anio not in ANIOS_COBERTURA or f.estado != 'RESERVADA':
                    raise ValidationError('Primero elegí el año de residencia.')
                residente = get_object_or_404(residentes(f.anio), pk=residente_id)
                if f.ausencia_origen_id:
                    f.ausencia_origen = AusenciaCobertura.objects.select_for_update().get(pk=f.ausencia_origen_id)
                controlar_franja(f)
                if not residente_disponible_para_reutilizacion(residente, f.fecha, f.inicio, f.fin):
                    raise ValidationError('El residente no está disponible en esa franja.')
                from .views import _profesional_ocupado
                if _profesional_ocupado(f.fecha, f.inicio, f.fin, interno=residente):
                    raise ValidationError('El residente ya tiene otra agenda o ausencia reportada a esa hora.')
                if f.ausencia_origen_id and es_cobertura_pendiente(f.ausencia_origen):
                    a = f.ausencia_origen
                    try:
                        ids = {c['usuario'].pk for c in sugerir_cobertura(a.bloque, f.fecha, limite=None)['candidatos']}
                    except (SinResidentesDisponiblesError, BloqueNoCubreError) as exc:
                        raise ValidationError(str(exc)) from exc
                    if residente.pk not in ids:
                        raise ValidationError('El residente no es elegible para cubrir esta agenda.')
                    a.residente_asignado = residente
                    a.estado = EstadoAusenciaCobertura.CONFIRMADA
                    a.save(update_fields=['residente_asignado', 'estado', 'fecha_modificacion'])
                elif f.ausencia_origen_id:
                    a = f.ausencia_origen
                    extra = SolicitudAgendaExtra.objects.create(
                        solicitante=request.user, consultorio=f.consultorio, profesional_interno=residente,
                        fecha_solicitada=f.fecha, hora_inicio=f.inicio, hora_fin=f.fin,
                        tipo_actividad=f.practica, motivo='Otra práctica: ' + a.detalle_practica_alternativa,
                    )
                    extra.aprobar(jefe=request.user)
                    a.agenda_alternativa = extra
                    a.save(update_fields=['agenda_alternativa', 'fecha_modificacion'])
                    f.agenda_extra = extra
                    from .residencia_mail import avisar_asignacion
                    avisar_asignacion(residente, f.fecha, f.consultorio, f.inicio, f.fin)
                else:
                    f.bloque = crear_agenda_nominal(f, residente)
                f.estado = 'CONFIRMADA'
            else:
                raise ValidationError('Acción no válida.')
            f.save(update_fields=['estado', 'anio', 'bloque', 'agenda_extra'])
    except (ValidationError, Consultorio.DoesNotExist) as exc:
        messages.error(request, ' '.join(getattr(exc, 'messages', ['El consultorio ya no está activo.'])))
    else:
        messages.success(request, 'Franja actualizada. Solo las asignaciones con nombre pasan a EGeS.')
    return redirect(f'{reverse(INDEX)}#franja-{pk}')


@login_required
@require_POST
def cerrar(request, pk):
    if not es_referente_consultorios(request.user):
        raise PermissionDenied
    if request.POST.get('confirmo') != '1':
        messages.error(request, 'Confirmá el cierre de la tanda.')
        return redirect(INDEX)
    with transaction.atomic():
        tanda = get_object_or_404(PublicacionResidencia.objects.select_for_update(), pk=pk)
        if tanda.cerrada_en:
            return redirect(INDEX)
        tanda.franjas.exclude(estado='CONFIRMADA').update(estado='SIN_COBERTURA')
        franjas = list(tanda.franjas.select_related('consultorio', 'bloque__profesional_interno'))
        tanda.cerrada_en = timezone.now()
        tanda.save(update_fields=['cerrada_en'])
        lineas = [
            f"{f.fecha:%d/%m/%Y} | {f.consultorio} | {f.inicio:%H:%M}–{f.fin:%H:%M} | "
            + (f.bloque.nombre_profesional() if f.bloque_id else f.agenda_extra.nombre_profesional() if f.agenda_extra_id else f.ausencia_origen.nombre_reemplazo() if f.ausencia_origen_id and f.estado == 'CONFIRMADA' else 'Sin cubrir') for f in franjas
        ]
        notificar_consultorios(
            User.objects.filter(is_active=True).filter(Q(pk=tanda.publicada_por_id) | Q(groups__name=GRUPO_ADMIN_CONSULTORIOS)).distinct(), 'Consultorios: cierre de tanda de residencia',
            tanda.titulo + '\n' + '\n'.join(lineas),
            reverse('consultorios:bandeja_eges'),
        )
    messages.success(request, 'Tanda cerrada. Las agendas confirmadas quedan en la bandeja EGeS.')
    return redirect(INDEX)
