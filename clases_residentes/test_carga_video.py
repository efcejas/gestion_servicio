from unittest.mock import patch

from cloudinary import CloudinaryResource
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase

from .forms import ClaseResidenteForm
from .models import ClaseResidente


class CargaVideoFormTests(SimpleTestCase):
    def datos(self, **kwargs):
        return {'titulo': 'Clase de prueba', 'categoria': 'rm',
                'fecha_clase': '2026-12-16', **kwargs}

    def test_video_sin_referencia_muestra_error(self):
        form = ClaseResidenteForm(self.datos(modo_material='video'))
        self.assertFalse(form.is_valid())
        self.assertIn('esperá que termine', form.errors['archivo_video_public_id'][0])

    def test_video_confirmado_reemplaza_documento_existente(self):
        clase = ClaseResidente(pk=1, archivo='presentacion.pdf')
        form = ClaseResidenteForm(self.datos(modo_material='video', archivo_video_public_id='clases_residentes/videos/prueba'), instance=clase)
        self.assertTrue(form.is_valid(), form.errors)
        clase = form.save(commit=False)
        self.assertEqual(clase.tipo_archivo, 'video')
        self.assertEqual(clase.archivo_video.resource_type, 'video')
        self.assertFalse(clase.archivo)

    def test_documento_y_video_nuevos_requieren_elegir_uno(self):
        form = ClaseResidenteForm(self.datos(modo_material='video', archivo_video_public_id='prueba'), files={'archivo': SimpleUploadedFile('prueba.pdf', b'PDF')})
        self.assertFalse(form.is_valid())
        self.assertIn('no los dos', form.errors['archivo_video_public_id'][0])

    def test_documento_opcional_no_regresa(self):
        form = ClaseResidenteForm(self.datos(modo_material='documento'))
        self.assertTrue(form.is_valid(), form.errors)


class ArchivoVideoTests(SimpleTestCase):
    def test_cloudinary_video_no_necesita_documento_para_reproducirse(self):
        recurso = CloudinaryResource('clases_residentes/videos/prueba', resource_type='video')
        clase = ClaseResidente(archivo_video=recurso, tipo_archivo='video')
        self.assertFalse(clase.archivo)
        self.assertTrue(clase.tiene_archivo())
        self.assertTrue(clase.es_video())
        self.assertEqual(clase.get_mime_type(), 'video/mp4')
        with patch.object(recurso, 'build_url', return_value='https://example.com/prueba.mp4') as construir:
            self.assertEqual(clase.get_archivo_url_publico(), 'https://example.com/prueba.mp4')
            construir.assert_called_once_with(secure=True, format='mp4', video_codec='h264', audio_codec='aac')

    def test_video_legacy_conserva_tipo_y_mime(self):
        clase = ClaseResidente(archivo='anterior.webm')
        self.assertTrue(clase.tiene_archivo())
        self.assertTrue(clase.es_video())
        self.assertEqual(clase.get_mime_type(), 'video/webm')

    def test_documento_no_es_video(self):
        clase = ClaseResidente(archivo='presentacion.pdf')
        self.assertTrue(clase.tiene_archivo())
        self.assertFalse(clase.es_video())
        self.assertEqual(clase.get_mime_type(), 'application/pdf')
