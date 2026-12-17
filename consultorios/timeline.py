"""Geometría de la grilla semanal, disponible desde el primer render."""

HORA_PX = 62


def _minutos(hora):
    return hora.hour * 60 + hora.minute


def _px(pixeles):
    return f"{pixeles:.3f}px"


def preparar_ficha_semanal(bloque):
    ausencia = bloque.ausencia_ui or {}
    titular = bloque.nombre_profesional()
    asignado = ausencia.get("alternativa_confirmada") or ausencia.get("cubridor")
    estado, etiqueta = "", ""
    datos = []
    if bloque.cancelado_fecha:
        estado, etiqueta = "cerrada", "Cancelado solo este día"
        datos.append(("Reserva conservada; EGeS sin cambios", ""))
    elif ausencia.get("alternativa_confirmada"):
        estado, etiqueta = "alternativa", "Nueva agenda"
    elif ausencia.get("cubridor"):
        estado, etiqueta = "cobertura", "Cobertura confirmada"
    elif ausencia.get("practica_alternativa"):
        estado, etiqueta = "alternativa", "Disponible para otra práctica"
    elif ausencia.get("cerrada_sin_cobertura"):
        estado, etiqueta = "cerrada", "Sin cobertura"
        datos.append(("Sala reservada", ""))
    elif ausencia:
        estado, etiqueta = "reemplazo", "Requiere reemplazo"

    if asignado and asignado != titular:
        datos.append((f"Titular: {titular}", ""))
    if ausencia.get("practica_alternativa"):
        datos.append((ausencia["practica_alternativa"], ""))
    if bloque.tipo_titular in {"R1", "R2", "R3", "R4"}:
        datos.append(("Blanda", "tipo"))
    elif bloque.tipo_titular == "JEFES_RES":
        datos.append(("Dura", "tipo"))
    if bloque.frecuencia == "QUINCENAL":
        datos.append(("Cada 15 días", "frecuencia"))
    if bloque.permite_cobertura_residente:
        if not etiqueta:
            estado, etiqueta = "apta", "Admite cobertura por residente"
        else:
            datos.append(("Admite cobertura por residente", "cobertura"))
    if bloque.url_eges_pendiente:
        datos.append(("Pendiente en EGeS", "eges"))
    # Dar espacio a cada línea y a un nombre que pueda ocupar dos renglones.
    altura = 44 + (30 if etiqueta else 0) + sum(30 if len(texto) > 20 else 15 for texto, _ in datos)
    return {"nombre": asignado or titular, "estado": estado, "etiqueta": etiqueta,
            "datos": datos, "altura_minima": altura}


def preparar_eje_semanal(grilla):
    """Ubica los bloques visibles y les asigna carriles cuando se solapan."""
    primero, ultimo = 8 * 60, 20 * 60
    celdas = []
    for fila in grilla:
        for dia in fila["dias"]:
            rangos = []
            for item in dia["items_temporales"]:
                if item["tipo"] in ("bloque", "ocupado"):
                    inicio, fin = item["bloque"].hora_inicio, item["bloque"].hora_fin
                elif item["tipo"] == "propuesta":
                    inicio, fin = item["propuesta"].inicio, item["propuesta"].fin
                else:
                    inicio, fin = item["hora_inicio"], item["hora_fin"]
                if inicio is None or fin is None:
                    return None  # Mantener la vista en lista ante datos inválidos.
                inicio, fin = _minutos(inicio), _minutos(fin)
                if fin <= inicio:
                    return None
                primero = min(primero, inicio)
                ultimo = max(ultimo, fin)
                rangos.append((inicio, fin, item))
            celdas.append(rangos)
    primero = (primero // 60) * 60
    ultimo = ((ultimo + 59) // 60) * 60

    # Un eje común: un tramo corto se estira solo si lo necesita una ficha.
    # En todas las columnas, cada marca horaria sigue en la misma posición.
    marcas_hora = list(range(primero, ultimo + 1, 60))
    puntos = set(marcas_hora)
    restricciones = {}
    for rangos in celdas:
        for inicio, fin, item in rangos:
            puntos.update((inicio, fin))
            if item["tipo"] == "bloque":
                ficha = getattr(item["bloque"], "ficha_grilla", {})
                if ficha:
                    restricciones.setdefault(fin, []).append((inicio, ficha["altura_minima"]))

    posiciones = {primero: 0.0}
    anterior = primero
    for punto in sorted(puntos - {primero}):
        altura_nominal = posiciones[anterior] + (punto - anterior) * HORA_PX / 60
        posiciones[punto] = max(
            altura_nominal, max((posiciones[i] + h for i, h in restricciones.get(punto, [])), default=0),
        )
        anterior = punto

    def ubicar_grupo(grupo, carriles):
        for inicio, fin, item, carril in grupo:
            item["timeline_corto"] = fin - inicio < 28
            item["timeline_css"] = (
                f"--slot-y:{_px(posiciones[inicio])};--slot-h:{_px(posiciones[fin] - posiciones[inicio])};"
                f"--slot-x:{100 * carril / carriles:.6f}%;--slot-w:{100 / carriles:.6f}%"
            )

    for rangos in celdas:
        grupo, finales, limite = [], [], -1
        for inicio, fin, item in sorted(rangos, key=lambda r: (r[0], r[1])):
            if inicio >= limite:
                ubicar_grupo(grupo, len(finales))
                grupo, finales = [], []
            carril = next((i for i, final in enumerate(finales) if final <= inicio), len(finales))
            if carril == len(finales):
                finales.append(fin)
            else:
                finales[carril] = fin
            grupo.append((inicio, fin, item, carril))
            limite = max(limite, fin)
        ubicar_grupo(grupo, len(finales))

    return {
        "css": f"--timeline-hour:{HORA_PX}px;--timeline-height:{_px(posiciones[ultimo])}",
        "marcas": [
            {"label": f"{m // 60:02d}:00", "y": _px(posiciones[m])}
            for m in marcas_hora
        ],
    }
