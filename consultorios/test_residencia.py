from datetime import time, timedelta
from unittest.mock import patch
from equipos.models import AreaServicio, EquipoImagen

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import (AccionEGES, AusenciaCobertura, EstadoAusenciaCobertura,
                     AsignacionEquipoConsultorio, BloqueHorario, Consultorio, TareaAgendaEGES, EstadoTareaEGES)
from .permisos import GRUPO_ADMIN_CONSULTORIOS, GRUPO_REFERENTE_CONSULTORIOS
from .residencia_models import FranjaResidencia, PropuestaBloqueResidencia, PublicacionResidencia


@override_settings(CONSULTORIOS_EMAIL_NOTIFICACIONES=True,
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   STORAGES={'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
                             'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'}})
class ResidenciaFlujoTest(TestCase):
    def setUp(self):
        u = get_user_model()
        self.admin = u.objects.create_user(username='adminqa', rol='administrativo', email='admin@example.test', perfil_completo=True)
        self.referente = u.objects.create_user(username='referenteqa', rol='medico_residente', anio_residencia='R4', email='referente@example.test', perfil_completo=True)
        self.r2 = u.objects.create_user(username='residenteqa', rol='medico_residente', anio_residencia='R2', email='residente@example.test', perfil_completo=True)
        self.r3 = u.objects.create_user(username='r3qa', rol='medico_residente', anio_residencia='R3', email='r3@example.test', perfil_completo=True)
        self.jefatura = u.objects.create_user(username='jefaturaqa', rol='jefe_servicio', perfil_completo=True)
        self.enterContext(self.settings(CONSULTORIOS_APROBADOR_RESIDENCIA_ID=self.jefatura.pk))
        self.admin.groups.add(Group.objects.get(name=GRUPO_ADMIN_CONSULTORIOS))
        self.referente.groups.add(Group.objects.get(name=GRUPO_REFERENTE_CONSULTORIOS))
        self.sala = Consultorio.objects.create(nombre='IM10 QA')
        self.equipo = EquipoImagen.objects.create(nombre='Eco QA', area=AreaServicio.ECOGRAFIA)
        AsignacionEquipoConsultorio.objects.create(
            consultorio=self.sala, equipo=self.equipo, es_permanente=True, fecha_inicio=timezone.localdate(),
        )
        self.fecha = timezone.localdate() + timedelta(days=5)
        self.index = reverse('consultorios:residencia')
        self.datos = dict(
            titulo='Plan de enero QA', consultorio=self.sala.pk, fecha=self.fecha.isoformat(),
            ultima=(self.fecha + timedelta(days=7)).isoformat(), frecuencia=7, inicio='14:00',
            fin='16:00', practica='ECO_GENERAL', plazo=self.fecha.isoformat(), verificado='on', planta_revisada='on',
        )

    def test_bandeja_de_aprobacion_es_privada_y_mis_propuestas_esta_separada(self):
        otro_jefe = get_user_model().objects.create_user(
            username='otro_jefe_qa', rol='jefe_servicio', perfil_completo=True,
        )
        superusuario = get_user_model().objects.create_superuser(
            username='super_qa', password=None, perfil_completo=True,
        )
        ajena = PropuestaBloqueResidencia.objects.create(
            consultorio=self.sala, solicitada_por=otro_jefe, fecha=self.fecha,
            inicio=time(14), fin=time(15), anio=2, practica='ECO_GENERAL',
        )
        cola = reverse('consultorios:residencia_propuestas')
        mis = reverse('consultorios:residencia_mis_propuestas')
        resolver = reverse('consultorios:residencia_propuesta_resolver', args=[ajena.pk])
        for user in (self.referente, self.admin, otro_jefe, self.r2):
            self.client.force_login(user)
            self.assertEqual(self.client.get(cola).status_code, 403)
            self.assertEqual(self.client.post(resolver, {'accion':'aprobar'}).status_code, 403)
        self.client.force_login(self.referente)
        m = self.client.get(mis)
        self.assertEqual(m.status_code, 200)
        self.assertFalse(m.context['propuestas'])
        self.assertNotContains(m, 'Aprobaciones de residencia')
        for user in (self.jefatura, superusuario):
            self.client.force_login(user)
            self.assertContains(self.client.get(cola), 'Aprobar')

    def test_jefatura_y_superusuario_proponen_con_actor_y_aprobacion_explicita(self):
        superusuario = get_user_model().objects.create_superuser(
            username='super_respaldo_qa', password=None, perfil_completo=True,
        )
        for indice, (actor, aprobador) in enumerate(((self.jefatura, superusuario), (superusuario, self.jefatura))):
            with self.subTest(actor=actor.username):
                fecha = self.fecha + timedelta(days=indice * 7)
                self.client.force_login(actor)
                self.assertEqual(self.client.get(reverse('consultorios:residencia_proponer')).status_code, 200)
                respuesta = self.client.post(reverse('consultorios:residencia_proponer'), {
                    'consultorio': self.sala.pk, 'fecha': fecha.isoformat(), 'inicio': '14:00',
                    'fin': '16:00', 'anio': '', 'practica': 'ECO_GENERAL', 'frecuencia': 'UNICA',
                })
                self.assertEqual(respuesta.status_code, 302)
                propuesta = PropuestaBloqueResidencia.objects.get(solicitada_por=actor)
                self.assertEqual(propuesta.estado, 'PENDIENTE')
                self.assertIsNone(propuesta.bloque_aprobado_id)
                self.assertEqual(propuesta.historial[-1]['usuario_id'], actor.pk)
                self.assertFalse(TareaAgendaEGES.objects.exists())
                resolver = reverse('consultorios:residencia_propuesta_resolver', args=[propuesta.pk])
                self.client.force_login(aprobador)
                self.client.post(resolver, {'accion': 'aprobar'})
                propuesta.refresh_from_db()
                self.assertEqual(propuesta.estado, 'PENDIENTE')
                self.client.post(resolver, {'accion': 'aprobar', 'prioridad': 'BLANDO'})
                propuesta.refresh_from_db()
                self.assertEqual(propuesta.estado, 'APROBADA')
                self.assertEqual(propuesta.resuelta_por, aprobador)
                self.assertEqual(propuesta.historial[-1]['usuario_id'], aprobador.pk)
                self.assertFalse(actor.groups.filter(name=GRUPO_REFERENTE_CONSULTORIOS).exists())

    def test_flujo_completo(self):
        self.client.force_login(self.admin)
        publicacion = self.client.get(self.index)
        self.assertContains(publicacion, 'residencia-campos w-full min-w-0')
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(self.index, self.datos)
        self.assertEqual(r.status_code, 302, r.context and r.context['form'].errors)
        self.assertCountEqual([m.to[0] for m in mail.outbox], [self.referente.email])
        primera, segunda = FranjaResidencia.objects.all()
        accion = reverse('consultorios:residencia_resolver', args=[primera.pk])
        self.assertFalse(TareaAgendaEGES.objects.exists())
        self.assertIsNone(primera.anio)
        self.assertEqual(self.client.post(accion, {'accion':'reservar', 'anio': '2'}).status_code, 403)
        self.client.force_login(self.r3)
        self.assertNotContains(self.client.get(self.index), self.datos['titulo'])
        self.assertEqual(self.client.post(accion, {'accion':'reservar'}).status_code, 403)
        self.client.force_login(self.referente)
        self.assertEqual(self.client.get(reverse('consultorios:bloque_crear')).status_code, 403)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(accion, {'accion':'reservar', 'anio':'2'})
        primera.refresh_from_db()
        self.assertEqual(primera.estado, 'RESERVADA')
        self.assertFalse(TareaAgendaEGES.objects.exists())
        self.assertEqual(self.client.post(accion, {'accion':'confirmar', 'residente':self.r3.pk}).status_code, 404)
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(accion, {'accion':'confirmar', 'residente':self.r2.pk})
            self.client.post(accion, {'accion':'confirmar', 'residente':self.r2.pk})
        primera.refresh_from_db()
        self.assertEqual(primera.bloque.profesional_interno, self.r2)
        self.assertEqual(primera.bloque.fecha_fin_vigencia, self.fecha)
        self.assertEqual(len(mail.outbox), 3)
        cierre = reverse('consultorios:residencia_cerrar', args=[primera.publicacion_id])
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(cierre, {'confirmo': '1'})
            self.client.post(cierre, {'confirmo': '1'})
        segunda.refresh_from_db()
        self.assertEqual(segunda.estado, 'SIN_COBERTURA')
        self.assertEqual(len(mail.outbox), 4)
        self.assertIn('Sin cubrir', mail.outbox[-1].body)
        self.assertEqual(mail.outbox[-1].to, [self.admin.email])
        tarea = TareaAgendaEGES.objects.get()
        self.client.force_login(self.admin)
        self.client.post(reverse('consultorios:tarea_eges_ejecutada', args=[tarea.pk]), {'accion_vista': tarea.accion})
        tarea.refresh_from_db()
        self.assertEqual(tarea.estado, EstadoTareaEGES.EJECUTADO)

    def test_no_publica_un_solapamiento_existente(self):
        self.client.force_login(self.admin)
        BloqueHorario.objects.create(consultorio=self.sala, profesional_interno=self.admin,
            dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha,
            hora_inicio=time(13), hora_fin=time(15))
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(self.index, self.datos)
        self.assertContains(r, 'La sala no está libre')
        self.assertFalse(PublicacionResidencia.objects.exists())
        self.assertFalse(hasattr(mail, 'outbox') and mail.outbox)


    def test_ausencia_especializada_se_ofrece_solo_como_otra_practica(self):
        self.client.force_login(self.admin)
        bloque = BloqueHorario.objects.create(
            consultorio=self.sala, profesional_interno=self.admin,
            dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha,
            hora_inicio=time(14), hora_fin=time(16), permite_cobertura_residente=False,
        )
        a = AusenciaCobertura.objects.create(
            bloque=bloque, fecha_ausencia=self.fecha, reportado_por=self.admin,
            profesional_ausente_interno=self.admin, motivo='LICENCIA',
            estado=EstadoAusenciaCobertura.SIN_COBERTURA, practica_alternativa='ECO_GENERAL',
            detalle_practica_alternativa='Ecografía general',
        )
        r = self.client.post(self.index, {**self.datos, 'ausencia_origen': a.pk, 'frecuencia': 0, 'ultima': ''})
        self.assertEqual(r.status_code, 302, r.context and r.context['form'].errors)
        f = FranjaResidencia.objects.get()
        self.client.force_login(self.referente)
        self.client.post(reverse('consultorios:residencia_resolver', args=[f.pk]),
                         {'accion': 'reservar', 'anio': '2'})
        self.client.post(reverse('consultorios:residencia_resolver', args=[f.pk]),
                         {'accion': 'confirmar', 'residente': self.r2.pk})
        a.refresh_from_db()
        self.assertEqual(a.estado, EstadoAusenciaCobertura.SIN_COBERTURA)
        self.assertEqual(a.agenda_alternativa.profesional_interno, self.r2)
        self.assertFalse(TareaAgendaEGES.objects.filter(accion=AccionEGES.REASIGNAR).exists())
        self.assertEqual(a.agenda_alternativa.tarea_eges.accion, AccionEGES.HABILITAR)

    def test_acepta_residente_del_anio_elegido(self):
        self.client.force_login(self.admin)
        self.client.post(self.index, self.datos)
        f = FranjaResidencia.objects.first()
        url = reverse('consultorios:residencia_resolver', args=[f.pk])
        self.client.force_login(self.referente)
        self.client.post(url, {'accion':'reservar', 'anio':'1'})
        f.refresh_from_db()
        self.assertIsNone(f.anio)
        self.client.post(url, {'accion':'reservar', 'anio':'2'})
        self.client.force_login(self.r3)
        self.assertEqual(self.client.post(url, {'accion':'tomar'}).status_code, 403)
        self.client.force_login(self.r2)
        self.assertContains(self.client.get(self.index), 'Tomar la franja')
        self.client.post(url, {'accion':'tomar'})
        self.client.post(url, {'accion':'tomar'})
        f.refresh_from_db()
        self.assertEqual(f.bloque.profesional_interno, self.r2)
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)

    def test_formulario_propuesta_conserva_variantes_y_errores(self):
        bloque = BloqueHorario.objects.create(
            consultorio=self.sala, tipo_titular='R2',
            dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha,
            hora_inicio=time(14), hora_fin=time(16),
        )
        self.client.force_login(self.referente)
        crear = reverse('consultorios:residencia_proponer')
        editar = reverse('consultorios:residencia_horario', args=[bloque.pk])

        for url, incluye_destino in ((crear, True), (editar, False)):
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertContains(respuesta, 'name="csrfmiddlewaretoken"')
                self.assertContains(respuesta, 'rounded-xl border border-gray-200')
                self.assertContains(respuesta, 'aria-labelledby="propuesta-horario"')
                if incluye_destino:
                    self.assertContains(respuesta, 'aria-labelledby="propuesta-destino"')
                else:
                    self.assertNotContains(respuesta, 'aria-labelledby="propuesta-destino"')
                self.assertContains(respuesta, reverse('consultorios:grilla_semanal'))

        respuesta = self.client.post(editar, {
            'fecha': self.fecha.isoformat(), 'inicio': '14:00', 'fin': '',
        })
        self.assertContains(respuesta, 'Este campo es obligatorio.')
        self.assertContains(respuesta, 'value="14:00"')
        self.assertFalse(PropuestaBloqueResidencia.objects.exists())

    def test_edicion_en_grilla_conserva_tramo_pasado_y_bloquea_planta(self):
        pasado = self.fecha - timedelta(days=7)
        bloque = BloqueHorario.objects.create(consultorio=self.sala, tipo_titular='R2',
            dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=pasado,
            hora_inicio=time(14), hora_fin=time(16))
        staff = BloqueHorario.objects.create(consultorio=self.sala, profesional_interno=self.admin,
            dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha,
            hora_inicio=time(17), hora_fin=time(18))
        self.client.force_login(self.referente)
        url = reverse('consultorios:residencia_horario', args=[bloque.pk])
        self.assertEqual(self.client.get(reverse('consultorios:residencia_horario', args=[staff.pk])).status_code, 403)
        self.assertEqual(self.client.get(url, {'fecha':self.fecha.isoformat()}).status_code, 200)
        r = self.client.post(url, {'fecha':self.fecha.isoformat(), 'inicio':'14:00','fin':'17:30'})
        self.assertIn('conflicto', ' '.join(r.context['form'].non_field_errors()).lower())
        bloque.refresh_from_db()
        self.assertIsNone(bloque.fecha_fin_vigencia)
        r = self.client.post(url, {'fecha':self.fecha.isoformat(), 'inicio':'14:00','fin':'16:30'})
        self.assertEqual(r.status_code, 302)
        bloque.refresh_from_db()
        self.assertEqual(bloque.hora_fin, time(16))
        self.assertIsNone(bloque.fecha_fin_vigencia)
        tareas_antes = TareaAgendaEGES.objects.count()
        propuesta = PropuestaBloqueResidencia.objects.get(bloque_original=bloque)
        self.assertEqual(propuesta.estado, 'PENDIENTE')
        self.client.force_login(self.jefatura)
        url_approve = reverse('consultorios:residencia_propuesta_resolver', args=[propuesta.pk])
        self.assertEqual(self.client.post(url_approve, {'accion': 'aprobar', 'prioridad': 'BLANDO'}).status_code, 302)
        propuesta.refresh_from_db()
        bloque.refresh_from_db()
        self.assertEqual(propuesta.estado, 'APROBADA')
        self.assertEqual(bloque.fecha_fin_vigencia, self.fecha - timedelta(days=1))
        self.assertEqual(TareaAgendaEGES.objects.count(), tareas_antes)
        self.assertEqual(BloqueHorario.objects.get(tipo_titular='R2', fecha_inicio_vigencia=self.fecha).hora_fin, time(16,30))

    def test_cobertura_real_reasigna_sin_crear_bloque_nuevo(self):
        self.client.force_login(self.admin)
        bloque = BloqueHorario.objects.create(
            consultorio=self.sala, profesional_interno=self.admin, dia_semana=self.fecha.weekday(),
            fecha_inicio_vigencia=self.fecha, hora_inicio=time(14), hora_fin=time(16),
            permite_cobertura_residente=True,
        )
        a = AusenciaCobertura.objects.create(bloque=bloque, fecha_ausencia=self.fecha,
            reportado_por=self.admin, profesional_ausente_interno=self.admin, motivo='LICENCIA')
        r = self.client.post(self.index, {**self.datos, 'ausencia_origen': a.pk, 'frecuencia': 0, 'ultima': ''})
        self.assertEqual(r.status_code, 302, r.context and r.context['form'].errors)
        url = reverse('consultorios:residencia_resolver', args=[FranjaResidencia.objects.get().pk])
        self.client.force_login(self.referente)
        self.client.post(url, {'accion':'reservar', 'anio':'2'})
        self.client.force_login(self.r2)
        self.client.post(url, {'accion':'tomar'})
        a.refresh_from_db()
        self.assertEqual(a.residente_asignado, self.r2)
        self.assertEqual(BloqueHorario.objects.count(), 1)
        self.assertEqual(TareaAgendaEGES.objects.get(fecha_afectada=self.fecha).accion, AccionEGES.REASIGNAR)

    def test_proponer_franja_desde_grilla_y_revalidar_antes_de_aprobar(self):
        crear = reverse('consultorios:residencia_proponer')
        cola = reverse('consultorios:residencia_propuestas')
        datos = dict(consultorio=self.sala.pk, fecha=self.fecha.isoformat(), inicio='14:00',
                     fin='16:00', anio=2, practica='ECO_GENERAL')
        self.client.force_login(self.r2)
        self.assertEqual(self.client.post(crear, datos).status_code, 403)
        self.client.force_login(self.referente)
        r = self.client.get(crear, dict(sala=self.sala.pk, fecha=self.fecha.isoformat(),
                                       inicio='14:00', fin='16:00'))
        self.assertContains(r, 'residencia-propuesta-campos w-full min-w-0')
        self.assertContains(r, 'sm:grid-cols-2 lg:grid-cols-3')
        self.assertLess(r.content.index(b'id="propuesta-siguiente"'),
                        r.content.index(b'<form class="residencia-propuesta-campos'))
        self.assertEqual(r.context['form'].initial['consultorio'], str(self.sala.pk))
        self.assertRedirects(self.client.post(crear, datos), reverse('consultorios:residencia_mis_propuestas'))
        p = PropuestaBloqueResidencia.objects.get()
        self.assertEqual(p.estado, 'PENDIENTE')
        self.assertFalse(BloqueHorario.objects.exists())
        self.assertFalse(TareaAgendaEGES.objects.exists())
        self.assertFalse(FranjaResidencia.objects.exists())
        url = reverse('consultorios:residencia_propuesta_resolver', args=[p.pk])
        self.assertEqual(self.client.post(url, {'accion': 'aprobar'}).status_code, 403)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post(url, {'accion': 'aprobar'}).status_code, 403)
        choque = BloqueHorario.objects.create(
            consultorio=self.sala, profesional_interno=self.admin,
            dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha,
            hora_inicio=time(15), hora_fin=time(17))
        self.client.force_login(self.jefatura)
        self.assertRedirects(self.client.post(url, {'accion': 'aprobar', 'prioridad': 'BLANDO'}), cola)
        p.refresh_from_db()
        self.assertEqual(p.estado, 'PENDIENTE')
        BloqueHorario.objects.filter(pk=choque.pk).update(hora_inicio=time(16))
        self.assertRedirects(self.client.post(url, {'accion': 'aprobar', 'prioridad': 'BLANDO'}), cola)
        p.refresh_from_db()
        self.assertEqual(p.estado, 'APROBADA')
        self.assertEqual(p.resuelta_por, self.jefatura)
        self.assertEqual(p.bloque_aprobado.tipo_titular, 'R2')
        self.assertIsNone(p.bloque_aprobado.profesional_interno)
        self.assertFalse(FranjaResidencia.objects.exists())
        self.assertFalse(TareaAgendaEGES.objects.filter(profesional_interno__isnull=True, profesional_externo__isnull=True).exists())
        self.client.post(url, {'accion': 'aprobar', 'prioridad': 'BLANDO'})
        self.assertEqual(BloqueHorario.objects.filter(tipo_titular='R2').count(), 1)

    def test_propuesta_recurrente_desde_grilla_revalida_conflicto_futuro(self):
        self.client.force_login(self.referente)
        with patch('consultorios.views.feriados_en_periodo', return_value=([], [])):
            grilla = self.client.get(reverse('consultorios:grilla_semanal'), {
                'fecha': self.fecha.isoformat(), 'residentes': '1',
            })
        self.assertContains(grilla, 'Proponer para residencia')
        siguiente = self.fecha + timedelta(days=7)
        BloqueHorario.objects.create(
            consultorio=self.sala, profesional_interno=self.admin, dia_semana=siguiente.weekday(),
            fecha_inicio_vigencia=siguiente, fecha_fin_vigencia=siguiente,
            hora_inicio=time(14), hora_fin=time(16),
        )
        tareas_antes = TareaAgendaEGES.objects.count()
        respuesta = self.client.post(reverse('consultorios:residencia_proponer'), {
            'consultorio': self.sala.pk, 'fecha': self.fecha.isoformat(), 'inicio': '14:00',
            'fin': '16:00', 'anio': '', 'practica': 'ECO_GENERAL',
            'frecuencia': 'SEMANAL', 'fecha_fin': siguiente.isoformat(),
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context['form'].non_field_errors())
        self.assertFalse(PropuestaBloqueResidencia.objects.exists())
        self.assertEqual(TareaAgendaEGES.objects.count(), tareas_antes)

    def test_jefatura_devuelve_y_referente_corrige_sin_habilitar(self):
        self.client.force_login(self.referente)
        crear = reverse('consultorios:residencia_proponer')
        datos = dict(consultorio=self.sala.pk, fecha=self.fecha.isoformat(), inicio='14:00',
                     fin='16:00', anio=2, practica='ECO_GENERAL')
        self.client.post(crear, datos)
        p = PropuestaBloqueResidencia.objects.get()
        url = reverse('consultorios:residencia_propuesta_resolver', args=[p.pk])
        self.client.force_login(self.jefatura)
        self.client.post(url, {'accion': 'devolver', 'comentario': 'Acortar media hora.'})
        p.refresh_from_db()
        self.assertEqual(p.estado, 'DEVUELTA')
        self.client.force_login(self.referente)
        editar = reverse('consultorios:residencia_propuesta_editar', args=[p.pk])
        self.client.post(editar, {**datos, 'fin': '15:30'})
        p.refresh_from_db()
        self.assertEqual((p.estado, p.fin), ('PENDIENTE', time(15, 30)))
        self.assertFalse(BloqueHorario.objects.exists())


    def test_aprobada_se_ofrece_solo_con_accion_explicita_y_se_toma_una_vez(self):
        self.client.force_login(self.referente)
        crear = reverse('consultorios:residencia_proponer')
        self.client.post(crear, dict(consultorio=self.sala.pk, fecha=self.fecha.isoformat(),
                                    inicio='14:00', fin='16:00', anio=2, practica='ECO_GENERAL'))
        p = PropuestaBloqueResidencia.objects.get()
        activar = reverse('consultorios:residencia_propuesta_activar', args=[p.pk])
        self.assertEqual(self.client.post(activar, {'accion': 'ofrecer'}).status_code, 404)
        self.client.force_login(self.jefatura)
        self.client.post(reverse('consultorios:residencia_propuesta_resolver', args=[p.pk]), {'accion': 'aprobar', 'prioridad': 'BLANDO'})
        self.assertFalse(FranjaResidencia.objects.exists())
        self.assertFalse(TareaAgendaEGES.objects.exists())
        self.client.force_login(self.referente)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertRedirects(self.client.post(activar, {'accion': 'ofrecer', 'plazo': self.fecha}), self.index)
        self.assertEqual(mail.outbox[-1].to, [self.r2.email])
        f = FranjaResidencia.objects.get()
        self.assertEqual(f.estado, 'RESERVADA')
        self.assertFalse(TareaAgendaEGES.objects.exists())
        tomar = reverse('consultorios:residencia_resolver', args=[f.pk])
        self.client.force_login(self.r3)
        self.assertEqual(self.client.post(tomar, {'accion': 'tomar'}).status_code, 403)
        self.client.force_login(self.r2)
        self.client.post(tomar, {'accion': 'tomar'})
        self.client.post(tomar, {'accion': 'tomar'})
        f.refresh_from_db()
        self.assertEqual(f.estado, 'CONFIRMADA')
        self.assertEqual(f.residente_nominal, self.r2)
        self.assertIsNone(f.bloque_id)
        f.reserva_aprobada.refresh_from_db()
        self.assertEqual(f.reserva_aprobada.estado, 'ACTIVO')
        self.assertEqual(BloqueHorario.objects.activos().count(), 1)
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)

    def test_aprobada_se_asigna_directamente_sin_ofrecer_a_todo_el_anio(self):
        self.client.force_login(self.referente)
        crear = reverse('consultorios:residencia_proponer')
        self.client.post(crear, dict(consultorio=self.sala.pk, fecha=self.fecha.isoformat(),
                                    inicio='14:00', fin='16:00', anio=2, practica='ECO_GENERAL'))
        p = PropuestaBloqueResidencia.objects.get()
        self.client.force_login(self.jefatura)
        self.client.post(reverse('consultorios:residencia_propuesta_resolver', args=[p.pk]), {'accion': 'aprobar', 'prioridad': 'BLANDO'})
        self.client.force_login(self.referente)
        activar = reverse('consultorios:residencia_propuesta_activar', args=[p.pk])
        self.assertEqual(self.client.post(activar, {'accion': 'asignar', 'residente': self.r3.pk}).status_code, 404)
        self.assertFalse(FranjaResidencia.objects.exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.assertRedirects(self.client.post(activar, {'accion': 'asignar', 'residente': self.r2.pk}), self.index)
        self.assertEqual(FranjaResidencia.objects.get().estado, 'CONFIRMADA')
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)
        self.assertFalse(any('franja ofrecida' in m.subject for m in mail.outbox))

    def test_intervalo_precargado_revalida_si_surgen_bloques(self):
        crear = reverse('consultorios:residencia_proponer')
        self.client.force_login(self.referente)
        parametros = {'sala': self.sala.pk, 'fecha': self.fecha.isoformat(), 'inicio': '09:00', 'fin': '13:00'}
        formulario = self.client.get(crear, parametros)
        self.assertEqual(formulario.context['form'].initial['inicio'], '09:00')
        BloqueHorario.objects.create(
            consultorio=self.sala, dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha,
            hora_inicio=time(10), hora_fin=time(12), tipo_titular='R2',
        )
        tareas_antes = TareaAgendaEGES.objects.count()
        respuesta = self.client.post(crear, {
            'consultorio': self.sala.pk, 'fecha': self.fecha.isoformat(), 'inicio': '09:00',
            'fin': '13:00', 'anio': '', 'practica': 'ECO_GENERAL', 'frecuencia': 'UNICA',
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context['form'].non_field_errors())
        self.assertFalse(PropuestaBloqueResidencia.objects.exists())
        self.assertEqual(TareaAgendaEGES.objects.count(), tareas_antes)

    def test_propuesta_generica_recurrente_requiere_prioridad_y_no_ocupa_grilla(self):
        crear = reverse('consultorios:residencia_proponer')
        datos = {
            'consultorio': self.sala.pk, 'fecha': self.fecha.isoformat(), 'inicio': '14:00',
            'fin': '16:00', 'anio': '', 'practica': 'ECO_GENERAL',
            'frecuencia': 'QUINCENAL', 'fecha_fin': (self.fecha + timedelta(days=28)).isoformat(),
        }
        self.client.force_login(self.referente)
        self.assertEqual(self.client.post(crear, {**datos, 'prioridad': 'BLANDO'}).status_code, 403)
        self.assertRedirects(self.client.post(crear, datos), reverse('consultorios:residencia_mis_propuestas'))
        p = PropuestaBloqueResidencia.objects.get()
        self.assertIsNone(p.anio)
        self.assertFalse(BloqueHorario.objects.exists())
        self.assertFalse(TareaAgendaEGES.objects.exists())
        with patch('consultorios.views.feriados_en_periodo', return_value=([], [])):
            grilla = self.client.get(reverse('consultorios:grilla_semanal'), {'fecha': self.fecha})
        items = [item for fila in grilla.context['grilla'] for dia in fila['dias']
                 for item in dia['items_temporales']]
        self.assertFalse(any(item['tipo'] == 'bloque' for item in items))
        self.assertTrue(any(item['tipo'] == 'propuesta' for item in items))
        url = reverse('consultorios:residencia_propuesta_resolver', args=[p.pk])
        self.assertEqual(self.client.post(url, {'accion': 'aprobar', 'prioridad': 'BLANDO'}).status_code, 403)
        self.client.force_login(self.jefatura)
        self.assertContains(self.client.post(url, {'accion': 'aprobar'}, follow=True), 'Elegí si el bloque')
        p.refresh_from_db()
        self.assertEqual(p.estado, 'PENDIENTE')
        self.client.post(url, {'accion': 'aprobar', 'prioridad': 'DURO'})
        p.refresh_from_db()
        bloque = p.bloque_aprobado
        self.assertEqual((p.estado, bloque.tipo_titular, bloque.prioridad_residencia),
                         ('APROBADA', 'RESIDENTE', 'DURO'))
        self.assertTrue(bloque.esta_vigente(self.fecha + timedelta(days=14)))
        self.assertFalse(bloque.esta_vigente(self.fecha + timedelta(days=7)))
        self.assertEqual(bloque.fecha_fin_vigencia, self.fecha + timedelta(days=28))
        self.assertFalse(TareaAgendaEGES.objects.exists())
        from .services import evaluar_migracion_agenda
        self.assertEqual(evaluar_migracion_agenda(self.sala, self.fecha, time(14), time(16))['estado'], 'BLOQUEADO')
        with patch('consultorios.views.feriados_en_periodo', return_value=([], [])):
            grilla = self.client.get(reverse('consultorios:grilla_semanal'),
                                     {'fecha': self.fecha, 'residentes': '1'})
        self.assertContains(grilla, 'Residente sin año definido')

    def test_aprobacion_masiva_parcial_revalida_conflictos_y_no_duplica(self):
        crear = reverse('consultorios:residencia_proponer')
        masiva = reverse('consultorios:residencia_propuestas_aprobar_masivamente')
        datos = {
            'consultorio': self.sala.pk, 'fecha': self.fecha.isoformat(), 'inicio': '14:00',
            'fin': '16:00', 'anio': '1', 'practica': 'ECO_GENERAL', 'frecuencia': 'SEMANAL',
        }
        self.client.force_login(self.referente)
        self.client.post(crear, datos)
        self.client.post(crear, {**datos, 'anio': '4', 'inicio': '15:00', 'fin': '17:00'})
        primera, choque = PropuestaBloqueResidencia.objects.order_by('pk')
        self.assertEqual(self.client.post(masiva, {'propuestas': [primera.pk], 'prioridad': 'BLANDO'}).status_code, 403)
        superusuario = get_user_model().objects.create_superuser(username='super_lote_qa', password=None, perfil_completo=True)
        self.client.force_login(superusuario)
        self.assertContains(self.client.post(masiva, {'propuestas': [primera.pk, choque.pk]}, follow=True),
                            'elegí una prioridad')
        primera.refresh_from_db()
        self.assertEqual(primera.estado, 'PENDIENTE')
        respuesta = self.client.post(masiva, {'propuestas': [primera.pk, choque.pk], 'prioridad': 'BLANDO'}, follow=True)
        self.assertContains(respuesta, f'Propuesta #{choque.pk}:')
        primera.refresh_from_db()
        choque.refresh_from_db()
        self.assertEqual((primera.estado, choque.estado), ('APROBADA', 'PENDIENTE'))
        self.assertEqual(primera.bloque_aprobado.prioridad_residencia, 'BLANDO')
        from .services import evaluar_migracion_agenda
        self.assertEqual(evaluar_migracion_agenda(self.sala, self.fecha, time(14), time(16))['estado'], 'BLANDO')
        self.client.post(masiva, {'propuestas': [primera.pk], 'prioridad': 'DURO'})
        self.assertEqual(BloqueHorario.objects.count(), 1)
        self.assertFalse(TareaAgendaEGES.objects.exists())

    def test_devolucion_y_reenvio_conservan_historial_de_decisiones(self):
        datos = {'consultorio': self.sala.pk, 'fecha': self.fecha.isoformat(), 'inicio': '14:00',
                 'fin': '16:00', 'anio': '3', 'practica': 'ECO_GENERAL'}
        self.client.force_login(self.referente)
        self.client.post(reverse('consultorios:residencia_proponer'), datos)
        p = PropuestaBloqueResidencia.objects.get()
        self.client.force_login(self.jefatura)
        url = reverse('consultorios:residencia_propuesta_resolver', args=[p.pk])
        self.client.post(url, {'accion': 'devolver', 'comentario': 'Reducir horario'})
        self.client.force_login(self.referente)
        self.client.post(reverse('consultorios:residencia_propuesta_editar', args=[p.pk]), {**datos, 'fin': '15:30'})
        self.client.force_login(self.jefatura)
        self.client.post(url, {'accion': 'rechazar', 'comentario': 'Revisar disponibilidad'})
        p.refresh_from_db()
        self.assertEqual([e['accion'] for e in p.historial], ['ENVIADA', 'DEVUELTA', 'REENVIADA', 'RECHAZADA'])
        self.assertEqual(p.historial[1]['comentario'], 'Reducir horario')
        self.assertEqual(p.historial[0]['fin'], '16:00:00')
        self.assertEqual(p.historial[2]['fin'], '15:30:00')
        self.assertFalse(BloqueHorario.objects.exists())

    def test_revalida_equipo_en_cambios_futuros_de_una_recurrencia(self):
        datos = {'consultorio': self.sala.pk, 'fecha': self.fecha.isoformat(), 'inicio': '14:00',
                 'fin': '16:00', 'anio': '2', 'practica': 'ECO_GENERAL', 'frecuencia': 'SEMANAL'}
        self.client.force_login(self.referente)
        self.client.post(reverse('consultorios:residencia_proponer'), datos)
        p = PropuestaBloqueResidencia.objects.get()
        otra_sala = Consultorio.objects.create(nombre='Otra sala QA')
        AsignacionEquipoConsultorio.objects.create(
            consultorio=otra_sala, equipo=self.equipo, es_permanente=True,
            fecha_inicio=self.fecha + timedelta(days=7),
        )
        self.client.force_login(self.jefatura)
        url = reverse('consultorios:residencia_propuesta_resolver', args=[p.pk])
        respuesta = self.client.post(url, {'accion': 'aprobar', 'prioridad': 'DURO'}, follow=True)
        self.assertContains(respuesta, 'No figura un ecógrafo disponible')
        p.refresh_from_db()
        self.assertEqual(p.estado, 'PENDIENTE')
        self.assertFalse(BloqueHorario.objects.exists())

    def test_duplicar_bloque_conserva_prioridad_de_jefatura(self):
        origen = BloqueHorario.objects.create(
            consultorio=self.sala, tipo_titular='R2', prioridad_residencia='DURO',
            dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha,
            hora_inicio=time(14), hora_fin=time(16),
        )
        self.client.force_login(self.jefatura)
        dia_destino = (self.fecha + timedelta(days=1)).weekday()
        datos = {
            'consultorio': self.sala.pk, 'tipo_titular': 'R2', 'dia_semana': dia_destino,
            'hora_inicio': '14:00', 'hora_fin': '16:00', 'fecha_inicio_vigencia': self.fecha.isoformat(),
            'frecuencia': 'SEMANAL', 'tipo_actividad': 'ECO_GENERAL', 'tipo_lista': 'LISTA_POOL',
            'permite_cobertura_residente': 'on', 'prioridad_cobertura': 3, 'estado': 'ACTIVO',
        }
        url = reverse('consultorios:bloque_crear') + f'?copiar_de={origen.pk}'
        respuesta = self.client.post(url, datos)
        self.assertEqual(respuesta.status_code, 302, getattr(respuesta, 'context', None))
        self.assertEqual(BloqueHorario.objects.exclude(pk=origen.pk).get().prioridad_residencia, 'DURO')
