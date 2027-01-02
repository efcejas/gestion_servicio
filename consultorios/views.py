# -*- coding: utf-8 -*-
"""
Vistas para la app consultorios.
"""

import hashlib
from datetime import date, datetime, time, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit

from django.shortcuts import render, get_object_or_404, redirect
from django.db import transaction
from django.db.models import Count, Q
from django.http import Http404, HttpResponseNotAllowed, JsonResponse, QueryDict
from django.utils.http import url_has_allowed_host_and_scheme
from django.contrib.auth.decorators import login_required
from django.contrib.auth.mixins import LoginRequiredMixin, UserPassesTestMixin
from django.views.generic import DeleteView, DetailView, ListView, CreateView, UpdateView
from django.urls import resolve, Resolver404, reverse
from django.utils import timezone
from django.core.exceptions import PermissionDenied
from django.core import signing
from django.contrib import messages
from django.views.decorators.http import require_POST
from django.contrib.auth import get_user_model

from .models import (
    AccionEGES,
    AusenciaCobertura,
    BloqueHorario,
    CalendarioFeriados,
    Consultorio,
    DiaSemana,
    EstadoAusenciaCobertura,
    EstadoBloque,
    EstadoSolicitudExtra,
    EstadoTareaEGES,
    ExcepcionBloque,
    FranjaResidencia,
    FrecuenciaBloque,
    OrigenTareaEGES,
    ProfesionalExterno,
    SolicitudAgendaExtra,
    TareaAgendaEGES,
    TipoActividad,
    TipoTitularBloque,
)
from .utils import ConflictDetector
from .permisos import (
    es_administracion_consultorios, es_jefatura_consultorios, puede_editar_agenda_base,
    puede_editar_bloque, puede_operar_coberturas, GRUPO_REGISTRO_CONSULTORIOS,
)
from accounts.views import UserRegisterView
from django.contrib.auth.models import Group
from .feriados import URL_FUENTE, feriados_en_periodo
from .timeline import preparar_eje_semanal, preparar_ficha_semanal
from .residencia_models import PropuestaBloqueResidencia
from .forms import BuscarDisponibilidadForm, BloqueHorarioForm, AusenciaCoberturaForm, AusenciaProfesionalForm, ConsultorioForm, FiltroProfesionalesForm, ProfesionalExternoForm
from .forms import MigracionAgendaForm
from .selectors import profesionales_con_cuenta
from .services import (
    ConsultoriosError,
    aplicar_migracion_agenda,
    buscar_disponibilidad_bloque,
    estados_ausencias_en_periodo,
    equipo_para_reutilizacion,
    residente_disponible_para_reutilizacion,
    eventos_agenda_consultorio,
    ocurrencia_gestionable,
    obtener_disponibilidad_en_vivo,
    previsualizar_ausencia_profesional,
    reactivar_bloque_blando_migrado,
    sugerir_cobertura,
    evaluar_migracion_agenda,
    sugerir_destinos_migracion,
    sugerir_reubicacion_bloques_blandos,
    SinResidentesDisponiblesError,
    BloqueNoCubreError,
)

User = get_user_model()


_PALETA_COLORES_PROFESIONAL = [
    {
        'bg': 'bg-red-100 border-red-400 hover:bg-red-200',
        'dot': 'bg-red-700',
    },
    {
        'bg': 'bg-blue-100 border-blue-400 hover:bg-blue-200',
        'dot': 'bg-blue-700',
    },
    {
        'bg': 'bg-green-100 border-green-400 hover:bg-green-200',
        'dot': 'bg-green-700',
    },
    {
        'bg': 'bg-yellow-100 border-yellow-400 hover:bg-yellow-200',
        'dot': 'bg-yellow-700',
    },
    {
        'bg': 'bg-purple-100 border-purple-400 hover:bg-purple-200',
        'dot': 'bg-purple-700',
    },
    {
        'bg': 'bg-cyan-100 border-cyan-400 hover:bg-cyan-200',
        'dot': 'bg-cyan-700',
    },
    {
        'bg': 'bg-lime-100 border-lime-400 hover:bg-lime-200',
        'dot': 'bg-lime-700',
    },
    {
        'bg': 'bg-fuchsia-100 border-fuchsia-400 hover:bg-fuchsia-200',
        'dot': 'bg-fuchsia-700',
    },
    {
        'bg': 'bg-orange-100 border-orange-400 hover:bg-orange-200',
        'dot': 'bg-orange-700',
    },
    {
        'bg': 'bg-teal-100 border-teal-400 hover:bg-teal-200',
        'dot': 'bg-teal-700',
    },
    {
        'bg': 'bg-pink-100 border-pink-400 hover:bg-pink-200',
        'dot': 'bg-pink-700',
    },
    {
        'bg': 'bg-indigo-100 border-indigo-400 hover:bg-indigo-200',
        'dot': 'bg-indigo-700',
    },
]


def _key_profesional_bloque(bloque):
    """Devuelve una key estable por profesional para asignación de color."""
    if getattr(bloque, 'residente_fecha', None):
        return f't:{bloque.residente_fecha.pk}'
    if bloque.profesional_asignado_temporal_id:
        return f't:{bloque.profesional_asignado_temporal_id}'
    if bloque.profesional_interno_id:
        return f'i:{bloque.profesional_interno_id}'
    if bloque.profesional_externo_id:
        return f'e:{bloque.profesional_externo_id}'
    return f'b:{bloque.pk}'


def _filtro_profesional_bloque(bloque):
    """Devuelve una key estable para filtrar por la identidad del profesional."""
    if getattr(bloque, 'residente_fecha', None):
        return f'usuario:{bloque.residente_fecha.pk}'
    if bloque.profesional_interno_id:
        return f'usuario:{bloque.profesional_interno_id}'
    if bloque.profesional_asignado_temporal_id:
        return f'usuario:{bloque.profesional_asignado_temporal_id}'
    if bloque.profesional_externo_id:
        return f'externo:{bloque.profesional_externo_id}'
    return ''


def _etiqueta_profesional_bloque(bloque):
    if getattr(bloque, 'residente_fecha', None):
        return bloque.residente_fecha.get_full_name() or bloque.residente_fecha.username
    if bloque.profesional_interno:
        return bloque.profesional_interno.get_full_name() or bloque.profesional_interno.username
    if bloque.profesional_asignado_temporal:
        return (
            bloque.profesional_asignado_temporal.get_full_name()
            or bloque.profesional_asignado_temporal.username
        )
    if bloque.profesional_externo:
        return bloque.profesional_externo.nombre_completo()
    return ''


def _estilos_profesional(key_profesional):
    digest = hashlib.sha256(key_profesional.encode('utf-8')).hexdigest()
    indice = int(digest[:8], 16) % len(_PALETA_COLORES_PROFESIONAL)
    return _PALETA_COLORES_PROFESIONAL[indice]


def _calcular_franjas_libres(bloques, inicio_jornada=time(8, 0), fin_jornada=time(20, 0)):
    """Calcula huecos libres en la jornada [08:00, 20:00] para una celda de grilla."""
    if not bloques:
        return [(inicio_jornada, fin_jornada)]

    bloques_ordenados = sorted(bloques, key=lambda b: b.hora_inicio)
    libres = []
    cursor = inicio_jornada

    for bloque in bloques_ordenados:
        if bloque.hora_inicio > cursor:
            libres.append((cursor, bloque.hora_inicio))
        if bloque.hora_fin > cursor:
            cursor = bloque.hora_fin

    if cursor < fin_jornada:
        libres.append((cursor, fin_jornada))

    return libres


def _construir_items_celda(bloques, inicio_jornada=time(8, 0), fin_jornada=time(20, 0)):
    """Construye una lista cronológica intercalada de bloques y franjas libres."""
    items = []
    bloques_ordenados = sorted(bloques, key=lambda b: b.hora_inicio)
    cursor = inicio_jornada

    for bloque in bloques_ordenados:
        if bloque.hora_inicio > cursor:
            items.append({
                'tipo': 'libre',
                'hora_inicio': cursor,
                'hora_fin': bloque.hora_inicio,
            })

        items.append({
            'tipo': 'bloque',
            'bloque': bloque,
        })

        if bloque.hora_fin > cursor:
            cursor = bloque.hora_fin

    if cursor < fin_jornada:
        items.append({
            'tipo': 'libre',
            'hora_inicio': cursor,
            'hora_fin': fin_jornada,
        })

    if not items:
        items.append({
            'tipo': 'libre',
            'hora_inicio': inicio_jornada,
            'hora_fin': fin_jornada,
        })

    return items


def _parse_fecha_operativa(valor):
    if not valor:
        return None
    try:
        return date.fromisoformat(valor)
    except ValueError:
        return None


def usuario_puede_gestionar_bloques(user):
    return puede_editar_agenda_base(user)


def _destino_retorno(request, destino_predeterminado):
    destino = (request.POST.get('next') or request.GET.get('next') or '').strip()
    if destino and url_has_allowed_host_and_scheme(
        destino,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return destino
    return destino_predeterminado


def _retorno_alta_bloque(request, predeterminado):
    destino = _destino_retorno(request, '')
    try:
        url = urlsplit(destino)
        coincidencia = resolve(url.path)
    except (ValueError, Resolver404):
        return predeterminado
    rutas = {
        'dashboard', 'mi_tablero', 'resumen', 'grilla_semanal', 'lista', 'detalle', 'disponibilidad_dia',
        'agenda_consultorio', 'pantalla_buscar_franjas', 'guia_administracion',
        'residencia', 'residencia_propuestas', 'residencia_mis_propuestas',
        'ausencias_pendientes', 'ausencias_historial', 'agendas_descubiertas',
        'profesionales_lista', 'profesional_editar', 'asignacion_rapida_bloques',
        'bandeja_eges', 'historial_eges', 'solicitudes_extra_lista',
    }
    if coincidencia.namespace != 'consultorios' or coincidencia.url_name not in rutas:
        return predeterminado
    return url.path + (f'?{url.query}' if url.query else '') + (f'#{url.fragment}' if url.fragment else '')


class GestionBloquesMixin(LoginRequiredMixin, UserPassesTestMixin):
    """Restringe la gestión de bloques a perfiles operativos autorizados."""

    def test_func(self):
        if self.model is BloqueHorario:
            return puede_editar_agenda_base(self.request.user)
        return es_jefatura_consultorios(self.request.user)


@login_required
def pantalla_buscar_franjas(request):
    if not (puede_editar_agenda_base(request.user) or puede_operar_coberturas(request.user)):
        raise PermissionDenied
    hoy = timezone.localdate()
    form = BuscarDisponibilidadForm(request.GET or None, initial={
        'fecha_inicio_vigencia': hoy, 'dia_semana': hoy.weekday(), 'frecuencia': 'SEMANAL',
    })
    resultado = None
    if form.is_bound and form.is_valid():
        resultado = buscar_disponibilidad_bloque(**form.cleaned_data)
        resultado['consultorios'].sort(key=lambda fila: (
            0 if fila['estado'] == 'libre' else 1 if fila['revisar_reubicacion'] else 2,
            fila['nombre'].casefold(),
        ))
        parametros = {clave: valor for clave, valor in form.cleaned_data.items() if valor is not None}
        for sala in resultado['consultorios']:
            for dia in sala['dias']:
                dia['fecha_legible'] = date.fromisoformat(dia['fecha'])
            for franja in sala['franjas']:
                q = urlencode({
                    **parametros, 'consultorio': sala['id'],
                    'hora_inicio': franja['inicio'], 'hora_fin': franja['fin'],
                    'desde_busqueda': '1', 'next': request.get_full_path(),
                })
                if not puede_editar_agenda_base(request.user):
                    continue
                franja['crear_url'] = f"{reverse('consultorios:bloque_crear')}?{q}"
    return render(request, 'consultorios/buscar_franjas.html', {'form': form, 'resultado': resultado})


@login_required
def buscar_disponibilidad(request):
    if not (puede_editar_agenda_base(request.user) or puede_operar_coberturas(request.user)):
        raise PermissionDenied
    form = BuscarDisponibilidadForm(request.GET)
    if not form.is_valid():
        return JsonResponse({'errores': form.errors.get_json_data()}, status=400)
    resultado = buscar_disponibilidad_bloque(**form.cleaned_data)
    if not resultado['fechas']:
        return JsonResponse({
            'errores': {'__all__': [{'message': 'No hay fechas de agenda en el período indicado.'}]}
        }, status=400)
    return JsonResponse(resultado)


class ConsultoriosListView(LoginRequiredMixin, ListView):
    """
    Vista de lista de consultorios con información de disponibilidad.
    """
    model = Consultorio
    template_name = 'consultorios/consultorios_list.html'
    context_object_name = 'consultorios'
    
    def get_queryset(self):
        """Solo consultorios activos con estadísticas"""
        return Consultorio.objects.disponibilidad_resumida().filter(esta_activo=True)
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        hoy = timezone.now().date()
        context['total_consultorios'] = Consultorio.objects.count()
        context['consultorios_activos'] = Consultorio.objects.activos().count()
        context['total_bloques_activos'] = sum(
            1
            for bloque in BloqueHorario.objects.vigentes(hoy)
            if bloque.esta_vigente(hoy)
        )
        context['puede_gestionar_bloques'] = usuario_puede_gestionar_bloques(self.request.user)
        return context


class ConsultorioDetailView(LoginRequiredMixin, DetailView):
    """
    Vista de detalle de un consultorio mostrando disponibilidad semanal.
    """
    model = Consultorio
    template_name = 'consultorios/consultorio_detail.html'
    context_object_name = 'consultorio'
    
    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        consultorio = self.object
        hoy = timezone.now().date()
        
        # Obtener bloques activos agrupados por día
        dias_semana = []
        for dia in DiaSemana:
            bloques_qs = BloqueHorario.objects.vigentes(hoy).filter(
                consultorio=consultorio,
                dia_semana=dia.value
            ).order_by('hora_inicio').select_related(
                'profesional_interno',
                'profesional_externo',
                'profesional_asignado_temporal',
                'equipo'
            )
            bloques = list(bloques_qs)
            bloques = [bloque for bloque in bloques if bloque.esta_vigente(hoy)]
            for bloque in bloques:
                bloque.puede_editar_en_grilla = puede_editar_bloque(self.request.user, bloque)
            
            # Calcular ocupación del día
            total_horas = sum(bloque.duracion_horas() for bloque in bloques)
            
            dias_semana.append({
                'dia': dia.label,
                'dia_value': dia.value,
                'bloques': bloques,
                'total_horas': total_horas,
                'tiene_bloques': bool(bloques)
            })
        
        context['dias_semana'] = dias_semana
        
        # Equipos asignados
        context['equipos_asignados'] = consultorio.equipos_asignados()
        
        # Estadísticas
        bloques_consultorio = [
            bloque
            for bloque in BloqueHorario.objects.vigentes(hoy).filter(consultorio=consultorio)
            if bloque.esta_vigente(hoy)
        ]
        context['total_bloques'] = len(bloques_consultorio)
        
        # Ocupación semanal
        ocupacion = {dia: 0 for dia in range(7)}
        for bloque in bloques_consultorio:
            ocupacion[bloque.dia_semana] += bloque.duracion_horas()
        context['ocupacion_semanal'] = ocupacion
        context['total_horas_semana'] = sum(ocupacion.values())
        context['puede_gestionar_bloques'] = usuario_puede_gestionar_bloques(self.request.user)
        
        return context


class BloqueHorarioCreateView(GestionBloquesMixin, CreateView):
    """Alta operativa de bloques horarios desde la UI del módulo."""
    model = BloqueHorario
    form_class = BloqueHorarioForm
    template_name = 'consultorios/bloque_form.html'

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), 'solo_planta': not es_jefatura_consultorios(self.request.user)}

    def get_initial(self):
        initial = super().get_initial()
        copiar_de = self.request.GET.get('copiar_de')
        limpiar_destino = self.request.GET.get('limpiar_destino') == '1'
        consultorio_id = self.request.GET.get('consultorio')
        dia_semana = self.request.GET.get('dia_semana')
        hora_inicio = self.request.GET.get('hora_inicio')
        hora_fin = self.request.GET.get('hora_fin')
        fecha_inicio_vigencia = self.request.GET.get('fecha_inicio_vigencia')

        if copiar_de:
            try:
                bloque_origen = BloqueHorario.objects.select_related(
                    'profesional_interno',
                    'profesional_externo',
                    'profesional_asignado_temporal',
                    'equipo',
                ).get(pk=copiar_de)

                if not puede_editar_bloque(self.request.user, bloque_origen):
                    raise PermissionDenied
                initial.update({
                    'tipo_titular': bloque_origen.tipo_titular,
                    'profesional_asignado_temporal': bloque_origen.profesional_asignado_temporal_id,
                    'profesional_interno': bloque_origen.profesional_interno_id,
                    'profesional_externo': bloque_origen.profesional_externo_id,
                    'equipo': bloque_origen.equipo_id,
                    'hora_inicio': bloque_origen.hora_inicio,
                    'hora_fin': bloque_origen.hora_fin,
                    'fecha_inicio_vigencia': bloque_origen.fecha_inicio_vigencia,
                    'fecha_fin_vigencia': bloque_origen.fecha_fin_vigencia,
                    'frecuencia': bloque_origen.frecuencia,
                    'fecha_referencia_recurrencia': bloque_origen.fecha_referencia_recurrencia,
                    'tipo_actividad': bloque_origen.tipo_actividad,
                    'tipo_lista': bloque_origen.tipo_lista,
                    'permite_cobertura_residente': bloque_origen.permite_cobertura_residente,
                    'prioridad_cobertura': bloque_origen.prioridad_cobertura,
                    'competencia_requerida': bloque_origen.competencia_requerida,
                    'estado': bloque_origen.estado,
                    'observaciones': bloque_origen.observaciones,
                })

                if not limpiar_destino:
                    initial.update({
                        'consultorio': bloque_origen.consultorio_id,
                        'dia_semana': bloque_origen.dia_semana,
                    })
            except BloqueHorario.DoesNotExist:
                pass

        if consultorio_id:
            initial['consultorio'] = consultorio_id
        if dia_semana is not None:
            initial['dia_semana'] = dia_semana
        if hora_inicio:
            try:
                initial['hora_inicio'] = time.fromisoformat(hora_inicio)
            except ValueError:
                pass
        if hora_fin:
            try:
                initial['hora_fin'] = time.fromisoformat(hora_fin)
            except ValueError:
                pass
        if fecha_inicio_vigencia:
            try:
                initial['fecha_inicio_vigencia'] = date.fromisoformat(fecha_inicio_vigencia)
            except ValueError:
                pass

        for nombre in ('fecha_fin_vigencia', 'fecha_referencia_recurrencia'):
            valor = self.request.GET.get(nombre)
            if valor:
                try:
                    initial[nombre] = date.fromisoformat(valor)
                except ValueError:
                    pass
        frecuencia = self.request.GET.get('frecuencia')
        if frecuencia in FrecuenciaBloque.values:
            initial['frecuencia'] = frecuencia
        externo_id = self.request.GET.get('profesional_externo', '')
        if externo_id.isascii() and externo_id.isdigit() and len(externo_id) <= 18:
            profesional = ProfesionalExterno.objects.filter(pk=int(externo_id), esta_activo=True).first()
            if profesional:
                initial['profesional_externo'] = profesional.pk
                initial['profesional_interno'] = None
                initial['tipo_titular'] = TipoTitularBloque.NOMINAL
        return initial

    @transaction.atomic
    def form_valid(self, form):
        copiar_de = self.request.GET.get('copiar_de')
        if copiar_de:
            origen = BloqueHorario.objects.filter(pk=copiar_de).first()
            if not origen:
                form.add_error(None, 'El bloque de origen ya no existe; no se puede conservar su prioridad.')
                return self.form_invalid(form)
            if not puede_editar_bloque(self.request.user, origen):
                raise PermissionDenied
            form.instance.prioridad_residencia = origen.prioridad_residencia
        if self.request.GET.get('desde_busqueda') == '1':
            b = form.instance
            Consultorio.objects.select_for_update().get(pk=b.consultorio_id)
            resultado = buscar_disponibilidad_bloque(
                dia_semana=b.dia_semana, hora_inicio=b.hora_inicio, hora_fin=b.hora_fin,
                fecha_inicio_vigencia=b.fecha_inicio_vigencia, fecha_fin_vigencia=b.fecha_fin_vigencia,
                frecuencia=b.frecuencia, fecha_referencia_recurrencia=b.fecha_referencia_recurrencia,
            )
            if not resultado['fechas'] or not any(
                sala['id'] == b.consultorio_id and sala['estado'] == 'libre'
                for sala in resultado['consultorios']
            ):
                form.add_error(None, 'La franja ya no está libre para todas las fechas revisadas. Volvé a consultar antes de guardar.')
                return self.form_invalid(form)
        form.instance.creado_por = self.request.user
        respuesta = super().form_valid(form)
        bloque = self.object
        inicio = bloque.fecha_inicio_vigencia
        fecha = inicio + timedelta(days=(bloque.dia_semana - inicio.weekday()) % 7)
        if bloque.frecuencia == FrecuenciaBloque.QUINCENAL and bloque.fecha_referencia_recurrencia:
            fecha = bloque.fecha_referencia_recurrencia
        grilla_url = None
        if bloque.esta_vigente(fecha):
            params = urlencode({'fecha': fecha.isoformat(), 'focus_bloque': bloque.pk})
            grilla_url = f"{reverse('consultorios:grilla_semanal')}?{params}#bloque-{bloque.pk}"
        self.request.session['consultorios_bloque_creado'] = {
            'ruta': urlsplit(respuesta.url).path,
            'grilla_url': grilla_url,
            'consultorio': bloque.consultorio.nombre,
            'dia': bloque.get_dia_semana_display(),
            'inicio': bloque.hora_inicio.strftime('%H:%M'),
            'fin': bloque.hora_fin.strftime('%H:%M'),
            'fecha': fecha.strftime('%d/%m/%Y') if grilla_url else '',
        }
        return respuesta

    def get_success_url(self):
        predeterminado = reverse(
            'consultorios:disponibilidad_dia',
            kwargs={
                'pk': self.object.consultorio_id,
                'dia_semana': self.object.dia_semana,
            }
        )
        return _retorno_alta_bloque(self.request, predeterminado)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        copiar_de = self.request.GET.get('copiar_de')
        hora_inicio = self.request.GET.get('hora_inicio')
        hora_fin = self.request.GET.get('hora_fin')
        if copiar_de:
            context['modo_duplicado'] = True
            context['duplicado_otro_consultorio'] = self.request.GET.get('limpiar_destino') == '1'
        if hora_inicio and hora_fin:
            context['modo_tomar_franja'] = True
            context['franja_hora_inicio'] = hora_inicio
            context['franja_hora_fin'] = hora_fin
        context['next_url'] = _retorno_alta_bloque(self.request, reverse('consultorios:dashboard'))
        if self.request.GET.get('desde_busqueda') == '1' and es_jefatura_consultorios(self.request.user):
            context['alta_externa_url'] = reverse('consultorios:profesional_nuevo') + '?' + urlencode(
                {'volver_bloque': self.request.get_full_path()}
            )
        context['titulo'] = 'Crear Bloque Horario'
        context['boton_accion'] = 'Crear bloque'
        return context


