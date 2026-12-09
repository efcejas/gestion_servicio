"""Respaldo de existencia/autoria: solo lectura, sin recalculo ni validacion economica."""
from collections import Counter, defaultdict
from calendar import monthrange
from itertools import chain
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json

from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import IntegrityError, connection, transaction
from django.utils.dateparse import parse_date, parse_time

from eges_import.models import EgesRow, NettermFila, ProduccionValidada
from eges_import.services_conciliacion import (
    construir_preview_conciliacion, _codigo, _paciente_clave, _texto_normalizado,
)
from eges_import.services_produccion import realizada_eges, realizada_netterm
from eges_import.services_validacion_produccion import leer_produccion_validada
from .services_eges import _tokens_nombre_medico
from .models import RegistroEstudio, SesionContable, ValidacionRespaldoFuenteRegistro


MAX_REGISTROS_RESPALDO = 10000
MODALIDADES = {'ECO': 'ECO', 'DOP': 'ECO', 'ECOCAR': 'ECO', 'TOM': 'TC',
               'RES': 'RM', 'RAD': 'RX', 'MAM': 'MAM'}
ALIAS_NOMBRE = {
    'ECO ABDOMINAL': 'ECOGRAFIA COMPLETA DE ABDOMEN',
    'ECOGRAFIA ABDOMINAL': 'ECOGRAFIA COMPLETA DE ABDOMEN',
}


def registros_con_respaldo_vigente(sesion):
    """Revalida firmas actuales; un OK guardado no es evidencia perpetua.

    Toda la línea del registro debe estar respaldada en una misma selección.
    No escribe ni certifica cantidades u horarios.
    """
    selecciones = set()
    for validacion in ValidacionRespaldoFuenteRegistro.objects.filter(
        linea_estudio__registro__sesion_contable=sesion,
        linea_estudio__registro__anulado=False,
    ).only('lotes_eges_ids', 'lotes_netterm_ids', 'snapshot_json'):
        produccion_validada_id = validacion.snapshot_json.get('produccion_validada_id')
        selecciones.add((
            tuple(sorted(validacion.lotes_eges_ids)),
            tuple(sorted(validacion.lotes_netterm_ids)),
            produccion_validada_id,
        ))
    respaldados = set()
    for eges_ids, netterm_ids, produccion_validada_id in selecciones:
        try:
            preview = construir_preview_respaldo_fuentes(
                sesion=sesion, batch_eges_ids=list(eges_ids),
                lote_netterm_ids=list(netterm_ids),
                produccion_validada_id=produccion_validada_id,
            )
        except ValidationError:
            # Una selección borrada, inválida o demasiado grande nunca libera el cierre.
            continue
        for resultado in preview['resultados']:
            if resultado['lineas'] and all(
                linea['estado'] in {'OK_EGES', 'OK_NETTERM'} and linea['validacion_persistida']
                for linea in resultado['lineas']
            ):
                respaldados.add(resultado['registro'].pk)
    return respaldados


def _nombre(valor):
    normalizado = _texto_normalizado(valor)
    return ALIAS_NOMBRE.get(normalizado, normalizado)


def _compatible(relacion, fila):
    if MODALIDADES.get(relacion.estudio.tipo) != fila['modalidad']:
        return None
    codigo = _codigo(relacion.estudio.codigo)
    if codigo and codigo.isascii() and codigo.isdigit():
        # Un codigo numerico diferente nunca se tapa con similitud de palabras.
        return 'CODIGO' if codigo == _codigo(fila['codigo']) else None
    esperado, observado = _nombre(relacion.estudio.nombre), _nombre(fila['practica'])
    return 'NOMBRE_EQUIVALENTE' if esperado and esperado == observado else None


def _medico_coincide(medico, nombres):
    esperado = _tokens_nombre_medico(f'{medico.last_name} {medico.first_name}')
    # Exigir nombre y apellido; las columnas admitidas dependen de la fuente.
    return len(esperado) >= 2 and all((medico.last_name, medico.first_name)) and any(
        esperado.issubset(_tokens_nombre_medico(nombre)) for nombre in nombres
    )


def _nombres_netterm(origen):
    informante, tecnico = origen.get('informante'), origen.get('tecnico')
    return (informante, tecnico) if tecnico else (informante,)


def _autoria_observada(medico, fila):
    nombres = fila['nombres']
    datos = {'origen': fila['origen'], 'fila_id': fila['id'], 'nombres': list(nombres)}
    if fila['origen'] == 'NETTERM':
        # Conservar las firmas previas si la coincidencia ya se acreditaba por
        # informante. Incluir técnico en la firma sólo cuando lo usamos.
        datos['nombres'] = list(nombres[:1])
        if not _medico_coincide(medico, nombres[:1]) and _medico_coincide(medico, nombres[1:]):
            datos.update(nombres=list(nombres), rol_coincidente='tecnico')
    return datos


