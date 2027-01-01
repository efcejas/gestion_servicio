"""Coberturas por año y accesos de planificación de la referente."""
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from django.core.exceptions import PermissionDenied
from django.test import RequestFactory, TestCase
from django.utils import timezone

from . import residencia, residencia_propuestas
from .models import Consultorio, TipoActividad


class AgendaReferenteTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.datos = {
            'consultorio': Consultorio.objects.create(nombre='Sala de prueba').pk,
            'fecha': (timezone.localdate() + timedelta(days=7)).isoformat(),
            'inicio': '14:00', 'fin': '18:00', 'anio': '2',
            'frecuencia': 'SEMANAL', 'practica': TipoActividad.ECO_GENERAL,
        }

    def formulario(self, modo, referente=True, **datos):
        req = self.factory.post('/?modo=' + modo, {**self.datos, **datos})
        req.user = SimpleNamespace(is_authenticated=True)
        with (
            patch.object(residencia_propuestas, 'es_referente_consultorios', return_value=referente),
            patch.object(residencia_propuestas, 'guardar_propuesta', return_value=False),
            patch.object(residencia_propuestas, 'render', side_effect=lambda r, t, c: c),
        ):
            return residencia_propuestas.proponer(req)['form']

    def test_fija_exige_anio_y_frecuencia_recurrente(self):
        for frecuencia in ('SEMANAL', 'QUINCENAL'):
            self.assertTrue(self.formulario('fija', frecuencia=frecuencia).is_valid())
        self.assertIn('anio', self.formulario('fija', anio='').errors)
        self.assertIn('frecuencia', self.formulario('fija', frecuencia='UNICA').errors)

    def test_fecha_puntual_ignora_recurrencia_enviada(self):
        form = self.formulario('puntual', fecha_fin='2099-12-31')
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data['frecuencia'], 'UNICA')
        self.assertIsNone(form.cleaned_data['fecha_fin'])

    def test_no_habilita_propuestas_a_otros_residentes(self):
        with self.assertRaises(PermissionDenied):
            self.formulario('fija', referente=False)

    def test_anios_de_cobertura(self):
        self.assertEqual(residencia.ANIOS_COBERTURA, (1, 2, 3, 4))
