# Guía de continuidad para Codex y Copilot: Liquidación ECO

Actualizado: 2026-12-09. Esta guía separa lo implementado de lo pendiente. Verificar el repositorio antes de actuar: no asumir que un commit publicado ya está desplegado en Heroku.

## Retoma rápida para Codex y Copilot

Esta es la guía compartida de continuidad. Empezar por acá al cambiar de asistente y actualizarla al terminar: qué quedó hecho, qué se probó, qué falta y dónde retomar. No hace falta reconstruir el chat anterior.

- **Rama:** `feature/liquidacion-copilot-specialization`. Verificar la punta de la rama y el estado del checkout antes de editar. Publicado en GitHub no significa desplegado; comprobar el SHA activo y las migraciones por separado.
- **Ya disponible en el código:** producción mensual seleccionada como evidencia, revisión de respaldos separada de horarios e importes, propuestas económicas, confirmación por página y aprobación completa por profesional/mes. No interpretar respaldo confirmado como monto aprobado.
- **Siguiente paso para noviembre:** validar en Heroku el flujo completo de un profesional. La aprobación completa firma todos sus elegibles del mes y muestra incluidos/excluidos/confirmados, total actual, propuesto y diferencia; no depende de la página ni de la búsqueda activa.
- **Prueba de regresión pendiente:** el 6/12 se registró un error 500 al abrir «Revisar este caso» (`registro` no disponible al renderizar el nombre del informante). El código publicado pasa `registro` a la plantilla, pero no está confirmada la causa ni si sigue ocurriendo. Verificar por separado el SHA del release activo y la migración `0063`; luego probar con datos sintéticos que la ficha abra desde una excepción y que al volver conserve profesional, mes, filtro y tarjeta. No reproducir con registros reales ni dar por hecho que es el mismo incidente de los enlaces antiguos.
- **Criterio de salida:** aprobación final del profesional y Excel verificable según los controles de la sesión, sin saltear discrepancias. Usar datos de prueba; no aplicar montos reales para probar. Dejar TC y recarga incremental para después.

## Estado operativo y próximo refactor (09/12/2026)

Este corte actualiza el estado de las notas históricas que siguen. El objetivo para otra intervención es **simplificar y estabilizar lo que ya funciona**, no reemplazar el circuito ni cambiar reglas de liquidación.

| Frente | Comprobado | Pendiente |
| --- | --- | --- |
| Timeout en Horario e importes | Los logs reportados mostraron H12 y falta de memoria antes y después del arreglo horario. `d801cb85`, publicado en esta rama, limita la lista filtrada al profesional y el detalle al registro, sin perder cruces de evidencia compartida. En PostgreSQL local con 2.000 registros sintéticos, la lista pasó de 1,002 a 0,265 s y el detalle de 0,501 a 0,094 s, con propuestas iguales. Pasaron 133 pruebas. | Enso inició el despliegue manual. No se verificaron independientemente el SHA activo, la memoria total del dyno ni ambas rutas en Heroku. La vista sin filtro todavía reconstruye el período. |
| Excel personal | Enso confirmó una descarga en Heroku desde una cuenta profesional: los datos estaban, pero la presentación dificultaba ver los totales. En una prueba HTTP local, el archivo devolvió solo los 40 registros propios pero reconstruyó los 2.000 de la sesión. El Excel se puede obtener antes de la aprobación económica y no equivale a liquidación definitiva. | Acotar la lectura al profesional autenticado y comprobar la vigencia de importes sin recalcular toda la sesión. Medir tiempo y memoria también con descargas simultáneas antes de anunciar disponibilidad general. |
| Totales del Excel | Se reprodujo el defecto: en la hoja Prácticas el total registrado dependía del recálculo de fórmulas del visor y el confirmado podía quedar como texto. En la tarea de Codex quedó un parche **local, no publicado ni desplegado** (`9e3c22ca`, `fix/totales-excel-personal`). Guarda ambos totales como números, etiqueta el registrado y el ECO confirmado en Resumen y aclara cuando no hay confirmaciones. Pasaron 59 pruebas PostgreSQL y 7 SQLite. | Recuperar o revisar ese parche de forma independiente del cambio de rendimiento. Comparar el XLSX antes/después y validarlo en un visor que no recalcule fórmulas. |
| Salvataje y aprobación masiva | Existe confirmación de respaldo por página, lote de candidatos inequívocos Netterm y aprobación económica por profesional. **No hay una acción global “aprobar todo tal como está”**: el lote económico puede cambiar franjas o importes, y un delta neto de $0 puede ocultar cambios por fila. El POST aún prepara tres veces el circuito completo; el parche de lectura no lo optimizó. No se ejecutó ninguna aprobación masiva como parte de esta revisión. | Para entregar sin cambiar lo registrado, usar el Excel personal como **provisorio**, distinguiendo montos registrados de confirmados y pendientes. No marcar lo incierto como respaldado, ni saltar controles de cierre. Si se diseña un lote futuro, mostrar alcance, recuentos y diferencias por registro y bloquear cambios no autorizados. |

### Objetivo de la operatoria: un OK cuando el cruce es claro

**Diseño acordado el 09/12; todavía no implementado.** La pregunta de entrada es: **«¿Lo que registró el profesional está también en la consolidación EGeS–Netterm?»**. Liquidación lee la consolidación elegida; no la edita ni exige encontrar el mismo estudio de manera independiente en ambas fuentes.

