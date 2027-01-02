from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect

GRUPO_ADMIN_CONSULTORIOS = 'Administración de Consultorios'
GRUPO_REGISTRO_CONSULTORIOS = 'Registro de Consultorios'

GRUPO_COORDINACION_CONSULTORIOS = 'Coordinacion de Consultorios'
GRUPO_REFERENTE_CONSULTORIOS = 'Referente de Residencia (Consultorios)'

CONSULTA = frozenset({
    'dashboard', 'mi_tablero', 'resumen', 'grilla_semanal', 'lista', 'detalle', 'disponibilidad_dia',
    'residencia', 'agenda_consultorio', 'agenda_consultorio_api', 'feriados_agenda_api',
})
OPERATIVA = frozenset({
    'reportar_ausencia', 'resolver_ausencia', 'confirmar_cobertura_profesional',
    'cerrar_sin_cobertura', 'reutilizar_franja_ausencia', 'tarea_eges_ejecutada',
})
OPERATIVA_LECTURA = frozenset({
    'ausencias_pendientes', 'ausencias_historial', 'bandeja_eges', 'historial_eges',
    'solicitudes_extra_lista', 'profesionales_lista', 'guia_administracion',
    'pantalla_buscar_franjas', 'buscar_disponibilidad',
})
COORDINACION = frozenset({'bloque_crear', 'bloque_editar'})
COORDINACION_LECTURA = frozenset({
    'pantalla_buscar_franjas', 'buscar_disponibilidad', 'profesionales_lista',
})
REFERENCIA = frozenset({
    'residencia', 'residencia_resolver', 'residencia_cerrar', 'residencia_horario',
    'residencia_mis_propuestas', 'residencia_proponer', 'residencia_propuesta_editar',
    'residencia_propuesta_activar', 'residencia_plan_accion',
})
ROLES_RESIDENCIA = {'medico_residente', 'jefe_residentes', 'instructor_residentes'}

CUENTA_PROPIA = frozenset({'login', 'logout', 'password_change', 'password_change_done'})


def _grupos_consultorios(user):
    if not user.is_authenticated or not user.is_active or user.is_superuser:
        return frozenset()
    if not hasattr(user, '_grupos_consultorios_cache'):
        user._grupos_consultorios_cache = frozenset(user.groups.filter(
            name__in=(GRUPO_ADMIN_CONSULTORIOS, GRUPO_REGISTRO_CONSULTORIOS, GRUPO_REFERENTE_CONSULTORIOS,
                      GRUPO_COORDINACION_CONSULTORIOS)
        ).values_list('name', flat=True))
    return user._grupos_consultorios_cache


def es_administracion_consultorios(user):
    return GRUPO_ADMIN_CONSULTORIOS in _grupos_consultorios(user)


def es_coordinacion_consultorios(user):
    return (not es_administracion_consultorios(user)
            and getattr(user, 'rol', None) in {'medico_staff', 'jefe_servicio'}
            and GRUPO_COORDINACION_CONSULTORIOS in _grupos_consultorios(user))


def es_referente_consultorios(user):
    rol = getattr(user, 'rol', None)
    es_r4 = str(getattr(user, 'anio_residencia', '')).upper() in {'4', 'R4'}
    return es_jefatura_consultorios(user) or (not es_administracion_consultorios(user)
            and (rol in {'jefe_residentes', 'instructor_residentes'} or
                 (rol == 'medico_residente' and es_r4 and user.es_residente_activo()))
            and GRUPO_REFERENTE_CONSULTORIOS in _grupos_consultorios(user))


def es_jefatura_consultorios(user):
    return user.is_authenticated and user.is_active and (
        user.is_superuser or user.pk == settings.CONSULTORIOS_APROBADOR_RESIDENCIA_ID
    )


def puede_aprobar_propuesta_residencia(user):
    return es_jefatura_consultorios(user)


def puede_operar_coberturas(user):
    return es_jefatura_consultorios(user) or es_administracion_consultorios(user)


def puede_editar_agenda_base(user):
    return es_jefatura_consultorios(user) or es_coordinacion_consultorios(user)


def es_bloque_de_residencia(bloque):
    return (bloque.tipo_titular != 'NOMINAL' or bloque.tipo_lista == 'LISTA_POOL'
            or bool(bloque.profesional_asignado_temporal_id)
            or (bool(bloque.profesional_interno_id) and bloque.profesional_interno.rol in ROLES_RESIDENCIA))


def puede_editar_bloque(user, bloque):
    return es_jefatura_consultorios(user) or (
        es_coordinacion_consultorios(user) and not es_bloque_de_residencia(bloque)
    )


def espera_acceso_consultorios(user):
    grupos = _grupos_consultorios(user)
    return GRUPO_REGISTRO_CONSULTORIOS in grupos and not (
        es_jefatura_consultorios(user) or es_administracion_consultorios(user)
        or es_coordinacion_consultorios(user) or es_referente_consultorios(user)
    )


class AlcanceConsultoriosMiddleware:
    # Allowlist aplicada en servidor: ocultar el menú no otorga ni revoca permisos.
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user, ruta = request.user, request.resolver_match
        if not user.is_authenticated or es_jefatura_consultorios(user):
            return None
        lectura = request.method in {'GET', 'HEAD', 'OPTIONS'}
        en_consultorios = ruta.namespace == 'consultorios'
        nombre = ruta.url_name
        if en_consultorios and nombre in {'residencia_propuestas', 'residencia_propuesta_resolver',
                                          'residencia_propuestas_aprobar_masivamente'}:
            raise PermissionDenied
        if espera_acceso_consultorios(user) or es_administracion_consultorios(user):
            if ruta.view_name in CUENTA_PROPIA:
                return None
            if ruta.view_name in {'home', 'consultorios:acceso_pendiente'} and lectura:
                return redirect('consultorios:dashboard')
            if not en_consultorios:
                raise PermissionDenied
            if es_administracion_consultorios(user) and (
                nombre in OPERATIVA or nombre == 'residencia'
                or (lectura and nombre in OPERATIVA_LECTURA)
            ):
                return None
        if not en_consultorios:
            return None
        if espera_acceso_consultorios(user) or es_administracion_consultorios(user):
            if lectura and nombre in CONSULTA:
                return None
            raise PermissionDenied
        if lectura and nombre in CONSULTA:
            return None
        if es_referente_consultorios(user) and nombre in REFERENCIA:
            return None
        if es_coordinacion_consultorios(user) and (
            nombre in COORDINACION or (lectura and nombre in COORDINACION_LECTURA)
        ):
            return None
        if (getattr(user, 'rol', None) == 'medico_residente' and user.es_residente_activo()
                and nombre in {'residencia_resolver', 'residencia_plan_accion'} and request.method == 'POST'):
            return None  # Respuesta a su propia invitación; la vista verifica el propietario.
        raise PermissionDenied
