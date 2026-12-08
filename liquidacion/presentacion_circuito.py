"""Contexto visual de fuentes; no modifica respaldos, firmas ni cálculos."""
from eges_import.models import EgesRow, NettermFila
from eges_import.services_evidencia_presentacion import detalle_eges, detalle_netterm


def agregar_contexto_fuentes(filas):
    evidencias = [e for item in filas for linea in item['lineas'] for e in linea.get('evidencia', [])]
    ids_eges = {e['fila_id'] for e in evidencias if e['origen'] == 'EGES'}
    ids_netterm = {e['fila_id'] for e in evidencias if e['origen'] == 'NETTERM'}
    eges = {fila['id']: {**detalle_eges(fila), 'obra_social': fila['obra_social']}
            for fila in EgesRow.objects.filter(pk__in=ids_eges).values(
                'id', 'fecha_turno', 'hora_turno', 'medico_informante',
                'tipo_atencion', 'servicio', 'estado_turno', 'obra_social')}
    netterm = {}
    for fila in NettermFila.all_objects.filter(pk__in=ids_netterm).values(
            'id', 'normalizados_json', 'fecha_pedido', 'fecha_realizacion', 'fecha_informe', 'estado_informe'):
        datos = {**fila['normalizados_json'],
                 **{campo: fila[campo] for campo in ('fecha_pedido', 'fecha_realizacion', 'fecha_informe')},
                 'estado_informe': fila['estado_informe']}
        netterm[fila['id']] = {**detalle_netterm(datos), 'pedido': datos.get('pedido', '')}
    for item in filas:
        item['contexto_fuentes'] = []
        vistos = set()
        for linea in item['lineas']:
            for evidencia in linea.get('evidencia', []):
                clave = (evidencia['origen'], evidencia['fila_id'])
                if clave in vistos:
                    continue
                vistos.add(clave)
                detalle = (eges if clave[0] == 'EGES' else netterm).get(clave[1])
                if detalle:
                    item['contexto_fuentes'].append({**detalle, 'fila_id': clave[1]})


def retorno_economia(request, registro):
    """Destino interno fijo: conserva sólo página y filtro, nunca URLs externas."""
    from urllib.parse import urlencode
    from django.urls import reverse
    pagina = request.GET.get('pagina', '1')
    if not pagina.isdigit() or not 0 < len(pagina) < 8 or int(pagina) < 1:
        pagina = '1'
    mostrar = request.GET.get('mostrar', 'pendientes')
    if mostrar not in FILTROS_ECONOMIA:
        mostrar = 'pendientes'
    return (reverse('liquidacion:respaldo_fuentes_preview', args=[registro.sesion_contable_id])
            + '?' + urlencode({'etapa': 'economia', 'mostrar': mostrar, 'page': pagina})
            + ('&q=' + urlencode({'q': request.GET.get('q', '')[:150]})[2:] if request.GET.get('q') else '')
            + ('&profesional=' + request.GET['profesional'] if request.GET.get('profesional', '').isdigit() and len(request.GET['profesional']) <= 12 else '')
            + '#registro-' + str(registro.pk))


def retorno_respaldo(request, registro):
    """Vuelta interna al respaldo, conservando selección, filtros y página."""
    from django.urls import reverse
    parametros = {}
    pagina = request.GET.get('page', '1')
    if pagina.isdigit() and int(pagina) > 0 and len(pagina) < 8:
        parametros['page'] = pagina
    for clave in ('confirmacion', 'estado_respaldo', 'profesional', 'produccion_validada', 'q'):
        valor = request.GET.get(clave, '')
        if valor:
            parametros[clave] = valor[:150] if clave == 'q' else valor
    if not parametros.get('produccion_validada', '').isdigit():
        parametros.pop('produccion_validada', None)
    if request.GET.get('confirmacion') not in {'pendientes', 'confirmadas', 'todas'}:
        parametros.pop('confirmacion', None)
    if request.GET.get('estado_respaldo') not in {'OK_RESPALDO', 'PARCIAL', 'REVISAR', 'SIN_RESPALDO'}:
        parametros.pop('estado_respaldo', None)
    if not parametros.get('profesional', '').isdigit():
        parametros.pop('profesional', None)
    query = request.GET.copy()
    query.clear()
    for clave, valor in parametros.items():
        query[clave] = valor
    for clave in ('lotes_eges', 'lotes_netterm'):
        ids = [valor for valor in request.GET.getlist(clave) if valor.isdigit() and len(valor) <= 12]
        if ids:
            query.setlist(clave, ids)
    return (reverse('liquidacion:respaldo_fuentes_preview', args=[registro.sesion_contable_id])
            + '?' + query.urlencode() + '#registro-' + str(registro.pk))