- **Listos para aprobar.** Cuando la práctica declarada tiene un respaldo inequívoco y el sistema puede calcular el importe, mostrar en la misma tarjeta qué encontró (práctica, cantidad, fuente y horario aplicable), el importe registrado y el propuesto. Si no cambia, decir «Sin diferencia». El botón debe decir **«Confirmar»** o **«Confirmar y aplicar el ajuste»**, según corresponda. Un solo OK del usuario confirma la coincidencia y aplica únicamente el cambio económico que se mostró, si lo hay. Conservar respaldo y aprobación económica como decisiones auditables por separado, sin imponer dos clics; revalidar antes de guardar y no dejar la operación a medias si cambió la evidencia, la tarifa o el conjunto. Este OK no cierra la sesión ni autoriza un pago.
- **Necesitan decisión.** No mandar a revisión diferencias de formato como mayúsculas, tildes o espacios. Si la fecha de informe declarada difiere hasta un día, ampliar la búsqueda, sin cambiar por eso la fecha declarada ni el período. Solo tratarlo como claro si hay un único candidato con identidad, práctica, cantidad y autoría compatibles, sin reutilizar evidencia. Son excepciones los faltantes de evidencia, candidatos múltiples, dudas reales de autoría, identidad o práctica, diferencias de cantidad no resueltas, cambios de período o una franja que no se puede determinar.
- **Resolver desde la misma tarjeta.** Mostrar «Declarado» vs. «Consolidado», el motivo concreto y la acción disponible: vincular el candidato correcto, confirmar con evidencia adicional o dejar pendiente con motivo. Mostrar antes de guardar si la decisión cambia fecha, cantidad, horario o importe. Evitar mandarlo a una lista genérica; si hace falta abrir el detalle, conservar período, profesional, filtro y tarjeta al volver.
- **Lote solo para casos listos.** La vista previa por profesional y período muestra incluidos, excluidos y cambios económicos por registro; no uses un delta total de $0 como prueba de que ningún monto cambió. Los pendientes quedan visibles, fuera del lote y del total confirmado del Excel personal.

Pruebas de aceptación: una coincidencia sin diferencia se confirma con un clic; otra con ajuste aplica solo el importe mostrado; mayúsculas/minúsculas no generan una excepción; una fecha de informe corrida un día con candidato único no altera el período; dos candidatos muestran una decisión clara; si la evidencia cambia después de mostrar la propuesta, no se aplica un valor desactualizado.

### Orden recomendado de trabajo

1. **Excel personal:** conservar el contrato del archivo (solo registros propios, correcciones guardadas, pendientes separados, prácticas anuladas excluidas). Separar consulta y armado del XLSX; calcular por profesional sin perder controles de vigencia y evidencia compartida. Dejar visibles total registrado, guardias y confirmado ECO. Mantener la protección contra fórmulas en datos de usuario, la moneda y la lectura sin recálculo del visor.
2. **Respaldo:** separar la identificación de candidatos, la verificación y la confirmación. Conservar normalización, autoría, evidencia compartida y trazabilidad. No volver a pedir la misma validación cuando el respaldo sigue vigente. Para un Doppler arterial bilateral o venoso bilateral, una práctica por tipo; si se hicieron ambos, son dos. No inferir bilateralidad por el número de filas ni cambiar producción desde Liquidación.
3. **Horario e importes:** separar cálculo de propuestas, vista previa y confirmación; reducir reconstrucciones sin eliminar revalidación, permisos o rollback. Regresión clave: turno EGeS confirmado a las 19:18 propone Extra Residencia sin revalidar respaldo; EGeS aporta fecha/hora de turno y Netterm fecha/hora de realización. La fecha de informe no define la franja. Comparar por registro, no solo totales.
4. **Cierre:** mantener el Excel definitivo y los controles de sesión independientes del Excel personal. Comparar los mismos bloqueos por pendientes, firmas y transiciones antes y después. **Estadísticas sigue siendo fuente de solo lectura para Liquidación**. TC va por su propio piloto: no liquidarlo con reglas ECO ni contar dos veces EGeS/Netterm.

Para retomar: verificar HEAD, release y cambios locales de Copilot antes de integrar; no mezclarlos sin revisar. Trabajar por cambios chicos con muestras sintéticas de volumen, pruebas de paridad y verificación por la ruta real de usuario. No incluir datos identificables, tocar `main` ni desplegar automáticamente; el despliegue queda manual a cargo de Enso.

## Antecedente del 08/12: respaldos en lote y Excel personal

> Nota histórica del diseño previo. Para el estado actual consultar «Estado operativo y próximo refactor» más arriba.

**Estado (08/12):** el usuario confirmó que se aplicó la migración `0064` en Heroku; el SHA activo no se verificó de forma independiente. Al iniciar esta retoma, la punta en GitHub era `6356d775` (optimización de aprobación ECO por profesional). Lo que sigue es un pedido funcional acordado, **no está implementado ni desplegado**. El usuario estima aproximadamente 290 pendientes sin respaldo entre todos los profesionales; tomar el conteo real de la sesión de noviembre, no usar ese número como dato fijo.

### 1. Confirmar respaldo desde la tarjeta, incluso con Netterm solo

- Hoy «Revisar este caso» muestra candidatos de EGeS y Netterm, pero la acción de resolución manual está limitada a EGeS incluido en la consolidación. Agregar **«Confirmar respaldo con Netterm»** por práctica para jefatura, conservando profesional, mes, filtro, página y tarjeta al regresar.
- Tratar mayúsculas, minúsculas, acentos y espacios como diferencias de formato, no como prueba de identidad. Candidato de alta confianza: único, activo, perteneciente a la consolidación seleccionada, realización e informe definitivo, práctica, fecha, cantidad y autoría compatibles, sin evidencia reutilizada para duplicar una práctica. Comprobar identidad con DNI o pedido vinculado inequívocamente; un nombre parcial/parecido solo nunca basta. Si la identidad, fecha, autoría, cantidad o práctica son ambiguas, no preseleccionar.
- Guardar fuente, referencia de evidencia, período, práctica, usuario, fecha y motivo de la resolución. Mostrar **«Respaldo confirmado con Netterm»**. Pasa a **Horario e importes**; no cambia horario, monto, facturación ni pago por sí solo.

