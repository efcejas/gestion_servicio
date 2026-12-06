from django.urls import path
from .views_horario_consolidado import horario_consolidado
from .views_circuito_consolidado import activar_circuito, economia_circuito
from .views_jornadas import JornadasContractualesView, JornadaContractualCreateView
from .views import (
    EstudiosCreateView,
    EstudiosListView,
    EstudiosUpdateView,
    SolicitudRevisionHorarioRegistroCreateView,
    RegistroEstudiosPorMedicoCreateView,
    RegistroEstudiosPorMedicoAdminDetailView,
    RegistroEstudiosPorMedicoAnularView,
    RegistroEstudiosPorMedicoListView,
    RegistroEstudiosPorMedicoUpdateView,
    RegistroEstudiosPorMedicoDeleteView,
    generar_pdf_liquidacion,
    LiquidacionPorMedicoPorMesListView,  # [NUEVO v3.0] Vista unificada
    exportar_excel_liquidacion,  # [NUEVO v3.0] Exportación unificada
    exportar_excel_liquidacion_definitiva,
    exportar_excel_mis_registros,
    # RegistrarDiaSinPacientesView,  # [DEPRECADO] No se usa en Colegiales
    RegistrarGuardiaPasivaView,  # [NUEVO v2.0]
    GuardiaPasivaUpdateView,  # [NUEVO v3.2]
    GuardiaPasivaDeleteView,  # [NUEVO v3.2]
    CargaMasivaView,
    PortalLiquidacionInicioView,
    SolicitudRevisionHorarioAdminListView,
    SolicitudRevisionHorarioAdminDetailView,
    SolicitudRevisionHorarioResolverView,
    SolicitudRevisionHorarioBulkActionView,
    SolicitudRevisionHorarioAplicarView,
    SolicitudRevisionHorarioRecalcularAplicacionView,
    AuditoriaEcoSesionView,
    AuditoriaDopplerMMIIView,
    AuditoriaDopplerMMIIGenerarCasosView,
    AuditoriaDopplerMMIIRevisionView,
    AuditoriaDopplerMMIILoteView,
    AuditoriaDopplerMMIIAplicarPreviewView,
    AuditoriaDopplerMMIIAplicarView,
    AuditoriaDopplerMMIIRevertirPreviewView,
    AuditoriaDopplerMMIIRevertirView,
    AuditoriaEcoRegistroResolverView,
    AuditoriaEcoBulkResolverView,
    AuditoriaEcoRegistroCorregirView,
    AuditoriaEcoCorreccionPacsBulkView,
    CruceEgesLiquidacionPreviewView,
    RespaldoFuentesPreviewView,
    RevisionRespaldoFuentesView,
    ResolverRespaldoFuentesMasivoView,
    ValidarRespaldoFuentesView,
    ValidarRespaldoFuentesMasivoView,
    CruceEgesProcesarControlView,
    CruceEgesReanalizarJornadasView,
    CruceEgesBulkValidarOkView,
    CruceEgesBulkValidarSeleccionView,
    CruceEgesBulkCorregirDopplerView,
    CruceEgesAplicarHorarioResidenteView,
    CruceEgesRevertirHorarioResidenteView,
    CruceEgesRegistroResolverView,
    GruposTarifariosListView,
    GrupoTarifarioDetalleView,
    GrupoTarifarioTarifaNuevaView,
    TarifasGrupoBulkUpdateView,
    SesionContableRecalculoTarifasView,
    SesionContableListView,       # [NUEVO Fase B] Gestión del ciclo contable
    PreparacionLiquidacionRRHHPreviewView,
    sesion_contable_transicion,   # [NUEVO Fase B] Transición de estado
    sesion_contable_reabrir,
)

# [ELIMINADO - 16 de feb 2026] 
# ProcedimientosIntervensionismoListCreateView, ProcedimientosIntervensionismoListView, 
# ProcedimientosIntervensionismoUpdateView, ProcedimientosIntervensionismoDeleteView,
# ProcedimientosPorMedicoPorMesListView, exportar_excel_procedimientos
# Razón: En Colegiales, procedimientos se registran como estudios

app_name = 'liquidacion'

