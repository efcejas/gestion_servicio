"""
Tests para la app consultorios.
"""

from django.test import TestCase
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.utils import timezone
from datetime import datetime, time, date, timedelta

from .models import (
    Consultorio,
    ProfesionalExterno,
    AsignacionEquipoConsultorio,
    AusenciaCobertura,
    BloqueHorario,
    CategoriaProfesionalExterno,
    EstadoAusenciaCobertura,
    EstadoBloque,
    EstadoSolicitudExtra,
    DiaSemana,
    MotivoAusencia,
    SolicitudAgendaExtra,
    TipoLista,
)
from .utils import ConflictDetector
from .forms import ConsultorioForm
from .services import obtener_disponibilidad_en_vivo
from equipos.models import EquipoImagen, AreaServicio

User = get_user_model()


class ConsultorioModelTest(TestCase):
    """Tests para el modelo Consultorio"""
    
    def setUp(self):
        self.consultorio = Consultorio.objects.create(
            nombre="Eco 1",
            ubicacion="Piso 2",
            capacidad_pacientes_hora=4
        )
    
    def test_creacion_consultorio(self):
        """Test de creación básica de consultorio"""
        self.assertEqual(self.consultorio.nombre, "Eco 1")
        self.assertTrue(self.consultorio.esta_activo)
    
    def test_str_consultorio(self):
        """Test del método __str__"""
        self.assertIn("Eco 1", str(self.consultorio))

    def test_form_consultorio_no_expone_capacidad_de_pacientes(self):
        form = ConsultorioForm()
        self.assertNotIn('capacidad_pacientes_hora', form.fields)


class FormulariosConsultoriosAccesiblesTest(TestCase):
    def setUp(self):
        from django.urls import reverse
        self.reverse = reverse
        self.client.force_login(User.objects.create_superuser(
            username='jefe_formularios', password='prueba', perfil_completo=True,
        ))

    def test_consultorio_etiquetas_y_error_conservan_datos(self):
        url = self.reverse('consultorios:consultorio_nuevo')
        respuesta = self.client.post(url, {'nombre': '', 'ubicacion': 'Piso ficticio'})
        self.assertFormError(respuesta.context['form'], 'nombre', 'Este campo es obligatorio.')
        self.assertContains(respuesta, '<label for="id_nombre"')
        self.assertContains(respuesta, '<label for="id_ubicacion"')
        self.assertContains(respuesta, '<label for="id_observaciones"')
        self.assertContains(respuesta, 'value="Piso ficticio"')
        self.assertContains(respuesta, 'name="csrfmiddlewaretoken"')

    def test_profesional_etiquetas_y_error_conservan_datos(self):
        url = self.reverse('consultorios:profesional_nuevo')
        respuesta = self.client.post(url, {'nombre': 'Ejemplo', 'apellido': '', 'matricula': 'QA-1'})
        self.assertFormError(respuesta.context['form'], 'apellido', 'Este campo es obligatorio.')
        for campo in ('nombre', 'apellido', 'matricula', 'especialidad', 'categoria', 'telefono', 'email'):
            self.assertContains(respuesta, f'<label for="id_{campo}"')
        self.assertContains(respuesta, 'value="Ejemplo"')
        self.assertContains(respuesta, 'name="csrfmiddlewaretoken"')

    def test_solicitud_extra_etiquetas_y_error_conservan_datos(self):
        url = self.reverse('consultorios:solicitud_extra_nueva')
        respuesta = self.client.post(url, {'motivo': 'Solicitud ficticia'})
        self.assertFormError(respuesta.context['form'], 'consultorio', 'Este campo es obligatorio.')
        for campo in ('consultorio', 'fecha_solicitada', 'tipo_actividad', 'hora_inicio', 'hora_fin',
                      'profesional_interno', 'profesional_externo', 'motivo'):
            self.assertContains(respuesta, f'<label for="id_{campo}"')
        self.assertContains(respuesta, 'Solicitud ficticia')
        self.assertContains(respuesta, 'name="csrfmiddlewaretoken"')

    def test_migracion_fecha_visible_y_conservada_al_corregir_error(self):
        sala = Consultorio.objects.create(nombre='Sala ficticia')
        profesional = User.objects.create_user(username='profesional_migracion_ficticio')
        hoy = timezone.now().date()
        bloque = BloqueHorario.objects.create(
            consultorio=sala, profesional_interno=profesional,
            dia_semana=hoy.weekday(), hora_inicio=time(9), hora_fin=time(10),
        )
        url = self.reverse('consultorios:migrar_agenda', args=[bloque.pk])
        respuesta = self.client.get(url)
        self.assertContains(respuesta, f'value="{hoy.isoformat()}"')

        fecha = hoy + timedelta(days=2)
        respuesta = self.client.post(url, {
            'consultorio_destino': sala.pk, 'fecha_destino': fecha.isoformat(),
            'hora_inicio_destino': '10:00', 'hora_fin_destino': '09:00',
            'accion': 'evaluar',
        })
        self.assertFormError(
            respuesta.context['form'], 'hora_fin_destino',
            'La hora de fin debe ser posterior a la hora de inicio.',
        )
        self.assertContains(respuesta, f'value="{fecha.isoformat()}"')


class ProfesionalExternoModelTest(TestCase):
    """Tests para el modelo ProfesionalExterno"""
    
    def setUp(self):
        self.profesional = ProfesionalExterno.objects.create(
            nombre="Juan",
            apellido="Pérez",
            matricula="12345",
            especialidad="Ecografía"
        )
    
    def test_creacion_profesional_externo(self):
        """Test de creación de profesional externo"""
        self.assertEqual(self.profesional.nombre_completo(), "Juan Pérez")
        self.assertTrue(self.profesional.esta_activo)
    
    def test_matricula_unica(self):
        """Test que la matrícula sea única"""
        with self.assertRaises(Exception):
            ProfesionalExterno.objects.create(
                nombre="María",
                apellido="González",
                matricula="12345"  # Duplicada
            )


class BloqueHorarioModelTest(TestCase):
    """Tests para el modelo BloqueHorario"""
    
    def setUp(self):
        # Crear consultorio
        self.consultorio = Consultorio.objects.create(
            nombre="Eco 1",
            ubicacion="Piso 2"
        )
        
        # Crear profesional interno
        self.user = User.objects.create_user(
            username='medico1',
            password='test123',
            first_name='Carlos',
            last_name='Rodríguez'
        )
        
        # Crear profesional externo
        self.profesional_externo = ProfesionalExterno.objects.create(
            nombre="Ana",
            apellido="Martínez",
            matricula="67890"
        )
    
    def test_bloque_con_profesional_interno(self):
        """Test de bloque horario con profesional interno"""
        bloque = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_interno=self.user,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(9, 0),
            hora_fin=time(12, 0)
        )
        
        self.assertIn("Carlos Rodríguez", bloque.nombre_profesional())
        self.assertEqual(bloque.duracion_horas(), 3.0)
    
    def test_bloque_con_profesional_externo(self):
        """Test de bloque horario con profesional externo"""
        bloque = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_externo=self.profesional_externo,
            dia_semana=DiaSemana.MARTES,
            hora_inicio=time(14, 0),
            hora_fin=time(18, 0)
        )
        
        self.assertIn("Ana Martínez", bloque.nombre_profesional())
        self.assertEqual(bloque.duracion_horas(), 4.0)
    
    def test_validacion_sin_profesional(self):
        """Test que falla si no hay profesional asignado"""
        bloque = BloqueHorario(
            consultorio=self.consultorio,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(9, 0),
            hora_fin=time(12, 0)
        )
        
        with self.assertRaises(ValidationError):
            bloque.full_clean()
    
    def test_validacion_ambos_profesionales(self):
        """Test que falla si se asignan ambos tipos de profesional"""
        bloque = BloqueHorario(
            consultorio=self.consultorio,
            profesional_interno=self.user,
            profesional_externo=self.profesional_externo,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(9, 0),
            hora_fin=time(12, 0)
        )
        
        with self.assertRaises(ValidationError):
            bloque.full_clean()
    
    def test_validacion_horario_invalido(self):
        """Test que falla si hora_inicio >= hora_fin"""
        bloque = BloqueHorario(
            consultorio=self.consultorio,
            profesional_interno=self.user,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(12, 0),
            hora_fin=time(9, 0)  # Hora fin antes que inicio
        )
        
        with self.assertRaises(ValidationError):
            bloque.full_clean()
    
    def test_vigencia_bloque(self):
        """Test de verificación de vigencia"""
        # Bloque vigente
        bloque_vigente = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_interno=self.user,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(9, 0),
            hora_fin=time(12, 0),
            fecha_inicio_vigencia=date.today() - timedelta(days=10),
            estado=EstadoBloque.ACTIVO
        )
        
        self.assertTrue(bloque_vigente.esta_vigente())
        
        # Bloque no vigente (finalizado)
        bloque_finalizado = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_externo=self.profesional_externo,
            dia_semana=DiaSemana.MARTES,
            hora_inicio=time(14, 0),
            hora_fin=time(18, 0),
            estado=EstadoBloque.FINALIZADO
        )
        
        self.assertFalse(bloque_finalizado.esta_vigente())


class ManagersTest(TestCase):
    """Tests para los managers personalizados (Fase 2)"""
    
    def setUp(self):
        # Crear consultorios
        self.consultorio1 = Consultorio.objects.create(nombre="Eco 1")
        self.consultorio2 = Consultorio.objects.create(nombre="Eco 2", esta_activo=False)
        
        # Crear usuario
        self.user = User.objects.create_user(
            username='medico1',
            password='test123',
            first_name='Carlos',
            last_name='Rodriguez'
        )
        
        # Crear profesional externo
        self.profesional_externo = ProfesionalExterno.objects.create(
            nombre="Ana",
            apellido="Martinez",
            matricula="67890"
        )
        
        # Crear bloques
        self.bloque1 = BloqueHorario.objects.create(
            consultorio=self.consultorio1,
            profesional_interno=self.user,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(9, 0),
            hora_fin=time(12, 0),
            estado=EstadoBloque.ACTIVO
        )
        
        self.bloque2 = BloqueHorario.objects.create(
            consultorio=self.consultorio1,
            profesional_externo=self.profesional_externo,
            dia_semana=DiaSemana.MARTES,
            hora_inicio=time(14, 0),
            hora_fin=time(18, 0),
            estado=EstadoBloque.PAUSADO
        )
    
    def test_consultorio_manager_activos(self):
        """Test que el manager retorna solo consultorios activos"""
        activos = Consultorio.objects.activos()
        self.assertEqual(activos.count(), 1)
        self.assertEqual(activos.first(), self.consultorio1)
    
    def test_bloque_manager_activos(self):
        """Test que el manager retorna solo bloques activos"""
        activos = BloqueHorario.objects.activos()
        self.assertEqual(activos.count(), 1)
        self.assertEqual(activos.first(), self.bloque1)
    
    def test_bloque_manager_por_consultorio(self):
        """Test filtrado por consultorio"""
        bloques = BloqueHorario.objects.por_consultorio(self.consultorio1)
        self.assertEqual(bloques.count(), 2)
    
    def test_bloque_manager_por_dia_semana(self):
        """Test filtrado por dia de semana"""
        bloques = BloqueHorario.objects.por_dia_semana(DiaSemana.LUNES)
        self.assertEqual(bloques.count(), 1)
        self.assertEqual(bloques.first(), self.bloque1)


class ConflictDetectorTest(TestCase):
    """Tests para detección de conflictos (Fase 2)"""
    
    def setUp(self):
        # Crear consultorio
        self.consultorio = Consultorio.objects.create(nombre="Eco 1")
        
        # Crear usuarios
        self.user1 = User.objects.create_user(
            username='medico1',
            password='test123',
            first_name='Carlos',
            last_name='Rodriguez'
        )
        
        self.user2 = User.objects.create_user(
            username='medico2',
            password='test123',
            first_name='Maria',
            last_name='Gonzalez'
        )
        
        # Crear bloque existente
        self.bloque_existente = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_interno=self.user1,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(9, 0),
            hora_fin=time(12, 0),
            estado=EstadoBloque.ACTIVO
        )
    
    def test_detectar_conflicto_consultorio(self):
        """Test detección de conflicto en consultorio"""
        resultado = ConflictDetector.verificar_conflictos(
            consultorio=self.consultorio,
            profesional_interno=self.user2,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(10, 0),  # Se superpone con bloque existente
            hora_fin=time(13, 0)
        )
        
        self.assertTrue(resultado['tiene_conflictos'])
        self.assertIsNotNone(resultado['conflictos_consultorio'])
    
    def test_sin_conflicto_diferente_horario(self):
        """Test sin conflicto cuando el horario no se superpone"""
        resultado = ConflictDetector.verificar_conflictos(
            consultorio=self.consultorio,
            profesional_interno=self.user2,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(14, 0),  # No se superpone
            hora_fin=time(17, 0)
        )
        
        self.assertFalse(resultado['tiene_conflictos'])
    
    def test_detectar_conflicto_profesional(self):
        """Test detección de conflicto de profesional en múltiples consultorios"""
        # Crear segundo consultorio
        consultorio2 = Consultorio.objects.create(nombre="Eco 2")
        
        # Intentar asignar al mismo profesional en el mismo horario
        resultado = ConflictDetector.verificar_conflictos(
            consultorio=consultorio2,
            profesional_interno=self.user1,  # Mismo profesional
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(10, 0),  # Se superpone
            hora_fin=time(13, 0)
        )
        
        self.assertTrue(resultado['tiene_conflictos'])
        self.assertIsNotNone(resultado['conflictos_profesional'])
    
    def test_validacion_bloque_con_conflicto(self):
        """Test que la validación de bloque lanza error con conflictos"""
        # Crear bloque que entra en conflicto
        bloque_conflictivo = BloqueHorario(
            consultorio=self.consultorio,
            profesional_interno=self.user2,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(10, 0),
            hora_fin=time(13, 0),
            estado=EstadoBloque.ACTIVO
        )
        
        with self.assertRaises(ValidationError):
            bloque_conflictivo.full_clean()
    
    def test_disponibilidad_consultorio(self):
        """Test obtención de disponibilidad de consultorio"""
        disponibilidad = ConflictDetector.obtener_disponibilidad_consultorio(
            consultorio=self.consultorio,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(10, 0),
            hora_fin=time(11, 0)
        )
        
        self.assertFalse(disponibilidad['esta_disponible'])
        self.assertEqual(len(disponibilidad['bloques_ocupados']), 1)
    
    def test_sugerir_horarios_disponibles(self):
        """Test sugerencia de horarios disponibles"""
        sugerencias = ConflictDetector.sugerir_horarios_disponibles(
            consultorio=self.consultorio,
            dia_semana=DiaSemana.LUNES,
            duracion_horas=2
        )
        
        self.assertIsInstance(sugerencias, list)
        self.assertTrue(len(sugerencias) > 0)
        
        # Verificar que ninguna sugerencia se superpone con el bloque existente
        for hora_inicio, hora_fin in sugerencias:
            # No debe superponerse con 9:00-12:00
            self.assertTrue(
                hora_fin <= self.bloque_existente.hora_inicio or
                hora_inicio >= self.bloque_existente.hora_fin
            )