### 2. Revisar pendientes en lote, sin revisar tarjeta por tarjeta

- Vista previa de **todos los pendientes ECO de la sesión/mes**, de todos los profesionales y todas las páginas, con desglose por profesional, incluidos, excluidos y motivo. Hacer explícito si se aplica un filtro. El botón confirma únicamente los respaldos inequívocos mostrados en la vista previa; nunca todos los casos `sin respaldo` por defecto.
- Separar **listos en lote**, **revisar portátil/otro período** y **sin evidencia o ambiguos**. Para un portátil sin EGeS/Netterm, revisar Visual/PACS y verificar paciente, fecha, práctica y profesional; registrar evidencia según permisos y circuito autorizado. Si parece de otro mes, buscar duplicados o liquidación previa antes de corregir el período; no mover ni liquidar automáticamente. No usar imágenes sin identificación/autoría suficiente ni eliminar registros protegidos.
- Revalidar selección y coincidencias al confirmar; si cambian las fuentes o el conjunto, pedir nueva vista previa. Evitar duplicados y confirmaciones repetidas; preservar auditoría individual. Probar con volumen comparable a 300 pendientes y más de una página, sin volver a introducir tiempos de espera ni cálculos por fila repetidos. Los ambiguos quedan pendientes y no se incluyen como confirmados.

### 3. Excel personal corregido antes del cierre definitivo

- Reutilizar **Mis registros → Exportar Excel** (`exportar_excel_mis_registros`), que es distinto de las exportaciones administrativas preliminar y definitiva. Verificar el contenido actual en vez de asumir que ya separa pendientes o excluye correctamente líneas anuladas en todos los casos.
- El profesional autenticado descarga **solo sus propios registros del período**, con las correcciones ya aplicadas. Identificar por separado lo pendiente y por qué, sin mezclarlo con totales confirmados; rotular **«Para revisión, no es liquidación definitiva»** mientras corresponda. Excluir prácticas anuladas, conservar las restantes y mostrar el importe correspondiente. No incluir propuestas no aplicadas en los montos confirmados.
- Mantener los controles del Excel definitivo (estado de sesión, permisos y revisión ECO) y del pago. No cerrar, facturar ni pagar para habilitar la descarga personal. Revisar también autorización al entrar directamente por URL.

**Orden recomendado para Codex:** primero corregir y probar el Excel personal para el plazo; en el mismo frente, agregar la confirmación de Netterm en tarjeta y luego el lote de alta confianza. Probar con datos sintéticos: caso Netterm que solo difiere en mayúsculas, nombre parcial ambiguo, portátil sin respaldo, otro mes ya liquidado, confirmación duplicada, conjunto modificado después de la vista previa, y un Excel con una corrección aplicada, un pendiente y una línea anulada dentro de un registro. Probar aislamiento entre dos profesionales y que ningún clic de respaldo aplique importes o habilite pago. Validar en un entorno de prueba antes de cualquier despliegue; no tocar datos reales, ni TC, ni recarga incremental en este cambio.

Implementado en checkout durante la retoma con Dot:

- Excel personal conserva las columnas/posiciones existentes y agrega `Monto confirmado ECO`, `Estado revision` y `Motivo pendiente`; separa total registrado de confirmado, marca el archivo como para revisión cuando haya pendientes y excluye líneas anuladas.
- `Revisar este caso` permite confirmar una fila Netterm única, definitiva, incluida en la consolidación y compatible en DNI/fecha/práctica/cantidad; conserva evidencia, motivo y ausencia de impacto económico.
- La lista Respaldos ofrece un lote Netterm de alta confianza sobre todo el período filtrado, sin limitarse a la página visible; cada caso queda seleccionable y exige un motivo común. No corrige práctica/fecha ni aplica importes.
- Desde Horario e importes, `Resolver en Respaldo` apunta por `relacion_id` a la práctica exacta, calcula su página y destaca la tarjeta; al volver conserva filtros, búsqueda, profesional y página de origen. Si ya no existe, muestra un aviso de estado.
- Validación local final: 203 tests Django focales del circuito ECO, 3 tests Node de UI y `makemigrations --check --dry-run` en verde; no se generó migración.

## Navegación desde Horario e importes a Respaldo

Implementado. Cuando una alerta de **Horario e importes** depende de resolver el respaldo de una práctica, el enlace **«Resolver en Respaldo»** abre la solapa **Respaldo** con el profesional filtrado y la tarjeta de esa práctica resaltada. Usa el identificador estable `relacion_id`, no el nombre del paciente, el orden de la lista ni solo el ID del registro.

- El filtro de Respaldo y su paginación deben incluir el caso de destino aunque no esté en la primera página. Si la práctica ya se resolvió, fue anulada o dejó de estar disponible, explicar por qué no aparece; no abrir una tarjeta parecida ni ampliar permisos.
- Dar una vuelta explícita a **Horario e importes** que conserve período, profesional, búsqueda, filtros y página de origen y permita retomar la tarjeta cuando siga visible. Si el estado cambió y ya no coincide con el filtro, indicarlo sin aparentar que se perdió el caso.
- El enlace solo navega: no confirma respaldo, no aplica cambios de horario ni importe y no autoriza el pago. No incluir datos personales en la URL.
- Prueba de aceptación: entrar desde una alerta con filtros activos, con dos prácticas en un mismo registro y la práctica objetivo fuera de la primera página. Verificar que abra la tarjeta correcta de ese profesional, que se pueda volver con la vista de origen intacta y que el clic no cambie ningún dato. Probar también un caso resuelto entre la carga y el clic.

