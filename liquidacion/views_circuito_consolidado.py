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
    preparar_circuito, preparar_aprobacion_profesional, proponer_economia, confirmar_economia)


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
    from .presentacion_circuito import FILTROS_ECONOMIA, filtrar_economia
    from urllib.parse import urlencode
    filtro = request.GET.get('mostrar', 'pendientes')
    if filtro not in FILTROS_ECONOMIA:
        filtro = 'pendientes'
    busqueda = request.GET.get('q', '').strip()[:150]
    profesional_id = request.GET.get('profesional', '')
    if not profesional_id.isdigit() or len(profesional_id) > 12:
        profesional_id = ''
    profesionales, resumen_profesional = [], None
    if request.method == 'POST':
        try:
            firmas = json.loads(request.POST.get('firmas', '{}'))
            seleccionados = request.POST.getlist('registros')
            if not isinstance(firmas, dict) or any(pk not in firmas for pk in seleccionados):
                raise ValidationError('La selección no corresponde a esta propuesta.')
            resultado = confirmar_economia(sesion_id=pk, produccion_id=seleccion.produccion_id,
                firmas=(
                    firmas
                    if request.POST.get('alcance_profesional') == '1'
                    else {pk: firmas[pk] for pk in seleccionados}
                ),
                usuario=request.user, motivo=request.POST.get('motivo'),
                alcance_profesional=request.POST.get('alcance_profesional') == '1',
                profesional_id=request.POST.get('profesional_id') or profesional_id)
            messages.success(request, f"{resultado['confirmadas']} revisiones económicas confirmadas; {resultado['ajustes']} ajustes aplicados con historial. La sesión aún no se cerró.")
        except (ValidationError, json.JSONDecodeError) as error:
            messages.error(request, '; '.join(error.messages) if isinstance(error, ValidationError) else 'La propuesta no es válida.')
        return redirect(_destino(pk) + '&' + urlencode({'mostrar': filtro, 'q': busqueda, 'profesional': profesional_id}))
    etapa = 'cierre' if request.GET.get('etapa') == 'cierre' else 'economia'
    contexto, error, pagina, firmas = None, '', None, {}
    aprobacion_profesional = None
    try:
        alcance = profesional_id if etapa == 'economia' and profesional_id else None
        contexto = preparar_circuito(sesion, seleccion.produccion_id, profesional_id=alcance)
        medicos = {str(item['registro'].medico_id): item['registro'].medico for item in contexto['filas']}
        if alcance:
            from django.contrib.auth import get_user_model
            from .services_circuito_consolidado import TIPOS_ECO
            ids = sesion.practicas.filter(anulado=False, registroestudio__estudio__tipo__in=TIPOS_ECO).values('medico_id')
            medicos = {str(m.pk): m for m in get_user_model().objects.filter(pk__in=ids).only(
                'pk', 'first_name', 'last_name', 'username')}
        profesionales = sorted(({'id': clave, 'nombre': medico.get_full_name() or medico.get_username()}
                                for clave, medico in medicos.items()), key=lambda m: (m['nombre'].casefold(), m['id']))
        filas_profesional = [item for item in contexto['filas']
                             if not profesional_id or str(item['registro'].medico_id) == profesional_id]
        if profesional_id:
            total = len(filas_profesional)
            confirmadas = sum(item['etapa'] == 'confirmada' for item in filas_profesional)
            resumen_profesional = {'nombre': (medicos[profesional_id].get_full_name() or medicos[profesional_id].get_username())
                                     if profesional_id in medicos else 'Profesional sin registros ECO en esta sesión',
                                  'total': total, 'confirmadas': confirmadas, 'pendientes': total - confirmadas}
            if alcance and request.GET.get('preparar_lote') == '1' and medicos.get(profesional_id):
                try:
                    aprobacion_profesional = preparar_aprobacion_profesional(
                        contexto,
                        profesional_id,
                        request.user,
                    )
                except ValidationError as exc:
                    error = '; '.join(exc.messages)
        filas = filtrar_economia(filas_profesional, filtro, busqueda)
        pagina = Paginator(filas, POR_PAGINA).get_page(request.GET.get('page'))
        from .presentacion_circuito import agregar_contexto_fuentes
        agregar_contexto_fuentes(pagina)
        total_actual, total_propuesto = Decimal('0'), Decimal('0')
        for item in pagina:
            if item['etapa'] == 'economia' and etapa == 'economia':
                try:
                    item['propuesta'] = (
                        aprobacion_profesional.get('_planes', {}).get(item['registro'].pk)
                        if aprobacion_profesional
                        else None
                    ) or proponer_economia(contexto, item, request.user)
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
    from .presentacion_circuito import query_paginacion
    from .presentacion_circuito import url_respaldo_linea
    if pagina:
        for item in pagina:
            for linea in item['lineas']:
                linea['url_respaldo_linea'] = url_respaldo_linea(
                    request,
                    item['registro'],
                    linea['relacion_id'],
                )
    return render(request, 'liquidacion/circuito_consolidado.html', {
        'sesion': sesion, 'seleccion_circuito': seleccion, 'produccion_validada': seleccion.produccion,
        'circuito': contexto, 'error': error, 'pagina': pagina, 'firmas': firmas,
        'etapa': etapa, 'mostrar': filtro, 'filtros_economia': FILTROS_ECONOMIA.items(),
        'busqueda': busqueda, 'checklist': checklist, 'profesionales': profesionales,
        'profesional_id': profesional_id, 'resumen_profesional': resumen_profesional,
        'total_actual': total_actual, 'total_propuesto': total_propuesto,
        'aprobacion_profesional': aprobacion_profesional,
        'puede_descargar_excel_profesional': bool(
            profesional_id and sesion.estado in {'FACTURADA', 'PAGADA'}
            and resumen_profesional and not resumen_profesional['pendientes']
        ),
        'puede_confirmar': (request.user.is_superuser or request.user.rol == 'jefe_servicio')
            and sesion.estado in {'ABIERTA', 'REVISION'},
        'filtros_paginacion': query_paginacion(request),
    })