def _cantidad_positiva(valor):
    try:
        cantidad = Decimal(str(valor))
        return cantidad.is_finite() and cantidad > 0
    except (InvalidOperation, TypeError, ValueError):
        return False


def _snapshot_linea_respaldo(
    sesion, registro, relacion, linea, firma_fuentes, version_reglas,
    produccion_validada_id=None,
):
    estudio = relacion.estudio
    snapshot = {
        'version_reglas': version_reglas,
        'firma_fuentes': firma_fuentes,
        'produccion_validada_id': produccion_validada_id,
        'sesion_id': sesion.pk,
        'registro_id': registro.pk,
        'linea_id': relacion.pk,
        'profesional_id': registro.medico_id,
        'profesional_nombre': {
            'nombre': registro.medico.first_name,
            'apellido': registro.medico.last_name,
        },
        'paciente_clave': _paciente_clave(registro.dni_paciente),
        'fecha_del_informe': registro.fecha_del_informe,
        'estudio': {
            'id': estudio.pk,
            'tipo': estudio.tipo,
            'codigo': estudio.codigo,
            'nombre': estudio.nombre,
            'cantidad_declarada': relacion.cantidad,
            'cantidad_liquidable': relacion.cantidad_liquidable,
        },
        'estado_respaldo': linea['estado'],
        'evidencia': linea['evidencia'],
        'autoria_fuentes': linea.get('autoria_fuentes', []),
    }
    serializado = json.dumps(
        snapshot, ensure_ascii=False, sort_keys=True, separators=(',', ':'), default=str,
    )
    return hashlib.sha256(serializado.encode('utf-8')).hexdigest(), json.loads(serializado)


def _practicas_para_pacientes(produccion, claves):
    """Proyectar sólo las prácticas candidatas del JSON inmutable en la base."""
    if not claves:
        return []
    tabla = connection.ops.quote_name(ProduccionValidada._meta.db_table)
    if connection.vendor == 'postgresql':
        consulta = f"""
            SELECT practica::text FROM {tabla} p,
                jsonb_array_elements(p.resultado_json->'practicas') practica
            WHERE p.id = %s AND (practica #>> '{{fila,paciente_clave}}' = ANY(%s)
                OR practica #>> '{{netterm,paciente_clave}}' = ANY(%s))
        """
        parametros = [produccion.pk, list(claves), list(claves)]
    elif connection.vendor == 'sqlite':
        consulta = f"""
            SELECT practica.value FROM {tabla} p,
                json_each(p.resultado_json, '$.practicas') practica
            WHERE p.id = %s AND (json_extract(practica.value, '$.fila.paciente_clave')
                IN (SELECT value FROM json_each(%s)) OR json_extract(practica.value, '$.netterm.paciente_clave')
                IN (SELECT value FROM json_each(%s)))
        """
        pacientes = json.dumps(list(claves))
        parametros = [produccion.pk, pacientes, pacientes]
    else:
        raise ValidationError('La base no admite la consulta focalizada de producción.')
    with connection.cursor() as cursor:
        cursor.execute(consulta, parametros)
        practicas = [json.loads(fila[0]) for fila in cursor]
    for item in practicas:
        item['fecha_produccion'] = parse_date(item['fecha_produccion'])
        if item['fila'].get('hora_turno'):
            item['fila']['hora_turno'] = parse_time(item['fila']['hora_turno'])
    return practicas