## Cierre piloto ECO de noviembre: orden y criterio de salida (07/12)

La rama publicada y el release activo son cosas distintas. **Este cierre no está verificado.** Registrar evidencia de cada control como `pendiente`, `verificado` o `bloqueado`, sin identificar pacientes.

| Paso | Qué verificar antes de avanzar | Evidencia mínima |
| --- | --- | --- |
| 1. Versión y datos | Identificar el commit del release activo, el estado de `liquidacion.0063` y la consolidación EGES + Netterm seleccionada para noviembre. Si falta alguno, no validar el cierre como si la versión y los datos fueran los esperados. | SHA, migración aplicada o no, y período/versión de la consolidación. |
| 2. Respaldos y excepciones | En una sesión de prueba con un solo profesional, abrir «Revisar este caso» desde una discrepancia y volver a la misma página y tarjeta conservando filtros. Probar que una práctica multirregional no pierda regiones y que una práctica bilateral confirmada no se duplique. Los casos ambiguos no entran en el lote. | Ficha abre sin 500; comparación antes/después del retorno; conteos esperados y observados. |
| 3. Horario e importes | Comparar el cálculo manual con la propuesta y el total por profesional. Verificar con más de una página que la aprobación alcance a todos los elegibles, no sólo a los visibles, y que se detenga si cambia evidencia, tarifa o selección. La aprobación de montos no puede confirmar un respaldo pendiente. | Totales actual, propuesto y aprobado; cantidad incluida/excluida, motivos y resultado de la prueba. |
| 4. Resumen y Excel | Verificar el permiso de descarga y que la planilla sólo refleje importes aprobados del profesional y mes seleccionados. Las excepciones deben resolverse o contar con exclusión expresa y trazable; no dar el caso por completo por ver el filtro vacío. | Excel de prueba cotejado con los totales aprobados y control de excepciones. No enviar a Facturación ni ejecutar un pago durante la prueba. |

**Incidentes separados, no cerrados:** el 06/12 hubo un 500 al renderizar la ficha de respaldo. El 07/12 hubo dos alertas `ProtectedError` en intentos de eliminar un registro referenciado por `ResultadoControlEgesRegistro.registro`. No interpretar el segundo como un problema de acceso a la ficha ni como autorización para eliminar la relación protegida. El resultado esperado es que el circuito explique por qué el registro no se puede borrar y guíe a la corrección o anulación auditada, conservando la evidencia, si la sesión y los permisos lo permiten. Verificar este comportamiento en una base de prueba; no repetir la eliminación en Heroku.

Incidente Heroku del 07/12 en `/liquidacion/sesiones/`: una resolución de jefatura quedaba representada como diccionario persistido en la UI, mientras `_vigencia` y `respaldo_firma` leían `.pk` como si siempre fuera una instancia ORM. Corregido mediante un identificador estable de validación (`resolucion_id` o `pk`) y regresión que renderiza la lista de sesiones con esa representación.

Incidente al confirmar economía después de anular una línea: la resolución de respaldo de otra práctica se invalidaba por comparar el monto/horario agregado del registro, aunque fecha, práctica y cantidad de esa línea seguían iguales. Corregido: la vigencia de respaldo sólo depende de los datos probatorios de la línea; monto/horario siguen vigentes dentro de la firma económica. Así, corregir/anular una línea permite recalcular y confirmar el registro restante sin perder su OK de respaldo.

Incidente Heroku H12/R15 al aprobar un profesional: el dyno superaba 30 segundos y memoria por recalcular planes de todos los registros y luego repetir los visibles; durante POST se reconstruía además cada plan al aplicar. Optimizado con precarga EGES/Netterm y reutilización de planes firmados dentro de una sola transacción. El dyno debe reiniciarse sólo para recuperar disponibilidad; el fix, no el restart, resuelve la carga.

**No ampliar a toda la liquidación ni pasar a TC** hasta que un profesional complete estos controles. En la próxima retoma anotar cuál fue el primer paso bloqueado y su evidencia, en vez de repetir validaciones ya documentadas.

## Objetivo inmediato acordado

Completar y probar un circuito real de ecografía por profesional: producción consolidada → respaldo de lo declarado → revisión económica → resumen y acciones de cierre. El usuario está probando los filtros y las tarjetas en Heroku. Evitar abrir más frentes antes de comprobar este recorrido completo. TC y recarga incremental quedan después.

## Flujo objetivo: de Estadísticas al Excel de cada profesional

**Alcance:** documenta el flujo acordado con Enso para liquidar primero ECO/Doppler. La rama incluye la confirmación económica por página y por profesional, la confirmación manual con Netterm, el lote de respaldos de alta confianza, la navegación exacta y el Excel personal corregido. Falta la prueba operativa en Heroku con datos aislados; no cambiar datos reales ni cerrar sesiones sólo por actualizar este documento.

