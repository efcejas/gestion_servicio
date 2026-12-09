from datetime import date, time
from decimal import Decimal
import re
import unicodedata
from collections import OrderedDict, defaultdict
from uuid import UUID, uuid4

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Max, Q
from django.utils import timezone
from django.utils.dateparse import parse_date

from control_guardias.models import Feriado
from eges_import.models import EgesRow, ImportBatch

from .grupo_tarifario_mapping import es_eco_general_real_estudio
from .models import (
    ControlEgesSesion,
    CorreccionPacsRegistro,
    HistorialHorarioEgesResidente,
    JornadaContractual,
    ROLES_LIQUIDAR_COMO_EXTRA_RESIDENCIA,
    RegistroEstudio,
    RegistroEstudiosPorMedico,
    ResultadoControlEgesRegistro,
    RevisionCruceEgesRegistro,
    SesionContable,
)
from .services import (
    FECHA_INICIO_HORARIO_EGES_RESIDENTES,
    ROLES_RESIDENCIA,
    es_fecha_feriado_liquidacion,
    estudio_aplica_descuento_residencia,
)
from .services_jornadas import (
    ESTADO_DENTRO_JORNADA,
    ESTADO_FUERA_JORNADA,
    ESTADO_JORNADA_MANUAL,
    ESTADO_JORNADA_SIN_CONFIGURACION,
    evaluar_horario_en_jornada,
)


HORA_INTRA_DESDE = time(8, 0)
HORA_INTRA_HASTA = time(17, 0)
TIPOS_LIQUIDACION_ECO = {'ECO', 'DOP', 'ECOCAR'}
SINONIMOS_PRACTICAS_ECO = {
    'abdomen': {'abdominal', 'eco_abdominal'},
    'abdominal': {'abdomen', 'eco_abdominal'},
    'eco_abdominal': {'abdomen', 'abdominal'},
}
MOTOR_HORARIO_GENERAL = 'GENERAL_V1'
MOTOR_HORARIO_JORNADA = 'JORNADA_V1'


def _normalizar_texto(valor):
    texto = str(valor or '').strip().lower()
    texto = ''.join(
        c for c in unicodedata.normalize('NFKD', texto)
        if not unicodedata.combining(c)
    )
    return re.sub(r'[^a-z0-9]+', ' ', texto).strip()


def _tokens(valor):
    tokens = {
        token for token in _normalizar_texto(valor).split()
        if len(token) >= 3 and token not in {'eco', 'ecografia', 'ecografica', 'con', 'sin'}
    }
    expandidos = set(tokens)
    for token in tokens:
        expandidos.update(SINONIMOS_PRACTICAS_ECO.get(token, set()))
    return expandidos


def _nombre_usuario_eges(user):
    partes = [
        getattr(user, 'last_name', '') or '',
        getattr(user, 'first_name', '') or '',
    ]
    nombre = ' '.join(p for p in partes if p).strip()
    return _normalizar_texto(nombre or getattr(user, 'username', ''))


def _tokens_nombre_medico(valor):
    stopwords = {'medico', 'no', 'especificado', 'sin', 'dr', 'dra', 'doctor', 'doctora'}
    return {
        token for token in _normalizar_texto(valor).split()
        if len(token) >= 3 and token not in stopwords
    }


def _nombre_medico_coincide(tokens_esperados, nombre_eges):
    tokens_eges = _tokens_nombre_medico(nombre_eges)
    if not tokens_esperados or not tokens_eges:
        return False
    if tokens_esperados.issubset(tokens_eges):
        return True
    return len(tokens_esperados & tokens_eges) >= 2


def _medico_coincide(fila, medico):
    esperado = _nombre_usuario_eges(medico)
    tokens_esperados = _tokens_nombre_medico(esperado)
    if not tokens_esperados:
        return False, None

    if _nombre_medico_coincide(tokens_esperados, fila.medico_informante):
        return True, 'informante'
    if _nombre_medico_coincide(tokens_esperados, fila.medico_actuante):
        return True, 'actuante'
    return False, None


def _practicas_liquidacion(registro, solo_eco_general_doppler=False):
    relaciones = registro.registroestudio_set.all()
    practicas = []
    for rel in relaciones:
        en_alcance_eges = (
            rel.estudio.tipo == 'DOP'
            or es_eco_general_real_estudio(rel.estudio)
        )
        if solo_eco_general_doppler and not en_alcance_eges:
            continue
        if not solo_eco_general_doppler and rel.estudio.tipo not in TIPOS_LIQUIDACION_ECO:
            continue
        nombre = rel.estudio.nombre
        tokens = _tokens(nombre)
        if rel.estudio.tipo:
            tokens.add(_normalizar_texto(rel.estudio.tipo))
        practicas.append({
            'relacion': rel,
            'nombre': nombre,
            'cantidad': rel.cantidad,
            'display': f'{nombre} x{rel.cantidad}',
            'tokens': tokens,
        })
    return practicas


def _practica_compatible(tokens_liquidacion, fila_eges):
    tokens_eges = _tokens(fila_eges.practica or fila_eges.servicio)
    if not tokens_liquidacion or not tokens_eges:
        return False, []
    interseccion = sorted(tokens_liquidacion & tokens_eges)
    return bool(interseccion), interseccion


def _evaluar_cobertura_practicas(practicas_liquidacion, filas_eges, evaluados_por_pk=None):
    matches = []
    eges_usadas = set()
    liquidacion_sin_match = []
    evaluados_por_pk = evaluados_por_pk or {}

    for practica in practicas_liquidacion:
        candidatos = []
        for fila in filas_eges:
            if fila.pk in eges_usadas:
                continue
            compatible, tokens_match = _practica_compatible(practica['tokens'], fila)
            if compatible:
                candidatos.append((fila, tokens_match))
        if candidatos:
            fila, tokens_match = candidatos[0]
            eges_usadas.add(fila.pk)
            cantidad_ok = int(practica['cantidad']) == int(fila.cantidad or 0)
            evaluacion_eges = evaluados_por_pk.get(fila.pk, {})
            matches.append({
                'liquidacion': practica,
                'fila_eges': fila,
                'medico_ok': evaluacion_eges.get('medico_ok', False),
                'rol_medico_eges': evaluacion_eges.get('rol_medico_eges'),
                'tokens_match': tokens_match,
                'cantidad_ok': cantidad_ok,
            })
        else:
            liquidacion_sin_match.append(practica)

    eges_sin_liquidacion = [
        fila for fila in filas_eges
        if fila.pk not in eges_usadas
    ]

    return matches, liquidacion_sin_match, eges_sin_liquidacion


def _clave_grupo_turno_eges(fila):
    return (
        fila.historia_clinica or fila.dni_paciente or '',
        fila.fecha_turno,
        fila.hora_turno,
        fila.hora_hasta,
        _normalizar_texto(fila.centro_atencion),
        _normalizar_texto(fila.tipo_atencion),
    )


def _agrupar_por_turno_eges(filas):
    grupos = OrderedDict()
    for fila in filas:
        clave = _clave_grupo_turno_eges(fila)
        if clave not in grupos:
            grupos[clave] = []
        grupos[clave].append(fila)
    return list(grupos.values())


def horario_esperado_por_eges(fila_eges, fechas_feriado=None):
    """
    Reglas de auditoría alineadas a liquidación:
    - sábados, domingos y feriados no aplican INTRA;
    - en día hábil no feriado, entre 08:00 y antes de 17:00 espera INTRA;
    - fuera de ese rango espera EXTRA;
    - si cruza 17:00 o falta hora, requiere revisión manual.
    """
    if not fila_eges or not fila_eges.fecha_turno or not fila_eges.hora_turno:
        return 'MANUAL', 'Sin hora EGES confiable.'

    if fila_eges.fecha_turno.weekday() >= 5:
        return 'EXTRA', 'Sábado/domingo no aplica INTRA.'

    es_feriado = (
        fila_eges.fecha_turno in fechas_feriado
        if fechas_feriado is not None
        else es_fecha_feriado_liquidacion(fila_eges.fecha_turno)
    )
    if es_feriado:
        return 'EXTRA', 'Feriado no aplica INTRA.'

    inicio = fila_eges.hora_turno
    fin = fila_eges.hora_hasta
    if fin and inicio < HORA_INTRA_HASTA <= fin:
        return 'MANUAL', 'El turno EGES cruza el límite de las 17:00.'

    if HORA_INTRA_DESDE <= inicio < HORA_INTRA_HASTA:
        return 'INTRA', 'Horario EGES entre 08:00 y 17:00.'
    return 'EXTRA', 'Horario EGES fuera de 08:00 a 17:00.'


