from datetime import time
from types import SimpleNamespace

from django.test import SimpleTestCase

from .timeline import preparar_eje_semanal


class TimelineSemanalTest(SimpleTestCase):
    def test_eje_compartido_carriles_y_bloques_cortos(self):
        manana = {"tipo": "libre", "hora_inicio": time(7, 30), "hora_fin": time(9)}
        ocupado = {"tipo": "ocupado", "bloque": SimpleNamespace(
            hora_inicio=time(8), hora_fin=time(8, 15),
        )}
        tarde = {"tipo": "propuesta", "propuesta": SimpleNamespace(
            inicio=time(19, 30), fin=time(20, 15),
        )}
        mismo_dia = {"tipo": "libre", "hora_inicio": time(9), "hora_fin": time(10)}
        grilla = [
            {"dias": [{"items_temporales": [mismo_dia, ocupado, manana]}]},
            {"dias": [{"items_temporales": [tarde]}, {"items_temporales": []}]},
        ]
        eje = preparar_eje_semanal(grilla)

        self.assertEqual(eje["marcas"][0], {"label": "07:00", "y": "0.000px"})
        self.assertEqual(eje["marcas"][-1], {"label": "21:00", "y": "868.000px"})
        self.assertIn("--slot-y:31.000px", manana["timeline_css"])
        self.assertIn("--slot-x:50.000000%;--slot-w:50.000000%", ocupado["timeline_css"])
        self.assertTrue(ocupado["timeline_corto"])
        self.assertIn("--slot-w:100.000000%", mismo_dia["timeline_css"])
        self.assertIn("--slot-y:775.000px", tarde["timeline_css"])

    def test_bloque_breve_con_datos_extiende_el_mismo_tramo_en_todos_los_dias(self):
        ficha = {"tipo": "bloque", "bloque": SimpleNamespace(
            hora_inicio=time(8, 15), hora_fin=time(8, 30), ficha_grilla={"altura_minima": 90},
        )}
        hueco = {"tipo": "libre", "hora_inicio": time(8, 30), "hora_fin": time(9)}
        eje = preparar_eje_semanal([{"dias": [
            {"items_temporales": [ficha]}, {"items_temporales": [hueco]},
        ]}])
        self.assertIn("--slot-y:15.500px;--slot-h:90.000px", ficha["timeline_css"])
        self.assertIn("--slot-y:105.500px;--slot-h:31.000px", hueco["timeline_css"])
        self.assertEqual(eje["marcas"][1], {"label": "09:00", "y": "136.500px"})

    def test_horario_invalido_conserva_la_vista_en_lista(self):
        item = {"tipo": "libre", "hora_inicio": time(12), "hora_fin": time(12)}
        self.assertIsNone(preparar_eje_semanal([{"dias": [{"items_temporales": [item]}]}]))
        self.assertNotIn("timeline_css", item)