1. **Una fuente de evidencia.** La producción mensual consolidada y confirmada de EGES + Netterm alimenta Estadísticas y se reutiliza como evidencia en Honorarios. Liquidación consume la consolidación elegida para el mes, con trazabilidad hasta la fuente y fila de origen; no toma los totales agregados del gráfico ni vuelve a importar los mismos estudios.
2. **Comparar con lo declarado.** El profesional carga sus estudios y regiones; no ingresa el importe, que lo calcula el sistema. Conciliar por profesional, identidad del paciente, fecha, práctica/región y cantidad, con las reglas vigentes. Que coincida el número de pacientes no alcanza: deben coincidir las prácticas o regiones liquidables y no debe reutilizarse una misma evidencia para duplicar una práctica. Cuando la coincidencia es inequívoca, marcarla como elegible para validar en lote. Diferencias de identidad, fecha, autoría, cantidad o evidencia insuficiente quedan separadas para revisión individual, con el motivo visible.
3. **Calcular la propuesta automáticamente.** Para los registros con evidencia confiable, aplicar las reglas económicas vigentes de la práctica, cantidad, rol, horario, feriados y demás condiciones que correspondan. Mostrar importe actual, propuesto y diferencia, tanto por registro como en el total del profesional. Un OK de respaldo no equivale a un OK de monto. Si falta una regla o evidencia para calcular, no completar por inferencia: mostrar el bloqueo.
4. **Dar un OK final por profesional y mes.** Jefatura revisa los totales y las excepciones, confirma explícitamente qué importes se aplican y deja trazabilidad de quién aprobó, cuándo, sobre qué consolidación y con qué montos. El objetivo es que no tenga que ir página por página para aprobar lo inequívoco: un lote debe identificar exactamente qué registros incluye y excluir las discrepancias, sin resolverlas automáticamente. No marcar al profesional como listo mientras queden excepciones sin resolver; cualquier exclusión debe ser explícita y auditable.
5. **Habilitar el Excel para Facturación.** Una vez aprobado ese profesional, permitirle emitir el Excel de su liquidación aprobada, sujeto a los controles de sesión y permisos que correspondan. El Excel debe reflejar los montos aprobados, no una propuesta ni registros pendientes. Habilitar el Excel no equivale a enviar una factura, cerrar toda la sesión ni pagar.

### Próxima mejora: aprobar por profesional, no por página

- Hacer que Honorarios filtre como Estadísticas: al elegir un profesional y un mes, mostrar únicamente sus registros asociados a la consolidación seleccionada. Ofrecer estados separados: **Listos para aprobar**, **Requieren revisión** e **Importe confirmado**. En las excepciones, mostrar qué dato no coincide.
- Calcular los contadores sobre el conjunto completo del profesional y mes, antes de paginar. Los subtotales de cada estado deben sumar el total. Mantener las tarjetas de 20 en 20 para lectura, sin usar las filas visibles como alcance de la aprobación.
- Ofrecer **Aprobar los N listos de este profesional**. Antes de confirmar, mostrar profesional, mes, cantidad incluida, total actual, total propuesto, diferencia y cantidad excluida. La acción abarca todos los elegibles del profesional y mes, no sólo la página visible ni una búsqueda textual; el alcance debe quedar explícito. Verificar nuevamente al confirmar que no cambiaron la evidencia, las tarifas ni el conjunto; si cambió, pedir una nueva revisión del resumen. No incluir excepciones ni registros ya aprobados.
- **Excepciones con enlace directo.** Cada tarjeta debe mostrar qué no coincide, entre qué fuentes y cuál es la próxima acción. Si el cruce aún no está confirmado, **Resolver respaldo** abre «Revisar este caso» para ese registro en Respaldos o la fila exacta de la conciliación si allí se toma la decisión. Si el bloqueo es de cantidad, horario o importe, el botón lleva al detalle correspondiente en Liquidación. No enviar a una lista genérica si existe un destino directo. Si no se puede resolver allí, explicar por qué y mostrar el paso disponible; no ofrecer una corrección automática.
- El enlace debe respetar los permisos y no cambiar datos al abrirlo. Al volver a Honorarios, recuperar sesión, mes, profesional, filtro, página y tarjeta; actualizar el estado y los contadores según lo efectivamente resuelto. Un respaldo corregido no equivale a un importe aprobado.

- **Separar avisos de supervisión de bloqueos de liquidación.** Conservar cantidad original, cantidad consolidada validada y enlace a la evidencia. Ejemplo del circuito local: un Doppler arterial bilateral realizado como un único estudio cuenta como una práctica, no una por miembro. Si EGES registra cantidad 2 y la conciliación confirma 1, mostrar «EGES: 2 cargadas · Consolidación: 1 práctica bilateral» como aviso. Liquidación usa la cantidad confirmada, sin pedir que se resuelva de nuevo la discrepancia. Mostrar la cantidad declarada por el profesional por separado; si también difiere y no está resuelta, mantenerla como bloqueo. No inferir bilateralidad ni duplicado por el número de filas; si la diferencia sigue abierta, excluir el registro del lote. Conservar la decisión y su trazabilidad; volver a revisar si cambia la evidencia relevante.

- Ejemplo ficticio: si Mauro tiene 84 registros, 68 listos, 6 para revisar y 10 ya aprobados, al confirmar se procesan los 68 aunque se vean 20 tarjetas. Los 6 siguen pendientes. No marcar el mes de ese profesional como completo ni habilitar el Excel definitivo mientras queden excepciones sin resolver o sin una exclusión aprobada y registrada.

**Prueba de aceptación:** en una sesión de prueba de noviembre para un solo profesional, usar diez pacientes de ejemplo con sus regiones, incluyendo un caso de varias regiones y una discrepancia. Verificar que no se duplique la producción, que la discrepancia quede visible y no se confirme en lote, que el monto propuesto coincida con el cálculo manual y que el Excel aprobado pueda emitirse cuando se completen los controles. Usar datos de prueba; no aprobar montos reales para probar el flujo.

## Dónde retomar