urlpatterns = [
    path('horario-consolidado/<int:registro_id>/<int:produccion_id>/', horario_consolidado, name='horario_consolidado'),
    path('sesiones/<int:pk>/circuito/seleccionar/', activar_circuito, name='circuito_seleccionar'),
    path('sesiones/<int:pk>/circuito/economia/', economia_circuito, name='circuito_economia'),
    path('jornadas-contractuales/', JornadasContractualesView.as_view(), name='jornadas_contractuales'),
    path('jornadas-contractuales/nueva/', JornadaContractualCreateView.as_view(), name='jornada_contractual_nueva'),

    # ===== PORTAL ADMINISTRATIVO (Sin Login) =====
    path('portal/', PortalLiquidacionInicioView.as_view(), name='portal_inicio'),
    path('grupos-tarifarios/', GruposTarifariosListView.as_view(), name='grupos_tarifarios_list'),
    path(
        'grupos-tarifarios/tarifas/actualizacion-masiva/',
        TarifasGrupoBulkUpdateView.as_view(),
        name='grupo_tarifario_tarifa_bulk_update',
    ),
    path('grupos-tarifarios/<int:pk>/', GrupoTarifarioDetalleView.as_view(), name='grupo_tarifario_detalle'),
    path(
        'solicitudes-revision-horario/',
        SolicitudRevisionHorarioAdminListView.as_view(),
        name='solicitudes_revision_horario_list',
    ),
    path(
        'solicitudes-revision-horario/<int:pk>/',
        SolicitudRevisionHorarioAdminDetailView.as_view(),
        name='solicitudes_revision_horario_detalle',
    ),
    path(
        'solicitudes-revision-horario/<int:pk>/resolver/',
        SolicitudRevisionHorarioResolverView.as_view(),
        name='solicitud_revision_horario_resolver',
    ),
    path(
        'solicitudes-revision-horario/accion-masiva/',
        SolicitudRevisionHorarioBulkActionView.as_view(),
        name='solicitudes_revision_horario_accion_masiva',
    ),
    path(
        'solicitudes-revision-horario/<int:pk>/aplicar/',
        SolicitudRevisionHorarioAplicarView.as_view(),
        name='solicitud_revision_horario_aplicar',
    ),
    path(
        'solicitudes-revision-horario/<int:pk>/recalcular-aplicacion/',
        SolicitudRevisionHorarioRecalcularAplicacionView.as_view(),
        name='solicitud_revision_horario_recalcular_aplicacion',
    ),
    path(
        'sesiones/<int:pk>/auditoria-eco/',
        AuditoriaEcoSesionView.as_view(),
        name='auditoria_eco_sesion',
    ),
    path(
        'auditoria-doppler-mmii/',
        AuditoriaDopplerMMIIView.as_view(),
        name='auditoria_doppler_mmii',
    ),
    path(
        'auditoria-doppler-mmii/generar-casos/',
        AuditoriaDopplerMMIIGenerarCasosView.as_view(),
        name='auditoria_doppler_mmii_generar_casos',
    ),
    path(
        'auditoria-doppler-mmii/<int:caso_id>/resolver/',
        AuditoriaDopplerMMIIRevisionView.as_view(),
        name='auditoria_doppler_mmii_resolver',
    ),
    path(
        'auditoria-doppler-mmii/confirmar-lote/',
        AuditoriaDopplerMMIILoteView.as_view(),
        name='auditoria_doppler_mmii_confirmar_lote',
    ),
    path(
        'auditoria-doppler-mmii/aplicar-preview/',
        AuditoriaDopplerMMIIAplicarPreviewView.as_view(),
        name='auditoria_doppler_mmii_aplicar_preview',
    ),
    path(
        'auditoria-doppler-mmii/aplicar/',
        AuditoriaDopplerMMIIAplicarView.as_view(),
        name='auditoria_doppler_mmii_aplicar',
    ),
    path(
        'auditoria-doppler-mmii/revertir-preview/',
        AuditoriaDopplerMMIIRevertirPreviewView.as_view(),
        name='auditoria_doppler_mmii_revertir_preview',
    ),
    path(
        'auditoria-doppler-mmii/revertir/',
        AuditoriaDopplerMMIIRevertirView.as_view(),
        name='auditoria_doppler_mmii_revertir',
    ),
    path(
        'sesiones/<int:pk>/auditoria-eco/<int:registro_pk>/resolver/',
        AuditoriaEcoRegistroResolverView.as_view(),
        name='auditoria_eco_registro_resolver',
    ),
    path(
        'sesiones/<int:pk>/auditoria-eco/resolver-masivo/',
        AuditoriaEcoBulkResolverView.as_view(),
        name='auditoria_eco_resolver_masivo',
    ),
    path(
        'sesiones/<int:pk>/auditoria-eco/<int:registro_pk>/corregir/',
        AuditoriaEcoRegistroCorregirView.as_view(),
        name='auditoria_eco_registro_corregir',
    ),
    path(
        'sesiones/<int:pk>/auditoria-eco/corregir-ajustes-masivo/',
        AuditoriaEcoCorreccionPacsBulkView.as_view(),
        name='auditoria_eco_correccion_pacs_masiva',
    ),
    path(
        'sesiones/<int:pk>/respaldo-fuentes/',
        RespaldoFuentesPreviewView.as_view(),
        name='respaldo_fuentes_preview',
    ),
    path(
        'sesiones/<int:pk>/respaldo-fuentes/validar/',
        ValidarRespaldoFuentesView.as_view(),
        name='respaldo_fuentes_validar',
    ),
    path(
        'sesiones/<int:pk>/respaldo-fuentes/validar-masivo/',
        ValidarRespaldoFuentesMasivoView.as_view(),
        name='respaldo_fuentes_validar_masivo',
    ),
    path(
        'sesiones/<int:pk>/respaldo-fuentes/<int:registro_pk>/revisar/',
        RevisionRespaldoFuentesView.as_view(),
        name='respaldo_fuentes_revisar',
    ),
    path(
        'sesiones/<int:pk>/respaldo-fuentes/resolver-sugeridos/',
        ResolverRespaldoFuentesMasivoView.as_view(),
        name='respaldo_fuentes_resolver_sugeridos',
    ),
    path(
        'sesiones/<int:pk>/cruce-eges/',
        CruceEgesLiquidacionPreviewView.as_view(),
        name='cruce_eges_liquidacion_preview',
    ),
    path(
        'sesiones/<int:pk>/cruce-eges/procesar/',
        CruceEgesProcesarControlView.as_view(),
        name='cruce_eges_procesar_control',
    ),
    path(
        'sesiones/<int:pk>/cruce-eges/reanalizar-jornadas/',
        CruceEgesReanalizarJornadasView.as_view(),
        name='cruce_eges_reanalizar_jornadas',
    ),
    path(
        'sesiones/<int:pk>/cruce-eges/<int:registro_pk>/resolver/',
        CruceEgesRegistroResolverView.as_view(),
        name='cruce_eges_registro_resolver',
    ),
    path(
        'sesiones/<int:pk>/cruce-eges/validar-ok/',
        CruceEgesBulkValidarOkView.as_view(),
        name='cruce_eges_validar_ok',
    ),
    path(
        'sesiones/<int:pk>/cruce-eges/validar-seleccion/',
        CruceEgesBulkValidarSeleccionView.as_view(),
        name='cruce_eges_validar_seleccion',
    ),
    path(
        'sesiones/<int:pk>/cruce-eges/corregir-doppler/',
        CruceEgesBulkCorregirDopplerView.as_view(),
        name='cruce_eges_corregir_doppler',
    ),
    path(
        'sesiones/<int:pk>/cruce-eges/aplicar-horario-residente/',
        CruceEgesAplicarHorarioResidenteView.as_view(),
        name='cruce_eges_aplicar_horario_residente',
    ),
    path(
        'sesiones/<int:pk>/cruce-eges/revertir-horario-residente/',
        CruceEgesRevertirHorarioResidenteView.as_view(),
        name='cruce_eges_revertir_horario_residente',
    ),
    path(
        'grupos-tarifarios/<int:grupo_pk>/tarifas/nueva/',
        GrupoTarifarioTarifaNuevaView.as_view(),
        name='grupo_tarifario_tarifa_nueva',
    ),
    
    # [NUEVO v3.0 - VISTA UNIFICADA RECOMENDADA]
    path('liquidacion-mensual/', LiquidacionPorMedicoPorMesListView.as_view(), name='liquidacion_mensual'),
    path(
        'sesiones/<int:pk>/recalcular-tarifas/',
        SesionContableRecalculoTarifasView.as_view(),
        name='sesion_recalculo_tarifas',
    ),
    path('exportar_excel_liquidacion/', exportar_excel_liquidacion, name='exportar_excel_liquidacion'),
    path(
        'exportar_excel_liquidacion_definitiva/',
        exportar_excel_liquidacion_definitiva,
        name='exportar_excel_liquidacion_definitiva',
    ),

    # ===== RUTAS INTERNAS (Requieren Login) =====
    path('estudios/nuevo/', EstudiosCreateView.as_view(), name='estudios_nuevo'),
    path('estudios/', EstudiosListView.as_view(), name='estudios_list'),
    path('estudios/<int:pk>/editar/', EstudiosUpdateView.as_view(), name='estudios_edit'),

    # Rutas para Registro de Estudios por Medico
    path('registro_estudios_por_medico/nuevo/', RegistroEstudiosPorMedicoCreateView.as_view(), name='registroestudios_nuevo'),
    path('registro_estudios_por_medico/', RegistroEstudiosPorMedicoListView.as_view(), name='registroestudios_list'),
    path('registro_estudios_por_medico/exportar-excel/', exportar_excel_mis_registros, name='exportar_excel_mis_registros'),
    path('registro_estudios_por_medico/<int:pk>/inspeccionar/', RegistroEstudiosPorMedicoAdminDetailView.as_view(), name='registroestudios_admin_detalle'),
    path('registro_estudios_por_medico/<int:pk>/anular/', RegistroEstudiosPorMedicoAnularView.as_view(), name='registroestudios_anular'),
    path(
        'registro_estudios_por_medico/<int:registro_pk>/solicitar-revision/',
        SolicitudRevisionHorarioRegistroCreateView.as_view(),
        name='solicitud_revision_horario_nueva',
    ),
    path('editar/<int:pk>/', RegistroEstudiosPorMedicoUpdateView.as_view(), name='registroestudios_edit'),
    path('eliminar/<int:pk>/', RegistroEstudiosPorMedicoDeleteView.as_view(), name='registroestudios_delete'),
    # path('registrar-dia-sin-pacientes/', RegistrarDiaSinPacientesView.as_view(), name='registrar_dia_sin_pacientes'),  # [DEPRECADO]

    # Rutas nuevas v2.0
    path('guardia-pasiva/nuevo/', RegistrarGuardiaPasivaView.as_view(), name='registrar_guardia_pasiva'),
    path('guardia-pasiva/editar/<int:pk>/', GuardiaPasivaUpdateView.as_view(), name='editar_guardia_pasiva'),
    path('guardia-pasiva/eliminar/<int:pk>/', GuardiaPasivaDeleteView.as_view(), name='eliminar_guardia_pasiva'),

    # Ruta para generar PDF
    path('generar-pdf/', generar_pdf_liquidacion, name='generar_pdf_liquidacion'),

    # [ELIMINADO - 16 de febrero 2026]
    # Rutas de procedimientos intervensionismo eliminadas:
    # - path('procedimientos-intervensionismo/', ...)
    # - path('procedimientos_intervensionismo/<int:pk>/editar/', ...)
    # - path('procedimientos_intervensionismo/<int:pk>/eliminar/', ...)
    # - path('mis-procedimientos/', ...)
    # Razón: En Colegiales se usa RegistroEstudios para todo

    # Ruta para la carga masiva de estudios (solo admin)
    path('carga-excel/', CargaMasivaView.as_view(), name='carga-masiva'),

    # ===== GESTIÓN DE SESIONES CONTABLES (Fase B) =====
    path('sesiones/', SesionContableListView.as_view(), name='sesiones_list'),
    path('sesiones/<int:pk>/rrhh/preview/', PreparacionLiquidacionRRHHPreviewView.as_view(), name='preparacion_rrhh_preview'),
    path('sesiones/<int:pk>/transicion/', sesion_contable_transicion, name='sesion_transicion'),
    path('sesiones/<int:pk>/reabrir/', sesion_contable_reabrir, name='sesion_reabrir'),
]
