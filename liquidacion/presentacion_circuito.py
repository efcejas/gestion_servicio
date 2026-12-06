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
    if mostrar not in {'pendientes', 'confirmadas', 'todas'}:
        mostrar = 'pendientes'
    return (reverse('liquidacion:respaldo_fuentes_preview', args=[registro.sesion_contable_id])
            + '?' + urlencode({'etapa': 'economia', 'mostrar': mostrar, 'page': pagina})
            + '#registro-' + str(registro.pk))