def horario_residente_por_hora_inicio_eges(fila_eges, fechas_feriado=None, *, eco_con_respaldo_confirmado=False):
    """Clasifica liquidacion residente usando solo la fecha y Hora Turno/Desde de EGES."""
    if not fila_eges or not fila_eges.fecha_turno or not fila_eges.hora_turno:
        return 'MANUAL', 'La fila EGES no tiene fecha y Hora Turno/Desde confiables.'
    categoria = tipo_atencion_residente_por_eges(fila_eges)
    if (not categoria and eco_con_respaldo_confirmado
            and _normalizar_texto(fila_eges.tipo_atencion) in {'ambulatorio', 'ambulatoria'}):
        categoria = 'Ambulatorio'
    if not categoria:
        return 'MANUAL', 'El tipo de atención EGES no permite clasificar la atención.'

    fecha_turno = fila_eges.fecha_turno
    es_feriado = (
        fecha_turno in fechas_feriado
        if fechas_feriado is not None
        else es_fecha_feriado_liquidacion(fecha_turno)
    )
    if fecha_turno.weekday() >= 5 or es_feriado:
        return 'EXTRA', f'{categoria}: fin de semana o feriado, no aplica INTRA.'
    if HORA_INTRA_DESDE <= fila_eges.hora_turno < HORA_INTRA_HASTA:
        return 'INTRA', f'{categoria}: Hora Turno/Desde EGES entre 08:00 y antes de 17:00.'
    return 'EXTRA', f'{categoria}: Hora Turno/Desde EGES fuera de 08:00 a 17:00.'


def tipo_atencion_residente_por_eges(fila_eges):
    atencion = _normalizar_texto(fila_eges.tipo_atencion)
    turno = _normalizar_texto(getattr(fila_eges, 'tipo_turno', None))
    if turno in {'espontaneo', 'espontanea'} and atencion in {'guardia', 'guardias', 'ambulatorio', 'ambulatoria'}:
        return 'Espontaneo'
    if atencion in {'guardia', 'guardias'}:
        return 'Guardia'
    if atencion in {'citado', 'citados'}:
        return 'Citado'
    if atencion in {'espontaneo', 'espontaneos', 'espontanea', 'espontaneas'}:
        return 'Espontaneo'
    if atencion in {'ambulatorio', 'ambulatoria'} and turno in {'normal', 'citado', 'citada'}:
        return 'Citado'
    if atencion in {'ambulatorio', 'ambulatoria'} and turno in {'espontaneo', 'espontanea'}:
        return 'Espontaneo'
    return None


def _buscar_candidatos_eges(registro, batch, indice_candidatos=None):
    if indice_candidatos is not None:
        clave = (registro.fecha_del_informe, str(registro.dni_paciente or '').strip())
        return indice_candidatos.get(clave, [])

    qs = EgesRow.objects.filter(
        batch=batch,
        fecha_turno=registro.fecha_del_informe,
        modalidad='ECO',
        es_insumo=False,
    )
    if registro.dni_paciente:
        qs = qs.filter(
            Q(dni_paciente=registro.dni_paciente)
            | Q(historia_clinica=registro.dni_paciente)
        )
    return list(qs.order_by('hora_turno', 'practica'))


def _resolver_horario_grupo(registro, representante, matches_practicas, usar_jornadas, jornada):
    if not usar_jornadas:
        return {
            'horario_esperado': representante['horario_esperado'],
            'motivo_horario': representante['motivo_horario'],
            'horario_ok': representante['horario_ok'],
            'evaluacion_jornada': None,
        }

    tipos_con_match = {
        match['liquidacion']['relacion'].estudio.tipo
        for match in matches_practicas
    }
    if (
        registro.medico.rol in ROLES_LIQUIDAR_COMO_EXTRA_RESIDENCIA
        and 'ECO' not in tipos_con_match
        and tipos_con_match.intersection({'DOP', 'ECOCAR'})
    ):
        return {
            'horario_esperado': 'NO_APLICA',
            'motivo_horario': (
                'Doppler/ECOCAR de jefe o instructor: la jornada contractual no define descuento.'
            ),
            'horario_ok': True,
            'evaluacion_jornada': {
                'estado': 'NO_APLICA',
                'motivo': 'La jornada no se usa para Doppler/ECOCAR.',
                'jornada_id': jornada.pk if jornada else None,
            },
        }

    if not registro.liquidar_como_extra_residencia:
        return {
            'horario_esperado': representante['horario_esperado'],
            'motivo_horario': representante['motivo_horario'],
            'horario_ok': representante['horario_ok'],
            'evaluacion_jornada': None,
        }

    fila = representante['fila_eges']
    evaluacion = evaluar_horario_en_jornada(
        profesional=registro.medico,
        fecha=fila.fecha_turno,
        hora_inicio=fila.hora_turno,
        hora_fin=fila.hora_hasta,
        jornada=jornada,
    )
    esperado_por_estado = {
        ESTADO_DENTRO_JORNADA: 'INTRA',
        ESTADO_FUERA_JORNADA: 'EXTRA',
        ESTADO_JORNADA_MANUAL: 'MANUAL',
        ESTADO_JORNADA_SIN_CONFIGURACION: 'MANUAL',
    }
    esperado = esperado_por_estado.get(evaluacion['estado'], 'MANUAL')
    return {
        'horario_esperado': esperado,
        'motivo_horario': evaluacion['motivo'],
        'horario_ok': esperado != 'MANUAL' and esperado == registro.horario,
        'evaluacion_jornada': evaluacion,
    }


def _evaluar_registro(registro, batch, indice_candidatos=None, usar_jornadas=False, jornada=None,
                      fechas_feriado=None, usar_hora_inicio_residente=False):
    practicas = _practicas_liquidacion(
        registro,
        solo_eco_general_doppler=usar_hora_inicio_residente,
    )
    candidatos = _buscar_candidatos_eges(registro, batch, indice_candidatos=indice_candidatos)
    evaluados = []

    for fila in candidatos:
        medico_ok, rol_medico_eges = _medico_coincide(fila, registro.medico)
        if usar_hora_inicio_residente:
            horario_esperado, motivo_horario = horario_residente_por_hora_inicio_eges(
                fila, fechas_feriado=fechas_feriado,
            )
            horario_ok = horario_esperado in {'INTRA', 'EXTRA'}
        else:
            horario_esperado, motivo_horario = horario_esperado_por_eges(
                fila,
                fechas_feriado=fechas_feriado,
            )
            horario_ok = horario_esperado == registro.horario

        puntaje = 0
        puntaje += 4 if medico_ok else 0
        puntaje += 2 if horario_ok else 0

        evaluados.append({
            'fila_eges': fila,
            'medico_ok': medico_ok,
            'rol_medico_eges': rol_medico_eges,
            'horario_esperado': horario_esperado,
            'motivo_horario': motivo_horario,
            'horario_ok': horario_ok,
            'puntaje': puntaje,
        })

    evaluados.sort(key=lambda item: item['puntaje'], reverse=True)
    grupos_evaluados = []
    evaluados_por_pk = {item['fila_eges'].pk: item for item in evaluados}

    for filas_grupo in _agrupar_por_turno_eges(candidatos):
        filas_evaluadas = [
            evaluados_por_pk[fila.pk]
            for fila in filas_grupo
            if fila.pk in evaluados_por_pk
        ]
        if not filas_evaluadas:
            continue

        representante = filas_evaluadas[0]
        grupo_medico_ok = any(item['medico_ok'] for item in filas_evaluadas)
        rol_medico_eges = next(
            (item['rol_medico_eges'] for item in filas_evaluadas if item['rol_medico_eges']),
            None,
        )
        matches_grupo, liquidacion_sin_match_grupo, eges_sin_liquidacion_grupo = _evaluar_cobertura_practicas(
            practicas,
            filas_grupo,
            evaluados_por_pk=evaluados_por_pk,
        )
        if usar_hora_inicio_residente:
            eges_sin_liquidacion_grupo = [
                fila for fila in eges_sin_liquidacion_grupo
                if _fila_eges_es_doppler_o_eco_general(fila)
            ]
        practicas_otro_profesional = [
            match for match in matches_grupo
            if not match['medico_ok']
        ]
        horario_grupo = _resolver_horario_grupo(
            registro,
            representante,
            matches_grupo,
            usar_jornadas,
            jornada,
        )

        puntaje = 0
        puntaje += 4 if grupo_medico_ok else 0
        puntaje += 2 if horario_grupo['horario_ok'] else 0
        puntaje += 3 * len(matches_grupo)
        puntaje -= 2 * len(liquidacion_sin_match_grupo)
        puntaje -= len(eges_sin_liquidacion_grupo)
        puntaje -= 2 * len(practicas_otro_profesional)

        grupos_evaluados.append({
            **representante,
            'filas_eges': filas_grupo,
            'filas_evaluadas': filas_evaluadas,
            'filas_count': len(filas_grupo),
            'medico_ok': grupo_medico_ok,
            'rol_medico_eges': rol_medico_eges,
            'matches_practicas': matches_grupo,
            'liquidacion_sin_match': liquidacion_sin_match_grupo,
            'eges_sin_liquidacion': eges_sin_liquidacion_grupo,
            'practicas_otro_profesional': practicas_otro_profesional,
            **horario_grupo,
            'puntaje': puntaje,
        })

    grupos_evaluados.sort(key=lambda item: item['puntaje'], reverse=True)
    mejor = grupos_evaluados[0] if grupos_evaluados else None

    estado = 'manual'
    motivos = []
    matches_practicas = []
    liquidacion_sin_match = []
    eges_sin_liquidacion = []

    if not practicas:
        estado = 'manual'
        motivos.append('El registro no tiene prácticas ECO/DOP/ECOCAR para este cruce.')
    elif not candidatos:
        estado = 'manual'
        motivos.append('No se encontró práctica EGES ECO para el DNI y fecha del registro.')
        liquidacion_sin_match = practicas
    else:
        matches_practicas = mejor['matches_practicas']
        liquidacion_sin_match = mejor['liquidacion_sin_match']
        eges_sin_liquidacion = mejor['eges_sin_liquidacion']

        if len([grupo for grupo in grupos_evaluados if grupo['puntaje'] == mejor['puntaje']]) > 1:
            motivos.append('Hay múltiples coincidencias EGES posibles.')
        if not mejor['medico_ok']:
            motivos.append('El profesional no coincide claramente como informante ni actuante.')
        if liquidacion_sin_match:
            motivos.append('Hay prácticas cargadas en liquidación sin coincidencia EGES ECO.')
        if eges_sin_liquidacion:
            motivos.append('Hay prácticas EGES ECO del mismo paciente/fecha/profesional no cargadas en liquidación.')
        if mejor.get('practicas_otro_profesional'):
            motivos.append('Hay prácticas EGES del mismo paciente/fecha realizadas por otro profesional.')
        if any(not match['cantidad_ok'] for match in matches_practicas):
            motivos.append('Hay prácticas con cantidad distinta entre liquidación y EGES.')
        if mejor['horario_esperado'] == 'MANUAL':
            motivos.append(mejor['motivo_horario'])
        elif not mejor['horario_ok']:
            motivos.append(f'EGES sugiere {mejor["horario_esperado"]}; liquidación figura {registro.horario}.')

        if motivos:
            estado = 'advertencia'
        else:
            estado = 'ok'
            motivos.append('Coincide DNI, fecha, médico, prácticas ECO y horario esperado.')

    return {
        'registro': registro,
        'practicas_liquidacion': [practica['display'] for practica in practicas],
        'matches_practicas': matches_practicas,
        'liquidacion_sin_match': liquidacion_sin_match,
        'eges_sin_liquidacion': eges_sin_liquidacion,
        'estado': estado,
        'motivos': motivos,
        'mejor_match': mejor,
        'candidatos_count': len(candidatos),
        'candidatos_eges': evaluados,
        'otros_candidatos': evaluados[1:4],
        'motor_horario': MOTOR_HORARIO_JORNADA if usar_jornadas else MOTOR_HORARIO_GENERAL,
        'evaluacion_jornada': mejor.get('evaluacion_jornada') if mejor else None,
    }