class BloqueHorarioReglasOperativasTest(TestCase):
    """Tests de reglas operativas para listas y coberturas."""

    def setUp(self):
        self.consultorio = Consultorio.objects.create(nombre="Eco 3")
        self.user = User.objects.create_user(
            username='staff1',
            password='test123',
            first_name='Staff',
            last_name='Uno'
        )

    def test_lista_pool_requiere_cobertura_residente(self):
        bloque = BloqueHorario(
            consultorio=self.consultorio,
            profesional_interno=self.user,
            dia_semana=DiaSemana.MIERCOLES,
            hora_inicio=time(8, 0),
            hora_fin=time(12, 0),
            tipo_lista=TipoLista.LISTA_RESIDENTE_POOL,
            permite_cobertura_residente=False,
        )

        with self.assertRaises(ValidationError):
            bloque.full_clean()

    def test_lista_especializada_requiere_competencia(self):
        bloque = BloqueHorario(
            consultorio=self.consultorio,
            profesional_interno=self.user,
            dia_semana=DiaSemana.JUEVES,
            hora_inicio=time(8, 0),
            hora_fin=time(10, 0),
            tipo_lista=TipoLista.LISTA_ESPECIALIZADA,
            competencia_requerida='',
        )

        with self.assertRaises(ValidationError):
            bloque.full_clean()

    def test_profesional_externo_categoria_por_defecto_staff(self):
        externo = ProfesionalExterno.objects.create(
            nombre='Lucia',
            apellido='Perez',
            matricula='MAT-99999',
        )
        self.assertEqual(externo.categoria, CategoriaProfesionalExterno.STAFF_EXTERNO)


class ConsultorioEquiposAsignadosTest(TestCase):
    """Tests para asegurar que equipos_asignados no duplique resultados."""

    def setUp(self):
        self.consultorio = Consultorio.objects.create(nombre='Eco Equipos')
        self.equipo = EquipoImagen.objects.create(
            nombre='Eco GE',
            area=AreaServicio.ECOGRAFIA,
            fabricante='GE',
            modelo='LOGIQ',
        )

    def test_equipos_asignados_no_duplica(self):
        hoy = timezone.now().date()
        AsignacionEquipoConsultorio.objects.create(
            consultorio=self.consultorio,
            equipo=self.equipo,
            es_permanente=True,
            fecha_inicio=hoy - timedelta(days=1),
        )

        asignados = list(self.consultorio.equipos_asignados())
        self.assertEqual(len(asignados), 1)


class SugerirCoberturaServiceTest(TestCase):
    """Tests para el servicio sugerir_cobertura en consultorios/services.py."""

    def setUp(self):
        from consultorios.models import TipoActividad
        self.consultorio = Consultorio.objects.create(nombre='Eco Coberturas')
        self.medico = User.objects.create_user(
            username='staff_cob_test',
            password='x',
            rol='medico_staff',
            first_name='Ana',
            last_name='Torres',
        )
        self.residente1 = User.objects.create_user(
            username='residente_cob_1',
            password='x',
            rol='medico_residente',
            first_name='Pedro',
            last_name='Gomez',
            anio_residencia=2,
        )
        self.residente2 = User.objects.create_user(
            username='residente_cob_2',
            password='x',
            rol='medico_residente',
            first_name='Laura',
            last_name='Vidal',
            anio_residencia=3,
        )
        self.bloque_pool = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_interno=self.medico,
            dia_semana=DiaSemana.SABADO,
            hora_inicio=time(8, 0),
            hora_fin=time(12, 0),
            tipo_lista=TipoLista.LISTA_RESIDENTE_POOL,
            permite_cobertura_residente=True,
            prioridad_cobertura=1,
        )
        self.bloque_sin_cobertura = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_interno=self.medico,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(9, 0),
            hora_fin=time(13, 0),
            tipo_lista=TipoLista.LISTA_STAFF,
            permite_cobertura_residente=False,
        )

    def test_sugerir_cobertura_retorna_candidatos(self):
        """Bloque pool con residentes disponibles → lista de candidatos."""
        from consultorios.services import sugerir_cobertura
        resultado = sugerir_cobertura(self.bloque_pool)
        self.assertTrue(resultado['exito'])
        self.assertGreater(len(resultado['candidatos']), 0)

    def test_sugerir_cobertura_candidato_tiene_campos(self):
        """Cada candidato expone los campos esperados."""
        from consultorios.services import sugerir_cobertura
        resultado = sugerir_cobertura(self.bloque_pool)
        candidato = resultado['candidatos'][0]
        self.assertIn('usuario', candidato)
        self.assertIn('nombre', candidato)
        self.assertIn('anio_residencia', candidato)
        self.assertIn('justificacion', candidato)

    def test_sugerir_cobertura_orden_por_anio_desc(self):
        """Residentes de mayor año van primero."""
        from consultorios.services import sugerir_cobertura
        resultado = sugerir_cobertura(self.bloque_pool)
        anios = [c['anio_residencia'] for c in resultado['candidatos']]
        self.assertEqual(anios, sorted(anios, reverse=True))

    def test_sugerir_cobertura_bloque_no_admite_lanza_error(self):
        """Bloque con permite_cobertura_residente=False → BloqueNoCubreError."""
        from consultorios.services import sugerir_cobertura, BloqueNoCubreError
        with self.assertRaises(BloqueNoCubreError):
            sugerir_cobertura(self.bloque_sin_cobertura)

    def test_sugerir_cobertura_sin_residentes_lanza_error(self):
        """Sin ningún residente activo → SinResidentesDisponiblesError."""
        from consultorios.services import sugerir_cobertura, SinResidentesDisponiblesError
        User.objects.filter(rol='medico_residente').update(is_active=False)
        with self.assertRaises(SinResidentesDisponiblesError):
            sugerir_cobertura(self.bloque_pool)

    def test_bloques_con_cobertura_posible_filtra_correctamente(self):
        """Solo retorna bloques activos con cobertura habilitada."""
        from consultorios.services import bloques_con_cobertura_posible
        bloques = bloques_con_cobertura_posible()
        pks = [b.pk for b in bloques]
        self.assertIn(self.bloque_pool.pk, pks)
        self.assertNotIn(self.bloque_sin_cobertura.pk, pks)

    def test_sugerir_cobertura_prioriza_menor_historial_confirmado(self):
        """Con historial real, sugiere primero al residente con menos coberturas previas."""
        bloque_historial = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_interno=self.medico,
            dia_semana=DiaSemana.SABADO,
            hora_inicio=time(13, 0),
            hora_fin=time(16, 0),
            tipo_lista=TipoLista.LISTA_RESIDENTE_POOL,
            permite_cobertura_residente=True,
            estado=EstadoBloque.ACTIVO,
        )

        AusenciaCobertura.objects.create(
            bloque=bloque_historial,
            fecha_ausencia=timezone.now().date() - timedelta(days=7),
            profesional_ausente_interno=self.medico,
            residente_asignado=self.residente2,
            estado=EstadoAusenciaCobertura.CONFIRMADA,
        )

        from consultorios.services import sugerir_cobertura
        resultado = sugerir_cobertura(self.bloque_pool)
        self.assertEqual(resultado['candidatos'][0]['usuario'].pk, self.residente1.pk)
        self.assertEqual(resultado['candidatos'][0]['coberturas_previas_dia'], 0)


class AusenciaCoberturaModelTest(TestCase):
    """Tests de dominio para el circuito de ausencias/coberturas."""

    def setUp(self):
        self.consultorio = Consultorio.objects.create(nombre='Eco Ausencias')
        self.staff = User.objects.create_user(
            username='staff_aus_1',
            password='x',
            rol='medico_staff',
            first_name='Marta',
            last_name='Sosa',
        )
        self.staff2 = User.objects.create_user(
            username='staff_aus_2',
            password='x',
            rol='medico_staff',
            first_name='Pablo',
            last_name='Rios',
        )
        self.residente = User.objects.create_user(
            username='res_aus_1',
            password='x',
            rol='medico_residente',
            first_name='Nora',
            last_name='Luna',
            anio_residencia=3,
        )

        self.bloque = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_interno=self.staff,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(8, 0),
            hora_fin=time(12, 0),
            tipo_lista=TipoLista.LISTA_DOCENTE_COMO_STAFF,
            permite_cobertura_residente=True,
            estado=EstadoBloque.ACTIVO,
        )

    def test_creacion_ausencia_basica_ok(self):
        ausencia = AusenciaCobertura(
            bloque=self.bloque,
            fecha_ausencia=timezone.now().date(),
            profesional_ausente_interno=self.staff,
            motivo=MotivoAusencia.ENFERMEDAD,
            reportado_por=self.staff,
        )
        ausencia.full_clean()
        ausencia.save()

        self.assertEqual(ausencia.estado, EstadoAusenciaCobertura.REPORTADA)
        self.assertEqual(ausencia.nombre_profesional_ausente(), self.staff.get_full_name())

    def test_confirmada_requiere_residente_asignado(self):
        ausencia = AusenciaCobertura(
            bloque=self.bloque,
            fecha_ausencia=timezone.now().date(),
            profesional_ausente_interno=self.staff,
            estado=EstadoAusenciaCobertura.CONFIRMADA,
        )

        with self.assertRaises(ValidationError):
            ausencia.full_clean()

    def test_no_permite_dos_ausentes(self):
        externo = ProfesionalExterno.objects.create(
            nombre='Carla',
            apellido='Vega',
            matricula='MAT-AUS-001',
        )
        ausencia = AusenciaCobertura(
            bloque=self.bloque,
            fecha_ausencia=timezone.now().date(),
            profesional_ausente_interno=self.staff,
            profesional_ausente_externo=externo,
        )

        with self.assertRaises(ValidationError):
            ausencia.full_clean()

    def test_residente_asignado_debe_ser_rol_residente(self):
        ausencia = AusenciaCobertura(
            bloque=self.bloque,
            fecha_ausencia=timezone.now().date(),
            profesional_ausente_interno=self.staff,
            residente_asignado=self.staff2,
            estado=EstadoAusenciaCobertura.CONFIRMADA,
        )

        with self.assertRaises(ValidationError):
            ausencia.full_clean()

    def test_unique_bloque_fecha(self):
        hoy = timezone.now().date()
        AusenciaCobertura.objects.create(
            bloque=self.bloque,
            fecha_ausencia=hoy,
            profesional_ausente_interno=self.staff,
        )

        duplicada = AusenciaCobertura(
            bloque=self.bloque,
            fecha_ausencia=hoy,
            profesional_ausente_interno=self.staff,
        )
        with self.assertRaises(Exception):
            duplicada.save()


# ---------------------------------------------------------------------------
# Tests de las vistas de ausencias
# ---------------------------------------------------------------------------

