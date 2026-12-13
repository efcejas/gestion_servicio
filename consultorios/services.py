# -*- coding: utf-8 -*-
"""
Services para el módulo consultorios.

Contiene lógica de negocio desacoplada de las vistas.
Patrón: sin `request`, retorna dict {'exito': bool, ...} o lanza excepción.

Estado actual:
  - sugerir_cobertura(): motor de propuesta de coberturas para ausencias
  - TODO Fase 2: mover ConflictDetector desde utils.py a este módulo
"""

import hashlib

from django.contrib.auth import get_user_model
from datetime import date, datetime, timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone
from django.urls import reverse
from control_guardias.models import AsignacionGuardia, AusenciaResidente, RotacionExterna
from equipos.models import AreaServicio

from consultorios.models import (
    AsignacionEquipoConsultorio,
    AusenciaCobertura,
    BloqueHorario,
    Consultorio,
    EstadoAusenciaCobertura,
    EstadoBloque,
    ExcepcionBloque,
    FrecuenciaBloque,
)

User = get_user_model()


TIPOS_TITULAR_BLANDO = {'R1', 'R2', 'R3', 'R4'}
PALETA_PROFESIONALES = [
    ('#1d4ed8', '#1e3a8a'),
    ('#be123c', '#881337'),
    ('#047857', '#064e3b'),
    ('#7c3aed', '#5b21b6'),
    ('#c2410c', '#9a3412'),
    ('#0e7490', '#164e63'),
    ('#a21caf', '#701a75'),
    ('#4d7c0f', '#365314'),
    ('#b91c1c', '#7f1d1d'),
    ('#0f766e', '#134e4a'),
    ('#4338ca', '#312e81'),
    ('#be185d', '#831843'),
    ('#b45309', '#78350f'),
    ('#0369a1', '#0c4a6e'),
    ('#6d28d9', '#4c1d95'),
    ('#15803d', '#14532d'),
    ('#c026d3', '#86198f'),
    ('#9f1239', '#881337'),
    ('#0f5f6d', '#134e4a'),
    ('#854d0e', '#713f12'),
    ('#1e40af', '#172554'),
    ('#5b21b6', '#3b0764'),
    ('#166534', '#052e16'),
    ('#9a3412', '#431407'),
    ('#155e75', '#083344'),
    ('#86198f', '#581c87'),
    ('#991b1b', '#450a0a'),
    ('#365314', '#1a2e05'),
    ('#3730a3', '#1e1b4b'),
    ('#831843', '#500724'),
    ('#065f46', '#022c22'),
    ('#92400e', '#451a03'),
]


def bloque_es_blando(bloque: BloqueHorario) -> bool:
    return bloque.tipo_titular in TIPOS_TITULAR_BLANDO


def _franjas_libres(inicio, fin, bloques):
    cursor = inicio
    libres = []
    for bloque in sorted(bloques, key=lambda item: item.hora_inicio):
        if bloque.hora_fin <= cursor or bloque.hora_inicio >= fin:
            continue
        if bloque.hora_inicio > cursor:
            libres.append((cursor, min(bloque.hora_inicio, fin)))
        cursor = max(cursor, bloque.hora_fin)
        if cursor >= fin:
            break
    if cursor < fin:
        libres.append((cursor, fin))
    return [{'inicio': desde.strftime('%H:%M'), 'fin': hasta.strftime('%H:%M')} for desde, hasta in libres]


