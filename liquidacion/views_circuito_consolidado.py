import json
from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse

from .models import SesionContable
from .services_circuito_consolidado import (POR_PAGINA, seleccion_vigente, seleccionar_consolidacion,
    preparar_circuito, proponer_economia, confirmar_economia)


def _destino(sesion_id, etapa='economia'):
    return reverse('liquidacion:respaldo_fuentes_preview', args=[sesion_id]) + '?etapa=' + etapa


@login_required
def activar_circuito(request, pk):
    if not (request.user.is_superuser or request.user.rol == 'jefe_servicio'):
        return redirect('home')
    if request.method == 'POST':
        try:
            seleccionar_consolidacion(sesion_id=pk, produccion_id=request.POST.get('produccion_id'),
                firma=request.POST.get('firma'), usuario=request.user)
            messages.success(request, 'Consolidación elegida para la sesión. Los respaldos y revisiones previos se conservan; no se modificaron importes.')
        except ValidationError as error:
            messages.error(request, '; '.join(error.messages))
    return redirect('liquidacion:respaldo_fuentes_preview', pk=pk)


@login_required
def economia_circuito(request, pk):
    if not (request.user.is_superuser or request.user.rol in {'jefe_servicio', 'administrativo'}):
        return redirect('home')
    sesion = get_object_or_404(SesionContable, pk=pk)
    seleccion = seleccion_vigente(sesion)
    if not seleccion:
        messages.info(request, 'Elegí una producción consolidada y usala para esta sesión antes de revisar importes.')
        return redirect('liquidacion:respaldo_fuentes_preview', pk=pk)
    if request.method == 'POST':
        try:
            firmas = json.loads(request.POST.get('firmas', '{}'))
            seleccionados = request.POST.getlist('registros')
            if not isinstance(firmas, dict) or any(pk not in firmas for pk in seleccionados):
                raise ValidationError('La selección no corresponde a esta propuesta.')
            resultado = confirmar_economia(sesion_id=pk, produccion_id=seleccion.produccion_id,
                firmas={pk: firmas[pk] for pk in seleccionados}, usuario=request.user, motivo=request.POST.get('motivo'))
            messages.success(request, f"{resultado['confirmadas']} revisiones económicas confirmadas; {resultado['ajustes']} ajustes aplicados con historial. La sesión aún no se cerró.")
        except (ValidationError, json.JSONDecodeError) as error:
            messages.error(request, '; '.join(error.messages) if isinstance(error, ValidationError) else 'La propuesta no es válida.')
        return redirect(_destino(pk))
    etapa = 'cierre' if request.GET.get('etapa') == 'cierre' else 'economia'
    contexto, error, pagina, firmas = None, '', None, {}
    try:
        contexto = preparar_circuito(sesion, seleccion.produccion_id)
        filtro = request.GET.get('mostrar', 'pendientes')
        filas = [item for item in contexto['filas'] if filtro == 'todas'
                 or (filtro == 'confirmadas' and item['etapa'] == 'confirmada')
                 or (filtro not in {'todas', 'confirmadas'} and item['etapa'] != 'confirmada')]
        pagina = Paginator(filas, POR_PAGINA).get_page(request.GET.get('page'))
        from .presentacion_circuito import agregar_contexto_fuentes
        agregar_contexto_fuentes(pagina)
        total_actual, total_propuesto = Decimal('0'), Decimal('0')
        for item in pagina:
            if item['etapa'] == 'economia' and etapa == 'economia':
                try:
                    item['propuesta'] = proponer_economia(contexto, item, request.user)
                    firmas[str(item['registro'].pk)] = item['propuesta']['firma']
                    total_actual += Decimal(item['propuesta']['datos']['monto_anterior'])
                    total_propuesto += Decimal(item['propuesta']['datos']['monto_nuevo'])
                except ValidationError as exc:
                    item['error_economico'] = '; '.join(exc.messages)
    except ValidationError as exc:
        error = '; '.join(exc.messages)
        total_actual = total_propuesto = Decimal('0')
    from .services_cierre import construir_checklist_cierre_sesion
    checklist = construir_checklist_cierre_sesion(sesion, user=request.user) if etapa == 'cierre' else None
    return render(request, 'liquidacion/circuito_consolidado.html', {
        'sesion': sesion, 'seleccion_circuito': seleccion, 'produccion_validada': seleccion.produccion,
        'circuito': contexto, 'error': error, 'pagina': pagina, 'firmas': firmas,
        'etapa': etapa, 'mostrar': request.GET.get('mostrar', 'pendientes'), 'checklist': checklist,
        'total_actual': total_actual, 'total_propuesto': total_propuesto,
        'puede_confirmar': (request.user.is_superuser or request.user.rol == 'jefe_servicio')
            and sesion.estado in {'ABIERTA', 'REVISION'},
    })