class ReportarAusenciaViewTest(TestCase):
    """Tests del flujo HTTP para reportar ausencias y confirmar coberturas."""

    def setUp(self):
        self.consultorio = Consultorio.objects.create(nombre='Eco Test View')

        self.gestor = User.objects.create_user(
            username='gestor_view',
            password='pass',
            rol='jefe_servicio',
            first_name='Ana',
            last_name='Jefa',
            perfil_completo=True,
        )
        self.enterContext(self.settings(CONSULTORIOS_APROBADOR_RESIDENCIA_ID=self.gestor.pk))
        self.medico = User.objects.create_user(
            username='medico_view',
            password='pass',
            rol='medico_staff',
            first_name='Luis',
            last_name='Médico',
            perfil_completo=True,
        )
        self.residente = User.objects.create_user(
            username='residente_view',
            password='pass',
            rol='medico_residente',
            first_name='Pedro',
            last_name='Residente',
            anio_residencia=2,
            perfil_completo=True,
        )

        self.bloque = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_interno=self.medico,
            dia_semana=DiaSemana.MARTES,
            fecha_inicio_vigencia=date(2026, 12, 1),
            hora_inicio=time(9, 0),
            hora_fin=time(13, 0),
            tipo_lista=TipoLista.LISTA_DOCENTE_COMO_STAFF,
            permite_cobertura_residente=True,
            estado=EstadoBloque.ACTIVO,
        )

    def _url_reportar(self):
        from django.urls import reverse
        return reverse('consultorios:reportar_ausencia', kwargs={'pk': self.bloque.pk})

    def _url_confirmar(self, ausencia_pk, residente_pk):
        from django.urls import reverse
        return reverse(
            'consultorios:confirmar_cobertura',
            kwargs={'ausencia_pk': ausencia_pk, 'residente_pk': residente_pk}
        )

    def test_get_requiere_login(self):
        response = self.client.get(self._url_reportar())
        self.assertNotEqual(response.status_code, 200)  # redirige a login

    def test_get_deniega_sin_permiso(self):
        """Un residente no puede reportar ausencias (rol sin permiso de gestión)."""
        self.client.force_login(self.residente)
        response = self.client.get(self._url_reportar())
        self.assertEqual(response.status_code, 403)

    def test_get_ok_para_gestor(self):
        self.client.force_login(self.gestor)
        response = self.client.get(self._url_reportar())
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'consultorios/reportar_ausencia.html')
        self.assertContains(response, 'Período')
        for campo in ('fecha_ausencia', 'fecha_fin_ausencia', 'motivo', 'detalle_motivo'):
            self.assertContains(response, f'for="id_{campo}"', count=1)
            self.assertContains(response, f'name="{campo}"', count=1)
        self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_post_crea_ausencia_y_muestra_candidatos(self):
        self.client.force_login(self.gestor)
        fecha = date(2026, 12, 15)
        response = self.client.post(self._url_reportar(), {
            'fecha_ausencia': fecha.isoformat(),
            'motivo': MotivoAusencia.ENFERMEDAD,
            'detalle_motivo': 'Gripe',
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            AusenciaCobertura.objects.filter(bloque=self.bloque, fecha_ausencia=fecha).exists()
        )
        ausencia = AusenciaCobertura.objects.get(bloque=self.bloque, fecha_ausencia=fecha)
        self.assertEqual(ausencia.motivo, MotivoAusencia.ENFERMEDAD)
        self.assertEqual(ausencia.reportado_por, self.gestor)
        # El estado debe ser PROPUESTA (hay al menos un residente disponible)
        self.assertEqual(ausencia.estado, EstadoAusenciaCobertura.PROPUESTA)

    def test_post_duplicado_no_crea_segunda_ausencia(self):
        self.client.force_login(self.gestor)
        fecha = date(2026, 12, 15)
        AusenciaCobertura.objects.create(
            bloque=self.bloque,
            fecha_ausencia=fecha,
            profesional_ausente_interno=self.medico,
            motivo=MotivoAusencia.LICENCIA,
        )
        response = self.client.post(self._url_reportar(), {
            'fecha_ausencia': fecha.isoformat(),
            'motivo': MotivoAusencia.OTRO,
            'detalle_motivo': '',
        })
        self.assertEqual(response.status_code, 200)
        # No debe crearse una segunda ausencia
        self.assertEqual(
            AusenciaCobertura.objects.filter(bloque=self.bloque, fecha_ausencia=fecha).count(), 1
        )

    def test_confirmar_cobertura_actualiza_estado(self):
        self.client.force_login(self.gestor)
        fecha = date(2026, 12, 15)
        ausencia = AusenciaCobertura.objects.create(
            bloque=self.bloque,
            fecha_ausencia=fecha,
            profesional_ausente_interno=self.medico,
            motivo=MotivoAusencia.PERSONAL,
            estado=EstadoAusenciaCobertura.PROPUESTA,
            residente_sugerido=self.residente,
        )
        response = self.client.post(self._url_confirmar(ausencia.pk, self.residente.pk))
        self.assertRedirects(response, f'/consultorios/grilla/?fecha={fecha.isoformat()}#bloque-{self.bloque.pk}',
                             fetch_redirect_response=False)
        grilla = self.client.get(response.url.split('#', 1)[0])
        self.assertContains(grilla, f'id="bloque-{self.bloque.pk}"')
        self.assertContains(grilla, 'animation: ubicar-bloque 5s ease-out')
        from .models import TareaAgendaEGES, EstadoTareaEGES, AccionEGES
        tarea = TareaAgendaEGES.objects.get(
            fecha_afectada=fecha, profesional_interno=self.residente, accion=AccionEGES.REASIGNAR,
            estado=EstadoTareaEGES.PENDIENTE,
        )
        from django.urls import reverse
        bandeja = f"{reverse('consultorios:bandeja_eges')}?tarea={tarea.pk}"
        self.assertContains(grilla, bandeja + f'#tarea-{tarea.pk}')
        respuesta_eges = self.client.get(bandeja)
        self.assertContains(respuesta_eges, f'id="tarea-{tarea.pk}"')
        self.assertContains(respuesta_eges, 'Pendiente de confirmar', count=1)
        self.client.post(reverse('consultorios:tarea_eges_ejecutada', args=[tarea.pk]), {
            'accion_vista': AccionEGES.REASIGNAR,
        })
        self.assertNotContains(self.client.get(response.url.split('#')[0]), bandeja)
        self.assertNotContains(self.client.get(bandeja), 'Pendiente de confirmar')

        ausencia.refresh_from_db()
        self.assertEqual(ausencia.estado, EstadoAusenciaCobertura.CONFIRMADA)
        self.assertEqual(ausencia.residente_asignado, self.residente)

    def test_cerrar_sin_cobertura_registra_eges_y_conserva_reserva(self):
        from django.urls import reverse
        from .models import TareaAgendaEGES, EstadoTareaEGES, ExcepcionBloque

        self.gestor.is_superuser = True
        self.gestor.save(update_fields=['is_superuser'])
        self.client.force_login(self.gestor)
        fecha = date(2026, 12, 15)
        ausencia = AusenciaCobertura.objects.create(
            bloque=self.bloque, fecha_ausencia=fecha,
            profesional_ausente_interno=self.medico, motivo=MotivoAusencia.LICENCIA,
        )
        url = reverse('consultorios:cerrar_sin_cobertura', args=[ausencia.pk])
        self.client.post(url)
        ausencia.refresh_from_db()
        self.assertEqual(ausencia.estado, EstadoAusenciaCobertura.REPORTADA)
        self.client.post(url, {'eges_registrado': '1'})
        self.client.post(url, {'eges_registrado': '1'})
        ausencia.refresh_from_db()
        self.assertEqual(ausencia.estado, EstadoAusenciaCobertura.SIN_COBERTURA)
        tareas = TareaAgendaEGES.objects.filter(fecha_afectada=fecha, consultorio=self.consultorio)
        self.assertEqual(tareas.count(), 1)
        self.assertEqual(tareas.get().estado, EstadoTareaEGES.EJECUTADO)
        self.assertFalse(ExcepcionBloque.objects.filter(bloque=self.bloque, fecha=fecha).exists())
        grilla = self.client.get(reverse('consultorios:grilla_semanal'), {'fecha': fecha})
        self.assertContains(grilla, '>Sin cobertura</span>')
        self.assertContains(grilla, '>Sala reservada</span>')

    def test_confirmar_residente_y_eges_en_el_mismo_paso(self):
        from .models import TareaAgendaEGES, EstadoTareaEGES

        self.gestor.is_superuser = True
        self.gestor.save(update_fields=['is_superuser'])
        self.client.force_login(self.gestor)
        fecha = date(2026, 12, 15)
        ausencia = AusenciaCobertura.objects.create(
            bloque=self.bloque, fecha_ausencia=fecha,
            profesional_ausente_interno=self.medico, motivo=MotivoAusencia.LICENCIA,
        )
        respuesta = self.client.post(self._url_confirmar(ausencia.pk, self.residente.pk), {'eges_registrado': '1'})
        self.assertIn(f'#bloque-{self.bloque.pk}', respuesta.url)
        tareas = TareaAgendaEGES.objects.filter(fecha_afectada=fecha, consultorio=self.consultorio)
        self.assertEqual(tareas.count(), 1)
        self.assertEqual(tareas.get().estado, EstadoTareaEGES.EJECUTADO)
        self.assertNotContains(self.client.get(respuesta.url.split('#')[0]), 'Pendiente en EGeS')

    def test_confirmar_rechaza_usuario_sin_rol_residente(self):
        self.client.force_login(self.gestor)
        fecha = date(2026, 12, 15)
        ausencia = AusenciaCobertura.objects.create(
            bloque=self.bloque,
            fecha_ausencia=fecha,
            profesional_ausente_interno=self.medico,
            motivo=MotivoAusencia.CAPACITACION,
        )
        response = self.client.post(self._url_confirmar(ausencia.pk, self.medico.pk))
        self.assertEqual(response.status_code, 403)


class FechasBloquEnRangoTest(TestCase):
    """Tests del helper _fechas_del_bloque_en_rango."""

    def _helper(self, dia_semana, inicio, fin):
        from consultorios.views import _fechas_del_bloque_en_rango
        return _fechas_del_bloque_en_rango(dia_semana, inicio, fin)

    def test_dia_unico_mismo_dia(self):
        """Un día único que coincide con el dia_semana del bloque → 1 fecha."""
        # 5 de mayo 2026 es Martes (weekday=1)
        fecha = date(2026, 5, 5)
        result = self._helper(dia_semana=1, inicio=fecha, fin=fecha)
        self.assertEqual(result, [fecha])

    def test_dia_unico_no_coincide(self):
        """Si el día único no es el del bloque → lista vacía."""
        fecha = date(2026, 5, 5)  # Martes
        result = self._helper(dia_semana=0, inicio=fecha, fin=fecha)  # Lunes
        self.assertEqual(result, [])

    def test_rango_vacaciones_dos_semanas(self):
        """
        Rango 18 may – 31 may 2026 (Lunes = weekday 0):
        Lunes 18/5 y 25/5 → 2 fechas.
        """
        inicio = date(2026, 5, 18)  # Lunes
        fin = date(2026, 5, 31)
        result = self._helper(dia_semana=0, inicio=inicio, fin=fin)
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0], date(2026, 5, 18))
        self.assertEqual(result[1], date(2026, 5, 25))

    def test_fecha_fin_antes_de_inicio_retorna_vacio(self):
        result = self._helper(
            dia_semana=0,
            inicio=date(2026, 6, 1),
            fin=date(2026, 5, 1),
        )
        self.assertEqual(result, [])

    def test_tope_365_dias(self):
        """Un rango mayor a 365 días no explota; retorna a lo sumo 52/53 fechas."""
        inicio = date(2026, 1, 1)
        fin = date(2028, 1, 1)  # > 1 año
        result = self._helper(dia_semana=0, inicio=inicio, fin=fin)
        # 365 días → como máximo 52 lunes
        self.assertLessEqual(len(result), 53)


class ReportarAusenciaRangoViewTest(TestCase):
    """Tests del flujo POST con rango de fechas."""

    def setUp(self):
        self.consultorio = Consultorio.objects.create(nombre='Eco Rango')
        self.gestor = User.objects.create_user(
            username='gestor_rango',
            password='pass',
            rol='jefe_servicio',
            perfil_completo=True,
        )
        self.enterContext(self.settings(CONSULTORIOS_APROBADOR_RESIDENCIA_ID=self.gestor.pk))
        self.medico = User.objects.create_user(
            username='medico_rango',
            password='pass',
            rol='medico_staff',
            perfil_completo=True,
        )
        self.residente = User.objects.create_user(
            username='residente_rango',
            password='pass',
            rol='medico_residente',
            anio_residencia=1,
            perfil_completo=True,
        )
        # Bloque los lunes
        self.bloque = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_interno=self.medico,
            dia_semana=DiaSemana.LUNES,
            fecha_inicio_vigencia=date(2026, 5, 1),
            hora_inicio=time(8, 0),
            hora_fin=time(12, 0),
            tipo_lista=TipoLista.LISTA_STAFF,
            permite_cobertura_residente=True,
            estado=EstadoBloque.ACTIVO,
        )

    def _url(self):
        from django.urls import reverse
        return reverse('consultorios:reportar_ausencia', kwargs={'pk': self.bloque.pk})

    def test_rango_dos_semanas_crea_dos_ausencias(self):
        """
        Rango 18–31 may 2026 con bloque los lunes → debe crear 2 ausencias (18/5 y 25/5).
        """
        self.client.force_login(self.gestor)
        response = self.client.post(self._url(), {
            'fecha_ausencia': '2026-05-18',
            'fecha_fin_ausencia': '2026-05-31',
            'motivo': MotivoAusencia.LICENCIA,
            'detalle_motivo': 'Vacaciones anuales',
        })
        # Modo rango → abre la bandeja desde donde puede resolverlas.
        self.assertRedirects(response, '/consultorios/ausencias/pendientes/', fetch_redirect_response=False)
        self.assertEqual(
            AusenciaCobertura.objects.filter(bloque=self.bloque).count(), 2
        )
        fechas = list(
            AusenciaCobertura.objects.filter(bloque=self.bloque)
            .values_list('fecha_ausencia', flat=True)
            .order_by('fecha_ausencia')
        )
        self.assertEqual(fechas[0], date(2026, 5, 18))
        self.assertEqual(fechas[1], date(2026, 5, 25))

    def test_rango_omite_duplicados(self):
        """Si ya existe una ausencia para una de las fechas del rango, la omite."""
        AusenciaCobertura.objects.create(
            bloque=self.bloque,
            fecha_ausencia=date(2026, 5, 18),
            profesional_ausente_interno=self.medico,
            motivo=MotivoAusencia.OTRO,
        )
        self.client.force_login(self.gestor)
        self.client.post(self._url(), {
            'fecha_ausencia': '2026-05-18',
            'fecha_fin_ausencia': '2026-05-31',
            'motivo': MotivoAusencia.LICENCIA,
            'detalle_motivo': '',
        })
        # Solo se crea la del 25/5; la del 18/5 ya existía
        self.assertEqual(
            AusenciaCobertura.objects.filter(bloque=self.bloque).count(), 2
        )

    def test_form_rechaza_fin_antes_de_inicio(self):
        self.client.force_login(self.gestor)
        response = self.client.post(self._url(), {
            'fecha_ausencia': '2026-06-01',
            'fecha_fin_ausencia': '2026-05-01',
            'motivo': MotivoAusencia.OTRO,
            'detalle_motivo': '',
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.context['form'].is_valid())
        self.assertEqual(AusenciaCobertura.objects.filter(bloque=self.bloque).count(), 0)


class GrillaSemanalVigenciaTest(TestCase):
    def test_vigencia_por_celda_y_orden_de_los_turnos(self):
        from django.urls import reverse

        sala = Consultorio.objects.create(nombre='IM10')
        lunes = date(2026, 12, 7)
        viernes = lunes + timedelta(days=4)
        for nombre, dia, hora, desde, hasta in [
            ('Tarde', 0, 14, lunes, None),
            ('Manana', 0, 8, lunes, lunes),
            ('Viernes', 4, 9, viernes, None),
            ('Futuro', 0, 18, viernes, None),
            ('Vencido', 4, 16, lunes, lunes),
        ]:
            usuario = User.objects.create_user(username=nombre, first_name=nombre, perfil_completo=True)
            BloqueHorario.objects.create(
                consultorio=sala, profesional_interno=usuario, dia_semana=dia,
                hora_inicio=time(hora), hora_fin=time(hora + 1),
                fecha_inicio_vigencia=desde, fecha_fin_vigencia=hasta,
            )
        self.client.force_login(usuario)
        for referencia in (lunes, viernes):
            with self.subTest(referencia=referencia):
                respuesta = self.client.get(reverse('consultorios:grilla_semanal'), {'fecha': referencia})
                self.assertEqual(respuesta.status_code, 200)
                dias = next(f['dias'] for f in respuesta.context['grilla'] if f['consultorio'] == sala)
                self.assertEqual([b.profesional_interno.username for b in dias[0]['bloques']], ['Manana', 'Tarde'])
                self.assertEqual([b.profesional_interno.username for b in dias[4]['bloques']], ['Viernes'])

    def test_filtro_profesional_muestra_su_distribucion_y_conserva_frecuencia(self):
        from django.urls import reverse

        lunes = date(2026, 12, 7)
        sala_a = Consultorio.objects.create(nombre='Filtro A')
        sala_b = Consultorio.objects.create(nombre='Filtro B')
        profesional = User.objects.create_user(
            username='profesional_filtro',
            first_name='Ada',
            last_name='Lovelace',
            perfil_completo=True,
        )
        otro = User.objects.create_user(username='otro_profesional', perfil_completo=True)
        BloqueHorario.objects.create(
            consultorio=sala_a,
            profesional_interno=profesional,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(8),
            hora_fin=time(10),
            fecha_inicio_vigencia=lunes,
            fecha_fin_vigencia=lunes + timedelta(days=1),
        )
        BloqueHorario.objects.create(
            consultorio=sala_b,
            profesional_asignado_temporal=profesional,
            tipo_titular='R1',
            dia_semana=DiaSemana.MARTES,
            hora_inicio=time(9),
            hora_fin=time(11),
            fecha_inicio_vigencia=lunes,
            fecha_fin_vigencia=lunes + timedelta(days=1),
        )
        BloqueHorario.objects.create(
            consultorio=sala_b,
            profesional_interno=otro,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(14),
            hora_fin=time(16),
            fecha_inicio_vigencia=lunes,
        )
        self.client.force_login(profesional)

        respuesta = self.client.get(
            reverse('consultorios:grilla_semanal'),
            {
                'fecha': lunes,
                'profesional': f'usuario:{profesional.pk}',
                'libres': '1',
            },
        )

        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.context['profesional_filtro'], f'usuario:{profesional.pk}')
        self.assertFalse(respuesta.context['mostrar_libres'])
        self.assertIn(
            (f'usuario:{profesional.pk}', 'Ada Lovelace'),
            respuesta.context['profesionales_disponibles'],
        )
        bloques = [
            bloque
            for fila in respuesta.context['grilla']
            for dia in fila['dias']
            for bloque in dia['bloques']
        ]
        self.assertEqual(len(bloques), 2)
        self.assertNotIn(otro, [bloque.profesional_interno for bloque in bloques])
        self.assertIn('profesional=usuario%3A', respuesta.context['url_semana_siguiente'])
        self.assertNotIn(
            'profesional=',
            respuesta.context['url_limpiar_filtro'],
        )

        siguiente_semana = self.client.get(
            respuesta.context['url_semana_siguiente'],
        )
        self.assertEqual(
            siguiente_semana.context['profesional_filtro'],
            f'usuario:{profesional.pk}',
        )
        self.assertFalse(siguiente_semana.context['tiene_bloques_filtrados'])


