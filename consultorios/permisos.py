from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

GRUPO_ADMIN_CONSULTORIOS = 'Administración de Consultorios'
GRUPO_REGISTRO_CONSULTORIOS = 'Registro de Consultorios'

GRUPO_REFERENTE_CONSULTORIOS = 'Referente de Residencia (Consultorios)'

CONSULTA = frozenset({
    'dashboard', 'grilla_semanal', 'lista', 'detalle', 'disponibilidad_dia',
    'residencia', 'agenda_consultorio', 'agenda_consultorio_api', 'feriados_agenda_api',
})
GESTION = frozenset({
    'pantalla_buscar_franjas', 'buscar_disponibilidad', 'bloque_crear', 'bloque_editar',
    'asignacion_rapida_bloques', 'cancelar_ocurrencia_feriado',
    'profesionales_lista', 'profesional_nuevo', 'profesional_editar',
    'reportar_ausencia', 'resolver_ausencia', 'confirmar_cobertura', 'asignar_cobertura',
    'confirmar_cobertura_profesional', 'cerrar_sin_cobertura', 'reutilizar_franja',
    'ausencias_pendientes', 'ausencias_historial', 'bandeja_eges', 'historial_eges',
    'residencia_resolver', 'residencia_cerrar', 'tarea_eges_ejecutada', 'solicitudes_extra_lista', 'guia_administracion',
})
GESTION_SOLO_LECTURA = frozenset({
    'ausencias_pendientes', 'ausencias_historial', 'bandeja_eges', 'historial_eges',
    'solicitudes_extra_lista', 'profesionales_lista', 'guia_administracion',
    'pantalla_buscar_franjas', 'buscar_disponibilidad',
})
CUENTA_PROPIA = frozenset({'login', 'logout', 'password_change', 'password_change_done'})


def _grupos_consultorios(user):
    if not user.is_authenticated or not user.is_active or user.is_superuser:
        return frozenset()
    if not hasattr(user, '_grupos_consultorios_cache'):
        user._grupos_consultorios_cache = frozenset(user.groups.filter(
            name__in=(GRUPO_ADMIN_CONSULTORIOS, GRUPO_REGISTRO_CONSULTORIOS, GRUPO_REFERENTE_CONSULTORIOS)
        ).values_list('name', flat=True))
    return user._grupos_consultorios_cache


def es_administracion_consultorios(user):
    return GRUPO_ADMIN_CONSULTORIOS in _grupos_consultorios(user)


def es_referente_consultorios(user):
    return (
        getattr(user, 'rol', None) in {'medico_residente', 'jefe_residentes', 'instructor_residentes'}
        and GRUPO_REFERENTE_CONSULTORIOS in _grupos_consultorios(user)
    )


def puede_aprobar_propuesta_residencia(user):
    return user.is_authenticated and user.is_active and (
        user.is_superuser or user.pk == settings.CONSULTORIOS_APROBADOR_RESIDENCIA_ID
    )


def espera_acceso_consultorios(user):
    grupos = _grupos_consultorios(user)
    return GRUPO_REGISTRO_CONSULTORIOS in grupos and GRUPO_ADMIN_CONSULTORIOS not in grupos


class AlcanceConsultoriosMiddleware:
    # Allowlist aplicada en servidor: ocultar el menú no otorga ni revoca permisos.
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user, ruta = request.user, request.resolver_match
        if not user.is_authenticated or user.is_superuser:
            return None
        lectura = request.method in {'GET', 'HEAD', 'OPTIONS'}
        if ruta.namespace == 'consultorios' and ruta.url_name in {
            'residencia_propuestas', 'residencia_propuesta_resolver',
        }:
            if not puede_aprobar_propuesta_residencia(user):
                raise PermissionDenied
            return None
        if espera_acceso_consultorios(user):
            if ruta.view_name in CUENTA_PROPIA or ruta.view_name == 'consultorios:acceso_pendiente':
                return None
            if ruta.view_name == 'home' and lectura:
                return redirect('consultorios:dashboard')
            if ruta.namespace == 'consultorios' and ruta.url_name in CONSULTA and lectura:
                return None
            raise PermissionDenied
        if es_administracion_consultorios(user):
            if ruta.view_name in CUENTA_PROPIA:
                return None
            if ruta.view_name in {'home', 'consultorios:acceso_pendiente'} and lectura:
                return redirect('consultorios:dashboard')
            if ruta.namespace == 'consultorios':
                if ruta.url_name == 'residencia' or (ruta.url_name in CONSULTA and lectura):
                    return None
                if ruta.url_name in GESTION and (ruta.url_name not in GESTION_SOLO_LECTURA or lectura):
                    return None
            raise PermissionDenied
        if es_referente_consultorios(user) and ruta.namespace == 'consultorios':
            if ruta.url_name in {'residencia', 'residencia_resolver', 'residencia_cerrar', 'residencia_horario', 'residencia_mis_propuestas', 'residencia_proponer', 'residencia_propuesta_editar', 'residencia_propuesta_activar'}:
                return None
            if ruta.url_name not in CONSULTA or not lectura:
                raise PermissionDenied
        if user.rol == 'medico_residente' and ruta.namespace == 'consultorios':
            if ruta.url_name == 'residencia_resolver' and request.method == 'POST':
                return None
            if ruta.url_name not in CONSULTA or not lectura:
                raise PermissionDenied
        return None