def url_revision_respaldo(registro, parametros):
    from django.urls import reverse
    return (
        reverse('liquidacion:respaldo_fuentes_revisar', args=[registro.sesion_contable_id, registro.pk])
        + '?' + parametros
    )


def url_respaldo_linea(request, registro, relacion_id):
    from urllib.parse import urlencode
    from django.urls import reverse
    parametros = {
        'profesional': str(registro.medico_id),
        'linea': str(relacion_id),
        'desde': 'economia',
        'retorno_mostrar': request.GET.get('mostrar', 'pendientes')[:30],
        'retorno_q': request.GET.get('q', '')[:150],
        'retorno_page': request.GET.get('page', '1')[:8],
        'retorno_profesional': request.GET.get('profesional', '')[:12],
    }
    return (
        reverse('liquidacion:respaldo_fuentes_preview', args=[registro.sesion_contable_id])
        + '?' + urlencode({clave: valor for clave, valor in parametros.items() if valor})
        + '#linea-' + str(relacion_id)
    )


def retorno_desde_respaldo(request, registro):
    from urllib.parse import urlencode
    from django.urls import reverse
    mostrar = request.GET.get('retorno_mostrar', 'pendientes')
    if mostrar not in FILTROS_ECONOMIA:
        mostrar = 'pendientes'
    pagina = request.GET.get('retorno_page', '1')
    if not pagina.isdigit() or int(pagina) < 1:
        pagina = '1'
    parametros = {'etapa': 'economia', 'mostrar': mostrar, 'page': pagina}
    q = request.GET.get('retorno_q', '')[:150]
    profesional = request.GET.get('retorno_profesional', '')
    if q:
        parametros['q'] = q
    if profesional.isdigit():
        parametros['profesional'] = profesional
    return (
        reverse('liquidacion:respaldo_fuentes_preview', args=[registro.sesion_contable_id])
        + '?' + urlencode(parametros)
        + '#registro-' + str(registro.pk)
    )


def query_paginacion(request, **cambios):
    query = request.GET.copy()
    for clave, valor in cambios.items():
        if valor in (None, ''):
            query.pop(clave, None)
        else:
            query[clave] = str(valor)
    query.pop('page', None)
    return query.urlencode()


FILTROS_ECONOMIA = {
    'pendientes': 'Todas las pendientes económicas',
    'economia': 'Respaldo confirmado · por revisar importe',
    'respaldo_confirmado': 'Con respaldo confirmado (cualquier estado económico)',
    'respaldo': 'Con diferencias de respaldo',
    'confirmar_respaldo': 'Respaldo encontrado · falta confirmar',
    'revisar': 'Revisión individual',
    'confirmadas': 'Importes confirmados',
    'todas': 'Todos los registros',
}


def filtrar_economia(filas, mostrar, busqueda):
    import unicodedata
    def normalizar(valor):
        return ''.join(c for c in unicodedata.normalize('NFD', str(valor).casefold())
                       if not unicodedata.combining(c))
    palabras = normalizar(busqueda).split()
    resultado = []
    for item in filas:
        etapa = item['etapa']
        respaldo_confirmado = bool(item['lineas']) and all(
            linea.get('validacion_persistida') for linea in item['lineas'])
        coincide = (mostrar == 'todas' or
                    (mostrar == 'pendientes' and etapa != 'confirmada') or
                    (mostrar == 'confirmadas' and etapa == 'confirmada') or
                    (mostrar == 'respaldo_confirmado' and respaldo_confirmado) or
                    (mostrar in {'economia', 'respaldo', 'confirmar_respaldo', 'revisar'} and etapa == mostrar))
        registro = item['registro']
        texto = normalizar(' '.join((str(registro.pk), registro.dni_paciente,
            registro.apellido_paciente, registro.nombre_paciente, registro.medico.get_full_name(),
            ' '.join(str(linea['practica']) for linea in item['lineas']))))
        if coincide and all(palabra in texto for palabra in palabras):
            resultado.append(item)
    return resultado