def _fila_eges_es_doppler_o_eco_general(fila):
    if fila.sub_modalidad == 'DOPPLER':
        return True
    if fila.sub_modalidad == 'ECOCARDIO':
        return False
    estudio_eges = type('EstudioEges', (), {
        'tipo': 'ECO',
        'nombre': fila.practica or fila.servicio,
        'codigo': fila.codigo_practica,
        'grupo_tarifario': None,
    })()
    return es_eco_general_real_estudio(estudio_eges)


def _parse_fecha_filtro(valor):
    return parse_date(str(valor or '').strip()) if valor else None


def _aplicar_filtros_base_registros(registros, filtros=None, registro_ids=None):
    filtros = filtros or {}

    if registro_ids is not None:
        registros = registros.filter(pk__in=registro_ids)

    profesional = str(filtros.get('profesional') or '').strip()
    if profesional:
        registros = registros.filter(medico_id=profesional)

    fecha_desde = _parse_fecha_filtro(filtros.get('fecha_desde'))
    if fecha_desde:
        registros = registros.filter(fecha_del_informe__gte=fecha_desde)

    fecha_hasta = _parse_fecha_filtro(filtros.get('fecha_hasta'))
    if fecha_hasta:
        registros = registros.filter(fecha_del_informe__lte=fecha_hasta)

    busqueda = str(filtros.get('q') or '').strip()
    if busqueda:
        registros = registros.filter(
            Q(dni_paciente__icontains=busqueda)
            | Q(apellido_paciente__icontains=busqueda)
            | Q(nombre_paciente__icontains=busqueda)
        )

    return registros


def _indexar_candidatos_eges(batch, registros):
    claves = {
        (registro.fecha_del_informe, str(registro.dni_paciente or '').strip())
        for registro in registros
        if registro.fecha_del_informe and registro.dni_paciente
    }
    if not claves:
        return {}

    fechas = {fecha for fecha, _dni in claves}
    dnis = {dni for _fecha, dni in claves}
    filas = (
        EgesRow.objects
        .filter(
            batch=batch,
            fecha_turno__in=fechas,
            modalidad='ECO',
            es_insumo=False,
        )
        .filter(Q(dni_paciente__in=dnis) | Q(historia_clinica__in=dnis))
        .order_by('fecha_turno', 'dni_paciente', 'hora_turno', 'practica')
    )

    indice = defaultdict(list)
    for fila in filas:
        for identificador in {fila.dni_paciente, fila.historia_clinica}:
            identificador = str(identificador or '').strip()
            if identificador:
                indice[(fila.fecha_turno, identificador)].append(fila)
    return indice


def _indexar_jornadas_vigentes(registros):
    profesionales = {
        registro.medico_id
        for registro in registros
        if registro.liquidar_como_extra_residencia
    }
    fechas = [registro.fecha_del_informe for registro in registros if registro.fecha_del_informe]
    if not profesionales or not fechas:
        return {}

    jornadas = list(
        JornadaContractual.objects
        .filter(profesional_id__in=profesionales, vigencia_desde__lte=max(fechas))
        .filter(Q(vigencia_hasta__isnull=True) | Q(vigencia_hasta__gte=min(fechas)))
        .order_by('profesional_id', '-vigencia_desde')
    )
    por_profesional = defaultdict(list)
    for jornada in jornadas:
        por_profesional[jornada.profesional_id].append(jornada)

    indice = {}
    for registro in registros:
        fecha = registro.fecha_del_informe
        indice[registro.pk] = next(
            (
                jornada for jornada in por_profesional.get(registro.medico_id, [])
                if jornada.vigencia_desde <= fecha
                and (jornada.vigencia_hasta is None or jornada.vigencia_hasta >= fecha)
            ),
            None,
        ) if fecha else None
    return indice


def _queryset_registros_cruce_eges(sesion):
    return (
        sesion.practicas
        .filter(
            anulado=False,
            medico__rol__in=ROLES_RESIDENCIA,
            registroestudio__estudio__tipo__in=TIPOS_LIQUIDACION_ECO,
        )
        .distinct()
        .select_related('medico')
        .prefetch_related('registroestudio_set__estudio')
        .order_by('medico__last_name', 'medico__first_name', 'fecha_del_informe', 'apellido_paciente')
    )