def construir_preview_respaldo_fuentes(
    *, sesion, batch_eges_ids=None, lote_netterm_ids=None, filtros=None,
    produccion_validada_id=None, profesional_id=None, registro_id=None,
):
    desde = date(sesion.año, sesion.mes, 1)
    hasta = date(sesion.año, sesion.mes, monthrange(sesion.año, sesion.mes)[1])
    registros_qs = sesion.practicas.filter(anulado=False).select_related('medico').prefetch_related(
        'registroestudio_set__estudio',
    ).order_by('fecha_del_informe', 'pk')
    if registros_qs.count() > MAX_REGISTROS_RESPALDO:
        raise ValidationError('La sesión supera el límite de 10000 registros para este respaldo.')
    focalizado = profesional_id is not None or registro_id is not None
    objetivos = registros_qs
    if profesional_id is not None:
        objetivos = objetivos.filter(medico_id=profesional_id)
    if registro_id is not None:
        objetivos = objetivos.filter(pk=registro_id)
    registros = list(objetivos)
    competidores = []
    if focalizado:
        # La unicidad depende de paciente normalizado, fecha y práctica, aun
        # cuando otro profesional declare el DNI con puntos o ceros iniciales.
        claves = {(_paciente_clave(r.dni_paciente), r.fecha_del_informe) for r in registros}
        ids = {r.pk for r in registros}
        fechas = {fecha for clave, fecha in claves if clave}
        candidatos = sesion.practicas.filter(anulado=False, fecha_del_informe__in=fechas).order_by().values_list(
            'pk', 'dni_paciente', 'fecha_del_informe').iterator()
        otros = [pk for pk, dni, fecha in candidatos if pk not in ids and (_paciente_clave(dni), fecha) in claves]
        competidores = registros_qs.filter(pk__in=otros)
    produccion_validada = None
    if produccion_validada_id:
        try:
            producciones = ProduccionValidada.objects.all()
            if focalizado:
                producciones = producciones.defer('resultado_json', 'decisiones_json')
            produccion_validada = producciones.get(pk=produccion_validada_id)
        except (ProduccionValidada.DoesNotExist, TypeError, ValueError):
            raise ValidationError('La producción consolidada seleccionada no existe.') from None
        batch_eges_ids = produccion_validada.lotes_eges_ids
        lote_netterm_ids = produccion_validada.lotes_netterm_ids
        if (produccion_validada.fecha_hasta < desde
                or produccion_validada.fecha_desde > hasta):
            raise ValidationError('La consolidación seleccionada no cubre el período de la sesión.')
    if not batch_eges_ids and not lote_netterm_ids:
        raise ValidationError('Seleccioná al menos un lote o una consolidación.')

    indice = defaultdict(list)
    if produccion_validada:
        fuente = (_practicas_para_pacientes(produccion_validada, {k for k, _ in claves if k}) if focalizado
                  else leer_produccion_validada(produccion_validada)['practicas'])
        practicas = [
            item for item in fuente
            if desde <= item['fecha_produccion'] <= hasta
        ]
        eg_datos = {
            item['fila']['id']: item['fila']
            for item in practicas if 'fecha_turno' in item['fila']
        }
        nt_ids = {
            (item.get('netterm') or item['fila'])['id']
            for item in practicas if item.get('netterm') or 'fecha_pedido' in item['fila']
        }
        eg_medicos = {
            fila.pk: (fila.medico_informante, fila.medico_actuante)
            for fila in EgesRow.objects.filter(pk__in=eg_datos).only(
                'pk', 'medico_informante', 'medico_actuante',
            )
        }
        nt_medicos = {
            fila.pk: _nombres_netterm(fila.normalizados_json)
            for fila in NettermFila.objects.filter(pk__in=nt_ids).only('pk', 'normalizados_json')
        }
        for item in practicas:
            fila = item['fila']
            fecha = item['fecha_produccion']
            if 'fecha_turno' in fila and item['fuente'] == 'EGES':
                indice[(fila['paciente_clave'], fecha)].append({
                    **fila, 'origen': 'EGES', 'nombres': eg_medicos.get(fila['id'], (None, None)),
                    'realizada': True, 'bloqueada': False,
                    'eges_vinculado': fila['id'],
                })
            netterm = item.get('netterm')
            if not netterm and 'fecha_pedido' in fila:
                netterm = fila
            if netterm:
                modalidad = netterm['modalidad']
                if modalidad in {'ECO_GENERAL', 'DOP', 'ECOCAR'}:
                    modalidad = 'ECO'
                indice[(netterm['paciente_clave'], fecha)].append({
                    **netterm, 'modalidad': modalidad, 'origen': 'NETTERM',
                    'nombres': nt_medicos.get(netterm['id'], (None,)),
                    'realizada': True, 'bloqueada': False,
                    'eges_vinculado': fila['id'] if 'fecha_turno' in fila else None,
                })
        firma_fuentes = produccion_validada.firma
    else:
        preview = construir_preview_conciliacion(
            batch_eges_ids=batch_eges_ids, lote_netterm_ids=lote_netterm_ids,
        )
        eg_datos = {f['id']: f for caso in preview['resultados'] for f in caso['eges']}
        nt_casos = {c['netterm']['id']: c for c in preview['resultados'] if c['netterm']}
        eg_medicos = {f.pk: (f.medico_informante, f.medico_actuante)
                      for f in EgesRow.objects.filter(pk__in=eg_datos).only('pk', 'medico_informante', 'medico_actuante')}
        nt_medicos = {f.pk: _nombres_netterm(f.normalizados_json)
                      for f in NettermFila.objects.filter(pk__in=nt_casos).only('pk', 'normalizados_json')}
        fechas_realizacion = {
            caso['eges'][0]['id']: caso['netterm']['fecha_realizacion']
            for caso in nt_casos.values()
            if caso['identidad_coincidente'] and not caso['contradiccion_anulacion']
            and not caso['netterm']['vigencia_incierta']
            and realizada_netterm(caso['netterm']) and caso['netterm']['fecha_realizacion']
        }
        for fila in eg_datos.values():
            fecha = fechas_realizacion.get(fila['id'], fila['fecha_turno'])
            if not fecha or not desde <= fecha <= hasta:
                continue
            indice[(fila['paciente_clave'], fecha)].append({
                **fila, 'origen': 'EGES', 'nombres': eg_medicos[fila['id']],
                'realizada': realizada_eges(fila) and _texto_normalizado(fila['estado']) == 'INFORMADO',
                'bloqueada': _texto_normalizado(fila['estado']) in {'ANULADO', 'CANCELADO'},
                'eges_vinculado': fila['id'],
            })
        for caso in nt_casos.values():
            fila = caso['netterm']
            fecha = fila['fecha_realizacion']
            if not fecha or not desde <= fecha <= hasta:
                continue
            modalidad = 'ECO' if fila['modalidad'] in {'ECO_GENERAL', 'DOP', 'ECOCAR'} else fila['modalidad']
            indice[(fila['paciente_clave'], fecha)].append({
                **fila, 'modalidad': modalidad, 'origen': 'NETTERM', 'nombres': nt_medicos[fila['id']],
                'realizada': realizada_netterm(fila) and fila['estado'] == 'DEFINITIVO',
                'bloqueada': (fila['vigencia_incierta'] or fila['anulado'] or caso['contradiccion_anulacion']
                              or caso['estado'] == 'AMBIGUO'
                              or (caso['estado'] == 'CONFLICTO' and not caso['identidad_coincidente'])),
                'eges_vinculado': caso['eges'][0]['id'] if caso['identidad_coincidente'] else None,
            })
        firma_fuentes = preview['firma_snapshot']
    candidatos, usuarios_evidencia = {}, defaultdict(set)
    version_reglas = (
        'RESPALDO_CONSOLIDADO_AUTORIA_V2'
        if produccion_validada
        else 'RESPALDO_REALIZADO_AUTORIA_V3'
    )
    for registro in chain(registros, competidores):
        clave = _paciente_clave(registro.dni_paciente)
        for relacion in registro.registroestudio_set.all():
            posibles = []
            if clave:
                for fila in indice.get((clave, registro.fecha_del_informe), []):
                    metodo = _compatible(relacion, fila)
                    if metodo:
                        posibles.append((fila, metodo))
                        usuarios_evidencia[(fila['origen'], fila['id'])].add(relacion.pk)
            candidatos[relacion.pk] = posibles
    resultados = []
    for registro in registros:
        lineas = []
        for relacion in registro.registroestudio_set.all():
            posibles = candidatos[relacion.pk]
            eges = [(f, m) for f, m in posibles if f['origen'] == 'EGES']
            netterm = [(f, m) for f, m in posibles if f['origen'] == 'NETTERM']
            # EGES conserva prioridad. Netterm no levanta una contradiccion EGES
            # de identidad/autoria; complementa su ausencia o falta de realizacion.
            preferidos = eges or netterm
            if len(eges) == 1:
                principal = eges[0][0]
                complemento = [(f, m) for f, m in netterm if f['eges_vinculado'] == principal['id']]
                if (not principal['bloqueada'] and not principal['realizada']
                        and _medico_coincide(registro.medico, principal['nombres'])
                        and len(usuarios_evidencia[('EGES', principal['id'])]) == 1):
                    if complemento:
                        preferidos = complemento
            estado, fuente, motivos, evidencia = 'SIN_RESPALDO', None, [], []
            reafirmado = False
            puede_confirmar_autoria_eges = False
            if preferidos:
                estado = 'REVISAR'
                if len(preferidos) != 1:
                    motivos.append('Hay varias prácticas posibles; no se elige una repetición arbitrariamente.')
                else:
                    fila, metodo = preferidos[0]
                    medico_ok = _medico_coincide(registro.medico, fila['nombres'])
                    libre = len(usuarios_evidencia[(fila['origen'], fila['id'])]) == 1
                    if not libre:
                        motivos.append('La misma evidencia es candidata para más de una línea profesional.')
                    if fila['bloqueada']:
                        motivos.append('El origen tiene anulación, ambigüedad, vigencia incierta o identidad contradictoria.')
                    if not medico_ok:
                        motivos.append('El informante o técnico de Netterm no acredita inequívocamente al profesional.'
                            if fila['origen'] == 'NETTERM' else 'El informante/actuante no acredita inequívocamente al profesional.')
                    if not fila['realizada']:
                        motivos.append('La realización no está confirmada por el origen.')
                    if libre and not fila['bloqueada'] and medico_ok and fila['realizada']:
                        fuente = fila['origen']
                        estado = f'OK_{fuente}'
                        evidencia = [{'origen': fuente, 'fila_id': fila['id'], 'metodo': metodo}]
                        if fuente == 'EGES':
                            complementos = [f for f, _ in netterm if f['eges_vinculado'] == fila['id']
                                            and not f['bloqueada'] and f['realizada']]
                            reafirmado = len(complementos) == 1
                            if reafirmado:
                                evidencia.append({'origen': 'NETTERM', 'fila_id': complementos[0]['id'], 'metodo': 'CORRESPONDENCIA_ORIGEN'})
                            if any(not _medico_coincide(registro.medico, f['nombres']) for f in complementos):
                                estado, fuente, reafirmado = 'REVISAR', None, False
                                motivos.append('Netterm no coincide en informante ni en técnico; revisá la autoría antes de confirmar el respaldo.')
                                puede_confirmar_autoria_eges = (relacion.estudio.tipo in {'ECO', 'DOP', 'ECOCAR'}
                                    and len(complementos) == 1 and _cantidad_positiva(fila.get('cantidad')))
            else:
                motivos.append('Sin correspondencia inequívoca por DNI, fecha y código o nombre equivalente.')
            # La firma incluye también la autoría observada. Una consolidación
            # conserva las prácticas, pero no debe perpetuar un OK si cambia
            # posteriormente el profesional de las fuentes o de la cuenta.
            autoria_fuentes = [
                _autoria_observada(registro.medico, fila)
                for fila, _ in sorted(posibles, key=lambda item: (item[0]['origen'], item[0]['id']))
            ]
            netterm_resolucion_jefatura = None
            if (
                    produccion_validada
                    and len(netterm) == 1
                    and relacion.cantidad == 1
                    and netterm[0][0]['realizada']
                    and not netterm[0][0]['bloqueada']
                    and len(usuarios_evidencia[('NETTERM', netterm[0][0]['id'])]) == 1
                    and not _medico_coincide(registro.medico, netterm[0][0]['nombres'])
            ):
                fila_nt = netterm[0][0]
                netterm_resolucion_jefatura = {
                    'fila_id': fila_nt['id'],
                    'lote_id': fila_nt['lote_id'],
                    'practica': fila_nt['practica'],
                    'codigo': fila_nt.get('codigo'),
                    'pedido': fila_nt.get('pedido', ''),
                    'fecha_realizacion': fila_nt.get('fecha_realizacion'),
                    'relacion_id': relacion.pk,
                }
            lineas.append({
                'relacion_id': relacion.pk, 'practica': relacion.estudio.nombre,
                'cantidad_declarada': relacion.cantidad, 'estado': estado, 'fuente': fuente,
                'reafirmado_netterm': reafirmado, 'motivos': motivos, 'evidencia': evidencia,
                'autoria_fuentes': autoria_fuentes,
                'netterm_resolucion_jefatura': netterm_resolucion_jefatura,
                'puede_confirmar_autoria_eges': puede_confirmar_autoria_eges,
                'cantidad_economica_validada': False, 'horario_economico_validado': False,
            })
            firma_validacion, snapshot_validacion = _snapshot_linea_respaldo(
                sesion, registro, relacion, lineas[-1], firma_fuentes, version_reglas,
                produccion_validada.pk if produccion_validada else None,
            )
            lineas[-1]['firma_validacion'] = firma_validacion
            lineas[-1]['snapshot_validacion'] = snapshot_validacion
            # Una aprobación manual anterior puede seguir siendo válida cuando
            # esta regla nueva encuentra al registrante en técnico. Revalidar
            # contra la misma evidencia original, sin reescribir el historial.
            if (fuente == 'EGES' and reafirmado and len(complementos) == 1
                    and not _medico_coincide(registro.medico, complementos[0]['nombres'][:1])
                    and any(a.get('rol_coincidente') == 'tecnico' for a in autoria_fuentes)):
                autoria_anterior = [{k: v for k, v in a.items() if k != 'rol_coincidente'} for a in autoria_fuentes]
                for a in autoria_anterior:
                    if a['origen'] == 'NETTERM':
                        a['nombres'] = a['nombres'][:1]
                firma_anterior, _ = _snapshot_linea_respaldo(sesion, registro, relacion,
                    {**lineas[-1], 'estado': 'REVISAR', 'autoria_fuentes': autoria_anterior},
                    firma_fuentes, version_reglas, produccion_validada.pk if produccion_validada else None)
                lineas[-1]['firma_autoria_anterior'] = firma_anterior
        ok = sum(l['estado'].startswith('OK_') for l in lineas)
        estado = ('OK_RESPALDO' if lineas and ok == len(lineas) else 'PARCIAL' if ok
                  else 'REVISAR' if any(l['estado'] == 'REVISAR' for l in lineas) else 'SIN_RESPALDO')
        resultados.append({'registro': registro, 'estado_respaldo': estado, 'lineas': lineas})
    lineas_por_clave = {
        (linea['relacion_id'], linea['firma_validacion']): linea
        for resultado in resultados for linea in resultado['lineas']
    }
    firmas_anteriores = {(linea['relacion_id'], linea['firma_autoria_anterior']): linea
        for resultado in resultados for linea in resultado['lineas'] if linea.get('firma_autoria_anterior')}
    if lineas_por_clave:
        validaciones = ValidacionRespaldoFuenteRegistro.objects.filter(
            linea_estudio_id__in={linea_id for linea_id, _ in lineas_por_clave},
            firma_fuentes=firma_fuentes,
        ).select_related('validado_por')
        for validacion in validaciones:
            clave = (validacion.linea_estudio_id, validacion.firma_snapshot)
            linea = lineas_por_clave.get(clave)
            anterior = linea is None and clave in firmas_anteriores
            if anterior:
                linea = firmas_anteriores[clave]
            if linea:
                if linea.get('validacion_persistida'):
                    continue
                resolucion = validacion.snapshot_json.get('resolucion_autoria', {})
                manual_valida = (resolucion.get('tipo') == 'EGES_VERIFICADO_DISCREPANCIA_NETTERM'
                                 and bool(resolucion.get('motivo')))
                if anterior and not manual_valida:
                    continue
                if resolucion and not linea['puede_confirmar_autoria_eges'] and not anterior:
                    continue
                linea['validacion_persistida'] = validacion
                if (linea['puede_confirmar_autoria_eges'] or anterior) and manual_valida:
                    # La firma sigue siendo la de la evidencia original en
                    # conflicto. Nunca se reescribe el informante de la fuente.
                    linea.update(estado='OK_EGES', fuente='EGES', reafirmado_netterm=False,
                                 resolucion_autoria=resolucion,
                                 evidencia=validacion.evidencia_json,
                                 motivos=['La diferencia de informante en Netterm fue revisada; se conserva en el historial.'])
    for linea in lineas_por_clave.values():
        linea.setdefault('validacion_persistida', None)
    for resultado in resultados:
        lineas = resultado['lineas']
        ok = sum(linea['estado'].startswith('OK_') for linea in lineas)
        resultado['estado_respaldo'] = ('OK_RESPALDO' if lineas and ok == len(lineas) else 'PARCIAL' if ok
            else 'REVISAR' if any(linea['estado'] == 'REVISAR' for linea in lineas) else 'SIN_RESPALDO')
    if produccion_validada:
        from .services_revision_respaldo import resolucion_respaldo_vigente
        from .models import ResolucionRespaldoRegistro
        relaciones = {
            relacion.pk: relacion
            for resultado in resultados
            for relacion in resultado['registro'].registroestudio_set.all()
        }
        resoluciones = ResolucionRespaldoRegistro.objects.filter(
            linea_estudio_id__in=relaciones,
            produccion=produccion_validada,
        ).select_related('resolvio_por').order_by('-fecha_resolucion', '-pk')
        resolucion_por_linea = {}
        for resolucion in resoluciones:
            resolucion_por_linea.setdefault(resolucion.linea_estudio_id, resolucion)
        for resultado in resultados:
            for linea in resultado['lineas']:
                resolucion = resolucion_por_linea.get(linea['relacion_id'])
                relacion = relaciones.get(linea['relacion_id'])
                if not resolucion or not resolucion_respaldo_vigente(
                        resolucion, resultado['registro'], relacion):
                    continue
                linea.update(
                    estado=f"OK_{resolucion.fuente}",
                    fuente=resolucion.fuente,
                    evidencia=[{
                        'origen': resolucion.fuente,
                        'fila_id': resolucion.fila_id,
                        'metodo': 'RESOLUCION_JEFATURA_CONSOLIDADA',
                    }],
                    motivos=[
                        'Resuelto por jefatura con una fila EGES incluida en la consolidación.'
                    ],
                    resolucion_jefatura=resolucion,
                    validacion_persistida={
                        'resolucion_id': resolucion.pk,
                        'fecha_validacion': resolucion.fecha_resolucion,
                        'validado_por': resolucion.resolvio_por,
                    },
                )
            lineas = resultado['lineas']
            ok = sum(linea['estado'].startswith('OK_') for linea in lineas)
            resultado['estado_respaldo'] = (
                'OK_RESPALDO' if lineas and ok == len(lineas)
                else 'PARCIAL' if ok
                else 'REVISAR' if any(linea['estado'] == 'REVISAR' for linea in lineas)
                else 'SIN_RESPALDO'
            )
    filtros = filtros or {}
    # Estos filtros afectan solo la presentacion, nunca la unicidad de la evidencia.
    if filtros.get('profesional'):
        resultados = [r for r in resultados if str(r['registro'].medico_id) == str(filtros['profesional'])]
    busqueda = str(filtros.get('q', '') or '').strip()
    if busqueda:
        import unicodedata
        def normalizar(valor):
            return ''.join(
                caracter for caracter in unicodedata.normalize('NFD', str(valor).casefold())
                if not unicodedata.combining(caracter)
            )
        palabras = normalizar(busqueda).split()
        resultados = [
            resultado for resultado in resultados
            if all(
                palabra in normalizar(' '.join((
                    str(resultado['registro'].pk),
                    resultado['registro'].dni_paciente,
                    resultado['registro'].apellido_paciente,
                    resultado['registro'].nombre_paciente,
                    resultado['registro'].medico.get_full_name(),
                    ' '.join(linea['practica'] for linea in resultado['lineas']),
                )))
                for palabra in palabras
            )
        ]
    if filtros.get('estado_respaldo'):
        resultados = [r for r in resultados if r['estado_respaldo'] == filtros['estado_respaldo']]
    confirmacion = filtros.get('confirmacion', 'todas')
    if confirmacion in {'pendientes', 'confirmadas'}:
        filtrados = []
        for resultado in resultados:
            lineas = [linea for linea in resultado['lineas']
                      if bool(linea['validacion_persistida']) == (confirmacion == 'confirmadas')]
            if lineas:
                filtrados.append({**resultado, 'lineas': lineas})
        resultados = filtrados
    resumen = Counter(r['estado_respaldo'] for r in resultados)
    return {
        'version_reglas': version_reglas, 'sesion': sesion, 'resultados': resultados,
        'resumen': dict(resumen), 'total': len(resultados), 'modifica_valores_economicos': False,
        'firma_fuentes': firma_fuentes,
        'produccion_validada_id': produccion_validada.pk if produccion_validada else None,
        'batch_eges_ids': list(batch_eges_ids or []),
        'lote_netterm_ids': list(lote_netterm_ids or []),
    }


