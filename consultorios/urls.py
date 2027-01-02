"""
URLs para la app consultorios.
"""

from django.urls import path
from . import residencia, residencia_propuestas, views

app_name = 'consultorios'

urlpatterns = [
    path('residencia/', residencia.tablero, name='residencia'),
    path('residencia/plan/<int:pk>/', residencia.plan_accion, name='residencia_plan_accion'),
    path('residencia/bloques/<int:pk>/horario/', residencia_propuestas.proponer_edicion, name='residencia_horario'),
    path('residencia/propuestas/', residencia_propuestas.propuestas, name='residencia_propuestas'),
    path('residencia/propuestas/aprobar-masivamente/', residencia_propuestas.aprobar_masivamente, name='residencia_propuestas_aprobar_masivamente'),
    path('residencia/mis-propuestas/', residencia_propuestas.mis_propuestas, name='residencia_mis_propuestas'),
    path('residencia/propuestas/<int:pk>/activar/', residencia_propuestas.activar_propuesta, name='residencia_propuesta_activar'),
    path('residencia/propuestas/nueva/', residencia_propuestas.proponer, name='residencia_proponer'),
    path('residencia/propuestas/<int:pk>/editar/', residencia_propuestas.editar_propuesta, name='residencia_propuesta_editar'),
    path('residencia/propuestas/<int:pk>/resolver/', residencia_propuestas.resolver_propuesta, name='residencia_propuesta_resolver'),
    path('residencia/franjas/<int:pk>/', residencia.resolver, name='residencia_resolver'),
    path('residencia/tandas/<int:pk>/cerrar/', residencia.cerrar, name='residencia_cerrar'),
    # Dashboard principal
    path('', views.dashboard_consultorios, name='dashboard'),
    path('mi-tablero/', views.mi_tablero, name='mi_tablero'),
    path('resumen/', views.resumen_consultorios, name='resumen'),

    # Grilla semanal (todos los consultorios × 7 días)
    path('grilla/', views.grilla_semanal, name='grilla_semanal'),
    path('grilla/bloques/<int:pk>/cancelar-feriado/', views.cancelar_ocurrencia_feriado, name='cancelar_ocurrencia_feriado'),
    path('grilla/asignacion-rapida/', views.asignacion_rapida_bloques, name='asignacion_rapida_bloques'),
    path('feriados/agenda/', views.feriados_agenda_api, name='feriados_agenda_api'),
    path('<int:pk>/agenda/', views.agenda_consultorio, name='agenda_consultorio'),
    path('<int:pk>/agenda/eventos/', views.agenda_consultorio_api, name='agenda_consultorio_api'),

    # Gestión de bloques
    path('bloques/nuevo/', views.BloqueHorarioCreateView.as_view(), name='bloque_crear'),
    path('registro/', views.RegistroConsultoriosView.as_view(), name='registro_consultorios'),
    path('acceso-pendiente/', views.acceso_pendiente, name='acceso_pendiente'),
    path('guia-administracion/', views.guia_administracion, name='guia_administracion'),
    path('buscar-franjas/', views.pantalla_buscar_franjas, name='pantalla_buscar_franjas'),
    path('bloques/disponibilidad/', views.buscar_disponibilidad, name='buscar_disponibilidad'),
    path('bloques/<int:pk>/editar/', views.BloqueHorarioUpdateView.as_view(), name='bloque_editar'),
    path('bloques/<int:pk>/eliminar/', views.BloqueHorarioDeleteView.as_view(), name='bloque_eliminar'),
    path('bloques/<int:pk>/migrar/', views.MigracionAgendaView.as_view(), name='migrar_agenda'),
    path('bloques/<int:pk>/reactivar/', views.reactivar_bloque_migrado, name='bloque_reactivar'),

    # Lista de consultorios
    path('lista/', views.ConsultoriosListView.as_view(), name='lista'),

    # Detalle de consultorio
    path('<int:pk>/', views.ConsultorioDetailView.as_view(), name='detalle'),

    # Disponibilidad por día
    path('<int:pk>/dia/<int:dia_semana>/', views.disponibilidad_consultorio_dia, name='disponibilidad_dia'),

    # Circuito de ausencias y coberturas
    path('ausencias/reportar/', views.reportar_ausencia_profesional, name='reportar_ausencia_profesional'),
    path('bloques/<int:pk>/reportar-ausencia/', views.reportar_ausencia, name='reportar_ausencia'),
    path('ausencias/<int:ausencia_pk>/confirmar/<int:residente_pk>/', views.confirmar_cobertura, name='confirmar_cobertura'),
    path('ausencias/<int:ausencia_pk>/resolver/', views.resolver_ausencia, name='resolver_ausencia'),
    path('ausencias/<int:ausencia_pk>/confirmar/', views.confirmar_cobertura, name='asignar_cobertura'),
    path('ausencias/<int:ausencia_pk>/reutilizar-franja/', views.reutilizar_franja_ausencia, name='reutilizar_franja_ausencia'),
    path('ausencias/<int:ausencia_pk>/confirmar-profesional/', views.confirmar_cobertura_profesional, name='confirmar_cobertura_profesional'),
    path('ausencias/<int:ausencia_pk>/cerrar-sin-cobertura/', views.cerrar_ausencia_sin_cobertura, name='cerrar_sin_cobertura'),
    path('pendientes/archivo/<str:tipo>/lote/', views.archivo_prueba_lote, name='archivo_prueba_lote'),
    path('pendientes/archivo/<str:tipo>/<int:pk>/', views.archivo_prueba, name='archivo_prueba'),
    path('ausencias/pendientes/', views.ausencias_pendientes, name='ausencias_pendientes'),
    path('ausencias/historial/', views.ausencias_historial, name='ausencias_historial'),

    # CRUD Consultorios (salas)
    path('nuevo/', views.ConsultorioCreateView.as_view(), name='consultorio_nuevo'),
    path('<int:pk>/editar/', views.ConsultorioUpdateView.as_view(), name='consultorio_editar'),

    # CRUD Profesionales Externos
    path('profesionales/', views.profesionales_lista, name='profesionales_lista'),
    path('profesionales/nuevo/', views.ProfesionalExternoCreateView.as_view(), name='profesional_nuevo'),
    path('profesionales/<int:pk>/editar/', views.ProfesionalExternoUpdateView.as_view(), name='profesional_editar'),

    # Bandeja EGES (administrativas)
    path('eges/bandeja/', views.bandeja_eges, name='bandeja_eges'),
    path('eges/<int:pk>/ejecutada/', views.marcar_tarea_ejecutada, name='tarea_eges_ejecutada'),
    path('eges/historial/', views.historial_eges, name='historial_eges'),

    # Solicitudes de agenda extra
    path('solicitudes-extra/', views.solicitudes_extra_lista, name='solicitudes_extra_lista'),
    path('solicitudes-extra/nueva/', views.solicitud_extra_nueva, name='solicitud_extra_nueva'),
    path('solicitudes-extra/<int:pk>/resolver/', views.resolver_solicitud_extra, name='solicitud_extra_resolver'),

    # Agendas descubiertas
    path('agendas-descubiertas/', views.agendas_descubiertas, name='agendas_descubiertas'),
    path(
        'agendas-descubiertas/generar-tareas-eges-reasignacion/',
        views.generar_tareas_eges_reasignacion,
        name='generar_tareas_eges_reasignacion',
    ),
    path(
        'agendas-descubiertas/<int:pk>/generar-tarea-eges-reasignacion/',
        views.generar_tarea_eges_reasignacion_ausencia,
        name='generar_tarea_eges_reasignacion_ausencia',
    ),
]