class BloqueHorarioUpdateView(GestionBloquesMixin, UpdateView):
    """Edición operativa de bloques horarios."""
    model = BloqueHorario
    form_class = BloqueHorarioForm
    template_name = 'consultorios/bloque_form.html'

    def get_object(self, queryset=None):
        bloque = super().get_object(queryset)
        if not puede_editar_bloque(self.request.user, bloque):
            raise PermissionDenied
        return bloque

    def get_form_kwargs(self):
        return {**super().get_form_kwargs(), 'solo_planta': not es_jefatura_consultorios(self.request.user)}

    def get_success_url(self):
        predeterminado = reverse(
            'consultorios:disponibilidad_dia',
            kwargs={
                'pk': self.object.consultorio_id,
                'dia_semana': self.object.dia_semana,
            }
        )
        return _destino_retorno(self.request, predeterminado)

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['titulo'] = 'Editar Bloque Horario'
        context['boton_accion'] = 'Guardar cambios'
        predeterminado = reverse('consultorios:disponibilidad_dia', args=[self.object.consultorio_id, self.object.dia_semana])
        context['next_url'] = _destino_retorno(self.request, predeterminado)
        return context


class BloqueHorarioDeleteView(GestionBloquesMixin, DeleteView):
    """Eliminación operativa de bloques horarios desde la UI del módulo."""
    model = BloqueHorario
    template_name = 'consultorios/bloque_confirm_delete.html'

    def test_func(self):
        return self.request.user.is_superuser

    def get_success_url(self):
        return reverse('consultorios:disponibilidad_dia', kwargs={
            'pk': self.object.consultorio_id,
            'dia_semana': self.object.dia_semana,
        })

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['titulo'] = 'Eliminar Bloque Horario'
        return context


class MigracionAgendaView(GestionBloquesMixin, DetailView):
    """Asistente para evaluar si una agenda puede migrarse a un destino."""
    model = BloqueHorario
    template_name = 'consultorios/migrar_agenda.html'
    context_object_name = 'bloque_origen'

    def test_func(self):
        return self.request.user.is_superuser

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        hoy = timezone.now().date()
        dias_hasta_bloque = (self.object.dia_semana - hoy.weekday()) % 7
        proxima_fecha_mismo_dia = hoy + timedelta(days=dias_hasta_bloque)
        initial = {
            'consultorio_destino': self.object.consultorio_id,
            'fecha_destino': proxima_fecha_mismo_dia,
            'hora_inicio_destino': self.object.hora_inicio,
            'hora_fin_destino': self.object.hora_fin,
        }
        form = kwargs.get('form') or MigracionAgendaForm(initial=initial)
        context['form'] = form
        context['resultado'] = kwargs.get('resultado')
        context['sugerencias_destino'] = kwargs.get('sugerencias_destino', [])
        context['reubicaciones_blandos'] = kwargs.get('reubicaciones_blandos', [])
        pausados_param = (self.request.GET.get('pausados') or '').strip()
        pausados_ids = [int(valor) for valor in pausados_param.split(',') if valor.isdigit()]
        context['blandos_pausados_recientes'] = list(
            BloqueHorario.objects.filter(pk__in=pausados_ids).order_by('hora_inicio')
        ) if pausados_ids else []
        context['titulo'] = 'Migrar agenda'
        return context

    def post(self, request, *args, **kwargs):
        self.object = self.get_object()
        form = MigracionAgendaForm(request.POST)
        if form.is_valid():
            cleaned = form.cleaned_data
            accion = (request.POST.get('accion') or 'evaluar').strip().lower()
            resultado = evaluar_migracion_agenda(
                consultorio=cleaned['consultorio_destino'],
                fecha_destino=cleaned['fecha_destino'],
                hora_inicio_destino=cleaned['hora_inicio_destino'],
                hora_fin_destino=cleaned['hora_fin_destino'],
                excluir_bloque_id=self.object.pk,
            )
            sugerencias = sugerir_destinos_migracion(
                fecha_destino=cleaned['fecha_destino'],
                hora_inicio_destino=cleaned['hora_inicio_destino'],
                hora_fin_destino=cleaned['hora_fin_destino'],
                excluir_bloque_id=self.object.pk,
            )
            reubicaciones_blandos = []
            if resultado['bloques_blandos']:
                reubicaciones_blandos = sugerir_reubicacion_bloques_blandos(
                    bloques_blandos=resultado['bloques_blandos'],
                    fecha_destino=cleaned['fecha_destino'],
                    excluir_consultorio_id=cleaned['consultorio_destino'].pk,
                )

            if accion == 'aplicar':
                try:
                    migracion = aplicar_migracion_agenda(
                        bloque_origen=self.object,
                        consultorio_destino=cleaned['consultorio_destino'],
                        fecha_destino=cleaned['fecha_destino'],
                        hora_inicio_destino=cleaned['hora_inicio_destino'],
                        hora_fin_destino=cleaned['hora_fin_destino'],
                        usuario=request.user,
                    )
                except ConsultoriosError as exc:
                    messages.error(request, str(exc))
                    return self.render_to_response(
                        self.get_context_data(
                            form=form,
                            resultado=resultado,
                            sugerencias_destino=sugerencias,
                            reubicaciones_blandos=reubicaciones_blandos,
                        )
                    )

                nuevo_bloque = migracion['nuevo_bloque']
                afectados = len(migracion['blandos_pausados'])
                afectados_diferidos = len(migracion['blandos_diferidos'])
                if afectados:
                    messages.warning(
                        request,
                        f'Migración aplicada. Se pausaron {afectados} bloque(s) blandos que ocupaban el destino.'
                    )
                elif afectados_diferidos:
                    messages.warning(
                        request,
                        f'Migración futura programada. Se recortó la vigencia de {afectados_diferidos} bloque(s) blandos a partir de la fecha elegida.'
                    )
                else:
                    if cleaned['fecha_destino'] > timezone.now().date():
                        messages.success(request, 'Migración futura programada. El origen se mantiene vigente hasta el día previo y el nuevo bloque comenzará en la fecha indicada.')
                    else:
                        messages.success(request, 'Migración aplicada. El bloque original quedó liberado y se creó el nuevo destino.')

                params = QueryDict(mutable=True)
                params['focus_bloque'] = str(nuevo_bloque.pk)
                params['origen_bloque'] = str(self.object.pk)
                params['fecha'] = cleaned['fecha_destino'].isoformat()
                if migracion['blandos_pausados']:
                    params['pausados'] = ','.join(str(b.pk) for b in migracion['blandos_pausados'])
                destino = f"{reverse('consultorios:grilla_semanal')}?{params.urlencode()}"
                return redirect(destino)

            return self.render_to_response(
                self.get_context_data(
                    form=form,
                    resultado=resultado,
                    sugerencias_destino=sugerencias,
                    reubicaciones_blandos=reubicaciones_blandos,
                )
            )
        return self.render_to_response(self.get_context_data(form=form))


@require_POST
@login_required
def reactivar_bloque_migrado(request, pk):
    if not request.user.is_superuser:
        raise PermissionDenied

    bloque = get_object_or_404(BloqueHorario, pk=pk)
    try:
        reactivar_bloque_blando_migrado(bloque)
    except ConsultoriosError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, 'Bloque blando reabierto correctamente.')

    siguiente = request.POST.get('next')
    if siguiente:
        return redirect(siguiente)
    return redirect('consultorios:bloque_editar', pk=bloque.pk)


@login_required
def disponibilidad_consultorio_dia(request, pk, dia_semana):
    """
    Vista que muestra la disponibilidad de un consultorio en un día específico.
    """
    consultorio = get_object_or_404(Consultorio, pk=pk)

    # Obtener nombre del día
    try:
        dia_obj = DiaSemana(int(dia_semana))
        dia_nombre = dia_obj.label
    except (ValueError, KeyError):
        raise Http404("Día inválido")

    fecha_referencia = _parse_fecha_operativa(request.GET.get('fecha')) or timezone.now().date()
    profesional_filtro = (request.GET.get('profesional') or '').strip()
    semana_inicio = fecha_referencia - timedelta(days=fecha_referencia.weekday())
    semana_fin = semana_inicio + timedelta(days=6)
    fecha_referencia = semana_inicio + timedelta(days=int(dia_semana))

    # Obtener bloques del día
    bloques = list(BloqueHorario.objects.vigentes(fecha_referencia).filter(
        consultorio=consultorio,
        dia_semana=dia_semana
    ).order_by('hora_inicio').select_related(
        'profesional_interno',
        'profesional_externo',
        'profesional_asignado_temporal',
        'equipo'
    ))
    bloques = [
        bloque for bloque in bloques
        if bloque.esta_vigente(fecha_referencia)
    ]
    
    ausencias = estados_ausencias_en_periodo(fecha_referencia, fecha_referencia, consultorio)
    cancelados = set(ExcepcionBloque.objects.filter(
        bloque__consultorio=consultorio, fecha=fecha_referencia
    ).values_list('bloque_id', flat=True))
    for bloque in bloques:
        bloque.cancelado_fecha = bloque.pk in cancelados
        bloque.puede_editar_en_grilla = puede_editar_bloque(request.user, bloque)
        bloque.ausencia_ui = None if bloque.cancelado_fecha else ausencias.get((bloque.pk, fecha_referencia))

    # Calcular estadísticas
    total_horas = sum(bloque.duracion_horas() for bloque in bloques)
    profesionales_distintos = len(set(
        [f'i:{b.profesional_interno_id}' for b in bloques if b.profesional_interno_id] +
        [f'e:{b.profesional_externo_id}' for b in bloques if b.profesional_externo_id] +
        [f't:{b.profesional_asignado_temporal_id}' for b in bloques if b.profesional_asignado_temporal_id]
    ))
    
    # Obtener disponibilidad
    disponibilidad = ConflictDetector.obtener_disponibilidad_consultorio(
        consultorio=consultorio,
        dia_semana=int(dia_semana),
        fecha=fecha_referencia,
    )
    
    # Sugerencias de horarios disponibles
    sugerencias = ConflictDetector.sugerir_horarios_disponibles(
        consultorio=consultorio,
        dia_semana=int(dia_semana),
        duracion_horas=4,
        fecha=fecha_referencia,
    )
    
    # Equipos del consultorio
    equipos_disponibles = [asig.equipo for asig in consultorio.equipos_asignados()]
    
    # Todos los días para el selector
    todos_dias = [{'label': dia.label, 'value': dia.value} for dia in DiaSemana]
    
    context = {
        'consultorio': consultorio,
        'dia_semana': int(dia_semana),
        'dia_nombre': dia_nombre,
        'bloques_activos': bloques,
        'disponibilidad': disponibilidad,
        'horarios_sugeridos': sugerencias,
        'tiene_bloques': bool(bloques),
        'total_horas': total_horas,
        'profesionales_distintos': profesionales_distintos,
        'equipos_disponibles': equipos_disponibles,
        'todos_dias': todos_dias,
        'fecha_operativa': fecha_referencia,
        'fecha_operativa_iso': fecha_referencia.isoformat(),
        'profesional_filtro': profesional_filtro,
        'semana_inicio': semana_inicio,
        'semana_fin': semana_fin,
        'puede_gestionar_bloques': usuario_puede_gestionar_bloques(request.user),
    }
    
    return render(request, 'consultorios/disponibilidad_dia.html', context)


