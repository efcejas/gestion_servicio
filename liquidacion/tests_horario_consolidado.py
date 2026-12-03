from datetime import date
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from eges_import.models import EgesRow, ImportBatch, NettermFila, NettermLote, ProduccionValidada, RetiroFuente
from eges_import.services_retiro_fuentes import preparar_retiro, retirar_fuente
from eges_import.services_validacion_produccion import preparar_validacion_produccion, confirmar_produccion
from eges_import.tests_produccion import FuentesSinteticasMixin
from .models import AjusteHorarioConsolidado, Estudios, RegistroEstudio, RegistroEstudiosPorMedico, SesionContable
from .services_horario_consolidado import (construir_plan_horario_consolidado, aplicar_horario_consolidado,
                                         revertir_horario_consolidado)
from .services_respaldo_fuentes import construir_preview_respaldo_fuentes, registrar_validacion_respaldo_fuente


class HorarioConsolidadoTest(FuentesSinteticasMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.medico = get_user_model().objects.create_user(username='residente_qa', first_name='Carlos',
            last_name='Puente', rol='medico_residente', perfil_completo=True)
        self.sesion = SesionContable.objects.create(mes=10, año=2026, estado='REVISION')
        self.estudio = Estudios.objects.create(nombre='ECOGRAFIA COMPLETA DE ABDOMEN', codigo='180112',
            tipo='ECO', conteo_regiones=1, precio_cober=1000, precio_otras_os=1000)

    def preparar(self, hora='10:00:00', fecha=date(2026, 10, 9), eges=False):
        self.fila_nt = self.netterm(fecha_realizacion=fecha, fecha_pedido=date(2026, 10, 8),
                                   hora_realizacion=hora)
        if eges:
            self.fila_eges = self.eges(fecha_turno=fecha, tipo_atencion='Guardia', cantidad=1)
        seleccion = dict(batch_eges_ids=[self.batch.pk], lote_netterm_ids=[self.lote.pk],
                         fecha_desde=date(2026, 10, 1), fecha_hasta=date(2026, 10, 31))
        preparacion = preparar_validacion_produccion(**seleccion)
        self.produccion = confirmar_produccion(usuario=self.usuario, firma_esperada=preparacion['firma'],
                                               decisiones={}, **seleccion)
        self.registro = RegistroEstudiosPorMedico.objects.create(sesion_contable=self.sesion, medico=self.medico,
            nombre_paciente='Sintetico', apellido_paciente='QA', dni_paciente='12345678',
            fecha_del_informe=fecha, horario='EXTRA', monto_calculado=1000)
        self.relacion = RegistroEstudio.objects.create(registro=self.registro, estudio=self.estudio, cantidad=1)
        monto = self.registro.calcular_monto()
        RegistroEstudiosPorMedico.objects.filter(pk=self.registro.pk).update(monto_calculado=monto)
        self.registro.refresh_from_db()
        preview = construir_preview_respaldo_fuentes(sesion=self.sesion, produccion_validada_id=self.produccion.pk)
        linea = preview['resultados'][0]['lineas'][0]
        registrar_validacion_respaldo_fuente(sesion=self.sesion, linea_id=linea['relacion_id'],
            batch_eges_ids=[self.batch.pk], lote_netterm_ids=[self.lote.pk], firma_esperada=linea['firma_validacion'],
            usuario=self.usuario, produccion_validada_id=self.produccion.pk)

    def plan(self):
        return construir_plan_horario_consolidado(registro_id=self.registro.pk,
                                                 produccion_id=self.produccion.pk, usuario=self.usuario)

    def aplicar(self):
        return aplicar_horario_consolidado(registro_id=self.registro.pk, produccion_id=self.produccion.pk,
                                           firma=self.plan()['firma'], usuario=self.usuario, motivo='Prueba sintética')

    def test_realizacion_netterm_prevalece_sobre_pedido_y_preview_no_escribe(self):
        self.preparar()
        antes = list(RegistroEstudiosPorMedico.objects.values())
        plan = self.plan()
        self.assertEqual(plan['datos']['horario_nuevo'], 'INTRA')
        self.assertEqual(plan['datos']['evidencia']['fuentes'][0]['fecha'], '2026-10-09')
        self.assertEqual(plan['datos']['monto_nuevo'], '500.00')
        self.assertEqual(antes, list(RegistroEstudiosPorMedico.objects.values()))
        self.assertFalse(AjusteHorarioConsolidado.objects.exists())

    def test_aplicar_recalculo_y_reversion_con_historial(self):
        self.preparar()
        evento = self.aplicar()
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.horario, 'INTRA')
        self.assertEqual(self.registro.monto_calculado, Decimal('500'))
        self.assertEqual(self.registro.calcular_monto(), Decimal('500'))
        revertir_horario_consolidado(evento_id=evento.pk, usuario=self.usuario, motivo='Reversión sintética')
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.monto_calculado, Decimal('1000'))
        evento.refresh_from_db()
        self.assertTrue(evento.revertido)
        with self.assertRaises(ValidationError):
            revertir_horario_consolidado(evento_id=evento.pk, usuario=self.usuario, motivo='No repetir')

    def test_limites_horarios(self):
        self.preparar(hora='08:00:00')
        self.assertEqual(self.plan()['datos']['horario_nuevo'], 'INTRA')
        for hora, esperado in [('07:59:00', 'EXTRA'), ('16:59:00', 'INTRA'), ('17:00:00', 'EXTRA')]:
            datos = dict(self.fila_nt.normalizados_json, hora_realizacion=hora)
            NettermFila.objects.filter(pk=self.fila_nt.pk).update(normalizados_json=datos)
            self.assertEqual(self.plan()['datos']['horario_nuevo'], esperado)

    def test_sin_realizacion_no_usa_pedido(self):
        self.preparar(hora=None)
        with self.assertRaisesMessage(ValidationError, 'fecha y hora de realización'):
            self.plan()

    def test_fin_de_semana_y_feriado(self):
        self.preparar(fecha=date(2026, 10, 10))
        self.assertEqual(self.plan()['datos']['horario_nuevo'], 'EXTRA')

    def test_feriado_no_es_intra(self):
        self.preparar()
        with patch('liquidacion.services_horario_consolidado.es_fecha_feriado_liquidacion', return_value=True):
            self.assertEqual(self.plan()['datos']['horario_nuevo'], 'EXTRA')

    def test_eges_conserva_hora_turno(self):
        self.preparar(hora='19:00:00', eges=True)
        plan = self.plan()['datos']
        self.assertEqual(plan['horario_nuevo'], 'INTRA')
        self.assertEqual(plan['evidencia']['fuentes'][0]['origen'], 'EGES')

    def test_cambio_posterior_bloquea_confirmacion(self):
        self.preparar()
        firma = self.plan()['firma']
        RegistroEstudiosPorMedico.objects.filter(pk=self.registro.pk).update(monto_calculado=1234)
        with self.assertRaises(ValidationError):
            aplicar_horario_consolidado(registro_id=self.registro.pk, produccion_id=self.produccion.pk,
                                       firma=firma, usuario=self.usuario, motivo='Prueba')
        self.assertFalse(AjusteHorarioConsolidado.objects.exists())

    def test_pago_no_se_modifica_ni_se_revierte(self):
        self.preparar()
        evento = self.aplicar()
        SesionContable.objects.filter(pk=self.sesion.pk).update(estado='PAGADA')
        with self.assertRaises(ValidationError):
            revertir_horario_consolidado(evento_id=evento.pk, usuario=self.usuario, motivo='Prueba')
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.monto_calculado, Decimal('500'))

    def test_vista_muestra_propuesta_y_controla_permiso(self):
        self.preparar()
        url = reverse('liquidacion:horario_consolidado', args=[self.registro.pk, self.produccion.pk])
        self.client.force_login(self.usuario)
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Confirmar horario y monto')
        self.client.force_login(self.medico)
        self.assertEqual(self.client.get(url).status_code, 302)

    def test_retiro_revierte_ajuste_y_oculta_fuente_y_consolidacion(self):
        self.preparar()
        evento = self.aplicar()
        impacto = preparar_retiro(origen='NETTERM', fuente_id=self.lote.pk, usuario=self.usuario)
        retirar_fuente(origen='NETTERM', fuente_id=self.lote.pk, firma=impacto['firma'],
                       usuario=self.usuario, motivo='Libro incorrecto')
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.monto_calculado, Decimal('1000'))
        self.assertFalse(NettermLote.objects.filter(pk=self.lote.pk).exists())
        self.assertFalse(ProduccionValidada.objects.filter(pk=self.produccion.pk).exists())
        self.assertTrue(NettermLote.all_objects.filter(pk=self.lote.pk).exists())
        evento.refresh_from_db()
        self.assertTrue(evento.revertido)
        # El mismo contenido puede volver a importarse sin destruir el anterior.
        reemplazo = NettermLote.objects.create(archivo_nombre='corregido.xlsx', archivo_sha256=self.lote.archivo_sha256,
            importado_por=self.usuario, version_parser='QA', motivo='Reemplazo')
        self.assertNotEqual(reemplazo.pk, self.lote.pk)

    def test_retiro_pagado_conserva_monto_y_deja_sesion_identificada(self):
        self.preparar()
        self.aplicar()
        SesionContable.objects.filter(pk=self.sesion.pk).update(estado='PAGADA')
        impacto = preparar_retiro(origen='NETTERM', fuente_id=self.lote.pk, usuario=self.usuario)
        self.assertEqual(impacto['sesiones_correccion'], [self.sesion.pk])
        retiro = retirar_fuente(origen='NETTERM', fuente_id=self.lote.pk, firma=impacto['firma'],
                               usuario=self.usuario, motivo='Corrección pendiente')
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.monto_calculado, Decimal('500'))
        self.assertEqual(retiro.impacto_json['sesiones_correccion'], [self.sesion.pk])

    def test_retiro_eges_permite_reimportar_sin_perder_filas_historicas(self):
        fila = self.eges(historia_clinica='QA-1', centro_atencion='QA')
        impacto = preparar_retiro(origen='EGES', fuente_id=self.batch.pk, usuario=self.usuario)
        retirar_fuente(origen='EGES', fuente_id=self.batch.pk, firma=impacto['firma'],
                       usuario=self.usuario, motivo='Lote incorrecto')
        self.assertFalse(EgesRow.objects.filter(pk=fila.pk).exists())
        self.assertTrue(EgesRow.all_objects.filter(pk=fila.pk).exists())
        self.batch = ImportBatch.objects.create(usuario=self.usuario, archivo_nombre='corregido.xlsx')
        nueva = self.eges(historia_clinica='QA-1', centro_atencion='QA')
        self.assertNotEqual(fila.pk, nueva.pk)

    def test_retiro_solo_superusuario_y_firma_vigente(self):
        with self.assertRaises(ValidationError):
            preparar_retiro(origen='EGES', fuente_id=self.batch.pk, usuario=self.medico)
        with self.assertRaises(ValidationError):
            retirar_fuente(origen='EGES', fuente_id=self.batch.pk, firma='vieja', usuario=self.usuario, motivo='Prueba')
        self.assertFalse(RetiroFuente.objects.exists())

    def test_admin_exige_confirmacion_con_impacto_y_motivo(self):
        self.usuario.is_staff = True
        self.usuario.save(update_fields=['is_staff'])
        self.client.force_login(self.usuario)
        url = reverse('admin:eges_import_importbatch_changelist')
        seleccion = {'action': 'retirar_seleccion', '_selected_action': str(self.batch.pk)}
        respuesta = self.client.post(url, seleccion)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Confirmar retiro y reversiones')
        self.assertFalse(RetiroFuente.objects.exists())
        impacto = preparar_retiro(origen='EGES', fuente_id=self.batch.pk, usuario=self.usuario)
        respuesta = self.client.post(url, {**seleccion, 'confirmar_retiro': '1', 'firma': impacto['firma'],
                                          'motivo': 'Lote de prueba equivocado'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(RetiroFuente.objects.exists())
        self.assertFalse(ImportBatch.objects.filter(pk=self.batch.pk).exists())

    def test_cambio_entre_impacto_y_retiro_no_revierte_nada(self):
        self.preparar()
        evento = self.aplicar()
        impacto = preparar_retiro(origen='NETTERM', fuente_id=self.lote.pk, usuario=self.usuario)
        RegistroEstudiosPorMedico.objects.filter(pk=self.registro.pk).update(monto_calculado=777)
        with self.assertRaises(ValidationError):
            retirar_fuente(origen='NETTERM', fuente_id=self.lote.pk, firma=impacto['firma'],
                           usuario=self.usuario, motivo='Prueba de cambio posterior')
        self.assertTrue(NettermLote.objects.filter(pk=self.lote.pk).exists())
        evento.refresh_from_db()
        self.assertFalse(evento.revertido)
        self.assertFalse(RetiroFuente.objects.exists())

    def test_cambio_de_realizacion_invalida_descuento_sin_reescribir_monto(self):
        self.preparar()
        self.aplicar()
        datos = dict(self.fila_nt.normalizados_json, hora_realizacion='19:00:00')
        NettermFila.objects.filter(pk=self.fila_nt.pk).update(normalizados_json=datos)
        self.registro.refresh_from_db()
        self.assertEqual(self.registro.monto_calculado, Decimal('500'))
        self.assertEqual(self.registro.calcular_monto(), Decimal('1000'))

    def test_fuente_retirada_no_reutiliza_control_eges_y_version_no_se_repite(self):
        from .models import ControlEgesSesion
        from .services_eges import procesar_control_eges_sesion
        ControlEgesSesion.objects.create(sesion_contable=self.sesion, batch_eges=self.batch,
                                         version=1, procesado_por=self.usuario)
        impacto = preparar_retiro(origen='EGES', fuente_id=self.batch.pk, usuario=self.usuario)
        retirar_fuente(origen='EGES', fuente_id=self.batch.pk, firma=impacto['firma'],
                       usuario=self.usuario, motivo='Reemplazo de fuente')
        self.assertFalse(ControlEgesSesion.objects.exists())
        self.assertEqual(ControlEgesSesion.all_objects.count(), 1)
        nueva = ImportBatch.objects.create(usuario=self.usuario, archivo_nombre='nueva.xlsx')
        control = procesar_control_eges_sesion(self.sesion, nueva, self.usuario)
        self.assertEqual(control.version, 2)

    def test_retiro_entre_preview_y_confirmacion_bloquea_ajuste(self):
        self.preparar()
        firma = self.plan()['firma']
        impacto = preparar_retiro(origen='NETTERM', fuente_id=self.lote.pk, usuario=self.usuario)
        retirar_fuente(origen='NETTERM', fuente_id=self.lote.pk, firma=impacto['firma'],
                       usuario=self.usuario, motivo='Reemplazo antes de confirmar')
        with self.assertRaises(ValidationError):
            aplicar_horario_consolidado(registro_id=self.registro.pk, produccion_id=self.produccion.pk,
                                       firma=firma, usuario=self.usuario, motivo='Propuesta anterior')
        self.assertFalse(AjusteHorarioConsolidado.objects.exists())
        self.client.force_login(self.usuario)
        respuesta = self.client.get(reverse('liquidacion:horario_consolidado', args=[self.registro.pk, self.produccion.pk]))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'fue retirada')

    def test_no_superpone_ajuste_eges_y_consolidado(self):
        from .services_eges import construir_plan_horario_eges_residentes
        self.preparar(eges=True)
        self.aplicar()
        plan = construir_plan_horario_eges_residentes(self.sesion, self.batch, [self.registro.pk])
        self.assertFalse(plan['candidatos'])
        self.assertTrue(any('ajuste horario' in item['motivo'] for item in plan['excluidos']))

    def test_no_revierte_monto_anterior_si_cambiaron_practicas(self):
        self.preparar()
        evento = self.aplicar()
        RegistroEstudio.objects.filter(pk=self.relacion.pk).update(cantidad=2)
        with self.assertRaises(ValidationError):
            revertir_horario_consolidado(evento_id=evento.pk, usuario=self.usuario, motivo='No restaurar monto desactualizado')
        evento.refresh_from_db()
        self.assertFalse(evento.revertido)
        self.assertTrue(preparar_retiro(origen='NETTERM', fuente_id=self.lote.pk, usuario=self.usuario)['errores'])
