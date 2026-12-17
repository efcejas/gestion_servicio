import logging

from django.conf import settings
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import reverse

logger = logging.getLogger(__name__)


def notificar_consultorios(destinatarios, asunto, texto, ruta=None):
    if not getattr(settings, 'CONSULTORIOS_EMAIL_NOTIFICACIONES', False):
        return
    direcciones = set()
    for usuario in destinatarios:
        direccion = (usuario.email or '').strip() if usuario and usuario.is_active else ''
        try:
            validate_email(direccion)
        except ValidationError:
            continue
        direcciones.add(direccion)
    if ruta:
        texto = f"{texto}\n\n{settings.SITE_URL.rstrip('/')}{ruta}"

    def enviar():
        for direccion in sorted(direcciones):
            try:
                send_mail(asunto, texto, settings.DEFAULT_FROM_EMAIL, [direccion])
            except Exception:
                logger.exception('Error al enviar notificación de Consultorios')

    if direcciones:
        transaction.on_commit(enviar)


def avisar_asignacion(residente, fecha, sala, inicio, fin, *, cobertura=False, detalle=''):
    if not residente or not residente.es_residente_activo():
        return
    accion = 'Cobertura confirmada' if cobertura else 'Agenda confirmada'
    notificar_consultorios(
        [residente], f'Consultorios: {accion.lower()}',
        f'{accion}: {fecha:%d/%m/%Y}, {inicio:%H:%M} a {fin:%H:%M}, {sala}.{detalle}',
        f"{reverse('consultorios:grilla_semanal')}?fecha={fecha.isoformat()}",
    )
