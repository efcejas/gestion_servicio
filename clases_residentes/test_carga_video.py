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
