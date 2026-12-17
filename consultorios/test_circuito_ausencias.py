from datetime import date, time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from control_guardias.models import AsignacionGuardia, AusenciaResidente, ConfiguracionTipoGuardia, RotacionExterna

from .models import (
    AccionEGES, AusenciaCobertura, BloqueHorario, Consultorio, EstadoAusenciaCobertura,
    EstadoTareaEGES, ExcepcionBloque, FrecuenciaBloque, TareaAgendaEGES,
)
from .services import sugerir_cobertura

User = get_user_model()


class CircuitoAusenciasTest(TestCase):
    fecha = date(2027, 1, 4)

    def setUp(self):
        self.sala = Consultorio.objects.create(nombre='IM10 Demo')
        self.admin = User.objects.create_user(username='administrativa', rol='administrativo', perfil_completo=True)
        # Las confirmaciones directas de un residente son de la jefatura;
        # las administrativas operativas canalizan el caso por Residencia.
        self.enterContext(self.settings(CONSULTORIOS_APROBADOR_RESIDENCIA_ID=self.admin.pk))
        self.medico = User.objects.create_user(username='profesional', rol='medico_staff', perfil_completo=True)
        self.residente = self._residente('reemplazo')
        self.bloque = BloqueHorario.objects.create(
            consultorio=self.sala, profesional_interno=self.medico, dia_semana=0,
            fecha_inicio_vigencia=self.fecha, hora_inicio=time(16), hora_fin=time(19),
            permite_cobertura_residente=True,
        )
        self.client.force_login(self.admin)

    def _residente(self, nombre, nivel='R2'):
        return User.objects.create_user(
            username=nombre, rol='medico_residente', anio_residencia=nivel, perfil_completo=True,
        )

    def _reportar(self, inicio=None, fin=None):
        datos = {'fecha_ausencia': inicio or self.fecha, 'motivo': 'LICENCIA'}
        if fin:
            datos['fecha_fin_ausencia'] = fin
        return self.client.post(reverse('consultorios:reportar_ausencia', args=[self.bloque.pk]), datos)

    def _confirmar(self, ausencia, residente=None):
        return self.client.post(
            reverse('consultorios:asignar_cobertura', args=[ausencia.pk]),
            {'residente': (residente or self.residente).pk},
        )

    def _eventos(self, fecha):
        return self.client.get(reverse('consultorios:agenda_consultorio_api', args=[self.sala.pk]), {
            'start': fecha, 'end': fecha + timedelta(days=1),
        }).json()

    def test_rango_respeta_turnos_quincenales_y_excepciones(self):
        BloqueHorario.objects.filter(pk=self.bloque.pk).update(
            frecuencia=FrecuenciaBloque.QUINCENAL, fecha_referencia_recurrencia=self.fecha,
        )
        ExcepcionBloque.objects.create(bloque=self.bloque, fecha=self.fecha + timedelta(days=14), creada_por=self.admin)
        r = self._reportar(inicio=self.fecha - timedelta(days=7), fin=self.fecha + timedelta(days=28))
        self.assertRedirects(r, reverse('consultorios:ausencias_pendientes'))
        self.assertCountEqual(AusenciaCobertura.objects.values_list('fecha_ausencia', flat=True),
                              [self.fecha, self.fecha + timedelta(days=28)])
        self.assertFalse(TareaAgendaEGES.objects.filter(fecha_afectada__isnull=False, fecha_hasta__isnull=False).exists())

    def test_puntual_no_acepta_otro_dia(self):
        r = self._reportar(inicio=self.fecha + timedelta(days=1))
        self.assertContains(r, 'No hay una ocurrencia activa')
        self.assertFalse(AusenciaCobertura.objects.exists())

    @patch('consultorios.views.feriados_en_periodo', return_value=([], []))
    def test_jefatura_resuelve_desde_grilla_y_fullcalendar_sin_duplicar_eges(self, _feriados):
        self._reportar()
        ausencia = AusenciaCobertura.objects.get()
        url = reverse('consultorios:resolver_ausencia', args=[ausencia.pk])
        grilla = reverse('consultorios:grilla_semanal')
        r = self.client.get(grilla, {'fecha': self.fecha, 'libres': '1'})
        self.assertContains(r, 'Requiere reemplazo')
        self.assertContains(r, url)
        siguiente = self.client.get(grilla, {'fecha': self.fecha + timedelta(days=7)})
        self.assertNotRegex(siguiente.content.decode(), r'timeline-bloque-fijo[^"]*timeline-estado-reemplazo')
        self.assertEqual(self._eventos(self.fecha)[0]['extendedProps']['ausenciaUrl'], url)
        dia = reverse('consultorios:disponibilidad_dia', args=[self.sala.pk, 0])
        self.assertContains(self.client.get(dia, {'fecha': self.fecha + timedelta(days=3)}),
                            'Ausente · necesita cobertura')
        self.assertFalse(self._eventos(self.fecha + timedelta(days=7))[0]['extendedProps']['ausenciaUrl'])
        self.assertContains(self.client.get(url), 'Residente que confirmó disponibilidad')

        tarea_antes = TareaAgendaEGES.objects.get(fecha_afectada=self.fecha)
        self.assertEqual(tarea_antes.accion, AccionEGES.DESHABILITAR)
        self._confirmar(ausencia)
        self._confirmar(ausencia)
        ausencia.refresh_from_db()
        self.assertEqual(ausencia.residente_asignado, self.residente)
        self.assertEqual(TareaAgendaEGES.objects.filter(fecha_afectada=self.fecha).count(), 1)
        tarea_antes.refresh_from_db()
        self.assertEqual(tarea_antes.accion, AccionEGES.REASIGNAR)
        self.assertEqual(tarea_antes.profesional_interno, self.residente)
        self.assertIn('Cobertura confirmada', self._eventos(self.fecha)[0]['title'])
        cubierta = self.client.get(grilla, {'fecha': self.fecha})
        self.assertContains(cubierta, 'class="timeline-nombre">reemplazo</span>')
        self.assertContains(cubierta, '>Cobertura confirmada</span>')

        url_eges = reverse('consultorios:tarea_eges_ejecutada', args=[tarea_antes.pk])
        self.client.post(url_eges, {'accion_vista': AccionEGES.DESHABILITAR})
        tarea_antes.refresh_from_db()
        self.assertEqual(tarea_antes.estado, EstadoTareaEGES.PENDIENTE)
        self.client.post(url_eges, {'accion_vista': AccionEGES.REASIGNAR})
        tarea_antes.refresh_from_db()
        self.assertEqual(tarea_antes.estado, EstadoTareaEGES.EJECUTADO)

    def test_reasigna_despues_de_una_tarea_ya_ejecutada_sin_cambiar_historial(self):
        self._reportar()
        ausencia = AusenciaCobertura.objects.get()
        original = TareaAgendaEGES.objects.get(fecha_afectada=self.fecha)
        self.client.post(
            reverse('consultorios:tarea_eges_ejecutada', args=[original.pk]),
            {'accion_vista': AccionEGES.DESHABILITAR},
        )
        self._confirmar(ausencia)
        original.refresh_from_db()
        self.assertEqual(original.estado, EstadoTareaEGES.EJECUTADO)
        self.assertEqual(original.accion, AccionEGES.DESHABILITAR)
        self.assertEqual(
            TareaAgendaEGES.objects.get(
                fecha_afectada=self.fecha, estado=EstadoTareaEGES.PENDIENTE
            ).accion, AccionEGES.REASIGNAR,
        )

    def test_agenda_especializada_no_se_asigna_ni_se_publica_libre(self):
        BloqueHorario.objects.filter(pk=self.bloque.pk).update(permite_cobertura_residente=False)
        self._reportar()
        ausencia = AusenciaCobertura.objects.get()
        r = self.client.get(reverse('consultorios:resolver_ausencia', args=[ausencia.pk]))
        self.assertContains(r, 'Esta práctica no se cubre con residentes')
        self.assertNotContains(r, 'Confirmar cobertura')
        self._confirmar(ausencia)
        ausencia.refresh_from_db()
        self.assertEqual(ausencia.estado, EstadoAusenciaCobertura.REPORTADA)
        self.assertIn('revisar agenda y sala', self._eventos(self.fecha)[0]['title'])

    def test_inelegibilidad_se_revalida_y_los_inactivos_no_tienen_acceso(self):
        self._reportar()
        ausencia = AusenciaCobertura.objects.get()
        AusenciaResidente.objects.create(
            residente=self.residente, fecha_inicio=self.fecha, fecha_fin=self.fecha, motivo='VACACIONES',
        )
        self._confirmar(ausencia)
        ausencia.refresh_from_db()
        self.assertFalse(ausencia.residente_asignado_id)
        self.client.force_login(self.residente)
        self.assertEqual(self.client.get(reverse('consultorios:resolver_ausencia', args=[ausencia.pk])).status_code, 403)

    def test_propone_por_anio_y_excluye_rotacion_y_guardia_publicada(self):
        self.bloque.tipo_titular = 'R2'
        r3 = self._residente('otro_anio', nivel='R3')
        rotante = self._residente('rota')
        de_guardia = self._residente('guardia')
        RotacionExterna.objects.create(residente=rotante, fecha_inicio=self.fecha, fecha_fin=self.fecha)
        tipo = ConfiguracionTipoGuardia.objects.create(
            nombre='Guardia', hora_inicio=time(16), hora_fin=time(20), dias_semana='L',
        )
        AsignacionGuardia.objects.create(residente=de_guardia, tipo_guardia=tipo, fecha=self.fecha, estado='PUBLICADA')
        elegibles = sugerir_cobertura(self.bloque, self.fecha, limite=None)['candidatos']
        self.assertEqual([c['usuario'] for c in elegibles], [self.residente])
        self.assertNotIn(r3, [c['usuario'] for c in elegibles])
