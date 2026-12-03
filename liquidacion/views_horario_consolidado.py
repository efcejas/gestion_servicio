from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .models import AjusteHorarioConsolidado, RegistroEstudiosPorMedico
from .services_horario_consolidado import (aplicar_horario_consolidado,
    construir_plan_horario_consolidado, revertir_horario_consolidado)


@login_required
def horario_consolidado(request, registro_id, produccion_id):
    if not (request.user.is_superuser or request.user.rol == 'jefe_servicio'):
        return redirect('home')
    registro = get_object_or_404(RegistroEstudiosPorMedico, pk=registro_id)
    destino = reverse('liquidacion:horario_consolidado', args=[registro_id, produccion_id])
    if request.method == 'POST':
        try:
            if request.POST.get('accion') == 'revertir':
                evento_id = request.POST.get('evento_id', '')
                if not evento_id.isdigit():
                    raise ValidationError('Seleccioná un ajuste válido para revertir.')
                evento = get_object_or_404(AjusteHorarioConsolidado, pk=int(evento_id),
                                           registro=registro, produccion_id=produccion_id)
                revertir_horario_consolidado(evento_id=evento.pk, usuario=request.user,
                                             motivo=request.POST.get('motivo'))
                messages.success(request, 'Ajuste revertido con historial. Se restauraron horario y monto anteriores.')
            elif request.POST.get('accion') == 'aplicar':
                aplicar_horario_consolidado(registro_id=registro_id, produccion_id=produccion_id,
                                            firma=request.POST.get('firma'), usuario=request.user,
                                            motivo=request.POST.get('motivo'))
                messages.success(request, 'Horario y monto confirmados. La aplicación quedó registrada para su auditoría y reversión.')
            else:
                raise ValidationError('Elegí una acción válida.')
        except ValidationError as error:
            messages.error(request, '; '.join(error.messages))
        return redirect(destino)
    plan, error = None, ''
    try:
        plan = construir_plan_horario_consolidado(registro_id=registro_id, produccion_id=produccion_id,
                                                 usuario=request.user)
    except ValidationError as exc:
        error = '; '.join(exc.messages)
    evento = AjusteHorarioConsolidado.objects.filter(registro=registro, produccion_id=produccion_id,
                                                     revertido=False).first()
    return render(request, 'liquidacion/horario_consolidado.html',
                  {'registro': registro, 'produccion_id': produccion_id, 'plan': plan, 'error': error, 'evento': evento})