@login_required
def dashboard_consultorios(request):
    """Ingreso del módulo. Las pestañas explícitas siempre conservan su destino."""
    from .tableros import perfil_de
    if request.GET.get('salas') == '1' or perfil_de(request.user) == 'consulta':
        return resumen_consultorios(request)
    return mi_tablero(request)


@login_required
def mi_tablero(request):
    from .tableros import resumen
    tablero = resumen(request, obtener_disponibilidad_en_vivo)
    return render(request, 'consultorios/mi_tablero.html', {
        'tablero': tablero, 'seccion_inicio': 'mi_tablero',
    })


@login_required
def resumen_consultorios(request):
    disponibilidad_actual = obtener_disponibilidad_en_vivo()
    total_consultorios = Consultorio.objects.count()
    consultorios_activos = Consultorio.objects.activos().count()
    total_bloques = sum(
        1
        for bloque in BloqueHorario.objects.vigentes(timezone.now().date())
        if bloque.esta_vigente(timezone.now().date())
    )
    profesionales_activos = (
        User.objects.filter(
            is_active=True,
            perfil_completo=True,
            rol__in={
                'medico_staff',
                'jefe_residentes',
                'instructor_residentes',
                'medico_residente',
            },
        ).count()
        + ProfesionalExterno.objects.activos().count()
    )
    
    # Consultorios con más bloques
    consultorios_top = Consultorio.objects.disponibilidad_resumida().filter(esta_activo=True).order_by('-total_bloques')[:5]
    
    # Bloques de hoy
    hoy = timezone.now().date()
    dia_semana_hoy = hoy.weekday()
    bloques_hoy = list(BloqueHorario.objects.vigentes(hoy).filter(
        dia_semana=dia_semana_hoy
    ).select_related(
        'consultorio',
        'profesional_interno',
        'profesional_externo'
    ).order_by('consultorio__nombre', 'hora_inicio'))

    # Mostrar solo bloques relevantes para operación (internos médicos o externos activos)
    bloques_hoy = [
        b for b in bloques_hoy
        if b.esta_vigente(hoy) and (
            b.profesional_externo_id
            or (b.profesional_interno_id and b.profesional_interno.rol in {
                'medico_staff',
                'jefe_residentes',
                'instructor_residentes',
                'medico_residente',
            })
        )
    ][:10]
    
    context = {
        'disponibilidad_actual': disponibilidad_actual,
        'total_consultorios': total_consultorios,
        'consultorios_activos': consultorios_activos,
        'total_bloques': total_bloques,
        'total_profesionales_externos': profesionales_activos,
        'profesionales_activos': profesionales_activos,
        'consultorios_top': consultorios_top,
        'bloques_hoy': bloques_hoy,
        'dia_hoy': DiaSemana(dia_semana_hoy).label,
        'fecha_hoy': hoy,
        'puede_gestionar_bloques': usuario_puede_gestionar_bloques(request.user),
    }
    
    context['seccion_inicio'] = 'resumen'
    return render(request, 'consultorios/dashboard.html', context)


@login_required
def agenda_consultorio(request, pk):
    consultorio = get_object_or_404(
        Consultorio.objects.prefetch_related('asignaciones_equipos__equipo'),
        pk=pk,
    )
    fecha_referencia = _parse_fecha_operativa(request.GET.get('fecha')) or timezone.localdate()
    params = QueryDict(mutable=True)
    params['fecha'] = fecha_referencia.isoformat()
    if request.GET.get('profesional'):
        params['profesional'] = request.GET['profesional']
    return render(request, 'consultorios/agenda_semanal.html', {
        'consultorio': consultorio,
        'fecha_referencia': fecha_referencia,
        'fecha_referencia_iso': fecha_referencia.isoformat(),
        'vista_inicial': 'timeGridDay' if request.GET.get('vista') == 'dia' else 'timeGridWeek',
        'profesional_filtro': request.GET.get('profesional', ''),
        'eventos_api_url': reverse('consultorios:agenda_consultorio_api', args=[consultorio.pk]),
        'feriados_api_url': reverse('consultorios:feriados_agenda_api'),
        'url_fuente_feriados': URL_FUENTE,
        'url_grilla_retorno': f"{reverse('consultorios:grilla_semanal')}?{params.urlencode()}",
        'puede_gestionar_bloques': usuario_puede_gestionar_bloques(request.user),
        'puede_migrar_bloques': request.user.is_superuser,
    })


@login_required
def agenda_consultorio_api(request, pk):
    consultorio = get_object_or_404(Consultorio, pk=pk)
    try:
        fecha_inicio = date.fromisoformat((request.GET.get('start') or '')[:10])
        fecha_fin = date.fromisoformat((request.GET.get('end') or '')[:10])
    except ValueError:
        return JsonResponse({'error': 'Rango de fechas inválido.'}, status=400)
    eventos = eventos_agenda_consultorio(
        consultorio,
        fecha_inicio,
        fecha_fin - timedelta(days=1),
        request.GET.get('profesional', '').strip(),
    )
    ids = {int(evento['id']) for evento in eventos}
    editables = {
        b.pk for b in BloqueHorario.objects.filter(pk__in=ids).select_related('profesional_interno')
        if puede_editar_bloque(request.user, b)
    } if puede_editar_agenda_base(request.user) else set()
    for evento in eventos:
        props = evento['extendedProps']
        props['puedeEditar'] = int(evento['id']) in editables
        if not puede_operar_coberturas(request.user):
            props['ausenciaUrl'] = ''
    return JsonResponse(eventos, safe=False)


@login_required
def feriados_agenda_api(request):
    try:
        inicio = date.fromisoformat((request.GET.get('start') or '')[:10])
        fin = date.fromisoformat((request.GET.get('end') or '')[:10])
    except ValueError:
        return JsonResponse({'error': 'Rango de fechas inválido.'}, status=400)
    if fin <= inicio or (fin - inicio).days > 121:
        return JsonResponse({'error': 'Rango de fechas inválido.'}, status=400)
    feriados, calendarios = feriados_en_periodo(inicio, fin)
    return JsonResponse({
        'feriados': feriados,
        'calendarios': [
            {
                'anio': calendario.anio,
                'disponible': calendario.datos is not None,
                'actualizado': calendario.actualizado,
                'advertencia': calendario.advertencia,
            }
            for calendario in calendarios
        ],
    })


def _enlaces_pendientes_eges_semana(inicio, fin, ausencias):
    pendientes = {}
    for tarea in TareaAgendaEGES.objects.filter(
        archivado_prueba_en__isnull=True,
        estado=EstadoTareaEGES.PENDIENTE,
        origen=OrigenTareaEGES.AUSENCIA_CON_COBERTURA,
        accion=AccionEGES.REASIGNAR,
        fecha_afectada__range=(inicio, fin),
    ):
        clave = (tarea.fecha_afectada, tarea.consultorio_id, tarea.hora_inicio, tarea.hora_fin,
                 tarea.profesional_interno_id, tarea.profesional_externo_id)
        pendientes.setdefault(clave, []).append(tarea.pk)
    resultado = {}
    for (bloque_id, fecha), estado in ausencias.items():
        identidad = estado.get('identidad_eges')
        if identidad:
            ids = pendientes.get((fecha, *identidad), ())
            if len(ids) == 1:
                resultado[bloque_id, fecha] = (
                    f"{reverse('consultorios:bandeja_eges')}?tarea={ids[0]}#tarea-{ids[0]}"
                )
    return resultado