def buscar_disponibilidad_bloque(*, dia_semana, hora_inicio, hora_fin,
                                 fecha_inicio_vigencia, fecha_fin_vigencia,
                                 frecuencia, fecha_referencia_recurrencia):
    """Evalúa ocurrencias y equipamiento registrado, sin reservar recursos."""
    dias_maximos = 365 * 5 if fecha_fin_vigencia else 83
    margen = min(dias_maximos, (date.max - fecha_inicio_vigencia).days)
    limite = fecha_inicio_vigencia + timedelta(days=margen)
    hasta = min(fecha_fin_vigencia, limite) if fecha_fin_vigencia else limite
    truncado = not fecha_fin_vigencia or fecha_fin_vigencia > hasta
    dias_primera = (dia_semana - fecha_inicio_vigencia.weekday()) % 7
    fechas = []
    if dias_primera <= (hasta - fecha_inicio_vigencia).days:
        fecha = fecha_inicio_vigencia + timedelta(days=dias_primera)
        while fecha <= hasta:
            if frecuencia != FrecuenciaBloque.QUINCENAL or (
                fecha - fecha_referencia_recurrencia
            ).days % 14 == 0:
                fechas.append(fecha)
            if (hasta - fecha).days < 7:
                break
            fecha += timedelta(days=7)

    consultorios = list(Consultorio.objects.activos().order_by('nombre'))
    asignaciones = list(
        AsignacionEquipoConsultorio.objects.select_related('equipo')
        .filter(fecha_inicio__lte=hasta)
        .filter(Q(es_permanente=True) | Q(fecha_fin__isnull=True) | Q(fecha_fin__gte=fecha_inicio_vigencia))
    )
    bloques = list(
        BloqueHorario.objects.activos()
        .filter(dia_semana=dia_semana, hora_inicio__lt=hora_fin, hora_fin__gt=hora_inicio,
                fecha_inicio_vigencia__lte=hasta)
        .filter(Q(fecha_fin_vigencia__isnull=True) | Q(fecha_fin_vigencia__gte=fecha_inicio_vigencia))
        .select_related('profesional_interno', 'profesional_externo', 'profesional_asignado_temporal')
    )

    resultados = []
    for consultorio in consultorios:
        dias = []
        todos_bloqueos = {}
        equipo_en_todas = bool(fechas)
        for fecha in fechas:
            vigentes = [
                asignacion for asignacion in asignaciones
                if asignacion.fecha_inicio <= fecha and (
                    asignacion.es_permanente or not asignacion.fecha_fin or fecha <= asignacion.fecha_fin
                )
            ]
            asignados = [a for a in vigentes if a.consultorio_id == consultorio.pk]
            equipos = []
            datos_incompletos = False
            fuera_servicio = False
            for asignacion in asignados:
                equipo = asignacion.equipo
                if equipo.area not in AreaServicio.values or equipo.area == AreaServicio.OTRO or (
                    not asignacion.es_permanente and not asignacion.fecha_fin
                ):
                    datos_incompletos = True
                    continue
                if equipo.area != AreaServicio.ECOGRAFIA:
                    continue
                if any(a.equipo_id == equipo.pk and a.consultorio_id != consultorio.pk for a in vigentes):
                    datos_incompletos = True
                    continue
                if any(
                    bloque.equipo_id == equipo.pk and bloque.consultorio_id != consultorio.pk
                    and bloque.esta_vigente(fecha)
                    for bloque in bloques
                ):
                    datos_incompletos = True
                    continue
                if not equipo.en_servicio:
                    fuera_servicio = True
                    continue
                equipos.append(equipo.nombre)

            conflictos = [
                bloque for bloque in bloques
                if bloque.consultorio_id == consultorio.pk and bloque.esta_vigente(fecha)
            ]
            motivos = [
                f'Solapamiento: bloque #{bloque.pk}, {bloque.nombre_profesional()}, '
                f'{bloque.hora_inicio:%H:%M}–{bloque.hora_fin:%H:%M}.'
                for bloque in conflictos
            ]
            if not equipos:
                equipo_en_todas = False
                if datos_incompletos:
                    motivos.append('Sin datos confiables del equipo o asignaciones contradictorias.')
                elif fuera_servicio:
                    motivos.append('Ecógrafo fuera de servicio.')
                else:
                    motivos.append('Sin ecógrafo compatible asignado para esta fecha.')
            libres = _franjas_libres(hora_inicio, hora_fin, conflictos) if equipos else []
            estado = (
                'bloqueado' if not libres else
                'libre' if not conflictos else 'parcial'
            )
            dias.append({
                'fecha': fecha.isoformat(), 'estado': estado, 'franjas': libres,
                'motivos': motivos, 'equipos': sorted(set(equipos)),
            })
            todos_bloqueos.update({bloque.pk: bloque for bloque in conflictos})

        comunes = _franjas_libres(hora_inicio, hora_fin, todos_bloqueos.values()) if equipo_en_todas else []
        estado = (
            'bloqueado' if not comunes else
            'libre' if not todos_bloqueos else 'parcial'
        )
        resultados.append({
            'id': consultorio.pk, 'nombre': consultorio.nombre, 'estado': estado,
            'franjas': comunes, 'dias': dias,
        })

    return {
        'desde': fecha_inicio_vigencia.isoformat(), 'hasta': hasta.isoformat(),
        'truncado': truncado, 'fechas': [fecha.isoformat() for fecha in fechas],
        'consultorios': resultados,
    }


def color_profesional_bloque(bloque: BloqueHorario):
    if bloque.profesional_interno_id:
        clave = f'usuario:{bloque.profesional_interno_id}'
    elif bloque.profesional_externo_id:
        clave = f'externo:{bloque.profesional_externo_id}'
    elif bloque.profesional_asignado_temporal_id:
        clave = f'usuario:{bloque.profesional_asignado_temporal_id}'
    else:
        clave = f'bloque:{bloque.pk}'
    digest = hashlib.sha256(clave.encode('utf-8')).hexdigest()
    return PALETA_PROFESIONALES[int(digest[:8], 16) % len(PALETA_PROFESIONALES)]


