from datetime import date, time
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from eges_import.models import ProduccionValidada
from eges_import.services_validacion_produccion import preparar_validacion_produccion, confirmar_produccion
from eges_import.tests_produccion import FuentesSinteticasMixin
from .models import (Estudios, RegistroEstudio, RegistroEstudiosPorMedico, SesionContable,
    AjusteHorarioConsolidado, RevisionEconomicaConsolidada, SeleccionLiquidacionConsolidada,
    ControlEgesSesion, ResultadoControlEgesRegistro)
from .services_respaldo_fuentes import construir_preview_respaldo_fuentes, registrar_validacion_respaldo_fuente
from .services_circuito_consolidado import (seleccionar_consolidacion, preparar_circuito, proponer_economia,
    confirmar_economia, seleccion_vigente)
from .services_eges import resumir_control_eges_sesion
from .services_auditoria import evaluar_gate_consistencia_sesion


@override_settings(SECURE_SSL_REDIRECT=False, SESSION_ENGINE='django.contrib.sessions.backends.signed_cookies')
class CircuitoConsolidadoTest(FuentesSinteticasMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.medico = get_user_model().objects.create_user(username='residente_circuito', first_name='Carlos',
            last_name='Puente', rol='medico_residente', perfil_completo=True)
        self.sesion = SesionContable.objects.create(mes=10, año=2026, estado='REVISION')
        self.estudio = Estudios.objects.create(nombre='ECOGRAFIA COMPLETA DE ABDOMEN', codigo='180112',
            tipo='ECO', conteo_regiones=1, precio_cober=1000, precio_otras_os=1000)

    def preparar(self, numero=1, confirmar_respaldo=True, seleccionar=True, fila_eges=None):
        registros = []
        for indice in range(numero):
            documento = str(12345000 + indice)
            if fila_eges is None:
                self.netterm(pedido=str(indice), documento=documento, fecha_pedido=date(2026, 10, 8),
                    fecha_realizacion=date(2026, 10, 9), hora_realizacion='10:00:00')
            else:
                self.eges(dni_paciente=documento, practica=self.estudio.nombre, codigo_practica=self.estudio.codigo,
                          fecha_turno=date(2026, 10, 9), cantidad=1, **fila_eges)
            registro = RegistroEstudiosPorMedico.objects.create(sesion_contable=self.sesion, medico=self.medico,
                nombre_paciente='SINTETICO', apellido_paciente='QA', dni_paciente=documento,
                fecha_del_informe=date(2026, 10, 9), horario='EXTRA', monto_calculado=1000)
            RegistroEstudio.objects.create(registro=registro, estudio=self.estudio, cantidad=1)
            RegistroEstudiosPorMedico.objects.filter(pk=registro.pk).update(monto_calculado=registro.calcular_monto())
            registros.append(registro)
        seleccion = dict(batch_eges_ids=[self.batch.pk], lote_netterm_ids=[self.lote.pk],
            fecha_desde=date(2026, 10, 1), fecha_hasta=date(2026, 10, 31))
        p = preparar_validacion_produccion(**seleccion)
        self.produccion = confirmar_produccion(usuario=self.usuario, firma_esperada=p['firma'], decisiones={}, **seleccion)
        if seleccionar:
            self.activar()
        if confirmar_respaldo:
            preview = construir_preview_respaldo_fuentes(sesion=self.sesion, produccion_validada_id=self.produccion.pk)
            for item in preview['resultados']:
                for linea in item['lineas']:
                    registrar_validacion_respaldo_fuente(sesion=self.sesion, linea_id=linea['relacion_id'],
                        batch_eges_ids=[self.batch.pk], lote_netterm_ids=[self.lote.pk],
                        firma_esperada=linea['firma_validacion'], usuario=self.usuario, produccion_validada_id=self.produccion.pk)
        return registros

    def activar(self):
        return seleccionar_consolidacion(sesion_id=self.sesion.pk, produccion_id=self.produccion.pk,
            firma=self.produccion.firma, usuario=self.usuario)

    def propuestas(self):
        contexto = preparar_circuito(self.sesion, self.produccion.pk)
        return {str(item['registro'].pk): proponer_economia(contexto, item, self.usuario)['firma']
                for item in contexto['filas']}

    def confirmar(self, firmas=None, **datos):
        return confirmar_economia(sesion_id=self.sesion.pk, produccion_id=self.produccion.pk,
            firmas=firmas or self.propuestas(), usuario=datos.pop('usuario', self.usuario),
            motivo=datos.pop('motivo', 'Revisión económica de prueba'), **datos)

    def pagina_horario_confirmado(self, fila_eges=None):
        if fila_eges is not None:
            self.estudio.nombre = 'ECO MAMARIA'
            self.estudio.save(update_fields=['nombre'])
        self.preparar(confirmar_respaldo=False, fila_eges=fila_eges)
        self.client.force_login(self.usuario)
        preview = construir_preview_respaldo_fuentes(sesion=self.sesion, produccion_validada_id=self.produccion.pk)
        linea = preview['resultados'][0]['lineas'][0]
        respuesta = self.client.post(reverse('liquidacion:respaldo_fuentes_validar', args=[self.sesion.pk]), {
            'relacion_id': linea['relacion_id'], 'firma_validacion': linea['firma_validacion'],
            'produccion_validada_id': self.produccion.pk,
            'lotes_eges': [self.batch.pk], 'lotes_netterm': [self.lote.pk],
        })
        self.assertEqual(respuesta.status_code, 302)
        antes = list(RegistroEstudiosPorMedico.objects.values())
        pagina = self.client.get(reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk]),
                                 {'etapa': 'economia'})
        self.assertContains(pagina, 'Respaldo confirmado')
        self.assertEqual(antes, list(RegistroEstudiosPorMedico.objects.values()))
        self.assertFalse(AjusteHorarioConsolidado.objects.exists())
        self.assertFalse(RevisionEconomicaConsolidada.objects.exists())
        return pagina

    def test_horario_mamaria_1918(self):
        pagina = self.pagina_horario_confirmado(dict(tipo_atencion='Ambulatorio', tipo_turno=None, hora_turno=time(19, 18)))
        item = pagina.context['pagina'][0]
        self.assertIn('propuesta', item, item.get('error_economico'))
        self.assertEqual(item['propuesta']['datos']['horario_nuevo'], 'EXTRA')
        self.assertContains(pagina, 'Extra Residencia (100%) · Diferencia')
        self.assertContains(pagina, 'EGES · Turno: 2026-10-09 · 19:18:00')

    def test_horario_mamaria_intra(self):
        pagina = self.pagina_horario_confirmado(dict(tipo_atencion='Ambulatorio', tipo_turno='Desconocido', hora_turno=time(11)))
        self.assertEqual(pagina.context['pagina'][0]['propuesta']['datos']['horario_nuevo'], 'INTRA')

    def test_horario_mamaria_sin_hora(self):
        pagina = self.pagina_horario_confirmado(dict(tipo_atencion='Ambulatorio', tipo_turno=None, hora_turno=None))
        self.assertNotIn('propuesta', pagina.context['pagina'][0])
        self.assertContains(pagina, 'Hora Turno/Desde')

    def test_horario_mamaria_atencion_ambigua(self):
        pagina = self.pagina_horario_confirmado(dict(tipo_atencion='Sin clasificar', tipo_turno=None, hora_turno=time(19, 18)))
        self.assertNotIn('propuesta', pagina.context['pagina'][0])
        self.assertContains(pagina, 'El tipo de atención EGES')

    def test_horario_netterm_confirmado(self):
        pagina = self.pagina_horario_confirmado()
        datos = pagina.context['pagina'][0]['propuesta']['datos']
        self.assertEqual(datos['horario_nuevo'], 'INTRA')
        self.assertEqual(datos['evidencia_horario']['fuentes'][0]['origen'], 'NETTERM')

    def test_previews_no_escriben_y_conservan_respaldo_separado_de_economia(self):
        self.preparar()
        antes = list(RegistroEstudiosPorMedico.objects.values())
        with CaptureQueriesContext(connection) as consultas:
            contexto = preparar_circuito(self.sesion, self.produccion.pk)
            propuesta = proponer_economia(contexto, contexto['filas'][0], self.usuario)
        self.assertEqual(propuesta['datos']['monto_anterior'], '1000.00')
        self.assertEqual(propuesta['datos']['monto_nuevo'], '500.00')
        self.assertEqual(propuesta['datos']['horario_nuevo'], 'INTRA')
        self.assertFalse(any(q['sql'].lstrip().upper().startswith(('INSERT ', 'UPDATE ', 'DELETE ')) for q in consultas))
        self.assertEqual(antes, list(RegistroEstudiosPorMedico.objects.values()))
        self.assertFalse(RevisionEconomicaConsolidada.objects.exists())

    def test_lote_aplica_importes_y_historial_y_cierre_usa_revisiones(self):
        registros = self.preparar(numero=2)
        self.assertEqual(resumir_control_eges_sesion(self.sesion)['pendientes'], 2)
        resultado = self.confirmar()
        self.assertEqual(resultado, {'confirmadas': 2, 'ajustes': 2, 'total': 2})
        self.assertEqual(AjusteHorarioConsolidado.objects.count(), 2)
        self.assertEqual(RevisionEconomicaConsolidada.objects.count(), 2)
        for registro in registros:
            registro.refresh_from_db()
            self.assertEqual(registro.monto_calculado, Decimal('500'))
            self.assertEqual(registro.horario, 'INTRA')
        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertEqual(resumen['pendientes'], 0)
        self.assertEqual(resumen['origen'], 'CONSOLIDADO')
        self.assertFalse(any('Circuito consolidado ECO' in m for m in evaluar_gate_consistencia_sesion(self.sesion, 'CERRADA')['bloqueantes']))

    def test_staff_confirma_sin_modificar_monto_ni_crear_ajuste(self):
        self.medico.rol = 'medico_staff'
        self.medico.save(update_fields=['rol'])
        registros = self.preparar()
        antes = list(RegistroEstudiosPorMedico.objects.values())
        resultado = self.confirmar()
        self.assertEqual(resultado['ajustes'], 0)
        self.assertEqual(antes, list(RegistroEstudiosPorMedico.objects.values()))
        self.assertEqual(RevisionEconomicaConsolidada.objects.count(), 1)

    def test_sin_respaldo_confirmado_no_propone_importe(self):
        self.preparar(confirmar_respaldo=False)
        contexto = preparar_circuito(self.sesion, self.produccion.pk)
        self.assertEqual(contexto['filas'][0]['etapa'], 'confirmar_respaldo')
        with self.assertRaises(ValidationError):
            proponer_economia(contexto, contexto['filas'][0], self.usuario)

    def test_lote_obsoleto_no_escribe_ningun_ajuste(self):
        registros = self.preparar(numero=2)
        firmas = self.propuestas()
        RegistroEstudiosPorMedico.objects.filter(pk=registros[1].pk).update(monto_calculado=1234)
        with self.assertRaises(ValidationError):
            self.confirmar(firmas)
        self.assertFalse(AjusteHorarioConsolidado.objects.exists())
        self.assertFalse(RevisionEconomicaConsolidada.objects.exists())
        registros[0].refresh_from_db()
        self.assertEqual(registros[0].monto_calculado, Decimal('1000'))

    def test_falla_durante_lote_revierte_todo(self):
        from .services_horario_consolidado import aplicar_horario_consolidado
        self.preparar(numero=2)
        firmas = self.propuestas()
        llamadas = []
        def aplicar(**datos):
            llamadas.append(datos['registro_id'])
            if len(llamadas) == 2:
                raise ValidationError('Falla sintética')
            return aplicar_horario_consolidado(**datos)
        with patch('liquidacion.services_circuito_consolidado.aplicar_horario_consolidado', side_effect=aplicar):
            with self.assertRaises(ValidationError):
                self.confirmar(firmas)
        self.assertFalse(AjusteHorarioConsolidado.objects.exists())
        self.assertFalse(RevisionEconomicaConsolidada.objects.exists())
        self.assertTrue(all(r.monto_calculado == Decimal('1000') for r in RegistroEstudiosPorMedico.objects.all()))

    def test_cambio_registro_tarifa_o_fuente_reabre_revision_sin_borrar_eventos(self):
        registros = self.preparar()
        self.confirmar()
        self.estudio.precio_cober = 1200
        self.estudio.save(update_fields=['precio_cober'])
        self.assertEqual(preparar_circuito(self.sesion, self.produccion.pk)['filas'][0]['etapa'], 'economia')
        self.assertEqual(RevisionEconomicaConsolidada.objects.count(), 1)
        self.assertGreater(resumir_control_eges_sesion(self.sesion)['pendientes'], 0)

    def test_permisos_motivo_y_sesion_pagada(self):
        self.preparar()
        firmas = self.propuestas()
        with self.assertRaises(ValidationError):
            self.confirmar(firmas, motivo='')
        with self.assertRaises(ValidationError):
            self.confirmar(firmas, usuario=self.medico)
        SesionContable.objects.filter(pk=self.sesion.pk).update(estado='PAGADA')
        with self.assertRaises(ValidationError):
            self.confirmar(firmas)
        self.assertFalse(RevisionEconomicaConsolidada.objects.exists())

    def test_seleccion_y_eventos_no_se_borran_y_consulta_recupera_fuente(self):
        self.preparar()
        evento = seleccion_vigente(self.sesion)
        self.assertEqual(self.activar().pk, evento.pk)
        with self.assertRaises(ValidationError):
            evento.delete()
        self.client.force_login(self.usuario)
        pagina = self.client.get(reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk]))
        self.assertEqual(pagina.status_code, 200)
        self.assertEqual(pagina.context['produccion_validada'].pk, self.produccion.pk)
        self.assertContains(pagina, '2 · Horario e importes')

    def test_lista_sesiones_acepta_resolucion_jefatura_como_respaldo_persistido(self):
        from .models import ResolucionRespaldoRegistro

        self.eges(
            dni_paciente='12345000',
            fecha_turno=date(2026, 10, 9),
            tipo_atencion='Citado',
            estado_informe='Informado',
        )
        registros = self.preparar(confirmar_respaldo=False)
        registro = registros[0]
        preview = construir_preview_respaldo_fuentes(
            sesion=self.sesion,
            produccion_validada_id=self.produccion.pk,
        )
        linea = preview['resultados'][0]['lineas'][0]
        relacion = registro.registroestudio_set.get(pk=linea['relacion_id'])
        snapshot = {
            'registro_id': registro.pk,
            'fecha': registro.fecha_del_informe.isoformat(),
            'estudio_id': relacion.estudio_id,
            'estudio_codigo': relacion.estudio.codigo,
            'estudio_nombre': relacion.estudio.nombre,
            'cantidad': relacion.cantidad,
            'horario': registro.horario,
            'monto': str(registro.monto_calculado),
        }
        ResolucionRespaldoRegistro.objects.create(
            registro=registro,
            linea_estudio=relacion,
            produccion=self.produccion,
            fuente='EGES',
            fila_id=1,
            antes_json=snapshot,
            despues_json=snapshot,
            evidencia_json={'tipo_resolucion': 'AUTORIA_JEFATURA'},
            motivo='Resolución sintética de autoría.',
            resolvio_por=self.usuario,
        )

        self.client.force_login(self.usuario)
        respuesta = self.client.get(reverse('liquidacion:sesiones_list'))

        self.assertEqual(respuesta.status_code, 200)
        # La garantía del regresivo es que la lista no falle al calcular firmas
        # cuando la validación persistida proviene de una resolución dict-backed.

    def test_resolucion_de_respaldo_sobrevive_ajuste_economico_y_anulacion_otra_linea(self):
        from .services_revision_respaldo import (
            anular_practica_respaldo,
            resolver_respaldo_jefatura,
        )

        self.eges(
            dni_paciente='12345000',
            fecha_turno=date(2026, 10, 9),
            tipo_atencion='Citado',
            estado_informe='Informado',
        )
        registros = self.preparar(confirmar_respaldo=False)
        registro = registros[0]
        relacion = registro.registroestudio_set.get()
        preview = construir_preview_respaldo_fuentes(
            sesion=self.sesion,
            produccion_validada_id=self.produccion.pk,
        )
        linea = preview['resultados'][0]['lineas'][0]
        from eges_import.models import EgesRow
        eg = EgesRow.objects.get(dni_paciente=registro.dni_paciente)
        resolver_respaldo_jefatura(
            sesion_id=self.sesion.pk,
            registro_id=registro.pk,
            relacion_id=relacion.pk,
            produccion_id=self.produccion.pk,
            fila_id=eg.pk,
            usuario=self.usuario,
            motivo='Autoría confirmada antes del ajuste económico.',
        )
        adicional = Estudios.objects.create(
            nombre='ECOGRAFIA RENAL',
            codigo='180113',
            tipo='ECO',
            conteo_regiones=1,
            precio_cober=Decimal('600'),
            precio_otras_os=Decimal('600'),
        )
        extra = RegistroEstudio.objects.create(
            registro=registro,
            estudio=adicional,
            cantidad=1,
        )

        anular_practica_respaldo(
            sesion_id=self.sesion.pk,
            registro_id=registro.pk,
            relacion_id=extra.pk,
            produccion_id=self.produccion.pk,
            usuario=self.usuario,
            motivo='Práctica extra no realizada.',
        )
        contexto = preparar_circuito(self.sesion, self.produccion.pk)
        self.assertEqual(contexto['filas'][0]['estado_respaldo'], 'OK_RESPALDO')
        self.assertTrue(contexto['filas'][0]['lineas'][0]['validacion_persistida'])
        self.assertEqual(contexto['filas'][0]['etapa'], 'economia')

        resultado = confirmar_economia(
            sesion_id=self.sesion.pk,
            produccion_id=self.produccion.pk,
            firmas=self.propuestas(),
            usuario=self.usuario,
            motivo='Aprobación después de anular una línea.',
        )
        self.assertEqual(resultado['confirmadas'], 1)

    def test_ficha_respaldo_recupera_consolidacion_vigente_desde_enlace_minimo(self):
        registros = self.preparar(confirmar_respaldo=False)
        self.client.force_login(self.usuario)
        respaldo = self.client.get(
            reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk]),
            {'confirmacion': 'pendientes'},
        )
        ficha_url = respaldo.context['pagina'][0]['revision_respaldo_url']
        self.assertIn('produccion_validada=', ficha_url)

        respuesta = self.client.get(
            reverse(
                'liquidacion:respaldo_fuentes_revisar',
                kwargs={
                    'pk': self.sesion.pk,
                    'registro_pk': registros[0].pk,
                },
            ),
            {'page': '1'},
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, 'Diagnóstico y resolución auditada')
        self.assertContains(respuesta, 'Revisar caso #')

    def test_pantalla_economica_y_post_del_lote(self):
        self.preparar()
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])
        pagina = self.client.get(url, {'etapa': 'economia'})
        self.assertEqual(pagina.status_code, 200)
        self.assertContains(pagina, '1000.00')
        self.assertContains(pagina, '500.00')
        self.assertFalse(AjusteHorarioConsolidado.objects.exists())
        import json
        respuesta = self.client.post(reverse('liquidacion:circuito_economia', args=[self.sesion.pk]), {
            'firmas': json.dumps(pagina.context['firmas']), 'registros': list(pagina.context['firmas']),
            'motivo': 'Revisión conjunta sintética'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(RevisionEconomicaConsolidada.objects.count(), 1)
        cierre = self.client.get(url, {'etapa': 'cierre'})
        self.assertEqual(cierre.status_code, 200)
        self.assertContains(cierre, 'Resumen y cierre')

    def test_control_anterior_no_duplica_pendientes_resueltos_por_consolidacion(self):
        registros = self.preparar()
        control = ControlEgesSesion.objects.create(sesion_contable=self.sesion, batch_eges=self.batch,
            version=1, procesado_por=self.usuario)
        ResultadoControlEgesRegistro.objects.create(control=control, registro=registros[0], estado='MANUAL',
            motivos_json=['Hay prácticas con cantidad distinta entre liquidación y EGES.'])
        self.confirmar()
        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertEqual(resumen['pendientes'], 0)
        self.assertTrue(ResultadoControlEgesRegistro.objects.filter(control=control).exists())

    def test_consolidacion_retirada_bloquea_cierre_sin_reusar_otra_fuente(self):
        self.preparar()
        self.confirmar()
        ProduccionValidada.all_objects.filter(pk=self.produccion.pk).update(retirado=True)
        resumen = resumir_control_eges_sesion(self.sesion)
        self.assertGreater(resumen['pendientes'], 0)
        self.assertEqual(resumen['origen'], 'CONSOLIDADO')
        self.assertTrue(evaluar_gate_consistencia_sesion(self.sesion, 'CERRADA')['bloqueantes'])

    def test_tarifa_posterior_no_reabre_importes_de_periodo_cerrado(self):
        self.preparar()
        self.confirmar()
        SesionContable.objects.filter(pk=self.sesion.pk).update(estado='CERRADA')
        self.sesion.refresh_from_db()
        self.estudio.precio_cober = 1400
        self.estudio.save(update_fields=['precio_cober'])
        antes = list(RegistroEstudiosPorMedico.objects.values())
        self.assertEqual(preparar_circuito(self.sesion, self.produccion.pk)['filas'][0]['etapa'], 'confirmada')
        self.assertEqual(antes, list(RegistroEstudiosPorMedico.objects.values()))

    def test_cantidad_incompatible_no_se_convierte_en_importe_seguro(self):
        registros = self.preparar()
        RegistroEstudio.objects.filter(registro=registros[0]).update(cantidad=2)
        preview = construir_preview_respaldo_fuentes(sesion=self.sesion, produccion_validada_id=self.produccion.pk)
        linea = preview['resultados'][0]['lineas'][0]
        registrar_validacion_respaldo_fuente(sesion=self.sesion, linea_id=linea['relacion_id'],
            batch_eges_ids=[self.batch.pk], lote_netterm_ids=[self.lote.pk],
            firma_esperada=linea['firma_validacion'], usuario=self.usuario, produccion_validada_id=self.produccion.pk)
        contexto = preparar_circuito(self.sesion, self.produccion.pk)
        self.assertEqual(contexto['filas'][0]['etapa'], 'revisar')
        self.assertIn('cantidad liquidable', contexto['filas'][0]['motivos_circuito'][0])
        with self.assertRaises(ValidationError):
            proponer_economia(contexto, contexto['filas'][0], self.usuario)

    def test_administrativo_puede_consultar_pero_no_aplicar(self):
        self.preparar()
        admin = get_user_model().objects.create_user(username='admin_circuito', rol='administrativo', perfil_completo=True)
        self.client.force_login(admin)
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])
        pagina = self.client.get(url, {'etapa': 'economia'})
        self.assertEqual(pagina.status_code, 200)
        self.assertContains(pagina, '500.00')
        self.assertNotContains(pagina, 'id="aplicar-economia"')
        with self.assertRaises(ValidationError):
            self.confirmar(usuario=admin)

    def test_seleccion_explicita_no_se_crea_al_consultar_una_consolidacion(self):
        self.preparar(seleccionar=False)
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])
        self.client.get(url, {'produccion_validada': self.produccion.pk})
        self.assertFalse(SeleccionLiquidacionConsolidada.objects.exists())
        self.assertFalse(RevisionEconomicaConsolidada.objects.exists())

    def test_una_firma_alterada_o_registro_de_otra_sesion_no_permite_aplicar(self):
        self.preparar()
        firmas = self.propuestas()
        firmas[next(iter(firmas))] = '0' * 64
        with self.assertRaises(ValidationError):
            self.confirmar(firmas)
        with self.assertRaises(ValidationError):
            self.confirmar({'999999': '0' * 64})
        self.assertFalse(RevisionEconomicaConsolidada.objects.exists())

    def test_solicitud_horaria_pendiente_no_se_pisa_con_el_lote(self):
        from .models import SolicitudRevisionHorarioRegistro
        from django.utils import timezone
        registros = self.preparar()
        SolicitudRevisionHorarioRegistro.objects.create(registro=registros[0], solicitado_por=self.medico,
            motivo_solicitud='Revisión sintética pendiente', horario_solicitado='EXTRA',
            fecha_hora_real_declarada=timezone.now())
        contexto = preparar_circuito(self.sesion, self.produccion.pk)
        self.assertEqual(contexto['filas'][0]['etapa'], 'revisar')
        self.assertTrue(any('solicitud horaria' in m for m in contexto['filas'][0]['motivos_circuito']))

    def test_revertir_ajuste_reabre_revision_y_conserva_confirmacion_historica(self):
        from .services_horario_consolidado import revertir_horario_consolidado
        self.preparar()
        self.confirmar()
        evento = AjusteHorarioConsolidado.objects.get()
        revertir_horario_consolidado(evento_id=evento.pk, usuario=self.usuario, motivo='Prueba de reversión')
        self.assertEqual(preparar_circuito(self.sesion, self.produccion.pk)['filas'][0]['etapa'], 'economia')
        self.assertEqual(RevisionEconomicaConsolidada.objects.count(), 1)

    def test_confirma_toda_la_pagina_y_deja_el_siguiente_registro_pendiente(self):
        import json
        self.preparar(numero=21)
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])
        pagina = self.client.get(url, {'etapa': 'economia'})
        self.assertEqual(len(pagina.context['pagina']), 20)
        firmas = pagina.context['firmas']
        self.assertEqual(len(firmas), 20)
        respuesta = self.client.post(reverse('liquidacion:circuito_economia', args=[self.sesion.pk]), {
            'firmas': json.dumps(firmas), 'registros': list(firmas), 'motivo': 'Toda la página de prueba'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(RevisionEconomicaConsolidada.objects.count(), 20)
        self.assertEqual(AjusteHorarioConsolidado.objects.count(), 20)
        self.assertEqual(resumir_control_eges_sesion(self.sesion)['pendientes'], 1)

    def test_cambio_de_tarifa_durante_aplicacion_revierte_el_lote(self):
        self.preparar()
        firmas = self.propuestas()
        llamadas = []
        def construir(*args, **kwargs):
            llamadas.append(1)
            if len(llamadas) == 3:
                Estudios.objects.filter(pk=self.estudio.pk).update(precio_cober=1300, precio_otras_os=1300)
            return preparar_circuito(*args, **kwargs)
        with patch('liquidacion.services_circuito_consolidado.preparar_circuito', side_effect=construir):
            with self.assertRaises(ValidationError):
                self.confirmar(firmas)
        self.assertFalse(RevisionEconomicaConsolidada.objects.exists())
        self.assertFalse(AjusteHorarioConsolidado.objects.exists())

    def test_correccion_explicita_se_exige_solo_para_fuentes_vigentes_elegidas(self):
        from eges_import.models import ImportBatch
        from .models import RevisionCruceEgesRegistro
        registros = self.preparar()
        otro = ImportBatch.objects.create(usuario=self.usuario, archivo_nombre='otra_fuente_sintetica.xlsx')
        datos = dict(sesion_contable=self.sesion, registro=registros[0],
            estado=RevisionCruceEgesRegistro.ESTADO_REQUIERE_CORRECCION,
            observacion='Revisión sintética', revisado_por=self.usuario)
        RevisionCruceEgesRegistro.objects.create(batch_eges=otro, **datos)
        self.assertEqual(preparar_circuito(self.sesion, self.produccion.pk)['filas'][0]['etapa'], 'economia')
        RevisionCruceEgesRegistro.objects.create(batch_eges=self.batch, **datos)
        contexto = preparar_circuito(self.sesion, self.produccion.pk)
        self.assertEqual(contexto['filas'][0]['etapa'], 'revisar')
        self.assertTrue(any('corrección solicitada' in m for m in contexto['filas'][0]['motivos_circuito']))

    def test_tarjetas_contexto_y_navegacion_no_modifican_importes(self):
        registro = self.preparar()[0]
        self.client.force_login(self.usuario)
        antes = list(RegistroEstudiosPorMedico.objects.values())
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])
        for etapa in ('respaldo', 'economia'):
            respuesta = self.client.get(url, {'etapa': etapa, 'confirmacion': 'todas'})
            self.assertContains(respuesta, 'DNI: 12345000')
            self.assertContains(respuesta, 'Tipo de cobertura: Otras Obras Sociales')
            self.assertContains(respuesta, 'Realización: 09/10/2026')
            self.assertContains(respuesta, 'Pedido: 08/10/2026')
        detalle = self.client.get(reverse('liquidacion:registroestudios_admin_detalle', args=[registro.pk]), {'desde': 'economia'})
        self.assertContains(detalle, 'etapa=economia&amp;mostrar=pendientes&amp;page=1#registro-')
        ajuste = self.client.get(reverse('liquidacion:horario_consolidado', args=[registro.pk, self.produccion.pk]), {'desde': 'economia'})
        self.assertContains(ajuste, 'Volver a Horario e importes')
        self.assertEqual(antes, list(RegistroEstudiosPorMedico.objects.values()))
        self.assertFalse(RevisionEconomicaConsolidada.objects.exists())
        self.assertFalse(AjusteHorarioConsolidado.objects.exists())

    def test_resumen_explicita_su_funcion_y_dirige_a_pendientes(self):
        self.preparar()
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])
        respuesta = self.client.get(url, {'etapa': 'cierre'})
        self.assertContains(respuesta, '¿Para qué sirve este resumen?')
        self.assertContains(respuesta, 'Próximo paso: revisar los horarios e importes pendientes')
        self.assertContains(respuesta, 'Ir a la sesión contable: cierre, RRHH y facturación')

    def test_contexto_fuentes_consulta_por_pagina_y_no_altera_firmas(self):
        from .presentacion_circuito import agregar_contexto_fuentes
        self.preparar(numero=3)
        contexto = preparar_circuito(self.sesion, self.produccion.pk)
        firmas = {item['registro'].pk: proponer_economia(contexto, item, self.usuario)['firma']
                  for item in contexto['filas']}
        with self.assertNumQueries(1):
            agregar_contexto_fuentes(contexto['filas'])
        self.assertTrue(all(item['contexto_fuentes'] for item in contexto['filas']))
        for item in contexto['filas']:
            self.assertEqual(firmas[item['registro'].pk], proponer_economia(contexto, item, self.usuario)['firma'])

    def test_ok_respaldo_sigue_visible_hasta_confirmacion_economica(self):
        registro = self.preparar()[0]
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])
        for filtro in ('pendientes', 'economia', 'respaldo_confirmado'):
            respuesta = self.client.get(url, {'etapa': 'economia', 'mostrar': filtro})
            self.assertEqual([item['registro'].pk for item in respuesta.context['pagina']], [registro.pk])
            self.assertContains(respuesta, 'Respaldo confirmado')
        self.confirmar()
        pendientes = self.client.get(url, {'etapa': 'economia', 'mostrar': 'pendientes'})
        self.assertEqual(pendientes.context['pagina'].paginator.count, 0)
        for filtro in ('confirmadas', 'respaldo_confirmado', 'todas'):
            respuesta = self.client.get(url, {'etapa': 'economia', 'mostrar': filtro})
            self.assertEqual(respuesta.context['pagina'].paginator.count, 1)

    def test_alerta_economica_navega_a_linea_exacta_y_vuelve_con_contexto(self):
        registro = self.preparar(confirmar_respaldo=False)[0]
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])
        economia = self.client.get(url, {
            'etapa': 'economia',
            'mostrar': 'confirmar_respaldo',
            'profesional': self.medico.pk,
            'q': registro.dni_paciente,
        })
        linea = economia.context['pagina'][0]['lineas'][0]
        destino = linea['url_respaldo_linea']
        self.assertIn('linea=' + str(linea['relacion_id']), destino)
        self.assertIn('desde=economia', destino)

        respaldo = self.client.get(destino)
        self.assertEqual(respaldo.status_code, 200)
        self.assertEqual(respaldo.context['linea_objetivo'], linea['relacion_id'])
        self.assertTrue(respaldo.context['linea_objetivo_encontrada'])
        self.assertContains(respaldo, f'id="linea-{linea["relacion_id"]}"')
        self.assertContains(respaldo, 'Volver a Horario e importes conservando la vista')

    def test_filtro_respaldo_por_confirmar_y_busqueda(self):
        registro = self.preparar(confirmar_respaldo=False)[0]
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])
        respuesta = self.client.get(url, {'etapa': 'economia', 'mostrar': 'confirmar_respaldo', 'q': registro.dni_paciente})
        self.assertEqual(respuesta.context['pagina'].paginator.count, 1)
        for filtro in ('economia', 'respaldo_confirmado'):
            respuesta = self.client.get(url, {'etapa': 'economia', 'mostrar': filtro})
            self.assertEqual(respuesta.context['pagina'].paginator.count, 0)
        respuesta = self.client.get(url, {'etapa': 'economia', 'mostrar': 'todas', 'q': 'INEXISTENTE'})
        self.assertEqual(respuesta.context['pagina'].paginator.count, 0)
        respuesta = self.client.get(url, {'etapa': 'economia', 'mostrar': 'todas', 'q': 'sintético puente'})
        self.assertEqual(respuesta.context['pagina'].paginator.count, 1)

    def test_profesional_filtra_por_identidad_y_resumen_no_depende_de_busqueda(self):
        registros = self.preparar(numero=2)
        otro = get_user_model().objects.create_user(username='otro_profesional_filtro',
            first_name='Carlos', last_name='Puente', rol='medico_residente', perfil_completo=True)
        RegistroEstudiosPorMedico.objects.filter(pk=registros[1].pk).update(medico=otro)
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])
        respuesta = self.client.get(url, {'etapa': 'economia', 'mostrar': 'todas', 'profesional': self.medico.pk})
        self.assertEqual([i['registro'].pk for i in respuesta.context['pagina']], [registros[0].pk])
        self.assertEqual(len(respuesta.context['profesionales']), 2)
        self.assertEqual(respuesta.context['resumen_profesional']['total'], 1)
        respuesta = self.client.get(url, {'etapa': 'economia', 'mostrar': 'todas', 'profesional': self.medico.pk, 'q': 'INEXISTENTE'})
        self.assertEqual(respuesta.context['pagina'].paginator.count, 0)
        self.assertEqual(respuesta.context['resumen_profesional']['total'], 1)
        self.assertEqual(respuesta.context['resumen_profesional']['pendientes'], 1)

    def test_confirmar_conserva_profesional_y_completa_su_revision_eco(self):
        self.preparar()
        self.client.force_login(self.usuario)
        from urllib.parse import urlencode
        query = urlencode({'profesional': self.medico.pk, 'mostrar': 'economia', 'q': 'SINTETICO'})
        url = reverse('liquidacion:circuito_economia', args=[self.sesion.pk]) + '?' + query
        import json
        respuesta = self.client.post(url, {'registros': list(self.propuestas()),
            'firmas': json.dumps(self.propuestas()), 'motivo': 'Confirmación sintética por profesional'})
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn('profesional=' + str(self.medico.pk), respuesta.url)
        pagina = self.client.get(respuesta.url)
        self.assertEqual(pagina.context['pagina'].paginator.count, 0)
        self.assertEqual(pagina.context['resumen_profesional']['pendientes'], 0)
        self.assertContains(pagina, 'Revisión ECO completa para este profesional')

    def test_lecturas_focalizadas_conservan_firma_y_ambiguedad_entre_profesionales(self):
        registros = self.preparar(numero=2)
        objetivo, otro = registros
        otro_medico = get_user_model().objects.create_user(username='otro_sintetico', rol='medico_residente')
        RegistroEstudiosPorMedico.objects.filter(pk=otro.pk).update(medico=otro_medico)
        contexto = preparar_circuito(self.sesion, self.produccion.pk)
        item = next(i for i in contexto['filas'] if i['registro'].pk == objetivo.pk)
        firma_global = proponer_economia(contexto, item, self.usuario)['firma']
        self.client.force_login(self.usuario)
        economia = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])
        detalle = reverse('liquidacion:horario_consolidado', args=[objetivo.pk, self.produccion.pk])
        filtros = {'etapa': 'economia', 'profesional': self.medico.pk, 'mostrar': 'todas'}
        with patch('liquidacion.services_respaldo_fuentes.leer_produccion_validada',
                   side_effect=AssertionError('Se cargó el consolidado mensual completo')), patch(
                   'liquidacion.views_circuito_consolidado.preparar_aprobacion_profesional',
                   side_effect=AssertionError('Se preparó el lote al abrir la página')):
            pagina = self.client.get(economia, filtros)
            self.assertEqual(pagina.context['firmas'], {str(objetivo.pk): firma_global})
            self.assertEqual([i['registro'].pk for i in pagina.context['circuito']['filas']], [objetivo.pk])
            self.assertEqual(len(pagina.context['profesionales']), 2)
            self.assertContains(self.client.get(detalle), 'Confirmar horario y monto')
            RegistroEstudiosPorMedico.objects.filter(pk=otro.pk).update(dni_paciente='0' + objetivo.dni_paciente)
            pagina = self.client.get(economia, filtros)
            self.assertFalse(pagina.context['firmas'])
            self.assertContains(pagina, 'más de una línea profesional')
            self.assertIsNone(self.client.get(detalle).context['plan'])
        self.assertFalse(AjusteHorarioConsolidado.objects.exists())

    def test_prepara_y_confirma_todos_los_elegibles_del_profesional_sin_limite_de_pagina(self):
        self.preparar(numero=21)
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])

        pagina = self.client.get(url, {
            'etapa': 'economia', 'preparar_lote': '1',
            'mostrar': 'economia',
            'profesional': self.medico.pk,
        })
        aprobacion = pagina.context['aprobacion_profesional']

        self.assertEqual(len(pagina.context['pagina']), 20)
        self.assertEqual(aprobacion['elegibles'], 21)
        self.assertEqual(aprobacion['confirmados'], 0)
        self.assertEqual(aprobacion['excluidos'], 0)
        self.assertEqual(len(aprobacion['firmas']), 21)
        self.assertContains(pagina, 'Aprobar los 21 listos')

        import json
        respuesta = self.client.post(
            reverse('liquidacion:circuito_economia', args=[self.sesion.pk]),
            {
                'alcance_profesional': '1',
                'profesional_id': self.medico.pk,
                'firmas': json.dumps(aprobacion['firmas']),
                'motivo': 'Aprobación mensual completa del profesional',
            },
        )

        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(RevisionEconomicaConsolidada.objects.count(), 21)
        self.assertEqual(AjusteHorarioConsolidado.objects.count(), 21)
        self.assertEqual(resumir_control_eges_sesion(self.sesion)['pendientes'], 0)

    def test_aprobacion_profesional_rechaza_conjunto_obsoleto(self):
        self.preparar(numero=2)
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])
        pagina = self.client.get(url, {
            'etapa': 'economia', 'preparar_lote': '1',
            'mostrar': 'economia',
            'profesional': self.medico.pk,
        })
        firmas = pagina.context['aprobacion_profesional']['firmas'].copy()
        firmas.pop(next(iter(firmas)))

        import json
        respuesta = self.client.post(
            reverse('liquidacion:circuito_economia', args=[self.sesion.pk]),
            {
                'alcance_profesional': '1',
                'profesional_id': self.medico.pk,
                'firmas': json.dumps(firmas),
                'motivo': 'Intento con conjunto incompleto',
            },
        )

        self.assertEqual(respuesta.status_code, 302)
        self.assertFalse(RevisionEconomicaConsolidada.objects.exists())

    def test_aprobacion_profesional_excluye_excepcion_y_muestra_alcance(self):
        registros = self.preparar(numero=2)
        from .models import SolicitudRevisionHorarioRegistro
        from django.utils import timezone
        SolicitudRevisionHorarioRegistro.objects.create(
            registro=registros[1],
            solicitado_por=self.medico,
            motivo_solicitud='Pendiente intencional',
            horario_solicitado='EXTRA',
            fecha_hora_real_declarada=timezone.now(),
        )
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk])

        pagina = self.client.get(url, {
            'etapa': 'economia', 'preparar_lote': '1',
            'mostrar': 'economia',
            'profesional': self.medico.pk,
        })

        aprobacion = pagina.context['aprobacion_profesional']
        self.assertEqual(aprobacion['elegibles'], 1)
        self.assertEqual(aprobacion['excluidos'], 1)
        self.assertIn('solicitud horaria', aprobacion['exclusiones'][0]['motivo'])
        self.assertContains(pagina, '1 excluido')

    def test_aprobacion_profesional_muestra_motivo_si_no_hay_elegibles(self):
        registro = self.preparar(confirmar_respaldo=False)[0]
        self.client.force_login(self.usuario)
        response = self.client.get(
            reverse('liquidacion:respaldo_fuentes_preview', args=[self.sesion.pk]),
            {
                'etapa': 'economia', 'preparar_lote': '1',
                'mostrar': 'todas',
                'profesional': self.medico.pk,
            },
        )

        aprobacion = response.context['aprobacion_profesional']
        self.assertEqual(aprobacion['elegibles'], 0)
        self.assertEqual(aprobacion['excluidos'], 1)
        self.assertContains(response, 'No hay registros elegibles para aprobar')
        self.assertContains(response, 'Debe confirmarse primero el respaldo.')
        self.assertEqual(aprobacion['exclusiones'][0]['registro'].pk, registro.pk)

    def test_excel_definitivo_del_profesional_requiere_circuito_eco_completo(self):
        self.preparar()
        SesionContable.objects.filter(pk=self.sesion.pk).update(estado='FACTURADA')
        self.client.force_login(self.usuario)
        url = reverse('liquidacion:exportar_excel_liquidacion_definitiva')

        bloqueada = self.client.get(url, {
            'mes': self.sesion.mes,
            'año': self.sesion.año,
            'medico': self.medico.pk,
        })
        self.assertEqual(bloqueada.status_code, 302)

        SesionContable.objects.filter(pk=self.sesion.pk).update(estado='REVISION')
        self.sesion.refresh_from_db()
        self.confirmar()
        SesionContable.objects.filter(pk=self.sesion.pk).update(estado='FACTURADA')
        self.sesion.refresh_from_db()
        permitida = self.client.get(url, {
            'mes': self.sesion.mes,
            'año': self.sesion.año,
            'medico': self.medico.pk,
        })
        self.assertEqual(permitida.status_code, 200)
        self.assertIn('DEFINITIVA', permitida['Content-Disposition'])

    def test_excel_personal_separa_monto_registrado_de_confirmado_y_muestra_pendiente(self):
        from io import BytesIO
        from openpyxl import load_workbook

        registro = self.preparar()[0]
        self.client.force_login(self.medico)
        response = self.client.get(
            reverse('liquidacion:exportar_excel_mis_registros'),
            {'mes': self.sesion.mes, 'año': self.sesion.año},
        )
        workbook = load_workbook(BytesIO(response.content), data_only=False)
        hoja = workbook['Practicas']
        headers = [celda.value for celda in hoja[1]]

        self.assertIn('Monto confirmado ECO', headers)
        self.assertIn('Estado revision', headers)
        self.assertIn('Motivo pendiente', headers)
        fila = [hoja.cell(row=2, column=col).value for col in range(1, hoja.max_column + 1)]
        self.assertEqual(fila[9], 1000.0)
        self.assertEqual(fila[headers.index('Monto confirmado ECO')], 0.0)
        self.assertEqual(fila[headers.index('Estado revision')], 'Pendiente')
        self.assertIn(
            'aprobar horario e importe',
            fila[headers.index('Motivo pendiente')].casefold(),
        )
        textos_resumen = [
            str(celda.value).upper()
            for fila in workbook['Resumen'].iter_rows()
            for celda in fila
            if celda.value is not None
        ]
        self.assertTrue(any('PARA REVISION' in texto for texto in textos_resumen))
        self.assertIn(registro.dni_paciente, str(fila[3]))

    def test_excel_personal_muestra_confirmado_y_excluye_linea_anulada(self):
        from io import BytesIO
        from openpyxl import load_workbook
        from .services_revision_respaldo import anular_practica_respaldo

        registros = self.preparar(numero=1)
        registro = registros[0]
        renal = Estudios.objects.create(
            nombre='ECOGRAFIA RENAL',
            codigo='180113',
            tipo='ECO',
            conteo_regiones=1,
            precio_cober=Decimal('600'),
            precio_otras_os=Decimal('600'),
        )
        extra = RegistroEstudio.objects.create(
            registro=registro,
            estudio=renal,
            cantidad=1,
        )
        anular_practica_respaldo(
            sesion_id=self.sesion.pk,
            registro_id=registro.pk,
            relacion_id=extra.pk,
            produccion_id=self.produccion.pk,
            usuario=self.usuario,
            motivo='Práctica extra no realizada.',
        )
        self.confirmar()
        self.client.force_login(self.medico)
        response = self.client.get(
            reverse('liquidacion:exportar_excel_mis_registros'),
            {'mes': self.sesion.mes, 'año': self.sesion.año},
        )
        workbook = load_workbook(BytesIO(response.content), data_only=False)
        hoja = workbook['Practicas']
        headers = [celda.value for celda in hoja[1]]
        estudios = hoja.cell(
            row=2,
            column=headers.index('Estudios') + 1,
        ).value
        estado = hoja.cell(
            row=2,
            column=headers.index('Estado revision') + 1,
        ).value
        monto_confirmado = hoja.cell(
            row=2,
            column=headers.index('Monto confirmado ECO') + 1,
        ).value

        self.assertNotIn(renal.nombre, estudios)
        self.assertIn(self.estudio.nombre, estudios)
        self.assertEqual(estado, 'Importe confirmado')
        self.assertEqual(monto_confirmado, 500.0)