@login_required
def grilla_semanal(request):
    """
    Grilla semanal: matriz consultorios × días con los bloques de cada celda.

    Estructura de contexto:
      grilla = [
        {
          'consultorio': <Consultorio>,
          'dias': [
            {
              'dia': DiaSemana,
              'dia_value': int,
              'bloques': [<BloqueHorario>, ...],
              'es_hoy': bool,
            },
            ...  # 7 entradas, Lun-Dom
          ]
        },
        ...
      ]
    """
    hoy = timezone.now().date()
    profesionales_filtro = set(request.GET.getlist('profesional'))
    solo_residentes = request.GET.get('residentes') == '1'
    mostrar_libres = request.GET.get('libres') == '1'
    focus_bloque_id = request.GET.get('focus_bloque')
    focus_bloque_id = int(focus_bloque_id) if focus_bloque_id and focus_bloque_id.isdigit() else None
    origen_bloque_id = request.GET.get('origen_bloque')
    origen_bloque_id = int(origen_bloque_id) if origen_bloque_id and origen_bloque_id.isdigit() else None
    pausados_param = (request.GET.get('pausados') or '').strip()
    pausados_ids = [int(valor) for valor in pausados_param.split(',') if valor.isdigit()]

    bloque_enfocado = (
        BloqueHorario.objects.filter(pk=focus_bloque_id)
        .select_related('consultorio')
        .first()
        if focus_bloque_id else None
    )
    bloque_origen_migrado = (
        BloqueHorario.objects.filter(pk=origen_bloque_id)
        .select_related('consultorio')
        .first()
        if origen_bloque_id else None
    )

    fecha_referencia = _parse_fecha_operativa(request.GET.get('fecha'))
    if not fecha_referencia:
        if bloque_enfocado and bloque_enfocado.fecha_inicio_vigencia and bloque_enfocado.fecha_inicio_vigencia > hoy:
            fecha_referencia = bloque_enfocado.fecha_inicio_vigencia
        else:
            fecha_referencia = hoy

    dia_referencia_semana = fecha_referencia.weekday()
    semana_inicio = fecha_referencia - timedelta(days=dia_referencia_semana)
    semana_fin = semana_inicio + timedelta(days=6)

    feriados, calendarios = feriados_en_periodo(semana_inicio, semana_fin + timedelta(days=1))
    feriados_por_fecha = {}
    for feriado in feriados:
        feriados_por_fecha.setdefault(feriado['fecha'], []).append(feriado)
    excepciones = set(
        ExcepcionBloque.objects.filter(fecha__range=(semana_inicio, semana_fin))
        .values_list('bloque_id', 'fecha')
    )

    consultorios_activos = list(
        Consultorio.objects.activos()
        .order_by('nombre')
    )

    sala_param = request.GET.get('consultorio', '')
    consultorio_filtro = next((c for c in consultorios_activos if str(c.pk) == sala_param), None)
    consultorios_visibles = [consultorio_filtro] if consultorio_filtro else consultorios_activos
    # Se calcula sobre todas las salas activas para mantener el color al filtrar.
    colores_por_sala = {c.pk: numero % 8 for numero, c in enumerate(consultorios_activos)}

    todos_bloques = (
        BloqueHorario.objects.activos()
        .filter(fecha_inicio_vigencia__lte=semana_fin)
        .filter(Q(fecha_fin_vigencia__isnull=True) | Q(fecha_fin_vigencia__gte=semana_inicio))
        .select_related('profesional_interno', 'profesional_externo', 'profesional_asignado_temporal')
        .order_by('hora_inicio')
    )

    if consultorio_filtro:
        todos_bloques = todos_bloques.filter(consultorio=consultorio_filtro)

    bloques_vigentes_semana = [
        bloque
        for bloque in todos_bloques
        if bloque.esta_vigente(semana_inicio + timedelta(days=bloque.dia_semana))
    ]
    ocurrencias_nominales = {
        (f.reserva_aprobada_id, f.fecha): f for f in FranjaResidencia.objects.filter(
            reserva_aprobada_id__in=[b.pk for b in bloques_vigentes_semana],
            fecha__range=(semana_inicio, semana_fin), propuesta_aprobada__isnull=False,
            estado='CONFIRMADA', residente_nominal__isnull=False,
        ).select_related('residente_nominal', 'tarea_eges')
    }
    for bloque in bloques_vigentes_semana:
        fecha = semana_inicio + timedelta(days=bloque.dia_semana)
        ocurrencia = ocurrencias_nominales.get((bloque.pk, fecha))
        bloque.residente_fecha = ocurrencia.residente_nominal if ocurrencia else None
        bloque.anio_residencia_fecha = ocurrencia.anio if ocurrencia else None
    bloques_para_filtro = (
        BloqueHorario.objects.activos()
        .select_related(
            'profesional_interno',
            'profesional_externo',
            'profesional_asignado_temporal',
        )
    )
    profesionales_disponibles = sorted(
        {
            (_filtro_profesional_bloque(bloque), _etiqueta_profesional_bloque(bloque))
            for bloque in bloques_para_filtro
            if _filtro_profesional_bloque(bloque)
        } | {
            (f'usuario:{usuario.pk}', usuario.get_full_name() or usuario.username)
            for usuario in User.objects.filter(pk__in=FranjaResidencia.objects.filter(
                propuesta_aprobada__isnull=False, estado='CONFIRMADA',
                reserva_aprobada__estado=EstadoBloque.ACTIVO, residente_nominal__isnull=False,
            ).values('residente_nominal_id'))
        },
        key=lambda opcion: opcion[1].casefold(),
    )
    profesionales_filtro &= {valor for valor, _ in profesionales_disponibles}
    profesional_filtro = next(iter(profesionales_filtro)) if len(profesionales_filtro) == 1 and not solo_residentes else ''
    filtro_activo = bool(profesionales_filtro or solo_residentes)
    from .permisos import es_referente_consultorios
    libres_para_residencia = solo_residentes and not profesionales_filtro and es_referente_consultorios(request.user)
    if filtro_activo:
        mostrar_libres = libres_para_residencia
    titulares_residentes = {
        TipoTitularBloque.RESIDENTE_R1, TipoTitularBloque.RESIDENTE_R2,
        TipoTitularBloque.RESIDENTE_R3, TipoTitularBloque.RESIDENTE_R4,
        TipoTitularBloque.RESIDENTE_GENERICO,
        TipoTitularBloque.JEFES_RESIDENTES,
    }

    ausencias_semana = estados_ausencias_en_periodo(semana_inicio, semana_fin)
    enlaces_eges = (
        _enlaces_pendientes_eges_semana(semana_inicio, semana_fin, ausencias_semana)
        if _es_administrativo(request.user) else {}
    )
    colores_por_profesional = {}
    indice = {}
    indice_ocupacion = {}
    for bloque in bloques_vigentes_semana:
        indice_ocupacion.setdefault((bloque.consultorio_id, bloque.dia_semana), []).append(bloque)
        if profesionales_filtro and _filtro_profesional_bloque(bloque) not in profesionales_filtro:
            continue
        if solo_residentes and not (
            bloque.tipo_titular in titulares_residentes
            or any(getattr(usuario, 'rol', None) in {'medico_residente', 'jefe_residentes'}
                   for usuario in (bloque.profesional_interno, bloque.profesional_asignado_temporal))
        ):
            continue
        key_profesional = _key_profesional_bloque(bloque)
        estilos = colores_por_profesional.setdefault(
            key_profesional,
            _estilos_profesional(key_profesional),
        )
        bloque.color_bg = estilos['bg']
        bloque.color_dot = estilos['dot']
        bloque.puede_editar_en_grilla = puede_editar_bloque(request.user, bloque)
        bloque.is_focus = bloque.pk == focus_bloque_id
        bloque.fecha_columna = semana_inicio + timedelta(days=bloque.dia_semana)
        bloque.cancelado_fecha = (bloque.pk, bloque.fecha_columna) in excepciones
        bloque.feriado_fecha = bool(feriados_por_fecha.get(bloque.fecha_columna.isoformat()))
        bloque.ausencia_ui = (
            None if bloque.cancelado_fecha
            else ausencias_semana.get((bloque.pk, bloque.fecha_columna))
        )

        bloque.url_eges_pendiente = enlaces_eges.get((bloque.pk, bloque.fecha_columna), '')
        ocurrencia = ocurrencias_nominales.get((bloque.pk, bloque.fecha_columna))
        if (_es_administrativo(request.user) and ocurrencia and ocurrencia.tarea_eges_id
                and ocurrencia.tarea_eges.estado == EstadoTareaEGES.PENDIENTE
                and not ocurrencia.tarea_eges.archivado_prueba_en):
            bloque.url_eges_pendiente = (
                f"{reverse('consultorios:bandeja_eges')}?tarea={ocurrencia.tarea_eges_id}#tarea-{ocurrencia.tarea_eges_id}"
            )
        bloque.ficha_grilla = preparar_ficha_semanal(bloque)
        bloque.puede_proponer_horario = (
            es_referente_consultorios(request.user)
            and bloque.tipo_titular in {'RESIDENTE', 'R1', 'R2', 'R3', 'R4'}
            and not (bloque.residente_fecha or bloque.profesional_asignado_temporal_id or bloque.profesional_interno_id
                     or bloque.profesional_externo_id or bloque.cancelado_fecha or bloque.ausencia_ui)
        )
        bloque.puede_cancelar_feriado = bool(es_jefatura_consultorios(request.user) and bloque.feriado_fecha
                                             and not (bloque.cancelado_fecha or bloque.ausencia_ui))
        bloque.puede_reportar_ausencia = bool(puede_operar_coberturas(request.user)
            and (bloque.profesional_interno_id or bloque.profesional_externo_id)
            and not (bloque.cancelado_fecha or bloque.ausencia_ui))
        bloque.puede_gestionar_ausencia = bool(puede_operar_coberturas(request.user)
                                              and bloque.ausencia_ui and bloque.ausencia_ui.get('url'))
        bloque.tiene_acciones_grilla = any((
            bloque.puede_proponer_horario, bloque.puede_cancelar_feriado, bloque.puede_reportar_ausencia,
            bloque.puede_gestionar_ausencia, bloque.puede_editar_en_grilla, bloque.url_eges_pendiente,
        ))

        key = (bloque.consultorio_id, bloque.dia_semana)
        indice.setdefault(key, []).append(bloque)

    dias = list(DiaSemana)

    propuestas_semana = {}
    if not profesionales_filtro:
        pendientes = PropuestaBloqueResidencia.objects.filter(
            estado='PENDIENTE', fecha__lte=semana_fin,
            consultorio_id__in=[s.pk for s in consultorios_visibles],
        ).select_related('bloque_original')
        for propuesta in pendientes:
            fecha = semana_inicio + timedelta(days=propuesta.fecha.weekday())
            dias_transcurridos = (fecha - propuesta.fecha).days
            if dias_transcurridos < 0:
                continue
            if propuesta.bloque_original_id:
                vigente = propuesta.bloque_original.esta_vigente(fecha)
            else:
                vigente = (
                    (not propuesta.fecha_fin or fecha <= propuesta.fecha_fin)
                    and (propuesta.frecuencia != 'UNICA' or dias_transcurridos == 0)
                    and (propuesta.frecuencia != 'QUINCENAL' or dias_transcurridos % 14 == 0)
                )
            if vigente:
                propuestas_semana.setdefault((propuesta.consultorio_id, fecha.weekday()), []).append(propuesta)

    grilla = []
    for consultorio in consultorios_visibles:
        dias_fila = []
        for dia in dias:
            bloques_celda = indice.get((consultorio.pk, dia.value), [])
            fecha_celda = semana_inicio + timedelta(days=dia.value)
            if mostrar_libres:
                ocupacion = indice_ocupacion.get((consultorio.pk, dia.value), [])
                visibles = {bloque.pk for bloque in bloques_celda}
                items_temporales = []
                for item in _construir_items_celda(ocupacion):
                    if item['tipo'] == 'libre':
                        item['hora_fin'] = min(item['hora_fin'], time(20, 0))
                        if item['hora_inicio'] >= item['hora_fin']:
                            continue
                    elif item['bloque'].pk not in visibles:
                        item['tipo'] = 'ocupado'
                    items_temporales.append(item)
            else:
                items_temporales = [{'tipo': 'bloque', 'bloque': bloque} for bloque in bloques_celda]
            pendientes_celda = propuestas_semana.get((consultorio.pk, dia.value), [])
            propuestas_con_cruce = []
            for propuesta in pendientes_celda:
                hay_cruce = any(
                    b.hora_inicio < propuesta.fin and b.hora_fin > propuesta.inicio
                    and (b.pk, fecha_celda) not in excepciones
                    for b in indice_ocupacion.get((consultorio.pk, dia.value), [])
                ) or any(
                    otra.pk != propuesta.pk and otra.inicio < propuesta.fin and otra.fin > propuesta.inicio
                    for otra in pendientes_celda
                )
                items_temporales.append({'tipo': 'propuesta', 'propuesta': propuesta, 'hay_cruce': hay_cruce})
                if hay_cruce:
                    propuestas_con_cruce.append(propuesta)
            dias_fila.append({
                'fecha_iso': fecha_celda.isoformat(),
                'propuestas_vigentes': fecha_celda >= hoy,
                'propuestas_con_cruce': propuestas_con_cruce,
                'items_temporales': items_temporales,
                'dia': dia,
                'dia_value': dia.value,
                'bloques': bloques_celda,
                'es_referencia': dia.value == dia_referencia_semana,
                'franjas_libres': _calcular_franjas_libres(bloques_celda) if mostrar_libres else [],
                'items_celda': _construir_items_celda(bloques_celda) if mostrar_libres else [],
            })
        grilla.append({
            'consultorio': consultorio,
            'sala_color': colores_por_sala[consultorio.pk],
            'tiene_cruces_pendientes': any(d['propuestas_con_cruce'] for d in dias_fila),
            'dias': dias_fila,
        })

    dias_cabecera = []
    for dia in dias:
        fecha_columna = semana_inicio + timedelta(days=dia.value)
        dias_cabecera.append({
            'label': dia.label,
            'value': dia.value,
            'fecha': fecha_columna,
            'feriados': feriados_por_fecha.get(fecha_columna.isoformat(), []),
            'es_hoy': fecha_columna == hoy,
            'es_referencia': dia.value == dia_referencia_semana,
        })

    params_base = QueryDict(mutable=True)
    params_base['fecha'] = fecha_referencia.isoformat()
    if consultorio_filtro:
        params_base['consultorio'] = str(consultorio_filtro.pk)
    if mostrar_libres:
        params_base['libres'] = '1'
    params_base.setlist('profesional', sorted(profesionales_filtro))
    if solo_residentes:
        params_base['residentes'] = '1'

    params_anterior = params_base.copy()
    params_anterior['fecha'] = (fecha_referencia - timedelta(days=7)).isoformat()

    params_siguiente = params_base.copy()
    params_siguiente['fecha'] = (fecha_referencia + timedelta(days=7)).isoformat()

    params_hoy = params_base.copy()
    params_hoy['fecha'] = hoy.isoformat()

    params_mostrar_libres = params_base.copy()
    params_mostrar_libres['libres'] = '1'
    params_ocultar_libres = params_base.copy()
    params_ocultar_libres.pop('libres', None)
    params_limpiar_filtro = params_base.copy()
    params_limpiar_filtro.pop('profesional', None)
    params_limpiar_filtro.pop('residentes', None)

    context = {
        'grilla': grilla,
        'timeline': preparar_eje_semanal(grilla),
        'consultorios_disponibles': consultorios_activos,
        'consultorio_filtro': consultorio_filtro,
        'calendarios_feriados': calendarios,
        'url_fuente_feriados': URL_FUENTE,
        'dias_cabecera': dias_cabecera,
        'mostrar_libres': mostrar_libres,
        'libres_para_residencia': libres_para_residencia,
        'profesionales_disponibles': profesionales_disponibles,
        'profesionales_filtro': profesionales_filtro,
        'solo_residentes': solo_residentes,
        'filtro_activo': filtro_activo,
        'profesional_filtro': profesional_filtro,
        'tiene_bloques_filtrados': any(
            dia['bloques']
            for fila in grilla
            for dia in fila['dias']
        ),
        'fecha_operativa': fecha_referencia,
        'fecha_operativa_iso': fecha_referencia.isoformat(),
        'semana_inicio': semana_inicio,
        'semana_fin': semana_fin,
        'url_semana_anterior': f"{reverse('consultorios:grilla_semanal')}?{params_anterior.urlencode()}",
        'url_semana_siguiente': f"{reverse('consultorios:grilla_semanal')}?{params_siguiente.urlencode()}",
        'url_semana_actual': f"{reverse('consultorios:grilla_semanal')}?{params_hoy.urlencode()}",
        'url_mostrar_libres': f"{reverse('consultorios:grilla_semanal')}?{params_mostrar_libres.urlencode()}",
        'url_ocultar_libres': f"{reverse('consultorios:grilla_semanal')}?{params_ocultar_libres.urlencode()}",
        'url_limpiar_filtro': f"{reverse('consultorios:grilla_semanal')}?{params_limpiar_filtro.urlencode()}",
        'puede_gestionar_bloques': usuario_puede_gestionar_bloques(request.user),
        'bloque_enfocado': bloque_enfocado,
        'bloque_foco_visible': any(
            bloque.is_focus for fila in grilla for dia in fila['dias'] for bloque in dia['bloques']
        ),
        'bloque_origen_migrado': bloque_origen_migrado,
        'bloques_blandos_pausados': list(BloqueHorario.objects.filter(pk__in=pausados_ids).select_related('consultorio').order_by('hora_inicio')) if pausados_ids else [],
    }
    return render(request, 'consultorios/grilla_semanal.html', context)


@login_required
def cancelar_ocurrencia_feriado(request, pk):
    if not es_jefatura_consultorios(request.user):
        raise PermissionDenied
    if request.method not in ('GET', 'POST'):
        return HttpResponseNotAllowed(['GET', 'POST'])
    fecha = _parse_fecha_operativa(request.POST.get('fecha') if request.method == 'POST' else request.GET.get('fecha'))
    if not fecha:
        raise Http404('Fecha inválida')

    with transaction.atomic():
        bloque = get_object_or_404(
            BloqueHorario.objects.select_for_update(of=('self',)).select_related(
                'consultorio', 'profesional_interno', 'profesional_externo', 'profesional_asignado_temporal'
            ), pk=pk,
        )
        calendario = CalendarioFeriados.objects.filter(anio=fecha.year).first()
        feriados = [
            item for item in (calendario.datos or [])
            if item['fecha'] == fecha.isoformat()
        ] if calendario else []
        if not feriados or fecha.weekday() != bloque.dia_semana or not bloque.esta_vigente(fecha):
            raise Http404('No existe una ocurrencia vigente en un feriado verificado')
        ya_cancelado = ExcepcionBloque.objects.filter(bloque=bloque, fecha=fecha).exists()
        if request.method == 'POST':
            if request.POST.get('confirmar') != 'si':
                messages.error(request, 'Confirmá explícitamente la cancelación.')
            elif FranjaResidencia.objects.filter(
                reserva_aprobada=bloque, fecha=fecha, propuesta_aprobada__isnull=False,
                estado='CONFIRMADA',
            ).exists():
                messages.error(request, 'La ocurrencia tiene un residente confirmado; revisá la tarea EGeS antes de cancelarla.')
            elif not ya_cancelado:
                ExcepcionBloque.objects.get_or_create(bloque=bloque, fecha=fecha, defaults={'creada_por': request.user})
                messages.success(request, 'Ocurrencia cancelada en Consultorios. EGeS y pacientes no fueron modificados.')
                return redirect(f"{reverse('consultorios:grilla_semanal')}?fecha={fecha.isoformat()}")
            else:
                messages.info(request, 'Esta ocurrencia ya estaba cancelada.')
                return redirect(f"{reverse('consultorios:grilla_semanal')}?fecha={fecha.isoformat()}")

    return render(request, 'consultorios/cancelar_ocurrencia_feriado.html', {
        'bloque': bloque, 'fecha': fecha, 'feriados': feriados, 'ya_cancelado': ya_cancelado,
    })


@login_required
def asignacion_rapida_bloques(request):
    """Asignacion masiva de nombres para bloques genericos (R1-R4/Jefes)."""
    if not es_jefatura_consultorios(request.user):
        raise PermissionDenied

    bloques = list(
        BloqueHorario.objects.activos()
        .filter(tipo_titular__in=[
            TipoTitularBloque.RESIDENTE_R1,
            TipoTitularBloque.RESIDENTE_R2,
            TipoTitularBloque.RESIDENTE_R3,
            TipoTitularBloque.RESIDENTE_R4,
            TipoTitularBloque.JEFES_RESIDENTES,
        ])
        .select_related('consultorio', 'profesional_asignado_temporal')
        .order_by('consultorio__nombre', 'dia_semana', 'hora_inicio')
    )

    residentes = list(
        User.objects.filter(
            is_active=True, rol='medico_residente', estado_residencia='ACTIVO'
        )
        .order_by('last_name', 'first_name', 'username')
    )
    jefes = list(
        User.objects.filter(is_active=True, rol__in=['jefe_residentes', 'instructor_residentes'])
        .order_by('last_name', 'first_name', 'username')
    )

    residentes_ids = {u.id for u in residentes}
    jefes_ids = {u.id for u in jefes}
    usuarios_permitidos = {u.id: u for u in (residentes + jefes)}

    if request.method == 'POST':
        actualizados = 0

        for bloque in bloques:
            field_name = f'asignacion_{bloque.pk}'
            valor = (request.POST.get(field_name) or '').strip()

            nuevo_usuario = None
            if valor:
                try:
                    usuario_id = int(valor)
                except ValueError:
                    continue

                if usuario_id not in usuarios_permitidos:
                    continue

                if bloque.tipo_titular in [
                    TipoTitularBloque.RESIDENTE_R1,
                    TipoTitularBloque.RESIDENTE_R2,
                    TipoTitularBloque.RESIDENTE_R3,
                    TipoTitularBloque.RESIDENTE_R4,
                ]:
                    if usuario_id not in residentes_ids:
                        continue
                elif bloque.tipo_titular == TipoTitularBloque.JEFES_RESIDENTES:
                    if usuario_id not in jefes_ids:
                        continue

                nuevo_usuario = usuarios_permitidos[usuario_id]

            if bloque.profesional_asignado_temporal_id != (nuevo_usuario.id if nuevo_usuario else None):
                with transaction.atomic():
                    bloque = BloqueHorario.objects.select_for_update().get(pk=bloque.pk)
                    if FranjaResidencia.objects.filter(
                        reserva_aprobada=bloque, propuesta_aprobada__isnull=False,
                        fecha__gte=timezone.localdate(), estado__in=('RESERVADA', 'CONFIRMADA'),
                    ).exists():
                        messages.error(request, f'El bloque #{bloque.pk} tiene ocurrencias planificadas y no se cambió.')
                        continue
                    bloque.profesional_asignado_temporal = nuevo_usuario
                    bloque.save(update_fields=['profesional_asignado_temporal', 'fecha_modificacion'])
                    actualizados += 1

        if actualizados:
            messages.success(request, f'Se actualizaron {actualizados} asignaciones de bloques genericos.')
        else:
            messages.info(request, 'No hubo cambios de asignacion para guardar.')

        return redirect('consultorios:asignacion_rapida_bloques')

    filas = []
    for bloque in bloques:
        if bloque.tipo_titular in [
            TipoTitularBloque.RESIDENTE_R1,
            TipoTitularBloque.RESIDENTE_R2,
            TipoTitularBloque.RESIDENTE_R3,
            TipoTitularBloque.RESIDENTE_R4,
        ]:
            candidatos = residentes
        else:
            candidatos = jefes

        filas.append({
            'bloque': bloque,
            'dia_label': bloque.get_dia_semana_display(),
            'candidatos': candidatos,
            'tipo_label': bloque.get_tipo_titular_display(),
        })

    return render(request, 'consultorios/asignacion_rapida_bloques.html', {
        'filas': filas,
        'total_bloques': len(filas),
        'total_sin_asignar': len([f for f in filas if not f['bloque'].profesional_asignado_temporal_id]),
        'puede_gestionar_bloques': usuario_puede_gestionar_bloques(request.user),
    })


# ---------------------------------------------------------------------------
# Circuito ausencias / coberturas
# ---------------------------------------------------------------------------

