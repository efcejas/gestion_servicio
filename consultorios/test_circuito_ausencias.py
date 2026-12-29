from datetime import date, time, timedelta
from unittest.mock import patch
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from control_guardias.models import AsignacionGuardia, AusenciaResidente, ConfiguracionTipoGuardia, RotacionExterna

from .models import (
    AccionEGES, AusenciaCobertura, BloqueHorario, Consultorio, EstadoAusenciaCobertura,
    EstadoTareaEGES, ExcepcionBloque, FrecuenciaBloque, ProfesionalExterno, TareaAgendaEGES,
)
from .services import sugerir_cobertura
from .permisos import GRUPO_ADMIN_CONSULTORIOS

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

    def test_propone_por_anio_incluye_rotacion_y_excluye_guardia_publicada(self):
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
        usuarios = [c['usuario'] for c in elegibles]
        self.assertCountEqual(usuarios, [self.residente, rotante])
        self.assertNotIn(r3, usuarios)
        self.assertNotIn(de_guardia, usuarios)


class ReporteAusenciaProfesionalTest(TestCase):
    fecha = date(2027, 1, 4)

    def setUp(self):
        self.jefe = User.objects.create_user(username='jefe_demo', is_superuser=True, perfil_completo=True)
        self.medico = User.objects.create_user(username='medico_demo', rol='medico_staff', perfil_completo=True)
        self.sala = Consultorio.objects.create(nombre='Sala Demo')
        self.bloque = BloqueHorario.objects.create(
            consultorio=self.sala, profesional_interno=self.medico, dia_semana=0,
            fecha_inicio_vigencia=self.fecha, hora_inicio=time(8), hora_fin=time(10),
            frecuencia=FrecuenciaBloque.QUINCENAL, fecha_referencia_recurrencia=self.fecha,
            permite_cobertura_residente=False,
        )
        self.url = reverse('consultorios:reportar_ausencia_profesional')
        self.client.force_login(self.jefe)
        self.datos = {
            'profesional': f'interno:{self.medico.pk}', 'fecha_ausencia': self.fecha.isoformat(),
            'fecha_fin_ausencia': '', 'motivo': 'LICENCIA', 'detalle_motivo': '',
        }

    def _previa(self, **cambios):
        datos = {**self.datos, **cambios}
        return self.client.post(self.url, {**datos, 'accion': 'previsualizar'})

    def _confirmar(self, previa, **cambios):
        return self.client.post(self.url, {
            **self.datos, **cambios, 'accion': 'confirmar', 'vista_previa': previa.context['vista_previa'],
        })

    def test_formulario_marca_ausencias_y_exige_seleccionar_profesional(self):
        respuesta = self.client.get(self.url)
        ausencias = reverse('consultorios:ausencias_pendientes')
        profesionales = reverse('consultorios:profesionales_lista')
        self.assertContains(respuesta, 'Profesional y período')
        for campo in ('profesional', 'fecha_ausencia', 'fecha_fin_ausencia', 'motivo', 'detalle_motivo'):
            self.assertContains(respuesta, f'for="id_{campo}"', count=1)
            self.assertContains(respuesta, f'name="{campo}"', count=1)
        self.assertContains(respuesta, 'name="csrfmiddlewaretoken"')
        self.assertContains(respuesta, f'href="{ausencias}"\n           class="subnav-link active"')
        self.assertNotContains(respuesta, f'href="{profesionales}"\n           class="subnav-link active"')
        respuesta = self._previa(profesional='')
        self.assertFormError(respuesta.context['form'], 'profesional', 'Este campo es obligatorio.')
        self.assertContains(respuesta, 'Este campo es obligatorio.')
        self.assertFalse(AusenciaCobertura.objects.exists())

    @patch('consultorios.views.feriados_en_periodo', return_value=([], []))
    def test_grilla_precarga_bloque_y_fecha_y_confirma_en_bandeja(self, _feriados):
        grilla = self.client.get(reverse('consultorios:grilla_semanal'), {'fecha': self.fecha})
        enlace = f'{self.url}?bloque={self.bloque.pk}&amp;fecha={self.fecha.isoformat()}'
        self.assertContains(grilla, enlace)
        url = f'{self.url}?bloque={self.bloque.pk}&fecha={self.fecha.isoformat()}'
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.context['form']['profesional'].value(), f'interno:{self.medico.pk}')
        self.assertEqual(respuesta.context['form']['fecha_ausencia'].value(), self.fecha)
        self.assertContains(respuesta, 'Bloque desde el que iniciás el reporte')
        self.assertContains(respuesta, 'Sin cobertura por residente')
        previa = self.client.post(url, {**self.datos, 'accion': 'previsualizar'})
        self.assertContains(previa, 'confirmá al final para ir a Ausencias')
        respuesta = self.client.post(url, {
            **self.datos, 'accion': 'confirmar', 'vista_previa': previa.context['vista_previa'],
        })
        self.assertRedirects(respuesta, reverse('consultorios:ausencias_pendientes'))
        self.assertTrue(AusenciaCobertura.objects.filter(bloque=self.bloque, fecha_ausencia=self.fecha).exists())

    @patch('consultorios.views.feriados_en_periodo', return_value=([], []))
    def test_grilla_administrativa_conserva_su_formulario_actual(self, _feriados):
        administrativa = User.objects.create_user(username='admin_demo', perfil_completo=True)
        administrativa.groups.add(Group.objects.get(name=GRUPO_ADMIN_CONSULTORIOS))
        self.client.force_login(administrativa)
        grilla = self.client.get(reverse('consultorios:grilla_semanal'), {'fecha': self.fecha})
        anterior = reverse('consultorios:reportar_ausencia', args=[self.bloque.pk])
        self.assertContains(grilla, f'{anterior}?fecha={self.fecha.isoformat()}')
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_origen_externo_y_profesional_inactivo(self):
        externo = ProfesionalExterno.objects.create(nombre='Luis', apellido='Prueba', matricula='DEMO-456')
        self.bloque.profesional_interno = None
        self.bloque.profesional_externo = externo
        self.bloque.save()
        parametros = {'bloque': self.bloque.pk, 'fecha': self.fecha.isoformat()}
        respuesta = self.client.get(self.url, parametros)
        self.assertEqual(respuesta.context['form']['profesional'].value(), f'externo:{externo.pk}')
        externo.esta_activo = False
        externo.save()
        respuesta = self.client.get(self.url, parametros)
        anterior = reverse('consultorios:reportar_ausencia', args=[self.bloque.pk])
        self.assertRedirects(respuesta, f'{anterior}?fecha={self.fecha.isoformat()}')

    def test_origen_invalido_no_precarga_otra_agenda(self):
        for parametros in (
            {'bloque': 'incorrecto', 'fecha': self.fecha.isoformat()},
            {'bloque': self.bloque.pk, 'fecha': 'incorrecta'},
        ):
            with self.subTest(parametros=parametros):
                self.assertEqual(self.client.get(self.url, parametros).status_code, 404)
        self.assertFalse(AusenciaCobertura.objects.exists())

    def test_volver_conserva_filtros_de_grilla_y_rechaza_destino_externo(self):
        parametros = {'bloque': self.bloque.pk, 'fecha': self.fecha.isoformat()}
        grilla = reverse('consultorios:grilla_semanal')
        destino = f'{grilla}?fecha={self.fecha.isoformat()}&profesional=usuario%3A{self.medico.pk}'
        respuesta = self.client.get(self.url, {**parametros, 'next': destino})
        self.assertEqual(respuesta.context['volver_url'], destino)
        respuesta = self.client.get(self.url, {**parametros, 'next': 'https://ejemplo.invalid/'})
        self.assertEqual(respuesta.context['volver_url'], f'{grilla}?fecha={self.fecha.isoformat()}')

    def test_profesionales_activos_ofrecen_reporte_solo_a_jefatura(self):
        externo = ProfesionalExterno.objects.create(nombre='Ana', apellido='Prueba', matricula='DEMO-123')
        inactivo = User.objects.create_user(username='inactivo_demo', rol='medico_staff', is_active=False)
        lista = reverse('consultorios:profesionales_lista')
        respuesta = self.client.get(lista, {'activos': '0'})
        self.assertContains(respuesta, f'profesional=interno%3A{self.medico.pk}')
        self.assertContains(respuesta, f'profesional=externo%3A{externo.pk}')
        self.assertNotContains(respuesta, f'profesional=interno%3A{inactivo.pk}')
        self.assertContains(respuesta, 'next=/consultorios/profesionales/%3Factivos%3D0')
        ficha = self.client.get(reverse('consultorios:profesional_editar', args=[externo.pk]))
        self.assertContains(ficha, f'profesional=externo%3A{externo.pk}')
        administrativa = User.objects.create_user(username='admin_lista', perfil_completo=True)
        administrativa.groups.add(Group.objects.get(name=GRUPO_ADMIN_CONSULTORIOS))
        self.client.force_login(administrativa)
        respuesta = self.client.get(lista)
        self.assertNotContains(respuesta, 'Con cuenta en el sistema')
        self.assertNotContains(respuesta, 'Reportar ausencia')

    def test_busqueda_y_estado_aplican_a_ambas_secciones_sin_fusionar(self):
        sin_agenda = User.objects.create_user(
            username='sin_agenda', first_name='Ana', last_name='Pérez',
            rol='medico_staff', perfil_completo=True,
        )
        externo = ProfesionalExterno.objects.create(nombre='Ana', apellido='Pérez', matricula='DEMO-125')
        inactivo = User.objects.create_user(
            username='inactivo_ana', first_name='Ana', last_name='Pérez',
            rol='medico_staff', is_active=False,
        )
        lista = reverse('consultorios:profesionales_lista')
        respuesta = self.client.get(lista, {'q': 'Pérez, Ana'})
        self.assertEqual(list(respuesta.context['internos']), [sin_agenda])
        self.assertEqual(list(respuesta.context['profesionales']), [externo])
        self.assertContains(respuesta, 'Con cuenta en el sistema')
        self.assertContains(respuesta, 'Sin cuenta en el sistema')
        self.assertContains(respuesta, f'profesional=interno%3A{sin_agenda.pk}')
        self.assertContains(respuesta, f'profesional=externo%3A{externo.pk}')
        self.assertNotContains(respuesta, f'profesional=usuario%3A{sin_agenda.pk}')
        self.assertContains(respuesta, 'Sin bloques activos para filtrar en grilla')
        respuesta = self.client.get(lista, {'q': 'Ana Pérez', 'activos': '0'})
        self.assertCountEqual(respuesta.context['internos'], [sin_agenda, inactivo])
        self.assertContains(respuesta, 'Inactivo')
        self.assertNotContains(respuesta, f'profesional=interno%3A{inactivo.pk}')

    def test_lista_incluye_temporales_y_no_duplica_conteo_nominal(self):
        residente = User.objects.create_user(
            username='residente_lista', rol='medico_residente', anio_residencia='R2', perfil_completo=True,
        )
        BloqueHorario.objects.create(
            consultorio=self.sala, profesional_interno=residente, dia_semana=0,
            fecha_inicio_vigencia=self.fecha, hora_inicio=time(11), hora_fin=time(12),
        )
        for hora in (13, 14):
            BloqueHorario.objects.create(
                consultorio=self.sala, profesional_asignado_temporal=residente, tipo_titular='R2',
                dia_semana=0, fecha_inicio_vigencia=self.fecha,
                hora_inicio=time(hora), hora_fin=time(hora + 1),
            )
        respuesta = self.client.get(reverse('consultorios:profesionales_lista'), {'q': 'residente_lista'})
        resultado = respuesta.context['internos'].get(pk=residente.pk)
        self.assertEqual(resultado.total_bloques, 1)
        self.assertEqual(resultado.bloques_temporales_activos, 2)
        self.assertContains(respuesta, 'Asignaciones temporales activas: 2')
        self.assertContains(respuesta, f'profesional=usuario%3A{residente.pk}')

    def test_busqueda_invalida_muestra_error_y_sin_coincidencias_no_ofrece_acciones(self):
        lista = reverse('consultorios:profesionales_lista')
        respuesta = self.client.get(lista, {'q': 'x' * 101})
        self.assertContains(respuesta, 'Asegúrese de que este valor tenga como máximo 100 caracteres')
        self.assertFalse(respuesta.context['internos'].exists())
        respuesta = self.client.get(lista, {'q': 'sin coincidencia'})
        self.assertContains(respuesta, 'No se encontraron profesionales con cuenta')
        self.assertContains(respuesta, 'No se encontraron profesionales sin cuenta')

    def test_ficha_conserva_filtros_y_rechaza_retornos_ajenos(self):
        externo = ProfesionalExterno.objects.create(nombre='Ana', apellido='Prueba', matricula='DEMO-126')
        lista = reverse('consultorios:profesionales_lista')
        destino = f'{lista}?q=Ana&activos=0'
        ficha = reverse('consultorios:profesional_editar', args=[externo.pk])
        url = f'{ficha}?{urlencode({"next": destino})}'
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.context['volver_url'], destino)
        self.assertContains(respuesta, 'Sin bloques activos para filtrar en grilla')
        self.assertNotContains(respuesta, 'Ver distribución en grilla')
        datos = {'nombre': 'Ana', 'apellido': 'Prueba', 'matricula': 'DEMO-126',
                 'categoria': 'STAFF_EXT', 'esta_activo': 'on'}
        self.assertRedirects(self.client.post(url, datos), destino)
        respuesta = self.client.get(ficha, {'next': 'https://ejemplo.invalid/'})
        self.assertEqual(respuesta.context['volver_url'], lista)
        respuesta = self.client.get(ficha, {'next': reverse('consultorios:dashboard')})
        self.assertEqual(respuesta.context['volver_url'], lista)

    def test_retorno_y_precarga_desde_profesionales_se_conservan_en_previa(self):
        externo = ProfesionalExterno.objects.create(nombre='Ana', apellido='Prueba', matricula='DEMO-124')
        lista = f"{reverse('consultorios:profesionales_lista')}?activos=0"
        ficha = reverse('consultorios:profesional_editar', args=[externo.pk])
        for profesional, destino, texto in (
            (f'interno:{self.medico.pk}', lista, 'Volver a profesionales'),
            (f'externo:{externo.pk}', ficha, 'Volver a la ficha'),
        ):
            with self.subTest(destino=destino):
                url = f'{self.url}?{urlencode({"profesional": profesional, "next": destino})}'
                respuesta = self.client.get(url)
                self.assertEqual(respuesta.context['form']['profesional'].value(), profesional)
                self.assertIsNone(respuesta.context['form']['fecha_ausencia'].value())
                self.assertEqual(respuesta.context['volver_url'], destino)
                self.assertContains(respuesta, texto)
                previa = self.client.post(url, {**self.datos, 'profesional': profesional, 'accion': 'previsualizar'})
                self.assertEqual(previa.context['volver_url'], destino)
                self.assertContains(previa, texto)
        self.assertFalse(AusenciaCobertura.objects.exists())

    def test_confirmar_desde_profesionales_abre_bandeja(self):
        destino = reverse('consultorios:profesionales_lista')
        parametros = {'profesional': f'interno:{self.medico.pk}', 'next': destino}
        url = f'{self.url}?{urlencode(parametros)}'
        previa = self.client.post(url, {**self.datos, 'accion': 'previsualizar'})
        confirmacion = self.client.post(url, {
            **self.datos, 'accion': 'confirmar', 'vista_previa': previa.context['vista_previa'],
        })
        self.assertRedirects(confirmacion, reverse('consultorios:ausencias_pendientes'))
        self.assertTrue(AusenciaCobertura.objects.filter(bloque=self.bloque).exists())

    def test_retorno_desde_ausencias_y_destinos_no_permitidos(self):
        bandeja = reverse('consultorios:ausencias_pendientes')
        destino = f'{bandeja}?vista=prueba'
        respuesta = self.client.get(self.url, {'next': destino})
        self.assertEqual(respuesta.context['volver_url'], destino)
        self.assertContains(respuesta, 'Volver a ausencias')
        for destino_inseguro in ('https://ejemplo.invalid/', reverse('consultorios:dashboard')):
            with self.subTest(destino=destino_inseguro):
                respuesta = self.client.get(self.url, {'next': destino_inseguro})
                self.assertEqual(respuesta.context['volver_url'], bandeja)
        self.assertEqual(self.client.get(self.url, {'profesional': 'interno:999999'}).status_code, 404)

    def test_un_dia_incluye_todas_las_agendas_y_no_guarda_hasta_confirmar(self):
        BloqueHorario.objects.create(
            consultorio=self.sala, profesional_interno=self.medico, dia_semana=0,
            fecha_inicio_vigencia=self.fecha, hora_inicio=time(11), hora_fin=time(12),
            permite_cobertura_residente=False,
        )
        previa = self._previa()
        self.assertEqual(len(previa.context['filas']), 2)
        self.assertFalse(AusenciaCobertura.objects.exists())
        self.assertRedirects(self._confirmar(previa), reverse('consultorios:ausencias_pendientes'))
        self.assertEqual(AusenciaCobertura.objects.count(), 2)
        self.assertEqual(TareaAgendaEGES.objects.filter(fecha_afectada=self.fecha, accion=AccionEGES.DESHABILITAR).count(), 2)

    def test_rango_explica_alternancia_cancelacion_y_registra_ocurrencias(self):
        ExcepcionBloque.objects.create(bloque=self.bloque, fecha=self.fecha + timedelta(days=14), creada_por=self.jefe)
        fin = (self.fecha + timedelta(days=28)).isoformat()
        previa = self._previa(fecha_fin_ausencia=fin)
        self.assertContains(previa, 'Alternancia quincenal')
        self.assertContains(previa, 'Cancelada')
        self._confirmar(previa, fecha_fin_ausencia=fin)
        self.assertCountEqual(AusenciaCobertura.objects.values_list('fecha_ausencia', flat=True),
                              [self.fecha, self.fecha + timedelta(days=28)])

    def test_sin_agenda_no_permite_confirmar(self):
        previa = self._previa(fecha_ausencia='2027-01-05')
        self.assertContains(previa, 'No hay agendas vigentes')
        self.assertNotContains(previa, 'Confirmar ausencia')
        self._confirmar(previa, fecha_ausencia='2027-01-05')
        self.assertFalse(AusenciaCobertura.objects.exists())

    def test_cambio_despues_de_previa_obliga_a_revisar(self):
        previa = self._previa()
        ExcepcionBloque.objects.create(bloque=self.bloque, fecha=self.fecha, creada_por=self.jefe)
        respuesta = self._confirmar(previa)
        self.assertContains(respuesta, 'La vista previa cambió o venció')
        self.assertFalse(AusenciaCobertura.objects.exists())

    def test_confirmacion_sin_previa_o_con_datos_modificados_no_guarda(self):
        respuesta = self.client.post(self.url, {**self.datos, 'accion': 'confirmar'})
        self.assertContains(respuesta, 'La vista previa cambió o venció')
        previa = self._previa()
        respuesta = self._confirmar(previa, motivo='OTRO')
        self.assertContains(respuesta, 'La vista previa cambió o venció')
        self.assertFalse(AusenciaCobertura.objects.exists())

    def test_externo_y_permiso(self):
        externo = ProfesionalExterno.objects.create(nombre='Ana', apellido='Ejemplo', matricula='DEMO-123')
        self.bloque.profesional_interno = None
        self.bloque.profesional_externo = externo
        self.bloque.save()
        profesional = f'externo:{externo.pk}'
        previa = self._previa(profesional=profesional)
        self._confirmar(previa, profesional=profesional)
        self.assertEqual(AusenciaCobertura.objects.get().profesional_ausente_externo, externo)
        self.client.force_login(self.medico)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_asignacion_temporal_bloquea_confirmacion(self):
        BloqueHorario.objects.create(
            consultorio=self.sala, profesional_asignado_temporal=self.medico, dia_semana=0,
            fecha_inicio_vigencia=self.fecha, hora_inicio=time(12), hora_fin=time(13),
            tipo_titular='R2', permite_cobertura_residente=False,
        )
        previa = self._previa()
        self.assertContains(previa, 'asignación temporal')
        self.assertNotContains(previa, 'Confirmar ausencia')
        self._confirmar(previa)
        self.assertFalse(AusenciaCobertura.objects.exists())
