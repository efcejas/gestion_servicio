"""Retiro trazable: quita fuentes del uso vigente, no destruye historial ni pagos."""
import hashlib
import json

from django.core.exceptions import ValidationError
from django.db import transaction

from .models import ConciliacionRevision, ImportBatch, NettermLote, ProduccionValidada, RetiroFuente


def _modelo(origen):
    if origen not in {'EGES', 'NETTERM'}:
        raise ValidationError('Origen inválido.')
    return ImportBatch if origen == 'EGES' else NettermLote


def _permiso(usuario):
    if not usuario.is_authenticated or not usuario.is_superuser:
        raise ValidationError('Solo el superusuario puede retirar fuentes.')


def preparar_retiro(*, origen, fuente_id, usuario):
    _permiso(usuario)
    fuente = _modelo(origen).all_objects.get(pk=fuente_id)
    if fuente.retirado:
        raise ValidationError('La fuente ya fue retirada.')
    from liquidacion.models import (AjusteHorarioConsolidado, ControlEgesSesion, HistorialHorarioEgesResidente,
                                   RevisionCruceEgesRegistro, ValidacionRespaldoFuenteRegistro)
    from liquidacion.services_eges import preparar_reversion_horario_eges_residentes
    from liquidacion.services_horario_consolidado import validar_reversion_consolidada
    campo = 'lotes_eges_ids' if origen == 'EGES' else 'lotes_netterm_ids'
    producciones = [p.pk for p in ProduccionValidada.objects.all() if fuente.pk in getattr(p, campo)]
    respaldos = [v.pk for v in ValidacionRespaldoFuenteRegistro.objects.all() if fuente.pk in getattr(v, campo)]
    conciliaciones = list(ConciliacionRevision.objects.filter(
        **({'batch_eges_id': fuente.pk} if origen == 'EGES' else {'fila_netterm__lote_id': fuente.pk})
    ).values_list('pk', flat=True))
    controles = list(ControlEgesSesion.all_objects.filter(batch_eges_id=fuente.pk).values_list('pk', flat=True)) if origen == 'EGES' else []
    revisiones = list(RevisionCruceEgesRegistro.all_objects.filter(batch_eges_id=fuente.pk).values_list('pk', flat=True)) if origen == 'EGES' else []
    ajustes = list(AjusteHorarioConsolidado.objects.filter(produccion_id__in=producciones, revertido=False)
                   .select_related('registro__sesion_contable'))
    reversiones, corregir, errores = [], [], []
    for ajuste in ajustes:
        registro = ajuste.registro
        if registro.sesion_contable.estado not in {'ABIERTA', 'REVISION'}:
            corregir.append(registro.sesion_contable_id)
        else:
            try:
                validar_reversion_consolidada(ajuste, registro)
            except ValidationError:
                errores.append(f'El ajuste consolidado {ajuste.pk} cambió; requiere revisión antes del retiro.')
            else:
                reversiones.append(ajuste.pk)
    lotes_eges = []
    if origen == 'EGES':
        eventos = HistorialHorarioEgesResidente.objects.filter(batch_eges_id=fuente.pk, accion='APLICAR',
                                                               reversiones__isnull=True)
        for lote_id in eventos.values_list('lote_id', flat=True).distinct():
            grupo = eventos.filter(lote_id=lote_id).select_related('registro__sesion_contable')
            if any(e.registro.sesion_contable.estado not in {'ABIERTA', 'REVISION'} for e in grupo):
                corregir.extend(e.sesion_contable_id for e in grupo)
                continue
            try:
                plan = preparar_reversion_horario_eges_residentes(lote_id=lote_id, usuario=usuario)
            except ValidationError as error:
                errores.extend(error.messages)
            else:
                lotes_eges.append({'lote_id': str(lote_id), 'snapshots': [
                    [p['registro'].pk, p['horario_actual'], p['horario_restaurado'],
                     str(p['monto_actual']), str(p['monto_restaurado']), sorted(e.pk for e in p['eventos'])]
                    for p in plan]})
    datos = {'origen': origen, 'fuente_id': fuente.pk, 'archivo': fuente.archivo_nombre,
             'filas': fuente.filas.count(), 'producciones': sorted(producciones),
             'respaldos': sorted(respaldos), 'reversiones_consolidadas': sorted(reversiones),
             'conciliaciones': sorted(conciliaciones), 'controles': sorted(controles),
             'revisiones_liquidacion': sorted(revisiones),
             'reversiones_eges': lotes_eges, 'sesiones_correccion': sorted(set(corregir)), 'errores': errores}
    datos['firma'] = hashlib.sha256(json.dumps(datos, sort_keys=True, default=str).encode()).hexdigest()
    return datos


@transaction.atomic
def retirar_fuente(*, origen, fuente_id, firma, usuario, motivo):
    _permiso(usuario)
    motivo = (motivo or '').strip()
    if not motivo or len(motivo) > 2000:
        raise ValidationError('Indicá un motivo de hasta 2000 caracteres.')
    # Mismo orden que los ajustes económicos: sesión, registro, producción, fuente.
    from liquidacion.models import AjusteHorarioConsolidado, RegistroEstudiosPorMedico, SesionContable
    from liquidacion.services_eges import revertir_lote_horario_eges_residentes
    from liquidacion.services_horario_consolidado import revertir_horario_consolidado
    previo = preparar_retiro(origen=origen, fuente_id=fuente_id, usuario=usuario)
    registro_ids = {s[0] for lote in previo['reversiones_eges'] for s in lote['snapshots']}
    registro_ids.update(AjusteHorarioConsolidado.objects.filter(
        pk__in=previo['reversiones_consolidadas']).values_list('registro_id', flat=True))
    sesion_ids = RegistroEstudiosPorMedico.objects.filter(pk__in=registro_ids).values_list('sesion_contable_id', flat=True)
    list(SesionContable.objects.select_for_update().filter(pk__in=sesion_ids).order_by('pk'))
    list(RegistroEstudiosPorMedico.objects.select_for_update().filter(pk__in=registro_ids).order_by('pk'))
    list(ProduccionValidada.all_objects.select_for_update().filter(pk__in=previo['producciones']).order_by('pk'))
    fuente = _modelo(origen).all_objects.select_for_update().get(pk=fuente_id)
    impacto = preparar_retiro(origen=origen, fuente_id=fuente_id, usuario=usuario)
    if impacto['firma'] != firma or impacto['errores']:
        raise ValidationError('El impacto cambió o hay ajustes pendientes de revisión. Volvé a consultar.')
    for evento_id in impacto['reversiones_consolidadas']:
        revertir_horario_consolidado(evento_id=evento_id, usuario=usuario, motivo=motivo)
    for lote in impacto['reversiones_eges']:
        revertir_lote_horario_eges_residentes(**lote, usuario=usuario, motivo=motivo)
    ProduccionValidada.all_objects.filter(pk__in=impacto['producciones']).update(retirado=True)
    if origen == 'EGES':
        from .models import EgesRow
        EgesRow.all_objects.filter(batch_id=fuente.pk).update(retirado=True)
    _modelo(origen).all_objects.filter(pk=fuente.pk).update(retirado=True)
    return RetiroFuente.objects.create(origen=origen, fuente_id=fuente.pk, motivo=motivo,
                                      impacto_json=impacto, realizado_por=usuario)