def obtener_disponibilidad_en_vivo(fecha_hora=None) -> dict:
    """Resume el estado operativo actual de cada consultorio activo."""
    ahora = timezone.localtime(fecha_hora) if fecha_hora else timezone.localtime()
    fecha = ahora.date()
    hora = ahora.time().replace(second=0, microsecond=0)
    dia_semana = ahora.weekday()

    consultorios = list(
        Consultorio.objects.activos()
        .prefetch_related('asignaciones_equipos__equipo')
        .order_by('nombre')
    )
    bloques = list(
        BloqueHorario.objects.vigentes(fecha)
        .filter(dia_semana=dia_semana)
        .select_related(
            'consultorio',
            'profesional_interno',
            'profesional_externo',
            'profesional_asignado_temporal',
            'equipo',
        )
        .order_by('hora_inicio')
    )
    bloques = [bloque for bloque in bloques if bloque.esta_vigente(fecha)]
    bloques_por_consultorio = {}
    for bloque in bloques:
        bloques_por_consultorio.setdefault(bloque.consultorio_id, []).append(bloque)

    resultados = []
    proximo_cambio = None
    for consultorio in consultorios:
        bloques_dia = bloques_por_consultorio.get(consultorio.pk, [])
        ocupando = [
            bloque
            for bloque in bloques_dia
            if bloque.hora_inicio <= hora < bloque.hora_fin
        ]
        proximos = [bloque for bloque in bloques_dia if bloque.hora_inicio > hora]
        asignaciones = list(consultorio.asignaciones_equipos.all())
        equipos = [
            asignacion.equipo
            for asignacion in asignaciones
            if asignacion.es_permanente
            or (
                asignacion.fecha_inicio
                and asignacion.fecha_inicio <= fecha
                and asignacion.fecha_fin
                and fecha <= asignacion.fecha_fin
            )
        ]
        equipos_operativos = [equipo for equipo in equipos if equipo.en_servicio]

        if ocupando:
            estado = 'OCUPADO'
        elif not equipos:
            estado = 'SIN_EQUIPO'
        elif not equipos_operativos:
            estado = 'MANTENIMIENTO'
        else:
            estado = 'LIBRE'

        bloques_duros = [bloque for bloque in ocupando if not bloque_es_blando(bloque)]
        bloques_blandos = [bloque for bloque in ocupando if bloque_es_blando(bloque)]
        horarios_fin = [bloque.hora_fin for bloque in ocupando]
        proximo_bloque = proximos[0] if proximos else None
        if horarios_fin:
            cambio = min(horarios_fin)
            descripcion_cambio = 'puede liberar'
        elif proximo_bloque:
            cambio = proximo_bloque.hora_inicio
            descripcion_cambio = 'próximo turno'
        else:
            cambio = None
            descripcion_cambio = 'sin cambios previstos'

        if cambio:
            fecha_cambio = datetime.combine(fecha, cambio, tzinfo=ahora.tzinfo)
            candidato = {
                'fecha_hora': fecha_cambio,
                'consultorio': consultorio,
                'descripcion': descripcion_cambio,
            }
            if not proximo_cambio or fecha_cambio < proximo_cambio['fecha_hora']:
                proximo_cambio = candidato

        resultados.append({
            'consultorio': consultorio,
            'estado': estado,
            'ocupando': ocupando,
            'bloques_duros': bloques_duros,
            'bloques_blandos': bloques_blandos,
            'proximo_bloque': proximo_bloque,
            'equipos_operativos': equipos_operativos,
            'hora_cambio': cambio,
            'descripcion_cambio': descripcion_cambio,
        })

    return {
        'fecha_hora': ahora,
        'consultorios': resultados,
        'ocupados': sum(item['estado'] == 'OCUPADO' for item in resultados),
        'libres': sum(item['estado'] == 'LIBRE' for item in resultados),
        'sin_disponibilidad': sum(
            item['estado'] in {'SIN_EQUIPO', 'MANTENIMIENTO'} for item in resultados
        ),
        'proximo_cambio': proximo_cambio,
    }


def ocurrencia_gestionable(bloque, fecha):
    return (
        bloque.dia_semana == fecha.weekday()
        and bloque.esta_vigente(fecha)
        and not ExcepcionBloque.objects.filter(bloque=bloque, fecha=fecha).exists()
    )


def estados_ausencias_en_periodo(inicio, fin, consultorio=None):
    """Estado visual por ocurrencia, sin exponer motivo ni comentarios de licencia."""
    ausencias = AusenciaCobertura.objects.filter(
        fecha_ausencia__range=(inicio, fin),
        estado__in=(
            EstadoAusenciaCobertura.REPORTADA,
            EstadoAusenciaCobertura.PROPUESTA,
            EstadoAusenciaCobertura.CONFIRMADA,
        ),
    ).select_related('bloque', 'residente_asignado')
    if consultorio is not None:
        ausencias = ausencias.filter(bloque__consultorio=consultorio)
    estados = {}
    for ausencia in ausencias:
        cubre = ausencia.residente_asignado if ausencia.estado == EstadoAusenciaCobertura.CONFIRMADA else None
        if cubre:
            etiqueta = 'Cobertura confirmada'
        elif ausencia.bloque.permite_cobertura_residente:
            etiqueta = 'Ausente · necesita cobertura'
        else:
            etiqueta = 'Ausente · revisar agenda y sala'
        estados[(ausencia.bloque_id, ausencia.fecha_ausencia)] = {
            'etiqueta': etiqueta,
            'cubridor': (cubre.get_full_name() or cubre.username) if cubre else '',
            'url': reverse('consultorios:resolver_ausencia', args=[ausencia.pk]),
        }
    return estados