@login_required
def reportar_ausencia_profesional(request):
    if not es_jefatura_consultorios(request.user):
        raise PermissionDenied

    form = AusenciaProfesionalForm(request.POST or None)
    bloque_origen = None
    fecha_origen = None
    volver_url = reverse('consultorios:ausencias_pendientes')
    volver_texto = 'Volver a ausencias'
    origen = request.GET.get('bloque', '')
    if 'bloque' in request.GET:
        if not origen or not origen.isascii() or not origen.isdigit() or len(origen) > 18:
            raise Http404
        bloque_origen = get_object_or_404(
            BloqueHorario.objects.select_related(
                'consultorio', 'profesional_interno', 'profesional_externo',
            ),
            pk=int(origen),
        )
        fecha_origen = _parse_fecha_operativa(request.GET.get('fecha'))
        if not fecha_origen:
            raise Http404
        grilla_url = reverse('consultorios:grilla_semanal')
        volver_url = f'{grilla_url}?{urlencode({"fecha": fecha_origen.isoformat()})}'
        volver_texto = 'Volver a la grilla'
        retorno = _destino_retorno(request, volver_url)
        if urlsplit(retorno).path == grilla_url:
            volver_url = retorno
        if request.method == 'GET':
            if not ocurrencia_gestionable(bloque_origen, fecha_origen):
                messages.warning(request, 'El bloque ya no tiene una ocurrencia activa en esa fecha.')
                return redirect(volver_url)
            profesional = (
                f'interno:{bloque_origen.profesional_interno_id}'
                if bloque_origen.profesional_interno_id
                else f'externo:{bloque_origen.profesional_externo_id}'
            )
            if profesional not in dict(form.fields['profesional'].choices):
                url = reverse('consultorios:reportar_ausencia', args=[bloque_origen.pk])
                return redirect(f'{url}?{urlencode({"fecha": fecha_origen.isoformat()})}')
            form.initial.update({'profesional': profesional, 'fecha_ausencia': fecha_origen})
    else:
        retorno = _destino_retorno(request, volver_url)
        try:
            ruta = resolve(urlsplit(retorno).path).view_name
        except Resolver404:
            ruta = ''
        if ruta in {
            'consultorios:ausencias_pendientes',
            'consultorios:profesionales_lista',
            'consultorios:profesional_editar',
        }:
            volver_url = retorno
            if ruta == 'consultorios:profesionales_lista':
                volver_texto = 'Volver a profesionales'
            elif ruta == 'consultorios:profesional_editar':
                volver_texto = 'Volver a la ficha'
        if request.method == 'GET' and 'profesional' in request.GET:
            profesional = request.GET['profesional']
            if profesional not in dict(form.fields['profesional'].choices) or not profesional:
                raise Http404
            form.initial['profesional'] = profesional
    filas = None
    temporales = False
    token = None
    if request.method == 'POST' and form.is_valid():
        datos = form.cleaned_data
        tipo, profesional_id = datos['profesional'].split(':')
        desde = datos['fecha_ausencia']
        hasta = datos['fecha_fin_ausencia'] or desde
        with transaction.atomic():
            filas, temporales = previsualizar_ausencia_profesional(tipo, profesional_id, desde, hasta)
            firma = {
                'usuario': request.user.pk,
                'profesional': datos['profesional'],
                'desde': desde.isoformat(),
                'hasta': hasta.isoformat(),
                'motivo': datos['motivo'],
                'detalle': datos['detalle_motivo'],
                'filas': [
                    [f['bloque'].pk, f['fecha'].isoformat(), f['estado'],
                     f['bloque'].consultorio.nombre, str(f['bloque'].hora_inicio),
                     str(f['bloque'].hora_fin), f['bloque'].permite_cobertura_residente]
                    for f in filas
                ],
                'temporales': temporales,
            }
            nuevas = [f for f in filas if f['estado'] == 'A registrar']
            if request.POST.get('accion') == 'confirmar':
                try:
                    anterior = signing.loads(request.POST.get('vista_previa', ''), salt='ausencia-profesional', max_age=3600)
                except signing.BadSignature:
                    anterior = None
                if anterior != firma:
                    form.add_error(None, 'La vista previa cambió o venció. Revisá nuevamente antes de confirmar.')
                elif temporales:
                    form.add_error(None, 'Hay asignaciones temporales que requieren revisión; no se registró la ausencia.')
                elif not nuevas:
                    form.add_error(None, 'No hay nuevas ocurrencias para registrar.')
                else:
                    creadas = 0
                    for fila in nuevas:
                        bloque, fecha = fila['bloque'], fila['fecha']
                        ausencia, creada = AusenciaCobertura.objects.get_or_create(
                            bloque=bloque, fecha_ausencia=fecha,
                            defaults={
                                'fecha_fin_ausencia': hasta if hasta != desde else None,
                                'profesional_ausente_interno_id': bloque.profesional_interno_id,
                                'profesional_ausente_externo_id': bloque.profesional_externo_id,
                                'motivo': datos['motivo'], 'detalle_motivo': datos['detalle_motivo'],
                                'reportado_por': request.user,
                            },
                        )
                        if not creada:
                            transaction.set_rollback(True)
                            form.add_error(None, 'Otra persona registró una de estas ausencias. Revisá nuevamente las agendas.')
                            break
                        creadas += 1
                        if bloque.permite_cobertura_residente:
                            try:
                                propuesta = sugerir_cobertura(bloque, fecha)
                            except (SinResidentesDisponiblesError, BloqueNoCubreError):
                                continue
                            if propuesta['candidatos']:
                                ausencia.residente_sugerido = propuesta['candidatos'][0]['usuario']
                                ausencia.estado = EstadoAusenciaCobertura.PROPUESTA
                                ausencia.save(update_fields=['residente_sugerido', 'estado', 'fecha_modificacion'])
                    else:
                        messages.success(request, f'Ocurrencias registradas: {creadas}. Revisá cada cobertura en la bandeja.')
                        return redirect('consultorios:ausencias_pendientes')
            token = signing.dumps(firma, salt='ausencia-profesional')

    return render(request, 'consultorios/ausencia_profesional.html', {
        'form': form, 'filas': filas, 'temporales': temporales, 'vista_previa': token,
        'hay_nuevas': bool(filas and any(f['estado'] == 'A registrar' for f in filas)),
        'bloque_origen': bloque_origen, 'fecha_origen': fecha_origen, 'volver_url': volver_url,
        'volver_texto': volver_texto,
    })


def _fechas_del_bloque_en_rango(dia_semana: int, fecha_inicio, fecha_fin):
    """
    Retorna la lista de fechas en [fecha_inicio, fecha_fin] cuyo weekday()
    coincide con dia_semana (0=Lunes … 6=Domingo).
    Límite de seguridad: máximo 365 días de rango.
    """
    from datetime import timedelta
    if fecha_fin < fecha_inicio:
        return []
    delta = (fecha_fin - fecha_inicio).days
    delta = min(delta, 364)  # tope de seguridad
    return [
        fecha_inicio + timedelta(days=i)
        for i in range(delta + 1)
        if (fecha_inicio + timedelta(days=i)).weekday() == dia_semana
    ]


@login_required
def reportar_ausencia(request, pk):
    """
    GET : Muestra el formulario para reportar ausencia (puntual o rango).
    POST: Para un día único → crea 1 AusenciaCobertura y muestra candidatos inline.
          Para un rango   → detecta las fechas del día de semana del bloque dentro
                            del rango, crea un registro por cada una y redirige a
                            la grilla con mensaje resumen.
    """
    if not puede_operar_coberturas(request.user):
        raise PermissionDenied

    bloque = get_object_or_404(
        BloqueHorario.objects.select_related(
            'consultorio', 'profesional_interno', 'profesional_externo'
        ),
        pk=pk,
    )

    if not (bloque.profesional_interno_id or bloque.profesional_externo_id):
        messages.warning(request, 'El bloque no tiene profesional titular para reportar una ausencia.')
        return redirect('consultorios:grilla_semanal')

    form = AusenciaCoberturaForm(
        request.POST or None,
        initial={'fecha_ausencia': _parse_fecha_operativa(request.GET.get('fecha'))}
        if request.GET.get('fecha') else None,
    )
    ausencia = None
    candidatos = None
    advertencias = []
    error_cobertura = None
    ausencia_existente = None

    if request.method == 'POST' and form.is_valid():
        fecha_inicio = form.cleaned_data['fecha_ausencia']
        fecha_fin = form.cleaned_data.get('fecha_fin_ausencia')
        motivo = form.cleaned_data['motivo']
        detalle_motivo = form.cleaned_data.get('detalle_motivo', '')

        es_rango = bool(fecha_fin and fecha_fin != fecha_inicio)

        if not es_rango and not ocurrencia_gestionable(bloque, fecha_inicio):
            form.add_error('fecha_ausencia', 'No hay una ocurrencia activa de este bloque en esa fecha.')
        else:
            if es_rango:
                titular = (
                    {'profesional_interno_id': bloque.profesional_interno_id}
                    if bloque.profesional_interno_id
                    else {'profesional_externo_id': bloque.profesional_externo_id}
                )
                bloques = BloqueHorario.objects.activos().filter(
                    fecha_inicio_vigencia__lte=fecha_fin, **titular,
                ).filter(Q(fecha_fin_vigencia__isnull=True) | Q(fecha_fin_vigencia__gte=fecha_inicio))
            else:
                bloques = [bloque]

            creadas = omitidas = 0
            with transaction.atomic():
                for b in bloques:
                    fechas = (
                        _fechas_del_bloque_en_rango(b.dia_semana, fecha_inicio, fecha_fin)
                        if es_rango else [fecha_inicio]
                    )
                    canceladas = set(ExcepcionBloque.objects.filter(
                        bloque=b, fecha__in=fechas
                    ).values_list('fecha', flat=True))
                    for fecha in fechas:
                        if fecha in canceladas or not b.esta_vigente(fecha):
                            continue
                        actual, creada = AusenciaCobertura.objects.get_or_create(
                            bloque=b, fecha_ausencia=fecha,
                            defaults={
                                'fecha_fin_ausencia': fecha_fin if es_rango else None,
                                'profesional_ausente_interno_id': b.profesional_interno_id,
                                'profesional_ausente_externo_id': b.profesional_externo_id,
                                'motivo': motivo,
                                'detalle_motivo': detalle_motivo,
                                'reportado_por': request.user,
                            },
                        )
                        if not creada:
                            omitidas += 1
                            if not es_rango:
                                ausencia_existente = actual
                                form.add_error('fecha_ausencia', 'Ya existe una ausencia para esta fecha.')
                            continue
                        creadas += 1
                        if not es_rango:
                            ausencia = actual
                        if b.permite_cobertura_residente and es_jefatura_consultorios(request.user):
                            try:
                                propuesta = sugerir_cobertura(b, fecha)
                                elegibles = propuesta['candidatos']
                                if elegibles:
                                    actual.residente_sugerido = elegibles[0]['usuario']
                                    actual.estado = EstadoAusenciaCobertura.PROPUESTA
                                    actual.save(update_fields=['residente_sugerido', 'estado', 'fecha_modificacion'])
                                if not es_rango:
                                    candidatos = elegibles
                                    advertencias = propuesta.get('advertencias', [])
                            except (SinResidentesDisponiblesError, BloqueNoCubreError) as exc:
                                if not es_rango:
                                    error_cobertura = str(exc)

            if es_rango:
                if not (creadas or omitidas):
                    form.add_error('fecha_ausencia', 'No hay bloques vigentes que afecte este rango.')
                else:
                    messages.success(request, f'Ocurrencias registradas: {creadas}. Ya registradas: {omitidas}.')
                    return redirect('consultorios:ausencias_pendientes')

    return render(request, 'consultorios/reportar_ausencia.html', {
        'bloque': bloque,
        'form': form,
        'ausencia': ausencia,
        'candidatos': candidatos,
        'advertencias': advertencias,
        'error_cobertura': error_cobertura,
        'ausencia_existente': ausencia_existente,
    })


def _url_gestion_ausencia(pk):
    return reverse('consultorios:resolver_ausencia', args=[pk])


_ESTADOS_AUSENCIA_PENDIENTE = (EstadoAusenciaCobertura.REPORTADA, EstadoAusenciaCobertura.PROPUESTA)
_ROLES_REEMPLAZO_PROFESIONAL = ('medico_staff', 'jefe_servicio')


def _ausencias_mismo_reporte(ausencia):
    base = AusenciaCobertura.objects.filter(
        estado__in=_ESTADOS_AUSENCIA_PENDIENTE, archivado_prueba_en__isnull=True,
    )
    if not ausencia.fecha_fin_ausencia:
        return base.filter(pk=ausencia.pk)
    return base.filter(
        profesional_ausente_interno_id=ausencia.profesional_ausente_interno_id,
        profesional_ausente_externo_id=ausencia.profesional_ausente_externo_id,
        fecha_fin_ausencia=ausencia.fecha_fin_ausencia, reportado_por_id=ausencia.reportado_por_id,
        motivo=ausencia.motivo, detalle_motivo=ausencia.detalle_motivo,
        bloque__tipo_actividad=ausencia.bloque.tipo_actividad,
    )


def _profesional_ocupado(fecha, inicio, fin, interno=None, externo=None, excluir_franja_id=None):
    if interno:
        titular = Q(profesional_interno=interno) | Q(profesional_asignado_temporal=interno)
        cobertura = Q(reemplazo_interno=interno) | Q(residente_asignado=interno)
        extra = Q(profesional_interno=interno)
    else:
        titular = Q(profesional_externo=externo)
        cobertura = Q(reemplazo_externo=externo)
        extra = titular
    return (
        any(b.esta_vigente(fecha) for b in BloqueHorario.objects.activos().filter(
            titular, dia_semana=fecha.weekday(), hora_inicio__lt=fin, hora_fin__gt=inicio))
        or (interno is not None and FranjaResidencia.objects.filter(
            propuesta_aprobada__isnull=False, residente_nominal=interno, estado='CONFIRMADA',
            fecha=fecha, inicio__lt=fin, fin__gt=inicio,
        ).exclude(pk=excluir_franja_id).exists())
        or AusenciaCobertura.objects.filter(
            Q(profesional_ausente_interno=interno) if interno else Q(profesional_ausente_externo=externo),
            fecha_ausencia=fecha, archivado_prueba_en__isnull=True,
        ).exclude(estado=EstadoAusenciaCobertura.CANCELADA).exists()
        or AusenciaCobertura.objects.filter(
            cobertura, fecha_ausencia=fecha, estado=EstadoAusenciaCobertura.CONFIRMADA,
            bloque__hora_inicio__lt=fin, bloque__hora_fin__gt=inicio,
        ).exists()
        or SolicitudAgendaExtra.objects.filter(
            extra, estado=EstadoSolicitudExtra.APROBADA,
            fecha_solicitada=fecha, hora_inicio__lt=fin, hora_fin__gt=inicio,
        ).exists()
    )


def _profesional_confirmado(request, *, interno_qs, externo_qs):
    valor = request.POST.get('profesional', '')
    tipo, _, clave = valor.partition(':')
    if not clave.isascii() or not clave.isdigit() or len(clave) > 18:
        return None, None
    clave = int(clave)
    if tipo == 'interno':
        return interno_qs.select_for_update().filter(pk=clave).first(), None
    if tipo == 'externo':
        return None, externo_qs.select_for_update().filter(pk=clave).first()
    return None, None


def _profesionales_cobertura():
    return (
        User.objects.filter(is_active=True, rol__in=_ROLES_REEMPLAZO_PROFESIONAL)
        .order_by('last_name', 'first_name', 'username'),
        ProfesionalExterno.objects.filter(esta_activo=True).order_by('apellido', 'nombre'),
    )


@require_POST
@login_required
def confirmar_cobertura_profesional(request, ausencia_pk):
    if not puede_operar_coberturas(request.user):
        raise PermissionDenied
    destino = _url_gestion_ausencia(ausencia_pk)
    origen = get_object_or_404(AusenciaCobertura, pk=ausencia_pk, archivado_prueba_en__isnull=True)
    raw = request.POST.getlist('ausencias')
    if not raw or len(raw) > 60 or any(not id.isascii() or not id.isdigit() or len(id) > 18 for id in raw):
        messages.error(request, 'Elegí las fechas acordadas.')
        return redirect(destino)
    ids = {int(id) for id in raw}
    if request.POST.get('practica_verificada') != '1':
        messages.error(request, 'Confirmá que el reemplazo está habilitado para la misma práctica y aceptó las fechas.')
        return redirect(destino)
    registrado = request.POST.get('eges_registrado') == '1'
    with transaction.atomic():
        interno_qs, externo_qs = _profesionales_cobertura()
        interno, externo = _profesional_confirmado(request, interno_qs=interno_qs, externo_qs=externo_qs)
        if not (interno or externo):
            messages.error(request, 'Elegí un profesional activo.')
            return redirect(destino)
        turnos = list(_ausencias_mismo_reporte(origen).select_for_update()
                      .filter(pk__in=ids).order_by('pk'))
        if len(turnos) != len(ids):
            messages.error(request, 'Alguna fecha ya no está pendiente. Volvé a revisar la selección.')
            return redirect(destino)
        revisados = []
        for turno in turnos:
            b, fecha = turno.bloque, turno.fecha_ausencia
            cruza_seleccion = any(d == fecha and a < b.hora_fin and z > b.hora_inicio
                                  for d, a, z in revisados)
            if (not ocurrencia_gestionable(b, fecha) or cruza_seleccion
                    or _profesional_ocupado(fecha, b.hora_inicio, b.hora_fin, interno, externo)):
                messages.error(request, f'{fecha:%d/%m/%Y}: el turno cambió o el profesional no está disponible. No se guardó ninguna fecha.')
                return redirect(destino)
            revisados.append((fecha, b.hora_inicio, b.hora_fin))
        for turno in turnos:
            turno.reemplazo_interno, turno.reemplazo_externo = interno, externo
            turno.residente_sugerido = None
            turno.estado = EstadoAusenciaCobertura.CONFIRMADA
            turno.save(update_fields=['reemplazo_interno', 'reemplazo_externo', 'residente_sugerido',
                                      'estado', 'fecha_modificacion'])
            b = turno.bloque
            tareas = list(TareaAgendaEGES.objects.select_for_update().filter(
                accion=AccionEGES.REASIGNAR, origen=OrigenTareaEGES.AUSENCIA_CON_COBERTURA,
                estado=EstadoTareaEGES.PENDIENTE, archivado_prueba_en__isnull=True,
                fecha_afectada=turno.fecha_ausencia,
                consultorio_id=b.consultorio_id, hora_inicio=b.hora_inicio, hora_fin=b.hora_fin,
                profesional_interno=interno, profesional_externo=externo,
            )[:2])
            if len(tareas) != 1:
                transaction.set_rollback(True)
                messages.error(request, 'No se pudo identificar una única tarea de EGeS por fecha. No se guardó ninguna.')
                return redirect(destino)
            if registrado:
                tareas[0].marcar_ejecutada(usuario=request.user)
    primera = min(turnos, key=lambda a: (a.fecha_ausencia, a.bloque.hora_inicio))
    messages.success(request, f'Cobertura confirmada para {len(turnos)} turno(s). ' + (
        'Quedó registrada la carga manual en EGeS.' if registrado else 'Quedó una tarea de EGeS por fecha.'))
    return redirect(f"{reverse('consultorios:grilla_semanal')}?fecha={primera.fecha_ausencia.isoformat()}#bloque-{primera.bloque_id}")