- Rama operativa: `feature/liquidacion-copilot-specialization` (el usuario la usa para desplegar en Heroku como principal). No sustituirla por `main` ni trabajar automáticamente en `feature/eges-netterm`.
- Checkout usado en esta sesión: `C:/Dev/GitHub/gestion_servicio/tmp/reversion-evaluaciones`. Confirmar ubicación y rama con Git; el checkout raíz puede tener otra rama.
- Antes de editar: revisar estado, diferencias, commits y destino remoto. Preservar trabajo de Copilot/usuario. No incorporar archivos ajenos con `git add .`.
- No borrar bases, lotes o revisiones para reiniciar una prueba. No ejecutar acciones reales sobre pacientes/importes para validar código.
- Publicar en GitHub y desplegar en Heroku son operaciones distintas. Informar por separado commit, push, migraciones necesarias y despliegue realmente observado.

## Retoma de Codex después de esta sesión

1. Comprobar `git log -5 --oneline` y que `origin/feature/liquidacion-copilot-specialization` coincida con el `HEAD` publicado.
2. Confirmar en Heroku que `liquidacion.0063_resolucion_respaldo_registro` figura aplicada.
3. Probar un caso sintético de aprobación mensual del profesional:
   - elegir un profesional con más de una página;
   - verificar incluidos, excluidos, confirmados y totales actual/propuesto/diferencia;
   - confirmar el lote completo y comprobar que se aprobaron todos los elegibles, no sólo los 20 visibles;
   - verificar rollback/aviso si cambia el conjunto durante la confirmación;
   - con la sesión FACTURADA/PAGADA, comprobar que el Excel sólo aparece al completar ECO.
4. Probar un caso sintético de autoría en una sesión de noviembre:
   - abrir “Revisar este caso”;
   - verificar que sólo el candidato del DNI quede abierto;
   - confirmar autoría con motivo y comprobar la discrepancia conservada;
   - volver a Respaldos y verificar OK;
   - pasar a Horario e importes para aprobar monto.
5. El siguiente desarrollo esperado, si la prueba es satisfactoria, es mejorar la confirmación masiva de autoría segura, sin automatizarla cuando la fuente atribuye la práctica a otra persona.
6. Mantener TC, recarga incremental y evidencia manual externa fuera de este alcance inmediato.

## Cambios publicados

| Commit | Resultado |
| --- | --- |
| `1210f10d` | Circuito ECO en tres etapas, consolidación elegida por sesión, revisión económica en lote y controles de cierre. |
| `398ba97a` | Tarjetas y navegación unificadas; contexto de paciente/fuentes; actual vs propuesto; retorno desde detalles. |
| `9e2c76dc` | Filtros por etapa y profesional, búsqueda, avance ECO por profesional y documentación de recarga pendiente. |
| `ed7ff000` | Tarjeta verde para propuesta lista, instrucciones de confirmación y distinción respecto de una revisión ya confirmada. |
| `179823d1` | Ficha diagnóstica «Revisar este caso», candidatos EGES/Netterm y retorno conservando contexto. |
| `ca6f4b7a` | Recuperación de consolidación para enlaces incompletos; filtros, contadores, navegación y paginación coherentes. |
| `85ba7cd1` | Candidatos de la ficha limitados al mes exacto de la sesión y badge/acción separados visualmente. |
| `229d5cbf` | Resolución auditada por jefatura; migración `0063`; corrección de fecha/práctica y recálculo económico. |
| `e9dcb570` | Clasificación de confianza y resolución masiva de correcciones seguras por página. |

Estos commits se subieron a `origin/feature/liquidacion-copilot-specialization`. Antes de continuar con el trabajo actual, verificar con Git el último push y el despliegue Heroku. Los commits `229d5cbf` y posteriores requieren la migración `0063_resolucion_respaldo_registro`.

## Funcionamiento actual que hay que conservar

1. Se selecciona una producción confirmada que cubra el mes y se pulsa explícitamente «Usar esta consolidación para la sesión».
2. **Respaldos** compara las prácticas declaradas por el profesional con esa fuente. Confirmar respaldo acredita evidencia/autoría; no confirma importes ni horarios.
3. **Horario e importes** muestra también los registros con respaldo confirmado cuyo importe sigue pendiente. Se pueden filtrar por profesional y estado y buscar por paciente, DNI o práctica.
4. «Respaldo confirmado · por revisar importe» separa los candidatos económicos. «Con respaldo confirmado» incluye también revisiones económicas ya confirmadas. «Pendientes» incluye diferencias y otras tareas aún abiertas.
5. Las propuestas seleccionables se confirman con motivo obligatorio. El total seleccionado se calcula sólo sobre la selección visible. Hay hasta 20 registros por página: seleccionar visibles no selecciona todas las páginas.
6. Confirmar retiene profesional, búsqueda y filtro, y vuelve al inicio de la lista filtrada. Los detalles permiten regresar conservando la página.
7. El avance del profesional cuenta todos sus registros ECO de la sesión, independientemente de búsqueda, página o estado mostrado. No confundir «0 resultados» con «revisión completa».
8. **Resumen y cierre** reúne controles y orienta al siguiente paso. Cerrar, preparar RRHH, facturar y pagar se hace desde las acciones de la sesión según permisos y requisitos existentes.
9. «Revisión ECO completa» NO acredita por sí sola cierre, habilitación de descarga/envío del Excel ni pago. La disponibilidad real de exportación debe comprobarse en su vista y permisos.

Se aplica a ECO/DOP/ECOCAR; registros mixtos y otras modalidades requieren su revisión específica. No extender automáticamente el conteo por filas a TC.

## Lenguaje visual y navegación acordados

Usar como referencia `templates/liquidacion/respaldo_fuentes_preview.html` y `templates/liquidacion/circuito_consolidado.html`. No rehacer la estética ni crear un circuito alternativo.