def eventos_agenda_consultorio(consultorio, fecha_inicio, fecha_fin, profesional_filtro=''):
    """Construye eventos FullCalendar para una ventana de fechas inclusiva."""
    if fecha_fin < fecha_inicio:
        return []
    if (fecha_fin - fecha_inicio).days > 120:
        fecha_fin = fecha_inicio + timedelta(days=120)

    bloques = (
        BloqueHorario.objects.activos()
        .filter(fecha_inicio_vigencia__lte=fecha_fin)
        .filter(Q(fecha_fin_vigencia__isnull=True) | Q(fecha_fin_vigencia__gte=fecha_inicio))
        .filter(consultorio=consultorio)
        .select_related(
            'profesional_interno',
            'profesional_externo',
            'profesional_asignado_temporal',
        )
        .order_by('dia_semana', 'hora_inicio')
    )

    if profesional_filtro.startswith('usuario:'):
        try:
            usuario_id = int(profesional_filtro.split(':', 1)[1])
        except (TypeError, ValueError):
            return []
        bloques = bloques.filter(
            Q(profesional_interno_id=usuario_id)
            | Q(profesional_asignado_temporal_id=usuario_id)
        )
    elif profesional_filtro.startswith('externo:'):
        try:
            externo_id = int(profesional_filtro.split(':', 1)[1])
        except (TypeError, ValueError):
            return []
        bloques = bloques.filter(profesional_externo_id=externo_id)
    elif profesional_filtro:
        return []

    excepciones = set(
        ExcepcionBloque.objects.filter(
            bloque__consultorio=consultorio, fecha__range=(fecha_inicio, fecha_fin)
        ).values_list('bloque_id', 'fecha')
    )
    ausencias = estados_ausencias_en_periodo(fecha_inicio, fecha_fin, consultorio)
    eventos = []
    fecha = fecha_inicio
    while fecha <= fecha_fin:
        for bloque in bloques:
            if bloque.dia_semana != fecha.weekday() or not bloque.esta_vigente(fecha):
                continue
            es_blando = bloque_es_blando(bloque)
            color, borde = color_profesional_bloque(bloque)
            cancelado = (bloque.pk, fecha) in excepciones
            ausencia = None if cancelado else ausencias.get((bloque.pk, fecha))
            nombre = bloque.nombre_profesional()
            etiqueta = 'Cancelado' if cancelado else ausencia['etiqueta'] if ausencia else ''
            if cancelado:
                color, borde = '#6b7280', '#374151'
            elif ausencia:
                color, borde = ('#047857', '#065f46') if ausencia['cubridor'] else ('#92400e', '#78350f')
                nombre = ausencia['cubridor'] or nombre
            eventos.append({
                'id': str(bloque.pk),
                'title': f'{etiqueta} · {nombre}' if etiqueta else nombre,
                'start': f'{fecha.isoformat()}T{bloque.hora_inicio.isoformat(timespec="minutes")}:00',
                'end': f'{fecha.isoformat()}T{bloque.hora_fin.isoformat(timespec="minutes")}:00',
                'backgroundColor': color,
                'borderColor': borde,
                'classNames': ['agenda-bloque-blanda' if es_blando else 'agenda-bloque-dura'],
                'extendedProps': {
                    'color': color,
                    'borde': borde,
                    'bloqueId': bloque.pk,
                    'cancelado': cancelado,
                    'profesional': nombre,
                    'estadoAgenda': etiqueta,
                    'ausenciaUrl': ausencia['url'] if ausencia else '',
                    'actividad': bloque.get_tipo_actividad_display(),
                    'tipo': 'Blanda' if es_blando else 'Dura',
                    'frecuencia': (
                        'Cada 15 días'
                        if bloque.frecuencia == FrecuenciaBloque.QUINCENAL
                        else 'Semanal'
                    ),
                    'horario': (
                        f'{bloque.hora_inicio.strftime("%H:%M")}–'
                        f'{bloque.hora_fin.strftime("%H:%M")}'
                    ),
                },
            })
        fecha += timedelta(days=1)
    return eventos


# ---------------------------------------------------------------------------
# Excepciones del módulo
# ---------------------------------------------------------------------------

class ConsultoriosError(Exception):
    """Base para errores de dominio del módulo consultorios."""


class BloqueNoCubreError(ConsultoriosError):
    """El bloque no admite cobertura por residentes."""


class SinResidentesDisponiblesError(ConsultoriosError):
    """No hay residentes disponibles para cubrir el bloque."""


# ---------------------------------------------------------------------------
# Motor de cobertura
# ---------------------------------------------------------------------------