def construir_preview_cruce_liquidacion_eges(sesion, batch, filtros=None, registro_ids=None,
                                              usar_jornadas=False,
                                              usar_hora_inicio_residente=False):
    registros = _queryset_registros_cruce_eges(sesion)
    registros = _aplicar_filtros_base_registros(registros, filtros=filtros, registro_ids=registro_ids)
    registros = list(registros)

    indice_candidatos = _indexar_candidatos_eges(batch, registros)
    fechas_candidatas = {
        fila.fecha_turno
        for candidatos in indice_candidatos.values()
        for fila in candidatos
        if fila.fecha_turno
    }
    fechas_feriado = set(
        Feriado.objects
        .filter(fecha__in=fechas_candidatas)
        .values_list('fecha', flat=True)
    ) if fechas_candidatas else set()
    jornadas_vigentes = _indexar_jornadas_vigentes(registros) if usar_jornadas else {}
    resultados = [
        _evaluar_registro(
            registro,
            batch,
            indice_candidatos=indice_candidatos,
            usar_jornadas=usar_jornadas,
            jornada=jornadas_vigentes.get(registro.pk),
            fechas_feriado=fechas_feriado,
            usar_hora_inicio_residente=usar_hora_inicio_residente,
        )
        for registro in registros
    ]
    registro_ids = [resultado['registro'].pk for resultado in resultados]
    revisiones = (
        RevisionCruceEgesRegistro.objects
        .filter(registro_id__in=registro_ids, batch_eges=batch)
        .order_by('registro_id', '-fecha_revision')
    )
    revisiones_por_registro = {}
    for revision in revisiones:
        revisiones_por_registro.setdefault(revision.registro_id, revision)

    for resultado in resultados:
        revision = revisiones_por_registro.get(resultado['registro'].pk)
        resultado['revision_cruce_eges'] = revision
        resultado['cruce_eges_resuelto'] = bool(
            revision
            and revision.estado in {
                RevisionCruceEgesRegistro.ESTADO_VALIDADO,
                RevisionCruceEgesRegistro.ESTADO_DESCARTADO,
            }
        )
        resultado['cruce_eges_requiere_correccion'] = bool(
            revision
            and revision.estado == RevisionCruceEgesRegistro.ESTADO_REQUIERE_CORRECCION
        )

    resumen = {
        'total': len(resultados),
        'ok': sum(1 for r in resultados if r['estado'] == 'ok'),
        'advertencia': sum(1 for r in resultados if r['estado'] == 'advertencia'),
        'manual': sum(1 for r in resultados if r['estado'] == 'manual'),
        'pendientes_revision': sum(
            1 for r in resultados
            if r['estado'] != 'ok' and not r['cruce_eges_resuelto']
        ),
        'resueltos': sum(1 for r in resultados if r['cruce_eges_resuelto']),
        'requieren_correccion': sum(1 for r in resultados if r['cruce_eges_requiere_correccion']),
    }
    return {
        'sesion': sesion,
        'batch': batch,
        'resumen': resumen,
        'resultados': resultados,
    }


def _fingerprint_fila_horario_eges(fila):
    return [
        fila.pk,
        fila.batch_id,
        fila.fecha_turno.isoformat() if fila.fecha_turno else None,
        fila.hora_turno.isoformat() if fila.hora_turno else None,
        fila.hora_hasta.isoformat() if fila.hora_hasta else None,
        fila.tipo_atencion,
        fila.tipo_turno,
        fila.tipo_paciente,
        fila.dni_paciente,
        fila.historia_clinica,
        fila.modalidad,
        fila.sub_modalidad,
        fila.practica,
        fila.codigo_practica,
        fila.medico_informante,
        fila.medico_actuante,
        str(fila.cantidad),
        fila.estado_turno,
        fila.es_insumo,
    ]


def construir_plan_horario_eges_residentes(sesion, batch, registro_ids):
    """Arma un plan read-only; sólo filas EGES inequívocas pueden cambiar el monto."""
    if batch.retirado:
        raise ValidationError('El lote EGES fue retirado; seleccioná la fuente corregida.')
    ids = list(dict.fromkeys(int(registro_id) for registro_id in registro_ids))
    if not ids or len(ids) > 100 or len(ids) != len(registro_ids):
        raise ValidationError('Selecciona entre 1 y 100 registros distintos.')
    if sesion.estado not in {'ABIERTA', 'REVISION'}:
        raise ValidationError('La sesion debe estar ABIERTA o REVISION.')

    queryset = _queryset_registros_cruce_eges(sesion).filter(
        pk__in=ids,
        fecha_del_informe__year=sesion.año,
        fecha_del_informe__month=sesion.mes,
        fecha_del_informe__gte=FECHA_INICIO_HORARIO_EGES_RESIDENTES,
    )
    registros = list(queryset)
    por_id = {registro.pk: registro for registro in registros}
    excluidos = []
    candidatos = []
    ids_reversiones = HistorialHorarioEgesResidente.objects.filter(
        accion=HistorialHorarioEgesResidente.ACCION_REVERTIR,
        evento_origen__isnull=False,
    ).values_list('evento_origen_id', flat=True)
    ajustes_activos = set(HistorialHorarioEgesResidente.objects.filter(
        registro_id__in=ids,
        accion=HistorialHorarioEgesResidente.ACCION_APLICAR,
    ).exclude(pk__in=ids_reversiones).values_list('registro_id', flat=True))
    from .models import AjusteHorarioConsolidado
    ajustes_activos.update(AjusteHorarioConsolidado.objects.filter(
        registro_id__in=ids, revertido=False).values_list('registro_id', flat=True))

    faltantes = set(ids) - set(por_id)
    for registro_id in sorted(faltantes):
        excluidos.append({
            'registro_id': registro_id,
            'motivo': 'No pertenece a la sesion, no es residente activo o es anterior al 01/10/2026.',
        })

    preview = construir_preview_cruce_liquidacion_eges(
        sesion,
        batch,
        registro_ids=ids,
        usar_hora_inicio_residente=True,
    )
    resultados = {item['registro'].pk: item for item in preview['resultados']}
    filas_batch = EgesRow.objects.filter(
        batch=batch,
        fecha_turno__in={
            fila.fecha_turno
            for item in preview['resultados']
            for grupo in [item.get('mejor_match') or {}]
            for fila in grupo.get('filas_eges', [])
            if fila.fecha_turno
        },
        modalidad='ECO',
        es_insumo=False,
    )
    fechas_feriado = set(Feriado.objects.filter(
        fecha__in=filas_batch.values_list('fecha_turno', flat=True),
    ).values_list('fecha', flat=True))
    for registro_id in ids:
        registro = por_id.get(registro_id)
        item = resultados.get(registro_id)
        if not registro or not item:
            continue
        if registro.medico.rol != 'medico_residente':
            excluidos.append({'registro_id': registro_id, 'motivo': 'La regla EGES de horario económico aplica solo a medico_residente.'})
            continue
        if registro.pk in ajustes_activos:
            excluidos.append({'registro_id': registro_id, 'motivo': 'Ya existe un ajuste horario EGES activo; debe revertirse primero.'})
            continue

        relaciones = list(registro.registroestudio_set.select_related('estudio').all())
        relaciones_elegibles = [
            relacion for relacion in relaciones
            if relacion.estudio.tipo == 'DOP' or es_eco_general_real_estudio(relacion.estudio)
        ]
        relaciones_con_descuento = [
            relacion for relacion in relaciones
            if estudio_aplica_descuento_residencia(
                relacion.estudio,
                registro.medico.rol,
                registro.fecha_del_informe,
            )['aplica']
        ]
        if not relaciones_con_descuento:
            excluidos.append({
                'registro_id': registro_id,
                'motivo': 'No contiene ECO general o Doppler con descuento residente vigente.',
            })
            continue
        if any(relacion not in relaciones_elegibles for relacion in relaciones_con_descuento):
            excluidos.append({
                'registro_id': registro_id,
                'motivo': 'Hay prácticas descontables fuera del alcance ECO general/Doppler.',
            })
            continue

        mejor = item.get('mejor_match') or {}
        if not mejor:
            excluidos.append({'registro_id': registro_id, 'motivo': 'No hay una coincidencia EGES verificable.'})
            continue
        motivos = []
        if 'Hay múltiples coincidencias EGES posibles.' in item['motivos']:
            motivos.append('Hay más de un turno EGES posible.')
        if not mejor.get('medico_ok'):
            motivos.append('El médico no coincide claramente con informante o actuante EGES.')
        if mejor.get('liquidacion_sin_match'):
            motivos.append('Hay prácticas del registro sin coincidencia EGES.')
        if mejor.get('eges_sin_liquidacion'):
            motivos.append('El turno EGES contiene prácticas no asociadas a este registro.')
        if mejor.get('practicas_otro_profesional'):
            motivos.append('El turno contiene prácticas de otro profesional.')
        if mejor.get('horario_esperado') not in {'INTRA', 'EXTRA'}:
            motivos.append(mejor.get('motivo_horario') or 'EGES no determina un horario confiable.')

        matches_por_linea = {
            match['liquidacion']['relacion'].pk: match
            for match in mejor.get('matches_practicas', [])
        }
        if not relaciones_elegibles or set(matches_por_linea) != {
            relacion.pk for relacion in relaciones_elegibles
        }:
            motivos.append('No todas las prácticas ECO/DOP/ECOCAR tienen una fila EGES vinculada.')

        matches_serializados = []
        fila_ids = []
        for relacion in relaciones_elegibles:
            match = matches_por_linea.get(relacion.pk)
            if not match:
                continue
            fila = match['fila_eges']
            if _normalizar_texto(fila.estado_turno) != 'informado':
                motivos.append(f'La fila EGES de {relacion.estudio.nombre} no está finalizada/Informada.')
            if not match['medico_ok']:
                motivos.append(f'El médico no coincide en EGES para {relacion.estudio.nombre}.')
            if not match['cantidad_ok'] or Decimal(str(relacion.cantidad)) != Decimal(str(fila.cantidad or 0)):
                motivos.append(f'La cantidad no coincide para {relacion.estudio.nombre}.')
            horario_fila, _motivo_horario = horario_residente_por_hora_inicio_eges(
                fila, fechas_feriado=fechas_feriado,
            )
            if horario_fila != mejor.get('horario_esperado'):
                motivos.append('Las filas vinculadas no comparten un horario EGES único.')
            fila_ids.append(fila.pk)
            matches_serializados.append({
                'registro_estudio_id': relacion.pk,
                'estudio_id': relacion.estudio_id,
                'estudio': relacion.estudio.nombre,
                'cantidad': relacion.cantidad,
                'contexto': relacion.contexto,
                'aplica_descuento': relacion in relaciones_con_descuento,
                'fila_eges_id': fila.pk,
                'fingerprint': _fingerprint_fila_horario_eges(fila),
            })

        if len(fila_ids) != len(set(fila_ids)):
            motivos.append('Una fila EGES no puede justificar más de una práctica del registro.')
        if motivos:
            excluidos.append({'registro_id': registro_id, 'motivo': ' '.join(dict.fromkeys(motivos))})
            continue

        horario_nuevo = mejor['horario_esperado']
        monto_anterior = registro.monto_calculado or Decimal('0.00')
        monto_canonico = registro.calcular_monto().quantize(Decimal('0.01'))
        origen_monto = 'CANONICO'
        if monto_anterior.quantize(Decimal('0.01')) != monto_canonico:
            monto_proxy_anterior = registro.calcular_monto(
                horario_eges_residente_validado=True,
            ).quantize(Decimal('0.01'))
            if monto_anterior.quantize(Decimal('0.01')) != monto_proxy_anterior:
                excluidos.append({
                    'registro_id': registro_id,
                    'motivo': 'El monto no coincide ni con el cálculo actual ni con el proxy previo; requiere revisión manual.',
                })
                continue
            origen_monto = 'PROXY_PRE_EGES_REPRODUCIBLE'
        horario_anterior = registro.horario
        registro.horario = horario_nuevo
        try:
            monto_nuevo = registro.calcular_monto(
                horario_eges_residente_validado=horario_nuevo == 'INTRA',
            ).quantize(Decimal('0.01'))
        finally:
            registro.horario = horario_anterior
        if (
            horario_anterior == horario_nuevo
            and monto_anterior == monto_nuevo
            and origen_monto == 'CANONICO'
        ):
            excluidos.append({'registro_id': registro_id, 'motivo': 'El horario EGES y el monto ya coinciden.'})
            continue

        snapshot = {
            'registro_id': registro.pk,
            'sesion_id': sesion.pk,
            'batch_id': batch.pk,
            'medico_id': registro.medico_id,
            'fecha_estudio': registro.fecha_del_informe.isoformat(),
            'dni': registro.dni_paciente,
            'horario_anterior': horario_anterior,
            'horario_nuevo': horario_nuevo,
            'monto_anterior': str(monto_anterior),
            'monto_nuevo': str(monto_nuevo),
            'origen_monto_validado': origen_monto,
            'fecha_modificacion': registro.fecha_modificacion.isoformat() if registro.fecha_modificacion else None,
            'modificado_por_id': registro.modificado_por_id,
            'estudios': matches_serializados,
        }
        candidato = {
            'registro': registro,
            'fila_eges': mejor['fila_eges'],
            'matches': matches_serializados,
            'tipo_atencion': tipo_atencion_residente_por_eges(mejor['fila_eges']),
            'hora_eges': mejor['fila_eges'].hora_turno,
            'horario_anterior': horario_anterior,
            'horario_nuevo': horario_nuevo,
            'monto_anterior': monto_anterior,
            'monto_nuevo': monto_nuevo,
            'diferencia': monto_nuevo - monto_anterior,
            'snapshot': snapshot,
        }
        candidatos.append(candidato)

    filas_a_registros = defaultdict(set)
    for candidato in candidatos:
        for match in candidato['matches']:
            filas_a_registros[match['fila_eges_id']].add(candidato['registro'].pk)
    colisionados = {
        registro_id
        for registro_ids_fila in filas_a_registros.values() if len(registro_ids_fila) > 1
        for registro_id in registro_ids_fila
    }
    if colisionados:
        excluidos.extend({
            'registro_id': registro_id,
            'motivo': 'La misma fila EGES coincide con más de un registro de liquidación.',
        } for registro_id in sorted(colisionados))
        candidatos = [candidato for candidato in candidatos if candidato['registro'].pk not in colisionados]

    return {
        'candidatos': candidatos,
        'excluidos': excluidos,
        'snapshots': [candidato['snapshot'] for candidato in candidatos],
        'seleccionados': ids,
    }