- Encabezado oscuro con degradado slate/indigo, bordes redondeados, período y estado de sesión; enlace claro para volver.
- Tres pasos siempre reconocibles: Respaldos → Horario e importes → Resumen y cierre, con etapa activa y descripción breve.
- Filtros en una tarjeta compacta: profesional, estado, búsqueda, aplicar y limpiar. Conservar contexto al navegar; evitar enlaces con destinos genéricos o ambiguos.
- Tarjetas de registros con paciente, DNI, profesional, tipo de cobertura y fecha declarada. Tipo de cobertura no equivale al nombre de la obra social; el nombre disponible se muestra desde EGES.
- Tres paneles internos: prácticas/respaldo, importe actual guardado y propuesta. Mostrar diferencias y advertir cuando se aplicarán cambios.
- **Verde claro + «Lista para confirmar · falta tu OK»** sólo si existe propuesta disponible. No aplicar el verde por tener un respaldo parcial o sólo encontrado.
- **Confirmado:** tarjeta neutra, etiqueta «Importe confirmado» y texto que indica que no necesita seleccionarse otra vez. El color no sustituye la etiqueta.
- Pendientes con texto concreto y evidencia por práctica. No mostrar sólo «Revisar» sin explicar el motivo.
- Contexto de fuentes en un desplegable: fecha/hora de turno EGES; pedido, realización e informe Netterm por separado; profesional, sector y estado. Datos faltantes explícitos; no inventarlos.
- Enlaces con verbo/destino («Abrir detalle del registro / anular», «Abrir historial del ajuste / revertir») y regreso al mismo circuito.
- Mantener accesibilidad, etiquetas, selección por teclado, lectura móvil y botones de confirmación separados de navegación.
- Mantener IDs y atributos del controlador de selección económica. Ver `liquidacion/tests_ui_circuito.cjs` antes de cambiarlos.
- Tailwind compilado: `theme/static/css/tailwind.css`. Revisar el diff al compilar: no eliminar estilos globales por dependencias de Flowbite ausentes en un checkout. Evitar duplicar toda la hoja generada.

## Próximos pasos en orden

### 1. Validar un profesional de punta a punta (prioridad actual)

- Elegir un profesional y el filtro de respaldo confirmado por revisar importe.
- Comprobar que sólo se seleccionan propuestas válidas de ese profesional y página, que se explican las diferencias y que las confirmaciones persisten.
- Revisar todas las páginas hasta dejar sin pendientes ECO a ese profesional; no considerar un filtro vacío como prueba suficiente.
- Abrir Resumen y cierre y comprobar qué bloquea realmente cerrar/facturar y dónde debe actuar el usuario.
- Verificar el circuito existente de exportación/descarga del Excel y sus permisos. Definir con evidencia qué necesita para que el profesional pueda descargar y enviar; no prometer que el filtro o el verde lo habilitan.
- Corregir los problemas concretos de esta prueba sin cambiar reglas de dinero ni saltar RRHH/cierre. Si la sesión es compartida por varios profesionales, no crear un cierre individual contable sin revisar su modelo.

Avance implementado en el checkout:

- Cuando se elige un profesional, el circuito prepara y firma todos sus registros ECO elegibles del mes, aunque superen las 20 filas de una página.
- La confirmación muestra incluido/excluido/confirmado, total actual/propuesto/diferencia y rechaza el lote si cambia el conjunto.
- Excepciones no se incorporan al lote ni desaparecen al aprobar las demás.
- Si la sesión está FACTURADA/PAGADA y ese profesional no tiene pendientes ECO, aparece el enlace a su Excel definitivo; la URL también valida ese requisito en backend.

### 2. Resolver alertas con menos saltos

Implementado y publicado: **Revisar este caso** abre una ficha que conserva selección/filtros/página y permite:

- confirmar respaldo EGES exacto;
- corregir fecha/práctica desde una fila EGES canónica;
- resolver varias correcciones seguras de la página;
- dejar evento inmutable con antes/después, fuente, fila, autor, motivo y monto;
- pasar el registro a OK de respaldo y continuar luego por Horario e importes.

No se automatizan identidad, cantidad, fuente excluida, doble asignación ni sesión cerrada/facturada/pagada. La resolución de casos con autoridad dudosa debe conservar la discrepancia original y exigir decisión expresa de jefatura.

Trabajo de esta retoma posterior a `e9dcb570` (pendiente de commit/push al momento de esta nota):

- La ficha prioriza un único candidato con DNI coincidente.
- Los homónimos encontrados sólo por apellido/nombre quedan en un detalle colapsado.
- Si paciente, fecha, práctica, cantidad y estado coinciden pero la autoría de la fuente no coincide, se ofrece **Confirmar autoría por jefatura** con motivo obligatorio.
- Casos de referencia sin identificación: una práctica coincide en fecha y código, EGES la atribuye a otro profesional y Netterm no informa autoría. No resolver automáticamente; jefatura debe verificar con motivo y conservar la atribución original contradictoria.

Falta completar y validar:

- Completar en la ficha la visualización de decisiones vigentes y su trazabilidad, sin pedir dos veces la misma resolución.
- En «Sin respaldo», distinguir archivo/período incompleto, diferencia de identidad/código y declaración incorrecta. No aprobar evidencia inexistente para hacer desaparecer una alerta.
- Para declaraciones duplicadas o erróneas, conservar el registro válido y anular/corregir el otro con motivo e historial. No borrar directamente.
- Para autoría, conservar prioridad EGES y coincidencia válida de Netterm por informante o técnico; no equiparar técnico e informante como roles universales ni aprobar por nombre parecido.
- Evidencia externa/manual general con adjunto es una posibilidad pendiente de diseño, NO una funcionalidad existente. Definir permisos, motivo y trazabilidad antes de implementarla.

