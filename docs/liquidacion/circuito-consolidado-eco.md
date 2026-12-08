# Circuito mensual de liquidación desde producción consolidada

## Uso

Desde la sesión, abrir **Liquidación ECO: respaldo e importes**, consultar una producción confirmada que cubra el mes completo y elegir **Usar esta consolidación para la sesión**. Esta selección es explícita, se conserva al volver y no modifica importes ni elimina revisiones anteriores.

1. **Respaldos:** confirmar los OK inequívocos; resolver autoría, cantidades o declaraciones repetidas en su circuito correspondiente. Las validaciones existentes siguen siendo utilizables si su evidencia continúa vigente.
2. **Horario e importes:** revisar la propuesta de la página, con un máximo visible de 20 registros. La selección muestra el total actual y el propuesto antes de confirmar. Se pueden confirmar juntos casos sin cambios y ajustes horarios seguros.
3. **Resumen y cierre:** consultar los pendientes vigentes. La sesión conserva sus acciones de cierre, RRHH, facturación y pago, con sus permisos y requisitos habituales.

La propuesta reutiliza el motor económico y la evidencia horaria ya existentes: EGES tiene prioridad; Netterm aporta fecha y hora de realización. Una cantidad incompatible, una solicitud horaria sin resolver, un registro mixto o un importe histórico diferente del cálculo vigente requieren revisión individual.

## Efectos y trazabilidad

- Las consultas no escriben datos ni recalculan importes persistidos.
- Jefatura y superusuario pueden seleccionar la consolidación y confirmar económicamente; administración puede consultar.
- Cada confirmación económica conserva usuario, motivo, fuente, propuesta anterior/nueva y huella del estado posterior, incluso si no hubo cambios de importe.
- Los cambios horarios usan `AjusteHorarioConsolidado`; su reversión continúa disponible y reabre la revisión económica sin borrar el evento anterior.
- El lote es transaccional: una firma obsoleta o una falla en cualquier ajuste revierte el lote completo.
- Cambiar fuentes, registros o tarifas pertinentes vuelve a exigir revisión. Las tarifas posteriores no reabren por sí solas los importes ya aprobados de una sesión cerrada; se sigue comprobando la vigencia de registros y respaldos.
- Sesiones cerradas, facturadas o pagadas no admiten confirmaciones económicas nuevas. No hay pagos ni cierres automáticos.

## Integración con el cierre

Al activar la selección, las revisiones económicas vigentes del circuito sustituyen los pendientes derivados del cruce ECO anterior. Los resultados anteriores se conservan como historial. Las solicitudes de corrección explícitas sobre los lotes vigentes seleccionados siguen pendientes; no se descartan por un OK de respaldo. Una fuente retirada no puede mantener vigente una alerta de su cruce anterior.

El control de transición impide cerrar, facturar o pagar mientras haya registros ECO pendientes del circuito seleccionado. Los controles de consistencia y el requisito de RRHH siguen activos. Tomografía y otras modalidades mantienen sus reglas actuales y quedan fuera de la confirmación económica en lote de este circuito.

## Despliegue

La migración `0062_seleccionliquidacionconsolidada_and_more` agrega dos tablas de eventos; no contiene operaciones de datos sobre registros, importes o revisiones existentes. No se activa ninguna sesión durante la migración: la selección se realiza después desde la interfaz.

Pruebas focales: `liquidacion.tests_circuito_consolidado`, `liquidacion.tests_horario_consolidado`, `liquidacion.tests_checklist_cierre`, `liquidacion.tests_cruce_eges`. Las pruebas usan fuentes sintéticas y bases temporales.

## Interfaz unificada (2026-12-06)

Implementado y publicado en `feature/liquidacion-copilot-specialization`, commit `398ba97a`:

- Las tres etapas comparten navegación: Respaldos → Horario e importes → Resumen y cierre.
- Cada registro muestra DNI, tipo de cobertura y fecha/franja declaradas. El detalle de fuentes muestra obra social EGES, pedido Netterm, fechas y horas disponibles, informante y sector.
- EGES identifica turno; Netterm distingue pedido, realización e informe. No se inventan eventos faltantes ni se interpreta turno como realización.
- Economía presenta tarjetas con importe actual y propuesto, diferencia, estado y evidencia horaria. Se mantienen selección múltiple, motivo obligatorio y permisos existentes.
- Los enlaces de detalle e historial permiten regresar a Horario e importes conservando página y filtro. No aceptan destinos externos.
- Resumen y cierre explica qué se confirma en cada etapa y dirige a los pendientes o a las acciones de la sesión. Las etapas posteriores pueden seguir pendientes aunque ECO esté resuelto.
- No cambia reglas, importes ni revisiones persistidas al consultar. No requiere migraciones.

