"""Calendario oficial persistido para la grilla de consultorios."""

import logging
from datetime import date, timedelta

import requests
from django.db.models import Q
from django.utils import timezone

from .models import CalendarioFeriados

logger = logging.getLogger(__name__)
URL_CALENDARIO = 'https://www.argentina.gob.ar/sites/default/files/holidays-{anio}-es.json'
URL_FUENTE = 'https://www.argentina.gob.ar/feriados'


def interpretar_calendario(documento, anio):
    """Rechaza calendarios incompletos y no deduce jurisdicciones desconocidas."""
    if not isinstance(documento, dict) or documento.get('temporalCoverage') != str(anio):
        raise ValueError('El calendario no corresponde al año solicitado')
    entidad = documento.get('mainEntity')
    if not isinstance(entidad, dict):
        raise ValueError('Falta la lista de feriados')
    elementos = entidad.get('itemListElement')
    if not isinstance(elementos, list) or not elementos or entidad.get('numberOfItems') != len(elementos):
        raise ValueError('Lista de feriados incompleta')

    resultado = []
    alcance_incierto = False
    tipos = {
        'inamovible': 'Feriado nacional inamovible',
        'trasladable': 'Feriado nacional trasladable',
        'no_laborable': 'Día no laborable; consultar alcance en la fuente',
        'turistico': 'Día no laborable turístico',
    }
    for entrada in elementos:
        try:
            item = entrada['item']
            nombre = item['name']
            fecha = date.fromisoformat(item['startDate'])
            tipo = item['additionalProperty']['value']
            ubicacion = item['location']['name']
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError('Feriado con formato inválido') from exc
        if not isinstance(nombre, str) or not nombre.strip() or not isinstance(tipo, str) or not isinstance(ubicacion, str):
            raise ValueError('Feriado con datos inválidos')
        if fecha.year != anio:
            if fecha == date(anio + 1, 1, 1):
                continue
            raise ValueError('Feriado fuera del año solicitado')
        if ubicacion != 'Argentina':
            alcance_incierto = True
            continue
        if tipo == 'especial':
            # La fuente no estructura el alcance territorial de estos eventos.
            if nombre == 'Visita de Su Santidad el Papa León XIV feriado en Córdoba y Ciudad Autónoma de Buenos Aires':
                etiqueta = 'Feriado local CABA'
            elif nombre == 'Visita de Su Santidad el Papa León XIV feriado en Provincia de Buenos Aires':
                continue
            else:
                alcance_incierto = True
                continue
        elif tipo in tipos:
            etiqueta = tipos[tipo]
        else:
            raise ValueError('Tipo de feriado desconocido')
        resultado.append({
            'fecha': fecha.isoformat(), 'nombre': nombre, 'tipo': etiqueta,
            'no_laborable': tipo in ('no_laborable', 'turistico'),
        })
    if not resultado:
        raise ValueError('El calendario no contiene feriados verificables')
    return resultado, alcance_incierto


def obtener_calendario(anio):
    """Actualiza como máximo diariamente; conserva el último resultado válido."""
    calendario, _ = CalendarioFeriados.objects.get_or_create(anio=anio)
    ahora = timezone.now()
    reclamar = CalendarioFeriados.objects.filter(pk=calendario.pk).filter(
        Q(proximo_intento__isnull=True) | Q(proximo_intento__lte=ahora)
    ).update(proximo_intento=ahora + timedelta(days=1))
    if reclamar:
        try:
            respuesta = requests.get(URL_CALENDARIO.format(anio=anio), timeout=(2, 3))
            respuesta.raise_for_status()
            datos, alcance_incierto = interpretar_calendario(respuesta.json(), anio)
        except (requests.RequestException, ValueError) as exc:
            logger.warning('No se pudo actualizar el calendario oficial %s: %s', anio, exc)
            CalendarioFeriados.objects.filter(pk=calendario.pk).update(
                advertencia='No se pudo actualizar la fuente oficial; se conserva el último calendario válido.'
            )
        else:
            CalendarioFeriados.objects.filter(pk=calendario.pk).update(
                datos=datos, actualizado=ahora,
                advertencia='Hay eventos de alcance no verificable que no se muestran.' if alcance_incierto else '',
            )
    calendario.refresh_from_db()
    return calendario


def feriados_en_periodo(fecha_inicio, fecha_fin_exclusiva):
    """Devuelve los feriados y calendarios de un intervalo [inicio, fin)."""
    ultimo_dia = fecha_fin_exclusiva - timedelta(days=1)
    calendarios = [
        obtener_calendario(anio)
        for anio in range(fecha_inicio.year, ultimo_dia.year + 1)
    ]
    desde, hasta = fecha_inicio.isoformat(), fecha_fin_exclusiva.isoformat()
    feriados = [
        feriado
        for calendario in calendarios
        for feriado in calendario.datos or []
        if desde <= feriado['fecha'] < hasta
    ]
    return feriados, calendarios
