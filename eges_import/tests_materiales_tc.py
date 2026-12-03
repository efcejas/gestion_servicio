"""Inventario TC informado por el usuario: insumos, no producción clínica."""
from io import BytesIO

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import SimpleTestCase, TestCase
from openpyxl import Workbook

from .models import EgesRow, ImportBatch
from .services import preparar_excel_eges, procesar_excel_eges
from .services_netterm import clasificar_fila_netterm


MATERIALES_TC = [
    ('XENETIX (100ml)', '3009083/0'),
    ('XENETIX 300 (50ml)', '3009084/0'),
    ('IOPAMIRON 370', '3008205/0'),
    ('MEGLUMINA,DIATRIZOATO+ASOC. ORAL/RECTAL', '3009172/0'),
    ('DIFENHIDRAMINA', '3008338/0'),
    ('DEXAMETASONA EV', '3008409/0'),
    ('ISOSORBIDA DINITRATO', '3008849/0'),
    ('DILTIAZEM', '3008977/0'),
    ('PROPRANOLOL CLORHIDRATO INY IV', '3008469/0'),
    ('SOL. FISIOLOGICA-EXPANSION-NEBULIZAR', '3006136/0'),
    ('SOL.FISIOLOGICA 250cc', '3006820/0'),
    ('LLAVE DE 3 VIAS\u00a0 E-151', '3000571/0'),
    ('ABBOCATH-20', '3007648/0'),
    ('AGUJA 15X5', '3009777/0'),
    ('PERFUS-V14(MACRO)', '3000843/0'),
    ('JER.DESC.20 CC. FI-2019', '3002983/0'),
    ('ELECTRODOS 3M', '3006022/0'),
    ('AGUJA P/BIOPSIA BARD MAGNUM', '3008973/0'),
]
PRACTICAS_TC = [
    ('TOMOGRAFIA DE TORAX CON CONTRASTE', '340101'),
    ('TC DE ABDOMEN SIN CONTRASTE', '340102'),
    ('PUNCION BIOPSIA BAJO CONTROL TOMOGRAFICO', '900079'),
]


class MaterialesTcTest(SimpleTestCase):
    def test_inventario_excluido_en_ambas_fuentes_con_y_sin_codigo(self):
        for nombre, codigo in MATERIALES_TC:
            for valor in (codigo, codigo.split('/')[0], ''):
                with self.subTest(nombre=nombre, codigo=valor):
                    self.assertTrue(EgesRow(practica=nombre, codigo_practica=valor,
                                            servicio='TOMOGRAFIA').clasificar_insumo())
                    self.assertTrue(clasificar_fila_netterm(nombre, valor, 'TOMOGRAFIA')['es_insumo'])

    def test_codigo_material_es_suficiente_aunque_la_descripcion_no_lo_identifique(self):
        self.assertTrue(clasificar_fila_netterm('ARTICULO DE CATALOGO', '3006820/0', 'TOMOGRAFIA')['es_insumo'])

    def test_practicas_reales_y_biopsia_no_se_excluyen(self):
        for nombre, codigo in PRACTICAS_TC:
            with self.subTest(nombre=nombre):
                self.assertFalse(EgesRow(practica=nombre, codigo_practica=codigo).clasificar_insumo())
                self.assertFalse(clasificar_fila_netterm(nombre, codigo, 'TOMOGRAFIA')['es_insumo'])


class ImportacionMaterialesTcTest(TestCase):
    def test_importacion_descarta_materiales_y_conserva_las_practicas(self):
        usuario = get_user_model().objects.create_user(username='tc_materiales_qa')
        batch = ImportBatch.objects.create(usuario=usuario, archivo_nombre='tc_sintetico.xlsx')
        libro = Workbook()
        hoja = libro.active
        hoja.append(['Dni', 'Fecha Turno', 'Hora Desde', 'Practica', 'Codigo Practica', 'Servicio', 'Estado Turno'])
        for indice, (nombre, codigo) in enumerate(MATERIALES_TC + PRACTICAS_TC):
            hoja.append([str(10000000 + indice), '09/10/2026', '10:00', nombre, codigo, 'TOMOGRAFIA', 'Informado'])
        contenido = BytesIO()
        libro.save(contenido)
        libro.close()
        archivo = SimpleUploadedFile('tc_sintetico.xlsx', contenido.getvalue())
        preparacion = preparar_excel_eges(archivo)
        self.assertEqual(preparacion['insumos'], 18)
        resultado = procesar_excel_eges(archivo, batch, preparacion=preparacion)
        self.assertEqual(resultado['creadas'], 3)
        self.assertEqual(set(batch.filas.values_list('practica', flat=True)), {p[0] for p in PRACTICAS_TC})