@require_POST
@login_required
def reutilizar_franja_ausencia(request, ausencia_pk):
    if not puede_operar_coberturas(request.user):
        raise PermissionDenied
    destino = _url_gestion_ausencia(ausencia_pk)
    accion = request.POST.get('accion')
    with transaction.atomic():
        ausencia = get_object_or_404(AusenciaCobertura.objects.select_for_update(), pk=ausencia_pk)
        b, fecha = ausencia.bloque, ausencia.fecha_ausencia
        if ausencia.estado != EstadoAusenciaCobertura.SIN_COBERTURA or ausencia.agenda_alternativa_id:
            messages.error(request, 'La ausencia debe estar cerrada y sin otra agenda confirmada.')
            return redirect(destino)
        if accion == 'retirar' and ausencia.practica_alternativa:
            ausencia.practica_alternativa = ausencia.detalle_practica_alternativa = ''
            ausencia.save(update_fields=['practica_alternativa', 'detalle_practica_alternativa', 'fecha_modificacion'])
            messages.success(request, 'Se retiró la oferta. La sala conserva su reserva.')
            return redirect(destino)
        if accion == 'asignar':
            qs_i, qs_e = _profesionales_cobertura()
            qs_i = User.objects.filter(is_active=True, rol__in=(*_ROLES_REEMPLAZO_PROFESIONAL, 'medico_residente'))
            interno, externo = _profesional_confirmado(request, interno_qs=qs_i, externo_qs=qs_e)
            if interno and interno.rol == 'medico_residente' and es_administracion_consultorios(request.user):
                raise PermissionDenied
            if not (interno or externo) or not ausencia.practica_alternativa:
                messages.error(request, 'Primero ofrecé la franja y elegí un profesional activo.')
                return redirect(destino)
        if accion not in ('ofrecer', 'asignar') or request.POST.get('recursos_verificados') != '1':
            messages.error(request, 'Confirmá que se pueden usar la sala y el equipo para esa práctica.')
            return redirect(destino)
        sala = Consultorio.objects.select_for_update().get(pk=b.consultorio_id)
        reservas = SolicitudAgendaExtra.objects.filter(
            consultorio=sala, estado=EstadoSolicitudExtra.APROBADA, fecha_solicitada=fecha,
            hora_inicio__lt=b.hora_fin, hora_fin__gt=b.hora_inicio,
        )
        vecinos = BloqueHorario.objects.activos().filter(
            consultorio=sala, dia_semana=fecha.weekday(), hora_inicio__lt=b.hora_fin, hora_fin__gt=b.hora_inicio,
        ).exclude(pk=b.pk)
        if (not sala.esta_activo or not ocurrencia_gestionable(b, fecha) or reservas.exists()
                or any(x.esta_vigente(fecha) for x in vecinos) or not equipo_para_reutilizacion(b, fecha)):
            messages.error(request, 'No se pudo verificar la disponibilidad de la sala y el ecógrafo. No se hizo ningún cambio.')
            return redirect(destino)
        if accion == 'ofrecer':
            actividad = request.POST.get('practica', '')
            detalle = request.POST.get('detalle_practica', '').strip()
            if actividad not in {TipoActividad.ECO_GENERAL, TipoActividad.ECO_DOPPLER} or not 3 <= len(detalle) <= 120:
                messages.error(request, 'Indicá la categoría y describí la práctica alternativa.')
                return redirect(destino)
            ausencia.practica_alternativa, ausencia.detalle_practica_alternativa = actividad, detalle
            ausencia.save(update_fields=['practica_alternativa', 'detalle_practica_alternativa', 'fecha_modificacion'])
            messages.success(request, 'Franja disponible para ofrecer manualmente. No se enviaron avisos ni se modificó EGeS.')
            return redirect(destino)
        if _profesional_ocupado(fecha, b.hora_inicio, b.hora_fin, interno, externo):
            messages.error(request, 'Ese profesional no está disponible en esta fecha y horario.')
            return redirect(destino)
        if interno and interno.rol == 'medico_residente':
            # No usar las reglas de cobertura de la práctica original: verificar licencias y guardias para el nuevo uso.
            if not residente_disponible_para_reutilizacion(interno, fecha, b.hora_inicio, b.hora_fin):
                messages.error(request, 'El residente tiene una ausencia o guardia que impide asignarlo.')
                return redirect(destino)
        nueva = SolicitudAgendaExtra.objects.create(
            solicitante=request.user, consultorio=sala, profesional_interno=interno, profesional_externo=externo,
            fecha_solicitada=fecha, hora_inicio=b.hora_inicio, hora_fin=b.hora_fin,
            tipo_actividad=ausencia.practica_alternativa, motivo='Otra práctica: ' + ausencia.detalle_practica_alternativa,
        )
        nueva.aprobar(jefe=request.user)
        if request.POST.get('eges_registrado') == '1':
            nueva.tarea_eges.marcar_ejecutada(usuario=request.user)
        ausencia.agenda_alternativa = nueva
        ausencia.save(update_fields=['agenda_alternativa', 'fecha_modificacion'])
    messages.success(request, 'Nueva agenda confirmada solo para esa fecha. La agenda original sigue cerrada sin cobertura.')
    return redirect(f"{reverse('consultorios:grilla_semanal')}?fecha={fecha.isoformat()}#bloque-{b.pk}")


@login_required
def resolver_ausencia(request, ausencia_pk):
    if not puede_operar_coberturas(request.user):
        raise PermissionDenied
    ausencia = get_object_or_404(
        AusenciaCobertura.objects.select_related('bloque__consultorio', 'residente_asignado'),
        pk=ausencia_pk,
    )
    candidatos, aviso = [], ''
    if ausencia.archivado_prueba_en:
        return redirect('consultorios:ausencias_historial')
    pendiente = ausencia.estado in _ESTADOS_AUSENCIA_PENDIENTE
    if pendiente and ocurrencia_gestionable(ausencia.bloque, ausencia.fecha_ausencia):
        if ausencia.bloque.permite_cobertura_residente and not es_administracion_consultorios(request.user):
            try:
                candidatos = sugerir_cobertura(ausencia.bloque, ausencia.fecha_ausencia, limite=None)['candidatos']
            except (SinResidentesDisponiblesError, BloqueNoCubreError) as exc:
                aviso = (
                    f'{exc} Si no conseguís un reemplazo habilitado, revisá si corresponde '
                    'deshabilitar la agenda original en EGeS.'
                )
        elif not ausencia.bloque.permite_cobertura_residente:
            aviso = (
                'Esta práctica no se cubre con residentes. Revisá su agenda en EGeS '
                'y evaluá si la sala y el equipo se pueden usar para otra práctica.'
            )
    elif pendiente:
        aviso = 'La ocurrencia ya no está activa o fue cancelada. No se puede asignar cobertura.'
    eges_cobertura_registrada = False
    if pendiente:
        _anotar_estado_eges_ausencias([ausencia])
    elif ausencia.estado == EstadoAusenciaCobertura.CONFIRMADA and ausencia.nombre_reemplazo():
        eges_cobertura_registrada = TareaAgendaEGES.objects.filter(
            consultorio_id=ausencia.bloque.consultorio_id, fecha_afectada=ausencia.fecha_ausencia,
            hora_inicio=ausencia.bloque.hora_inicio, hora_fin=ausencia.bloque.hora_fin,
            profesional_interno_id=ausencia.residente_asignado_id or ausencia.reemplazo_interno_id,
            profesional_externo_id=ausencia.reemplazo_externo_id,
            accion=AccionEGES.REASIGNAR, origen=OrigenTareaEGES.AUSENCIA_CON_COBERTURA,
            estado=EstadoTareaEGES.EJECUTADO,
        ).exists()
    fechas_cobertura, internos, externos = [], [], []
    if pendiente and _es_administrativo(request.user):
        fechas_cobertura = _ausencias_mismo_reporte(ausencia).select_related(
            'bloque__consultorio').order_by('fecha_ausencia', 'bloque__hora_inicio')[:60]
        internos, externos = _profesionales_cobertura()
    reutilizables_internos, reutilizables_externos = [], []
    if ausencia.estado == EstadoAusenciaCobertura.SIN_COBERTURA and _es_administrativo(request.user):
        reutilizables_internos = User.objects.filter(
            is_active=True, rol__in=(*_ROLES_REEMPLAZO_PROFESIONAL, 'medico_residente'),
        ).order_by('last_name', 'first_name')
        if es_administracion_consultorios(request.user):
            reutilizables_internos = reutilizables_internos.exclude(rol='medico_residente')
        _, reutilizables_externos = _profesionales_cobertura()
    return render(request, 'consultorios/resolver_ausencia.html', {
        'ausencia': ausencia, 'candidatos': candidatos, 'aviso': aviso,
        'pendiente': pendiente,
        'fechas_cobertura': fechas_cobertura, 'internos': internos, 'externos': externos,
        'reutilizables_internos': reutilizables_internos, 'reutilizables_externos': reutilizables_externos,
        'practicas_reutilizables': [(v, label) for v, label in TipoActividad.choices if v in (TipoActividad.ECO_GENERAL, TipoActividad.ECO_DOPPLER)],
        'eges_cobertura_registrada': eges_cobertura_registrada,
        'puede_gestionar_eges': _es_administrativo(request.user),
    })


@require_POST
@login_required
def confirmar_cobertura(request, ausencia_pk, residente_pk=None):
    if not es_jefatura_consultorios(request.user):
        raise PermissionDenied

    destino = _url_gestion_ausencia(ausencia_pk)
    registrado = request.POST.get('eges_registrado') == '1'
    if registrado and not _es_administrativo(request.user):
        raise PermissionDenied
    if residente_pk is None:
        try:
            residente_pk = int(request.POST.get('residente', ''))
        except (TypeError, ValueError):
            messages.error(request, 'Elegí un residente para confirmar la cobertura.')
            return redirect(destino)

    with transaction.atomic():
        residente = get_object_or_404(User.objects.select_for_update(), pk=residente_pk, is_active=True)
        if not residente.es_residente_activo() or es_administracion_consultorios(request.user):
            raise PermissionDenied
        ausencia = get_object_or_404(AusenciaCobertura.objects.select_for_update(), pk=ausencia_pk)
        if ausencia.archivado_prueba_en or ausencia.estado not in _ESTADOS_AUSENCIA_PENDIENTE:
            messages.info(request, 'La ausencia ya fue resuelta.')
            return redirect(destino)
        bloque = ausencia.bloque
        fecha = ausencia.fecha_ausencia
        if not ocurrencia_gestionable(bloque, fecha):
            messages.error(request, 'La ocurrencia ya no está activa o fue cancelada.')
            return redirect(destino)
        try:
            candidatos = sugerir_cobertura(bloque, fecha, limite=None)['candidatos']
        except (SinResidentesDisponiblesError, BloqueNoCubreError) as exc:
            messages.error(request, str(exc))
            return redirect(destino)
        if residente.pk not in {c['usuario'].pk for c in candidatos}:
            messages.error(request, 'Ese residente ya no está disponible para esta fecha y horario.')
            return redirect(destino)
        ausencia.residente_asignado = residente
        ausencia.estado = EstadoAusenciaCobertura.CONFIRMADA
        ausencia.save(update_fields=['residente_asignado', 'estado', 'fecha_modificacion'])

        if registrado:
            tareas = TareaAgendaEGES.objects.select_for_update().filter(
                accion=AccionEGES.REASIGNAR, origen=OrigenTareaEGES.AUSENCIA_CON_COBERTURA,
                estado=EstadoTareaEGES.PENDIENTE, archivado_prueba_en__isnull=True, consultorio_id=bloque.consultorio_id,
                fecha_afectada=fecha, hora_inicio=bloque.hora_inicio, hora_fin=bloque.hora_fin,
                profesional_interno_id=residente.pk, profesional_externo__isnull=True,
            )
            unicas = list(tareas[:2])
            if len(unicas) != 1:
                transaction.set_rollback(True)
                messages.error(request, 'No se pudo identificar la tarea de EGeS. Revisá la bandeja antes de confirmar.')
                return redirect(destino)
            unicas[0].marcar_ejecutada(usuario=request.user)
    if registrado:
        messages.success(request, 'Cobertura confirmada y reasignación registrada en EGeS.')
        return redirect(f"{reverse('consultorios:grilla_semanal')}?fecha={fecha.isoformat()}#bloque-{bloque.pk}")
    messages.success(request, 'Cobertura confirmada en Consultorios. Falta reflejarla en EGeS.')
    return redirect(f"{reverse('consultorios:grilla_semanal')}?fecha={fecha.isoformat()}#bloque-{bloque.pk}")


@require_POST
@login_required
def cerrar_ausencia_sin_cobertura(request, ausencia_pk):
    if not puede_operar_coberturas(request.user):
        raise PermissionDenied
    registrado = request.POST.get('eges_registrado') == '1'
    destino = _url_gestion_ausencia(ausencia_pk)
    with transaction.atomic():
        ausencia = get_object_or_404(AusenciaCobertura.objects.select_for_update(), pk=ausencia_pk)
        if ausencia.archivado_prueba_en or ausencia.estado not in _ESTADOS_AUSENCIA_PENDIENTE:
            messages.info(request, 'La ausencia ya fue resuelta.')
            return redirect(destino)
        _anotar_estado_eges_ausencias([ausencia])
        if not ausencia.eges_deshabilitada_registrada and not registrado:
            messages.error(request, 'Primero registrá y verificá la deshabilitación manual en EGeS.')
            return redirect(destino)
        if registrado and not ausencia.eges_deshabilitada_registrada:
            tareas = TareaAgendaEGES.objects.select_for_update().filter(
                accion=AccionEGES.DESHABILITAR, origen=OrigenTareaEGES.AUSENCIA_SIN_COBERTURA,
                estado=EstadoTareaEGES.PENDIENTE, archivado_prueba_en__isnull=True, consultorio_id=ausencia.bloque.consultorio_id,
                fecha_afectada=ausencia.fecha_ausencia, hora_inicio=ausencia.bloque.hora_inicio,
                hora_fin=ausencia.bloque.hora_fin, profesional_interno_id=ausencia.profesional_ausente_interno_id,
                profesional_externo_id=ausencia.profesional_ausente_externo_id,
            )
            unicas = list(tareas[:2])
            if len(unicas) != 1:
                messages.error(request, 'No se encontró una única tarea. Revisá la bandeja de EGeS antes de cerrar.')
                return redirect(destino)
            unicas[0].marcar_ejecutada(usuario=request.user)
        ausencia.estado = EstadoAusenciaCobertura.SIN_COBERTURA
        ausencia.residente_sugerido = None
        ausencia.save(update_fields=['estado', 'residente_sugerido', 'fecha_modificacion'])
    messages.success(request, 'Ausencia cerrada sin cobertura. La sala conserva su reserva.')
    return redirect(destino)


def _anotar_estado_eges_ausencias(ausencias):
    if not ausencias:
        return
    coincidencias = set(
        TareaAgendaEGES.objects.filter(
            estado=EstadoTareaEGES.EJECUTADO,
            accion=AccionEGES.DESHABILITAR,
            origen=OrigenTareaEGES.AUSENCIA_SIN_COBERTURA,
            fecha_afectada__in={a.fecha_ausencia for a in ausencias},
            consultorio_id__in={a.bloque.consultorio_id for a in ausencias},
        ).values_list(
            'fecha_afectada', 'consultorio_id', 'hora_inicio', 'hora_fin',
            'profesional_interno_id', 'profesional_externo_id',
        )
    )
    for a in ausencias:
        a.eges_deshabilitada_registrada = (
            a.fecha_ausencia, a.bloque.consultorio_id, a.bloque.hora_inicio,
            a.bloque.hora_fin, a.profesional_ausente_interno_id,
            a.profesional_ausente_externo_id,
        ) in coincidencias