@transaction.atomic
def aplicar_horario_eges_residentes(*, sesion_id, batch_id, registro_ids, snapshots,
                                    usuario, motivo):
    if not usuario.is_authenticated or not (usuario.is_superuser or usuario.rol == 'jefe_servicio'):
        raise ValidationError('Solo jefatura o superusuario puede aplicar horarios EGES.')
    motivo = (motivo or '').strip()
    if not motivo or len(motivo) > 2000:
        raise ValidationError('Indica un fundamento de hasta 2000 caracteres.')
    ids = list(dict.fromkeys(int(registro_id) for registro_id in registro_ids))
    if not ids or len(ids) > 100 or len(ids) != len(registro_ids):
        raise ValidationError('El preview no contiene entre 1 y 100 registros distintos.')

    sesion = SesionContable.objects.select_for_update().get(pk=sesion_id)
    if sesion.estado not in {'ABIERTA', 'REVISION'}:
        raise ValidationError('La sesion debe seguir ABIERTA o REVISION.')
    batch = ImportBatch.objects.get(pk=batch_id)
    plan = construir_plan_horario_eges_residentes(sesion, batch, ids)
    if plan['excluidos'] or plan['snapshots'] != snapshots:
        raise ValidationError('El preview cambió o contiene casos pendientes; no se aplicó ningún registro.')

    registro_ids_ordenados = sorted(ids)
    registros_bloqueados = list(RegistroEstudiosPorMedico.objects.select_for_update().filter(
        pk__in=registro_ids_ordenados,
        sesion_contable=sesion,
        anulado=False,
    ).order_by('pk'))
    if len(registros_bloqueados) != len(ids):
        raise ValidationError('Uno o mas registros cambiaron o no pertenecen a la sesion.')
    linea_ids = sorted({
        match['registro_estudio_id']
        for candidato in plan['candidatos'] for match in candidato['matches']
    })
    lineas_bloqueadas = list(RegistroEstudio.objects.select_for_update().filter(
        pk__in=linea_ids,
        registro_id__in=ids,
    ).order_by('registro_id', 'pk'))
    if len(lineas_bloqueadas) != len(linea_ids):
        raise ValidationError('Una practica cambió desde el preview.')
    fila_ids = sorted({
        match['fila_eges_id']
        for candidato in plan['candidatos'] for match in candidato['matches']
    })
    filas_bloqueadas = list(EgesRow.objects.select_for_update().filter(
        pk__in=fila_ids,
        batch=batch,
    ).order_by('pk'))
    if len(filas_bloqueadas) != len(fila_ids):
        raise ValidationError('Una fila EGES ya no pertenece al batch seleccionado.')

    plan_actual = construir_plan_horario_eges_residentes(sesion, batch, ids)
    if plan_actual['excluidos'] or plan_actual['snapshots'] != snapshots:
        raise ValidationError('El cruce o el cálculo cambiaron al confirmar; no se aplicó ningún registro.')

    lote_id = uuid4()
    ahora = timezone.now()
    registros_por_id = {registro.pk: registro for registro in registros_bloqueados}
    eventos_creados = []
    for candidato in plan_actual['candidatos']:
        registro = registros_por_id[candidato['registro'].pk]
        snapshot_por_linea = {
            match['registro_estudio_id']: match
            for match in candidato['matches']
        }
        for match in candidato['matches']:
            linea = next(linea for linea in lineas_bloqueadas if linea.pk == match['registro_estudio_id'])
            fila = next(fila for fila in filas_bloqueadas if fila.pk == match['fila_eges_id'])
            HistorialHorarioEgesResidente.objects.create(
                sesion_contable=sesion,
                registro=registro,
                registro_estudio=linea,
                batch_eges=batch,
                fila_eges=fila,
                lote_id=lote_id,
                accion=HistorialHorarioEgesResidente.ACCION_APLICAR,
                fecha_estudio=registro.fecha_del_informe,
                tipo_atencion_eges=candidato['tipo_atencion'] or '',
                hora_turno_eges=fila.hora_turno,
                horario_anterior=candidato['horario_anterior'],
                horario_nuevo=candidato['horario_nuevo'],
                monto_anterior=candidato['monto_anterior'],
                monto_nuevo=candidato['monto_nuevo'],
                snapshot_json={**candidato['snapshot'], 'linea': snapshot_por_linea[linea.pk]},
                motivo=motivo,
                realizado_por=usuario,
            )
            eventos_creados.append(linea.pk)
        registro.horario = candidato['horario_nuevo']
        registro.monto_calculado = candidato['monto_nuevo']
        registro.modificado_por = usuario
        registro.fecha_modificacion = ahora
        registro.motivo_modificacion = (
            f'Horario residente tomado de EGES, Hora Turno/Desde '
            f'{candidato["hora_eges"]:%H:%M} ({candidato["tipo_atencion"]}). '
            f'{candidato["horario_anterior"]} -> {candidato["horario_nuevo"]}; '
            f'monto ${candidato["monto_anterior"]} -> ${candidato["monto_nuevo"]}. {motivo}'
        )
        registro.save(update_fields=[
            'horario', 'monto_calculado', 'modificado_por', 'fecha_modificacion', 'motivo_modificacion',
        ])
    return {
        'lote_id': str(lote_id),
        'registros_aplicados': len(plan_actual['candidatos']),
        'lineas_aplicadas': len(eventos_creados),
        'registros': [candidato['registro'].pk for candidato in plan_actual['candidatos']],
    }