class BloqueQuincenalTest(TestCase):
    def setUp(self):
        self.consultorio = Consultorio.objects.create(nombre='Quincenal')
        self.profesional_a = User.objects.create_user(
            username='quincenal_a',
            perfil_completo=True,
            rol='medico_staff',
        )
        self.profesional_b = User.objects.create_user(
            username='quincenal_b',
            perfil_completo=True,
            rol='medico_staff',
        )
        self.lunes_a = date(2026, 12, 7)
        self.lunes_b = date(2026, 12, 14)
        self.bloque_a = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_interno=self.profesional_a,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(8),
            hora_fin=time(12),
            fecha_inicio_vigencia=date(2026, 12, 1),
            frecuencia='QUINCENAL',
            fecha_referencia_recurrencia=self.lunes_a,
        )

    def test_ocurre_solo_cada_catorce_dias_desde_referencia(self):
        self.assertTrue(self.bloque_a.esta_vigente(self.lunes_a))
        self.assertFalse(self.bloque_a.esta_vigente(self.lunes_b))
        self.assertTrue(self.bloque_a.esta_vigente(self.lunes_a + timedelta(days=14)))

    def test_semanas_alternas_no_entran_en_conflicto(self):
        bloque_b = BloqueHorario(
            consultorio=self.consultorio,
            profesional_interno=self.profesional_b,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(8),
            hora_fin=time(12),
            fecha_inicio_vigencia=date(2026, 12, 1),
            frecuencia='QUINCENAL',
            fecha_referencia_recurrencia=self.lunes_b,
        )

        bloque_b.full_clean()

    def test_misma_quincena_si_entra_en_conflicto(self):
        bloque_b = BloqueHorario(
            consultorio=self.consultorio,
            profesional_interno=self.profesional_b,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(8),
            hora_fin=time(12),
            fecha_inicio_vigencia=date(2026, 12, 1),
            frecuencia='QUINCENAL',
            fecha_referencia_recurrencia=self.lunes_a + timedelta(days=14),
        )

        with self.assertRaises(ValidationError):
            bloque_b.full_clean()

    def test_referencia_debe_coincidir_con_dia_semana(self):
        bloque = BloqueHorario(
            consultorio=self.consultorio,
            profesional_interno=self.profesional_b,
            dia_semana=DiaSemana.MARTES,
            hora_inicio=time(8),
            hora_fin=time(12),
            fecha_inicio_vigencia=date(2026, 12, 1),
            frecuencia='QUINCENAL',
            fecha_referencia_recurrencia=self.lunes_b,
        )

        with self.assertRaises(ValidationError):
            bloque.full_clean()

    def test_calendario_solo_incluye_semana_correspondiente(self):
        from .services import eventos_agenda_consultorio

        BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_interno=self.profesional_b,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(8),
            hora_fin=time(12),
            fecha_inicio_vigencia=date(2026, 12, 1),
            frecuencia='QUINCENAL',
            fecha_referencia_recurrencia=self.lunes_b,
        )

        semana_a = eventos_agenda_consultorio(
            self.consultorio,
            self.lunes_a,
            self.lunes_a + timedelta(days=6),
        )
        semana_b = eventos_agenda_consultorio(
            self.consultorio,
            self.lunes_b,
            self.lunes_b + timedelta(days=6),
        )

        self.assertEqual({evento['extendedProps']['profesional'] for evento in semana_a}, {
            self.profesional_a.get_full_name() or self.profesional_a.username
        })
        self.assertEqual({evento['extendedProps']['profesional'] for evento in semana_b}, {
            self.profesional_b.get_full_name() or self.profesional_b.username
        })


class BloqueHorarioConflictosFormularioTest(TestCase):
    def setUp(self):
        self.consultorio = Consultorio.objects.create(nombre='IM13 ficticio')
        self.gestor = User.objects.create_user(
            username='gestor_conflictos', is_superuser=True, perfil_completo=True,
        )
        self.profesional = User.objects.create_user(
            username='nuevo_conflictos', rol='medico_staff', perfil_completo=True,
        )
        self.otro = User.objects.create_user(
            username='existente_conflictos', first_name='Profesional',
            last_name='Ejemplo', rol='medico_staff', perfil_completo=True,
        )
        self.bloque = BloqueHorario.objects.create(
            consultorio=self.consultorio, profesional_interno=self.otro,
            dia_semana=DiaSemana.MARTES, hora_inicio=time(16), hora_fin=time(18),
            fecha_inicio_vigencia=date(2026, 12, 1),
        )
        self.client.force_login(self.gestor)
        self.datos = {
            'consultorio': self.consultorio.pk,
            'tipo_titular': 'NOMINAL',
            'profesional_interno': self.profesional.pk,
            'dia_semana': DiaSemana.MARTES,
            'hora_inicio': '14:00',
            'hora_fin': '17:00',
            'fecha_inicio_vigencia': '2026-12-01',
            'frecuencia': 'QUINCENAL',
            'fecha_referencia_recurrencia': '2026-12-15',
            'tipo_actividad': 'ECO_GENERAL',
            'tipo_lista': 'LISTA_STAFF',
            'prioridad_cobertura': 3,
            'estado': EstadoBloque.ACTIVO,
        }

    def enviar(self):
        from django.urls import reverse

        return self.client.post(reverse('consultorios:bloque_crear'), self.datos)

    def enlaces_alta(self, respuesta):
        from html.parser import HTMLParser
        from urllib.parse import urlsplit
        from django.urls import reverse

        class Enlaces(HTMLParser):
            def __init__(self):
                super().__init__()
                self.urls = []

            def handle_starttag(self, tag, attrs):
                if tag == 'a':
                    href = dict(attrs).get('href', '')
                    if urlsplit(href).path == reverse('consultorios:bloque_crear'):
                        self.urls.append(href)

        parser = Enlaces()
        parser.feed(respuesta.content.decode())
        return parser.urls

    def test_accesos_generales_y_contextuales_conservan_origen(self):
        from urllib.parse import parse_qs, urlencode, urlsplit
        from django.urls import reverse

        crear = reverse('consultorios:bloque_crear')
        for nombre in ('dashboard', 'lista'):
            origen = reverse(f'consultorios:{nombre}')
            enlaces = self.enlaces_alta(self.client.get(origen))
            self.assertEqual(len(enlaces), 1)
            self.assertEqual(parse_qs(urlsplit(enlaces[0]).query)['next'], [origen])

        origen = reverse('consultorios:grilla_semanal') + '?' + urlencode({
            'fecha': '2026-12-15', 'consultorio': self.consultorio.pk, 'libres': '1',
        })
        respuesta = self.client.get(origen)
        self.assertContains(respuesta, 'Crear bloque aquí')
        enlaces = [parse_qs(urlsplit(url).query) for url in self.enlaces_alta(respuesta)]
        hueco = next(q for q in enlaces if q.get('hora_inicio'))
        self.assertEqual(hueco['consultorio'], [str(self.consultorio.pk)])
        self.assertEqual(hueco['next'], [origen])
        self.assertTrue(hueco['hora_fin'])

        origen = reverse('consultorios:disponibilidad_dia', args=[self.consultorio.pk, 0]) + '?fecha=2026-12-14'
        enlaces = self.enlaces_alta(self.client.get(origen))
        contextual = [parse_qs(urlsplit(url).query) for url in enlaces if 'consultorio=' in url]
        self.assertEqual(len(contextual), 1)
        self.assertEqual(contextual[0]['next'], [origen])
        self.assertEqual(contextual[0]['dia_semana'], ['0'])

        origen = reverse('consultorios:detalle', args=[self.consultorio.pk])
        enlaces = [parse_qs(urlsplit(url).query) for url in self.enlaces_alta(self.client.get(origen))]
        self.assertEqual(len([q for q in enlaces if q.get('consultorio')]), 7)
        self.assertTrue(all(q['next'] == [origen] for q in enlaces))
        self.assertEqual(urlsplit(self.enlaces_alta(self.client.get(reverse('consultorios:dashboard')))[0]).path, crear)

    def test_volver_cancelar_errores_y_guardado_conservan_contexto(self):
        from urllib.parse import urlencode
        from django.urls import reverse

        origen = reverse('consultorios:grilla_semanal') + '?' + urlencode([
            ('fecha', '2026-12-15'), ('profesional', 'usuario:1'),
            ('profesional', 'usuario:2'), ('libres', '1'),
        ])
        crear = reverse('consultorios:bloque_crear') + '?' + urlencode({'next': origen})
        respuesta = self.client.get(crear)
        self.assertEqual(respuesta.context['next_url'], origen)
        self.assertContains(respuesta, 'Volver')
        self.assertContains(respuesta, 'Cancelar')
        invalido = self.client.post(crear, {**self.datos, 'next': origen})
        self.assertEqual(invalido.status_code, 200)
        self.assertEqual(invalido.context['next_url'], origen)
        self.datos.update(hora_inicio='12:00', hora_fin='14:00')
        guardado = self.client.post(crear, {**self.datos, 'next': origen})
        self.assertEqual(guardado.url, origen)
        bloque = BloqueHorario.objects.get(profesional_interno=self.profesional)
        respuesta = self.client.get(origen)
        self.assertContains(respuesta, self.consultorio.nombre)
        self.assertContains(respuesta, '12:00–14:00')
        self.assertContains(respuesta, f'fecha=2026-12-15&amp;focus_bloque={bloque.pk}')

    def test_destinos_no_permitidos_no_se_usan_en_formulario_ni_guardado(self):
        from urllib.parse import urlencode
        from django.urls import reverse

        self.datos.update(hora_inicio='12:00', hora_fin='14:00')
        crear = reverse('consultorios:bloque_crear')
        for destino in ('https://ejemplo.invalid/', '/admin/', '//ejemplo.invalid/',
                        crear, reverse('consultorios:bloque_eliminar', args=[self.bloque.pk])):
            with self.subTest(destino=destino):
                url = crear + '?' + urlencode({'next': destino})
                self.assertEqual(self.client.get(url).context['next_url'], reverse('consultorios:dashboard'))
        respuesta = self.client.post(crear, {**self.datos, 'next': 'https://ejemplo.invalid/'})
        self.assertEqual(respuesta.url, reverse('consultorios:disponibilidad_dia', args=[self.consultorio.pk, 1]))

    def test_agenda_y_duplicado_conservan_contexto_sin_mezclar_flujos(self):
        from urllib.parse import parse_qs, urlencode, urlsplit
        from django.urls import reverse

        origen = reverse('consultorios:grilla_semanal') + '?fecha=2026-12-15'
        enlaces = [parse_qs(urlsplit(url).query) for url in self.enlaces_alta(self.client.get(origen))]
        duplicados = [q for q in enlaces if q.get('copiar_de') == [str(self.bloque.pk)]]
        self.assertEqual(len(duplicados), 2)
        self.assertTrue(all(q['next'] == [origen] for q in duplicados))
        url = reverse('consultorios:bloque_crear') + '?' + urlencode({
            'copiar_de': self.bloque.pk, 'limpiar_destino': '1', 'next': origen,
        })
        respuesta = self.client.get(url)
        self.assertTrue(respuesta.context['modo_duplicado'])
        self.assertNotIn('consultorio', respuesta.context['form'].initial)
        self.assertEqual(respuesta.context['next_url'], origen)

        agenda = reverse('consultorios:agenda_consultorio', args=[self.consultorio.pk])
        origen_agenda = agenda + '?fecha=2026-12-15&vista=dia'
        self.assertEqual(self.client.get(origen_agenda).context['vista_inicial'], 'timeGridDay')
        url = reverse('consultorios:bloque_crear') + '?' + urlencode({'next': origen_agenda})
        self.assertEqual(self.client.get(url).context['next_url'], origen_agenda)

    def test_bloque_creado_ofrece_ir_a_su_primera_fecha_en_grilla(self):
        self.datos.update(hora_inicio='12:00', hora_fin='14:00')
        guardado = self.enviar()
        self.assertEqual(guardado.status_code, 302)
        bloque = BloqueHorario.objects.get(profesional_interno=self.profesional)
        respuesta = self.client.get(guardado.url)
        self.assertContains(respuesta, 'Bloque creado')
        self.assertContains(respuesta, 'Ver en grilla')
        self.assertContains(respuesta, f'fecha=2026-12-15&amp;focus_bloque={bloque.pk}#bloque-{bloque.pk}')
        self.assertNotContains(self.client.get(guardado.url), 'Bloque creado')

    def test_un_bloque_conflictivo_muestra_un_aviso_y_no_guarda(self):
        respuesta = self.enviar()

        self.assertEqual(respuesta.status_code, 200)
        errores = respuesta.context['form'].non_field_errors()
        self.assertEqual(len(errores), 1, list(errores))
        self.assertContains(respuesta, str(errores[0]), count=1)
        self.assertEqual(BloqueHorario.objects.count(), 1)

    def test_bloques_distintos_con_igual_texto_se_distinguen(self):
        self.bloque.fecha_fin_vigencia = date(2026, 12, 31)
        self.bloque.save(update_fields=['fecha_fin_vigencia'])
        segundo = BloqueHorario.objects.create(
            consultorio=self.consultorio, profesional_interno=self.otro,
            dia_semana=DiaSemana.MARTES, hora_inicio=time(16), hora_fin=time(18),
            fecha_inicio_vigencia=date(2027, 1, 1),
        )

        respuesta = self.enviar()

        errores = respuesta.context['form'].non_field_errors()
        self.assertEqual(len(errores), 2, list(errores))
        self.assertTrue(any(f'#{self.bloque.pk}' in error for error in errores))
        self.assertTrue(any(f'#{segundo.pk}' in error for error in errores))
        self.assertEqual(BloqueHorario.objects.count(), 2)

    def test_conflictos_de_sala_y_profesional_no_se_ocultan(self):
        self.datos['profesional_interno'] = self.otro.pk

        respuesta = self.enviar()

        errores = respuesta.context['form'].non_field_errors()
        self.assertEqual(len(errores), 2, list(errores))
        self.assertTrue(any('Conflicto en' in error for error in errores))
        self.assertTrue(any('Conflicto de profesional' in error for error in errores))
        self.assertEqual(BloqueHorario.objects.count(), 1)

    def test_bloque_pausado_con_conflicto_sigue_rechazado(self):
        self.datos['estado'] = EstadoBloque.PAUSADO

        respuesta = self.enviar()

        self.assertEqual(len(respuesta.context['form'].non_field_errors()), 1)
        self.assertEqual(BloqueHorario.objects.count(), 1)

    def test_edicion_conflictiva_muestra_un_aviso_y_no_modifica_bloque(self):
        from django.urls import reverse

        editable = BloqueHorario.objects.create(
            consultorio=self.consultorio, profesional_interno=self.profesional,
            dia_semana=DiaSemana.MARTES, hora_inicio=time(14), hora_fin=time(15),
            fecha_inicio_vigencia=date(2026, 12, 1),
        )

        respuesta = self.client.post(
            reverse('consultorios:bloque_editar', args=[editable.pk]), self.datos,
        )

        self.assertEqual(len(respuesta.context['form'].non_field_errors()), 1)
        editable.refresh_from_db()
        self.assertEqual(editable.hora_fin, time(15))

    def test_bloque_sin_superposicion_se_guarda(self):
        self.datos['hora_fin'] = '16:00'

        respuesta = self.enviar()

        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(BloqueHorario.objects.count(), 2)