def _secciones_pendientes(registros, fecha_operativa, *, foco=None):
    hoy = timezone.localdate()
    grupos = [[], [], [], []]
    for registro in registros:
        fecha = fecha_operativa(registro)
        indice = 2 if fecha is None else 0 if fecha == hoy else 1 if fecha > hoy else 3
        grupos[indice].append(registro)
    for indice, grupo in enumerate(grupos):
        if indice != 2:
            # El orden horario preestablecido se conserva para una misma fecha.
            grupo.sort(key=fecha_operativa, reverse=indice == 3)
    return [
        {'titulo': titulo, 'items': grupo, 'plegada': indice == 3,
         'abierta': foco is not None and any(r.pk == foco for r in grupo)}
        for indice, (titulo, grupo) in enumerate(zip(
            ('Hoy', 'Próximos', 'Sin fecha operativa', 'Fechas pasadas sin resolver'), grupos,
        )) if grupo
    ]


def _sujetos_archivo_prueba(tipo):
    if tipo == 'ausencia':
        modelo, estados = AusenciaCobertura, _ESTADOS_AUSENCIA_PENDIENTE
        pendientes, historial = 'ausencias_pendientes', 'ausencias_historial'
    elif tipo == 'eges':
        modelo, estados = TareaAgendaEGES, (EstadoTareaEGES.PENDIENTE,)
        pendientes, historial = 'bandeja_eges', 'historial_eges'
    else:
        raise Http404
    return modelo, estados, pendientes, historial


@require_POST
@login_required
def archivo_prueba_lote(request, tipo):
    if not request.user.is_superuser:
        raise PermissionDenied
    modelo, estados, pendientes, _ = _sujetos_archivo_prueba(tipo)
    destino = f'consultorios:{pendientes}'
    seleccion = request.POST.getlist('seleccion')
    if (not seleccion or len(seleccion) > 500
            or any(not pk.isascii() or not pk.isdigit() or len(pk) > 18 for pk in seleccion)):
        messages.warning(request, 'Seleccioná entre 1 y 500 registros de prueba.')
        return redirect(destino)
    ids = {int(pk) for pk in seleccion}
    with transaction.atomic():
        validos = list(modelo.objects.select_for_update().filter(
            pk__in=ids, estado__in=estados, archivado_prueba_en__isnull=True,
        ).order_by('pk').values_list('pk', flat=True))
        if set(validos) != ids:
            messages.warning(request, 'La selección cambió. No se archivó ningún registro; revisá la bandeja.')
            return redirect(destino)
        # Es una clasificación administrativa, no una transición del circuito clínico.
        modelo.objects.filter(pk__in=validos).update(
            archivado_prueba_en=timezone.now(), archivado_prueba_por=request.user,
        )
    messages.success(request, f'Registros archivados como prueba: {len(validos)}. No se modificó la agenda ni EGeS.')
    return redirect(destino)


@require_POST
@login_required
def archivo_prueba(request, tipo, pk):
    if not request.user.is_superuser:
        raise PermissionDenied
    modelo, estados, pendientes, historial = _sujetos_archivo_prueba(tipo)
    operacion = request.POST.get('operacion')
    if operacion not in ('archivar', 'restaurar'):
        from django.http import HttpResponseBadRequest
        return HttpResponseBadRequest()
    with transaction.atomic():
        item = get_object_or_404(modelo.objects.select_for_update(), pk=pk)
        if item.estado not in estados:
            messages.warning(request, 'Solo se pueden archivar o restaurar pendientes de prueba.')
        elif operacion == 'archivar' and not item.archivado_prueba_en:
            item.archivado_prueba_en = timezone.now()
            item.archivado_prueba_por = request.user
            item.save(update_fields=['archivado_prueba_en', 'archivado_prueba_por'])
            messages.success(request, 'Archivado como prueba. No se cambió la agenda ni se registró una acción en EGeS.')
        elif operacion == 'restaurar' and item.archivado_prueba_en:
            item.archivado_prueba_en = None
            item.archivado_prueba_por = None
            item.save(update_fields=['archivado_prueba_en', 'archivado_prueba_por'])
            messages.success(request, 'El registro volvió a los pendientes.')
    return redirect(f'consultorios:{historial if operacion == "restaurar" else pendientes}')


@login_required
def ausencias_pendientes(request):
    if not puede_operar_coberturas(request.user):
        raise PermissionDenied

    ausencias = list(AusenciaCobertura.objects
        .filter(estado__in=_ESTADOS_AUSENCIA_PENDIENTE, archivado_prueba_en__isnull=True)
        .select_related(
            'bloque__consultorio', 'profesional_ausente_interno',
            'profesional_ausente_externo', 'residente_sugerido',
        )
        .order_by('fecha_ausencia', 'bloque__hora_inicio', 'bloque__consultorio__nombre', 'pk'))
    _anotar_estado_eges_ausencias(ausencias)
    return render(request, 'consultorios/ausencias_pendientes.html', {
        'ausencias': ausencias, 'total': len(ausencias),
        'secciones': _secciones_pendientes(ausencias, lambda a: a.fecha_ausencia),
        'puede_gestionar_eges': _es_administrativo(request.user),
    })


@login_required
def ausencias_historial(request):
    """Historial completo de ausencias con filtros básicos."""
    if not puede_operar_coberturas(request.user):
        raise PermissionDenied

    estado_filter = request.GET.get('estado', '')
    consultorio_filter = request.GET.get('consultorio', '')

    ausencias = (
        AusenciaCobertura.objects
        .select_related(
            'bloque__consultorio',
            'bloque__profesional_interno',
            'bloque__profesional_externo',
            'profesional_ausente_interno',
            'profesional_ausente_externo',
            'residente_asignado',
            'residente_sugerido',
            'reportado_por', 'archivado_prueba_por',
        )
        .order_by('-fecha_ausencia', 'bloque__consultorio__nombre')
    )

    if estado_filter == 'ARCHIVO_PRUEBA':
        ausencias = ausencias.filter(archivado_prueba_en__isnull=False)
    elif estado_filter:
        ausencias = ausencias.filter(estado=estado_filter, archivado_prueba_en__isnull=True)
    if consultorio_filter:
        ausencias = ausencias.filter(bloque__consultorio_id=consultorio_filter)

    consultorios = Consultorio.objects.activos().order_by('nombre')

    return render(request, 'consultorios/ausencias_historial.html', {
        'ausencias': ausencias,
        'total': ausencias.count(),
        'consultorios': consultorios,
        'estados': [*EstadoAusenciaCobertura.choices, ('ARCHIVO_PRUEBA', 'Archivada como prueba')],
        'estado_filter': estado_filter,
        'consultorio_filter': consultorio_filter,
    })


# ---------------------------------------------------------------------------
# CRUD Consultorios (salas)
# ---------------------------------------------------------------------------

class ConsultorioCreateView(GestionBloquesMixin, CreateView):
    model = Consultorio
    form_class = ConsultorioForm
    template_name = 'consultorios/consultorio_form.html'

    def get_success_url(self):
        return reverse('consultorios:lista')

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['titulo'] = 'Nuevo Consultorio'
        ctx['boton_accion'] = 'Crear consultorio'
        return ctx


class ConsultorioUpdateView(GestionBloquesMixin, UpdateView):
    model = Consultorio
    form_class = ConsultorioForm
    template_name = 'consultorios/consultorio_form.html'

    def get_success_url(self):
        return reverse('consultorios:detalle', kwargs={'pk': self.object.pk})

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['titulo'] = f'Editar — {self.object.nombre}'
        ctx['boton_accion'] = 'Guardar cambios'
        return ctx


# ---------------------------------------------------------------------------
# CRUD Profesionales Externos
# ---------------------------------------------------------------------------

@login_required
def profesionales_lista(request):
    """Lista profesionales sin cuenta y, para Jefatura, usuarios médicos."""
    puede_gestionar = es_jefatura_consultorios(request.user)
    parametros = request.GET.copy()
    if 'activos' not in parametros:
        parametros['activos'] = '1'
    filtro = FiltroProfesionalesForm(parametros)
    profesionales = ProfesionalExterno.objects.order_by('apellido', 'nombre').annotate(
        total_bloques=Count('bloques_horarios'),
        bloques_activos=Count(
            'bloques_horarios',
            filter=Q(bloques_horarios__estado=EstadoBloque.ACTIVO),
        ),
        bloques_filtrables=Count(
            'bloques_horarios',
            filter=Q(
                bloques_horarios__estado=EstadoBloque.ACTIVO,
                bloques_horarios__profesional_interno__isnull=True,
                bloques_horarios__profesional_asignado_temporal__isnull=True,
            ),
        ),
    )
    internos = profesionales_con_cuenta().annotate(
        total_bloques=Count('bloques_horarios', distinct=True),
        bloques_activos=Count(
            'bloques_horarios',
            filter=Q(bloques_horarios__estado=EstadoBloque.ACTIVO),
            distinct=True,
        ),
        bloques_filtrables=Count(
            'bloques_horarios',
            filter=Q(bloques_horarios__estado=EstadoBloque.ACTIVO),
            distinct=True,
        ),
        bloques_temporales_activos=Count(
            'bloques_horarios_asignacion_temporal',
            filter=Q(
                bloques_horarios_asignacion_temporal__estado=EstadoBloque.ACTIVO,
                bloques_horarios_asignacion_temporal__profesional_interno__isnull=True,
            ),
            distinct=True,
        ),
    ) if puede_gestionar else User.objects.none()
    if filtro.is_valid():
        solo_activos = filtro.cleaned_data['activos'] == '1'
        if solo_activos:
            profesionales = profesionales.filter(esta_activo=True)
            internos = internos.filter(is_active=True)
        for termino in filtro.cleaned_data['q'].replace(',', ' ').split():
            profesionales = profesionales.filter(
                Q(nombre__icontains=termino) | Q(apellido__icontains=termino),
            )
            internos = internos.filter(
                Q(first_name__icontains=termino) | Q(last_name__icontains=termino)
                | Q(username__icontains=termino),
            )
    else:
        solo_activos = True
        profesionales = profesionales.none()
        internos = internos.none()

    return render(request, 'consultorios/profesionales_lista.html', {
        'profesionales': profesionales,
        'internos': internos,
        'filtro': filtro,
        'solo_activos': solo_activos,
        'puede_gestionar': puede_gestionar,
    })


def _retorno_lista_profesionales(request):
    lista = reverse('consultorios:profesionales_lista')
    retorno = _destino_retorno(request, lista)
    return retorno if urlsplit(retorno).path == lista else lista


class ProfesionalExternoCreateView(GestionBloquesMixin, CreateView):
    model = ProfesionalExterno
    form_class = ProfesionalExternoForm
    template_name = 'consultorios/profesional_form.html'

    def _volver_al_bloque(self, profesional=None):
        valor = self.request.POST.get('volver_bloque') or self.request.GET.get('volver_bloque', '')
        if not valor or len(valor) > 2500:
            return ''
        try:
            url = urlsplit(valor)
        except ValueError:
            return ''
        if url.scheme or url.netloc or url.path != reverse('consultorios:bloque_crear'):
            return ''
        campos = {'consultorio', 'dia_semana', 'hora_inicio', 'hora_fin', 'frecuencia', 'next',
                  'fecha_inicio_vigencia', 'fecha_fin_vigencia', 'fecha_referencia_recurrencia'}
        q = {k: v for k, v in parse_qsl(url.query) if k in campos}
        q['desde_busqueda'] = '1'
        if profesional and profesional.esta_activo:
            q['profesional_externo'] = profesional.pk
        return f"{url.path}?{urlencode(q)}"

    def get_success_url(self):
        return self._volver_al_bloque(self.object) or _retorno_lista_profesionales(self.request)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['volver_bloque'] = self._volver_al_bloque()
        ctx['volver_url'] = _retorno_lista_profesionales(self.request)
        ctx['titulo'] = 'Nuevo Profesional Externo'
        ctx['boton_accion'] = 'Agregar profesional'
        return ctx


class ProfesionalExternoUpdateView(GestionBloquesMixin, UpdateView):
    model = ProfesionalExterno
    form_class = ProfesionalExternoForm
    template_name = 'consultorios/profesional_form.html'

    def get_success_url(self):
        return _retorno_lista_profesionales(self.request)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['volver_url'] = _retorno_lista_profesionales(self.request)
        ctx['titulo'] = f'Editar — {self.object.nombre_completo()}'
        ctx['boton_accion'] = 'Guardar cambios'
        ctx['bloques_relacionados'] = self.object.bloques_horarios.select_related(
            'consultorio',
            'profesional_interno',
            'profesional_externo',
            'profesional_asignado_temporal',
        ).order_by('estado', 'dia_semana', 'hora_inicio', '-fecha_inicio_vigencia')
        ctx['puede_filtrar_en_grilla'] = any(
            bloque.estado == EstadoBloque.ACTIVO
            and not bloque.profesional_interno_id
            and not bloque.profesional_asignado_temporal_id
            for bloque in ctx['bloques_relacionados']
        )
        params = QueryDict(mutable=True)
        params['profesional'] = f'externo:{self.object.pk}'
        ctx['url_grilla_profesional'] = (
            f"{reverse('consultorios:grilla_semanal')}?{params.urlencode()}"
        )
        return ctx


# ---------------------------------------------------------------------------
# Bandeja EGES (administrativas)
# ---------------------------------------------------------------------------

def _es_administrativo(user):
    return puede_operar_coberturas(user)


def _es_jefe_servicio(user):
    return es_jefatura_consultorios(user)


def _enlaces_grilla_residencia(tareas):
    franjas = FranjaResidencia.objects.filter(
        tarea_eges_id__in=[t.pk for t in tareas],
        propuesta_aprobada__isnull=False, reserva_aprobada__isnull=False,
    ).values('tarea_eges_id', 'reserva_aprobada_id', 'consultorio_id', 'fecha')
    return {
        f['tarea_eges_id']: (
            f"{reverse('consultorios:grilla_semanal')}?"
            f"{urlencode({'fecha': f['fecha'].isoformat(), 'consultorio': f['consultorio_id'], 'focus_bloque': f['reserva_aprobada_id']})}"
            f"#bloque-{f['reserva_aprobada_id']}"
        )
        for f in franjas
    }


@login_required
def bandeja_eges(request):
    """
    Bandeja de TareaAgendaEGES pendientes para la administrativa.
    Prioriza la fecha de agenda afectada, no la fecha de carga.
    """
    if not _es_administrativo(request.user):
        raise PermissionDenied

    tareas = (
        TareaAgendaEGES.objects
        .filter(estado=EstadoTareaEGES.PENDIENTE, archivado_prueba_en__isnull=True)
        .select_related('consultorio', 'profesional_interno', 'profesional_externo', 'creado_por')
        .order_by('hora_inicio', 'fecha_creacion', 'pk')
    )

    id_tarea = request.GET.get('tarea', '')
    enfocada = None
    if id_tarea.isascii() and id_tarea.isdigit() and len(id_tarea) <= 18:
        enfocada = tareas.filter(pk=int(id_tarea)).values_list('pk', flat=True).first()
    ultima_tarea_id = request.session.pop('consultorios_tarea_eges_registrada', None)
    ultima_tarea = TareaAgendaEGES.objects.filter(
        pk=ultima_tarea_id, estado=EstadoTareaEGES.EJECUTADO, ejecutado_por=request.user,
    ).select_related('consultorio').first() if ultima_tarea_id else None
    url_grilla_registrada = ''
    if ultima_tarea:
        fecha = ultima_tarea.fecha_afectada or ultima_tarea.fecha_desde
        if fecha:
            ancla = ''
            if ultima_tarea.origen == OrigenTareaEGES.AUSENCIA_CON_COBERTURA:
                identidad = (
                    Q(residente_asignado_id=ultima_tarea.profesional_interno_id)
                    | Q(reemplazo_interno_id=ultima_tarea.profesional_interno_id)
                    if ultima_tarea.profesional_interno_id else
                    Q(reemplazo_externo_id=ultima_tarea.profesional_externo_id)
                )
                bloques = list(AusenciaCobertura.objects.filter(
                    identidad, fecha_ausencia=fecha, estado=EstadoAusenciaCobertura.CONFIRMADA,
                    bloque__consultorio_id=ultima_tarea.consultorio_id,
                    bloque__hora_inicio=ultima_tarea.hora_inicio,
                    bloque__hora_fin=ultima_tarea.hora_fin,
                ).values_list('bloque_id', flat=True)[:2])
                if len(bloques) == 1:
                    ancla = f'#bloque-{bloques[0]}'
            url_grilla_registrada = (
                f"{reverse('consultorios:grilla_semanal')}?fecha={fecha.isoformat()}{ancla}"
            )
        url_grilla_registrada = _enlaces_grilla_residencia([ultima_tarea]).get(
            ultima_tarea.pk, url_grilla_registrada,
        )

    lista = list(tareas)
    suspendidas = list(TareaAgendaEGES.objects.filter(
        estado=EstadoTareaEGES.SUSPENDIDA, archivado_prueba_en__isnull=True,
    ).select_related('consultorio', 'profesional_interno').order_by('fecha_afectada', 'hora_inicio', 'pk'))
    enlaces = _enlaces_grilla_residencia(lista)
    for tarea in lista:
        tarea.url_grilla_ocurrencia = enlaces.get(tarea.pk, '')
    return render(request, 'consultorios/bandeja_eges.html', {
        'ultima_tarea': ultima_tarea,
        'eges_tarea_enfocada': enfocada,
        'url_grilla_registrada': url_grilla_registrada,
        'tareas': lista,
        'tareas_suspendidas': suspendidas,
        'total_pendientes': len(lista),
        'secciones': _secciones_pendientes(lista, lambda t: t.fecha_afectada or t.fecha_desde, foco=enfocada),
    })