def preparar_reversion_horario_eges_residentes(*, lote_id, usuario):
    if not usuario.is_authenticated or not (usuario.is_superuser or usuario.rol == 'jefe_servicio'):
        raise ValidationError('Solo jefatura o superusuario puede revertir horarios EGES.')
    try:
        lote_id = UUID(str(lote_id))
    except (TypeError, ValueError, AttributeError):
        raise ValidationError('El identificador del lote no es valido.')
    eventos = list(HistorialHorarioEgesResidente.objects.filter(
        lote_id=lote_id,
        accion=HistorialHorarioEgesResidente.ACCION_APLICAR,
    ).select_related(
        'registro__sesion_contable', 'registro__medico', 'registro_estudio', 'batch_eges', 'fila_eges',
    ).order_by('registro_id', 'pk'))
    if not eventos:
        raise ValidationError('No hay aplicaciones de horario EGES para ese lote.')

    errores = []
    eventos_por_registro = defaultdict(list)
    for evento in eventos:
        registro = evento.registro
        if HistorialHorarioEgesResidente.objects.filter(evento_origen=evento).exists():
            errores.append(f'El evento #{evento.pk} ya fue revertido.')
        ultimo = HistorialHorarioEgesResidente.objects.filter(
            registro_id=registro.pk,
        ).order_by('-fecha_evento', '-pk').first()
        if ultimo and ultimo.lote_id != lote_id:
            errores.append(f'El registro #{registro.pk} tiene un evento EGES posterior de otro lote.')
        if (
            registro.anulado
            or registro.sesion_contable.estado not in {'ABIERTA', 'REVISION'}
            or registro.horario != evento.horario_nuevo
            or registro.monto_calculado != evento.monto_nuevo
            or (registro.fecha_modificacion and registro.fecha_modificacion > evento.fecha_evento)
        ):
            errores.append(f'El registro #{registro.pk} ya no coincide con el snapshot aplicado o su sesion esta cerrada.')
        if (
            evento.registro_estudio.registro_id != registro.pk
            or evento.fila_eges.batch_id != evento.batch_eges_id
            or evento.fecha_estudio != registro.fecha_del_informe
        ):
            errores.append(f'La trazabilidad del evento #{evento.pk} ya no es consistente.')
        linea_snapshot = evento.snapshot_json.get('linea') or {}
        if (
            _fingerprint_fila_horario_eges(evento.fila_eges) != linea_snapshot.get('fingerprint')
            or _normalizar_texto(evento.fila_eges.estado_turno) != 'informado'
            or horario_residente_por_hora_inicio_eges(evento.fila_eges)[0] != evento.horario_nuevo
        ):
            errores.append(f'La fila EGES del evento #{evento.pk} cambió; requiere revisión manual.')
        eventos_por_registro[registro.pk].append(evento)
    if errores:
        raise ValidationError('No se puede revertir el lote: ' + ' '.join(errores))

    plan = []
    for registro_id, eventos_registro in eventos_por_registro.items():
        montos_anteriores = {evento.monto_anterior for evento in eventos_registro}
        montos_nuevos = {evento.monto_nuevo for evento in eventos_registro}
        horarios_anteriores = {evento.horario_anterior for evento in eventos_registro}
        horarios_nuevos = {evento.horario_nuevo for evento in eventos_registro}
        if any(len(valores) != 1 for valores in (
            montos_anteriores, montos_nuevos, horarios_anteriores, horarios_nuevos,
        )):
            raise ValidationError(f'El historial del registro #{registro_id} no tiene snapshots coherentes.')
        registro = eventos_registro[0].registro
        plan.append({
            'registro': registro,
            'eventos': eventos_registro,
            'horario_actual': registro.horario,
            'horario_restaurado': eventos_registro[0].horario_anterior,
            'monto_actual': registro.monto_calculado,
            'monto_restaurado': eventos_registro[0].monto_anterior,
        })
    return plan


@transaction.atomic
def revertir_lote_horario_eges_residentes(*, lote_id, snapshots, usuario, motivo):
    motivo = (motivo or '').strip()
    if not motivo or len(motivo) > 2000:
        raise ValidationError('Indica un fundamento de hasta 2000 caracteres.')
    plan = preparar_reversion_horario_eges_residentes(lote_id=lote_id, usuario=usuario)
    evento_ids = [evento.pk for item in plan for evento in item['eventos']]
    sesion_ids = sorted({item['registro'].sesion_contable_id for item in plan})
    list(SesionContable.objects.select_for_update().filter(pk__in=sesion_ids).order_by('pk'))
    registro_ids = sorted(item['registro'].pk for item in plan)
    list(RegistroEstudiosPorMedico.objects.select_for_update().filter(
        pk__in=registro_ids,
    ).order_by('pk'))
    eventos_bloqueados = list(HistorialHorarioEgesResidente.objects.select_for_update().filter(
        pk__in=evento_ids,
    ).order_by('pk'))
    list(RegistroEstudio.objects.select_for_update().filter(
        pk__in=[evento.registro_estudio_id for evento in eventos_bloqueados],
    ).order_by('registro_id', 'pk'))
    list(EgesRow.objects.select_for_update().filter(
        pk__in=[evento.fila_eges_id for evento in eventos_bloqueados],
    ).order_by('pk'))
    plan_actual = preparar_reversion_horario_eges_residentes(lote_id=lote_id, usuario=usuario)
    estado = [
        [item['registro'].pk, item['horario_actual'], item['horario_restaurado'],
         str(item['monto_actual']), str(item['monto_restaurado']),
         sorted(evento.pk for evento in item['eventos'])]
        for item in plan
    ]
    estado_actual = [
        [item['registro'].pk, item['horario_actual'], item['horario_restaurado'],
         str(item['monto_actual']), str(item['monto_restaurado']),
         sorted(evento.pk for evento in item['eventos'])]
        for item in plan_actual
    ]
    if estado != estado_actual or estado != snapshots:
        raise ValidationError('El lote cambio desde el preview; no se revirtio ningun registro.')

    lote_reversion = uuid4()
    ahora = timezone.now()
    eventos_revertidos = 0
    for item in plan_actual:
        registro = item['registro']
        for evento in item['eventos']:
            HistorialHorarioEgesResidente.objects.create(
                sesion_contable_id=evento.sesion_contable_id,
                registro=registro,
                registro_estudio_id=evento.registro_estudio_id,
                batch_eges_id=evento.batch_eges_id,
                fila_eges_id=evento.fila_eges_id,
                evento_origen=evento,
                lote_id=lote_reversion,
                accion=HistorialHorarioEgesResidente.ACCION_REVERTIR,
                fecha_estudio=evento.fecha_estudio,
                tipo_atencion_eges=evento.tipo_atencion_eges,
                hora_turno_eges=evento.hora_turno_eges,
                horario_anterior=evento.horario_nuevo,
                horario_nuevo=evento.horario_anterior,
                monto_anterior=evento.monto_nuevo,
                monto_nuevo=evento.monto_anterior,
                snapshot_json={'evento_origen_id': evento.pk, 'snapshot_origen': evento.snapshot_json},
                motivo=motivo,
                realizado_por=usuario,
            )
            eventos_revertidos += 1
        registro.horario = item['horario_restaurado']
        registro.monto_calculado = item['monto_restaurado']
        registro.modificado_por = usuario
        registro.fecha_modificacion = ahora
        registro.motivo_modificacion = (
            f'Reversion de horario EGES lote {lote_id}. '
            f'{item["horario_actual"]} -> {item["horario_restaurado"]}; '
            f'monto ${item["monto_actual"]} -> ${item["monto_restaurado"]}. {motivo}'
        )
        registro.save(update_fields=[
            'horario', 'monto_calculado', 'modificado_por', 'fecha_modificacion', 'motivo_modificacion',
        ])
    return {
        'lote_id': str(lote_id),
        'lote_reversion': str(lote_reversion),
        'registros_revertidos': len(plan_actual),
        'eventos_revertidos': eventos_revertidos,
    }