### 3. Recarga incremental de fuentes (después del circuito ECO)

Seguir [recarga-incremental-fuentes.md](recarga-incremental-fuentes.md). Estado: propuesta, no implementada. Prioridad técnica: EGES puede omitir cambios pendiente → informado en filas conocidas. Comparar versiones, mostrar diferencias, conservar historia, evitar duplicar vigentes y recuperar selectivamente decisiones no afectadas. Una recarga no modifica importes ni pagos automáticamente. Una fila ausente de un Excel filtrado no equivale a anulación.

### 4. Tomografía y configuración de Copilot

TC queda fuera del alcance inmediato. Pendiente definir e implementar regiones, realizaciones, contrastes/técnicas como atributos y exclusión de materiales, con sus alertas y pruebas; no trasladar sin revisión las reglas ECO.

Hay siete carpetas `.github/skills/` sin seguimiento: `colegiales-arranque-sesion`, `colegiales-review-critico`, `guardias-arquitecto-ux`, `liquidacion-decision-funcional`, `liquidacion-retoma-grupos-tarifarios`, `roadmap-ia-clinica-residentes`, `stitch-home-cardiologo`. Son trabajo ajeno conservado; no forman parte de los commits listados ni fueron revisadas integralmente. Revisarlas por separado antes de integrar; no eliminarlas ni publicarlas incidentalmente.

## Mapa de implementación

- `liquidacion/services_circuito_consolidado.py`: clasificación de etapas, vigencia, propuesta y confirmación económica transaccional.
- `liquidacion/views_circuito_consolidado.py`: filtros/profesionales, resumen y página económica.
- `liquidacion/presentacion_circuito.py`: presentación de fuentes, filtros y retorno interno seguro.
- `liquidacion/views.py`: Respaldos, confirmación individual/masiva y detalle de registro.
- `liquidacion/views_horario_consolidado.py`: aplicación/reversión individual ya existente.
- `liquidacion/services_cierre.py`, `services_auditoria.py`, `services_rrhh.py`: controles operativos del cierre. No sustituirlos por contadores visuales.
- `templates/liquidacion/includes/`: navegación, contexto de registro y fuentes compartidos.
- `docs/liquidacion/circuito-consolidado-eco.md`: comportamiento implementado del circuito.

## Límites y verificación

Leer `.github/instructions/liquidacion.instructions.md` y `.github/skills/liquidacion-operativo/SKILL.md`. El único motor económico es `RegistroEstudiosPorMedico.calcular_monto()`. Consultar no debe escribir. Mantener aprobaciones históricas, firmas, reversibilidad, permisos y bloqueos de sesiones cerradas/pagadas. No modificar producción real para probar.

Pruebas focales: `liquidacion.tests_circuito_consolidado`, `liquidacion.tests_respaldo_fuentes`, `node --test liquidacion/tests_ui_circuito.cjs`. Usar datos sintéticos y base temporal explícita; no apuntar las pruebas a Heroku. Ampliar a horario/cierre/RRHH si se modifican esos servicios. Si cambian modelos, verificar migraciones y compatibilidad con datos existentes.

Última validación de ficha de respaldo: 80 pruebas Django de circuito/respaldo y 3 de interfaz. Son comprobaciones locales; no sustituyen la prueba del usuario en Heroku ni certifican PostgreSQL/concurrencia.

Última validación anterior: 89 pruebas Django de circuito/respaldo y 3 de interfaz para resolución masiva.

Incidente Heroku `VariableDoesNotExist` al abrir la ficha con una URL antigua que sólo conservaba `?page=1`: corregido recuperando la consolidación vigente antes de construir el formulario y redirigiendo con mensaje si no existe ninguna fuente válida. Los enlaces nuevos incluyen explícitamente consolidación y lotes efectivos.

Resolución administrativa implementada en el checkout: jefatura puede confirmar un candidato EGES canónico o corregir sólo fecha/práctica con motivo obligatorio. Las correcciones seguras visibles pueden aplicarse en lote; los casos automáticos quedan separados de los manuales. La acción exige fuente incluida, identidad/profesional/estado/cantidad válidos, bloquea reutilización ambigua, recalcula con el motor canónico y guarda evento inmutable con antes/después y monto anterior/nuevo.

Trabajo nuevo de autoría/candidatos: 91 pruebas Django y 3 pruebas de interfaz.

Validación de cierre por profesional: 142 pruebas Django de circuito/respaldo/cierre y 3 pruebas de interfaz. Incluye aprobación completa con 21 registros en dos páginas, rechazo de conjunto obsoleto, exclusión de excepciones, rollback atómico, bloqueo de Excel definitivo con ECO pendiente y revisión visual responsive de los bloques de aprobación mensual/página.

La aprobación mensual se muestra al elegir cualquier profesional, incluso con cero elegibles: presenta confirmados/excluidos y los motivos concretos de exclusión. Cuando hay un conjunto mixto, permite aprobar los listos y mantiene las excepciones abiertas con detalle colapsado; no oculta el bloque por un `ValidationError` aislado.

Implementado y publicado en la rama: anulación por práctica (`RegistroEstudio`) dentro de un registro compuesto. No borra ni anula las otras líneas; recalcula monto/regiones, excluye la línea anulada de respaldo/exportación y guarda `AnulacionRegistroEstudio` inmutable. Requiere migración `0064_anulacion_registro_estudio`.

Al terminar cada intervención, actualizar esta guía y el documento funcional con qué quedó implementado, qué sigue pendiente, pruebas ejecutadas, commit/push y despliegue realmente realizado. No guardar pacientes, documentos personales ni secretos en documentación o pruebas.