Validación: 73 pruebas Django de circuito/respaldo y 3 pruebas de interfaz; fuentes sintéticas en base temporal.

## Continuidad y prioridades

Antes de retomar, leer [Continuidad para Copilot: cerrar primero el circuito ECO](continuidad-copilot-eco.md). La prioridad actual es probar un profesional de punta a punta y resolver el cierre/exportación; después, centralizar alertas y abordar la recarga incremental.

## Recarga incremental pendiente

Ver [Recarga incremental de fuentes EGES y Netterm](recarga-incremental-fuentes.md). Es una propuesta pendiente de implementación; no atribuir al importador actual las garantías allí previstas.

## Filtros y alertas de Horario e importes (publicado en 9e2c76dc)

Un OK de respaldo no confirma el importe. El registro continúa en pendientes económicas hasta su confirmación económica. El filtro «Con respaldo confirmado» permite verlo también si ya se confirmó económicamente. Se agregaron filtros por etapa (respaldo con diferencias, respaldo encontrado sin confirmar, revisión económica e individual), búsqueda por paciente/DNI/profesional/práctica y estado de respaldo por línea en la tarjeta económica. La búsqueda se conserva en paginación y al volver del detalle.

La resolución totalmente centralizada sigue pendiente: las diferencias de evidencia se resuelven en Respaldos; los registros incorrectos se inspeccionan/anulan desde su detalle con historial. Estos filtros no agregan una aprobación manual de evidencia inexistente ni sustituyen esos controles. La recarga incremental sigue siendo propuesta, no implementada.

### Ficha de casos sin respaldo (implementado en esta rama, pendiente de publicar)

Desde los registros con diferencias o sin respaldo aparece **Revisar este caso**. La ficha es read-only y conserva selección, estado, página y filtros al volver:

- muestra paciente, DNI, fecha, profesional y prácticas declaradas;
- busca candidatos cercanos en EGES y Netterm aunque no coincidan exactamente;
- explica diferencias de identidad, código/práctica, modalidad, fecha, profesional, estado y cantidad;
- indica si cada fila está en los lotes elegidos, en la consolidación, excluida o fuera de la selección;
- deriva al detalle del registro, a la consolidación o a las fuentes disponibles según el hallazgo;
- no acredita evidencia inexistente, no confirma respaldo y no modifica registros, montos, horarios ni cierres.

Si no hay candidatos o evidencia suficiente, el caso permanece pendiente. La resolución dentro de Estadísticas/consolidación continúa reutilizando las acciones existentes; la ficha no crea una aprobación manual paralela.

La búsqueda diagnóstica se limita estrictamente al mes de la sesión: no se amplía con días anteriores o posteriores. En la lista de Respaldos, el badge de estado y la acción «Revisar este caso» forman un grupo vertical para evitar que se mezclen visualmente.

### Resolución de respaldo por jefatura (implementado en esta rama)

Desde la ficha, jefatura o superusuario puede usar una fila EGES incluida en una producción consolidada para:

- confirmar un respaldo exacto sin reescribir los datos;
- corregir únicamente fecha y/o práctica cuando esas son las diferencias;
- recalcular el monto con `RegistroEstudiosPorMedico.calcular_monto()`;
- conservar antes/después, fuente, fila, motivo, usuario y fecha.

No permite corregir identidad, cantidad, profesional, estado/anulación ni usar una fuente excluida o fuera de los lotes. Si la fila EGES también podría pertenecer a otra declaración, se bloquea la resolución. El evento es inmutable y el caso pasa a OK de respaldo mientras el registro conserve el estado corregido. La revisión posterior de Horario e importes sigue siendo obligatoria.

