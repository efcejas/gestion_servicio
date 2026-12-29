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
        extendido = {"tipo": "libre", "hora_inicio": time(20, 15), "hora_fin": time(20, 30)}
        grilla = [
            {"dias": [{"items_temporales": [mismo_dia, ocupado, manana]}]},
            {"dias": [{"items_temporales": [tarde]}, {"items_temporales": [extendido]}]},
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

    def test_propuesta_solapada_no_reduce_ancho_de_bloque(self):
        bloque = {"tipo": "bloque", "bloque": SimpleNamespace(
            hora_inicio=time(10), hora_fin=time(11),
        )}
        propuesta = {"tipo": "propuesta", "hay_cruce": True, "propuesta": SimpleNamespace(
            inicio=time(10, 15), fin=time(10, 20),
        )}
        preparar_eje_semanal([{"dias": [{"items_temporales": [bloque, propuesta]}]}])
        self.assertIn("--slot-x:0.000000%;--slot-w:100.000000%", bloque["timeline_css"])
        self.assertNotIn("timeline_css", propuesta)

    def test_pendientes_en_hueco_no_modifican_geometria_ni_escala_base(self):
        hueco = {"tipo": "libre", "hora_inicio": time(8), "hora_fin": time(10)}
        bloque = {"tipo": "bloque", "bloque": SimpleNamespace(
            hora_inicio=time(10), hora_fin=time(12), ficha_grilla={"altura_minima": 124},
        )}
        celda = {"items_temporales": [hueco, bloque]}
        grilla = [{"dias": [celda]}]
        original = preparar_eje_semanal(grilla)
        hueco_original, bloque_original = hueco["timeline_css"], bloque["timeline_css"]
        propuestas = [
            {"tipo": "propuesta", "propuesta": SimpleNamespace(inicio=time(8, 30), fin=time(9, 30))},
            {"tipo": "propuesta", "propuesta": SimpleNamespace(inicio=time(9, 35), fin=time(9, 40))},
        ]
        celda["items_temporales"].extend(propuestas)
        con_pendientes = preparar_eje_semanal(grilla)
        self.assertEqual(hueco["timeline_css"], hueco_original)
        self.assertEqual(bloque["timeline_css"], bloque_original)
        self.assertEqual(con_pendientes, original)
        self.assertIn("--slot-y:31.000px;--slot-h:62.000px;--slot-x:0.000000%;--slot-w:100.000000%", propuestas[0]["timeline_css"])
        self.assertIn("--slot-y:98.167px;--slot-h:5.167px;--slot-x:0.000000%;--slot-w:100.000000%", propuestas[1]["timeline_css"])
        self.assertEqual(celda["propuestas_breves"], [propuestas[1]["propuesta"]])

    def test_pendiente_usa_la_escala_estirada_por_bloque_confirmado(self):
        bloque = {"tipo": "bloque", "bloque": SimpleNamespace(
            hora_inicio=time(8, 15), hora_fin=time(8, 30), ficha_grilla={"altura_minima": 90},
        )}
        propuesta = {"tipo": "propuesta", "propuesta": SimpleNamespace(
            inicio=time(8, 20), fin=time(8, 25),
        )}
        preparar_eje_semanal([{"dias": [
            {"items_temporales": [bloque]}, {"items_temporales": [propuesta]},
        ]}])
        self.assertIn("--slot-y:45.500px;--slot-h:30.000px", propuesta["timeline_css"])

    def test_pendiente_fuera_del_eje_no_desplaza_agendas_y_conserva_aviso(self):
        hueco = {"tipo": "libre", "hora_inicio": time(8), "hora_fin": time(10)}
        propuesta = {"tipo": "propuesta", "propuesta": SimpleNamespace(
            inicio=time(7, 30), fin=time(8, 30),
        )}
        celda = {"items_temporales": [hueco, propuesta]}
        fila = {"dias": [celda]}
        eje = preparar_eje_semanal([fila])
        self.assertEqual(eje["marcas"][0], {"label": "08:00", "y": "0.000px"})
        self.assertIn("--slot-y:0.000px;--slot-h:124.000px", hueco["timeline_css"])
        self.assertTrue(propuesta["fuera_eje"])
        self.assertEqual(celda["propuestas_fuera_eje"], [propuesta["propuesta"]])
        self.assertTrue(fila["tiene_avisos_pendientes"])

    def test_horario_invalido_conserva_la_vista_en_lista(self):
        item = {"tipo": "libre", "hora_inicio": time(12), "hora_fin": time(12)}
        self.assertIsNone(preparar_eje_semanal([{"dias": [{"items_temporales": [item]}]}]))
        self.assertNotIn("timeline_css", item)
