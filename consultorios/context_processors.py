# -*- coding: utf-8 -*-
"""
Context processor para el módulo consultorios.
Inyecta variables de contexto comunes en todas las vistas del módulo.
"""

from .models import AusenciaCobertura, EstadoAusenciaCobertura
from .permisos import (
    es_administracion_consultorios, es_jefatura_consultorios, puede_aprobar_propuesta_residencia,
    puede_editar_agenda_base, puede_operar_coberturas,
)


def consultorios_context(request):
    """
    Inyecta en todos los templates:
      - puede_gestionar_bloques: bool
      - ausencias_pendientes_count: int (ausencias REPORTADAS o PROPUESTAS)
    """
    if not request.user.is_authenticated:
        return {}

    puede = puede_editar_agenda_base(request.user)
    opera = puede_operar_coberturas(request.user)
    jefatura = es_jefatura_consultorios(request.user)

    count = 0
    if opera:
        count = AusenciaCobertura.objects.filter(
            archivado_prueba_en__isnull=True,
            estado__in=[
                EstadoAusenciaCobertura.REPORTADA,
                EstadoAusenciaCobertura.PROPUESTA,
            ]
        ).count()

    administracion_consultorios = es_administracion_consultorios(request.user)
    aviso = getattr(request, 'session', {}).get('consultorios_bloque_creado')
    if aviso and aviso['ruta'] == request.path:
        request.session.pop('consultorios_bloque_creado', None)
    else:
        aviso = None
    from .residencia import puede_publicar, es_referente_consultorios
    return {
        'aviso_bloque_creado': aviso,
        'aprueba_propuestas_residencia': puede_aprobar_propuesta_residencia(request.user),
        'edita_horario_residencia': es_referente_consultorios(request.user),
        'ver_plan_residencia': puede_publicar(request.user) or es_referente_consultorios(request.user) or request.user.es_residente_activo(),
        'administracion_consultorios': administracion_consultorios,
        'puede_configurar_salas': jefatura,
        'puede_eliminar_bloques': request.user.is_superuser,
        'puede_operar_coberturas': opera,
        'puede_buscar_franjas': puede or opera,
        'jefatura_consultorios': jefatura,
        'puede_gestionar_bloques': puede,
        'ausencias_pendientes_count': count,
    }
