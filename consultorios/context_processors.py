# -*- coding: utf-8 -*-
"""
Context processor para el módulo consultorios.
Inyecta variables de contexto comunes en todas las vistas del módulo.
"""

from .models import AusenciaCobertura, EstadoAusenciaCobertura
from .permisos import es_administracion_consultorios, puede_aprobar_propuesta_residencia


def consultorios_context(request):
    """
    Inyecta en todos los templates:
      - puede_gestionar_bloques: bool
      - ausencias_pendientes_count: int (ausencias REPORTADAS o PROPUESTAS)
    """
    if not request.user.is_authenticated:
        return {}

    from .views import usuario_puede_gestionar_bloques
    puede = usuario_puede_gestionar_bloques(request.user)

    count = 0
    if puede:
        count = AusenciaCobertura.objects.filter(
            archivado_prueba_en__isnull=True,
            estado__in=[
                EstadoAusenciaCobertura.REPORTADA,
                EstadoAusenciaCobertura.PROPUESTA,
            ]
        ).count()

    administracion_consultorios = es_administracion_consultorios(request.user)
    from .residencia import puede_publicar, es_referente_consultorios
    return {
        'aprueba_propuestas_residencia': puede_aprobar_propuesta_residencia(request.user),
        'edita_horario_residencia': es_referente_consultorios(request.user),
        'ver_plan_residencia': puede_publicar(request.user) or es_referente_consultorios(request.user) or request.user.es_residente_activo(),
        'administracion_consultorios': administracion_consultorios,
        'puede_configurar_salas': puede and not administracion_consultorios,
        'puede_eliminar_bloques': puede and not administracion_consultorios,
        'puede_gestionar_bloques': puede,
        'ausencias_pendientes_count': count,
    }