def motivo_no_seleccionable_correccion_doppler(item):
    registro = item['registro']
    relaciones = list(registro.registroestudio_set.select_related('estudio').all())
    mejor = item.get('mejor_match') or {}
    if registro.anulado or registro.medico.rol != 'medico_residente':
        return 'Solo residentes con registros activos pueden usar esta correccion.'
    if not relaciones or any((rel.estudio.tipo or '').upper() != 'DOP' for rel in relaciones):
        return 'El registro debe contener exclusivamente estudios Doppler.'
    if mejor.get('horario_esperado') not in {'INTRA', 'EXTRA'}:
        return 'EGES no determina un horario INTRA/EXTRA confiable.'
    if not mejor.get('medico_ok') or not item.get('matches_practicas'):
        return 'No hay coincidencia confiable de profesional y practica en EGES.'
    return ''


def construir_plan_correccion_doppler_eges(sesion, batch, registro_ids, usar_jornadas=False):
    """Prepara el antes/despues de una seleccion sin persistir cambios."""
    ids = list(dict.fromkeys(int(registro_id) for registro_id in registro_ids))
    diagnostico = construir_preview_cruce_liquidacion_eges(
        sesion, batch, registro_ids=ids, usar_jornadas=usar_jornadas,
    )
    resultados = {item['registro'].pk: item for item in diagnostico['resultados']}
    candidatos = []
    excluidos = []
    snapshots = []
    for registro_id in ids:
        item = resultados.get(registro_id)
        if not item:
            excluidos.append({'registro_id': registro_id, 'motivo': 'No pertenece al periodo o a la sesion seleccionada.'})
            continue
        registro = item['registro']
        motivo = motivo_no_seleccionable_correccion_doppler(item)
        mejor = item.get('mejor_match') or {}
        horario_objetivo = mejor.get('horario_esperado')
        relaciones = list(registro.registroestudio_set.select_related('estudio').all())
        if motivo:
            excluidos.append({'registro_id': registro_id, 'motivo': motivo})
            continue

        horario_anterior = registro.horario
        monto_anterior = registro.monto_calculado or Decimal('0.00')
        registro.horario = horario_objetivo
        try:
            monto_nuevo = registro.calcular_monto()
        finally:
            registro.horario = horario_anterior
        if horario_anterior == horario_objetivo and monto_anterior == monto_nuevo:
            excluidos.append({'registro_id': registro_id, 'motivo': 'No hay diferencia de horario ni de monto para corregir.'})
            continue

        fila_eges = mejor.get('fila_eges')
        estudios_origen = sorted([
            [rel.pk, rel.estudio_id, rel.cantidad, rel.contexto]
            for rel in relaciones
        ])
        practicas_preview = [
            {
                'nombre': rel.estudio.nombre,
                'cantidad': rel.cantidad,
                'contexto': rel.get_contexto_display() if rel.contexto else '',
            }
            for rel in relaciones
        ]
        revision = item.get('revision_cruce_eges')
        ultima_correccion = registro.correcciones_pacs.order_by('-fecha_correccion', '-pk').values_list(
            'pk', 'fecha_correccion',
        ).first()
        snapshot = {
            'registro_id': registro.pk,
            'medico_id': registro.medico_id,
            'rol': registro.medico.rol,
            'fecha': registro.fecha_del_informe.isoformat() if registro.fecha_del_informe else None,
            'dni': registro.dni_paciente,
            'tipo_obra_social': registro.tipo_obra_social,
            'horario_anterior': horario_anterior,
            'monto_anterior': str(monto_anterior),
            'fecha_modificacion': registro.fecha_modificacion.isoformat() if registro.fecha_modificacion else None,
            'modificado_por_id': registro.modificado_por_id,
            'ultima_correccion_pacs': [
                ultima_correccion[0], ultima_correccion[1].isoformat(),
            ] if ultima_correccion else None,
            'horario_objetivo': horario_objetivo,
            'monto_nuevo': str(monto_nuevo),
            'batch_id': batch.pk,
            'fila_eges_id': fila_eges.pk,
            'hora_eges': fila_eges.hora_turno.isoformat() if fila_eges.hora_turno else None,
            'fila_eges_fingerprint': [
                fila_eges.fecha_turno.isoformat() if fila_eges.fecha_turno else None,
                fila_eges.hora_turno.isoformat() if fila_eges.hora_turno else None,
                fila_eges.hora_hasta.isoformat() if fila_eges.hora_hasta else None,
                fila_eges.dni_paciente, fila_eges.historia_clinica,
                fila_eges.practica, fila_eges.codigo_practica,
                fila_eges.medico_informante, fila_eges.medico_actuante,
                fila_eges.tipo_atencion, str(fila_eges.cantidad), fila_eges.modalidad,
                fila_eges.sub_modalidad, fila_eges.estado_turno, fila_eges.servicio,
                fila_eges.obra_social, fila_eges.es_insumo,
            ],
            'estudios': estudios_origen,
            'practicas_preview': practicas_preview,
            'usar_jornadas': bool(usar_jornadas),
            'revision_eges_id': revision.pk if revision else None,
            'revision_eges_estado': revision.estado if revision else None,
            'revision_eges_fecha': revision.fecha_revision.isoformat() if revision else None,
        }
        snapshots.append(snapshot)
        diferencia = monto_nuevo - monto_anterior
        candidatos.append({
            'registro': registro,
            'practicas': practicas_preview,
            'item': item,
            'fila_eges': fila_eges,
            'horario_anterior': horario_anterior,
            'monto_anterior': monto_anterior,
            'horario_nuevo': horario_objetivo,
            'monto_nuevo': monto_nuevo,
            'diferencia': diferencia,
            'impacto_label': 'Posible crédito' if diferencia > 0 else 'Posible débito',
            'impacto_monto': abs(diferencia),
            'snapshot': snapshot,
        })
    return {
        'candidatos': candidatos,
        'excluidos': excluidos,
        'snapshots': snapshots,
        'seleccionados': ids,
    }


def serializar_resultado_control_eges(item):
    """Snapshot estable del diagnostico EGES, sin referencias ORM."""
    return {
        'estado_cruce': item['estado'],
        'motor_horario': item.get('motor_horario', MOTOR_HORARIO_GENERAL),
        'evaluacion_jornada': item.get('evaluacion_jornada'),
        'motivos': item['motivos'],
        'practicas_liquidacion': item['practicas_liquidacion'],
        'matches_practicas': [
            {
                'liquidacion': match['liquidacion']['display'],
                'eges_practica': match['fila_eges'].practica,
                'eges_codigo': match['fila_eges'].codigo_practica,
                'eges_medico_ok': match['medico_ok'],
                'eges_rol_medico': match['rol_medico_eges'],
                'cantidad_ok': match['cantidad_ok'],
            }
            for match in item['matches_practicas']
        ],
        'liquidacion_sin_match': [
            practica['display'] for practica in item['liquidacion_sin_match']
        ],
        'eges_sin_liquidacion': [
            {
                'practica': fila.practica,
                'codigo': fila.codigo_practica,
                'hora': fila.hora_turno.isoformat() if fila.hora_turno else None,
                'informante': fila.medico_informante,
                'actuante': fila.medico_actuante,
            }
            for fila in item['eges_sin_liquidacion']
        ],
    }


