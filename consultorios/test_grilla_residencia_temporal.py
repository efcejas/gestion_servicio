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
        self.assertContains(respuesta, 'timeline-activa')
        self.assertContains(respuesta, '--timeline-height:744.000px')
        self.assertContains(respuesta, '--slot-y:372.000px;--slot-h:124.000px')
        self.assertContains(respuesta, 'style="--marca-y:372.000px">14:00</span>')
        html = respuesta.content.decode()
        self.assertIn('consultorios-timeline.css', html.split('</head>', 1)[0])
        self.assertContains(respuesta, 'Proponer bloque')
        self.assertContains(respuesta, 'Huecos visibles para residencia')
        self.assertContains(respuesta, 'Los bloques ocultos por el filtro también cuentan como ocupados.')
        self.assertNotContains(respuesta, 'Ocultar huecos de agenda')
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

    def test_control_de_huecos_refleja_la_vista_y_el_filtro_profesional(self):
        usuarios = get_user_model()
        jefe = usuarios.objects.create_superuser(username='qa_huecos_jefe', password='prueba')
        profesional = usuarios.objects.create_user(username='qa_huecos_medico')
        sala = Consultorio.objects.create(nombre='Sala huecos QA')
        fecha = timezone.localdate() + timedelta(days=3)
        BloqueHorario.objects.create(
            consultorio=sala, profesional_interno=profesional, dia_semana=fecha.weekday(),
            fecha_inicio_vigencia=fecha, hora_inicio=time(10), hora_fin=time(12),
        )
        self.client.force_login(jefe)
        url = reverse('consultorios:grilla_semanal')
        inicial = self.client.get(url, {'fecha': fecha.isoformat(), 'consultorio': sala.pk})
        self.assertContains(inicial, 'Mostrar huecos de agenda (08–20)')
        self.assertContains(inicial, 'no confirman disponibilidad de la sala ni del equipo')
        self.assertRegex(inicial.content.decode(), r'<a [^>]+><i class="fas fa-calendar-times fa-fw mr-1" aria-hidden="true"></i> Reportar ausencia</a>')
        self.assertRegex(inicial.content.decode(), r'<a [^>]+><i class="fas fa-copy fa-fw mr-1" aria-hidden="true"></i> Duplicar bloque</a>')
        visibles = self.client.get(inicial.context['url_mostrar_libres'])
        self.assertContains(visibles, 'Ocultar huecos de agenda')
        self.assertEqual(visibles.context['consultorio_filtro'], sala)
        ocultos = self.client.get(visibles.context['url_ocultar_libres'])
        self.assertFalse(ocultos.context['mostrar_libres'])
        self.assertContains(ocultos, 'Mostrar huecos de agenda (08–20)')
        filtrada = self.client.get(url, {
            'fecha': fecha.isoformat(), 'consultorio': sala.pk,
            'profesional': f'usuario:{profesional.pk}', 'libres': '1',
        })
        self.assertFalse(filtrada.context['mostrar_libres'])
        self.assertContains(filtrada, 'Huecos no disponibles en esta vista filtrada')
        self.assertNotContains(filtrada, 'Mostrar huecos de agenda (08–20)')

    def test_cabecera_conserva_dia_completo_y_abreviatura_accesible(self):
        usuario = get_user_model().objects.create_superuser(
            username='grilla_movil_qa', password='prueba',
        )
        Consultorio.objects.create(nombre='Consultorio ficticio de nombre largo')
        self.client.force_login(usuario)
        respuesta = self.client.get(reverse('consultorios:grilla_semanal'), {'fecha': '2026-12-20'})
        self.assertContains(respuesta, '<span class="grilla-dia-largo">Domingo</span>')
        self.assertContains(respuesta, '<span class="grilla-dia-corto" aria-hidden="true">Dom</span>')
        self.assertContains(respuesta, '<span>Consultorio ficticio de nombre largo</span>')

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

    def test_estado_y_quien_cubre_son_visibles_con_el_emergente_cerrado(self):
        import re
        from unittest.mock import patch

        usuario = get_user_model().objects.create_superuser(
            username='qa_grilla_estados', password=None, perfil_completo=True,
        )
        sala = Consultorio.objects.create(nombre='IM10 estados QA')
        fecha = timezone.localdate() + timedelta(days=2)
        bloques = [
            BloqueHorario.objects.create(
                consultorio=sala, dia_semana=fecha.weekday(), fecha_inicio_vigencia=fecha,
                tipo_titular='R2', hora_inicio=time(hora), hora_fin=time(hora, 20),
                frecuencia='QUINCENAL', fecha_referencia_recurrencia=fecha, permite_cobertura_residente=True,
            )
            for hora in (10, 11, 12)
        ]
        estados = {
            (bloques[0].pk, fecha): {'etiqueta': 'Ausente'},
            (bloques[1].pk, fecha): {'etiqueta': 'Cobertura confirmada', 'cubridor': 'Profesional de cobertura QA'},
            (bloques[2].pk, fecha): {'etiqueta': 'Sin cobertura', 'cerrada_sin_cobertura': True},
        }
        self.client.force_login(usuario)
        with patch('consultorios.views.feriados_en_periodo', return_value=([], [])), patch(
            'consultorios.views.estados_ausencias_en_periodo', return_value=estados,
        ):
            respuesta = self.client.get(reverse('consultorios:grilla_semanal'), {'fecha': fecha.isoformat()})
        self.assertEqual(respuesta.status_code, 200)
        html = respuesta.content.decode()
        resumenes = re.findall(r'<summary id="bloque-\d+"\s+class="timeline-resumen.*?</summary>', html, flags=re.S)
        self.assertEqual(len(resumenes), 3)
        self.assertIn('timeline-estado-reemplazo', resumenes[0])
        self.assertIn('>Requiere reemplazo</span>', resumenes[0])
        self.assertIn('timeline-estado-cobertura', resumenes[1])
        self.assertIn('>Cobertura confirmada</span>', resumenes[1])
        self.assertIn('>Profesional de cobertura QA</span>', resumenes[1])
        self.assertIn('>Sin cobertura</span>', resumenes[2])
        self.assertIn('>Blanda</span>', resumenes[1])
        self.assertIn('>Cada 15 días</span>', resumenes[1])
        self.assertIn('>Admite cobertura por residente</span>', resumenes[1])
        paneles = re.findall(r'<div class="timeline-acciones">(.*?)</div>', html, flags=re.S)
        self.assertEqual(len(paneles), 3)
        self.assertTrue(all('Editar' in panel for panel in paneles))
        self.assertTrue(all('timeline-nombre' not in panel and 'Cobertura confirmada' not in panel
                            and 'Blanda' not in panel for panel in paneles))
        lectura = get_user_model().objects.create_user(
            username='qa_grilla_lectura', rol='medico_staff', perfil_completo=True,
        )
        self.client.force_login(lectura)
        with patch('consultorios.views.feriados_en_periodo', return_value=([], [])), patch(
            'consultorios.views.estados_ausencias_en_periodo', return_value=estados,
        ):
            respuesta = self.client.get(reverse('consultorios:grilla_semanal'), {'fecha': fecha.isoformat()})
        self.assertContains(respuesta, 'Profesional de cobertura QA')
        self.assertNotContains(respuesta, '<div class="timeline-acciones">')
        self.assertIn('timeline-profesional-punto', resumenes[1])
        self.assertLess(resumenes[1].index('class="timeline-nombre"'),
                        resumenes[1].index('class="timeline-hora"'))
        self.assertLess(resumenes[1].index('class="timeline-hora"'),
                        resumenes[1].index('class="timeline-indicador"'))
