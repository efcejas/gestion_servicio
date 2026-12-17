from datetime import time, timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import BloqueHorario, Consultorio
from .permisos import GRUPO_REFERENTE_CONSULTORIOS


@override_settings(STORAGES={
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
})
class GrillaResidenciaTemporalTest(TestCase):
    def test_franjas_libres_no_ignoran_una_agenda_oculta(self):
        usuarios = get_user_model()
        referente = usuarios.objects.create_user(
            username='grilla_ref_qa', rol='medico_residente', anio_residencia='R4', perfil_completo=True,
        )
        referente.groups.add(Group.objects.get(name=GRUPO_REFERENTE_CONSULTORIOS))
        planta = usuarios.objects.create_user(username='grilla_planta_qa', rol='administrativo')
        sala = Consultorio.objects.create(nombre='Grilla QA')
        fecha = timezone.localdate() + timedelta(days=5)
        comun = dict(consultorio=sala, dia_semana=fecha.weekday(), fecha_inicio_vigencia=fecha)
        BloqueHorario.objects.create(
            profesional_interno=planta, hora_inicio=time(10), hora_fin=time(12), **comun,
        )
        BloqueHorario.objects.create(
            tipo_titular='R2', hora_inicio=time(14), hora_fin=time(16), **comun,
        )
        self.client.force_login(referente)
        respuesta = self.client.get(reverse('consultorios:grilla_semanal'), {
            'fecha': fecha.isoformat(), 'residentes': '1',
        })
        self.assertContains(respuesta, 'consultorios-timeline.js')
        self.assertContains(respuesta, 'data-timeline-slot')
        self.assertContains(respuesta, 'Proponer bloque')
        celda = respuesta.context['grilla'][0]['dias'][fecha.weekday()]
        items = celda['items_temporales']
        self.assertEqual([item['tipo'] for item in items], [
            'libre', 'ocupado', 'libre', 'bloque', 'libre',
        ])
        self.assertEqual(celda['fecha_iso'], fecha.isoformat())
        self.assertEqual(
            [(i['hora_inicio'], i['hora_fin']) for i in items if i['tipo'] == 'libre'],
            [(time(8), time(10)), (time(12), time(14)), (time(16), time(20))],
        )

    def test_filtrar_sala_preserva_semana_opciones_y_color_sin_cambiar_bloques(self):
        from urllib.parse import parse_qs, urlsplit
        from unittest.mock import patch

        usuarios = get_user_model()
        ref = usuarios.objects.create_user(
            username='qa_sala_ref', rol='medico_residente', anio_residencia='R4', perfil_completo=True,
        )
        ref.groups.add(Group.objects.get(name=GRUPO_REFERENTE_CONSULTORIOS))
        sala_a = Consultorio.objects.create(nombre='IM10 filtro QA')
        sala_b = Consultorio.objects.create(nombre='IM14 filtro QA')
        fecha = timezone.localdate() + timedelta(days=5)
        profesional = usuarios.objects.create_user(username='qa_sala_r2', rol='medico_residente', anio_residencia='R2')
        for sala, inicio, fin in ((sala_a, 10, 12), (sala_b, 12, 14)):
            BloqueHorario.objects.bulk_create([BloqueHorario(
                consultorio=sala, profesional_interno=profesional, dia_semana=fecha.weekday(),
                fecha_inicio_vigencia=fecha, hora_inicio=time(inicio), hora_fin=time(fin),
            )])
        self.client.force_login(ref)
        url = reverse('consultorios:grilla_semanal')
        args = {'fecha': fecha.isoformat(), 'residentes': '1', 'libres': '1'}
        with patch('consultorios.views.feriados_en_periodo', return_value=([], [])):
            todas = self.client.get(url, args)
            seleccion = self.client.get(url, {**args, 'consultorio': str(sala_b.pk)})
            invalida = self.client.get(url, {**args, 'consultorio': 'no-es-un-consultorio'})
            valor_prof = next(iter(todas.context['profesionales_disponibles']))[0]
            con_prof = self.client.get(url, {**args, 'consultorio': sala_b.pk, 'profesional': valor_prof})
        salas_todas = {fila['consultorio'].pk: fila for fila in todas.context['grilla']}
        self.assertEqual(set(salas_todas), {sala_a.pk, sala_b.pk})
        self.assertNotEqual(salas_todas[sala_a.pk]['sala_color'], salas_todas[sala_b.pk]['sala_color'])
        self.assertEqual(seleccion.context['consultorio_filtro'], sala_b)
        self.assertEqual([fila['consultorio'] for fila in seleccion.context['grilla']], [sala_b])
        self.assertEqual(seleccion.context['consultorios_disponibles'], [sala_a, sala_b])
        self.assertEqual(len(invalida.context['grilla']), 2)
        self.assertIsNone(invalida.context['consultorio_filtro'])
        fila_elegida = seleccion.context['grilla'][0]
        self.assertEqual(fila_elegida['sala_color'], salas_todas[sala_b.pk]['sala_color'])
        elegidos = fila_elegida['dias'][fecha.weekday()]['bloques']
        visibles = salas_todas[sala_b.pk]['dias'][fecha.weekday()]['bloques']
        self.assertEqual([(b.pk, b.color_bg, b.color_dot) for b in elegidos],
                         [(b.pk, b.color_bg, b.color_dot) for b in visibles])
        self.assertContains(seleccion, f'<option value="{sala_b.pk}" selected>')
        self.assertContains(seleccion, f'timeline-sala-color-{fila_elegida["sala_color"]}')
        for nombre in ('url_semana_anterior', 'url_semana_siguiente', 'url_semana_actual',
                       'url_mostrar_libres', 'url_ocultar_libres', 'url_limpiar_filtro'):
            contenido = parse_qs(urlsplit(seleccion.context[nombre]).query)
            self.assertEqual(contenido['consultorio'], [str(sala_b.pk)], nombre)
            if nombre != 'url_limpiar_filtro':
                self.assertEqual(contenido['residentes'], ['1'], nombre)
        self.assertEqual(
            parse_qs(urlsplit(con_prof.context['url_semana_siguiente']).query)['profesional'],
            [valor_prof],
        )
        self.assertEqual(BloqueHorario.objects.count(), 2)