def registrar_validacion_respaldo_fuente(
    *, sesion, linea_id, batch_eges_ids, lote_netterm_ids, firma_esperada, usuario,
    produccion_validada_id=None, motivo_autoria=None,
):
    if motivo_autoria is not None:
        if not usuario.is_active or not (usuario.is_superuser or usuario.rol == 'jefe_servicio'):
            raise ValidationError('La confirmación de autoría requiere jefatura o superusuario.')
        motivo_autoria = str(motivo_autoria).strip()
        if not motivo_autoria or len(motivo_autoria) > 2000:
            raise ValidationError('Indicá cómo verificaste el informe y la autoría, hasta 2000 caracteres.')
    try:
        linea_id = int(linea_id)
    except (TypeError, ValueError):
        raise ValidationError('La línea profesional indicada no es válida.') from None
    if not isinstance(firma_esperada, str) or len(firma_esperada) != 64:
        raise ValidationError('La firma del respaldo no es válida; vuelve a cargar la consulta.')

    try:
        with transaction.atomic():
            if motivo_autoria is not None:
                sesion_actual = SesionContable.objects.select_for_update().get(pk=sesion.pk)
                if sesion_actual.estado not in {'ABIERTA', 'REVISION'}:
                    raise ValidationError('La sesión debe estar abierta o en revisión para confirmar esta autoría.')
            relacion = RegistroEstudio.objects.select_for_update().filter(
                pk=linea_id,
                registro__sesion_contable=sesion,
                registro__anulado=False,
            ).select_related('registro', 'estudio').first()
            if relacion is None:
                raise ValidationError('La línea profesional ya no pertenece a esta sesión.')
            preview = construir_preview_respaldo_fuentes(
                sesion=sesion,
                batch_eges_ids=batch_eges_ids,
                lote_netterm_ids=lote_netterm_ids,
                produccion_validada_id=produccion_validada_id,
            )
            linea = next((
                linea
                for resultado in preview['resultados']
                for linea in resultado['lineas']
                if linea['relacion_id'] == relacion.pk
            ), None)
            if linea is None:
                raise ValidationError('La línea ya no tiene respaldo inequívoco para validar.')
            if linea['firma_validacion'] != firma_esperada:
                raise ValidationError('Las fuentes o el registro cambiaron; vuelve a cargar el preview.')
            if motivo_autoria is not None:
                if not linea['puede_confirmar_autoria_eges']:
                    raise ValidationError('Este caso no permite confirmar autoría con EGES; revisá las otras discrepancias.')
                linea = {**linea, 'evidencia': [item for item in linea['evidencia'] if item['origen'] == 'EGES'],
                         'snapshot_validacion': {**linea['snapshot_validacion'], 'resolucion_autoria': {
                             'tipo': 'EGES_VERIFICADO_DISCREPANCIA_NETTERM', 'motivo': motivo_autoria,
                             'estado_original': 'REVISAR',
                             'motivos_originales': linea['motivos'],
                         }}}
            elif linea['estado'] not in {'OK_EGES', 'OK_NETTERM'}:
                raise ValidationError('La línea ya no tiene respaldo inequívoco para validar.')
            validacion, creada = _persistir_validacion_respaldo(relacion, linea, preview, usuario)
            return validacion, creada
    except IntegrityError:
        validacion = ValidacionRespaldoFuenteRegistro.objects.filter(
            linea_estudio_id=linea_id,
            firma_snapshot=firma_esperada,
        ).first()
        if validacion:
            return validacion, False
        raise ValidationError('La validación cambió en paralelo; vuelve a cargar el preview.') from None