La lista principal clasifica además la confianza visible. Las correcciones con candidato EGES único y diferencias limitadas a fecha/práctica pueden preseleccionarse y aplicarse en lote por página, con un único motivo y trazabilidad individual. Las coincidencias automáticas siguen el flujo de confirmación OK visible; los casos ambiguos permanecen en revisión manual.

En la ficha, los candidatos con DNI coincidente se muestran como relevantes; homónimos encontrados sólo por apellido/nombre quedan colapsados para no mezclar ruido con evidencia válida. Si paciente, fecha, práctica, cantidad y estado coinciden pero la autoría no coincide con la cuenta declarada, jefatura puede confirmar la autoría con motivo, conservando la discrepancia original de EGES/Netterm.

Validación local: 80 pruebas Django de circuito/respaldo y 3 pruebas de interfaz.

### Coherencia visual del circuito (2026-12-06)

Las tres etapas comparten encabezado, navegación activa, tarjetas de contadores, controles de filtro, botones primarios/secundarios y paginación:

- Respaldos busca por paciente, DNI, profesional o práctica y filtra por estado, confirmación y profesional.
- Horario e importes conserva los mismos criterios visuales y mantiene búsqueda/profesional en paginación y enlaces.
- Los contadores explican qué representa cada etapa y usan la misma jerarquía tipográfica, bordes y espaciado.
- La paginación conserva filtros y muestra Anterior/Siguiente de forma consistente, incluso sin páginas disponibles.
- En móvil, navegación, filtros y acciones se apilan sin desbordamiento horizontal.

Validación local posterior: 83 pruebas Django de circuito/respaldo, 3 pruebas de interfaz y revisión visual aislada en escritorio/móvil.

### Revisión por profesional

Horario e importes incorpora selector por profesional, combinable con estado y búsqueda. Su resumen cuenta todos los registros ECO del profesional en la sesión, no sólo la página o resultados de búsqueda. «Revisión ECO completa» sólo aparece cuando todos tienen revisión económica vigente; no equivale a sesión cerrada, autorización de envío o pago. El filtro se mantiene al confirmar propuestas, paginar y regresar de los detalles. Las demás modalidades y controles de cierre mantienen su circuito.

### Aprobación mensual completa por profesional

Con un profesional elegido, Horario e importes prepara todas las filas económicas elegibles del mes antes de aplicar:

- la aprobación alcanza todas las páginas del profesional, no sólo las 20 visibles ni la búsqueda actual;
- muestra total actual, propuesto, diferencia, cantidad elegible, confirmada y excluida;
- firma cada registro del conjunto y rechaza la confirmación si cambió evidencia, tarifa, respaldo o alcance;
- excluye excepciones y casos no listos, sin tratarlos como aprobados;
- crea una revisión económica por registro dentro del mismo lote transaccional;
- al abrir Resumen y cierre, el Excel definitivo del profesional aparece sólo cuando no quedan pendientes ECO y la sesión está FACTURADA o PAGADA.

La exportación definitiva también vuelve a verificar el circuito si se solicita la URL directamente. Exportar un profesional sin revisión ECO completa no es posible aunque la sesión ya esté facturada/pagada.

### Anulación de una práctica dentro de un registro

Un registro puede agrupar varias prácticas del mismo paciente. Jefatura puede anular una línea concreta desde «Revisar este caso» sin anular el registro completo:

- se conserva la línea anulada, su fecha, autor y motivo;
- las demás prácticas permanecen activas;
- la línea deja de participar en respaldo, cálculo, regiones, conteos y exportación;
- el monto y las regiones del registro se recalculan;
- la revisión económica vigente se reabre por cambio de vigencia;
- si es la última práctica activa, se bloquea y se exige anular el registro completo.

No se elimina la relación ni se borran validaciones/historia. La anulación queda en un evento inmutable y visible en la ficha y el detalle administrativo.

### Señal visual de propuestas listas (publicado en ed7ff000)

Las tarjetas con propuesta económica disponible aparecen con fondo y borde verdes y la etiqueta «Lista para confirmar · falta tu OK». Incluyen instrucciones para comparar importes, seleccionar y confirmar; si cambia el horario/importe se advierte expresamente. Las revisiones ya confirmadas conservan tarjeta neutra, etiqueta de confirmación e indicación de que no necesitan seleccionarse otra vez. El verde no confirma nada automáticamente ni reemplaza la revisión del importe propuesto.