def sugerir_cobertura(bloque: BloqueHorario, fecha=None, *, limite=3) -> dict:
    """
    Propone candidatos para cubrir un bloque ante ausencia del profesional asignado.

    Lógica de equidad:
      1. Solo residentes con rol `medico_residente` activos.
      2. Si el bloque tiene `competencia_requerida`, filtra por `cargo` o `especialidad`.
         (Fase 2: usar modelo Competencia cuando exista.)
      3. Ordena por cantidad de coberturas previas en el mismo día de semana → menor primero.
         usando el historial confirmado de AusenciaCobertura.
      4. Devuelve el conjunto elegible, limitado a 3 si no se indica otro límite.

    Args:
        bloque: BloqueHorario con permite_cobertura_residente=True.
        fecha: date de la ausencia (opcional, usada para detectar conflictos).

    Returns:
        {
            'exito': True,
            'candidatos': [
                {
                    'usuario': <User>,
                    'nombre': str,
                    'anio_residencia': int,
                    'coberturas_previas_dia': int,
                    'justificacion': str,
                }
            ],
            'bloque': bloque,
            'fecha': fecha,
            'advertencias': [str],
        }

    Raises:
        BloqueNoCubreError: Si el bloque no admite cobertura.
        SinResidentesDisponiblesError: Si no hay residentes disponibles.
    """
    if not bloque.permite_cobertura_residente:
        raise BloqueNoCubreError(
            f"El bloque '{bloque}' no tiene habilitada la cobertura por residentes."
        )

    if bloque.estado != EstadoBloque.ACTIVO:
        raise BloqueNoCubreError(
            f"El bloque '{bloque}' no está activo (estado: {bloque.get_estado_display()})."
        )

    advertencias = []
    fecha_evaluacion = fecha or timezone.now().date()

    # 1. Pool base: residentes activos
    residentes_qs = User.objects.filter(
        is_active=True,
        rol='medico_residente',
        estado_residencia='ACTIVO',
    )

    competencia = (bloque.competencia_requerida or '').strip()
    if competencia:
        filtro = Q(cargo__icontains=competencia)
        if hasattr(User, 'especialidad'):
            filtro |= Q(especialidad__icontains=competencia)
        residentes_qs = residentes_qs.filter(filtro)

    if bloque.tipo_titular in TIPOS_TITULAR_BLANDO:
        residentes_qs = residentes_qs.filter(anio_residencia__in=(bloque.tipo_titular, bloque.tipo_titular[1:]))

    dia_semana = bloque.dia_semana
    fecha_ref = fecha_evaluacion
    no_disponibles = {bloque.profesional_interno_id, bloque.profesional_asignado_temporal_id} - {None}
    no_disponibles.update(AusenciaResidente.objects.filter(
        fecha_inicio__lte=fecha_ref, fecha_fin__gte=fecha_ref,
    ).values_list('residente_id', flat=True))
    no_disponibles.update(RotacionExterna.objects.filter(
        activo=True, fecha_inicio__lte=fecha_ref, fecha_fin__gte=fecha_ref,
    ).values_list('residente_id', flat=True))
    no_disponibles.update(AusenciaCobertura.objects.filter(
        fecha_ausencia=fecha_ref,
        estado__in=(EstadoAusenciaCobertura.REPORTADA, EstadoAusenciaCobertura.PROPUESTA,
                    EstadoAusenciaCobertura.CONFIRMADA),
        profesional_ausente_interno_id__isnull=False,
    ).values_list('profesional_ausente_interno_id', flat=True))
    no_disponibles.update(AusenciaCobertura.objects.filter(
        estado=EstadoAusenciaCobertura.CONFIRMADA,
        fecha_ausencia=fecha_ref,
        bloque__hora_inicio__lt=bloque.hora_fin, bloque__hora_fin__gt=bloque.hora_inicio,
        residente_asignado_id__isnull=False,
    ).values_list('residente_asignado_id', flat=True))

    dia_previo = fecha_ref - timedelta(days=1)
    guardias = AsignacionGuardia.objects.filter(
        fecha__in=(dia_previo, fecha_ref), estado__in=('PUBLICADA', 'CUMPLIDA'),
    ).select_related('tipo_guardia')
    inicio_bloque = datetime.combine(fecha_ref, bloque.hora_inicio)
    fin_bloque = datetime.combine(fecha_ref, bloque.hora_fin)
    for guardia in guardias:
        inicio_guardia = datetime.combine(guardia.fecha, guardia.tipo_guardia.hora_inicio)
        fin_guardia = datetime.combine(guardia.fecha, guardia.tipo_guardia.hora_fin)
        if fin_guardia <= inicio_guardia:
            fin_guardia += timedelta(days=1)
        if inicio_guardia < fin_bloque and fin_guardia > inicio_bloque:
            no_disponibles.add(guardia.residente_id)

    bloques_ese_dia = BloqueHorario.objects.activos().filter(
        dia_semana=dia_semana, hora_inicio__lt=bloque.hora_fin, hora_fin__gt=bloque.hora_inicio,
    ).filter(Q(profesional_interno_id__isnull=False) | Q(profesional_asignado_temporal_id__isnull=False)
    ).exclude(pk=bloque.pk)
    cancelados = set(ExcepcionBloque.objects.filter(fecha=fecha_ref).values_list('bloque_id', flat=True))
    for otro in bloques_ese_dia:
        if otro.pk not in cancelados and otro.esta_vigente(fecha_ref):
            no_disponibles.update(
                {otro.profesional_interno_id, otro.profesional_asignado_temporal_id} - {None}
            )

    disponibles = residentes_qs.exclude(pk__in=no_disponibles)
    if not disponibles.exists():
        raise SinResidentesDisponiblesError(
            'No hay residentes elegibles y disponibles para esta fecha y horario. No se asignó cobertura.'
        )

    # 4. Ordenar por equidad: menor cantidad de coberturas confirmadas primero.
    coberturas_previas = {
        row['residente_asignado_id']: row['total']
        for row in AusenciaCobertura.objects.filter(
            estado=EstadoAusenciaCobertura.CONFIRMADA,
            residente_asignado__isnull=False,
            bloque__dia_semana=dia_semana,
        ).values('residente_asignado_id').annotate(total=Count('id'))
    }

    def _nivel_residencia(usuario):
        valor = getattr(usuario, 'anio_residencia', 0)
        if valor is None:
            return 0
        if isinstance(valor, int):
            return valor
        try:
            return int(valor)
        except (TypeError, ValueError):
            digitos = ''.join(ch for ch in str(valor) if ch.isdigit())
            return int(digitos) if digitos else 0

    disponibles = sorted(
        list(disponibles),
        key=lambda r: (
            coberturas_previas.get(r.pk, 0),
            -_nivel_residencia(r),
            r.last_name or '',
            r.first_name or '',
        ),
    )

    candidatos = []
    for residente in disponibles[:limite]:
        anio = _nivel_residencia(residente)
        nombre = residente.get_full_name() or residente.username
        historial = coberturas_previas.get(residente.pk, 0)
        candidatos.append({
            'usuario': residente,
            'nombre': nombre,
            'anio_residencia': anio,
            'coberturas_previas_dia': historial,
            'justificacion': (
                f"R{anio}" if anio else "Residente"
            ) + " · sin cruces registrados en Consultorios",
        })

    return {
        'exito': True,
        'candidatos': candidatos,
        'bloque': bloque,
        'fecha': fecha_evaluacion,
        'advertencias': advertencias,
    }


