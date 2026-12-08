from datetime import date, time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from eges_import.models import ProduccionValidada
from eges_import.services_conciliacion import _datos_eges, _paciente_clave
from eges_import.tests_produccion import FuentesSinteticasMixin
from .models import (Estudios, RegistroEstudio, RegistroEstudiosPorMedico, SesionContable,
                     ResultadoControlEgesRegistro, RevisionCruceEgesRegistro,
                     ValidacionRespaldoFuenteRegistro, ResolucionRespaldoRegistro)
from .models import AnulacionRegistroEstudio
from .services_respaldo_fuentes import construir_preview_respaldo_fuentes


class RespaldoFuentesTest(FuentesSinteticasMixin, TestCase):
    # Se reutilizan factories sinteticas, no archivos reales ni bases clinicas.
    def setUp(self):
        super().setUp()
        self.medico = get_user_model().objects.create_user(username='medico_respaldo', first_name='Carlos',
                                                          last_name='Puente', rol='medico_residente', perfil_completo=True)
        self.sesion = SesionContable.objects.create(mes=10, año=2026, estado='REVISION')
        self.estudio = Estudios.objects.create(nombre='ECOGRAFIA COMPLETA DE ABDOMEN', codigo='180112',
                                               tipo='ECO', conteo_regiones=1, precio_cober=Decimal('1000'), precio_otras_os=Decimal('1000'))

    def registro(self, estudio=None, medico=None, cantidad=1, documento='12345678'):
        registro = RegistroEstudiosPorMedico.objects.create(
            sesion_contable=self.sesion, medico=medico or self.medico, nombre_paciente='SINTETICO', apellido_paciente='QA',
            dni_paciente=documento, fecha_del_informe=date(2026, 10, 10), horario='EXTRA', monto_calculado=Decimal('1234.56'),
        )
        RegistroEstudio.objects.create(registro=registro, estudio=estudio or self.estudio, cantidad=cantidad)
        return registro

    def respaldo(self, **filtros):
        return construir_preview_respaldo_fuentes(sesion=self.sesion, batch_eges_ids=[self.batch.pk],
                                                  lote_netterm_ids=[self.lote.pk], filtros=filtros)

    def test_cierre_consume_respaldo_confirmado_solo_para_ausencia_eges(self):
        from .models import ControlEgesSesion
        from .services_eges import resumir_control_eges_sesion
        from .services_respaldo_fuentes import registrar_validacion_respaldo_fuente

        registro = self.registro()
        self.netterm()
        control = ControlEgesSesion.objects.create(
            sesion_contable=self.sesion, batch_eges=self.batch, version=1, procesado_por=self.usuario,
        )
        resultado = ResultadoControlEgesRegistro.objects.create(
            control=control, registro=registro, estado='MANUAL',
            motivos_json=['No se encontró práctica EGES ECO para el DNI y fecha del registro.'],
        )
        self.assertEqual(resumir_control_eges_sesion(self.sesion)['pendientes'], 1)
        linea = self.respaldo()['resultados'][0]['lineas'][0]
        antes = list(RegistroEstudiosPorMedico.objects.values())
        registrar_validacion_respaldo_fuente(
            sesion=self.sesion, linea_id=linea['relacion_id'], batch_eges_ids=[self.batch.pk],
            lote_netterm_ids=[self.lote.pk], firma_esperada=linea['firma_validacion'], usuario=self.usuario,
        )
        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertEqual(resumen['pendientes'], 0)
        self.assertEqual(resumen['resueltos_respaldo'], 1)
        self.assertFalse(resumen['desactualizado'])
        self.assertEqual(antes, list(RegistroEstudiosPorMedico.objects.values()))
        resultado.motivos_json = ['Hay prácticas con cantidad distinta entre liquidación y EGES.']
        resultado.save()
        self.assertEqual(resumir_control_eges_sesion(self.sesion)['pendientes'], 1)
        resultado.motivos_json = ['No se encontró práctica EGES ECO para el DNI y fecha del registro.']
        resultado.save()
        RegistroEstudio.objects.filter(registro=registro).update(cantidad=2)
        self.assertEqual(resumir_control_eges_sesion(self.sesion)['pendientes'], 1)

    def parametros_preview(self):
        return {'lotes_eges': [self.batch.pk], 'lotes_netterm': [self.lote.pk]}

    def validar_linea(self, linea):
        return self.client.post(
            reverse('liquidacion:respaldo_fuentes_validar', kwargs={'pk': self.sesion.pk}),
            {
                'relacion_id': linea['relacion_id'],
                'firma_validacion': linea['firma_validacion'],
                'lotes_eges': [self.batch.pk],
                'lotes_netterm': [self.lote.pk],
                'estado_respaldo': '',
            },
        )

    def validar_lineas_masivo(self, preview, linea_ids):
        return self.client.post(
            reverse('liquidacion:respaldo_fuentes_validar_masivo', kwargs={'pk': self.sesion.pk}),
            {
                'relacion_ids': linea_ids,
                'firma_fuentes': preview['firma_fuentes'],
                'lotes_eges': [self.batch.pk],
                'lotes_netterm': [self.lote.pk],
                'page': '1',
                'estado_respaldo': '',
            },
        )

    def test_faltante_eges_tiene_respaldo_netterm_sin_certificar_cantidad_o_monto(self):
        registro = self.registro(cantidad=3)
        # Simula un monto historico ya fijado; crear la relacion dispara el
        # calculo normal del modelo, que no forma parte del servicio de respaldo.
        RegistroEstudiosPorMedico.objects.filter(pk=registro.pk).update(monto_calculado=Decimal('1234.56'))
        self.netterm()
        antes = (list(RegistroEstudiosPorMedico.objects.values()), list(RegistroEstudio.objects.values()))
        with CaptureQueriesContext(connection) as consultas:
            resultado = self.respaldo()
        linea = resultado['resultados'][0]['lineas'][0]
        self.assertEqual(resultado['resultados'][0]['estado_respaldo'], 'OK_RESPALDO')
        self.assertEqual(linea['estado'], 'OK_NETTERM')
        self.assertEqual(linea['cantidad_declarada'], 3)
        self.assertFalse(linea['cantidad_economica_validada'])
        self.assertFalse(linea['horario_economico_validado'])
        self.assertEqual(antes, (list(RegistroEstudiosPorMedico.objects.values()), list(RegistroEstudio.objects.values())))
        self.assertFalse(any(q['sql'].lstrip().upper().startswith(('INSERT ', 'UPDATE ', 'DELETE ')) for q in consultas))
        self.assertFalse(ResultadoControlEgesRegistro.objects.exists())
        self.assertFalse(RevisionCruceEgesRegistro.objects.exists())
        registro.refresh_from_db()
        self.assertEqual(registro.monto_calculado, Decimal('1234.56'))

    def test_eges_con_otro_informante_netterm_requiere_revisar_autoria(self):
        self.registro()
        self.eges()
        self.netterm(informante='OTRO PROFESIONAL')
        linea = self.respaldo()['resultados'][0]['lineas'][0]
        self.assertEqual(linea['estado'], 'REVISAR')
        self.assertFalse(linea['reafirmado_netterm'])
        self.assertTrue(any('revisá la autoría' in m for m in linea['motivos']))

    def test_tomografia_sin_eges_puede_respaldarse_con_netterm(self):
        estudio = Estudios.objects.create(nombre='TOMOGRAFIA DE TORAX', codigo='340101', tipo='TOM', conteo_regiones=1)
        self.registro(estudio)
        self.netterm(codigo='340101', practica='TOMOGRAFIA DE TORAX')
        self.assertEqual(self.respaldo()['resultados'][0]['lineas'][0]['estado'], 'OK_NETTERM')

    def test_cierre_tomografia_staff_exige_respaldo_confirmado_vigente(self):
        from .services_eges import resumir_control_eges_sesion
        from .services_respaldo_fuentes import registrar_validacion_respaldo_fuente

        self.medico.rol = 'medico_staff'
        self.medico.save(update_fields=['rol'])
        estudio = Estudios.objects.create(nombre='TOMOGRAFIA DE TORAX', codigo='340101', tipo='TOM', conteo_regiones=1)
        registro = self.registro(estudio)
        self.netterm(codigo='340101', practica='TOMOGRAFIA DE TORAX')
        antes = (list(RegistroEstudiosPorMedico.objects.values()), list(RegistroEstudio.objects.values()))

        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertEqual(resumen['pendientes'], 1)
        linea = self.respaldo()['resultados'][0]['lineas'][0]
        registrar_validacion_respaldo_fuente(
            sesion=self.sesion, linea_id=linea['relacion_id'], batch_eges_ids=[self.batch.pk],
            lote_netterm_ids=[self.lote.pk], firma_esperada=linea['firma_validacion'], usuario=self.usuario,
        )

        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertEqual(resumen['estado'], 'COMPLETADO')
        self.assertEqual(resumen['pendientes'], 0)
        self.assertEqual(resumen['resueltos_respaldo'], 1)
        self.assertFalse(resumen['desactualizado'])
        self.assertEqual(antes, (list(RegistroEstudiosPorMedico.objects.values()), list(RegistroEstudio.objects.values())))
        self.assertFalse(ResultadoControlEgesRegistro.objects.exists())
        RegistroEstudio.objects.filter(registro=registro).update(cantidad=2)
        self.assertEqual(resumir_control_eges_sesion(self.sesion)['pendientes'], 1)

    def test_cierre_tomografia_acepta_eges_confirmado_sin_control_eco(self):
        from .services_eges import resumir_control_eges_sesion

        estudio = Estudios.objects.create(nombre='TOMOGRAFIA DE TORAX', codigo='340101', tipo='TOM', conteo_regiones=1)
        self.registro(estudio)
        self.eges(practica='TOMOGRAFIA DE TORAX', codigo_practica='340101', modalidad='TC')
        preview = self.respaldo()
        linea = preview['resultados'][0]['lineas'][0]
        self.assertEqual(linea['estado'], 'OK_EGES')
        self.client.force_login(self.usuario)
        self.assertEqual(self.validar_lineas_masivo(preview, [linea['relacion_id']]).status_code, 302)
        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertEqual(resumen['pendientes'], 0)
        self.assertEqual(resumen['resueltos_tomografia'], 1)

    def test_cierre_tomografia_parcial_exige_todas_las_lineas(self):
        from .services_eges import resumir_control_eges_sesion

        torax = Estudios.objects.create(nombre='TOMOGRAFIA DE TORAX', codigo='340101', tipo='TOM', conteo_regiones=1)
        abdomen = Estudios.objects.create(nombre='TOMOGRAFIA DE ABDOMEN', codigo='340102', tipo='TOM', conteo_regiones=1)
        registro = self.registro(torax)
        RegistroEstudio.objects.create(registro=registro, estudio=abdomen, cantidad=1)
        self.netterm(codigo='340101', practica=torax.nombre)
        self.netterm(pedido='2', codigo='340102', practica=abdomen.nombre)
        self.client.force_login(self.usuario)
        preview = self.respaldo()
        lineas = preview['resultados'][0]['lineas']
        self.assertEqual(self.validar_lineas_masivo(preview, [lineas[0]['relacion_id']]).status_code, 302)
        self.assertEqual(resumir_control_eges_sesion(self.sesion)['pendientes_tomografia'], 1)
        self.assertEqual(self.validar_lineas_masivo(preview, [lineas[1]['relacion_id']]).status_code, 302)
        self.assertEqual(resumir_control_eges_sesion(self.sesion)['pendientes_tomografia'], 0)

    def test_cierre_tomografia_no_sustituye_control_eco_no_realizado(self):
        from .services_eges import resumir_control_eges_sesion

        self.registro()
        torax = Estudios.objects.create(nombre='TOMOGRAFIA DE TORAX', codigo='340101', tipo='TOM', conteo_regiones=1)
        tomografia = self.registro(torax)
        self.netterm(codigo='340101', practica=torax.nombre)
        preview = self.respaldo()
        linea = next(item['lineas'][0] for item in preview['resultados'] if item['registro'].pk == tomografia.pk)
        self.client.force_login(self.usuario)
        self.assertEqual(self.validar_lineas_masivo(preview, [linea['relacion_id']]).status_code, 302)
        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertEqual(resumen['estado'], 'NO_REALIZADO')
        self.assertEqual(resumen['resueltos_tomografia'], 1)

    def test_cierre_mixto_conserva_pendientes_eco_y_correccion_tc(self):
        from .models import ControlEgesSesion
        from .services_eges import resumir_control_eges_sesion

        eco = self.registro()
        torax = Estudios.objects.create(nombre='TOMOGRAFIA DE TORAX', codigo='340101', tipo='TOM', conteo_regiones=1)
        tomografia = self.registro(torax)
        self.netterm(codigo='340101', practica=torax.nombre)
        control = ControlEgesSesion.objects.create(
            sesion_contable=self.sesion, batch_eges=self.batch, version=1, procesado_por=self.usuario,
        )
        ResultadoControlEgesRegistro.objects.create(
            control=control, registro=eco, estado='MANUAL',
            motivos_json=['Hay prácticas con cantidad distinta entre liquidación y EGES.'],
        )
        self.client.force_login(self.usuario)
        preview = self.respaldo()
        linea = next(item['lineas'][0] for item in preview['resultados'] if item['registro'].pk == tomografia.pk)
        self.assertEqual(self.validar_lineas_masivo(preview, [linea['relacion_id']]).status_code, 302)
        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertEqual(resumen['total'], 2)
        self.assertEqual(resumen['pendientes'], 1)
        self.assertEqual(resumen['resueltos_tomografia'], 1)
        self.assertFalse(resumen['desactualizado'])
        RevisionCruceEgesRegistro.objects.create(
            sesion_contable=self.sesion, registro=tomografia, batch_eges=self.batch,
            estado='REQUIERE_CORRECCION', observacion='Correccion pendiente de QA.', revisado_por=self.usuario,
        )
        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertEqual(resumen['pendientes'], 2)
        self.assertEqual(resumen['requieren_correccion'], 1)

    def test_cierre_no_cuenta_tomografia_anulada(self):
        from .services_eges import resumir_control_eges_sesion

        torax = Estudios.objects.create(nombre='TOMOGRAFIA DE TORAX', codigo='340101', tipo='TOM', conteo_regiones=1)
        tomografia = self.registro(torax)
        self.assertEqual(resumir_control_eges_sesion(self.sesion)['pendientes_tomografia'], 1)
        RegistroEstudiosPorMedico.objects.filter(pk=tomografia.pk).update(anulado=True)
        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertEqual(resumen['total_tomografia'], 0)
        self.assertEqual(resumen['pendientes'], 0)

    def test_cierre_registro_mixto_cuenta_una_vez_y_exige_todas_las_lineas(self):
        from .models import ControlEgesSesion
        from .services_cierre import construir_checklist_cierre_sesion
        from .services_eges import resumir_control_eges_sesion

        registro = self.registro()
        torax = Estudios.objects.create(nombre='TOMOGRAFIA DE TORAX', codigo='340101', tipo='TOM', conteo_regiones=1)
        RegistroEstudio.objects.create(registro=registro, estudio=torax, cantidad=1)
        self.netterm()
        self.netterm(pedido='2', codigo='340101', practica=torax.nombre)
        control = ControlEgesSesion.objects.create(
            sesion_contable=self.sesion, batch_eges=self.batch, version=1, procesado_por=self.usuario,
        )
        ResultadoControlEgesRegistro.objects.create(
            control=control, registro=registro, estado='MANUAL',
            motivos_json=['No se encontró práctica EGES ECO para el DNI y fecha del registro.'],
        )
        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertEqual(resumen['total'], 1)
        self.assertEqual(resumen['pendientes'], 1)
        self.client.force_login(self.usuario)
        preview = self.respaldo()
        self.assertEqual(self.validar_lineas_masivo(
            preview, [linea['relacion_id'] for linea in preview['resultados'][0]['lineas']],
        ).status_code, 302)
        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertEqual(resumen['total'], 1)
        self.assertEqual(resumen['resueltos'], 1)
        self.assertEqual(resumen['pendientes'], 0)
        checklist = construir_checklist_cierre_sesion(self.sesion)
        control_item = next(item for item in checklist['items'] if item['key'] == 'control_eges')
        self.assertEqual(control_item['estado'], 'ok')

    def test_informante_netterm_distinto_sin_eges_queda_para_revisar(self):
        self.registro()
        self.netterm(informante='OTRO PROFESIONAL')
        self.assertEqual(self.respaldo()['resultados'][0]['estado_respaldo'], 'REVISAR')

    def test_dos_pedidos_no_se_resuelven_por_primera_fila(self):
        self.registro()
        self.netterm()
        self.netterm(pedido='2')
        self.assertEqual(self.respaldo()['resultados'][0]['estado_respaldo'], 'REVISAR')

    def test_consolidacion_excluye_duplicado_netterm_y_respalda_una_sola_evidencia(self):
        self.registro()
        eges = self.eges()
        conservada = self.netterm()
        self.netterm(pedido='2')
        fila_eges = _datos_eges(eges)
        fila_eges['estado'] = 'Informado'
        fila_eges['fecha_turno'] = '2026-10-10'
        fila_eges['hora_turno'] = '10:00:00'
        fila_netterm = {
            'id': conservada.pk, 'lote_id': self.lote.pk, 'pedido': '1',
            'practica': 'ECOGRAFIA COMPLETA DE ABDOMEN', 'codigo': '180112',
            'fecha_pedido': '2026-10-10',
            'fecha_realizacion': '2026-10-10',
            'fecha_informe': '2026-10-10', 'estado': 'DEFINITIVO',
            'anulado': False, 'estado_realizacion': 'CON_FECHA',
            'vigencia_incierta': False, 'paciente_clave': _paciente_clave('12345678'),
            'modalidad': 'ECO_GENERAL',
        }
        consolidacion = ProduccionValidada.objects.create(
            firma='c' * 64, firma_fuentes='d' * 64,
            lotes_eges_ids=[self.batch.pk], lotes_netterm_ids=[self.lote.pk],
            fecha_desde=date(2026, 10, 1), fecha_hasta=date(2026, 10, 31),
            decisiones_json={'duplicado': {'accion': 'UNICO'}},
            resultado_json={
                'practicas': [{
                    'fila': {**fila_eges}, 'netterm': fila_netterm,
                    'fecha_produccion': '2026-10-10', 'fuente': 'EGES',
                    'incluida': True, 'informada': True,
                }],
            },
            confirmado_por=self.usuario,
        )

        resultado = construir_preview_respaldo_fuentes(
            sesion=self.sesion,
            produccion_validada_id=consolidacion.pk,
        )

        self.assertEqual(resultado['produccion_validada_id'], consolidacion.pk)
        self.assertEqual(resultado['resultados'][0]['estado_respaldo'], 'OK_RESPALDO')
        self.assertEqual(resultado['resultados'][0]['lineas'][0]['estado'], 'OK_EGES')
        evidencia_ids = {
            evidencia['fila_id']
            for evidencia in resultado['resultados'][0]['lineas'][0]['evidencia']
        }
        self.assertIn(eges.pk, evidencia_ids)
        self.client.force_login(self.usuario)
        pagina = self.client.get(
            reverse('liquidacion:respaldo_fuentes_preview', kwargs={'pk': self.sesion.pk}),
            {'produccion_validada': consolidacion.pk},
        )
        self.assertEqual(pagina.status_code, 200)
        self.assertEqual(pagina.context['preview']['produccion_validada_id'], consolidacion.pk)
        respuesta = self.client.post(
            reverse('liquidacion:respaldo_fuentes_validar_masivo', kwargs={'pk': self.sesion.pk}),
            {
                'relacion_ids': [resultado['resultados'][0]['lineas'][0]['relacion_id']],
                'firma_fuentes': resultado['firma_fuentes'],
                'lotes_eges': [self.batch.pk],
                'lotes_netterm': [self.lote.pk],
                'produccion_validada_id': consolidacion.pk,
                'page': '1',
                'estado_respaldo': '',
            },
        )
        self.assertEqual(respuesta.status_code, 302)
        validacion = ValidacionRespaldoFuenteRegistro.objects.get()
        self.assertEqual(validacion.snapshot_json['produccion_validada_id'], consolidacion.pk)
        self.assertEqual(validacion.version_reglas, 'RESPALDO_CONSOLIDADO_AUTORIA_V2')
        # La producción conserva la misma firma; cambiar autoría de origen
        # igualmente exige una nueva confirmación de respaldo.
        type(eges).objects.filter(pk=eges.pk).update(medico_informante='CARLOS PUENTE')
        actualizada = construir_preview_respaldo_fuentes(
            sesion=self.sesion, produccion_validada_id=consolidacion.pk,
        )['resultados'][0]['lineas'][0]
        self.assertEqual(actualizada['estado'], 'OK_EGES')
        self.assertNotEqual(actualizada['firma_validacion'], validacion.firma_snapshot)
        self.assertFalse(actualizada['validacion_persistida'])

    def test_cambio_de_nombre_de_cuenta_invalida_respaldo_previo(self):
        from .services_respaldo_fuentes import registrar_validacion_respaldo_fuente
        self.registro()
        self.eges()
        self.netterm()
        linea = self.respaldo()['resultados'][0]['lineas'][0]
        registrar_validacion_respaldo_fuente(
            sesion=self.sesion, linea_id=linea['relacion_id'], batch_eges_ids=[self.batch.pk],
            lote_netterm_ids=[self.lote.pk], firma_esperada=linea['firma_validacion'], usuario=self.usuario,
        )
        self.medico.first_name = 'Carlos Alberto'
        self.medico.save(update_fields=['first_name'])
        nueva = self.respaldo()['resultados'][0]['lineas'][0]
        self.assertNotEqual(linea['firma_validacion'], nueva['firma_validacion'])
        self.assertFalse(nueva['validacion_persistida'])

    def test_nombres_de_fuentes_quedan_en_snapshot(self):
        self.registro()
        self.eges()
        self.netterm()
        linea = self.respaldo()['resultados'][0]['lineas'][0]
        fuentes = linea['snapshot_validacion']['autoria_fuentes']
        self.assertEqual({fuente['origen'] for fuente in fuentes}, {'EGES', 'NETTERM'})
        self.assertTrue(all('PUENTE CARLOS' in fuente['nombres'] for fuente in fuentes))

    def test_consolidacion_no_convierte_respaldo_netterm_en_ok_eges(self):
        self.registro()
        eges = self.eges(estado_turno='Recepcionado')
        netterm = self.netterm()
        consolidacion = ProduccionValidada.objects.create(
            firma='e' * 64, firma_fuentes='f' * 64,
            lotes_eges_ids=[self.batch.pk], lotes_netterm_ids=[self.lote.pk],
            fecha_desde=date(2026, 10, 1), fecha_hasta=date(2026, 10, 31),
            resultado_json={
                'practicas': [{
                    'fila': {**_datos_eges(eges), 'fecha_turno': '2026-10-10',
                             'hora_turno': '10:00:00'},
                    'netterm': {
                        'id': netterm.pk, 'lote_id': self.lote.pk, 'pedido': '1',
                        'practica': 'ECOGRAFIA COMPLETA DE ABDOMEN', 'codigo': '180112',
                        'fecha_pedido': '2026-10-10', 'fecha_realizacion': '2026-10-10',
                        'fecha_informe': '2026-10-10', 'estado': 'DEFINITIVO',
                        'anulado': False, 'estado_realizacion': 'CON_FECHA',
                        'vigencia_incierta': False, 'paciente_clave': _paciente_clave('12345678'),
                        'modalidad': 'ECO_GENERAL',
                    },
                    'fecha_produccion': '2026-10-10', 'fuente': 'NETTERM',
                    'incluida': True, 'informada': True,
                }],
            },
            confirmado_por=self.usuario,
        )

        resultado = construir_preview_respaldo_fuentes(
            sesion=self.sesion, produccion_validada_id=consolidacion.pk,
        )

        self.assertEqual(
            resultado['resultados'][0]['lineas'][0]['estado'], 'OK_NETTERM',
            resultado['resultados'][0]['lineas'][0],
        )

    def test_filtrar_profesional_no_permite_reusar_una_evidencia(self):
        self.registro()
        otro = get_user_model().objects.create_user(username='otro', first_name='Otro', last_name='Profesional')
        self.registro(medico=otro)
        self.netterm()
        resultado = self.respaldo(profesional=self.medico.pk)
        self.assertEqual(resultado['total'], 1)
        self.assertEqual(resultado['resultados'][0]['estado_respaldo'], 'REVISAR')
        self.assertTrue(any('más de una línea' in m for m in resultado['resultados'][0]['lineas'][0]['motivos']))

    def test_eges_cancelado_no_se_elude_con_netterm(self):
        self.registro()
        self.eges(estado_turno='Cancelado')
        self.netterm()
        self.assertEqual(self.respaldo()['resultados'][0]['estado_respaldo'], 'REVISAR')

    def test_netterm_puede_confirmar_realizacion_de_eges_recepcionado(self):
        self.registro()
        self.eges(estado_turno='Recepcionado')
        self.netterm()
        self.assertEqual(self.respaldo()['resultados'][0]['lineas'][0]['estado'], 'OK_NETTERM')

    def test_codigo_diferente_no_se_tapa_con_nombre_igual(self):
        self.registro()
        self.netterm(codigo='999')
        self.assertEqual(self.respaldo()['resultados'][0]['estado_respaldo'], 'SIN_RESPALDO')

    def test_respaldo_sin_evidencia_ofrece_ficha_y_conserva_filtro_de_retorno(self):
        registro = self.registro()
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', kwargs={'pk': self.sesion.pk})

        respuesta = self.client.get(url, {
            **self.parametros_preview(),
            'estado_respaldo': 'SIN_RESPALDO',
            'confirmacion': 'pendientes',
            'page': '1',
        })

        self.assertContains(respuesta, 'Revisar este caso')
        ficha_url = respuesta.context['pagina'][0]['revision_respaldo_url']
        self.assertIn('estado_respaldo=SIN_RESPALDO', ficha_url)
        self.assertIn('confirmacion=pendientes', ficha_url)
        ficha = self.client.get(ficha_url)
        self.assertContains(ficha, f'#registro-{registro.pk}')
        self.assertContains(ficha, 'Volver a Respaldos conservando el filtro')

    def test_filtros_respaldo_buscan_paciente_dni_practica_y_profesional(self):
        incluido = self.registro(documento='12345678')
        otro = get_user_model().objects.create_user(
            username='medico_respaldo_otro',
            first_name='Maria',
            last_name='Sosa',
            rol='medico_residente',
            perfil_completo=True,
        )
        excluido = self.registro(medico=otro, documento='87654321')
        self.netterm(documento='87654321')

        por_dni = self.respaldo(q='12345678')
        self.assertEqual([item['registro'].pk for item in por_dni['resultados']], [incluido.pk])
        por_practica = self.respaldo(q='completa abdomen')
        self.assertCountEqual(
            [item['registro'].pk for item in por_practica['resultados']],
            [incluido.pk, excluido.pk],
        )
        por_profesional = self.respaldo(profesional=otro.pk)
        self.assertEqual([item['registro'].pk for item in por_profesional['resultados']], [excluido.pk])

    def test_paginacion_respaldo_conserva_busqueda_y_profesional(self):
        self.registro()
        self.netterm()
        self.client.force_login(self.usuario)
        respuesta = self.client.get(
            reverse('liquidacion:respaldo_fuentes_preview', kwargs={'pk': self.sesion.pk}),
            {
                **self.parametros_preview(),
                'profesional': self.medico.pk,
                'q': 'sintetico',
                'confirmacion': 'todas',
            },
        )
        self.assertContains(respuesta, 'name="profesional"')
        self.assertContains(respuesta, 'name="q"')
        self.assertContains(respuesta, 'Paciente, DNI o práctica')
        self.assertContains(respuesta, 'Puente Carlos')

    def test_ficha_muestra_candidato_incompatible_sin_escribir_datos(self):
        registro = self.registro()
        origen = self.netterm(codigo='999', practica='ESTUDIO DISTINTO')
        self.client.force_login(self.usuario)
        antes = {
            'registros': list(RegistroEstudiosPorMedico.objects.values()),
            'relaciones': list(RegistroEstudio.objects.values()),
        }
        url = reverse(
            'liquidacion:respaldo_fuentes_revisar',
            kwargs={'pk': self.sesion.pk, 'registro_pk': registro.pk},
        )

        respuesta = self.client.get(url, self.parametros_preview())

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Diagnóstico y resolución auditada')
        self.assertContains(respuesta, f'Fila #{origen.pk}')
        self.assertContains(respuesta, 'Práctica, código o modalidad no coinciden')
        self.assertContains(respuesta, 'El parecido del nombre no acredita identidad')
        self.assertContains(respuesta, 'Abrir detalle del registro / anular')
        self.assertContains(respuesta, 'Revisar selección y consolidación')
        self.assertEqual(antes['registros'], list(RegistroEstudiosPorMedico.objects.values()))
        self.assertEqual(antes['relaciones'], list(RegistroEstudio.objects.values()))

    def test_ficha_limita_candidatos_al_periodo_de_la_sesion(self):
        from .services_revision_respaldo import construir_revision_respaldo_registro

        registro = self.registro()
        self.eges(fecha_turno=date(2026, 9, 30))
        self.netterm(
            fecha_pedido=date(2026, 9, 30),
            fecha_realizacion=date(2026, 9, 30),
        )

        revision = construir_revision_respaldo_registro(
            registro=registro,
            eges_ids=[self.batch.pk],
            netterm_ids=[self.lote.pk],
        )

        self.assertEqual(revision['desde'], date(2026, 10, 1))
        self.assertEqual(revision['hasta'], date(2026, 10, 31))
        self.assertEqual(revision['total_candidatos'], 0)

    def test_ficha_respaldo_requiere_acceso_administrativo(self):
        registro = self.registro()
        self.client.force_login(self.medico)
        respuesta = self.client.get(
            reverse(
                'liquidacion:respaldo_fuentes_revisar',
                kwargs={'pk': self.sesion.pk, 'registro_pk': registro.pk},
            ),
            self.parametros_preview(),
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertRedirects(respuesta, reverse('home'))

    def test_jefatura_confirma_respaldo_eges_exacta_con_trazabilidad(self):
        from eges_import.services_validacion_produccion import (
            confirmar_produccion,
            preparar_validacion_produccion,
        )
        from .services_revision_respaldo import resolver_respaldo_jefatura
        from .services_circuito_consolidado import seleccionar_consolidacion

        registro = self.registro()
        origen = self.eges()
        self.netterm()
        seleccion = {
            'batch_eges_ids': [self.batch.pk],
            'lote_netterm_ids': [self.lote.pk],
            'fecha_desde': date(2026, 10, 1),
            'fecha_hasta': date(2026, 10, 31),
        }
        preparada = preparar_validacion_produccion(**seleccion)
        produccion = confirmar_produccion(
            usuario=self.usuario,
            firma_esperada=preparada['firma'],
            decisiones={},
            **seleccion,
        )
        seleccionar_consolidacion(
            sesion_id=self.sesion.pk,
            produccion_id=produccion.pk,
            firma=produccion.firma,
            usuario=self.usuario,
        )
        relacion = registro.registroestudio_set.get()

        resultado = resolver_respaldo_jefatura(
            sesion_id=self.sesion.pk,
            registro_id=registro.pk,
            relacion_id=relacion.pk,
            produccion_id=produccion.pk,
            fila_id=origen.pk,
            usuario=self.usuario,
            motivo='Confirmación manual con EGES canónico incluido en la consolidación.',
        )

        self.assertFalse(resultado['cambio_economico'])
        evento = ResolucionRespaldoRegistro.objects.get()
        self.assertEqual(evento.fila_id, origen.pk)
        self.assertEqual(evento.antes_json, evento.despues_json)
        self.assertEqual(evento.resolvio_por, self.usuario)
        preview = construir_preview_respaldo_fuentes(
            sesion=self.sesion,
            produccion_validada_id=produccion.pk,
        )
        self.assertEqual(preview['resultados'][0]['estado_respaldo'], 'OK_RESPALDO')
        self.assertIsInstance(
            preview['resultados'][0]['lineas'][0]['validacion_persistida'],
            dict,
        )

    def test_jefatura_corrige_fecha_y_practica_desde_eges_y_recalcula(self):
        from eges_import.services_validacion_produccion import (
            confirmar_produccion,
            preparar_validacion_produccion,
        )
        from .services_revision_respaldo import resolver_respaldo_jefatura
        from .services_circuito_consolidado import seleccionar_consolidacion

        registro = self.registro()
        registro.fecha_del_informe = date(2026, 10, 9)
        registro.save(update_fields=['fecha_del_informe'])
        renal = Estudios.objects.create(
            nombre='ECOGRAFIA RENAL',
            codigo='180113',
            tipo='ECO',
            conteo_regiones=1,
            precio_cober=Decimal('2000'),
            precio_otras_os=Decimal('2000'),
        )
        origen = self.eges(codigo_practica=renal.codigo, practica=renal.nombre)
        self.netterm(codigo=renal.codigo, practica=renal.nombre)
        seleccion = {
            'batch_eges_ids': [self.batch.pk],
            'lote_netterm_ids': [self.lote.pk],
            'fecha_desde': date(2026, 10, 1),
            'fecha_hasta': date(2026, 10, 31),
        }
        preparada = preparar_validacion_produccion(**seleccion)
        produccion = confirmar_produccion(
            usuario=self.usuario,
            firma_esperada=preparada['firma'],
            decisiones={},
            **seleccion,
        )
        seleccionar_consolidacion(
            sesion_id=self.sesion.pk,
            produccion_id=produccion.pk,
            firma=produccion.firma,
            usuario=self.usuario,
        )
        relacion = registro.registroestudio_set.get()

        resultado = resolver_respaldo_jefatura(
            sesion_id=self.sesion.pk,
            registro_id=registro.pk,
            relacion_id=relacion.pk,
            produccion_id=produccion.pk,
            fila_id=origen.pk,
            usuario=self.usuario,
            motivo='Fecha y práctica corregidas según EGES/Netterm.',
        )

        registro.refresh_from_db()
        relacion.refresh_from_db()
        self.assertEqual(registro.fecha_del_informe, date(2026, 10, 10))
        self.assertEqual(relacion.estudio, renal)
        self.assertTrue(resultado['cambio_economico'])
        evento = ResolucionRespaldoRegistro.objects.get()
        self.assertEqual(evento.antes_json['estudio_codigo'], '180112')
        self.assertEqual(evento.despues_json['estudio_codigo'], '180113')
        self.assertNotEqual(evento.antes_json['monto'], evento.despues_json['monto'])
        preview = construir_preview_respaldo_fuentes(
            sesion=self.sesion,
            produccion_validada_id=produccion.pk,
        )
        self.assertEqual(preview['resultados'][0]['estado_respaldo'], 'OK_RESPALDO')

        self.client.force_login(self.usuario)
        ficha = self.client.get(
            reverse(
                'liquidacion:respaldo_fuentes_revisar',
                kwargs={'pk': self.sesion.pk, 'registro_pk': registro.pk},
            ),
            {'produccion_validada': produccion.pk},
        )
        self.assertContains(ficha, 'Resoluciones guardadas')
        self.assertContains(ficha, 'El importe cambió y fue recalculado')
        self.assertNotContains(ficha, 'Aplicar corrección y confirmar')

    def test_residente_no_puede_resolver_respaldo_con_eges(self):
        from eges_import.services_validacion_produccion import (
            confirmar_produccion,
            preparar_validacion_produccion,
        )
        from .services_revision_respaldo import resolver_respaldo_jefatura

        registro = self.registro()
        origen = self.eges()
        self.netterm()
        seleccion = {
            'batch_eges_ids': [self.batch.pk],
            'lote_netterm_ids': [self.lote.pk],
            'fecha_desde': date(2026, 10, 1),
            'fecha_hasta': date(2026, 10, 31),
        }
        preparada = preparar_validacion_produccion(**seleccion)
        produccion = confirmar_produccion(
            usuario=self.usuario,
            firma_esperada=preparada['firma'],
            decisiones={},
            **seleccion,
        )

        with self.assertRaises(ValidationError):
            resolver_respaldo_jefatura(
                sesion_id=self.sesion.pk,
                registro_id=registro.pk,
                relacion_id=registro.registroestudio_set.get().pk,
                produccion_id=produccion.pk,
                fila_id=origen.pk,
                usuario=self.medico,
                motivo='Intento no autorizado.',
            )
        self.assertFalse(ResolucionRespaldoRegistro.objects.exists())

    def test_correcciones_seguras_se_resuelven_en_lote_y_la_ambigua_no(self):
        from eges_import.services_validacion_produccion import (
            confirmar_produccion,
            preparar_validacion_produccion,
        )
        from .services_circuito_consolidado import seleccionar_consolidacion
        from .services_revision_respaldo import (
            agregar_sugerencias_respaldo,
            resolver_respaldo_jefatura_masivo,
        )

        primero = self.registro()
        primero.fecha_del_informe = date(2026, 10, 9)
        primero.save(update_fields=['fecha_del_informe'])
        segundo = self.registro(documento='87654321')
        self.eges()
        self.eges(dni_paciente='87654321')
        self.netterm()
        self.netterm(pedido='2', documento='87654321')
        seleccion = {
            'batch_eges_ids': [self.batch.pk],
            'lote_netterm_ids': [self.lote.pk],
            'fecha_desde': date(2026, 10, 1),
            'fecha_hasta': date(2026, 10, 31),
        }
        preparada = preparar_validacion_produccion(**seleccion)
        produccion = confirmar_produccion(
            usuario=self.usuario,
            firma_esperada=preparada['firma'],
            decisiones={},
            **seleccion,
        )
        seleccionar_consolidacion(
            sesion_id=self.sesion.pk,
            produccion_id=produccion.pk,
            firma=produccion.firma,
            usuario=self.usuario,
        )
        preview = construir_preview_respaldo_fuentes(
            sesion=self.sesion,
            produccion_validada_id=produccion.pk,
        )
        pagina = Paginator(preview['resultados'], 50).get_page(1)
        resumen = agregar_sugerencias_respaldo(pagina, produccion)

        self.assertEqual(resumen['correcciones_seguras'], 1)
        self.assertEqual(resumen['automaticos'], 1)
        resultado = resolver_respaldo_jefatura_masivo(
            sesion=self.sesion,
            produccion=produccion,
            seleccionados=[primero.registroestudio_set.get().pk],
            usuario=self.usuario,
            motivo='Corrección masiva según consolidación.',
        )

        self.assertEqual(resultado['total'], 1)
        self.assertEqual(ResolucionRespaldoRegistro.objects.count(), 1)
        primero.refresh_from_db()
        segundo.refresh_from_db()
        self.assertEqual(primero.fecha_del_informe, date(2026, 10, 10))
        self.assertEqual(segundo.fecha_del_informe, date(2026, 10, 10))

    def test_jefatura_aplica_sugerencias_desde_la_lista_y_conserva_filtros(self):
        from eges_import.services_validacion_produccion import (
            confirmar_produccion,
            preparar_validacion_produccion,
        )
        from .services_circuito_consolidado import seleccionar_consolidacion

        registro = self.registro()
        registro.fecha_del_informe = date(2026, 10, 9)
        registro.save(update_fields=['fecha_del_informe'])
        self.eges()
        self.netterm()
        seleccion = {
            'batch_eges_ids': [self.batch.pk],
            'lote_netterm_ids': [self.lote.pk],
            'fecha_desde': date(2026, 10, 1),
            'fecha_hasta': date(2026, 10, 31),
        }
        preparada = preparar_validacion_produccion(**seleccion)
        produccion = confirmar_produccion(
            usuario=self.usuario,
            firma_esperada=preparada['firma'],
            decisiones={},
            **seleccion,
        )
        seleccionar_consolidacion(
            sesion_id=self.sesion.pk,
            produccion_id=produccion.pk,
            firma=produccion.firma,
            usuario=self.usuario,
        )
        self.client.force_login(self.usuario)
        lista_url = reverse(
            'liquidacion:respaldo_fuentes_preview',
            kwargs={'pk': self.sesion.pk},
        )
        parametros = {
            'produccion_validada': produccion.pk,
            'confirmacion': 'todas',
            'estado_respaldo': 'SIN_RESPALDO',
            'profesional': self.medico.pk,
        }
        pagina = self.client.get(lista_url, parametros)
        self.assertContains(pagina, 'Correcciones sugeridas por EGES canónico')
        self.assertContains(pagina, 'Confirmables automáticamente')
        relacion_id = registro.registroestudio_set.get().pk

        respuesta = self.client.post(
            reverse(
                'liquidacion:respaldo_fuentes_resolver_sugeridos',
                kwargs={'pk': self.sesion.pk},
            ),
            {
                **parametros,
                'lotes_eges': [self.batch.pk],
                'lotes_netterm': [self.lote.pk],
                'relacion_ids': [relacion_id],
                'motivo': 'Corrección masiva desde la consolidación EGES.',
                'page': '1',
            },
        )

        self.assertEqual(respuesta.status_code, 302)
        self.assertIn('profesional=', respuesta.url)
        self.assertIn('estado_respaldo=SIN_RESPALDO', respuesta.url)
        registro.refresh_from_db()
        self.assertEqual(registro.fecha_del_informe, date(2026, 10, 10))
        self.assertEqual(ResolucionRespaldoRegistro.objects.count(), 1)

    def test_ficha_prioriza_dni_y_deja_homonimos_colapsados(self):
        from eges_import.services_validacion_produccion import (
            confirmar_produccion,
            preparar_validacion_produccion,
        )
        from .services_revision_respaldo import construir_revision_respaldo_registro

        registro = self.registro()
        registro.apellido_paciente = 'PEREYRA'
        registro.nombre_paciente = 'LIZ'
        registro.save(update_fields=['apellido_paciente', 'nombre_paciente'])
        self.eges(apellido_nombre='PEREYRA LIZ', medico_informante='OTRO PROFESIONAL')
        self.eges(
            apellido_nombre='PEREYRA LIZ',
            dni_paciente='87654321',
            medico_informante='OTRO PROFESIONAL',
        )
        self.netterm()
        seleccion = {
            'batch_eges_ids': [self.batch.pk],
            'lote_netterm_ids': [self.lote.pk],
            'fecha_desde': date(2026, 10, 1),
            'fecha_hasta': date(2026, 10, 31),
        }
        preparada = preparar_validacion_produccion(**seleccion)
        produccion = confirmar_produccion(
            usuario=self.usuario,
            firma_esperada=preparada['firma'],
            decisiones={},
            **seleccion,
        )

        revision = construir_revision_respaldo_registro(
            registro=registro,
            produccion=produccion,
        )
        eges = revision['practicas'][0]['grupos'][0]

        self.assertGreaterEqual(len(eges['candidatos']), 2)
        self.assertEqual(len(eges['candidatos_principales']), 1)
        self.assertTrue(eges['candidatos_principales'][0]['coincide_documento'])
        self.assertEqual(len(eges['candidatos_por_nombre']), 1)
        self.assertTrue(
            eges['candidatos_principales'][0]['puede_confirmar_autoria_jefatura']
        )

    def test_jefatura_puede_confirmar_autoria_manteniendo_discrepancia_fuente(self):
        from eges_import.services_validacion_produccion import (
            confirmar_produccion,
            preparar_validacion_produccion,
        )
        from .services_circuito_consolidado import seleccionar_consolidacion
        from .services_revision_respaldo import resolver_respaldo_jefatura

        registro = self.registro()
        origen = self.eges(
            medico_informante='OTRO PROFESIONAL',
            medico_actuante='Médico No Especificado',
        )
        self.netterm(informante='')
        seleccion = {
            'batch_eges_ids': [self.batch.pk],
            'lote_netterm_ids': [self.lote.pk],
            'fecha_desde': date(2026, 10, 1),
            'fecha_hasta': date(2026, 10, 31),
        }
        preparada = preparar_validacion_produccion(**seleccion)
        produccion = confirmar_produccion(
            usuario=self.usuario,
            firma_esperada=preparada['firma'],
            decisiones={},
            **seleccion,
        )
        seleccionar_consolidacion(
            sesion_id=self.sesion.pk,
            produccion_id=produccion.pk,
            firma=produccion.firma,
            usuario=self.usuario,
        )
        relacion = registro.registroestudio_set.get()

        resolver_respaldo_jefatura(
            sesion_id=self.sesion.pk,
            registro_id=registro.pk,
            relacion_id=relacion.pk,
            produccion_id=produccion.pk,
            fila_id=origen.pk,
            usuario=self.usuario,
            motivo='Autoría verificada por jefatura en el informe original.',
        )

        evento = ResolucionRespaldoRegistro.objects.get()
        self.assertEqual(evento.evidencia_json['tipo_resolucion'], 'AUTORIA_JEFATURA')
        self.assertEqual(evento.antes_json, evento.despues_json)
        preview = construir_preview_respaldo_fuentes(
            sesion=self.sesion,
            produccion_validada_id=produccion.pk,
        )
        self.assertEqual(preview['resultados'][0]['estado_respaldo'], 'OK_RESPALDO')

    def test_jefatura_confirma_respaldo_netterm_unico_con_trazabilidad(self):
        from eges_import.services_validacion_produccion import (
            confirmar_produccion,
            preparar_validacion_produccion,
        )
        from .services_circuito_consolidado import seleccionar_consolidacion
        from .services_revision_respaldo import resolver_respaldo_netterm_jefatura

        registro = self.registro()
        origen = self.netterm(informante='')
        seleccion = {
            'batch_eges_ids': [self.batch.pk],
            'lote_netterm_ids': [self.lote.pk],
            'fecha_desde': date(2026, 10, 1),
            'fecha_hasta': date(2026, 10, 31),
        }
        preparada = preparar_validacion_produccion(**seleccion)
        produccion = confirmar_produccion(
            usuario=self.usuario,
            firma_esperada=preparada['firma'],
            decisiones={},
            **seleccion,
        )
        seleccionar_consolidacion(
            sesion_id=self.sesion.pk,
            produccion_id=produccion.pk,
            firma=produccion.firma,
            usuario=self.usuario,
        )
        relacion = registro.registroestudio_set.get()

        resolucion = resolver_respaldo_netterm_jefatura(
            sesion_id=self.sesion.pk,
            registro_id=registro.pk,
            relacion_id=relacion.pk,
            produccion_id=produccion.pk,
            fila_id=origen.pk,
            usuario=self.usuario,
            motivo='Autoría comprobada en PACS para respaldo Netterm.',
        )

        self.assertEqual(resolucion.fuente, 'NETTERM')
        self.assertEqual(resolucion.fila_id, origen.pk)
        preview = construir_preview_respaldo_fuentes(
            sesion=self.sesion,
            produccion_validada_id=produccion.pk,
        )
        linea = preview['resultados'][0]['lineas'][0]
        self.assertEqual(linea['estado'], 'OK_NETTERM')
        self.assertEqual(linea['fuente'], 'NETTERM')
        self.assertTrue(linea['validacion_persistida'])
        from .services_revision_respaldo import preparar_netterm_periodo
        self.assertEqual(preparar_netterm_periodo(preview), [])

    def test_lote_confirma_netterm_seguros_y_no_modifica_importes(self):
        from eges_import.services_validacion_produccion import (
            confirmar_produccion,
            preparar_validacion_produccion,
        )
        from .services_circuito_consolidado import seleccionar_consolidacion
        from .services_revision_respaldo import resolver_respaldo_netterm_masivo

        registro = self.registro()
        self.netterm(informante='')
        seleccion = {
            'batch_eges_ids': [self.batch.pk],
            'lote_netterm_ids': [self.lote.pk],
            'fecha_desde': date(2026, 10, 1),
            'fecha_hasta': date(2026, 10, 31),
        }
        preparada = preparar_validacion_produccion(**seleccion)
        produccion = confirmar_produccion(
            usuario=self.usuario,
            firma_esperada=preparada['firma'],
            decisiones={},
            **seleccion,
        )
        seleccionar_consolidacion(
            sesion_id=self.sesion.pk,
            produccion_id=produccion.pk,
            firma=produccion.firma,
            usuario=self.usuario,
        )
        registro.refresh_from_db()
        monto = registro.monto_calculado

        resultado = resolver_respaldo_netterm_masivo(
            sesion=self.sesion,
            produccion=produccion,
            seleccionados=[registro.registroestudio_set.get().pk],
            usuario=self.usuario,
            motivo='Autoría verificada en PACS para el lote Netterm.',
        )

        registro.refresh_from_db()
        self.assertEqual(resultado['total'], 1)
        self.assertEqual(registro.monto_calculado, monto)
        self.assertEqual(ResolucionRespaldoRegistro.objects.get().fuente, 'NETTERM')

    def test_jefatura_anula_una_practica_y_conserva_el_resto_del_registro(self):
        from .services_revision_respaldo import anular_practica_respaldo

        registro = self.registro()
        renal = Estudios.objects.create(
            nombre='ECOGRAFIA RENAL',
            codigo='180113',
            tipo='ECO',
            conteo_regiones=1,
            precio_cober=Decimal('600'),
            precio_otras_os=Decimal('600'),
        )
        linea_a_anular = RegistroEstudio.objects.create(
            registro=registro,
            estudio=renal,
            cantidad=1,
        )
        registro.monto_calculado = registro.calcular_monto()
        registro.save(update_fields=['monto_calculado'])

        resultado = anular_practica_respaldo(
            sesion_id=self.sesion.pk,
            registro_id=registro.pk,
            relacion_id=linea_a_anular.pk,
            produccion_id=None,
            usuario=self.usuario,
            motivo='Práctica no realizada; el paciente sólo tiene abdominal.',
        )

        registro.refresh_from_db()
        linea_a_anular.refresh_from_db()
        self.assertTrue(linea_a_anular.anulado)
        self.assertFalse(registro.anulado)
        self.assertEqual(registro.registroestudio_set.count(), 1)
        self.assertEqual(RegistroEstudio.all_objects.filter(registro=registro).count(), 2)
        self.assertTrue(resultado['cambio_economico'])
        self.assertEqual(registro.monto_calculado, Decimal('1000'))
        self.assertEqual(AnulacionRegistroEstudio.objects.count(), 1)
        self.assertEqual(
            AnulacionRegistroEstudio.objects.get().linea_estudio_id,
            linea_a_anular.pk,
        )
        self.assertEqual(
            [linea['relacion_id'] for linea in self.respaldo()['resultados'][0]['lineas']],
            [registro.registroestudio_set.get().pk],
        )
        self.assertEqual(registro.calcular_monto(), Decimal('1000'))

    def test_no_anula_la_ultima_practica_activa(self):
        from .services_revision_respaldo import anular_practica_respaldo

        registro = self.registro()
        with self.assertRaises(ValidationError):
            anular_practica_respaldo(
                sesion_id=self.sesion.pk,
                registro_id=registro.pk,
                relacion_id=registro.registroestudio_set.get().pk,
                produccion_id=None,
                usuario=self.usuario,
                motivo='No debe permitir anular la única práctica.',
            )
        self.assertFalse(AnulacionRegistroEstudio.objects.exists())

    def test_ficha_permite_anular_una_linea_con_post_y_recalcula(self):
        registro = self.registro()
        renal = Estudios.objects.create(
            nombre='ECOGRAFIA RENAL',
            codigo='180113',
            tipo='ECO',
            conteo_regiones=1,
            precio_cober=Decimal('600'),
            precio_otras_os=Decimal('600'),
        )
        linea = RegistroEstudio.objects.create(
            registro=registro,
            estudio=renal,
            cantidad=1,
        )
        self.client.force_login(self.usuario)
        respuesta = self.client.post(
            reverse(
                'liquidacion:respaldo_fuentes_revisar',
                kwargs={'pk': self.sesion.pk, 'registro_pk': registro.pk},
            ),
            {
                'accion': 'anular_linea',
                'relacion_id': linea.pk,
                'motivo': 'La segunda práctica no fue realizada.',
                'lotes_eges': [self.batch.pk],
                'lotes_netterm': [self.lote.pk],
            },
        )
        self.assertEqual(respuesta.status_code, 302)
        linea.refresh_from_db()
        registro.refresh_from_db()
        self.assertTrue(linea.anulado)
        self.assertFalse(registro.anulado)
        self.assertEqual(registro.registroestudio_set.count(), 1)
        self.assertEqual(AnulacionRegistroEstudio.objects.count(), 1)

    def test_nombre_exacto_o_alias_explicitado_sirve_si_no_hay_codigo_numerico(self):
        self.estudio.codigo = None
        self.estudio.nombre = 'ECO ABDOMINAL'
        self.estudio.save()
        self.registro()
        self.netterm()
        linea = self.respaldo()['resultados'][0]['lineas'][0]
        self.assertEqual(linea['estado'], 'OK_NETTERM')
        self.assertEqual(linea['evidencia'][0]['metodo'], 'NOMBRE_EQUIVALENTE')

    def test_pendiente_realizacion_no_da_ok(self):
        self.registro()
        self.netterm(estado='PENDIENTE', realizada=False)
        self.assertEqual(self.respaldo()['resultados'][0]['estado_respaldo'], 'SIN_RESPALDO')

    def test_realizado_sin_definitivo_queda_en_revision(self):
        self.registro()
        self.netterm(estado='NO_DEFINITIVO')
        self.assertEqual(self.respaldo()['resultados'][0]['estado_respaldo'], 'REVISAR')

    def test_realizacion_noviembre_no_respalda_sesion_octubre(self):
        self.registro()
        self.eges()
        self.netterm(fecha_realizacion=date(2026, 11, 2))
        self.assertEqual(self.respaldo()['resultados'][0]['estado_respaldo'], 'SIN_RESPALDO')

    def test_varias_practicas_combinan_fuentes_y_muestran_respaldo_parcial(self):
        registro = self.registro()
        renal = Estudios.objects.create(nombre='ECOGRAFIA RENAL', codigo='180113', tipo='ECO', conteo_regiones=1)
        RegistroEstudio.objects.create(registro=registro, estudio=renal, cantidad=1)
        self.eges()
        self.assertEqual(self.respaldo()['resultados'][0]['estado_respaldo'], 'PARCIAL')
        self.netterm(codigo='180113', practica='ECOGRAFIA RENAL')
        resultado = self.respaldo()['resultados'][0]
        self.assertEqual(resultado['estado_respaldo'], 'OK_RESPALDO')
        self.assertCountEqual([l['estado'] for l in resultado['lineas']], ['OK_EGES', 'OK_NETTERM'])

    def test_persistir_ok_eges_netterm_no_modifica_datos_ni_control_economico(self):
        registro = self.registro(cantidad=2)
        self.eges(estado_turno='Fin Practica')
        self.netterm()
        RegistroEstudiosPorMedico.objects.filter(pk=registro.pk).update(monto_calculado=Decimal('1234.56'))
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', kwargs={'pk': self.sesion.pk})
        response = self.client.get(url, self.parametros_preview())
        linea = response.context['pagina'][0]['lineas'][0]
        monto_antes = RegistroEstudiosPorMedico.objects.get(pk=registro.pk).monto_calculado
        cantidad_antes = RegistroEstudio.objects.get(registro=registro).cantidad

        guardado = self.validar_linea(linea)

        self.assertEqual(guardado.status_code, 302)
        validacion = ValidacionRespaldoFuenteRegistro.objects.get(linea_estudio_id=linea['relacion_id'])
        self.assertEqual(validacion.estado, 'OK_RESPALDO')
        self.assertEqual(validacion.evidencia_json, linea['evidencia'])
        self.assertEqual(validacion.validado_por, self.usuario)
        self.assertNotIn('12345678', str(validacion.snapshot_json))
        self.assertEqual(RegistroEstudiosPorMedico.objects.get(pk=registro.pk).monto_calculado, monto_antes)
        self.assertEqual(RegistroEstudio.objects.get(registro=registro).cantidad, cantidad_antes)
        self.assertFalse(ResultadoControlEgesRegistro.objects.exists())
        self.assertFalse(RevisionCruceEgesRegistro.objects.exists())

        actualizado = self.client.get(url, {**self.parametros_preview(), 'confirmacion': 'todas'})
        linea_actualizada = actualizado.context['pagina'][0]['lineas'][0]
        self.assertEqual(linea_actualizada['validacion_persistida'].pk, validacion.pk)
        self.assertContains(actualizado, 'OK definitivo de respaldo')
        self.assertNotContains(actualizado, 'Confirmar OK definitivo')
        self.assertRaises(ValidationError, validacion.delete)
        self.assertRaises(
            ValidationError,
            lambda: ValidacionRespaldoFuenteRegistro.objects.filter(pk=validacion.pk).update(estado='ANULADO'),
        )

    def test_persistir_ok_netterm_solo_si_coincide_con_linea_y_profesional(self):
        registro = self.registro(cantidad=1)
        self.netterm()
        RegistroEstudiosPorMedico.objects.filter(pk=registro.pk).update(monto_calculado=Decimal('1234.56'))
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', kwargs={'pk': self.sesion.pk})
        response = self.client.get(url, self.parametros_preview())
        linea = response.context['pagina'][0]['lineas'][0]
        self.assertEqual(linea['estado'], 'OK_NETTERM')

        guardado = self.validar_linea(linea)

        self.assertEqual(guardado.status_code, 302)
        validacion = ValidacionRespaldoFuenteRegistro.objects.get(linea_estudio_id=linea['relacion_id'])
        self.assertEqual([e['origen'] for e in validacion.evidencia_json], ['NETTERM'])
        self.assertEqual(RegistroEstudiosPorMedico.objects.get(pk=registro.pk).monto_calculado, Decimal('1234.56'))
        self.assertFalse(ResultadoControlEgesRegistro.objects.exists())
        self.assertFalse(RevisionCruceEgesRegistro.objects.exists())

    def test_post_respaldo_rechaza_linea_ambigua_y_usuario_sin_permiso(self):
        registro = self.registro()
        otro_medico = get_user_model().objects.create_user(
            username='otro_respaldo', first_name='Otro', last_name='Profesional',
        )
        self.registro(medico=otro_medico)
        self.netterm()
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', kwargs={'pk': self.sesion.pk})
        response = self.client.get(url, self.parametros_preview())
        linea = response.context['pagina'][0]['lineas'][0]
        self.assertEqual(linea['estado'], 'REVISAR')
        self.assertEqual(self.validar_linea(linea).status_code, 302)
        self.assertFalse(ValidacionRespaldoFuenteRegistro.objects.exists())
        self.client.force_login(self.medico)
        self.assertEqual(self.validar_linea(linea).status_code, 302)
        self.assertFalse(ValidacionRespaldoFuenteRegistro.objects.exists())

    def test_post_respaldo_rechaza_snapshot_obsoleto(self):
        registro = self.registro(cantidad=1)
        self.eges()
        self.netterm()
        self.client.force_login(self.usuario)
        response = self.client.get(
            reverse('liquidacion:respaldo_fuentes_preview', kwargs={'pk': self.sesion.pk}),
            self.parametros_preview(),
        )
        linea = response.context['pagina'][0]['lineas'][0]
        RegistroEstudio.objects.filter(registro=registro).update(cantidad=2)

        self.assertEqual(self.validar_linea(linea).status_code, 302)
        self.assertFalse(ValidacionRespaldoFuenteRegistro.objects.exists())

    def test_confirmar_multiples_ok_visibles_es_idempotente_y_no_economico(self):
        registro = self.registro(cantidad=2)
        renal = Estudios.objects.create(nombre='ECOGRAFIA RENAL', codigo='180113', tipo='ECO', conteo_regiones=1)
        renal_linea = RegistroEstudio.objects.create(registro=registro, estudio=renal, cantidad=1)
        self.eges()
        self.eges(codigo_practica='180113', practica='ECOGRAFIA RENAL', hora_turno=time(11))
        self.netterm()
        self.netterm(pedido='2', codigo='180113', practica='ECOGRAFIA RENAL')
        RegistroEstudiosPorMedico.objects.filter(pk=registro.pk).update(monto_calculado=Decimal('1234.56'))
        self.client.force_login(self.usuario)
        preview = self.respaldo()
        lineas = preview['resultados'][0]['lineas']
        self.assertCountEqual([linea['estado'] for linea in lineas], ['OK_EGES', 'OK_EGES'])
        ids = [linea['relacion_id'] for linea in lineas]
        monto_antes = RegistroEstudiosPorMedico.objects.get(pk=registro.pk).monto_calculado
        cantidades_antes = list(RegistroEstudio.objects.filter(registro=registro).order_by('pk').values_list('cantidad', flat=True))

        primera = self.validar_lineas_masivo(preview, ids)
        segunda = self.validar_lineas_masivo(preview, ids)

        self.assertEqual(primera.status_code, 302)
        self.assertEqual(segunda.status_code, 302)
        self.assertEqual(ValidacionRespaldoFuenteRegistro.objects.count(), 2)
        self.assertEqual(RegistroEstudiosPorMedico.objects.get(pk=registro.pk).monto_calculado, monto_antes)
        self.assertEqual(list(RegistroEstudio.objects.filter(registro=registro).order_by('pk').values_list('cantidad', flat=True)), cantidades_antes)
        self.assertEqual(renal_linea.cantidad, 1)
        self.assertFalse(ResultadoControlEgesRegistro.objects.exists())
        self.assertFalse(RevisionCruceEgesRegistro.objects.exists())

    def test_confirmacion_masiva_rechaza_seleccion_invalida_sin_escrituras_parciales(self):
        registro = self.registro()
        self.eges()
        self.netterm()
        RegistroEstudiosPorMedico.objects.filter(pk=registro.pk).update(monto_calculado=Decimal('1234.56'))
        self.client.force_login(self.usuario)
        preview = self.respaldo()
        linea_id = preview['resultados'][0]['lineas'][0]['relacion_id']

        response = self.validar_lineas_masivo(preview, [linea_id, 999999])

        self.assertEqual(response.status_code, 302)
        self.assertFalse(ValidacionRespaldoFuenteRegistro.objects.exists())
        registro.refresh_from_db()
        self.assertEqual(registro.monto_calculado, Decimal('1234.56'))

    @override_settings(SECURE_SSL_REDIRECT=False, SESSION_ENGINE='django.contrib.sessions.backends.signed_cookies')
    def test_vista_restringida_renderiza_respaldo_y_no_admite_escrituras(self):
        registro = self.registro()
        self.netterm()
        url = reverse('liquidacion:respaldo_fuentes_preview', kwargs={'pk': self.sesion.pk})
        self.client.force_login(self.medico)
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.usuario)
        with CaptureQueriesContext(connection) as consultas:
            response = self.client.get(url, {'lotes_eges': [self.batch.pk], 'lotes_netterm': [self.lote.pk]})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'OK de respaldo Netterm')
        self.assertContains(response, 'no modifica montos')
        self.assertEqual(response.context['pagina'][0]['registro'].pk, registro.pk)
        self.assertFalse(any(q['sql'].lstrip().upper().startswith(('INSERT ', 'UPDATE ', 'DELETE ')) for q in consultas))
        self.assertEqual(self.client.post(url).status_code, 405)

    def test_confirma_64_practicas_de_un_registro_sin_limite_erroneo_de_50(self):
        from .services_respaldo_fuentes import registrar_validaciones_respaldo_fuentes
        registro = self.registro()
        self.eges()
        for indice in range(63):
            codigo = str(180500 + indice)
            estudio = Estudios.objects.create(nombre=f'ECO SINTETICA {indice}', codigo=codigo,
                tipo='ECO', conteo_regiones=1)
            RegistroEstudio.objects.create(registro=registro, estudio=estudio, cantidad=1)
            self.eges(codigo_practica=codigo, practica=estudio.nombre)
        RegistroEstudiosPorMedico.objects.filter(pk=registro.pk).update(monto_calculado=Decimal('1234.56'))
        antes = list(RegistroEstudio.objects.filter(registro=registro).order_by('pk').values())
        preview = self.respaldo(confirmacion='pendientes', estado_respaldo='OK_RESPALDO')
        lineas = preview['resultados'][0]['lineas']
        self.assertEqual(len(lineas), 64)
        resultado = registrar_validaciones_respaldo_fuentes(sesion=self.sesion,
            linea_ids=[linea['relacion_id'] for linea in lineas], batch_eges_ids=[self.batch.pk],
            lote_netterm_ids=[self.lote.pk], firma_fuentes_esperada=preview['firma_fuentes'],
            pagina=1, filtros={'confirmacion': 'pendientes', 'estado_respaldo': 'OK_RESPALDO'}, usuario=self.usuario)
        self.assertEqual(resultado['creadas'], 64)
        self.assertEqual(self.respaldo(confirmacion='pendientes')['total'], 0)
        self.assertEqual(len(self.respaldo(confirmacion='confirmadas')['resultados'][0]['lineas']), 64)
        registro.refresh_from_db()
        self.assertEqual(registro.monto_calculado, Decimal('1234.56'))
        self.assertEqual(list(RegistroEstudio.objects.filter(registro=registro).order_by('pk').values()), antes)

    def test_filtro_confirmacion_separa_lineas_de_un_mismo_registro_sin_borrar_historial(self):
        registro = self.registro()
        renal = Estudios.objects.create(nombre='ECOGRAFIA RENAL', codigo='180113', tipo='ECO', conteo_regiones=1)
        RegistroEstudio.objects.create(registro=registro, estudio=renal, cantidad=1)
        self.eges()
        self.netterm(codigo='180113', practica='ECOGRAFIA RENAL')
        self.client.force_login(self.usuario)
        preview = self.respaldo()
        linea = preview['resultados'][0]['lineas'][0]
        self.validar_linea(linea)
        pendientes = self.respaldo(confirmacion='pendientes')['resultados'][0]['lineas']
        confirmadas = self.respaldo(confirmacion='confirmadas')['resultados'][0]['lineas']
        self.assertEqual(len(pendientes), 1)
        self.assertNotEqual(pendientes[0]['relacion_id'], linea['relacion_id'])
        self.assertEqual([l['relacion_id'] for l in confirmadas], [linea['relacion_id']])
        self.assertEqual(len(self.respaldo(confirmacion='todas')['resultados'][0]['lineas']), 2)
        url = reverse('liquidacion:respaldo_fuentes_preview', kwargs={'pk': self.sesion.pk})
        pagina = self.client.get(url, self.parametros_preview())
        self.assertEqual(pagina.context['confirmacion'], 'pendientes')
        self.assertEqual(len(pagina.context['pagina'][0]['lineas']), 1)
        historial = self.client.get(url, {**self.parametros_preview(), 'confirmacion': 'confirmadas'})
        self.assertContains(historial, 'OK definitivo de respaldo')
        self.assertEqual(ValidacionRespaldoFuenteRegistro.objects.count(), 1)

    def caso_autoria_manual(self):
        registro = self.registro()
        eges = self.eges(cantidad=1)
        netterm = self.netterm(informante='OTRO PROFESIONAL')
        linea = self.respaldo()['resultados'][0]['lineas'][0]
        self.assertEqual(linea['estado'], 'REVISAR')
        self.assertTrue(linea['puede_confirmar_autoria_eges'])
        return registro, eges, netterm, linea

    def confirmar_autoria_manual(self, linea, **cambios):
        from .services_respaldo_fuentes import registrar_validacion_respaldo_fuente
        datos = dict(sesion=self.sesion, linea_id=linea['relacion_id'],
            batch_eges_ids=[self.batch.pk], lote_netterm_ids=[self.lote.pk],
            firma_esperada=linea['firma_validacion'], usuario=self.usuario,
            motivo_autoria='Informe verificado: EGES acredita al profesional; informante Netterm incorrecto.')
        return registrar_validacion_respaldo_fuente(**{**datos, **cambios})

    def test_autoria_manual_conserva_fuentes_montos_y_firma_original_y_libera_respaldo(self):
        from .services_respaldo_fuentes import registros_con_respaldo_vigente
        registro, eges, netterm, linea = self.caso_autoria_manual()
        registro.refresh_from_db()
        antes = (registro.monto_calculado, registro.horario)
        originales = (dict(netterm.normalizados_json), eges.medico_informante)
        validacion, creada = self.confirmar_autoria_manual(linea)
        self.assertTrue(creada)
        self.assertEqual(validacion.firma_snapshot, linea['firma_validacion'])
        self.assertEqual(validacion.snapshot_json['estado_respaldo'], 'REVISAR')
        self.assertEqual(validacion.snapshot_json['autoria_fuentes'], linea['autoria_fuentes'])
        self.assertTrue(validacion.snapshot_json['resolucion_autoria']['motivo'])
        self.assertEqual([e['origen'] for e in validacion.evidencia_json], ['EGES'])
        actual = self.respaldo()['resultados'][0]
        self.assertEqual(actual['estado_respaldo'], 'OK_RESPALDO')
        self.assertEqual(actual['lineas'][0]['estado'], 'OK_EGES')
        self.assertEqual(actual['lineas'][0]['validacion_persistida'].pk, validacion.pk)
        self.assertFalse(actual['lineas'][0]['reafirmado_netterm'])
        self.assertEqual(self.respaldo(confirmacion='pendientes')['total'], 0)
        self.assertEqual(self.respaldo(confirmacion='confirmadas')['total'], 1)
        self.assertIn(registro.pk, registros_con_respaldo_vigente(self.sesion))
        self.assertFalse(self.confirmar_autoria_manual(linea)[1])
        registro.refresh_from_db(); eges.refresh_from_db(); netterm.refresh_from_db()
        self.assertEqual((registro.monto_calculado, registro.horario), antes)
        self.assertEqual((netterm.normalizados_json, eges.medico_informante), originales)

    def test_autoria_manual_exige_motivo_permiso_y_sesion_abierta(self):
        registro, eges, netterm, linea = self.caso_autoria_manual()
        administrativo = get_user_model().objects.create_user(username='admin_sintetico', rol='administrativo')
        for datos in ({'motivo_autoria': ''}, {'motivo_autoria': ' '}, {'motivo_autoria': 'x' * 2001},
                      {'usuario': self.medico}, {'usuario': administrativo}):
            with self.subTest(datos=datos), self.assertRaises(ValidationError):
                self.confirmar_autoria_manual(linea, **datos)
        for estado in ['CERRADA', 'FACTURADA', 'PAGADA']:
            SesionContable.objects.filter(pk=self.sesion.pk).update(estado=estado)
            with self.subTest(estado=estado), self.assertRaises(ValidationError):
                self.confirmar_autoria_manual(linea)
        self.assertFalse(ValidacionRespaldoFuenteRegistro.objects.exists())

    def test_autoria_manual_no_desbloquea_evidencia_compartida_o_eges_no_confiable(self):
        registro, eges, netterm, linea = self.caso_autoria_manual()
        duplicado = self.registro()
        with self.assertRaises(ValidationError):
            self.confirmar_autoria_manual(linea)
        RegistroEstudiosPorMedico.objects.filter(pk=duplicado.pk).update(anulado=True)
        for cambios in [{'cantidad': 0}, {'estado_turno': 'Cancelado'}, {'medico_informante': 'OTRO PROFESIONAL'}]:
            eges.cantidad, eges.estado_turno, eges.medico_informante = 1, 'Informado', 'PUENTE CARLOS'
            for campo, valor in cambios.items():
                setattr(eges, campo, valor)
            eges.save()
            actual = self.respaldo()['resultados'][0]['lineas'][0]
            with self.subTest(cambios=cambios), self.assertRaises(ValidationError):
                self.confirmar_autoria_manual(actual)
        self.assertFalse(ValidacionRespaldoFuenteRegistro.objects.exists())

    def test_autoria_manual_no_se_reutiliza_si_cambia_el_informante_o_el_registro(self):
        registro, eges, netterm, linea = self.caso_autoria_manual()
        self.confirmar_autoria_manual(linea)
        netterm.normalizados_json = {**netterm.normalizados_json, 'informante': 'TERCER PROFESIONAL'}
        # Simula una alteracion externa del origen, fuera de las rutas de escritura de la app.
        type(netterm).objects.filter(pk=netterm.pk).update(normalizados_json=netterm.normalizados_json)
        nueva = self.respaldo()['resultados'][0]['lineas'][0]
        self.assertEqual(nueva['estado'], 'REVISAR')
        self.assertFalse(nueva['validacion_persistida'])
        self.assertNotEqual(nueva['firma_validacion'], linea['firma_validacion'])
        with self.assertRaises(ValidationError):
            self.confirmar_autoria_manual(linea)
        self.assertEqual(ValidacionRespaldoFuenteRegistro.objects.count(), 1)

    @override_settings(SECURE_SSL_REDIRECT=False, SESSION_ENGINE='django.contrib.sessions.backends.signed_cookies')
    def test_pantalla_confirma_autoria_con_motivo_y_recupera_historial(self):
        registro, eges, netterm, linea = self.caso_autoria_manual()
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', kwargs={'pk': self.sesion.pk})
        pagina = self.client.get(url, self.parametros_preview())
        self.assertContains(pagina, 'Confirmar autoría con EGES')
        self.assertContains(pagina, 'OTRO PROFESIONAL')
        datos = {**self.parametros_preview(), 'relacion_id': linea['relacion_id'],
            'firma_validacion': linea['firma_validacion'], 'accion': 'confirmar_autoria_eges',
            'motivo_autoria': 'Verificado en el informe original.', 'confirmacion': 'pendientes'}
        respuesta = self.client.post(reverse('liquidacion:respaldo_fuentes_validar', kwargs={'pk': self.sesion.pk}), datos)
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(ValidacionRespaldoFuenteRegistro.objects.count(), 1)
        historial = self.client.get(url, {**self.parametros_preview(), 'confirmacion': 'confirmadas'})
        self.assertContains(historial, 'Autoría confirmada con EGES.')
        self.assertContains(historial, 'Verificado en el informe original.')
        self.assertNotContains(historial, 'name="motivo_autoria"')
        self.assertEqual(self.client.get(url, self.parametros_preview()).context['preview']['total'], 0)

    def test_autoria_manual_funciona_con_produccion_consolidada_y_conserva_su_firma(self):
        from eges_import.services_validacion_produccion import preparar_validacion_produccion, confirmar_produccion
        from .services_respaldo_fuentes import registros_con_respaldo_vigente
        registro = self.registro()
        eges = self.eges(cantidad=1)
        netterm = self.netterm()
        seleccion = dict(batch_eges_ids=[self.batch.pk], lote_netterm_ids=[self.lote.pk],
            fecha_desde=date(2026, 10, 1), fecha_hasta=date(2026, 10, 31))
        preparacion = preparar_validacion_produccion(**seleccion)
        decisiones = {item['id']: {'accion': f'VINCULAR:{eges.pk}', 'modalidad': 'ECO'}
                      for item in preparacion['excepciones']}
        consolidacion = confirmar_produccion(usuario=self.usuario, firma_esperada=preparacion['firma'],
            decisiones=decisiones, **seleccion)
        firma_original = consolidacion.firma
        netterm.normalizados_json = {**netterm.normalizados_json,
            'informante': 'OTRO PROFESIONAL', 'tecnico': 'TERCER PROFESIONAL'}
        # Simula una alteracion externa del origen, fuera de las rutas de escritura de la app.
        type(netterm).objects.filter(pk=netterm.pk).update(normalizados_json=netterm.normalizados_json)
        preview = construir_preview_respaldo_fuentes(sesion=self.sesion, produccion_validada_id=consolidacion.pk)
        linea = preview['resultados'][0]['lineas'][0]
        self.assertTrue(linea['puede_confirmar_autoria_eges'])
        validacion, creada = self.confirmar_autoria_manual(linea, produccion_validada_id=consolidacion.pk)
        self.assertTrue(creada)
        self.assertEqual(validacion.snapshot_json['produccion_validada_id'], consolidacion.pk)
        actual = construir_preview_respaldo_fuentes(sesion=self.sesion, produccion_validada_id=consolidacion.pk)
        self.assertEqual(actual['resultados'][0]['lineas'][0]['estado'], 'OK_EGES')
        self.assertIn(registro.pk, registros_con_respaldo_vigente(self.sesion))
        consolidacion.refresh_from_db()
        self.assertEqual(consolidacion.firma, firma_original)

    def netterm_tecnico_sintetico(self, tecnico='PUENTE CARLOS', **datos):
        fila = self.netterm(informante='OTRO PROFESIONAL', **datos)
        # Preparacion de fixture: las fuentes no se modifican desde la interfaz.
        fila.normalizados_json = {**fila.normalizados_json, 'tecnico': tecnico}
        type(fila).objects.filter(pk=fila.pk).update(normalizados_json=fila.normalizados_json)
        return fila

    def test_tecnico_netterm_coincidente_reafirma_eges_y_no_requiere_override(self):
        registro = self.registro()
        self.eges(cantidad=1)
        self.netterm_tecnico_sintetico()
        linea = self.respaldo()['resultados'][0]['lineas'][0]
        self.assertEqual(linea['estado'], 'OK_EGES')
        self.assertTrue(linea['reafirmado_netterm'])
        self.assertFalse(linea['puede_confirmar_autoria_eges'])
        autoria = next(a for a in linea['snapshot_validacion']['autoria_fuentes'] if a['origen'] == 'NETTERM')
        self.assertEqual(autoria['rol_coincidente'], 'tecnico')
        self.assertIn('PUENTE CARLOS', autoria['nombres'])

    def test_tecnico_netterm_sin_eges_respalda_y_su_cambio_invalida_aprobacion(self):
        registro = self.registro()
        fila = self.netterm_tecnico_sintetico()
        linea = self.respaldo()['resultados'][0]['lineas'][0]
        self.assertEqual(linea['estado'], 'OK_NETTERM')
        self.client.force_login(self.usuario)
        self.validar_linea(linea)
        self.assertTrue(self.respaldo()['resultados'][0]['lineas'][0]['validacion_persistida'])
        type(fila).objects.filter(pk=fila.pk).update(normalizados_json={**fila.normalizados_json, 'tecnico': 'TERCER PROFESIONAL'})
        nueva = self.respaldo()['resultados'][0]['lineas'][0]
        self.assertEqual(nueva['estado'], 'REVISAR')
        self.assertFalse(nueva['validacion_persistida'])
        self.assertNotEqual(nueva['firma_validacion'], linea['firma_validacion'])

    def test_tecnico_no_desplaza_eges_de_otro_profesional_ni_acepta_dos_declaraciones(self):
        registro = self.registro()
        eges = self.eges(medico_informante='OTRO PROFESIONAL', medico_actuante='')
        self.netterm_tecnico_sintetico()
        self.assertEqual(self.respaldo()['resultados'][0]['lineas'][0]['estado'], 'REVISAR')
        eges.medico_informante = 'PUENTE CARLOS'
        eges.save(update_fields=['medico_informante'])
        self.registro()
        resultado = self.respaldo()
        self.assertTrue(all(l['estado'] == 'REVISAR' for r in resultado['resultados'] for l in r['lineas']))
        self.assertTrue(any('más de una línea' in m for r in resultado['resultados'] for l in r['lineas'] for m in l['motivos']))

    def test_operador_y_solicitante_no_sustituyen_informante_o_tecnico(self):
        self.registro()
        fila = self.netterm(informante='OTRO PROFESIONAL')
        type(fila).objects.filter(pk=fila.pk).update(normalizados_json={**fila.normalizados_json,
            'tecnico': '', 'operador': 'PUENTE CARLOS', 'solicitante': 'PUENTE CARLOS'})
        self.assertEqual(self.respaldo()['resultados'][0]['lineas'][0]['estado'], 'REVISAR')

    def test_regla_tecnico_conserva_ok_previo_cuando_ya_coincidia_informante(self):
        from unittest.mock import patch
        from .services_respaldo_fuentes import registrar_validacion_respaldo_fuente
        self.registro()
        self.eges()
        fila = self.netterm()
        type(fila).objects.filter(pk=fila.pk).update(normalizados_json={**fila.normalizados_json, 'tecnico': 'TERCER PROFESIONAL'})
        with patch('liquidacion.services_respaldo_fuentes._nombres_netterm', side_effect=lambda origen: (origen.get('informante'),)):
            anterior = self.respaldo()['resultados'][0]['lineas'][0]
            validacion, _ = registrar_validacion_respaldo_fuente(sesion=self.sesion,
                linea_id=anterior['relacion_id'], batch_eges_ids=[self.batch.pk], lote_netterm_ids=[self.lote.pk],
                firma_esperada=anterior['firma_validacion'], usuario=self.usuario)
        nueva = self.respaldo()['resultados'][0]['lineas'][0]
        self.assertEqual(nueva['firma_validacion'], anterior['firma_validacion'])
        self.assertEqual(nueva['validacion_persistida'].pk, validacion.pk)

    def test_regla_tecnico_conserva_revision_manual_anterior_sobre_misma_evidencia(self):
        from unittest.mock import patch
        from .services_respaldo_fuentes import registros_con_respaldo_vigente
        registro = self.registro()
        self.eges(cantidad=1)
        self.netterm_tecnico_sintetico()
        with patch('liquidacion.services_respaldo_fuentes._nombres_netterm', side_effect=lambda origen: (origen.get('informante'),)):
            anterior = self.respaldo()['resultados'][0]['lineas'][0]
            validacion, _ = self.confirmar_autoria_manual(anterior)
        nueva = self.respaldo()['resultados'][0]['lineas'][0]
        self.assertEqual(nueva['estado'], 'OK_EGES')
        self.assertEqual(nueva['validacion_persistida'].pk, validacion.pk)
        self.assertEqual(nueva['resolucion_autoria']['motivo'], validacion.snapshot_json['resolucion_autoria']['motivo'])
        self.assertIn(registro.pk, registros_con_respaldo_vigente(self.sesion))
        self.assertEqual(ValidacionRespaldoFuenteRegistro.objects.count(), 1)

    def test_tecnico_se_acepta_tambien_desde_consolidacion(self):
        from eges_import.services_validacion_produccion import preparar_validacion_produccion, confirmar_produccion
        registro = self.registro()
        eges = self.eges(cantidad=1)
        self.netterm_tecnico_sintetico()
        seleccion = dict(batch_eges_ids=[self.batch.pk], lote_netterm_ids=[self.lote.pk],
            fecha_desde=date(2026, 10, 1), fecha_hasta=date(2026, 10, 31))
        p = preparar_validacion_produccion(**seleccion)
        decisiones = {item['id']: {'accion': f'VINCULAR:{eges.pk}', 'modalidad': 'ECO'} for item in p['excepciones']}
        consolidacion = confirmar_produccion(usuario=self.usuario, firma_esperada=p['firma'], decisiones=decisiones, **seleccion)
        resultado = construir_preview_respaldo_fuentes(sesion=self.sesion, produccion_validada_id=consolidacion.pk)
        self.assertEqual(resultado['resultados'][0]['lineas'][0]['estado'], 'OK_EGES')
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', kwargs={'pk': self.sesion.pk})
        pagina = self.client.get(url, {'produccion_validada': consolidacion.pk})
        self.assertContains(pagina, 'campo técnico de Netterm')
