from datetime import date, time
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings
from django.urls import reverse
from .tests_produccion import FuentesSinteticasMixin
from .services_validacion_produccion import preparar_validacion_produccion, construir_resultado_validado
from .services_revision_parcial import guardar_revision_parcial, decisiones_guardadas
from .models import EgesRow, NettermFila, ProduccionValidada


class RepeticionesEcoTest(FuentesSinteticasMixin, TestCase):
    def preparar(self):
        return preparar_validacion_produccion(batch_eges_ids=[self.batch.pk], lote_netterm_ids=[self.lote.pk],
            fecha_desde=date(2026, 10, 1), fecha_hasta=date(2026, 10, 31))

    def repetidas(self, codigo='180112', practica='ECOGRAFIA COMPLETA DE ABDOMEN'):
        for indice in (10, 11):
            self.eges(hora_turno=time(indice), codigo_practica=codigo, practica=practica)
            fila = self.netterm(pedido=str(indice), codigo=codigo, practica=practica,
                hora_realizacion=f'{indice}:30:00', hora_pedido=f'{indice}:00:00')

    def test_unico_retira_tambien_copia_eges_y_conserva_otras_regiones(self):
        self.repetidas()
        self.eges(codigo_practica='180116', practica='ECOGRAFIA TIROIDEA')
        p = self.preparar()
        self.assertEqual(len(p['grupos_repeticiones']), 1)
        resultado = construir_resultado_validado(p, {p['grupos_repeticiones'][0]['id']: {'accion': 'UNICO'}})
        self.assertEqual(resultado['total_produccion'], 2)
        self.assertEqual(EgesRow.objects.count(), 3)
        self.assertEqual(NettermFila.objects.count(), 2)
        self.assertEqual(resultado['agrupaciones_repeticiones'][0]['practicas_despues'], 1)

    def test_independientes_vincula_por_hora_sin_eliminar_realizaciones(self):
        self.repetidas()
        p = self.preparar()
        resultado = construir_resultado_validado(p, {p['grupos_repeticiones'][0]['id']: {'accion': 'INDEPENDIENTES'}})
        self.assertEqual(resultado['total_produccion'], 2)
        self.assertEqual(resultado['aporte_netterm'], 0)

    def test_grupo_pendiente_bloquea_confirmacion_pero_permite_guardado_parcial(self):
        self.repetidas()
        p = self.preparar()
        with self.assertRaises(ValidationError):
            construir_resultado_validado(p, {})
        grupo = p['grupos_repeticiones'][0]['id']
        guardar_revision_parcial(preparacion=p, firma_esperada=p['firma'],
            decisiones={grupo: {'accion': 'UNICO'}}, usuario=self.usuario, motivo='Verificado en fuente externa')
        guardadas = decisiones_guardadas(p)
        self.assertEqual(guardadas[grupo]['accion'], 'UNICO')
        self.assertEqual(construir_resultado_validado(p, guardadas)['total_produccion'], 1)
        self.assertFalse(ProduccionValidada.objects.exists())

    def test_distintas_practicas_no_forman_grupo(self):
        self.eges()
        self.eges(codigo_practica='180116', practica='ECOGRAFIA TIROIDEA')
        self.netterm()
        self.assertEqual(self.preparar()['grupos_repeticiones'], [])

    def test_doppler_mmii_unico_retira_copia_eges_sin_afectar_venoso(self):
        self.repetidas(codigo='900046', practica='ECODOPPLER ARTERIAL MM INF')
        self.eges(codigo_practica='900048', practica='ECODOPPLER VENOSO MM INF')
        p = self.preparar()
        self.assertEqual(p['grupos_repeticiones'], [])
        grupo = p['grupos_bilaterales'][0]['id']
        resultado = construir_resultado_validado(p, {grupo: {'accion': 'UNICO'}})
        self.assertEqual(resultado['total_produccion'], 2)
        self.assertEqual(EgesRow.objects.count(), 3)

    def test_nombre_distinto_con_lc_solo_ofrece_candidata_manual(self):
        fila_eges = self.eges(apellido_nombre='PRUEBA ANA MARIA')
        fila_nt = self.netterm(tipo_documento='LC', paciente='PRUEBA ANA')
        p = self.preparar()
        caso = next(item for item in p['excepciones'] if item['id'] == str(fila_nt.pk))
        self.assertEqual(caso['candidatas'][0]['id'], fila_eges.pk)
        self.assertFalse(next(item for item in p['preview']['resultados'] if item['netterm'])['identidad_coincidente'])
        with self.assertRaises(ValidationError):
            construir_resultado_validado(p, {})
        resultado = construir_resultado_validado(p, {str(fila_nt.pk): {'accion': f'VINCULAR:{fila_eges.pk}', 'modalidad': 'ECO'}})
        self.assertEqual(resultado['total_produccion'], 1)

    def test_realizado_sin_informe_se_puede_revisar_sin_inventar_informe(self):
        self.eges()
        self.eges(hora_turno=time(11))
        fila = self.netterm(estado='PENDIENTE', hora_realizacion='11:30:00')
        p = self.preparar()
        self.assertIn(str(fila.pk), {e['id'] for e in p['excepciones']})
        grupo = p['grupos_repeticiones'][0]['id']
        resultado = construir_resultado_validado(p, {grupo: {'accion': 'UNICO'}})
        self.assertEqual(resultado['total_produccion'], 1)
        fila.refresh_from_db()
        self.assertEqual(fila.estado_informe, 'PENDIENTE')

    @override_settings(SECURE_SSL_REDIRECT=False, SESSION_ENGINE='django.contrib.sessions.backends.signed_cookies')
    def test_pantalla_recupera_grupo_generico_guardado(self):
        self.repetidas()
        p = self.preparar()
        grupo = p['grupos_repeticiones'][0]['id']
        guardar_revision_parcial(preparacion=p, firma_esperada=p['firma'],
            decisiones={grupo: {'accion': 'UNICO'}}, usuario=self.usuario, motivo='Prueba de recuperación')
        self.client.force_login(self.usuario)
        pagina = self.client.get(reverse('eges_import:validar_produccion'), {
            'lotes_eges': [self.batch.pk], 'lotes_netterm': [self.lote.pk],
            'fecha_desde': '2026-10-01', 'fecha_hasta': '2026-10-31'})
        self.assertEqual(pagina.status_code, 200)
        self.assertContains(pagina, 'Carga duplicada: una práctica')
        self.assertContains(pagina, 'Se recuperaron')
        self.assertEqual(pagina.context['preparacion']['grupos_repeticiones'][0]['accion_seleccionada'], 'UNICO')

    def caso_con_carga_incorrecta(self):
        valida = self.eges(hora_turno=time(10), cantidad=1, medico_informante='PROFESIONAL UNO')
        incorrecta = self.eges(hora_turno=time(11), cantidad=0, medico_informante='PROFESIONAL DOS')
        otra = self.eges(hora_turno=time(11), cantidad=1, codigo_practica='180116',
                         practica='ECOGRAFIA TIROIDEA', medico_informante='PROFESIONAL DOS')
        # Orden invertido: el primer pedido no debe convertirse en representante.
        nt_incorrecta = self.netterm(pedido='demo11', hora_pedido='11:00:00', informante='PROFESIONAL DOS')
        nt_valida = self.netterm(pedido='demo10', hora_pedido='10:00:00', informante='PROFESIONAL UNO')
        return valida, incorrecta, otra, nt_valida, nt_incorrecta

    def test_detallado_conserva_vinculo_guardado_excluye_cero_y_preserva_otra_practica(self):
        valida, incorrecta, otra, nt_valida, nt_incorrecta = self.caso_con_carga_incorrecta()
        p = self.preparar()
        grupo = p['grupos_repeticiones'][0]
        decisiones = {str(nt_valida.pk): {'accion': f'VINCULAR:{valida.pk}', 'modalidad': 'ECO'},
                      str(nt_incorrecta.pk): {'accion': 'EXCLUIR'}}
        guardar_revision_parcial(preparacion=p, firma_esperada=p['firma'], decisiones=decisiones,
            usuario=self.usuario, motivo='Verificacion individual previa')
        anterior = decisiones_guardadas(p)
        nueva = self.preparar()
        self.assertEqual(p['firma'], nueva['firma'])
        self.assertEqual(grupo['id'], nueva['grupos_repeticiones'][0]['id'])
        self.assertEqual(decisiones_guardadas(nueva), anterior)
        self.assertIn(otra.pk, [f['id'] for f in grupo['contexto'] if f['fuente'] == 'EGES'])
        decisiones[grupo['id']] = {'accion': 'DETALLADO', 'eges_excluidos': [incorrecta.pk], 'netterm_excluidos': []}
        guardar_revision_parcial(preparacion=nueva, firma_esperada=nueva['firma'], decisiones=decisiones,
            usuario=self.usuario, motivo='Fila cero no realizada, otra practica verificada')
        guardadas = decisiones_guardadas(self.preparar())
        self.assertEqual(guardadas[str(nt_valida.pk)], anterior[str(nt_valida.pk)])
        self.assertEqual(guardadas[str(nt_incorrecta.pk)], anterior[str(nt_incorrecta.pk)])
        resultado = construir_resultado_validado(nueva, guardadas)
        self.assertEqual(resultado['total_produccion'], 2)
        self.assertEqual(resultado['aporte_netterm'], 0)
        self.assertEqual({f['fila']['id'] for f in resultado['practicas']}, {valida.pk, otra.pk})
        practica = next(f for f in resultado['practicas'] if f['fila']['id'] == valida.pk)
        self.assertEqual(practica['netterm']['id'], nt_valida.pk)
        self.assertEqual(resultado['exclusiones_revision']['eges'], [incorrecta.pk])
        self.assertEqual(EgesRow.objects.count(), 3)
        self.assertEqual(NettermFila.objects.count(), 2)
        self.assertFalse(ProduccionValidada.objects.exists())

    def test_grupo_no_reemplaza_decisiones_individuales_y_representante_respeta_vinculo(self):
        valida, incorrecta, otra, nt_valida, nt_incorrecta = self.caso_con_carga_incorrecta()
        p = self.preparar()
        decisiones = {p['grupos_repeticiones'][0]['id']: {'accion': 'UNICO'},
                      str(nt_valida.pk): {'accion': f'VINCULAR:{valida.pk}', 'modalidad': 'ECO'},
                      str(nt_incorrecta.pk): {'accion': 'EXCLUIR'}}
        resultado = construir_resultado_validado(p, decisiones)
        self.assertEqual(resultado['total_produccion'], 2)
        practica = next(f for f in resultado['practicas'] if f['fila']['id'] == valida.pk)
        self.assertEqual(practica['netterm']['id'], nt_valida.pk)

    def test_exclusion_no_puede_afectar_otra_practica_ni_un_vinculo_conservado(self):
        valida, incorrecta, otra, nt_valida, nt_incorrecta = self.caso_con_carga_incorrecta()
        p = self.preparar()
        grupo = p['grupos_repeticiones'][0]['id']
        for excluida in [otra.pk, valida.pk]:
            decisiones = {grupo: {'accion': 'DETALLADO', 'eges_excluidos': [excluida]},
                          str(nt_valida.pk): {'accion': f'VINCULAR:{valida.pk}', 'modalidad': 'ECO'},
                          str(nt_incorrecta.pk): {'accion': 'EXCLUIR'}}
            with self.subTest(excluida=excluida), self.assertRaises(ValidationError):
                guardar_revision_parcial(preparacion=p, firma_esperada=p['firma'], decisiones=decisiones,
                    usuario=self.usuario, motivo='Intento contradictorio')

    @override_settings(SECURE_SSL_REDIRECT=False, SESSION_ENGINE='django.contrib.sessions.backends.signed_cookies')
    def test_pantalla_recupera_exclusion_y_muestra_otras_practicas_sin_cambiar_firma(self):
        valida, incorrecta, otra, nt_valida, nt_incorrecta = self.caso_con_carga_incorrecta()
        p = self.preparar()
        decisiones = {p['grupos_repeticiones'][0]['id']: {'accion': 'DETALLADO', 'eges_excluidos': [incorrecta.pk]},
                      str(nt_valida.pk): {'accion': f'VINCULAR:{valida.pk}', 'modalidad': 'ECO'},
                      str(nt_incorrecta.pk): {'accion': 'EXCLUIR'}}
        guardar_revision_parcial(preparacion=p, firma_esperada=p['firma'], decisiones=decisiones,
            usuario=self.usuario, motivo='Prueba sintetica de recuperacion')
        self.client.force_login(self.usuario)
        pagina = self.client.get(reverse('eges_import:validar_produccion'), {
            'lotes_eges': [self.batch.pk], 'lotes_netterm': [self.lote.pk],
            'fecha_desde': '2026-10-01', 'fecha_hasta': '2026-10-31'})
        self.assertEqual(pagina.status_code, 200)
        self.assertContains(pagina, 'Otras pr')
        self.assertContains(pagina, 'ECOGRAFIA TIROIDEA')
        grupo = pagina.context['preparacion']['grupos_repeticiones'][0]
        self.assertEqual(grupo['accion_seleccionada'], 'DETALLADO')
        self.assertTrue(next(f for f in grupo['filas'] if f['fuente'] == 'EGES' and f['id'] == incorrecta.pk)['excluida_revision'])
        self.assertEqual(pagina.context['preparacion']['firma'], p['firma'])

    def test_no_inventa_correspondencia_al_excluir_respaldo_automatico(self):
        valida = self.eges(hora_turno=time(10), cantidad=1)
        incorrecta = self.eges(hora_turno=time(11), cantidad=0)
        nt = self.netterm(pedido='auto', hora_pedido='11:00:00')
        p = self.preparar()
        # Este escenario usa un enlace automatico sintetico para probar el limite.
        caso = next(c for c in p['preview']['resultados'] if c['netterm'])
        fila_valida = next(f for f in caso['eges'] if f['id'] == valida.pk)
        p['preview']['resultados'].append({'eges': [fila_valida], 'netterm': None, 'identidad_coincidente': False})
        caso.update(eges=[next(f for f in caso['eges'] if f['id'] == incorrecta.pk)], identidad_coincidente=True)
        p['excepciones'] = []
        grupo = p['grupos_repeticiones'][0]['id']
        decisiones = {grupo: {'accion': 'DETALLADO', 'eges_excluidos': [incorrecta.pk]}}
        with self.assertRaises(ValidationError):
            construir_resultado_validado(p, decisiones)
        decisiones[grupo]['netterm_excluidos'] = [nt.pk]
        resultado = construir_resultado_validado(p, decisiones)
        self.assertEqual(resultado['total_produccion'], 1)
        self.assertEqual(resultado['practicas'][0]['fila']['id'], valida.pk)

    def test_unico_no_propone_otro_vinculo_si_ya_se_eligio_un_respaldo(self):
        from .services_repeticiones import completar_decisiones_repeticiones
        grupo = {'id': 'eco:sintetico', 'filas_ids': [1, 2],
                 'sugerencias': {'UNICO': {'1': {'accion': 'VINCULAR:10', 'modalidad': 'ECO'},
                                            '2': {'accion': 'EXCLUIR'}}}}
        resultado = completar_decisiones_repeticiones([grupo], {'1', '2'}, {
            'eco:sintetico': {'accion': 'UNICO'}, '2': {'accion': 'VINCULAR:11', 'modalidad': 'ECO'}})
        self.assertEqual(resultado['1'], {'accion': 'EXCLUIR'})
        self.assertEqual(resultado['2']['accion'], 'VINCULAR:11')