@transaction.atomic
def procesar_control_eges_sesion(sesion, batch, usuario, usar_jornadas=False):
    """Calcula una vez el control completo y persiste una nueva version auditable."""
    preview = construir_preview_cruce_liquidacion_eges(
        sesion,
        batch,
        usar_jornadas=usar_jornadas,
    )
    resumen = preview['resumen']
    type(sesion).objects.select_for_update().get(pk=sesion.pk)
    ultima_version = (
        ControlEgesSesion.all_objects
        .filter(sesion_contable=sesion)
        .aggregate(max_version=Max('version'))['max_version']
        or 0
    )
    control = ControlEgesSesion.objects.create(
        sesion_contable=sesion,
        batch_eges=batch,
        version=ultima_version + 1,
        total_registros=resumen['total'],
        total_ok=resumen['ok'],
        total_advertencias=resumen['advertencia'],
        total_manuales=resumen['manual'],
        procesado_por=usuario,
    )
    estado_por_cruce = {
        'ok': ResultadoControlEgesRegistro.ESTADO_OK,
        'advertencia': ResultadoControlEgesRegistro.ESTADO_ADVERTENCIA,
        'manual': ResultadoControlEgesRegistro.ESTADO_MANUAL,
    }
    resultados_previos = {}
    ids_revisados = set()
    if usar_jornadas:
        control_previo = (
            ControlEgesSesion.objects
            .filter(sesion_contable=sesion, batch_eges=batch)
            .exclude(pk=control.pk)
            .order_by('-version')
            .first()
        )
        if control_previo:
            resultados_previos = {
                resultado.registro_id: resultado
                for resultado in control_previo.resultados.all()
            }
        ids_revisados = set(
            RevisionCruceEgesRegistro.objects
            .filter(
                sesion_contable=sesion,
                batch_eges=batch,
                registro_id__in=[item['registro'].pk for item in preview['resultados']],
            )
            .values_list('registro_id', flat=True)
        )

    resultados_nuevos = []
    for item in preview['resultados']:
        registro_id = item['registro'].pk
        previo = resultados_previos.get(registro_id)
        if usar_jornadas and registro_id in ids_revisados and previo:
            snapshot = dict(previo.snapshot_json or {})
            snapshot['control_motor_horario'] = MOTOR_HORARIO_JORNADA
            snapshot['preservado_por_revision_previa'] = True
            resultados_nuevos.append(ResultadoControlEgesRegistro(
                control=control,
                registro=item['registro'],
                estado=previo.estado,
                motivos_json=previo.motivos_json,
                snapshot_json=snapshot,
            ))
            continue

        snapshot = serializar_resultado_control_eges(item)
        snapshot['control_motor_horario'] = (
            MOTOR_HORARIO_JORNADA if usar_jornadas else MOTOR_HORARIO_GENERAL
        )
        resultados_nuevos.append(ResultadoControlEgesRegistro(
            control=control,
            registro=item['registro'],
            estado=estado_por_cruce[item['estado']],
            motivos_json=item['motivos'],
            snapshot_json=snapshot,
        ))
    ResultadoControlEgesRegistro.objects.bulk_create(resultados_nuevos)

    if usar_jornadas:
        conteos = defaultdict(int)
        for resultado in resultados_nuevos:
            conteos[resultado.estado] += 1
        control.total_ok = conteos[ResultadoControlEgesRegistro.ESTADO_OK]
        control.total_advertencias = conteos[ResultadoControlEgesRegistro.ESTADO_ADVERTENCIA]
        control.total_manuales = conteos[ResultadoControlEgesRegistro.ESTADO_MANUAL]
        control.save(update_fields=['total_ok', 'total_advertencias', 'total_manuales'])
    return control


def ultimo_control_usa_jornadas(sesion, batch):
    control = (
        ControlEgesSesion.objects
        .filter(sesion_contable=sesion, batch_eges=batch)
        .order_by('-version')
        .first()
    )
    if not control:
        return False, None
    snapshot = control.resultados.values_list('snapshot_json', flat=True).first() or {}
    motor = snapshot.get('control_motor_horario') or snapshot.get('motor_horario')
    return motor == MOTOR_HORARIO_JORNADA, control


def adjuntar_comparacion_reanalisis_jornadas(preview, sesion, batch, control_actual):
    if not control_actual:
        return preview
    control_previo = (
        ControlEgesSesion.objects
        .filter(sesion_contable=sesion, batch_eges=batch, version__lt=control_actual.version)
        .order_by('-version')
        .first()
    )
    if not control_previo:
        return preview

    anteriores = {
        resultado.registro_id: resultado
        for resultado in control_previo.resultados.all()
    }
    for item in preview['resultados']:
        anterior = anteriores.get(item['registro'].pk)
        if not anterior:
            continue
        item['comparacion_jornada'] = {
            'version_anterior': control_previo.version,
            'estado_anterior': anterior.estado.lower(),
            'motivos_anteriores': anterior.motivos_json,
            'estado_nuevo': item['estado'],
            'cambio': anterior.estado.lower() != item['estado'],
            'preservado_por_revision': bool(item.get('revision_cruce_eges')),
        }
    return preview


def resumir_control_eges_sesion(sesion):
    """Combina el control ECO persistido con el respaldo vigente de tomografia."""
    from .services_respaldo_fuentes import registros_con_respaldo_vigente
    from .services_circuito_consolidado import seleccion_vigente
    seleccion = seleccion_vigente(sesion)

    control = (
        ControlEgesSesion.objects
        .filter(sesion_contable=sesion)
        .select_related('batch_eges', 'procesado_por')
        .order_by('-version')
        .first()
    )
    tomografia_ids = set(
        sesion.practicas.filter(
            anulado=False, registroestudio__estudio__tipo='TOM',
        ).values_list('pk', flat=True)
    )
    respaldados = registros_con_respaldo_vigente(sesion) if tomografia_ids or (control and not seleccion) else set()
    resultados = list(
        control.resultados
        .filter(registro__anulado=False)
        .only('registro_id', 'estado', 'motivos_json')
    ) if control else []
    registro_ids = [resultado.registro_id for resultado in resultados]
    revisiones_por_registro = {}
    revisiones = (
        RevisionCruceEgesRegistro.objects
        .filter(registro_id__in=set(registro_ids) | tomografia_ids)
        .filter(Q(batch_eges=control.batch_eges) | Q(registro_id__in=tomografia_ids)
                if control else Q(registro_id__in=tomografia_ids))
        .order_by('registro_id', '-fecha_revision')
    )
    for revision in revisiones:
        revisiones_por_registro.setdefault(revision.registro_id, revision)

    tomografia_correccion = {
        registro_id for registro_id in tomografia_ids
        if registro_id in revisiones_por_registro
        and revisiones_por_registro[registro_id].estado == RevisionCruceEgesRegistro.ESTADO_REQUIERE_CORRECCION
    }
    tomografia_pendiente = (tomografia_ids - respaldados) | tomografia_correccion
    tomografia_adicional = tomografia_ids - set(registro_ids)
    registros_corregidos = set(
        CorreccionPacsRegistro.objects
        .filter(sesion_contable=sesion, registro_id__in=registro_ids)
        .values_list('registro_id', flat=True)
    )
    pendientes = len(tomografia_adicional & tomografia_pendiente)
    ok_vigentes = 0
    requieren_correccion = len(tomografia_adicional & tomografia_correccion)
    resueltos_excepcion = 0
    resueltos_respaldo = len(tomografia_adicional - tomografia_pendiente)
    for resultado in resultados:
        if resultado.registro_id in tomografia_pendiente:
            pendientes += 1
            requieren_correccion += resultado.registro_id in tomografia_correccion
            continue
        if resultado.estado == ResultadoControlEgesRegistro.ESTADO_OK:
            ok_vigentes += 1
            continue
        revision = revisiones_por_registro.get(resultado.registro_id)
        # Sólo sustituye la ausencia completa de EGES. No absorbe diferencias
        # de cantidad/horario, autoría, repeticiones ni correcciones solicitadas.
        if (
            resultado.registro_id in respaldados
            and resultado.motivos_json == [
                'No se encontró práctica EGES ECO para el DNI y fecha del registro.'
            ]
            and not (revision and revision.estado == RevisionCruceEgesRegistro.ESTADO_REQUIERE_CORRECCION)
        ):
            resueltos_respaldo += 1
            continue
        resuelto = bool(
            resultado.registro_id in registros_corregidos
            or (
                revision
                and revision.estado in {
                    RevisionCruceEgesRegistro.ESTADO_VALIDADO,
                    RevisionCruceEgesRegistro.ESTADO_DESCARTADO,
                }
            )
        )
        if resuelto:
            resueltos_excepcion += 1
            continue
        pendientes += 1
        if revision and revision.estado == RevisionCruceEgesRegistro.ESTADO_REQUIERE_CORRECCION:
            requieren_correccion += 1

    total_actual = _queryset_registros_cruce_eges(sesion).count()
    resumen = {
        'estado': 'COMPLETADO' if control or (tomografia_ids and not total_actual) else 'NO_REALIZADO',
        'control': control,
        'total': len(resultados) + len(tomografia_adicional),
        'ok': ok_vigentes,
        'advertencias': sum(
            1 for resultado in resultados
            if resultado.estado == ResultadoControlEgesRegistro.ESTADO_ADVERTENCIA
        ),
        'manuales': sum(
            1 for resultado in resultados
            if resultado.estado == ResultadoControlEgesRegistro.ESTADO_MANUAL
        ),
        'pendientes': pendientes,
        'requieren_correccion': requieren_correccion,
        'resueltos': ok_vigentes + resueltos_excepcion + resueltos_respaldo,
        'resueltos_respaldo': resueltos_respaldo,
        'total_tomografia': len(tomografia_ids),
        'pendientes_tomografia': len(tomografia_pendiente),
        'resueltos_tomografia': len(tomografia_ids - tomografia_pendiente),
        'desactualizado': bool(control and total_actual != len(resultados)),
    }
    from .services_circuito_consolidado import integrar_cierre
    return integrar_cierre(sesion, resumen, tomografia_ids, tomografia_pendiente, tomografia_correccion)
