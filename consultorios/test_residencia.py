from datetime import time, timedelta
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
        self.assertEqual(self.client.post(url_approve, {'accion': 'aprobar'}).status_code, 302)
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
        self.assertRedirects(self.client.post(url, {'accion': 'aprobar'}), cola)
        p.refresh_from_db()
        self.assertEqual(p.estado, 'PENDIENTE')
        BloqueHorario.objects.filter(pk=choque.pk).update(hora_inicio=time(16))
        self.assertRedirects(self.client.post(url, {'accion': 'aprobar'}), cola)
        p.refresh_from_db()
        self.assertEqual(p.estado, 'APROBADA')
        self.assertEqual(p.resuelta_por, self.jefatura)
        self.assertEqual(p.bloque_aprobado.tipo_titular, 'R2')
        self.assertIsNone(p.bloque_aprobado.profesional_interno)
        self.assertFalse(FranjaResidencia.objects.exists())
        self.assertFalse(TareaAgendaEGES.objects.filter(profesional_interno__isnull=True, profesional_externo__isnull=True).exists())
        self.client.post(url, {'accion': 'aprobar'})
        self.assertEqual(BloqueHorario.objects.filter(tipo_titular='R2').count(), 1)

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
        self.client.post(reverse('consultorios:residencia_propuesta_resolver', args=[p.pk]), {'accion': 'aprobar'})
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
        self.assertEqual(f.bloque.profesional_interno, self.r2)
        self.assertEqual(BloqueHorario.objects.activos().count(), 1)
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)

    def test_aprobada_se_asigna_directamente_sin_ofrecer_a_todo_el_anio(self):
        self.client.force_login(self.referente)
        crear = reverse('consultorios:residencia_proponer')
        self.client.post(crear, dict(consultorio=self.sala.pk, fecha=self.fecha.isoformat(),
                                    inicio='14:00', fin='16:00', anio=2, practica='ECO_GENERAL'))
        p = PropuestaBloqueResidencia.objects.get()
        self.client.force_login(self.jefatura)
        self.client.post(reverse('consultorios:residencia_propuesta_resolver', args=[p.pk]), {'accion': 'aprobar'})
        self.client.force_login(self.referente)
        activar = reverse('consultorios:residencia_propuesta_activar', args=[p.pk])
        self.assertEqual(self.client.post(activar, {'accion': 'asignar', 'residente': self.r3.pk}).status_code, 404)
        self.assertFalse(FranjaResidencia.objects.exists())
        with self.captureOnCommitCallbacks(execute=True):
            self.assertRedirects(self.client.post(activar, {'accion': 'asignar', 'residente': self.r2.pk}), self.index)
        self.assertEqual(FranjaResidencia.objects.get().estado, 'CONFIRMADA')
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)
        self.assertFalse(any('franja ofrecida' in m.subject for m in mail.outbox))