def _es_bloque_blando(bloque: BloqueHorario) -> bool:
    return bloque.tipo_titular in {
        'R1',
        'R2',
        'R3',
        'R4',
    }


def evaluar_migracion_agenda(
    consultorio,
    fecha_destino,
    hora_inicio_destino,
    hora_fin_destino,
    excluir_bloque_id=None,
) -> dict:
    """
    Evalúa si una agenda puede migrarse a un destino propuesto.

    Devuelve un semáforo operativo:
      - LIBRE: no hay bloques superpuestos
      - BLANDO: hay bloques de residencia que podrían sacrificarse
      - BLOQUEADO: hay al menos un bloque duro que no conviene tocar
    """
    bloques_conflictivos = list(
        BloqueHorario.objects.vigentes(fecha_destino)
        .filter(
            consultorio=consultorio,
            dia_semana=fecha_destino.weekday(),
            hora_inicio__lt=hora_fin_destino,
            hora_fin__gt=hora_inicio_destino,
        )
        .exclude(pk=excluir_bloque_id)
        .select_related('profesional_interno', 'profesional_externo', 'profesional_asignado_temporal')
        .order_by('hora_inicio')
    )
    bloques_conflictivos = [
        bloque
        for bloque in bloques_conflictivos
        if bloque.esta_vigente(fecha_destino)
    ]

    bloques_blandos = [bloque for bloque in bloques_conflictivos if _es_bloque_blando(bloque)]
    bloques_duros = [bloque for bloque in bloques_conflictivos if bloque not in bloques_blandos]

    if not bloques_conflictivos:
        estado = 'LIBRE'
        mensaje = 'El destino está libre para esa fecha y horario.'
    elif bloques_duros:
        estado = 'BLOQUEADO'
        mensaje = 'El destino tiene bloques duros superpuestos y no conviene migrar ahí.'
    else:
        estado = 'BLANDO'
        mensaje = 'El destino sólo tiene bloques blandos de residentes y podría sacrificarse.'

    return {
        'exito': True,
        'estado': estado,
        'mensaje': mensaje,
        'consultorio': consultorio,
        'fecha_destino': fecha_destino,
        'dia_semana_destino': fecha_destino.weekday(),
        'hora_inicio_destino': hora_inicio_destino,
        'hora_fin_destino': hora_fin_destino,
        'bloques_conflictivos': bloques_conflictivos,
        'bloques_blandos': bloques_blandos,
        'bloques_duros': bloques_duros,
        'puede_migrar': estado in {'LIBRE', 'BLANDO'},
    }


