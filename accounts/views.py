from django.shortcuts import render, redirect
from django.views.generic.edit import CreateView, UpdateView
from django.urls import reverse_lazy
from django.core.mail import send_mail
from django.conf import settings as django_settings
from .forms import CustomUserCreationForm, CompletarPerfilForm, CustomUserChangeForm, UsernameRecoveryForm
from .models import CustomUser, NotificacionCicloResidencia
from django.contrib.messages.views import SuccessMessageMixin
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import Group
from django.db import transaction
from django.contrib import messages
from django.views.decorators.http import require_POST
from django.http import Http404
from django.utils import timezone
from django.utils.http import url_has_allowed_host_and_scheme


class UserRegisterView(SuccessMessageMixin, CreateView):
    """Vista de registro simplificada - solo datos básicos."""
    form_class = CustomUserCreationForm
    template_name = 'registration/register_tailwind.html'
    success_url = reverse_lazy('login')
    success_message = "Tu cuenta ha sido creada exitosamente. Ahora puedes iniciar sesión."

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['hide_navbar'] = True
        return context


@login_required
def completar_perfil(request):
    """
    Vista para completar el perfil del usuario post-registro.
    Solo accesible para usuarios con perfil incompleto.
    """
    # Si el perfil ya está completo, redirigir al home
    if request.user.perfil_completo:
        messages.info(request, 'Tu perfil ya está completo.')
        return redirect('home')
    
    if request.method == 'POST':
        rol_anterior = request.user.rol
        form = CompletarPerfilForm(request.POST, instance=request.user)
        if form.is_valid():
            if form.cleaned_data.get('rol') == 'administrativo' and rol_anterior != 'administrativo':
                from consultorios.permisos import GRUPO_REGISTRO_CONSULTORIOS
                with transaction.atomic():
                    usuario = form.save(commit=False)
                    usuario.rol = None
                    usuario.perfil_completo = True
                    usuario.save()
                    usuario.groups.add(Group.objects.get(name=GRUPO_REGISTRO_CONSULTORIOS))
                return redirect('consultorios:dashboard')
            form.save()
            messages.success(
                request,
                '¡Perfil completado exitosamente! Ahora tienes acceso completo al sistema.'
            )
            return redirect('home')
    else:
        form = CompletarPerfilForm(instance=request.user)
    
    return render(request, 'accounts/completar_perfil.html', {
        'form': form,
        'hide_navbar': False,  # Mostrar navbar pero con acceso limitado
    })


@login_required
def editar_perfil(request):
    """
    Vista para editar el perfil del usuario.
    Permite modificar datos personales y preferencias.
    """
    if request.method == 'POST':
        form = CustomUserChangeForm(request.POST, request.FILES, instance=request.user)
        form.fields['rol'].disabled = True  # El rol lo gestiona Jefatura, no el perfil propio.
        if form.is_valid():
            form.save()
            messages.success(
                request,
                'Tu perfil ha sido actualizado exitosamente.'
            )
            return redirect('accounts:editar_perfil')
    else:
        form = CustomUserChangeForm(instance=request.user)
        form.fields['rol'].disabled = True

    return render(request, 'accounts/editar_perfil.html', {
        'form': form,
    })


def username_recovery(request):
    """
    Vista pública para recuperar el nombre de usuario olvidado.
    Envía el username por email sin revelar si la cuenta existe (anti-enumeración).
    """
    if request.method == 'POST':
        form = UsernameRecoveryForm(request.POST)
        if form.is_valid():
            email = form.cleaned_data['email'].lower().strip()
            try:
                user = CustomUser.objects.get(email__iexact=email)
                send_mail(
                    subject='Recuperación de nombre de usuario',
                    message=(
                        f'Hola {user.get_full_name() or user.username},\n\n'
                        f'Tu nombre de usuario es: {user.username}\n\n'
                        'Si no solicitaste este correo, puedes ignorarlo.\n\n'
                        'Equipo de Gestión Médica'
                    ),
                    from_email=django_settings.DEFAULT_FROM_EMAIL,
                    recipient_list=[user.email],
                    fail_silently=True,
                )
            except CustomUser.DoesNotExist:
                pass  # No revelar si el email existe o no
            # Siempre redirigir a la misma página de confirmación
            return redirect('accounts:username_recovery_done')
    else:
        form = UsernameRecoveryForm()

    return render(request, 'accounts/recuperar_usuario.html', {
        'form': form,
        'hide_navbar': True,
    })


def username_recovery_done(request):
    """Página de confirmación tras solicitar recuperación de usuario."""
    return render(request, 'accounts/recuperar_usuario_done.html', {
        'hide_navbar': True,
    })


@login_required
@require_POST
def eliminar_avatar(request):
    """Elimina el avatar del usuario y borra el archivo del storage."""
    if request.user.avatar:
        request.user.avatar.delete(save=True)
        messages.success(request, 'Foto de perfil eliminada correctamente.')
    return redirect('accounts:editar_perfil')


@login_required
@require_POST
def confirmar_notificacion_ciclo(request, pk):
    """Marca como vista una notificación académica perteneciente al usuario actual."""
    try:
        notificacion = request.user.notificaciones_ciclo_residencia.get(pk=pk)
    except NotificacionCicloResidencia.DoesNotExist as exc:
        raise Http404 from exc

    if notificacion.vista_en:
        destino = request.POST.get('next') or '/'
    else:
        notificacion.vista_en = timezone.now()
        notificacion.save(update_fields=['vista_en'])
        destino = request.POST.get('next') or '/'

    if not url_has_allowed_host_and_scheme(
        destino,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        destino = '/'
    return redirect(destino)
