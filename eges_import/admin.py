from django.contrib import admin
from django.core.exceptions import ValidationError
from django.template.response import TemplateResponse
from .models import ImportBatch, EgesRow, DirectorToken, NombreObraSocial, NettermLote, RetiroFuente


class RetiroFuenteAdminMixin:
    actions = ['retirar_seleccion']
    origen_retiro = ''

    def get_queryset(self, request):
        return self.model.all_objects.all()

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.action(description='Retirar lote incorrecto y revisar sus efectos')
    def retirar_seleccion(self, request, queryset):
        from .services_retiro_fuentes import preparar_retiro, retirar_fuente
        if not request.user.is_superuser or queryset.count() != 1:
            self.message_user(request, 'Seleccioná un solo lote y usá una cuenta de superusuario.', level='ERROR')
            return
        fuente = queryset.first()
        try:
            if request.POST.get('confirmar_retiro'):
                retirar_fuente(origen=self.origen_retiro, fuente_id=fuente.pk,
                               firma=request.POST.get('firma'), usuario=request.user,
                               motivo=request.POST.get('motivo'))
                self.message_user(request, 'Fuente retirada. Se conserva el historial; las sesiones cerradas requieren corrección contable.')
                return
            impacto = preparar_retiro(origen=self.origen_retiro, fuente_id=fuente.pk, usuario=request.user)
        except ValidationError as error:
            self.message_user(request, '; '.join(error.messages), level='ERROR')
            return
        return TemplateResponse(request, 'admin/eges_import/retirar_fuente.html', {
            **self.admin_site.each_context(request), 'title': 'Revisar retiro de fuente',
            'impacto': impacto, 'fuente': fuente, 'opts': self.model._meta,
        })


@admin.register(ImportBatch)
class ImportBatchAdmin(RetiroFuenteAdminMixin, admin.ModelAdmin):
    origen_retiro = 'EGES'
    list_display = ['id', 'archivo_nombre', 'retirado', 'usuario', 'fecha_importacion', 'total_filas', 'total_estudios_finalizados']
    list_filter = ['fecha_importacion', 'usuario']
    search_fields = ['archivo_nombre']
    readonly_fields = [
        'fecha_importacion', 'total_filas', 'total_ingresos_unicos',
        'total_estudios_candidatos', 'total_estudios_finalizados',
        'total_tc', 'total_rm', 'total_rx', 'total_dx', 'total_mam', 'total_eco', 'total_otros'
    ]
    fieldsets = (
        ('Información del Lote', {
            'fields': ('usuario', 'archivo_nombre', 'fecha_importacion')
        }),
        ('Métricas Generales', {
            'fields': ('total_filas', 'total_ingresos_unicos', 'total_estudios_candidatos', 'total_estudios_finalizados')
        }),
        ('Métricas por Modalidad', {
            'fields': ('total_tc', 'total_rm', 'total_rx', 'total_dx', 'total_mam', 'total_eco', 'total_otros')
        }),
    )


@admin.register(EgesRow)
class EgesRowAdmin(admin.ModelAdmin):
    def has_delete_permission(self, request, obj=None):
        return False
    list_display = ['id', 'batch', 'dni_paciente', 'apellido_nombre', 'fecha_turno',
                    'hora_turno', 'tipo_atencion', 'practica', 'cantidad', 'obra_social',
                    'modalidad', 'sub_modalidad', 'medico_informante', 'medico_actuante',
                    'estado_turno', 'es_insumo']
    list_filter = ['modalidad', 'sub_modalidad', 'tipo_atencion', 'es_insumo', 'estado_turno', 'batch']
    search_fields = ['historia_clinica', 'apellido_nombre', 'practica', 'servicio',
                     'dni_paciente', 'medico_informante', 'medico_actuante', 'obra_social']


@admin.register(NombreObraSocial)
class NombreObraSocialAdmin(admin.ModelAdmin):
    list_display = ['codigo', 'nombre']
    search_fields = ['codigo', 'nombre']
    ordering = ['nombre']


@admin.register(DirectorToken)
class DirectorTokenAdmin(admin.ModelAdmin):
    list_display = ['nombre_etiqueta', 'token', 'activo', 'fecha_creacion', 'fecha_ultimo_acceso']
    list_editable = ['activo']
    list_filter = ['activo']
    search_fields = ['nombre_etiqueta']
    readonly_fields = ['token', 'fecha_creacion', 'fecha_ultimo_acceso']


@admin.register(NettermLote)
class NettermLoteAdmin(RetiroFuenteAdminMixin, admin.ModelAdmin):
    origen_retiro = 'NETTERM'
    list_display = ['id', 'archivo_nombre', 'retirado', 'fecha_importacion', 'importado_por']
    readonly_fields = ['archivo_nombre', 'archivo_sha256', 'version_parser', 'importado_por',
                       'fecha_importacion', 'motivo', 'resumen_json', 'advertencias_json', 'retirado']

    def has_add_permission(self, request):
        return False


@admin.register(RetiroFuente)
class RetiroFuenteAdmin(admin.ModelAdmin):
    list_display = ['origen', 'fuente_id', 'fecha', 'realizado_por']
    readonly_fields = ['origen', 'fuente_id', 'motivo', 'impacto_json', 'realizado_por', 'fecha']

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