def sugerir_destinos_migracion(
    fecha_destino,
    hora_inicio_destino,
    hora_fin_destino,
    excluir_bloque_id=None,
) -> list:
    """Rankea destinos de migración por prioridad operativa (LIBRE > BLANDO > BLOQUEADO)."""
    from consultorios.models import Consultorio

    prioridades = {
        'LIBRE': 0,
        'BLANDO': 1,
        'BLOQUEADO': 2,
    }

    resultados = []
    for consultorio in Consultorio.objects.activos().order_by('nombre'):
        evaluacion = evaluar_migracion_agenda(
            consultorio=consultorio,
            fecha_destino=fecha_destino,
            hora_inicio_destino=hora_inicio_destino,
            hora_fin_destino=hora_fin_destino,
            excluir_bloque_id=excluir_bloque_id,
        )
        resultados.append(evaluacion)

    resultados.sort(
        key=lambda item: (
            prioridades.get(item['estado'], 99),
            len(item['bloques_duros']),
            len(item['bloques_blandos']),
            item['consultorio'].nombre,
        )
    )
    return resultados


def sugerir_reubicacion_bloques_blandos(
    bloques_blandos,
    fecha_destino,
    excluir_consultorio_id=None,
) -> list:
    """Sugiere reubicación para cada bloque blando afectado por una migración."""
    resultados = []
    for bloque in bloques_blandos:
        sugerencias = sugerir_destinos_migracion(
            fecha_destino=fecha_destino,
            hora_inicio_destino=bloque.hora_inicio,
            hora_fin_destino=bloque.hora_fin,
            excluir_bloque_id=bloque.pk,
        )
        if excluir_consultorio_id is not None:
            sugerencias = [s for s in sugerencias if s['consultorio'].pk != excluir_consultorio_id]

        resultados.append({
            'bloque': bloque,
            'sugerencias': sugerencias[:3],
        })

    return resultados


