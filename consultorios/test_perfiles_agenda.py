from datetime import time, timedelta
import re
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import BloqueHorario, Consultorio
from .permisos import (
    GRUPO_ADMIN_CONSULTORIOS, GRUPO_COORDINACION_CONSULTORIOS,
    GRUPO_REFERENTE_CONSULTORIOS, GRUPO_REGISTRO_CONSULTORIOS,
)


class AlcanceAgendaConsultoriosTest(TestCase):
    def setUp(self):
        u = get_user_model()
        self.planta = u.objects.create_user(username='planta_qa', rol='medico_staff', perfil_completo=True)
        self.residente = u.objects.create_user(
            username='r2_qa', rol='medico_residente', anio_residencia='R2', perfil_completo=True,
        )
        self.referente = u.objects.create_user(
            username='r4_qa', rol='medico_residente', anio_residencia='R4', perfil_completo=True,
        )
        self.coordinadora = u.objects.create_user(username='coord_qa', rol='medico_staff', perfil_completo=True)
        self.consulta = u.objects.create_user(username='consulta_qa', perfil_completo=True)
        self.operativa = u.objects.create_user(username='operativa_qa', perfil_completo=True)
        self.jefatura = u.objects.create_user(username='jefatura_perfiles_qa', rol='jefe_servicio', perfil_completo=True)
        self.otro_jefe = u.objects.create_user(username='otro_jefe_perfiles_qa', rol='jefe_servicio', perfil_completo=True)
        self.enterContext(self.settings(CONSULTORIOS_APROBADOR_RESIDENCIA_ID=self.jefatura.pk))
        self.enterContext(patch('consultorios.views.feriados_en_periodo', return_value=([], [])))
        for usuario, nombre in (
            (self.consulta, GRUPO_REGISTRO_CONSULTORIOS),
            (self.operativa, GRUPO_ADMIN_CONSULTORIOS),
            (self.coordinadora, GRUPO_COORDINACION_CONSULTORIOS),
            (self.referente, GRUPO_REFERENTE_CONSULTORIOS),
        ):
            usuario.groups.add(Group.objects.get(name=nombre))
        self.sala = Consultorio.objects.create(nombre='Consultorio QA', ubicacion='Piso QA')
        self.fecha = timezone.localdate() + timedelta(days=4)
        datos = dict(consultorio=self.sala, dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha)
        self.normal = BloqueHorario.objects.create(
            profesional_interno=self.planta, hora_inicio=time(9), hora_fin=time(10), **datos,
        )
        self.generico = BloqueHorario.objects.create(
            tipo_titular='R2', hora_inicio=time(10), hora_fin=time(11), **datos,
        )
        self.nominal = BloqueHorario.objects.create(
            profesional_interno=self.residente, hora_inicio=time(11), hora_fin=time(12), **datos,
        )

    def url(self, nombre, *args):
        return reverse('consultorios:' + nombre, args=args)

    def test_orden_de_navegacion_para_jefatura_y_superusuario(self):
        superusuario = get_user_model().objects.create_superuser(
            username='navegacion_super_qa', password=None, perfil_completo=True,
        )
        orden = [
            'dashboard', 'grilla_semanal', 'residencia', 'residencia_propuestas', 'residencia_mis_propuestas',
            'lista', 'ausencias_pendientes', 'ausencias_historial', 'agendas_descubiertas',
            'profesionales_lista', 'bloque_crear', 'asignacion_rapida_bloques',
            'bandeja_eges', 'historial_eges', 'solicitudes_extra_lista',
        ]
        for usuario in (self.jefatura, superusuario):
            with self.subTest(usuario=usuario.username):
                self.client.force_login(usuario)
                respuesta = self.client.get(self.url('grilla_semanal'), {'fecha': self.fecha})
                self.assertEqual(respuesta.status_code, 200)
                nav = respuesta.content.decode().split('id="consultorios-subnav-scroll"', 1)[1].split('</div>', 1)[0]
                self.assertEqual(
                    [url.split('?', 1)[0] for url in re.findall(r'href="([^"]+)"', nav)],
                    [self.url(nombre) for nombre in orden],
                )

        self.client.force_login(self.referente)
        respuesta = self.client.get(self.url('grilla_semanal'), {'fecha': self.fecha})
        nav = respuesta.content.decode().split('id="consultorios-subnav-scroll"', 1)[1].split('</div>', 1)[0]
        self.assertEqual(re.findall(r'href="([^"]+)"', nav), [
            self.url(nombre) for nombre in (
                'residencia', 'residencia_mis_propuestas', 'dashboard', 'grilla_semanal', 'lista',
            )
        ])

    def test_lectura_incluye_quien_ocupa_y_no_permita_cambios(self):
        for usuario in (self.planta, self.residente, self.consulta, self.otro_jefe):
            self.client.force_login(usuario)
            grilla = self.client.get(self.url('grilla_semanal'), {'fecha': self.fecha, 'libres': '1'})
            self.assertContains(grilla, 'planta_qa')
            self.assertContains(grilla, 'r2_qa')
            self.assertContains(grilla, '>Libre</span>')
            self.assertNotContains(grilla, self.url('bloque_crear'))
            self.assertEqual(self.client.get(self.url('disponibilidad_dia', self.sala.pk, self.fecha.weekday())).status_code, 200)
            self.assertEqual(self.client.post(self.url('bloque_editar', self.normal.pk), {}).status_code, 403)
            self.assertEqual(self.client.get(self.url('ausencias_pendientes')).status_code, 403)
            self.assertEqual(self.client.get(self.url('bandeja_eges')).status_code, 403)

    def test_coordinacion_solo_agenda_de_planta(self):
        self.client.force_login(self.coordinadora)
        self.assertEqual(self.client.get(self.url('bloque_editar', self.normal.pk)).status_code, 200)
        for bloque in (self.generico, self.nominal):
            self.assertEqual(self.client.get(self.url('bloque_editar', bloque.pk)).status_code, 403)
            self.assertEqual(self.client.post(self.url('bloque_editar', bloque.pk), {}).status_code, 403)
        datos = {
            'consultorio': self.sala.pk, 'tipo_titular': 'NOMINAL', 'profesional_interno': self.planta.pk,
            'dia_semana': self.fecha.weekday(), 'hora_inicio': '15:00', 'hora_fin': '16:00',
            'fecha_inicio_vigencia': self.fecha, 'frecuencia': 'SEMANAL',
            'tipo_actividad': 'ECO_GENERAL', 'tipo_lista': 'LISTA_STAFF', 'estado': 'ACTIVO',
            'prioridad_cobertura': 3,
        }
        no_valido = self.client.post(self.url('bloque_crear'), {**datos, 'tipo_titular': 'R2'})
        self.assertIn('tipo_titular', no_valido.context['form'].errors)
        no_valido = self.client.post(self.url('bloque_crear'), {**datos, 'profesional_interno': self.residente.pk})
        self.assertIn('profesional_interno', no_valido.context['form'].errors)
        self.assertEqual(BloqueHorario.objects.count(), 3)
        valido = self.client.post(self.url('bloque_crear'), datos)
        self.assertEqual(valido.status_code, 302, getattr(valido, 'context', ''))
        self.assertEqual(BloqueHorario.objects.count(), 4)
        agenda = self.client.get(self.url('agenda_consultorio_api', self.sala.pk), {
            'start': self.fecha, 'end': self.fecha + timedelta(days=1),
        }).json()
        self.assertEqual({e['id'] for e in agenda if e['extendedProps']['puedeEditar']},
                         {str(self.normal.pk), str(BloqueHorario.objects.latest('pk').pk)})

    def test_operativa_y_referente_no_pueden_sustituir_aprobacion(self):
        self.client.force_login(self.operativa)
        self.assertEqual(self.client.get(self.url('bandeja_eges')).status_code, 200)
        self.assertEqual(self.client.get(self.url('reportar_ausencia', self.normal.pk)).status_code, 200)
        self.assertEqual(self.client.post(self.url('bloque_editar', self.normal.pk), {}).status_code, 403)
        self.assertEqual(self.client.post(self.url('asignar_cobertura', 999), {}).status_code, 403)
        self.assertEqual(self.client.get(self.url('residencia_propuestas')).status_code, 403)
        self.client.force_login(self.referente)
        self.assertEqual(self.client.get(self.url('residencia_mis_propuestas')).status_code, 200)
        self.assertEqual(self.client.get(self.url('residencia_propuestas')).status_code, 403)
        self.residente.groups.add(Group.objects.get(name=GRUPO_REFERENTE_CONSULTORIOS))
        self.client.force_login(self.residente)
        self.assertEqual(self.client.get(self.url('residencia_mis_propuestas')).status_code, 403)
        self.client.force_login(self.jefatura)
        self.assertEqual(self.client.get(self.url('residencia_propuestas')).status_code, 200)
        self.assertEqual(self.client.get(self.url('bloque_editar', self.generico.pk)).status_code, 200)

    def test_revocar_grupo_retira_capacidad_de_referente(self):
        grupo = Group.objects.get(name=GRUPO_REFERENTE_CONSULTORIOS)
        self.client.force_login(self.referente)
        self.assertEqual(self.client.get(self.url('residencia_proponer')).status_code, 200)
        self.referente.groups.remove(grupo)
        self.client.force_login(self.referente)
        self.assertEqual(self.client.get(self.url('residencia_proponer')).status_code, 403)
        for accion in ('distribuir', 'asignar'):
            respuesta = self.client.post(self.url('residencia_plan_accion', 999), {
                'fecha': self.fecha.isoformat(), 'accion': accion, 'anio': 4,
                'residente': self.referente.pk,
            })
            self.assertEqual(respuesta.status_code, 403)
        self.assertEqual(self.client.get(self.url('residencia_propuestas')).status_code, 403)
        self.assertEqual(self.client.post(self.url('residencia_propuesta_resolver', 999),
                                          {'accion': 'aprobar', 'prioridad': 'BLANDO'}).status_code, 403)