def _persistir_validacion_respaldo(relacion, linea, preview, usuario):
    return ValidacionRespaldoFuenteRegistro.objects.get_or_create(
        linea_estudio=relacion,
        firma_snapshot=linea['firma_validacion'],
        defaults={
            'firma_fuentes': preview['firma_fuentes'],
            'version_reglas': preview['version_reglas'],
            'lotes_eges_ids': preview['batch_eges_ids'],
            'lotes_netterm_ids': preview['lote_netterm_ids'],
            'evidencia_json': linea['evidencia'],
            'snapshot_json': linea['snapshot_validacion'],
            'validado_por': usuario,
        },
    )


def registrar_validaciones_respaldo_fuentes(
    *, sesion, linea_ids, batch_eges_ids, lote_netterm_ids, firma_fuentes_esperada,
    pagina, filtros=None, usuario, produccion_validada_id=None,
):
    try:
        ids = [int(value) for value in linea_ids]
        pagina = int(pagina)
    except (TypeError, ValueError):
        raise ValidationError('La selección de líneas no es válida.') from None
    if not ids or len(ids) != len(set(ids)):
        raise ValidationError('Selecciona al menos una línea, sin repetir, de esta página.')
    if pagina < 1:
        raise ValidationError('La página seleccionada no es válida.')

    creadas = 0
    existentes = 0
    try:
        with transaction.atomic():
            relaciones_bloqueadas = list(RegistroEstudio.objects.select_for_update().filter(
                pk__in=ids,
                registro__sesion_contable=sesion,
                registro__anulado=False,
            ).values_list('pk', flat=True))
            if len(relaciones_bloqueadas) != len(ids):
                raise ValidationError('Una o más líneas ya no pertenecen a esta sesión.')
            relaciones_por_id = {
                relacion.pk: relacion
                for relacion in RegistroEstudio.objects.filter(pk__in=relaciones_bloqueadas).select_related(
                    'registro', 'estudio',
                )
            }
            preview = construir_preview_respaldo_fuentes(
                sesion=sesion,
                batch_eges_ids=batch_eges_ids,
                lote_netterm_ids=lote_netterm_ids,
                filtros=filtros,
                produccion_validada_id=produccion_validada_id,
            )
            if preview['firma_fuentes'] != firma_fuentes_esperada:
                raise ValidationError('Las fuentes cambiaron; vuelve a cargar el preview antes de confirmar.')
            pagina_actual = Paginator(preview['resultados'], 50).get_page(pagina)
            lineas_visibles = {
                linea['relacion_id']: linea
                for resultado in pagina_actual.object_list
                for linea in resultado['lineas']
            }
            if any(linea_id not in lineas_visibles for linea_id in ids):
                raise ValidationError('La selección contiene líneas que no están visibles en esta página.')
            if any(lineas_visibles[linea_id]['estado'] not in {'OK_EGES', 'OK_NETTERM'} for linea_id in ids):
                raise ValidationError('Solo se pueden confirmar líneas con OK inequívoco de respaldo.')
            for linea_id in ids:
                _, creada = _persistir_validacion_respaldo(
                    relaciones_por_id[linea_id], lineas_visibles[linea_id], preview, usuario,
                )
                creadas += int(creada)
                existentes += int(not creada)
    except IntegrityError:
        raise ValidationError('Una o más líneas se confirmaron en paralelo; vuelve a cargar la página.') from None
    return {'creadas': creadas, 'existentes': existentes, 'total': len(ids)}