def aplicar_migracion_agenda(
    bloque_origen: BloqueHorario,
    consultorio_destino,
    fecha_destino,
    hora_inicio_destino,
    hora_fin_destino,
    usuario=None,
) -> dict:
    """Aplica una migración real: crea destino, libera origen y pausa blandos desplazados."""
    evaluacion = evaluar_migracion_agenda(
        consultorio=consultorio_destino,
        fecha_destino=fecha_destino,
        hora_inicio_destino=hora_inicio_destino,
        hora_fin_destino=hora_fin_destino,
        excluir_bloque_id=bloque_origen.pk,
    )

    if evaluacion['estado'] == 'BLOQUEADO':
        raise ConsultoriosError('No se puede aplicar la migración: el destino tiene bloqueos duros.')

    hoy = timezone.now().date()
    es_migracion_futura = fecha_destino > hoy
    asignacion_equipo_valida = False
    if bloque_origen.equipo_id:
        asignacion_equipo_valida = AsignacionEquipoConsultorio.objects.filter(
            consultorio=consultorio_destino,
            equipo=bloque_origen.equipo,
        ).filter(
            Q(es_permanente=True) |
            Q(fecha_inicio__lte=hoy, fecha_fin__gte=hoy)
        ).exists()

    with transaction.atomic():
        blandos_pausados = []
        blandos_diferidos = []
        for bloque_blando in evaluacion['bloques_blandos']:
            fin_blando = fecha_destino - timedelta(days=1)
            if fin_blando < bloque_blando.fecha_inicio_vigencia:
                fin_blando = bloque_blando.fecha_inicio_vigencia

            if es_migracion_futura:
                bloque_blando.fecha_fin_vigencia = fin_blando
                nota = (
                    f"[MIGRACION] Vigencia recortada por migración futura de bloque #{bloque_origen.pk} "
                    f"hacia {consultorio_destino.nombre} ({fecha_destino} {hora_inicio_destino}-{hora_fin_destino})."
                )
                bloque_blando.observaciones = f"{(bloque_blando.observaciones or '').strip()}\n{nota}".strip()
                bloque_blando.save(update_fields=['fecha_fin_vigencia', 'observaciones', 'fecha_modificacion'])
                blandos_diferidos.append(bloque_blando)
                continue

            bloque_blando.estado = EstadoBloque.PAUSADO
            nota = (
                f"[MIGRACION] Pausado por migración de bloque #{bloque_origen.pk} "
                f"hacia {consultorio_destino.nombre} ({fecha_destino} {hora_inicio_destino}-{hora_fin_destino})."
            )
            bloque_blando.observaciones = f"{(bloque_blando.observaciones or '').strip()}\n{nota}".strip()
            bloque_blando.save(update_fields=['estado', 'observaciones', 'fecha_modificacion'])
            blandos_pausados.append(bloque_blando)

        fin_origen = fecha_destino - timedelta(days=1)
        if fin_origen < bloque_origen.fecha_inicio_vigencia:
            fin_origen = bloque_origen.fecha_inicio_vigencia
        bloque_origen.fecha_fin_vigencia = fin_origen
        if es_migracion_futura:
            bloque_origen.estado = EstadoBloque.ACTIVO
            nota_origen = (
                f"[MIGRACION] Vigencia recortada por migración futura al bloque destino pendiente "
                f"({consultorio_destino.nombre} {fecha_destino} {hora_inicio_destino}-{hora_fin_destino})."
            )
        else:
            bloque_origen.estado = EstadoBloque.FINALIZADO
            nota_origen = (
                f"[MIGRACION] Finalizado por migración al bloque destino pendiente "
                f"({consultorio_destino.nombre} {fecha_destino} {hora_inicio_destino}-{hora_fin_destino})."
            )
        bloque_origen.observaciones = f"{(bloque_origen.observaciones or '').strip()}\n{nota_origen}".strip()
        bloque_origen.save(update_fields=['estado', 'fecha_fin_vigencia', 'observaciones', 'fecha_modificacion'])

        nuevo_bloque = BloqueHorario(
            consultorio=consultorio_destino,
            tipo_titular=bloque_origen.tipo_titular,
            profesional_interno=bloque_origen.profesional_interno,
            profesional_externo=bloque_origen.profesional_externo,
            profesional_asignado_temporal=bloque_origen.profesional_asignado_temporal,
            equipo=bloque_origen.equipo if asignacion_equipo_valida else None,
            dia_semana=fecha_destino.weekday(),
            hora_inicio=hora_inicio_destino,
            hora_fin=hora_fin_destino,
            fecha_inicio_vigencia=fecha_destino,
            fecha_fin_vigencia=None,
            tipo_actividad=bloque_origen.tipo_actividad,
            tipo_lista=bloque_origen.tipo_lista,
            permite_cobertura_residente=bloque_origen.permite_cobertura_residente,
            prioridad_cobertura=bloque_origen.prioridad_cobertura,
            competencia_requerida=bloque_origen.competencia_requerida,
            estado=EstadoBloque.ACTIVO,
            frecuencia=bloque_origen.frecuencia,
            fecha_referencia_recurrencia=fecha_destino,
            observaciones=(
                f"{(bloque_origen.observaciones or '').strip()}\n"
                f"[MIGRACION] Creado desde bloque #{bloque_origen.pk}."
            ).strip(),
            creado_por=usuario or bloque_origen.creado_por,
        )
        nuevo_bloque.full_clean()
        nuevo_bloque.save()

        if es_migracion_futura:
            nota_origen = (
                f"[MIGRACION] Vigencia recortada por migración futura al bloque #{nuevo_bloque.pk} "
                f"({consultorio_destino.nombre} {fecha_destino} {hora_inicio_destino}-{hora_fin_destino})."
            )
        else:
            nota_origen = (
                f"[MIGRACION] Finalizado por migración al bloque #{nuevo_bloque.pk} "
                f"({consultorio_destino.nombre} {fecha_destino} {hora_inicio_destino}-{hora_fin_destino})."
            )
        bloque_origen.observaciones = f"{(bloque_origen.observaciones or '').strip()}\n{nota_origen}".strip()
        bloque_origen.save(update_fields=['observaciones', 'fecha_modificacion'])

    return {
        'exito': True,
        'nuevo_bloque': nuevo_bloque,
        'bloque_origen': bloque_origen,
        'blandos_pausados': blandos_pausados,
        'blandos_diferidos': blandos_diferidos,
        'evaluacion': evaluacion,
    }


def reactivar_bloque_blando_migrado(bloque: BloqueHorario) -> dict:
    """Reabre un bloque blando pausado por migración."""
    if not _es_bloque_blando(bloque):
        raise ConsultoriosError('Solo se pueden reabrir bloques blandos de residentes.')

    if bloque.estado != EstadoBloque.PAUSADO:
        raise ConsultoriosError('El bloque seleccionado no está pausado.')

    bloque.estado = EstadoBloque.ACTIVO
    nota = '[MIGRACION] Reabierto manualmente desde la interfaz.'
    bloque.observaciones = f"{(bloque.observaciones or '').strip()}\n{nota}".strip()
    bloque.save(update_fields=['estado', 'observaciones', 'fecha_modificacion'])

    return {
        'exito': True,
        'bloque': bloque,
    }


def bloques_con_cobertura_posible(consultorio=None) -> list:
    """
    Retorna los bloques activos que permiten cobertura por residentes,
    opcionalmente filtrados por consultorio.

    Útil para el dashboard de ausencias y futura UI de coverage engine.
    """
    qs = BloqueHorario.objects.filter(
        estado=EstadoBloque.ACTIVO,
        permite_cobertura_residente=True,
    ).select_related('consultorio', 'profesional_interno', 'profesional_externo')

    if consultorio:
        qs = qs.filter(consultorio=consultorio)

    return list(qs)
