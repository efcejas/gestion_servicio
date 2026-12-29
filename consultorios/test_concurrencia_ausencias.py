import threading
import time as reloj
from concurrent.futures import ThreadPoolExecutor
from datetime import time, timedelta
from unittest import skipUnless
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.db import close_old_connections, connection
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from control_guardias.services import reportar_ausencia
from equipos.models import AreaServicio, EquipoImagen

from . import ausencias_sync, residencia_plan
from .models import AsignacionEquipoConsultorio, AusenciaCobertura, BloqueHorario, Consultorio
from .permisos import GRUPO_REFERENTE_CONSULTORIOS
from .residencia_models import FranjaResidencia, PropuestaBloqueResidencia


@skipUnless(connection.vendor == 'postgresql', 'Requiere PostgreSQL descartable.')
@override_settings(CONSULTORIOS_EMAIL_NOTIFICACIONES=False)
class ConcurrenciaAusenciasTest(TransactionTestCase):
    def setUp(self):
        usuarios = get_user_model()
        self.ref = usuarios.objects.create_user(
            username='ref_concurrencia', rol='medico_residente', anio_residencia='R4', perfil_completo=True,
        )
        self.ref.groups.add(Group.objects.get_or_create(name=GRUPO_REFERENTE_CONSULTORIOS)[0])
        self.r2 = usuarios.objects.create_user(
            username='r2_concurrencia', rol='medico_residente', anio_residencia='R2', perfil_completo=True,
        )
        self.fecha = timezone.localdate() + timedelta(days=4)
        sala = Consultorio.objects.create(nombre='Sala de concurrencia')
        equipo = EquipoImagen.objects.create(nombre='Equipo de concurrencia', area=AreaServicio.ECOGRAFIA)
        AsignacionEquipoConsultorio.objects.create(
            consultorio=sala, equipo=equipo, es_permanente=True, fecha_inicio=timezone.localdate(),
        )
        bloque = BloqueHorario(
            consultorio=sala, tipo_titular='R2', dia_semana=self.fecha.weekday(),
            fecha_inicio_vigencia=self.fecha, fecha_fin_vigencia=self.fecha,
            hora_inicio=time(10), hora_fin=time(12), tipo_actividad='ECO_GENERAL',
            tipo_lista='LISTA_POOL', permite_cobertura_residente=True, prioridad_residencia='BLANDO',
        )
        BloqueHorario.objects.bulk_create([bloque])
        self.propuesta = PropuestaBloqueResidencia.objects.create(
            consultorio=sala, solicitada_por=self.ref, bloque_aprobado=bloque,
            fecha=self.fecha, inicio=time(10), fin=time(12), anio=2,
            frecuencia='UNICA', practica='ECO_GENERAL', estado='APROBADA',
            historial=[{'accion': 'APROBADA', 'prioridad': 'BLANDO'}],
        )
        otra_sala = Consultorio.objects.create(nombre='Sala ausencia concurrencia')
        self.otro_bloque = BloqueHorario(
            consultorio=otra_sala, profesional_interno=self.r2,
            dia_semana=self.fecha.weekday(), fecha_inicio_vigencia=self.fecha,
            fecha_fin_vigencia=self.fecha, hora_inicio=time(7), hora_fin=time(8),
        )
        BloqueHorario.objects.bulk_create([self.otro_bloque])

    def tomar(self):
        return residencia_plan.gestionar_ocurrencia(
            propuesta_id=self.propuesta.pk, fecha=self.fecha, accion='tomar', usuario=self.r2,
        )

    def reportar(self, origen):
        if origen == 'guardias':
            return reportar_ausencia(self.r2, self.fecha, self.fecha, 'LICENCIA')
        return AusenciaCobertura.objects.create(
            bloque=self.otro_bloque, fecha_ausencia=self.fecha,
            profesional_ausente_interno=self.r2, reportado_por=self.ref,
        )

    @staticmethod
    def ejecutar(funcion, iniciada, pids):
        close_old_connections()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '8s'")
                cursor.execute("SET statement_timeout = '15s'")
                cursor.execute('SELECT pg_backend_pid()')
                pids.append(cursor.fetchone()[0])
            iniciada.set()
            return funcion()
        finally:
            close_old_connections()

    def esperar_lock(self, pid):
        limite = reloj.monotonic() + 5
        while reloj.monotonic() < limite:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_blocking_pids(%s)', [pid])
                if cursor.fetchone()[0]:
                    return
            reloj.sleep(.03)
        self.fail('La segunda operación no esperó el lock compartido.')

    def comprobar_asignacion_primero(self, origen):
        validada, continuar, iniciada_a, iniciada_b = (threading.Event() for _ in range(4))
        pids_a, pids_b = [], []
        original = residencia_plan.residente_disponible_para_reutilizacion

        def demorar(*args, **kwargs):
            disponible = original(*args, **kwargs)
            validada.set()
            if not continuar.wait(6):
                raise TimeoutError('No se liberó la asignación de prueba.')
            return disponible

        with patch.object(residencia_plan, 'residente_disponible_para_reutilizacion', demorar):
            with ThreadPoolExecutor(max_workers=2) as pool:
                asignacion = pool.submit(self.ejecutar, self.tomar, iniciada_a, pids_a)
                self.assertTrue(validada.wait(6))
                ausencia = pool.submit(self.ejecutar, lambda: self.reportar(origen), iniciada_b, pids_b)
                self.assertTrue(iniciada_b.wait(6))
                try:
                    self.esperar_lock(pids_b[0])
                finally:
                    continuar.set()
                franja = asignacion.result(timeout=15)
                ausencia.result(timeout=15)
        franja.refresh_from_db()
        self.assertEqual((franja.estado, franja.residente_nominal_id), ('SIN_COBERTURA', self.r2.pk))
        self.assertEqual(franja.tarea_eges.estado, 'SUSPENDIDA')

    def comprobar_ausencia_primero(self, origen):
        guardada, continuar, iniciada_a, iniciada_b = (threading.Event() for _ in range(4))
        pids_a, pids_b = [], []
        original = ausencias_sync.reconciliar_ausencia

        def demorar(*args, **kwargs):
            guardada.set()
            if not continuar.wait(6):
                raise TimeoutError('No se liberó la ausencia de prueba.')
            return original(*args, **kwargs)

        with patch.object(ausencias_sync, 'reconciliar_ausencia', demorar):
            with ThreadPoolExecutor(max_workers=2) as pool:
                ausencia = pool.submit(self.ejecutar, lambda: self.reportar(origen), iniciada_a, pids_a)
                self.assertTrue(guardada.wait(6))
                asignacion = pool.submit(self.ejecutar, self.tomar, iniciada_b, pids_b)
                self.assertTrue(iniciada_b.wait(6))
                try:
                    self.esperar_lock(pids_b[0])
                finally:
                    continuar.set()
                ausencia.result(timeout=15)
                with self.assertRaises(ValidationError):
                    asignacion.result(timeout=15)
        self.assertFalse(FranjaResidencia.objects.filter(propuesta_aprobada=self.propuesta).exists())

    def test_guardias_asignacion_primero(self):
        self.comprobar_asignacion_primero('guardias')

    def test_guardias_ausencia_primero(self):
        self.comprobar_ausencia_primero('guardias')

    def test_consultorios_asignacion_primero(self):
        self.comprobar_asignacion_primero('consultorios')

    def test_consultorios_ausencia_primero(self):
        self.comprobar_ausencia_primero('consultorios')
