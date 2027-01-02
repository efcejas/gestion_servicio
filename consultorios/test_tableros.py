from types import SimpleNamespace
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.utils import timezone

from . import tableros
from .permisos import (
    GRUPO_ADMIN_CONSULTORIOS, GRUPO_COORDINACION_CONSULTORIOS,
    GRUPO_REFERENTE_CONSULTORIOS, GRUPO_REGISTRO_CONSULTORIOS,
)


def usuario(rol='medico_staff', *grupos, pk=1, anio='2'):
    return SimpleNamespace(is_authenticated=True, is_active=True, is_superuser=False,
                           pk=pk, rol=rol, anio_residencia=anio, username='prueba',
                           es_residente_activo=lambda: True, _grupos_consultorios_cache=frozenset(grupos))


@override_settings(CONSULTORIOS_APROBADOR_RESIDENCIA_ID=999)
class TablerosTests(SimpleTestCase):
    def test_perfiles(self):
        for u, esperado in [
            (usuario(pk=999), 'jefatura'),
            (usuario('medico_staff', GRUPO_COORDINACION_CONSULTORIOS), 'coordinacion'),
            (usuario('administrativo', GRUPO_ADMIN_CONSULTORIOS), 'administracion'),
            (usuario('medico_residente', GRUPO_REFERENTE_CONSULTORIOS, anio='R4'), 'referente'),
            (usuario('medico_residente', GRUPO_REFERENTE_CONSULTORIOS), 'residente'),
            (usuario('medico_residente', GRUPO_REGISTRO_CONSULTORIOS), 'consulta'),
            (usuario(), 'consulta'),
        ]:
            with self.subTest(perfil=esperado):
                self.assertEqual(tableros.perfil_de(u), esperado)

    def test_no_permite_elegir_otro_usuario_por_url(self):
        req = RequestFactory().get('/?vista=jefatura&persona=999')
        req.user = usuario('medico_residente')
        with patch.object(tableros, '_plan') as plan:
            t = tableros.resumen(req, lambda: {})
        self.assertIs(plan.call_args.args[1], req.user)
        self.assertEqual(t['perfil'], 'residente')
        self.assertFalse(t['previa'])
        self.assertNotIn('tb-selector', render_to_string('consultorios/_tablero.html', {'t': t}))

    def test_previa_sin_acciones_ni_cambio_de_usuario(self):
        req = RequestFactory().get('/?vista=consulta')
        req.user = usuario(pk=999)
        t = tableros.resumen(req, lambda: dict(consultorios=[], fecha_hora=timezone.now()))
        self.assertTrue(t['previa'])
        self.assertEqual(req.user.pk, 999)
        html = render_to_string('consultorios/_tablero.html', {'t': t})
        self.assertIn('Volver a Jefatura', html)
        self.assertNotIn('href=', html.split('</form>')[-1])

    def test_persona_debe_pertenecer_al_perfil(self):
        req = RequestFactory().get('/?vista=referente&persona=999')
        req.user = usuario(pk=999)
        with patch.object(tableros, '_personas', return_value=[]):
            t = tableros.resumen(req, lambda: {})
        self.assertTrue(t['sin_persona'])
        self.assertIsNone(t['persona'])

    def test_ingreso_del_modulo_segun_perfil(self):
        from . import views

        for u, destino in [
            (usuario(pk=999), 'mi_tablero'),
            (usuario('medico_staff', GRUPO_COORDINACION_CONSULTORIOS), 'mi_tablero'),
            (usuario('administrativo', GRUPO_ADMIN_CONSULTORIOS), 'mi_tablero'),
            (usuario('jefe_residentes', GRUPO_REFERENTE_CONSULTORIOS), 'mi_tablero'),
            (usuario('medico_residente'), 'mi_tablero'),
            (usuario(), 'resumen'),
            (usuario('administrativo', GRUPO_REGISTRO_CONSULTORIOS), 'resumen'),
        ]:
            req = RequestFactory().get('/')
            req.user = u
            with self.subTest(rol=u.rol), patch.object(views, 'mi_tablero', return_value='mi_tablero'), \
                    patch.object(views, 'resumen_consultorios', return_value='resumen'):
                self.assertEqual(views.dashboard_consultorios(req), destino)