class BuscarDisponibilidadBloqueTest(TestCase):
    def setUp(self):
        from django.urls import reverse

        self.url = reverse('consultorios:buscar_disponibilidad')
        self.gestor = User.objects.create_user(
            username='busqueda_gestor', rol='administrativo', perfil_completo=True,
        )
        self.enterContext(self.settings(CONSULTORIOS_APROBADOR_RESIDENCIA_ID=self.gestor.pk))
        self.profesional = User.objects.create_user(
            username='busqueda_profesional', rol='medico_staff', perfil_completo=True,
        )
        self.client.force_login(self.gestor)
        self.im13 = Consultorio.objects.create(nombre='IM13 ficticio')
        self.libre = Consultorio.objects.create(nombre='Sala libre ficticia')
        self.sin_equipo = Consultorio.objects.create(nombre='Sala sin equipo ficticia')
        for sala in (self.im13, self.libre):
            equipo = EquipoImagen.objects.create(
                nombre=f'Ecógrafo {sala.nombre}', area=AreaServicio.ECOGRAFIA,
            )
            AsignacionEquipoConsultorio.objects.create(
                consultorio=sala, equipo=equipo, es_permanente=True,
                fecha_inicio=date(2026, 12, 1),
            )
        self.bloque = BloqueHorario.objects.create(
            consultorio=self.im13, profesional_interno=self.profesional,
            dia_semana=DiaSemana.MARTES, hora_inicio=time(16), hora_fin=time(18),
            fecha_inicio_vigencia=date(2026, 12, 1),
            frecuencia='QUINCENAL', fecha_referencia_recurrencia=date(2026, 12, 15),
        )
        self.datos = {
            'dia_semana': DiaSemana.MARTES,
            'hora_inicio': '14:00',
            'hora_fin': '17:00',
            'fecha_inicio_vigencia': '2026-12-15',
            'fecha_fin_vigencia': '2026-12-22',
            'frecuencia': 'SEMANAL',
        }

    def buscar(self, **cambios):
        return self.client.get(self.url, {**self.datos, **cambios})

    def test_salas_y_franjas_difieren_por_semana(self):
        respuesta = self.buscar()
        self.assertEqual(respuesta.status_code, 200)
        datos = respuesta.json()
        self.assertEqual(datos['fechas'], ['2026-12-15', '2026-12-22'])
        salas = {sala['nombre']: sala for sala in datos['consultorios']}
        im13 = salas[self.im13.nombre]
        self.assertEqual(im13['estado'], 'parcial')
        self.assertEqual(im13['franjas'], [{'inicio': '14:00', 'fin': '16:00'}])
        self.assertEqual(im13['dias'][0]['estado'], 'parcial')
        self.assertIn(f'#{self.bloque.pk}', im13['dias'][0]['motivos'][0])
        self.assertEqual(im13['dias'][1]['estado'], 'libre')
        self.assertEqual(salas[self.libre.nombre]['estado'], 'libre')
        self.assertEqual(salas[self.libre.nombre]['franjas'], [{'inicio': '14:00', 'fin': '17:00'}])
        sin_equipo = salas[self.sin_equipo.nombre]
        self.assertEqual(sin_equipo['estado'], 'libre')
        self.assertEqual(sin_equipo['franjas'], [{'inicio': '14:00', 'fin': '17:00'}])
        self.assertIn('Sin ecógrafo', sin_equipo['dias'][0]['aviso_equipo'])
        self.assertEqual(sin_equipo['dias'][0]['motivos'], [])
        self.assertEqual(BloqueHorario.objects.count(), 1)

    def test_alta_administrativa_de_profesional_y_agenda_semanal(self):
        from django.urls import reverse
        from .models import AccionEGES, EstadoTareaEGES, TareaAgendaEGES

        interno = User.objects.create_user(
            username='codigo_interno_prueba', first_name='Valeria',
            last_name='Ejemplo', rol='medico_staff', perfil_completo=True,
        )
        alta_bloque = reverse('consultorios:bloque_crear')
        selector = self.client.get(alta_bloque).context['form'].fields['profesional_interno']
        self.assertEqual(selector.label_from_instance(interno), 'Valeria Ejemplo')

        ficha = self.client.post(reverse('consultorios:profesional_nuevo'), {
            'nombre': 'Martin', 'apellido': 'Ecografia Demo',
            'matricula': 'QA-ECO-001', 'especialidad': 'Ecografia general',
            'categoria': 'STAFF_EXT', 'esta_activo': 'on',
        })
        self.assertEqual(ficha.status_code, 302)
        externo = ProfesionalExterno.objects.get(matricula='QA-ECO-001')
        opciones = self.buscar().json()['consultorios']
        sala = next(item for item in opciones if item['id'] == self.libre.pk)
        self.assertEqual(sala['estado'], 'libre')
        self.assertEqual(sala['franjas'], [{'inicio': '14:00', 'fin': '17:00'}])
        respuesta = self.client.post(alta_bloque, {
            **self.datos, 'consultorio': self.libre.pk,
            'profesional_externo': externo.pk, 'tipo_titular': 'NOMINAL',
            'tipo_actividad': 'ECO_GENERAL', 'tipo_lista': 'LISTA_STAFF',
            'prioridad_cobertura': 3, 'estado': EstadoBloque.ACTIVO,
        })
        self.assertEqual(respuesta.status_code, 302)
        bloque = BloqueHorario.objects.get(profesional_externo=externo)
        self.assertFalse(bloque.profesional_interno_id)
        self.assertTrue(bloque.esta_vigente(date(2026, 12, 15)))
        self.assertTrue(bloque.esta_vigente(date(2026, 12, 22)))
        tarea = TareaAgendaEGES.objects.get(
            consultorio=bloque.consultorio, profesional_externo=externo,
            hora_inicio=bloque.hora_inicio, hora_fin=bloque.hora_fin,
            accion=AccionEGES.HABILITAR, estado=EstadoTareaEGES.PENDIENTE,
        )
        bandeja = self.client.get(reverse('consultorios:bandeja_eges'))
        self.assertEqual(bandeja.status_code, 200)
        self.assertIn(tarea, list(bandeja.context['tareas']))
        self.assertEqual(tarea.fecha_desde, date(2026, 12, 15))
        self.assertEqual(tarea.fecha_hasta, date(2026, 12, 22))
        self.assertContains(bandeja, 'Frecuencia: Todas las semanas.')

    def test_tarea_eges_de_alta_quincenal_informa_vigencia_y_referencia(self):
        from django.urls import reverse
        from .models import AccionEGES, TareaAgendaEGES

        BloqueHorario.objects.create(
            consultorio=self.libre, profesional_interno=self.profesional,
            dia_semana=DiaSemana.MARTES, hora_inicio=time(9), hora_fin=time(11),
            fecha_inicio_vigencia=date(2026, 12, 1), frecuencia='QUINCENAL',
            fecha_referencia_recurrencia=date(2026, 12, 8),
        )
        tarea = TareaAgendaEGES.objects.get(
            consultorio=self.libre, accion=AccionEGES.HABILITAR,
        )
        self.assertEqual(tarea.fecha_desde, date(2026, 12, 1))
        self.assertIsNone(tarea.fecha_hasta)
        self.assertIn('Referencia quincenal: 08/12/2026.', tarea.notas)
        bandeja = self.client.get(reverse('consultorios:bandeja_eges'))
        self.assertContains(bandeja, 'Sin fecha de fin')
        self.assertContains(bandeja, 'Referencia quincenal: 08/12/2026.')

    def test_referencia_quincenal_selecciona_solo_sus_fechas(self):
        a = self.buscar(
            frecuencia='QUINCENAL', fecha_referencia_recurrencia='2026-12-15',
            fecha_fin_vigencia='2026-12-29',
        ).json()
        b = self.buscar(
            frecuencia='QUINCENAL', fecha_referencia_recurrencia='2026-12-22',
            fecha_fin_vigencia='2026-12-29',
        ).json()
        self.assertEqual(a['fechas'], ['2026-12-15', '2026-12-29'])
        self.assertEqual(b['fechas'], ['2026-12-22'])
        sala_a = next(s for s in a['consultorios'] if s['id'] == self.im13.pk)
        sala_b = next(s for s in b['consultorios'] if s['id'] == self.im13.pk)
        self.assertEqual(sala_a['estado'], 'parcial')
        self.assertEqual(sala_b['estado'], 'libre')

    def test_franja_elegible_es_la_interseccion_de_las_fechas(self):
        BloqueHorario.objects.create(
            consultorio=self.im13, profesional_interno=self.profesional,
            dia_semana=DiaSemana.MARTES, hora_inicio=time(14), hora_fin=time(15),
            fecha_inicio_vigencia=date(2026, 12, 1),
            frecuencia='QUINCENAL', fecha_referencia_recurrencia=date(2026, 12, 22),
        )
        sala = next(s for s in self.buscar().json()['consultorios'] if s['id'] == self.im13.pk)
        self.assertEqual(sala['dias'][0]['franjas'], [{'inicio': '14:00', 'fin': '16:00'}])
        self.assertEqual(sala['dias'][1]['franjas'], [{'inicio': '15:00', 'fin': '17:00'}])
        self.assertEqual(sala['franjas'], [{'inicio': '15:00', 'fin': '16:00'}])

    def test_sin_fin_limita_y_explica_el_periodo(self):
        datos = self.buscar(fecha_fin_vigencia='').json()
        self.assertTrue(datos['truncado'])
        self.assertEqual(datos['desde'], '2026-12-15')
        self.assertEqual(datos['hasta'], '2027-03-08')
        self.assertEqual(len(datos['fechas']), 12)

    def test_equipo_desconocido_o_compartido_no_bloquea_agenda(self):
        equipo = self.libre.asignaciones_equipos.get().equipo
        AsignacionEquipoConsultorio.objects.create(
            consultorio=self.im13, equipo=equipo, es_permanente=True,
            fecha_inicio=date(2026, 12, 1),
        )
        desconocido = EquipoImagen.objects.create(nombre='Equipo sin área', area=AreaServicio.OTRO)
        AsignacionEquipoConsultorio.objects.create(
            consultorio=self.sin_equipo, equipo=desconocido, es_permanente=True,
            fecha_inicio=date(2026, 12, 1),
        )
        salas = {s['id']: s for s in self.buscar().json()['consultorios']}
        for sala in (self.libre, self.sin_equipo):
            self.assertEqual(salas[sala.pk]['estado'], 'libre')
            self.assertIn('Sin datos', salas[sala.pk]['dias'][0]['aviso_equipo'])

    def test_equipo_fuera_de_servicio_y_asignacion_temporal(self):
        asignacion = self.libre.asignaciones_equipos.get()
        asignacion.es_permanente = False
        asignacion.fecha_fin = date(2026, 12, 15)
        asignacion.save()
        salas = {s['id']: s for s in self.buscar().json()['consultorios']}
        self.assertEqual(salas[self.libre.pk]['dias'][0]['estado'], 'libre')
        self.assertEqual(salas[self.libre.pk]['dias'][1]['estado'], 'libre')
        self.assertEqual(salas[self.libre.pk]['franjas'], [{'inicio': '14:00', 'fin': '17:00'}])
        asignacion.equipo.en_servicio = False
        asignacion.equipo.save()
        salas = {s['id']: s for s in self.buscar().json()['consultorios']}
        self.assertEqual(salas[self.libre.pk]['estado'], 'libre')
        self.assertIn('fuera de servicio', salas[self.libre.pk]['dias'][0]['aviso_equipo'])

    def test_equipo_utilizado_en_otra_sala_se_considera_dato_inconsistente(self):
        equipo = self.libre.asignaciones_equipos.get().equipo
        self.bloque.equipo = equipo
        self.bloque.save(update_fields=['equipo'])
        salas = {s['id']: s for s in self.buscar().json()['consultorios']}
        sala = salas[self.libre.pk]
        self.assertEqual(sala['dias'][0]['estado'], 'libre')
        self.assertIn('Sin datos', sala['dias'][0]['aviso_equipo'])
        self.assertEqual(sala['dias'][1]['estado'], 'libre')
        self.assertEqual(sala['franjas'], [{'inicio': '14:00', 'fin': '17:00'}])

    def test_busqueda_y_alta_sin_equipo_mantienen_control_de_solapamientos(self):
        from django.urls import reverse

        busqueda = self.client.get(reverse('consultorios:pantalla_buscar_franjas'), self.datos)
        sala = next(s for s in busqueda.context['resultado']['consultorios'] if s['id'] == self.sin_equipo.pk)
        self.assertEqual(sala['estado'], 'libre')
        self.assertContains(busqueda, 'el equipo es informativo')
        destino = sala['franjas'][0]['crear_url']
        self.assertContains(self.client.get(destino), 'no se verifica su asignación ni compatibilidad')
        nuevo = User.objects.create_user(username='sin_equipo_qa', rol='medico_staff', perfil_completo=True)
        datos = {
            **self.datos, 'consultorio': self.sin_equipo.pk, 'tipo_titular': 'NOMINAL',
            'profesional_interno': nuevo.pk, 'tipo_actividad': 'ECO_GENERAL',
            'tipo_lista': 'LISTA_STAFF', 'prioridad_cobertura': 3, 'estado': EstadoBloque.ACTIVO,
        }
        guardado = self.client.post(destino, datos)
        self.assertEqual(guardado.status_code, 302)
        self.assertIsNone(BloqueHorario.objects.get(profesional_interno=nuevo).equipo_id)
        solapado = self.client.post(destino, datos)
        self.assertEqual(solapado.status_code, 200)
        self.assertTrue(solapado.context['form'].non_field_errors())
        sala = next(s for s in self.buscar().json()['consultorios'] if s['id'] == self.sin_equipo.pk)
        self.assertEqual(sala['estado'], 'bloqueado')
        self.assertTrue(sala['dias'][0]['motivos'])

    def test_agenda_sin_equipo_asignado_o_seleccionado_es_valida(self):
        bloque = BloqueHorario(
            consultorio=self.sin_equipo,
            profesional_interno=self.profesional,
            dia_semana=DiaSemana.VIERNES,
            hora_inicio=time(9),
            hora_fin=time(10),
            fecha_inicio_vigencia=date(2026, 12, 1),
        )

        bloque.full_clean()
        bloque.save()

        self.assertIsNone(bloque.equipo_id)
        self.assertFalse(self.sin_equipo.asignaciones_equipos.exists())

    def test_equipo_seleccionado_sin_asignacion_no_bloquea_alta(self):
        from django.urls import reverse

        equipo = EquipoImagen.objects.create(nombre='Equipo ficticio fuera de servicio',
                                             area=AreaServicio.OTRO, en_servicio=False)
        nuevo = User.objects.create_user(username='equipo_informativo_qa', rol='medico_staff', perfil_completo=True)
        respuesta = self.client.post(reverse('consultorios:bloque_crear'), {
            **self.datos, 'consultorio': self.sin_equipo.pk, 'tipo_titular': 'NOMINAL',
            'profesional_interno': nuevo.pk, 'equipo': equipo.pk, 'tipo_actividad': 'ECO_GENERAL',
            'tipo_lista': 'LISTA_STAFF', 'prioridad_cobertura': 3, 'estado': EstadoBloque.ACTIVO,
        })
        self.assertEqual(respuesta.status_code, 302)
        self.assertEqual(BloqueHorario.objects.get(profesional_interno=nuevo).equipo_id, equipo.pk)

    def test_guardar_rechaza_conflicto_fuera_del_horizonte_buscado(self):
        from django.urls import reverse

        BloqueHorario.objects.create(
            consultorio=self.libre, profesional_interno=self.profesional,
            dia_semana=DiaSemana.MARTES, hora_inicio=time(16), hora_fin=time(18),
            fecha_inicio_vigencia=date(2027, 4, 6),
        )
        datos = self.buscar(fecha_fin_vigencia='').json()
        sala = next(s for s in datos['consultorios'] if s['id'] == self.libre.pk)
        self.assertTrue(datos['truncado'])
        self.assertEqual(sala['estado'], 'libre')
        nuevo = User.objects.create_user(
            username='busqueda_nuevo', rol='medico_staff', perfil_completo=True,
        )
        respuesta = self.client.post(reverse('consultorios:bloque_crear'), {
            **self.datos, 'fecha_fin_vigencia': '', 'consultorio': self.libre.pk,
            'tipo_titular': 'NOMINAL', 'profesional_interno': nuevo.pk,
            'tipo_actividad': 'ECO_GENERAL', 'tipo_lista': 'LISTA_STAFF',
            'prioridad_cobertura': 3, 'estado': EstadoBloque.ACTIVO,
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.context['form'].non_field_errors())
        self.assertEqual(BloqueHorario.objects.count(), 2)

    def test_rechaza_referencia_invalida_y_usuarios_sin_permiso(self):
        respuesta = self.buscar(frecuencia='QUINCENAL', fecha_referencia_recurrencia='2026-12-16')
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn('fecha_referencia_recurrencia', respuesta.json()['errores'])
        self.client.force_login(User.objects.create_user(
            username='busqueda_residente', rol='medico_residente', perfil_completo=True,
        ))
        self.assertEqual(self.buscar().status_code, 403)


class ProfesionalExternoBloquesTest(TestCase):
    def setUp(self):
        self.gestor = User.objects.create_user(
            username='gestor_profesionales',
            perfil_completo=True,
            is_superuser=True,
        )
        self.consultorio = Consultorio.objects.create(nombre='Ficha profesional')
        self.profesional = ProfesionalExterno.objects.create(
            nombre='Mariana',
            apellido='Quiroga',
            matricula='FILTRO-001',
        )
        self.activo = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_externo=self.profesional,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(8),
            hora_fin=time(12),
            estado=EstadoBloque.ACTIVO,
        )
        self.finalizado = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_externo=self.profesional,
            dia_semana=DiaSemana.MARTES,
            hora_inicio=time(8),
            hora_fin=time(12),
            estado=EstadoBloque.FINALIZADO,
        )
        self.client.force_login(self.gestor)

    def test_lista_muestra_cantidad_y_acceso_a_grilla(self):
        from django.urls import reverse

        response = self.client.get(reverse('consultorios:profesionales_lista'))

        self.assertEqual(response.status_code, 200)
        profesional = response.context['profesionales'].get(pk=self.profesional.pk)
        self.assertEqual(profesional.total_bloques, 2)
        self.assertEqual(profesional.bloques_activos, 1)
        self.assertContains(response, 'profesional=externo%3A')

    def test_ficha_muestra_todos_los_bloques_relacionados(self):
        from django.urls import reverse

        response = self.client.get(
            reverse('consultorios:profesional_editar', args=[self.profesional.pk])
        )

        self.assertEqual(response.status_code, 200)
        self.assertQuerySetEqual(
            response.context['bloques_relacionados'],
            [self.activo, self.finalizado],
            ordered=False,
        )
        self.assertIn(
            f'profesional=externo%3A{self.profesional.pk}',
            response.context['url_grilla_profesional'],
        )


