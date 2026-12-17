from datetime import date, time
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import (
    AccionEGES, AusenciaCobertura, BloqueHorario, Consultorio,
    EstadoAusenciaCobertura, EstadoTareaEGES, TareaAgendaEGES,
)


class BandejasPendientesTest(TestCase):
    hoy = date(2026, 12, 14)
    ayer = date(2026, 12, 7)
    despues = date(2026, 12, 21)

    def setUp(self):
        user = get_user_model()
        self.supervisor = user.objects.create_user(username="supervisor", is_superuser=True, perfil_completo=True)
        self.recepcion = user.objects.create_user(username="recepcion", rol="administrativo", perfil_completo=True)
        from django.contrib.auth.models import Group
        from .permisos import GRUPO_ADMIN_CONSULTORIOS
        self.recepcion.groups.add(Group.objects.get(name=GRUPO_ADMIN_CONSULTORIOS))
        self.medico = user.objects.create_user(username="medico", rol="medico_staff", perfil_completo=True)
        self.sala = Consultorio.objects.create(nombre="IM Demo")
        self.bloque = BloqueHorario.objects.create(
            consultorio=self.sala, profesional_interno=self.medico, dia_semana=0,
            fecha_inicio_vigencia=self.ayer, hora_inicio=time(14), hora_fin=time(17),
        )
        self.client.force_login(self.supervisor)

    def ausencia(self, fecha):
        return AusenciaCobertura.objects.create(
            bloque=self.bloque, profesional_ausente_interno=self.medico, fecha_ausencia=fecha,
        )

    def url(self, nombre, *args):
        return reverse(f"consultorios:{nombre}", args=args)

    @patch("consultorios.views.timezone.localdate", return_value=hoy)
    def test_prioridad_por_fecha_y_enlace_a_tarea_pasada_abre_seccion(self, _):
        prox, hoy, pasado = [self.ausencia(d) for d in (self.despues, self.hoy, self.ayer)]
        registro = self.client.get(self.url("ausencias_pendientes"))
        self.assertEqual(
            [s["items"] for s in registro.context["secciones"]], [[hoy], [prox], [pasado]],
        )
        self.assertTrue(registro.context["secciones"][-1]["plegada"])
        auto = TareaAgendaEGES.objects.get(fecha_afectada=self.ayer)
        manual = TareaAgendaEGES.objects.create(consultorio=self.sala, accion=AccionEGES.REASIGNAR)
        r = self.client.get(self.url("bandeja_eges"), {"tarea": auto.pk})
        self.assertEqual([s["titulo"] for s in r.context["secciones"]],
                         ["Hoy", "Próximos", "Sin fecha operativa", "Fechas pasadas sin resolver"])
        self.assertEqual(r.context["secciones"][2]["items"], [manual])
        self.assertTrue(r.context["secciones"][-1]["abierta"])

    def test_archivo_reversible_no_resuelve_ni_ejecuta_y_actualiza_contadores(self):
        viejo, real = [self.ausencia(d) for d in (self.ayer, self.hoy)]
        tarea = TareaAgendaEGES.objects.get(fecha_afectada=self.ayer)
        archivo_a = self.url("archivo_prueba", "ausencia", viejo.pk)
        archivo_t = self.url("archivo_prueba", "eges", tarea.pk)
        antes = TareaAgendaEGES.objects.count()
        self.assertEqual(self.client.get(archivo_a).status_code, 405)
        self.assertRedirects(self.client.post(archivo_a, {"operacion": "archivar"}), self.url("ausencias_pendientes"))
        self.assertRedirects(self.client.post(archivo_t, {"operacion": "archivar"}), self.url("bandeja_eges"))
        r = self.client.get(self.url("ausencias_pendientes"))
        self.assertEqual(r.context["ausencias"], [real])
        self.assertEqual(r.context["ausencias_pendientes_count"], 1)
        b = self.client.get(self.url("bandeja_eges"))
        self.assertNotIn(tarea, b.context["tareas"])
        self.assertEqual(b.context["tareas_eges_pendientes"], antes - 1)
        self.assertContains(self.client.get(self.url("ausencias_historial"), {"estado": "ARCHIVO_PRUEBA"}),
                            "Restaurar a pendientes")
        self.assertContains(self.client.get(self.url("historial_eges")), "No ejecutada en EGeS")
        viejo.refresh_from_db()
        tarea.refresh_from_db()
        self.assertEqual(viejo.estado, EstadoAusenciaCobertura.REPORTADA)
        self.assertEqual(tarea.estado, EstadoTareaEGES.PENDIENTE)
        self.assertIsNone(tarea.fecha_ejecucion)
        self.assertEqual(tarea.archivado_prueba_por, self.supervisor)
        self.assertEqual(viejo.archivado_prueba_por, self.supervisor)
        self.assertEqual(TareaAgendaEGES.objects.count(), antes)
        self.client.post(archivo_t, {"operacion": "restaurar"})
        self.client.post(archivo_a, {"operacion": "restaurar"})
        self.assertIn(viejo, self.client.get(self.url("ausencias_pendientes")).context["ausencias"])
        self.assertIn(tarea, self.client.get(self.url("bandeja_eges")).context["tareas"])

    def test_administrativo_no_puede_archivar_ni_ejecutar_tarea_archivada(self):
        viejo = self.ausencia(self.ayer)
        tarea = TareaAgendaEGES.objects.get(fecha_afectada=self.ayer)
        archivo = self.url("archivo_prueba", "eges", tarea.pk)
        self.client.force_login(self.recepcion)
        self.assertEqual(self.client.post(archivo, {"operacion": "archivar"}).status_code, 403)
        self.assertEqual(self.client.post(self.url("archivo_prueba", "ausencia", viejo.pk),
                                          {"operacion": "archivar"}).status_code, 403)
        self.assertNotContains(self.client.get(self.url("bandeja_eges")), "Archivar como prueba")
        self.client.force_login(self.supervisor)
        self.client.post(archivo, {"operacion": "archivar"})
        self.client.force_login(self.recepcion)
        self.client.post(self.url("tarea_eges_ejecutada", tarea.pk), {"accion_vista": tarea.accion})
        tarea.refresh_from_db()
        self.assertEqual(tarea.estado, EstadoTareaEGES.PENDIENTE)

    def test_archivo_en_lote_solo_casillas_marcadas_en_ambas_bandejas(self):
        elegidas = [self.ausencia(d) for d in (self.ayer, self.despues)]
        sin_tocar = self.ausencia(self.hoy)
        vista = self.client.get(self.url("ausencias_pendientes"))
        self.assertContains(vista, 'name="seleccion"', count=3)
        self.assertContains(vista, 'Archivar seleccionados como prueba')
        self.assertRedirects(self.client.post(self.url("archivo_prueba_lote", "ausencia"),
                                              {"seleccion": [a.pk for a in elegidas]}),
                             self.url("ausencias_pendientes"))
        self.assertEqual(set(AusenciaCobertura.objects.filter(archivado_prueba_por=self.supervisor)
                             .values_list("pk", flat=True)), {a.pk for a in elegidas})
        sin_tocar.refresh_from_db()
        self.assertIsNone(sin_tocar.archivado_prueba_en)
        tareas = list(TareaAgendaEGES.objects.filter(fecha_afectada__in=[a.fecha_ausencia for a in elegidas]))
        self.assertRedirects(self.client.post(self.url("archivo_prueba_lote", "eges"),
                                              {"seleccion": [t.pk for t in tareas]}),
                             self.url("bandeja_eges"))
        self.assertEqual(set(TareaAgendaEGES.objects.filter(archivado_prueba_por=self.supervisor,
                                                           estado=EstadoTareaEGES.PENDIENTE)
                             .values_list("pk", flat=True)), {t.pk for t in tareas})
        self.assertFalse(TareaAgendaEGES.objects.filter(
            fecha_afectada=self.hoy, archivado_prueba_en__isnull=False).exists())

    def test_archivo_lote_rechaza_seleccion_vacia_desactualizada_y_sin_permiso(self):
        vigente = self.ausencia(self.hoy)
        cerrada = self.ausencia(self.ayer)
        AusenciaCobertura.objects.filter(pk=cerrada.pk).update(estado=EstadoAusenciaCobertura.CANCELADA)
        url = self.url("archivo_prueba_lote", "ausencia")
        self.assertEqual(self.client.get(url).status_code, 405)
        for seleccion in ([], [vigente.pk, cerrada.pk], [vigente.pk, "otro"]):
            self.assertRedirects(self.client.post(url, {"seleccion": seleccion}), self.url("ausencias_pendientes"))
        vigente.refresh_from_db()
        self.assertIsNone(vigente.archivado_prueba_en)
        self.client.force_login(self.recepcion)
        self.assertNotContains(self.client.get(self.url("ausencias_pendientes")), 'name="seleccion"')
        self.assertEqual(self.client.post(url, {"seleccion": [vigente.pk]}).status_code, 403)