@require_POST
@login_required
def marcar_tarea_ejecutada(request, pk):
    """
    POST: Marca una TareaAgendaEGES como EJECUTADO.
    Captura notas opcionales de la administrativa.
    """
    if not _es_administrativo(request.user):
        raise PermissionDenied

    with transaction.atomic():
        tarea = get_object_or_404(TareaAgendaEGES.objects.select_for_update(), pk=pk)
        if tarea.archivado_prueba_en:
            messages.warning(request, 'La tarea está archivada como prueba.')
            return redirect('consultorios:bandeja_eges')
        if tarea.estado == EstadoTareaEGES.SUSPENDIDA:
            messages.warning(request, 'La tarea está suspendida por ausencia. Revisá la cobertura antes de continuar.')
            return redirect('consultorios:bandeja_eges')
        if tarea.estado != EstadoTareaEGES.PENDIENTE:
            messages.warning(request, 'Esta tarea ya fue ejecutada anteriormente.')
            return redirect('consultorios:bandeja_eges')
        if request.POST.get('accion_vista') != tarea.accion:
            messages.warning(request, 'La instrucción cambió. Revisá la acción actual antes de marcarla como ejecutada.')
            return redirect('consultorios:bandeja_eges')
        if (FranjaResidencia.objects.filter(propuesta_aprobada__isnull=False, tarea_eges=tarea).exists()
                and request.POST.get('profesional_visto') != str(tarea.profesional_interno_id or '')):
            messages.warning(request, 'El residente cambió. Revisá la tarea actual antes de confirmarla.')
            return redirect('consultorios:bandeja_eges')

        notas = request.POST.get('notas_ejecucion', '').strip()
        tarea.marcar_ejecutada(usuario=request.user, notas=notas)

    request.session['consultorios_tarea_eges_registrada'] = tarea.pk
    messages.success(
        request,
        f'Tarea marcada como ejecutada en EGES: {tarea.get_accion_display()} — {tarea.consultorio.nombre}.'
    )
    return redirect('consultorios:bandeja_eges')


@login_required
def historial_eges(request):
    """Historial de tareas EGES ejecutadas, visible para administrativos y jefatura."""
    if not _es_administrativo(request.user):
        raise PermissionDenied

    tareas = (
        TareaAgendaEGES.objects
        .filter(estado=EstadoTareaEGES.EJECUTADO)
        .select_related('consultorio', 'profesional_interno', 'profesional_externo', 'ejecutado_por')
        .order_by('-fecha_ejecucion')
    )

    lista = list(tareas)
    enlaces = _enlaces_grilla_residencia(lista)
    for tarea in lista:
        tarea.url_grilla_ocurrencia = enlaces.get(tarea.pk, '')
    return render(request, 'consultorios/historial_eges.html', {
        'tareas': lista,
        'total': len(lista),
        'archivadas_prueba': TareaAgendaEGES.objects.filter(archivado_prueba_en__isnull=False)
            .select_related('consultorio', 'profesional_interno', 'profesional_externo', 'archivado_prueba_por')
            .order_by('-archivado_prueba_en', '-pk'),
    })


# ---------------------------------------------------------------------------
# Solicitudes de agenda extra (jefe_servicio aprueba/rechaza)
# ---------------------------------------------------------------------------

class RegistroConsultoriosView(UserRegisterView):
    success_message = 'Cuenta creada. Ya podés consultar agendas. Para gestionarlas, pedile a Jefatura que te habilite.'

    @transaction.atomic
    def form_valid(self, form):
        form.instance.rol = None
        form.instance.perfil_completo = True
        respuesta = super().form_valid(form)
        self.object.groups.add(Group.objects.get(name=GRUPO_REGISTRO_CONSULTORIOS))
        return respuesta

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx['registro_consultorios'] = True
        return ctx


@login_required
def acceso_pendiente(request):
    return render(request, 'consultorios/acceso_pendiente.html')


@login_required
def guia_administracion(request):
    if not _es_administrativo(request.user):
        raise PermissionDenied
    return render(request, 'consultorios/guia_administracion.html')


@login_required
def solicitudes_extra_lista(request):
    """
    Lista de solicitudes de agenda extra.
    - Jefe de servicio: ve todas.
    - Otros roles: ve solo las propias.
    """
    es_jefe = _es_jefe_servicio(request.user)

    if es_jefe or es_administracion_consultorios(request.user):
        solicitudes = SolicitudAgendaExtra.objects.select_related(
            'consultorio', 'profesional_interno', 'profesional_externo',
            'solicitante', 'resuelto_por', 'tarea_eges',
        ).order_by('-fecha_creacion')
    else:
        solicitudes = SolicitudAgendaExtra.objects.filter(
            solicitante=request.user
        ).select_related(
            'consultorio', 'profesional_interno', 'profesional_externo', 'tarea_eges',
        ).order_by('-fecha_creacion')

    pendientes = solicitudes.filter(estado=EstadoSolicitudExtra.PENDIENTE)

    return render(request, 'consultorios/solicitudes_extra_lista.html', {
        'solicitudes': solicitudes,
        'pendientes': pendientes,
        'total_pendientes': pendientes.count(),
        'es_jefe': es_jefe,
    })


@login_required
def solicitud_extra_nueva(request):
    """Formulario para crear una nueva solicitud de agenda extra."""
    from .forms import SolicitudAgendaExtraForm

    form = SolicitudAgendaExtraForm(request.POST or None, user=request.user)

    if request.method == 'POST' and form.is_valid():
        solicitud = form.save(commit=False)
        solicitud.solicitante = request.user
        solicitud.save()
        messages.success(
            request,
            f'Solicitud registrada para el {solicitud.fecha_solicitada}. '
            'El jefe de servicio recibirá la notificación.'
        )
        return redirect('consultorios:solicitudes_extra_lista')

    return render(request, 'consultorios/solicitud_extra_form.html', {
        'form': form,
        'titulo': 'Nueva solicitud de agenda extra',
        'boton_accion': 'Enviar solicitud',
    })


@require_POST
@login_required
def resolver_solicitud_extra(request, pk):
    """
    POST: Jefe aprueba o rechaza una SolicitudAgendaExtra.
    action = 'aprobar' | 'rechazar'
    """
    if not _es_jefe_servicio(request.user):
        raise PermissionDenied

    solicitud = get_object_or_404(SolicitudAgendaExtra, pk=pk)
    accion = request.POST.get('accion', '')
    observaciones = request.POST.get('observaciones_resolucion', '').strip()

    if accion == 'aprobar':
        try:
            solicitud.aprobar(jefe=request.user)
            messages.success(
                request,
                f'Solicitud aprobada. Se generó una tarea EGES para habilitar la agenda del {solicitud.fecha_solicitada}.'
            )
        except Exception as exc:
            messages.error(request, f'No se pudo aprobar: {exc}')

    elif accion == 'rechazar':
        try:
            solicitud.rechazar(jefe=request.user, observaciones=observaciones)
            messages.info(request, 'Solicitud rechazada.')
        except Exception as exc:
            messages.error(request, f'No se pudo rechazar: {exc}')

    else:
        messages.error(request, 'Acción no reconocida.')

    return redirect('consultorios:solicitudes_extra_lista')


# ---------------------------------------------------------------------------
# Agendas descubiertas (jefe de servicio)
# ---------------------------------------------------------------------------

@login_required
def agendas_descubiertas(request):
    """
    Vista para el jefe: bloques con ausencias sin cobertura confirmada
    en las próximas N semanas.
    """
    from datetime import timedelta

    user = request.user
    if not es_jefatura_consultorios(user):
        messages.error(request, 'No tienes permisos para ver agendas descubiertas.')
        return redirect('consultorios:dashboard')

    semanas = int(request.GET.get('semanas', 4))
    semanas = max(1, min(semanas, 12))

    hoy = timezone.now().date()
    hasta = hoy + timedelta(weeks=semanas)

    ausencias = (
        AusenciaCobertura.objects
        .filter(
            estado__in=[
                EstadoAusenciaCobertura.REPORTADA,
                EstadoAusenciaCobertura.PROPUESTA,
            ],
            archivado_prueba_en__isnull=True,
            fecha_ausencia__gte=hoy,
            fecha_ausencia__lte=hasta,
        )
        .select_related(
            'bloque__consultorio',
            'bloque__profesional_interno',
            'bloque__profesional_externo',
            'profesional_ausente_interno',
            'profesional_ausente_externo',
            'residente_sugerido',
        )
        .order_by('fecha_ausencia', 'bloque__consultorio__nombre')
    )

    from collections import defaultdict
    por_semana = defaultdict(list)
    for a in ausencias:
        lunes = a.fecha_ausencia - timedelta(days=a.fecha_ausencia.weekday())
        por_semana[lunes].append(a)

    semanas_lista = [
        {'lunes': lunes, 'ausencias': items}
        for lunes, items in sorted(por_semana.items())
    ]

    # Huecos no cubribles por residentes: potenciales slots reutilizables
    # para reprogramar otras prácticas cuando falta un especialista.
    ausencias_no_cubribles = [
        a for a in ausencias
        if not a.bloque.permite_cobertura_residente
    ]

    slots_reutilizables = {
        (a.fecha_ausencia, a.bloque.consultorio_id, a.bloque.hora_inicio, a.bloque.hora_fin)
        for a in ausencias_no_cubribles
    }

    return render(request, 'consultorios/agendas_descubiertas.html', {
        'semanas_lista': semanas_lista,
        'total': len(ausencias),
        'semanas': semanas,
        'hasta': hasta,
        'opciones_semanas': [2, 4, 6, 8, 12],
        'ausencias_no_cubribles_total': len(ausencias_no_cubribles),
        'slots_reutilizables_total': len(slots_reutilizables),
    })


@require_POST
@login_required
def generar_tareas_eges_reasignacion(request):
    """Genera tareas EGES de reasignación para ausencias no cubribles por residentes."""
    from datetime import timedelta

    user = request.user
    if not es_jefatura_consultorios(user):
        raise PermissionDenied

    semanas = int(request.POST.get('semanas', 4))
    semanas = max(1, min(semanas, 12))

    hoy = timezone.now().date()
    hasta = hoy + timedelta(weeks=semanas)

    ausencias = (
        AusenciaCobertura.objects
        .filter(
            estado__in=[
                EstadoAusenciaCobertura.REPORTADA,
                EstadoAusenciaCobertura.PROPUESTA,
            ],
            archivado_prueba_en__isnull=True,
            fecha_ausencia__gte=hoy,
            fecha_ausencia__lte=hasta,
            bloque__permite_cobertura_residente=False,
        )
        .select_related(
            'bloque__consultorio',
            'bloque__profesional_interno',
            'bloque__profesional_externo',
            'profesional_ausente_interno',
            'profesional_ausente_externo',
        )
        .order_by('fecha_ausencia', 'bloque__consultorio__nombre')
    )

    creadas = 0
    omitidas = 0
    for ausencia in ausencias:
        bloque = ausencia.bloque
        existe_pendiente = TareaAgendaEGES.objects.filter(
            archivado_prueba_en__isnull=True,
            estado=EstadoTareaEGES.PENDIENTE,
            accion=AccionEGES.REASIGNAR,
            origen=OrigenTareaEGES.AUSENCIA_SIN_COBERTURA,
            consultorio=bloque.consultorio,
            fecha_afectada=ausencia.fecha_ausencia,
            hora_inicio=bloque.hora_inicio,
            hora_fin=bloque.hora_fin,
            profesional_interno=bloque.profesional_interno,
            profesional_externo=bloque.profesional_externo,
        ).exists()
        if existe_pendiente:
            omitidas += 1
            continue

        TareaAgendaEGES.objects.create(
            accion=AccionEGES.REASIGNAR,
            origen=OrigenTareaEGES.AUSENCIA_SIN_COBERTURA,
            consultorio=bloque.consultorio,
            profesional_interno=bloque.profesional_interno,
            profesional_externo=bloque.profesional_externo,
            fecha_afectada=ausencia.fecha_ausencia,
            hora_inicio=bloque.hora_inicio,
            hora_fin=bloque.hora_fin,
            notas=(
                'Bloque no cubrible por residentes. '
                'Evaluar reutilización del slot para otra práctica en EGES.'
            ),
            creado_por=request.user,
        )
        creadas += 1

    if creadas:
        mensaje = f'Se generaron {creadas} tarea{'s' if creadas != 1 else ''} EGES de reasignación.'
        if omitidas:
            mensaje += f' {omitidas} ya estaba{'n' if omitidas != 1 else ''} pendiente{'s' if omitidas != 1 else ''}.'
        messages.success(request, mensaje)
    else:
        messages.info(request, 'No se generaron tareas nuevas: ya existían pendientes para esos slots.')

    return redirect(f"{reverse('consultorios:agendas_descubiertas')}?semanas={semanas}")


@require_POST
@login_required
def generar_tarea_eges_reasignacion_ausencia(request, pk):
    """Genera una tarea EGES puntual para una ausencia no cubrible por residentes."""
    user = request.user
    if not es_jefatura_consultorios(user):
        raise PermissionDenied

    ausencia = get_object_or_404(
        AusenciaCobertura.objects.select_related(
            'bloque__consultorio',
            'bloque__profesional_interno',
            'bloque__profesional_externo',
        ),
        pk=pk,
    )

    semanas = int(request.POST.get('semanas', 4))
    semanas = max(1, min(semanas, 12))

    if ausencia.archivado_prueba_en or ausencia.estado not in _ESTADOS_AUSENCIA_PENDIENTE:
        messages.info(request, 'La ausencia seleccionada ya no requiere gestión de cobertura.')
        return redirect(f"{reverse('consultorios:agendas_descubiertas')}?semanas={semanas}")

    bloque = ausencia.bloque
    if bloque.permite_cobertura_residente:
        messages.info(request, 'Este bloque admite cobertura por residentes; no requiere tarea EGES de reasignación.')
        return redirect(f"{reverse('consultorios:agendas_descubiertas')}?semanas={semanas}")

    existe_pendiente = TareaAgendaEGES.objects.filter(
        estado=EstadoTareaEGES.PENDIENTE,
        accion=AccionEGES.REASIGNAR,
        origen=OrigenTareaEGES.AUSENCIA_SIN_COBERTURA,
        consultorio=bloque.consultorio,
        fecha_afectada=ausencia.fecha_ausencia,
        hora_inicio=bloque.hora_inicio,
        hora_fin=bloque.hora_fin,
        profesional_interno=bloque.profesional_interno,
        profesional_externo=bloque.profesional_externo,
    ).exists()

    if existe_pendiente:
        messages.info(request, 'Ya existe una tarea EGES pendiente para ese slot.')
        return redirect(f"{reverse('consultorios:agendas_descubiertas')}?semanas={semanas}")

    TareaAgendaEGES.objects.create(
        accion=AccionEGES.REASIGNAR,
        origen=OrigenTareaEGES.AUSENCIA_SIN_COBERTURA,
        consultorio=bloque.consultorio,
        profesional_interno=bloque.profesional_interno,
        profesional_externo=bloque.profesional_externo,
        fecha_afectada=ausencia.fecha_ausencia,
        hora_inicio=bloque.hora_inicio,
        hora_fin=bloque.hora_fin,
        notas=(
            'Bloque no cubrible por residentes. '
            'Evaluar reutilización del slot para otra práctica en EGES.'
        ),
        creado_por=request.user,
    )

    messages.success(request, 'Tarea EGES de reasignación creada para la ausencia seleccionada.')
    return redirect(f"{reverse('consultorios:agendas_descubiertas')}?semanas={semanas}")

