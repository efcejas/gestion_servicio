from datetime import time, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from control_guardias.models import AusenciaResidente, RotacionExterna
from control_guardias.services import cancelar_ausencia, reportar_ausencia, resolver_ausencia
from equipos.models import AreaServicio, EquipoImagen

from .models import (
    AccionEGES, AsignacionEquipoConsultorio, AusenciaCobertura, BloqueHorario, Consultorio,
    ExcepcionBloque, TareaAgendaEGES,
)
from .permisos import GRUPO_ADMIN_CONSULTORIOS, GRUPO_REFERENTE_CONSULTORIOS
from .residencia_models import FranjaResidencia, PropuestaBloqueResidencia, PublicacionResidencia
from .residencia_plan import gestionar_ocurrencia


@override_settings(CONSULTORIOS_EMAIL_NOTIFICACIONES=False)
class PlanResidenciaTest(TestCase):
    def setUp(self):
        usuarios = get_user_model()
        self.ref = usuarios.objects.create_user(
            username='plan_ref', rol='medico_residente', anio_residencia='R4', perfil_completo=True,
        )
        self.ref.groups.add(Group.objects.get(name=GRUPO_REFERENTE_CONSULTORIOS))
        self.r1 = usuarios.objects.create_user(
            username='plan_r1', rol='medico_residente', anio_residencia='R1', perfil_completo=True,
        )
        self.r2 = usuarios.objects.create_user(
            username='plan_r2', rol='medico_residente', anio_residencia='R2', perfil_completo=True,
        )
        self.otro_r2 = usuarios.objects.create_user(
            username='plan_otro_r2', rol='medico_residente', anio_residencia='R2', perfil_completo=True,
        )
        self.sala = Consultorio.objects.create(nombre='Sala plan ficticia')
        equipo = EquipoImagen.objects.create(nombre='Equipo plan ficticio', area=AreaServicio.ECOGRAFIA)
        AsignacionEquipoConsultorio.objects.create(
            consultorio=self.sala, equipo=equipo, es_permanente=True, fecha_inicio=timezone.localdate(),
        )
        self.fecha = timezone.localdate() + timedelta(days=4)

    def propuesta(self, anio=None, frecuencia='SEMANAL'):
        fin = self.fecha + timedelta(days=28)
        bloque = BloqueHorario(
            consultorio=self.sala, tipo_titular=f'R{anio}' if anio else 'RESIDENTE',
            dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha, fecha_fin_vigencia=fin,
            hora_inicio=time(10), hora_fin=time(12), tipo_actividad='ECO_GENERAL',
            tipo_lista='LISTA_POOL', permite_cobertura_residente=True, prioridad_residencia='BLANDO',
            frecuencia=frecuencia,
            fecha_referencia_recurrencia=self.fecha if frecuencia == 'QUINCENAL' else None,
        )
        BloqueHorario.objects.bulk_create([bloque])
        return PropuestaBloqueResidencia.objects.create(
            consultorio=self.sala, solicitada_por=self.ref, bloque_aprobado=bloque,
            fecha=self.fecha, fecha_fin=fin, inicio=time(10), fin=time(12), anio=anio,
            frecuencia=frecuencia, practica='ECO_GENERAL', estado='APROBADA',
            historial=[{'accion': 'APROBADA', 'prioridad': 'BLANDO'}],
        )

    def gestionar(self, p, accion, usuario, fecha=None, **datos):
        return gestionar_ocurrencia(
            propuesta_id=p.pk, fecha=fecha or self.fecha, accion=accion, usuario=usuario, **datos,
        )

    def test_semanal_distribuye_y_asigna_sin_modificar_reserva_y_corrige_eges(self):
        p = self.propuesta()
        f = self.gestionar(p, 'distribuir', self.ref, anio=2)
        self.assertFalse(TareaAgendaEGES.objects.exists())
        f = self.gestionar(p, 'tomar', self.r2)
        self.assertEqual(f.residente_nominal, self.r2)
        self.assertEqual(f.tarea_eges.accion, AccionEGES.HABILITAR)
        self.gestionar(p, 'tomar', self.r2)
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)
        self.gestionar(p, 'asignar', self.ref, residente_id=self.otro_r2.pk)
        f.refresh_from_db()
        self.assertEqual(f.tarea_eges.profesional_interno, self.otro_r2)
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)
        f.tarea_eges.marcar_ejecutada(self.ref)
        self.gestionar(p, 'asignar', self.ref, residente_id=self.r2.pk)
        f.refresh_from_db()
        self.assertEqual(f.tarea_eges.accion, AccionEGES.REASIGNAR)
        self.assertEqual(TareaAgendaEGES.objects.count(), 2)
        self.assertEqual([e['accion'] for e in f.historial], ['DISTRIBUIDA', 'ASIGNADA', 'CAMBIADA', 'CAMBIADA'])
        p.bloque_aprobado.refresh_from_db()
        self.assertTrue(p.bloque_aprobado.esta_vigente(self.fecha + timedelta(days=7)))
        self.assertEqual(BloqueHorario.objects.count(), 1)

    def test_permisos_y_anio_aprobado(self):
        p = self.propuesta(anio=2)
        with self.assertRaises(PermissionDenied):
            self.gestionar(p, 'distribuir', self.r2, anio=2)
        with self.assertRaises(ValidationError):
            self.gestionar(p, 'distribuir', self.ref, anio=1)
        with self.assertRaises(PermissionDenied):
            self.gestionar(p, 'tomar', self.r1)
        f = self.gestionar(p, 'tomar', self.r2, residente_id=self.otro_r2.pk)
        self.assertEqual(f.residente_nominal, self.r2)
        with self.assertRaises(ValidationError):
            self.gestionar(p, 'tomar', self.otro_r2)
        with self.assertRaises(ValidationError):
            self.gestionar(p, 'asignar', self.ref, residente_id=self.r1.pk)
        with self.assertRaises(ValidationError):
            self.gestionar(p, 'distribuir', self.ref, anio=1)

    def test_jefatura_y_superusuario_distribuyen_y_asignan_con_actor_real(self):
        usuarios = get_user_model()
        jefe = usuarios.objects.create_user(username='plan_jefe_qa', rol='jefe_servicio', perfil_completo=True)
        superusuario = usuarios.objects.create_superuser(username='plan_super_qa', password=None, perfil_completo=True)
        p = self.propuesta()
        with self.settings(CONSULTORIOS_APROBADOR_RESIDENCIA_ID=jefe.pk):
            for indice, actor in enumerate((jefe, superusuario)):
                fecha = self.fecha + timedelta(days=indice * 7)
                with self.subTest(actor=actor.username):
                    self.client.force_login(actor)
                    tablero = self.client.get(reverse('consultorios:residencia'), {'mes': fecha.strftime('%Y-%m')})
                    self.assertTrue(tablero.context['gestiona_residencia'])
                    self.gestionar(p, 'distribuir', actor, fecha=fecha, anio=2)
                    franja = self.gestionar(p, 'asignar', actor, fecha=fecha, residente_id=self.r2.pk)
                    self.assertEqual([e['usuario_id'] for e in franja.historial], [actor.pk, actor.pk])
                    self.assertEqual(franja.tarea_eges.creado_por_id, actor.pk)

    def test_quincenal_limites_excepcion_y_prioridad(self):
        p = self.propuesta(frecuencia='QUINCENAL')
        for fecha in (self.fecha + timedelta(days=7), self.fecha + timedelta(days=42)):
            with self.assertRaises(ValidationError):
                self.gestionar(p, 'distribuir', self.ref, fecha=fecha, anio=1)
        fecha = self.fecha + timedelta(days=14)
        ExcepcionBloque.objects.create(bloque=p.bloque_aprobado, fecha=fecha, creada_por=self.ref)
        with self.assertRaises(ValidationError):
            self.gestionar(p, 'distribuir', self.ref, fecha=fecha, anio=1)
        BloqueHorario.objects.filter(pk=p.bloque_aprobado_id).update(prioridad_residencia='DURO')
        with self.assertRaises(ValidationError):
            self.gestionar(p, 'distribuir', self.ref, anio=1)
        self.assertFalse(FranjaResidencia.objects.exists())

    def test_unicidad_por_reserva_y_fecha(self):
        p = self.propuesta(anio=2)
        f = self.gestionar(p, 'distribuir', self.ref, anio=2)
        f.pk = None
        with self.assertRaises(IntegrityError), transaction.atomic():
            f.save(force_insert=True)

    def test_otras_fechas_ausencias_y_conflictos_de_residente(self):
        p = self.propuesta(anio=2)
        primera = self.gestionar(p, 'tomar', self.r2)
        siguiente = self.fecha + timedelta(days=7)
        segunda = self.gestionar(p, 'tomar', self.r2, fecha=siguiente)
        self.assertNotEqual(primera.pk, segunda.pk)
        self.assertEqual(TareaAgendaEGES.objects.count(), 2)

        tercera = self.fecha + timedelta(days=14)
        AusenciaResidente.objects.create(
            residente=self.r2, fecha_inicio=tercera, fecha_fin=tercera, motivo='VACACIONES',
        )
        with self.assertRaises(ValidationError):
            self.gestionar(p, 'tomar', self.r2, fecha=tercera)
        self.assertEqual(FranjaResidencia.objects.count(), 2)

        sala = Consultorio.objects.create(nombre='Otra sala ficticia')
        otro = BloqueHorario(
            consultorio=sala, profesional_interno=self.r2, dia_semana=self.fecha.weekday(),
            fecha_inicio_vigencia=self.fecha, fecha_fin_vigencia=self.fecha,
            hora_inicio=time(11), hora_fin=time(13),
        )
        with self.assertRaises(ValidationError):
            otro.full_clean()
        otro.fecha_inicio_vigencia = tercera
        otro.fecha_fin_vigencia = tercera
        otro.full_clean()

    def test_rotacion_no_impide_ni_invalida_asignacion(self):
        p = self.propuesta(anio=2)
        f = self.gestionar(p, 'tomar', self.r2)
        tarea = f.tarea_eges_id
        siguiente = self.fecha + timedelta(days=7)
        RotacionExterna.objects.create(
            residente=self.r2, fecha_inicio=self.fecha, fecha_fin=siguiente,
        )
        f.refresh_from_db()
        self.assertEqual((f.estado, f.residente_nominal_id, f.tarea_eges_id),
                         ('CONFIRMADA', self.r2.pk, tarea))
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)
        otra = self.gestionar(p, 'tomar', self.r2, fecha=siguiente)
        self.assertEqual(otra.residente_nominal_id, self.r2.pk)

    def test_ausencia_posterior_suspende_tarea_y_permite_cobertura_sin_duplicar(self):
        p = self.propuesta(anio=2)
        primera = self.gestionar(p, 'tomar', self.r2)
        segunda = self.gestionar(p, 'tomar', self.r2, fecha=self.fecha + timedelta(days=7))
        tarea = primera.tarea_eges
        ausencia = reportar_ausencia(self.r2, self.fecha, self.fecha, 'LICENCIA')
        primera.refresh_from_db()
        segunda.refresh_from_db()
        tarea.refresh_from_db()
        self.assertEqual((primera.estado, primera.residente_nominal_id), ('SIN_COBERTURA', self.r2.pk))
        self.assertEqual(segunda.estado, 'CONFIRMADA')
        self.assertEqual(tarea.estado, 'SUSPENDIDA')
        self.assertEqual(TareaAgendaEGES.objects.count(), 2)
        self.assertEqual(primera.historial[-1]['usuario_id'], self.r2.pk)
        self.assertEqual(primera.historial[-1]['origen_id'], ausencia.pk)
        self.assertNotIn('LICENCIA', str(primera.historial))
        self.client.force_login(self.ref)
        tablero = self.client.get(reverse('consultorios:residencia'), {'mes': self.fecha.strftime('%Y-%m')})
        self.assertContains(tablero, 'Pendiente de cobertura')
        self.assertContains(tablero, 'Asignar cobertura')
        with self.assertRaises(ValidationError):
            self.gestionar(p, 'asignar', self.ref, residente_id=self.r2.pk)
        with self.assertRaises(PermissionDenied):
            self.gestionar(p, 'asignar', self.otro_r2, residente_id=self.otro_r2.pk)
        ausencia.save()
        self.assertEqual(TareaAgendaEGES.objects.count(), 2)
        self.gestionar(p, 'tomar', self.otro_r2)
        primera.refresh_from_db()
        tarea.refresh_from_db()
        self.assertEqual((primera.estado, primera.residente_nominal_id), ('CONFIRMADA', self.otro_r2.pk))
        self.assertEqual((tarea.estado, tarea.accion), ('PENDIENTE', AccionEGES.HABILITAR))
        self.assertEqual(TareaAgendaEGES.objects.count(), 2)
        p.bloque_aprobado.refresh_from_db()
        self.assertEqual(p.bloque_aprobado.estado, 'ACTIVO')

    def test_ausencia_tras_tarea_ejecutada_y_reasignacion_reutilizan_correccion(self):
        p = self.propuesta(anio=2)
        franja = self.gestionar(p, 'tomar', self.r2)
        franja.tarea_eges.marcar_ejecutada(self.ref)
        ausencia = reportar_ausencia(self.r2, self.fecha, self.fecha, 'LICENCIA')
        franja.refresh_from_db()
        correccion = franja.tarea_eges
        self.assertEqual((correccion.estado, correccion.accion), ('PENDIENTE', AccionEGES.DESHABILITAR))
        ausencia.save()
        self.gestionar(p, 'asignar', self.ref, residente_id=self.otro_r2.pk)
        franja.refresh_from_db()
        correccion.refresh_from_db()
        self.assertEqual(franja.tarea_eges_id, correccion.pk)
        self.assertEqual((correccion.accion, correccion.profesional_interno_id),
                         (AccionEGES.REASIGNAR, self.otro_r2.pk))
        self.assertEqual(TareaAgendaEGES.objects.count(), 2)

    def test_cancelacion_nueva_no_es_ausencia_efectiva(self):
        p = self.propuesta(anio=2)
        ausencia = reportar_ausencia(self.r2, self.fecha, self.fecha, 'OTRO')
        with self.assertRaises(ValidationError):
            self.gestionar(p, 'tomar', self.r2)
        cancelar_ausencia(ausencia, self.r2)
        ausencia.refresh_from_db()
        self.assertTrue(ausencia.cancelada)
        self.assertEqual(self.gestionar(p, 'tomar', self.r2).residente_nominal_id, self.r2.pk)

    def test_cancelar_ausencia_tras_suspension_restaura_franja_y_tarea(self):
        p = self.propuesta(anio=2)
        franja = self.gestionar(p, 'tomar', self.r2)
        tarea_id = franja.tarea_eges_id
        ausencia = reportar_ausencia(self.r2, self.fecha, self.fecha, 'LICENCIA')
        franja.refresh_from_db()
        self.assertEqual((franja.estado, franja.tarea_eges.estado), ('SIN_COBERTURA', 'SUSPENDIDA'))

        cancelar_ausencia(ausencia, self.r2)
        franja.refresh_from_db()
        self.assertEqual(
            (franja.estado, franja.residente_nominal_id, franja.tarea_eges_id),
            ('CONFIRMADA', self.r2.pk, tarea_id),
        )
        self.assertEqual((franja.tarea_eges.estado, franja.tarea_eges.accion), ('PENDIENTE', AccionEGES.HABILITAR))
        self.assertEqual(franja.historial[-1]['accion'], 'AUSENCIA_CANCELADA_RESTAURADA')
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)

    def test_repetir_cancelacion_no_duplica_restauracion(self):
        p = self.propuesta(anio=2)
        franja = self.gestionar(p, 'tomar', self.r2)
        ausencia = reportar_ausencia(self.r2, self.fecha, self.fecha, 'LICENCIA')
        cancelar_ausencia(ausencia, self.r2)
        franja.refresh_from_db()
        historial = list(franja.historial)
        tarea_id = franja.tarea_eges_id

        ausencia.refresh_from_db()
        ausencia.save(update_fields=['cancelada'])
        franja.refresh_from_db()
        self.assertEqual(franja.historial, historial)
        self.assertEqual((franja.estado, franja.tarea_eges_id), ('CONFIRMADA', tarea_id))
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)

    def test_cancelar_ausencia_con_otra_vigente_conserva_suspension(self):
        p = self.propuesta(anio=2)
        franja = self.gestionar(p, 'tomar', self.r2)
        primera = reportar_ausencia(self.r2, self.fecha, self.fecha, 'LICENCIA')
        vigente = reportar_ausencia(self.r2, self.fecha, self.fecha, 'PERSONAL')

        cancelar_ausencia(primera, self.r2)
        franja.refresh_from_db()
        self.assertEqual((franja.estado, franja.tarea_eges.estado), ('SIN_COBERTURA', 'SUSPENDIDA'))
        self.assertFalse(vigente.cancelada)
        self.assertNotIn('AUSENCIA_CANCELADA_RESTAURADA', [
            evento['accion'] for evento in franja.historial
        ])
        cancelar_ausencia(vigente, self.r2)
        franja.refresh_from_db()
        self.assertEqual((franja.estado, franja.tarea_eges.estado), ('CONFIRMADA', 'PENDIENTE'))

    def test_cancelar_ausencia_con_cobertura_posterior_conserva_cobertura(self):
        p = self.propuesta(anio=2)
        franja = self.gestionar(p, 'tomar', self.r2)
        ausencia = reportar_ausencia(self.r2, self.fecha, self.fecha, 'LICENCIA')
        self.gestionar(p, 'asignar', self.ref, residente_id=self.otro_r2.pk)
        franja.refresh_from_db()
        tarea_id = franja.tarea_eges_id

        cancelar_ausencia(ausencia, self.r2)
        franja.refresh_from_db()
        self.assertEqual(
            (franja.estado, franja.residente_nominal_id, franja.tarea_eges_id),
            ('CONFIRMADA', self.otro_r2.pk, tarea_id),
        )
        self.assertEqual(franja.historial[-1]['accion'], 'CAMBIADA')
        self.assertIn('Ausencia cancelada: no se pudo restaurar automáticamente', franja.tarea_eges.notas)

    def test_cancelar_ausencia_con_tarea_eges_gestionada_exige_revision(self):
        p = self.propuesta(anio=2)
        franja = self.gestionar(p, 'tomar', self.r2)
        franja.tarea_eges.marcar_ejecutada(self.ref)
        ausencia = reportar_ausencia(self.r2, self.fecha, self.fecha, 'LICENCIA')
        franja.refresh_from_db()
        tarea_deshabilitar = franja.tarea_eges
        tarea_deshabilitar.marcar_ejecutada(self.ref)

        cancelar_ausencia(ausencia, self.r2)
        franja.refresh_from_db()
        tarea_deshabilitar.refresh_from_db()
        self.assertEqual(franja.estado, 'SIN_COBERTURA')
        self.assertEqual(franja.tarea_eges_id, tarea_deshabilitar.pk)
        self.assertEqual(tarea_deshabilitar.estado, 'EJECUTADO')
        self.assertIn('Ausencia cancelada: no se pudo restaurar automáticamente', tarea_deshabilitar.notas)
        self.assertEqual(TareaAgendaEGES.objects.count(), 2)

    def test_cancelar_ausencia_de_consultorios_restaura_franja(self):
        p = self.propuesta(anio=2)
        franja = self.gestionar(p, 'tomar', self.r2)
        tarea_id = franja.tarea_eges_id
        otra_sala = Consultorio.objects.create(nombre='Sala cancelación sincronizada')
        bloque = BloqueHorario(
            consultorio=otra_sala, profesional_interno=self.r2,
            dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha,
            fecha_fin_vigencia=self.fecha, hora_inicio=time(7), hora_fin=time(8),
        )
        BloqueHorario.objects.bulk_create([bloque])
        ausencia = AusenciaCobertura.objects.create(
            bloque=bloque, fecha_ausencia=self.fecha,
            profesional_ausente_interno=self.r2, reportado_por=self.ref,
        )
        franja.refresh_from_db()
        self.assertEqual(franja.estado, 'SIN_COBERTURA')

        ausencia._actor_ausencia = self.ref
        ausencia.estado = 'CANCELADA'
        ausencia.save(update_fields=['estado'])
        franja.refresh_from_db()
        self.assertEqual(
            (franja.estado, franja.residente_nominal_id, franja.tarea_eges_id),
            ('CONFIRMADA', self.r2.pk, tarea_id),
        )
        self.assertEqual(franja.tarea_eges.estado, 'PENDIENTE')
        self.assertEqual(franja.historial[-1]['accion'], 'AUSENCIA_CANCELADA_RESTAURADA')

    def test_ausencia_de_consultorios_afecta_la_ocurrencia_y_no_la_reserva(self):
        p = self.propuesta(anio=2)
        franja = self.gestionar(p, 'tomar', self.r2)
        otra_sala = Consultorio.objects.create(nombre='Sala ausencia ficticia')
        bloque = BloqueHorario(
            consultorio=otra_sala, profesional_interno=self.r2,
            dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha,
            fecha_fin_vigencia=self.fecha, hora_inicio=time(7), hora_fin=time(8),
        )
        BloqueHorario.objects.bulk_create([bloque])
        ausencia = AusenciaCobertura.objects.create(
            bloque=bloque, fecha_ausencia=self.fecha, profesional_ausente_interno=self.r2,
            reportado_por=self.ref,
        )
        franja.refresh_from_db()
        self.assertEqual((franja.estado, franja.residente_nominal_id), ('SIN_COBERTURA', self.r2.pk))
        self.assertEqual(franja.historial[-1]['origen_id'], ausencia.pk)
        self.assertEqual(franja.historial[-1]['usuario_id'], self.ref.pk)
        self.assertEqual(franja.tarea_eges.estado, 'SUSPENDIDA')
        self.assertEqual(TareaAgendaEGES.objects.count(), 2)

    def test_ausencia_cancelada_de_consultorios_no_genera_tareas_ni_afecta_plan(self):
        p = self.propuesta(anio=2)
        franja = self.gestionar(p, 'tomar', self.r2)
        otra_sala = Consultorio.objects.create(nombre='Sala ausencia cancelada')
        bloque = BloqueHorario(
            consultorio=otra_sala, profesional_interno=self.r2,
            dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha,
            fecha_fin_vigencia=self.fecha, hora_inicio=time(7), hora_fin=time(8),
        )
        BloqueHorario.objects.bulk_create([bloque])
        ausencia = AusenciaCobertura.objects.create(
            bloque=bloque, fecha_ausencia=self.fecha, profesional_ausente_interno=self.r2,
            estado='CANCELADA', reportado_por=self.ref,
        )
        franja.refresh_from_db()
        self.assertEqual(franja.estado, 'CONFIRMADA')
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)
        ausencia.estado = 'REPORTADA'
        ausencia.save(update_fields=['estado'])
        franja.refresh_from_db()
        self.assertEqual(franja.estado, 'SIN_COBERTURA')
        self.assertEqual(franja.tarea_eges.estado, 'SUSPENDIDA')
        self.assertIsNone(franja.historial[-1]['usuario_id'])
        self.assertEqual(TareaAgendaEGES.objects.count(), 2)
        ausencia.estado = 'CANCELADA'
        ausencia.save(update_fields=['estado'])
        ausencia.estado = 'REPORTADA'
        ausencia.save(update_fields=['estado'])
        self.assertEqual(TareaAgendaEGES.objects.count(), 2)

    def test_ausencia_resuelta_sigue_efectiva_si_no_fue_cancelada(self):
        p = self.propuesta(anio=2)
        franja = self.gestionar(p, 'tomar', self.r2)
        ausencia = reportar_ausencia(self.r2, self.fecha, self.fecha, 'LICENCIA')
        jefe = get_user_model().objects.create_superuser(
            username='jefe_ausencia_resuelta', password=None, perfil_completo=True,
        )
        resolver_ausencia(ausencia, jefe)
        ausencia.refresh_from_db()
        franja.refresh_from_db()
        self.assertEqual(ausencia.estado, 'RESUELTA')
        self.assertFalse(ausencia.cancelada)
        self.assertEqual(franja.estado, 'SIN_COBERTURA')
        with self.assertRaises(ValidationError):
            self.gestionar(p, 'tomar', self.r2)

    def test_ampliar_licencia_reconcilia_nuevas_fechas_sin_restaurar_anteriores(self):
        p = self.propuesta(anio=2)
        primera = self.gestionar(p, 'tomar', self.r2)
        siguiente = self.fecha + timedelta(days=7)
        segunda = self.gestionar(p, 'tomar', self.r2, fecha=siguiente)
        ausencia = reportar_ausencia(self.r2, self.fecha, self.fecha, 'LICENCIA')
        ausencia.fecha_fin = siguiente
        ausencia.save(update_fields=['fecha_fin'])
        primera.refresh_from_db()
        segunda.refresh_from_db()
        self.assertEqual((primera.estado, segunda.estado), ('SIN_COBERTURA', 'SIN_COBERTURA'))
        self.assertEqual(TareaAgendaEGES.objects.count(), 2)
        self.assertEqual(len([e for e in primera.historial if e['accion'] == 'AUSENCIA_PENDIENTE_COBERTURA']), 1)

    def test_tarea_suspendida_es_visible_y_no_se_puede_confirmar(self):
        p = self.propuesta(anio=2)
        franja = self.gestionar(p, 'tomar', self.r2)
        reportar_ausencia(self.r2, self.fecha, self.fecha, 'OTRO')
        admin = get_user_model().objects.create_user(
            username='plan_admin_suspendida', rol='administrativo', perfil_completo=True,
        )
        admin.groups.add(Group.objects.get(name=GRUPO_ADMIN_CONSULTORIOS))
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse('consultorios:bandeja_eges')), 'Tareas suspendidas por ausencia')
        self.client.post(reverse('consultorios:tarea_eges_ejecutada', args=[franja.tarea_eges_id]), {
            'accion_vista': AccionEGES.HABILITAR, 'profesional_visto': self.r2.pk,
        })
        franja.tarea_eges.refresh_from_db()
        self.assertEqual(franja.tarea_eges.estado, 'SUSPENDIDA')

    def test_admin_django_no_puede_reactivar_tarea_suspendida(self):
        p = self.propuesta(anio=2)
        franja = self.gestionar(p, 'tomar', self.r2)
        reportar_ausencia(self.r2, self.fecha, self.fecha, 'OTRO')
        superusuario = get_user_model().objects.create_superuser(
            username='plan_super_tarea', password=None, perfil_completo=True,
        )
        self.client.force_login(superusuario)
        url = reverse('admin:consultorios_tareaagendaeges_change', args=[franja.tarea_eges_id])
        respuesta = self.client.post(url, {'estado': 'EJECUTADO', '_save': 'Guardar'})
        self.assertEqual(respuesta.status_code, 302)
        franja.tarea_eges.refresh_from_db()
        self.assertEqual(franja.tarea_eges.estado, 'SUSPENDIDA')

    def test_tarea_no_acepta_confirmacion_del_nombre_anterior(self):
        p = self.propuesta(anio=2)
        f = self.gestionar(p, 'tomar', self.r2)
        tarea = f.tarea_eges
        self.gestionar(p, 'asignar', self.ref, residente_id=self.otro_r2.pk)
        admin = get_user_model().objects.create_user(
            username='plan_admin', rol='administrativo', perfil_completo=True,
        )
        admin.groups.add(Group.objects.get(name=GRUPO_ADMIN_CONSULTORIOS))
        self.client.force_login(admin)
        url = reverse('consultorios:tarea_eges_ejecutada', args=[tarea.pk])
        self.client.post(url, {'accion_vista': tarea.accion, 'profesional_visto': self.r2.pk})
        tarea.refresh_from_db()
        self.assertEqual(tarea.estado, 'PENDIENTE')
        self.client.post(url, {'accion_vista': tarea.accion, 'profesional_visto': self.otro_r2.pk})
        tarea.refresh_from_db()
        self.assertEqual(tarea.estado, 'EJECUTADO')

    def test_enlaces_de_tarea_apuntan_a_la_ocurrencia_exacta(self):
        p = self.propuesta(anio=2)
        fecha = self.fecha + timedelta(days=7)
        f = self.gestionar(p, 'tomar', self.r2, fecha=fecha)
        admin = get_user_model().objects.create_user(
            username='plan_admin_enlace', rol='administrativo', perfil_completo=True,
        )
        admin.groups.add(Group.objects.get(name=GRUPO_ADMIN_CONSULTORIOS))
        self.client.force_login(admin)
        enlace = (
            f"?fecha={fecha.isoformat()}&amp;consultorio={self.sala.pk}"
            f"&amp;focus_bloque={p.bloque_aprobado_id}#bloque-{p.bloque_aprobado_id}"
        )
        self.assertContains(self.client.get(reverse('consultorios:bandeja_eges')), enlace)
        f.tarea_eges.marcar_ejecutada(admin)
        self.assertContains(self.client.get(reverse('consultorios:historial_eges')), enlace)
        self.gestionar(p, 'asignar', self.ref, fecha=fecha, residente_id=self.otro_r2.pk)
        historial = self.client.get(reverse('consultorios:historial_eges'))
        self.assertContains(historial, 'Ver semana en grilla')

    def test_tablero_permisos_y_grilla_muestran_solo_fecha_nominal(self):
        from .services import eventos_agenda_consultorio

        p = self.propuesta()
        tablero = reverse('consultorios:residencia')
        accion = reverse('consultorios:residencia_plan_accion', args=[p.pk])
        datos = {'fecha': self.fecha.isoformat(), 'accion': 'distribuir', 'anio': '2'}
        self.client.force_login(self.r2)
        self.assertNotContains(self.client.get(tablero, {'mes': self.fecha.strftime('%Y-%m')}), 'Distribuir al año')
        self.assertEqual(self.client.post(accion, datos).status_code, 403)
        self.client.force_login(self.ref)
        self.assertContains(self.client.get(tablero, {'mes': self.fecha.strftime('%Y-%m')}), 'Distribuir al año')
        self.client.post(accion, datos)
        self.client.force_login(self.r1)
        self.assertEqual(self.client.post(accion, {**datos, 'accion': 'tomar'}).status_code, 403)
        self.client.force_login(self.r2)
        self.assertContains(self.client.get(tablero, {'mes': self.fecha.strftime('%Y-%m')}), 'Tomar esta fecha')
        self.client.post(accion, {**datos, 'accion': 'tomar', 'residente': self.otro_r2.pk})
        f = FranjaResidencia.objects.get()
        self.assertEqual(f.residente_nominal_id, self.r2.pk)
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)

        self.client.force_login(self.ref)
        self.assertContains(self.client.get(tablero, {'mes': self.fecha.strftime('%Y-%m')}), 'plan_r2')
        with patch('consultorios.views.feriados_en_periodo', return_value=([], [])):
            grilla = self.client.get(reverse('consultorios:grilla_semanal'), {'fecha': self.fecha.isoformat()})
            otra = self.client.get(reverse('consultorios:grilla_semanal'), {
                'fecha': (self.fecha + timedelta(days=7)).isoformat(),
            })
        primera_semana = grilla.context['grilla'][0]['dias'][self.fecha.weekday()]['bloques'][0]
        otra_semana = otra.context['grilla'][0]['dias'][self.fecha.weekday()]['bloques'][0]
        self.assertEqual(primera_semana.ficha_grilla['nombre'], 'Residente R2: plan_r2')
        self.assertNotIn('plan_r2', otra_semana.ficha_grilla['nombre'])
        eventos = eventos_agenda_consultorio(self.sala, self.fecha, self.fecha + timedelta(days=7))
        self.assertEqual(len(eventos), 2)
        self.assertIn('plan_r2', eventos[0]['title'])
        self.assertNotIn('plan_r2', eventos[1]['title'])
        filtrados = eventos_agenda_consultorio(
            self.sala, self.fecha, self.fecha + timedelta(days=7), f'usuario:{self.r2.pk}',
        )
        self.assertEqual(len(filtrados), 1)
        self.assertEqual(filtrados[0]['start'][:10], self.fecha.isoformat())

    def test_oferta_anterior_de_fecha_unica_se_adapta_sin_finalizar_reserva(self):
        p = self.propuesta(anio=2)
        BloqueHorario.objects.filter(pk=p.bloque_aprobado_id).update(fecha_fin_vigencia=self.fecha)
        PropuestaBloqueResidencia.objects.filter(pk=p.pk).update(fecha_fin=None, frecuencia='UNICA')
        tanda = PublicacionResidencia.objects.create(titulo='Oferta anterior', plazo=self.fecha, publicada_por=self.ref)
        f = FranjaResidencia.objects.create(
            publicacion=tanda, consultorio=self.sala, fecha=self.fecha, inicio=time(10), fin=time(12),
            practica='ECO_GENERAL', anio=2, estado='RESERVADA', reserva_aprobada_id=p.bloque_aprobado_id,
        )
        self.client.force_login(self.r2)
        self.client.post(reverse('consultorios:residencia_resolver', args=[f.pk]), {'accion': 'tomar'})
        f.refresh_from_db()
        f.reserva_aprobada.refresh_from_db()
        self.assertEqual((f.estado, f.residente_nominal_id, f.propuesta_aprobada_id), ('CONFIRMADA', self.r2.pk, p.pk))
        self.assertEqual(f.reserva_aprobada.estado, 'ACTIVO')
        self.assertIsNone(f.bloque_id)
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)

    def test_no_se_puede_modificar_la_reserva_con_ocurrencias_planificadas(self):
        p = self.propuesta()
        self.gestionar(p, 'distribuir', self.ref, anio=2)
        bloque = p.bloque_aprobado
        bloque.hora_inicio = time(9)
        with self.assertRaises(ValidationError):
            bloque.full_clean()

    def test_cada_anio_puede_tomar_una_fecha_aprobada_para_su_cohorte(self):
        usuarios = get_user_model()
        r3 = usuarios.objects.create_user(
            username='plan_r3', rol='medico_residente', anio_residencia='R3', perfil_completo=True,
        )
        for numero, residente in enumerate((self.r1, self.r2, r3, self.ref), 1):
            fecha = self.fecha + timedelta(days=7 * numero)
            bloque = BloqueHorario(
                consultorio=self.sala, tipo_titular=f'R{numero}', dia_semana=fecha.weekday(),
                fecha_inicio_vigencia=fecha, fecha_fin_vigencia=fecha, hora_inicio=time(10), hora_fin=time(12),
                tipo_actividad='ECO_GENERAL', tipo_lista='LISTA_POOL',
                permite_cobertura_residente=True, prioridad_residencia='DURO',
            )
            BloqueHorario.objects.bulk_create([bloque])
            p = PropuestaBloqueResidencia.objects.create(
                consultorio=self.sala, solicitada_por=self.ref, bloque_aprobado=bloque,
                fecha=fecha, inicio=time(10), fin=time(12), anio=numero, practica='ECO_GENERAL',
                estado='APROBADA', historial=[{'accion': 'APROBADA', 'prioridad': 'DURO'}],
            )
            f = self.gestionar(p, 'tomar', residente, fecha=fecha)
            self.assertEqual((f.anio, f.residente_nominal_id, f.prioridad_aprobada),
                             (numero, residente.pk, 'DURO'))
        self.assertEqual(TareaAgendaEGES.objects.count(), 4)

    def test_no_asigna_el_mismo_residente_en_dos_salas_en_la_misma_fecha(self):
        p = self.propuesta(anio=2)
        self.gestionar(p, 'tomar', self.r2)
        otra_sala = Consultorio.objects.create(nombre='Otra sala del plan')
        equipo = EquipoImagen.objects.create(nombre='Otro equipo ficticio', area=AreaServicio.ECOGRAFIA)
        AsignacionEquipoConsultorio.objects.create(
            consultorio=otra_sala, equipo=equipo, es_permanente=True, fecha_inicio=timezone.localdate(),
        )
        bloque = BloqueHorario(
            consultorio=otra_sala, tipo_titular='R2', dia_semana=self.fecha.weekday(),
            fecha_inicio_vigencia=self.fecha, fecha_fin_vigencia=self.fecha,
            hora_inicio=time(11), hora_fin=time(13), tipo_actividad='ECO_GENERAL',
            tipo_lista='LISTA_POOL', permite_cobertura_residente=True, prioridad_residencia='DURO',
        )
        BloqueHorario.objects.bulk_create([bloque])
        otra = PropuestaBloqueResidencia.objects.create(
            consultorio=otra_sala, solicitada_por=self.ref, bloque_aprobado=bloque,
            fecha=self.fecha, inicio=time(11), fin=time(13), anio=2, practica='ECO_GENERAL',
            estado='APROBADA', historial=[{'accion': 'APROBADA', 'prioridad': 'DURO'}],
        )
        with self.assertRaises(ValidationError):
            self.gestionar(otra, 'tomar', self.r2)
        self.assertEqual(FranjaResidencia.objects.count(), 1)
        self.assertEqual(TareaAgendaEGES.objects.count(), 1)