class DashboardOperativoTest(TestCase):
    def setUp(self):
        self.usuario = User.objects.create_user(
            username='resumen_operativo',
            first_name='Ada',
            last_name='Lovelace',
            perfil_completo=True,
            rol='medico_staff',
        )
        self.client.force_login(self.usuario)
        self.ahora = datetime(
            2026, 12, 7, 10, 0,
            tzinfo=timezone.get_current_timezone(),
        )

        self.ocupado = Consultorio.objects.create(nombre='Operativo ocupado')
        equipo_ocupado = EquipoImagen.objects.create(
            nombre='Equipo ocupado',
            area=AreaServicio.ECOGRAFIA,
        )
        AsignacionEquipoConsultorio.objects.create(
            consultorio=self.ocupado,
            equipo=equipo_ocupado,
            fecha_inicio=self.ahora.date(),
            es_permanente=True,
        )
        BloqueHorario.objects.create(
            consultorio=self.ocupado,
            profesional_interno=self.usuario,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(9),
            hora_fin=time(12),
            fecha_inicio_vigencia=date(2026, 12, 1),
        )

        self.libre = Consultorio.objects.create(nombre='Operativo libre')
        equipo_libre = EquipoImagen.objects.create(
            nombre='Equipo libre',
            area=AreaServicio.ECOGRAFIA,
        )
        AsignacionEquipoConsultorio.objects.create(
            consultorio=self.libre,
            equipo=equipo_libre,
            fecha_inicio=self.ahora.date(),
            es_permanente=True,
        )
        BloqueHorario.objects.create(
            consultorio=self.libre,
            profesional_interno=self.usuario,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(14),
            hora_fin=time(16),
            fecha_inicio_vigencia=date(2026, 12, 1),
        )

        self.mantenimiento = Consultorio.objects.create(nombre='Operativo mantenimiento')
        equipo_mantenimiento = EquipoImagen.objects.create(
            nombre='Equipo mantenimiento',
            area=AreaServicio.ECOGRAFIA,
            en_servicio=False,
        )
        AsignacionEquipoConsultorio.objects.create(
            consultorio=self.mantenimiento,
            equipo=equipo_mantenimiento,
            fecha_inicio=self.ahora.date(),
            es_permanente=True,
        )

    def test_resumen_clasifica_ocupado_libre_y_mantenimiento(self):
        resumen = obtener_disponibilidad_en_vivo(self.ahora)

        estados = {
            item['consultorio'].nombre: item['estado']
            for item in resumen['consultorios']
        }
        self.assertEqual(estados['Operativo ocupado'], 'OCUPADO')
        self.assertEqual(estados['Operativo libre'], 'LIBRE')
        self.assertEqual(estados['Operativo mantenimiento'], 'MANTENIMIENTO')
        self.assertEqual(resumen['ocupados'], 1)
        self.assertEqual(resumen['libres'], 1)
        self.assertEqual(resumen['sin_disponibilidad'], 1)

    def test_dashboard_muestra_resumen_en_vivo_y_totales(self):
        from django.urls import reverse
        from unittest.mock import patch

        with patch('consultorios.views.obtener_disponibilidad_en_vivo') as obtener:
            obtener.return_value = obtener_disponibilidad_en_vivo(self.ahora)
            response = self.client.get(reverse('consultorios:resumen'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Disponibilidad según agenda')
        self.assertContains(response, 'Actualizado el')
        self.assertContains(response, 'Agenda')

    def test_dashboard_muestra_el_proximo_turno_con_profesional_y_hora(self):
        from django.urls import reverse
        from unittest.mock import patch

        with patch('consultorios.views.obtener_disponibilidad_en_vivo') as obtener:
            obtener.return_value = obtener_disponibilidad_en_vivo(self.ahora)
            response = self.client.get(reverse('consultorios:resumen'))

        resumen = response.context['disponibilidad_actual']
        sala = next(
            item for item in resumen['consultorios']
            if item['consultorio'] == self.libre
        )
        self.assertEqual(sala['proximo_turno']['profesional'], 'Ada Lovelace')
        self.assertEqual(sala['proximo_turno']['hora_inicio'], time(14))
        self.assertContains(response, 'Próximo profesional')
        self.assertContains(response, '14:00')

    def test_equipo_asignado_en_el_futuro_no_habilita_la_sala(self):
        self.libre.asignaciones_equipos.update(
            fecha_inicio=self.ahora.date() + timedelta(days=1)
        )
        resumen = obtener_disponibilidad_en_vivo(self.ahora)
        sala = next(
            item for item in resumen['consultorios']
            if item['consultorio'] == self.libre
        )
        self.assertEqual(sala['estado'], 'SIN_EQUIPO')
        self.assertIsNone(sala['franja_utilizable'])

    def test_bloques_consecutivos_no_abren_un_hueco_ficticio(self):
        BloqueHorario.objects.create(
            consultorio=self.ocupado,
            profesional_interno=self.usuario,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(12),
            hora_fin=time(14),
            fecha_inicio_vigencia=date(2026, 12, 1),
        )

        resumen = obtener_disponibilidad_en_vivo(self.ahora)
        ocupado = next(
            item for item in resumen['consultorios']
            if item['consultorio'] == self.ocupado
        )

        self.assertEqual(ocupado['estado'], 'OCUPADO')
        self.assertEqual(ocupado['hora_fin_ocupacion'], time(14))
        self.assertEqual(ocupado['franja_utilizable'], (time(14), time(20)))

    def test_excepcion_y_recurrencia_fuera_de_semana_no_bloquean(self):
        from .models import ExcepcionBloque, FrecuenciaBloque

        ExcepcionBloque.objects.create(
            bloque=self.ocupado.bloques_horarios.get(),
            fecha=self.ahora.date(),
            creada_por=self.usuario,
        )
        BloqueHorario.objects.create(
            consultorio=self.ocupado,
            profesional_interno=self.usuario,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(10),
            hora_fin=time(12),
            fecha_inicio_vigencia=date(2026, 12, 1),
            frecuencia=FrecuenciaBloque.QUINCENAL,
            fecha_referencia_recurrencia=date(2026, 12, 14),
        )

        resumen = obtener_disponibilidad_en_vivo(self.ahora)
        sala = next(
            item for item in resumen['consultorios']
            if item['consultorio'] == self.ocupado
        )

        self.assertEqual(sala['estado'], 'LIBRE')
        self.assertEqual(sala['franja_utilizable'], (time(10), time(20)))

    def test_ausencia_sin_resolver_sigue_ocupando_y_no_expone_motivo(self):
        bloque = self.ocupado.bloques_horarios.get()
        ausencia = AusenciaCobertura.objects.create(
            bloque=bloque,
            fecha_ausencia=self.ahora.date(),
            profesional_ausente_interno=self.usuario,
            motivo=MotivoAusencia.LICENCIA,
            detalle_motivo='Detalle privado de prueba',
        )

        resumen = obtener_disponibilidad_en_vivo(self.ahora)
        ocupado = next(
            item for item in resumen['consultorios']
            if item['consultorio'] == self.ocupado
        )

        self.assertEqual(ocupado['estado'], 'OCUPADO')
        self.assertTrue(ocupado['ocupando'][0]['ausencia_pendiente'])
        self.assertNotIn('LICENCIA', str(ocupado['ocupando'][0]))
        self.assertNotIn('Detalle privado', str(ocupado['ocupando'][0]))
        self.assertNotEqual(ocupado['ocupando'][0]['url'], '')
        self.assertEqual(ausencia.estado, EstadoAusenciaCobertura.REPORTADA)

    def test_equipo_no_verificado_no_aparece_libre(self):
        equipo = self.libre.asignaciones_equipos.get().equipo
        equipo.area = AreaServicio.OTRO
        equipo.save(update_fields=['area'])

        resumen = obtener_disponibilidad_en_vivo(self.ahora)
        sala = next(
            item for item in resumen['consultorios']
            if item['consultorio'] == self.libre
        )

        self.assertEqual(sala['estado'], 'EQUIPO_INCIERTO')
        self.assertIsNone(sala['franja_utilizable'])

    def test_ausencia_confirmada_muestra_el_reemplazo_en_la_tarjeta(self):
        reemplazo = User.objects.create_user(
            username='reemplazo_dashboard',
            first_name='Rita',
            last_name='Reemplazo',
            rol='medico_residente',
            anio_residencia='R2',
            perfil_completo=True,
        )
        AusenciaCobertura.objects.create(
            bloque=self.ocupado.bloques_horarios.get(),
            fecha_ausencia=self.ahora.date(),
            profesional_ausente_interno=self.usuario,
            motivo=MotivoAusencia.LICENCIA,
            residente_asignado=reemplazo,
            estado=EstadoAusenciaCobertura.CONFIRMADA,
        )

        resumen = obtener_disponibilidad_en_vivo(self.ahora)
        ocupado = next(
            item for item in resumen['consultorios']
            if item['consultorio'] == self.ocupado
        )

        self.assertEqual(ocupado['ocupando'][0]['profesional'], 'Rita Reemplazo')
        self.assertTrue(ocupado['ocupando'][0]['reemplazo_confirmado'])

    def test_primera_franja_libre_saltea_bloques_y_reserva_exclusiva(self):
        BloqueHorario.objects.create(
            consultorio=self.ocupado,
            profesional_interno=self.usuario,
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(12),
            hora_fin=time(14),
            fecha_inicio_vigencia=date(2026, 12, 1),
        )
        SolicitudAgendaExtra.objects.create(
            solicitante=self.usuario,
            consultorio=self.ocupado,
            profesional_interno=self.usuario,
            fecha_solicitada=self.ahora.date(),
            hora_inicio=time(14),
            hora_fin=time(16),
            motivo='Reserva ficticia',
            estado=EstadoSolicitudExtra.APROBADA,
        )
        equipo_libre = self.libre.asignaciones_equipos.get().equipo
        equipo_libre.en_servicio = False
        equipo_libre.save(update_fields=['en_servicio'])

        resumen = obtener_disponibilidad_en_vivo(self.ahora)
        ocupado = next(
            item for item in resumen['consultorios']
            if item['consultorio'] == self.ocupado
        )

        self.assertEqual(ocupado['franja_utilizable'], (time(16), time(20)))
        self.assertEqual(resumen['resumen']['consultorio'], self.ocupado)
        self.assertEqual(resumen['resumen']['modo'], 'PROXIMA')
        self.assertEqual(resumen['resumen']['hora_inicio'], time(16))


class AgendaSemanalConsultorioTest(TestCase):
    def setUp(self):
        self.gestor = User.objects.create_user(
            username='gestor_agenda',
            perfil_completo=True,
            is_superuser=True,
        )
        self.consultorio = Consultorio.objects.create(nombre='Agenda FullCalendar')
        self.profesional = ProfesionalExterno.objects.create(
            nombre='María',
            apellido='Calendar',
            matricula='FC-001',
        )
        self.bloque = BloqueHorario.objects.create(
            consultorio=self.consultorio,
            profesional_externo=self.profesional,
            tipo_titular='R1',
            dia_semana=DiaSemana.LUNES,
            hora_inicio=time(8),
            hora_fin=time(12),
            fecha_inicio_vigencia=date(2026, 12, 1),
            fecha_fin_vigencia=date(2026, 12, 14),
        )
        self.client.force_login(self.gestor)

    def test_api_repite_bloque_dentro_de_vigencia_y_resalta_blando(self):
        from django.urls import reverse

        response = self.client.get(
            reverse('consultorios:agenda_consultorio_api', args=[self.consultorio.pk]),
            {'start': '2026-12-07', 'end': '2026-12-16'},
        )

        self.assertEqual(response.status_code, 200)
        eventos = response.json()
        self.assertEqual(len(eventos), 2)
        self.assertEqual(eventos[0]['start'], '2026-12-07T08:00:00')
        self.assertEqual(eventos[1]['start'], '2026-12-14T08:00:00')
        self.assertIn('agenda-bloque-blanda', eventos[0]['classNames'])
        self.assertEqual(eventos[0]['backgroundColor'], eventos[1]['backgroundColor'])
        self.assertTrue(eventos[0]['backgroundColor'].startswith('#'))

    def test_vista_conserva_fecha_y_filtro(self):
        from django.urls import reverse

        response = self.client.get(
            reverse('consultorios:agenda_consultorio', args=[self.consultorio.pk]),
            {
                'fecha': '2026-12-14',
                'profesional': f'externo:{self.profesional.pk}',
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['fecha_referencia'], date(2026, 12, 14))
        self.assertContains(response, 'timeGridWeek')
        self.assertContains(response, 'Hueco libre: crear bloque')
        self.assertContains(response, 'agenda-leyenda-profesionales')
        self.assertIn(
            f'profesional=externo%3A{self.profesional.pk}',
            response.context['url_grilla_retorno'],
        )


class FeriadosConsultoriosTest(TestCase):
    def setUp(self):
        from .models import CalendarioFeriados

        self.fecha = date(2026, 12, 7)
        self.sala = Consultorio.objects.create(nombre='Sala ficticia')
        self.usuario = User.objects.create_user(username='administrativa_feriados', rol='administrativo', perfil_completo=True)
        self.enterContext(self.settings(CONSULTORIOS_APROBADOR_RESIDENCIA_ID=self.usuario.pk))
        self.profesional = User.objects.create_user(username='profesional_feriados')
        self.bloque = BloqueHorario.objects.create(
            consultorio=self.sala, profesional_interno=self.profesional,
            dia_semana=0, hora_inicio=time(8), hora_fin=time(12),
            fecha_inicio_vigencia=self.fecha, frecuencia='QUINCENAL',
            fecha_referencia_recurrencia=self.fecha,
        )
        self.calendario = CalendarioFeriados.objects.create(
            anio=2026, actualizado=timezone.now(), proximo_intento=timezone.now() + timedelta(days=1),
            datos=[
                {'fecha': '2026-12-07', 'nombre': 'Feriado ficticio', 'tipo': 'Feriado nacional', 'no_laborable': False},
                {'fecha': '2026-12-08', 'nombre': 'No laborable ficticio', 'tipo': 'Día no laborable', 'no_laborable': True},
            ],
        )
        self.client.force_login(self.usuario)

    def test_api_feriados_agenda_comparte_calendario_y_respeta_rango(self):
        from unittest.mock import patch
        from django.urls import reverse

        self.calendario.advertencia = 'Calendario desactualizado'
        self.calendario.datos.append({
            'fecha': '2026-12-07', 'nombre': 'Otro día ficticio',
            'tipo': 'Día no laborable', 'no_laborable': True,
        })
        self.calendario.save(update_fields=['advertencia', 'datos'])
        with patch('consultorios.feriados.requests.get') as consulta:
            response = self.client.get(
                reverse('consultorios:feriados_agenda_api'),
                {'start': '2026-12-07', 'end': '2026-12-08'},
            )
        self.assertEqual(response.status_code, 200)
        datos = response.json()
        self.assertEqual([item['nombre'] for item in datos['feriados']], ['Feriado ficticio', 'Otro día ficticio'])
        self.assertEqual(datos['calendarios'][0]['advertencia'], 'Calendario desactualizado')
        self.assertTrue(datos['calendarios'][0]['disponible'])
        consulta.assert_not_called()

    def test_api_feriados_agenda_muestra_falta_de_datos_y_valida_rango(self):
        from unittest.mock import patch
        import requests
        from django.urls import reverse

        url = reverse('consultorios:feriados_agenda_api')
        with patch('consultorios.feriados.requests.get', side_effect=requests.ConnectionError('caída')):
            response = self.client.get(url, {'start': '2026-12-31', 'end': '2027-01-03'})
        self.assertEqual(response.status_code, 200)
        datos = response.json()
        self.assertEqual(datos['feriados'], [])
        self.assertEqual([item['anio'] for item in datos['calendarios']], [2026, 2027])
        self.assertFalse(datos['calendarios'][1]['disponible'])
        self.assertEqual(self.client.get(url, {'start': '2026-12-08', 'end': '2026-12-07'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'start': '2026-01-01', 'end': '2030-01-01'}).status_code, 400)

    def test_grilla_muestra_aviso_compacto_sin_ocultar_la_advertencia(self):
        from django.urls import reverse

        self.calendario.advertencia = 'No se pudo actualizar la fuente oficial.'
        self.calendario.save(update_fields=['advertencia'])
        response = self.client.get(reverse('consultorios:grilla_semanal'), {'fecha': self.fecha.isoformat()})
        self.assertContains(response, 'Feriados · cobertura CABA limitada')
        self.assertContains(response, 'Revisar calendario 2026')
        self.assertContains(response, self.calendario.advertencia)
        self.assertContains(response, 'Argentina.gob.ar')

    def test_grilla_mantener_y_cancelar_una_quincena(self):
        from django.urls import reverse
        from .models import ExcepcionBloque, TareaAgendaEGES
        from .services import eventos_agenda_consultorio

        grilla = reverse('consultorios:grilla_semanal')
        confirmar = reverse('consultorios:cancelar_ocurrencia_feriado', args=[self.bloque.pk])
        tareas = TareaAgendaEGES.objects.count()
        response = self.client.get(grilla, {'fecha': self.fecha.isoformat()})
        self.assertContains(response, 'Feriado ficticio')
        self.assertContains(response, 'No laborable ficticio')
        self.assertContains(response, 'Mantener agenda')
        self.assertContains(response, 'Cancelar solo ese día')
        self.assertEqual(ExcepcionBloque.objects.count(), 0)

        response = self.client.get(confirmar, {'fecha': self.fecha.isoformat()})
        self.assertContains(response, '07/12/2026')
        self.assertContains(response, 'Sala ficticia')
        self.assertContains(response, 'fas fa-calendar-times')
        self.assertContains(response, 'fas fa-arrow-left')
        self.assertEqual(ExcepcionBloque.objects.count(), 0)
        response = self.client.post(confirmar, {'fecha': self.fecha.isoformat()})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(ExcepcionBloque.objects.count(), 0)

        response = self.client.post(confirmar, {'fecha': self.fecha.isoformat(), 'confirmar': 'si'})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ExcepcionBloque.objects.count(), 1)
        self.assertEqual(TareaAgendaEGES.objects.count(), tareas)
        self.bloque.refresh_from_db()
        self.assertEqual(self.bloque.fecha_referencia_recurrencia, self.fecha)
        response = self.client.get(grilla, {'fecha': self.fecha.isoformat()})
        self.assertContains(response, 'Cancelado solo este día')
        siguiente = self.fecha + timedelta(days=14)
        response = self.client.get(grilla, {'fecha': siguiente.isoformat()})
        self.assertContains(response, 'profesional_feriados')
        self.assertNotContains(response, 'Cancelado solo este día')
        eventos = eventos_agenda_consultorio(self.sala, self.fecha, siguiente)
        self.assertEqual([evento['extendedProps']['cancelado'] for evento in eventos], [True, False])

        duplicado = BloqueHorario(
            consultorio=self.sala, profesional_interno=self.profesional, dia_semana=0,
            hora_inicio=time(8), hora_fin=time(12), fecha_inicio_vigencia=self.fecha,
            fecha_fin_vigencia=self.fecha,
        )
        with self.assertRaises(ValidationError):
            duplicado.full_clean()

    def test_cancelacion_requiere_permiso_y_fecha_verificada(self):
        from django.urls import reverse
        from .models import ExcepcionBloque

        url = reverse('consultorios:cancelar_ocurrencia_feriado', args=[self.bloque.pk])
        self.assertEqual(self.client.post(url, {'fecha': '2026-12-21', 'confirmar': 'si'}).status_code, 404)
        visitante = User.objects.create_user(username='visitante_feriados', rol='medico_residente', perfil_completo=True)
        self.client.force_login(visitante)
        self.assertEqual(self.client.post(url, {'fecha': self.fecha.isoformat(), 'confirmar': 'si'}).status_code, 403)
        self.assertEqual(ExcepcionBloque.objects.count(), 0)

    def test_fuente_caida_conserva_ultimo_calendario_y_limita_reintentos(self):
        from unittest.mock import patch
        import requests
        from .feriados import obtener_calendario

        self.calendario.proximo_intento = timezone.now() - timedelta(seconds=1)
        self.calendario.save(update_fields=['proximo_intento'])
        with patch('consultorios.feriados.requests.get', side_effect=requests.ConnectionError('caída')) as consulta:
            calendario = obtener_calendario(2026)
            self.assertEqual(calendario.datos[0]['nombre'], 'Feriado ficticio')
            self.assertIn('último calendario válido', calendario.advertencia)
            obtener_calendario(2026)
            consulta.assert_called_once()

    def test_fuente_caida_sin_calendario_no_inventa_fechas(self):
        from unittest.mock import patch
        import requests
        from .feriados import obtener_calendario

        with patch('consultorios.feriados.requests.get', side_effect=requests.ConnectionError('caída')):
            calendario = obtener_calendario(2027)
        self.assertIsNone(calendario.datos)
        self.assertIsNone(calendario.actualizado)
        self.assertIn('No se pudo actualizar', calendario.advertencia)

    def test_actualizacion_valida_persiste_y_formato_invalido_no_sobrescribe(self):
        from unittest.mock import Mock, patch
        from .feriados import obtener_calendario

        self.calendario.proximo_intento = timezone.now() - timedelta(seconds=1)
        self.calendario.save(update_fields=['proximo_intento'])
        item = {'item': {'name': 'Nuevo feriado', 'startDate': '2026-12-07',
                         'additionalProperty': {'value': 'inamovible'}, 'location': {'name': 'Argentina'}}}
        documento = {'temporalCoverage': '2026', 'mainEntity': {'itemListElement': [item], 'numberOfItems': 1}}
        respuesta = Mock()
        respuesta.json.return_value = documento
        with patch('consultorios.feriados.requests.get', return_value=respuesta):
            calendario = obtener_calendario(2026)
            self.assertEqual(calendario.datos[0]['nombre'], 'Nuevo feriado')
            calendario.proximo_intento = timezone.now() - timedelta(seconds=1)
            calendario.save(update_fields=['proximo_intento'])
            respuesta.json.return_value = {'mainEntity': {}}
            calendario = obtener_calendario(2026)
        self.assertEqual(calendario.datos[0]['nombre'], 'Nuevo feriado')
        self.assertIn('No se pudo actualizar', calendario.advertencia)

    def test_interpretacion_filtra_alcances_y_rechaza_datos_incompletos(self):
        from .feriados import interpretar_calendario

        def evento(nombre, fecha, tipo):
            return {'item': {'name': nombre, 'startDate': fecha, 'additionalProperty': {'value': tipo}, 'location': {'name': 'Argentina'}}}

        items = [
            evento('Nacional', '2026-12-07', 'inamovible'),
            evento('Visita de Su Santidad el Papa León XIV feriado en Córdoba y Ciudad Autónoma de Buenos Aires', '2026-12-08', 'especial'),
            evento('Visita de Su Santidad el Papa León XIV feriado en Provincia de Buenos Aires', '2026-12-09', 'especial'),
            evento('Alcance sin verificar', '2026-12-10', 'especial'),
            evento('Día no laborable turístico', '2026-12-11', 'turistico'),
        ]
        documento = {'temporalCoverage': '2026', 'mainEntity': {'itemListElement': items, 'numberOfItems': len(items)}}
        datos, incierto = interpretar_calendario(documento, 2026)
        self.assertEqual([item['fecha'] for item in datos], ['2026-12-07', '2026-12-08', '2026-12-11'])
        self.assertTrue(datos[-1]['no_laborable'])
        self.assertTrue(incierto)
        documento['mainEntity']['numberOfItems'] += 1
        with self.assertRaises(ValueError):
            interpretar_calendario(documento, 2026)


class FlujosAgustinaTest(TestCase):
    def test_busqueda_desde_resumen_sin_crear_bloque(self):
        from django.urls import reverse
        admin = User.objects.create_superuser(username='qa_buscar_franjas', password='test', perfil_completo=True)
        self.client.force_login(admin)
        url = reverse('consultorios:pantalla_buscar_franjas')
        self.assertContains(self.client.get(reverse('consultorios:resumen')), url)
        self.assertContains(self.client.get(url), 'La búsqueda no reserva')
        response = self.client.get(url, {
            'dia_semana': '1', 'hora_inicio': '14:00', 'hora_fin': '16:00',
            'fecha_inicio_vigencia': '2027-01-05', 'fecha_fin_vigencia': '2027-01-19',
            'frecuencia': 'QUINCENAL', 'fecha_referencia_recurrencia': '2027-01-05',
        })
        self.assertEqual(response.context['resultado']['fechas'], ['2027-01-05', '2027-01-19'])
        self.assertContains(response, 'type="date" name="fecha_inicio_vigencia" value="2027-01-05"')
        self.assertContains(response, 'type="time" name="hora_inicio" value="14:00"')
        self.assertContains(response, 'campo-referencia-quincenal')
        otra = self.client.get(url, {
            'dia_semana': '1', 'hora_inicio': '14:00', 'hora_fin': '16:00',
            'fecha_inicio_vigencia': '05/01/2027', 'fecha_fin_vigencia': '19/01/2027',
            'frecuencia': 'QUINCENAL', 'fecha_referencia_recurrencia': '05/01/2027',
        })
        self.assertEqual(otra.context['resultado']['fechas'], response.context['resultado']['fechas'])
        self.assertContains(otra, 'type="date" name="fecha_inicio_vigencia" value="2027-01-05"')
        self.assertEqual(BloqueHorario.objects.count(), 0)

    def test_elegir_franja_precarga_y_el_alta_externa_regresa_sin_crear_bloque(self):
        from urllib.parse import parse_qs, urlsplit
        from django.urls import reverse
        admin = User.objects.create_superuser(username='qa_franja_alta', password='test', perfil_completo=True)
        self.client.force_login(admin)
        sala = Consultorio.objects.create(nombre='QA franja')
        equipo = EquipoImagen.objects.create(nombre='Ecógrafo QA', area=AreaServicio.ECOGRAFIA)
        AsignacionEquipoConsultorio.objects.create(consultorio=sala, equipo=equipo, fecha_inicio=date(2027,1,5),
                                                  es_permanente=True)
        busqueda = self.client.get(reverse('consultorios:pantalla_buscar_franjas'), {
            'dia_semana':'1', 'hora_inicio':'14:00', 'hora_fin':'16:00', 'frecuencia':'QUINCENAL',
            'fecha_inicio_vigencia':'05/01/2027', 'fecha_fin_vigencia':'19/01/2027',
            'fecha_referencia_recurrencia':'05/01/2027',
        })
        resultado = busqueda.context['resultado']['consultorios'][0]
        self.assertEqual(resultado['estado'], 'libre')
        destino = resultado['franjas'][0]['crear_url']
        bloque = self.client.get(destino)
        self.assertEqual(bloque.context['next_url'], busqueda.wsgi_request.get_full_path())
        self.assertEqual(bloque.context['form'].initial['consultorio'], str(sala.pk))
        self.assertEqual(bloque.context['form'].initial['frecuencia'], 'QUINCENAL')
        self.assertEqual(bloque.context['form'].initial['fecha_fin_vigencia'], date(2027,1,19))
        self.assertEqual(bloque.context['form'].initial['fecha_referencia_recurrencia'], date(2027,1,5))
        alta = self.client.get(bloque.context['alta_externa_url'])
        vuelta = self.client.post(reverse('consultorios:profesional_nuevo'), {
            'volver_bloque':alta.context['volver_bloque'], 'nombre':'Valeria', 'apellido':'QA',
            'matricula':'QA-FRANJA-1', 'categoria':CategoriaProfesionalExterno.STAFF_EXTERNO,
            'esta_activo':'on',
        })
        self.assertEqual(vuelta.status_code, 302)
        datos = parse_qs(urlsplit(vuelta.url).query)
        externo = ProfesionalExterno.objects.get(matricula='QA-FRANJA-1')
        self.assertEqual(datos['profesional_externo'], [str(externo.pk)])
        self.assertEqual(datos['fecha_fin_vigencia'], ['2027-01-19'])
        formulario_vuelto = self.client.get(vuelta.url)
        self.assertEqual(formulario_vuelto.context['form'].initial['profesional_externo'], externo.pk)
        self.assertEqual(formulario_vuelto.context['next_url'], busqueda.wsgi_request.get_full_path())
        self.assertEqual(BloqueHorario.objects.count(), 0)

    def test_filtro_multiple_y_franja_anonima_de_residentes(self):
        from django.urls import reverse
        sala = Consultorio.objects.create(nombre='QA filtros')
        dia = date(2027, 1, 4)
        ids = []
        bloque_ids = []
        for n in (8, 9, 10):
            u = User.objects.create_user(username=f'qa_filtro_{n}', perfil_completo=True)
            ids.append(f'usuario:{u.pk}')
            b = BloqueHorario.objects.create(consultorio=sala, profesional_interno=u, dia_semana=0,
                hora_inicio=time(n), hora_fin=time(n+1), fecha_inicio_vigencia=dia)
            bloque_ids.append(b.pk)
        grupo = BloqueHorario.objects.create(consultorio=sala, tipo_titular='R2', dia_semana=0,
            hora_inicio=time(11), hora_fin=time(12), fecha_inicio_vigencia=dia)
        self.client.force_login(u)
        url = reverse('consultorios:grilla_semanal')
        response = self.client.get(url, {'fecha': dia, 'profesional': ids[:2], 'libres': '1'})
        self.assertEqual([b.pk for b in response.context['grilla'][0]['dias'][0]['bloques']], bloque_ids[:2])
        self.assertFalse(response.context['mostrar_libres'])
        response = self.client.get(url, {'fecha': dia, 'residentes': '1'})
        self.assertEqual([b.pk for b in response.context['grilla'][0]['dias'][0]['bloques']], [grupo.pk])


class CircuitoAusenciasAdministracionTest(TestCase):
    def setUp(self):
        from .models import TipoActividad
        self.admin = User.objects.create_user(username='qa_administracion', rol='administrativo', perfil_completo=True)
        from django.contrib.auth.models import Group
        from .permisos import GRUPO_ADMIN_CONSULTORIOS
        self.admin.groups.add(Group.objects.get(name=GRUPO_ADMIN_CONSULTORIOS))
        self.titular = User.objects.create_user(username='qa_sofia', rol='medico_staff', perfil_completo=True)
        self.juan = User.objects.create_user(username='qa_juan', rol='medico_staff', perfil_completo=True, first_name='Juan')
        self.sala = Consultorio.objects.create(nombre='Sala original')
        self.bloque = BloqueHorario.objects.create(
            consultorio=self.sala, profesional_interno=self.titular, dia_semana=1,
            hora_inicio=time(14), hora_fin=time(17), fecha_inicio_vigencia=date(2027,1,5),
            tipo_actividad=TipoActividad.ECO_DOPPLER, permite_cobertura_residente=False,
        )
        self.ausencias = [
            AusenciaCobertura.objects.create(
                bloque=self.bloque, fecha_ausencia=date(2027,1,dia), fecha_fin_ausencia=date(2027,1,20),
                profesional_ausente_interno=self.titular, reportado_por=self.admin, motivo=MotivoAusencia.LICENCIA,
            ) for dia in (5, 12, 19)
        ]
        self.client.force_login(self.admin)

    def test_formularios_resolucion_conservan_campos_y_acciones_por_estado(self):
        from django.urls import reverse
        ausencia = self.ausencias[0]
        resolver = reverse('consultorios:resolver_ausencia', args=[ausencia.pk])
        pendiente = self.client.get(resolver)
        self.assertContains(pendiente, reverse('consultorios:confirmar_cobertura_profesional', args=[ausencia.pk]))
        self.assertContains(pendiente, 'name="practica_verificada" value="1" required')
        self.assertContains(pendiente, reverse('consultorios:cerrar_sin_cobertura', args=[ausencia.pk]))
        self.assertContains(pendiente, 'name="eges_registrado" value="1" required')

        ausencia.estado = EstadoAusenciaCobertura.SIN_COBERTURA
        ausencia.save(update_fields=['estado'])
        cerrada = self.client.get(resolver)
        self.assertContains(cerrada, 'Otra práctica, solo en esta fecha')
        self.assertContains(cerrada, 'name="detalle_practica" maxlength="120" minlength="3" required')
        self.assertContains(cerrada, 'name="accion" value="ofrecer"')

        ausencia.practica_alternativa = 'ECO_GENERAL'
        ausencia.detalle_practica_alternativa = 'Ecografía general'
        ausencia.save(update_fields=['practica_alternativa', 'detalle_practica_alternativa'])
        ofrecida = self.client.get(resolver)
        self.assertContains(ofrecida, 'name="profesional" required')
        self.assertContains(ofrecida, 'name="accion" value="asignar"')
        self.assertContains(ofrecida, 'name="accion" value="retirar"')

    def test_reemplazo_staff_dos_fechas_eges_y_una_pendiente(self):
        from django.urls import reverse
        from .models import TareaAgendaEGES, EstadoTareaEGES
        from .services import estados_ausencias_en_periodo
        a,b,c = self.ausencias
        url = reverse('consultorios:confirmar_cobertura_profesional', args=[a.pk])
        self.assertContains(self.client.get(reverse('consultorios:resolver_ausencia', args=[a.pk])), 'Elegir profesional')
        r = self.client.post(url, {'ausencias':[a.pk,c.pk], 'profesional':f'interno:{self.juan.pk}',
                                   'practica_verificada':'1', 'eges_registrado':'1'})
        self.assertIn('#bloque-', r.url)
        a.refresh_from_db(); b.refresh_from_db(); c.refresh_from_db()
        self.assertEqual([a.reemplazo_interno_id, b.reemplazo_interno_id, c.reemplazo_interno_id],
                         [self.juan.pk,None,self.juan.pk])
        self.assertEqual(b.estado, EstadoAusenciaCobertura.REPORTADA)
        self.assertEqual(TareaAgendaEGES.objects.filter(estado=EstadoTareaEGES.EJECUTADO,
                                                        profesional_interno=self.juan).count(),2)
        est = estados_ausencias_en_periodo(a.fecha_ausencia, c.fecha_ausencia)
        self.assertEqual(est[(self.bloque.pk, c.fecha_ausencia)]['cubridor'], 'Juan')

    def test_no_aplica_lote_si_una_fecha_tiene_cruce(self):
        from django.urls import reverse
        b,c = self.ausencias[1:]
        sala = Consultorio.objects.create(nombre='Otro trabajo')
        BloqueHorario.objects.create(consultorio=sala, profesional_interno=self.juan, dia_semana=1,
            hora_inicio=time(14),hora_fin=time(16),fecha_inicio_vigencia=c.fecha_ausencia)
        self.client.post(reverse('consultorios:confirmar_cobertura_profesional', args=[b.pk]), {
            'ausencias':[b.pk,c.pk], 'profesional':f'interno:{self.juan.pk}', 'practica_verificada':'1'})
        self.assertFalse(AusenciaCobertura.objects.filter(reemplazo_interno=self.juan).exists())

    def test_reutilizacion_tiene_agenda_y_tarea_separadas(self):
        from django.urls import reverse
        from .models import TareaAgendaEGES, AccionEGES, EstadoTareaEGES
        from .services import estados_ausencias_en_periodo
        a = self.ausencias[0]
        cerrar = reverse('consultorios:cerrar_sin_cobertura', args=[a.pk])
        url = reverse('consultorios:reutilizar_franja_ausencia', args=[a.pk])
        params = {'accion':'ofrecer', 'practica':'ECO_GENERAL', 'detalle_practica':'Ecografía general', 'recursos_verificados':'1'}
        self.client.post(cerrar, {'eges_registrado':'1'})
        self.client.post(url, params)
        a.refresh_from_db()
        self.assertEqual(a.practica_alternativa, '')
        equipo = EquipoImagen.objects.create(nombre='Eco operativo', area=AreaServicio.ECOGRAFIA)
        AsignacionEquipoConsultorio.objects.create(consultorio=self.sala,equipo=equipo,
            fecha_inicio=a.fecha_ausencia, es_permanente=True)
        self.client.post(url, params)
        self.assertContains(self.client.get(reverse('consultorios:grilla_semanal'), {'fecha':a.fecha_ausencia}),
            'Disponible para otra práctica')
        self.assertFalse(SolicitudAgendaExtra.objects.exists())
        r = self.client.post(url, {'accion':'asignar', 'profesional':f'interno:{self.juan.pk}', 'recursos_verificados':'1'})
        self.assertIn('#bloque-', r.url)
        a.refresh_from_db()
        self.assertEqual(a.estado, EstadoAusenciaCobertura.SIN_COBERTURA)
        self.assertEqual(a.agenda_alternativa.estado, EstadoSolicitudExtra.APROBADA)
        self.assertEqual(a.agenda_alternativa.fecha_solicitada, a.fecha_ausencia)
        self.assertEqual(TareaAgendaEGES.objects.filter(fecha_afectada=a.fecha_ausencia, accion=AccionEGES.HABILITAR,
            estado=EstadoTareaEGES.PENDIENTE, profesional_interno=self.juan).count(), 1)
        est = estados_ausencias_en_periodo(a.fecha_ausencia,a.fecha_ausencia)[(a.bloque_id,a.fecha_ausencia)]
        self.assertEqual(est['alternativa_confirmada'], 'Juan')
        self.assertEqual(est['cubridor'], '')


class PerfilesConsultoriosTest(TestCase):
    def setUp(self):
        from django.urls import reverse
        from django.contrib.auth.models import Group
        from .permisos import GRUPO_ADMIN_CONSULTORIOS, GRUPO_REGISTRO_CONSULTORIOS
        self.reverse = reverse
        self.grupo = Group.objects.get(name=GRUPO_ADMIN_CONSULTORIOS)
        self.registro = Group.objects.get(name=GRUPO_REGISTRO_CONSULTORIOS)

    def test_registro_aprobacion_y_revocacion_por_grupo(self):
        registro = self.reverse('consultorios:registro_consultorios')
        self.assertContains(self.client.get(registro), 'Registro para Consultorios')
        r = self.client.post(registro, {
            'username':'agustina_qa', 'email':'agustina-qa@example.test', 'first_name':'Agustina', 'last_name':'Demo',
            'password1':'QA-Reg-2026_9758', 'password2':'QA-Reg-2026_9758',
            'rol':'jefe_servicio', 'is_superuser':'on',
        })
        self.assertEqual(r.status_code, 302)
        u = User.objects.get(username='agustina_qa')
        self.assertIsNone(u.rol)
        self.assertFalse(u.is_superuser)
        self.assertFalse(u.is_staff)
        self.assertTrue(u.groups.filter(pk=self.registro.pk).exists())
        self.assertTrue(self.client.login(username='agustina_qa', password='QA-Reg-2026_9758'))
        self.assertRedirects(self.client.get('/'), self.reverse('consultorios:dashboard'))
        self.assertContains(self.client.get(self.reverse('consultorios:dashboard')), 'Solo lectura')
        self.assertEqual(self.client.get(self.reverse('consultorios:grilla_semanal')).status_code,200)
        self.assertEqual(self.client.get(self.reverse('consultorios:bloque_crear')).status_code,403)
        self.assertEqual(self.client.get(self.reverse('liquidacion:portal_inicio')).status_code,403)
        self.assertEqual(self.client.get(self.reverse('accounts:completar_perfil')).status_code,403)
        u.groups.add(self.grupo)
        self.assertRedirects(self.client.get('/'), self.reverse('consultorios:dashboard'))
        pag = self.client.get(self.reverse('consultorios:dashboard'))
        self.assertContains(pag, 'Operación de consultorios')
        self.assertContains(self.client.get(self.reverse('consultorios:resumen')), 'Buscar franjas')
        self.assertContains(pag, 'Guía de trabajo')
        for url in ('bandeja_eges','solicitudes_extra_lista','guia_administracion'):
            self.assertEqual(self.client.get(self.reverse(f'consultorios:{url}')).status_code,200)
        for url in (self.reverse('liquidacion:portal_inicio'), self.reverse('equipos:equipos_lista'), '/admin/', self.reverse('consultorios:consultorio_nuevo'),
                    self.reverse('consultorios:solicitud_extra_nueva'), self.reverse('accounts:editar_perfil'),
                    self.reverse('consultorios:bloque_crear'), self.reverse('consultorios:profesional_nuevo')):
            self.assertEqual(self.client.get(url).status_code,403)
        self.assertEqual(self.client.post(self.reverse('consultorios:bloque_eliminar',args=[1])).status_code,403)
        u.groups.remove(self.grupo)
        self.assertRedirects(self.client.get('/'), self.reverse('consultorios:dashboard'))
        self.assertEqual(self.client.get(self.reverse('consultorios:bandeja_eges')).status_code,403)

    def test_rol_administrativo_autoseleccionado_queda_pendiente(self):
        u = User.objects.create_user(username='registro_general_qa', perfil_completo=False)
        self.client.force_login(u)
        respuesta = self.client.post(self.reverse('accounts:completar_perfil'), {'rol': 'administrativo'})
        self.assertRedirects(respuesta, self.reverse('consultorios:dashboard'))
        u.refresh_from_db()
        self.assertIsNone(u.rol)
        self.assertTrue(u.groups.filter(pk=self.registro.pk).exists())
        self.assertFalse(u.groups.filter(pk=self.grupo.pk).exists())
        self.assertContains(self.client.get(self.reverse('consultorios:dashboard')), 'Solo lectura')
        self.assertEqual(self.client.get(self.reverse('consultorios:ausencias_historial')).status_code, 403)
        self.assertEqual(self.client.get(self.reverse('liquidacion:portal_inicio')).status_code, 403)

    def test_residente_consulta_agendas_sin_gestionar(self):
        u = User.objects.create_user(username='residente_qa_permisos',rol='medico_residente',perfil_completo=True)
        self.client.force_login(u)
        for url in ('dashboard','grilla_semanal','lista'):
            self.assertEqual(self.client.get(self.reverse(f'consultorios:{url}')).status_code,200)
        for url in ('bloque_crear','solicitud_extra_nueva','ausencias_historial','bandeja_eges','profesionales_lista'):
            self.assertEqual(self.client.get(self.reverse(f'consultorios:{url}')).status_code,403)

    def test_rol_administrativo_sin_grupo_no_edita_consultorios(self):
        u = User.objects.create_user(username='admin_legado_qa',rol='administrativo',perfil_completo=True)
        self.client.force_login(u)
        self.assertEqual(self.client.get(self.reverse('consultorios:consultorio_nuevo')).status_code,403)
        self.assertNotContains(self.client.get(self.reverse('consultorios:dashboard')), 'Guía de trabajo')
