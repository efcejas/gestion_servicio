# Consolidación, respaldo económico y reemplazo de fuentes

Estado revisado al 03/12/2026: implementado en la rama `feature/eges-netterm`, conservando los cambios de Copilot. Estructura aplicada en local con respaldo. Sin retiros ni ajustes económicos ejecutados sobre datos reales. Avance preparado para commit e integración en `feature/liquidacion-copilot-specialization`; el despliegue de Heroku queda a cargo del usuario.

## Próximo piloto: Tomografía en Estadísticas (10/12/2026)

**Objetivo:** subir los Excel de EGeS y Netterm desde el flujo existente de **Estadísticas → Validar producción**, filtrar por TC y período de realización, y comprobar que el total refleje estudios efectivamente realizados. No crear otro módulo. Primero vista previa en entorno de prueba; no modificar Liquidación, honorarios, pagos, reglas de ECO, Consultorios ni producción.

### Qué importar y contar

1. Usar como piloto el export de EGeS **«TC octubre 26»** y el export de Netterm correspondiente. Conservar código, descripción, pedido/identificadores, fecha, estado y fuente para explicar el conteo. No subir los Excel reales ni datos de pacientes al repositorio; usar ejemplos anonimizados o ficticios en tests.
2. Separar **prácticas**, **materiales**, **marcadores** y **casos a revisar**. Excluir del conteo contrastes de marca, medicación, descartables y soluciones según la pestaña «Materiales». El genérico **Contraste (3010000/0)** se vincula al estudio y lo marca como con contraste; no suma otra práctica. Si no se vincula con certeza, queda para revisión. No contar cancelados ni tomar un turno como prueba de realización.
3. Consolidar por estudio, no por fila. Preferir EGeS para código y práctica; Netterm aporta realización y estudios sin EGeS cuando estén comprobados. Si es el mismo estudio en ambas fuentes, contar uno y conservar ambos respaldos. Si una TC de abdomen y pelvis está combinada en EGeS y desglosada en Netterm, contar una práctica combinada solo si se verifica que corresponde al mismo examen; conservar las tres referencias. Los emparejamientos ambiguos quedan visibles, sin fusionar automáticamente.
4. **Estadísticas usa la fecha de realización** para el mes de producción; la fecha del turno de EGeS y la fecha del pedido de Netterm no equivalen a realización. Si no se puede determinar el período de realización con evidencia suficiente, mostrar el caso aparte. La fecha del informe definitivo para honorarios pertenece al circuito de Liquidación y no se modifica en este piloto.

### Comprobación antes de habilitar

- El relevamiento de EGeS de octubre encontró **1.987 filas**: **732** coincidían con «Materiales» y **79** eran el marcador genérico «Contraste». Las **1.176** restantes son filas candidatas, **no** el total de estudios. Volver a comprobar el desglose con el archivo utilizado y explicar discrepancias.
- La vista previa debe mostrar filas por fuente, excluidas por materiales/cancelación, marcadores, coincidencias, estudios aportados solo por cada fuente y casos a revisar. Verificar que el total de TC no se duplique al incorporar Netterm ni al reimportar el mismo archivo.
- Probar con una muestra controlada: TC que figura en ambas fuentes, TC que solo está en Netterm, TC de abdomen y pelvis combinada, material, marcador sin asociación inequívoca, y estudio realizado en octubre e informado en noviembre (cuenta en octubre en Estadísticas). Verificar que el conteo de ECO no cambie.
- **Después del piloto**, relevar por separado Resonancia y Densitometría. Reutilizar el mecanismo de importación y validación, no copiar catálogos ni reglas de TC a las otras modalidades. La implementación y sus resultados quedan pendientes; esta sección solo documenta el alcance.

## Objetivo

Usar la producción confirmada para contrastar los registros profesionales una sola vez. Permitir reemplazar un lote incorrecto identificando todos sus efectos, sin perder trazabilidad ni modificar pagos silenciosamente.

## Reglas acordadas

- EGES es la fuente principal; Netterm aporta prácticas adicionales efectivamente realizadas. La ausencia en EGES no demuestra que un estudio sea de internación o en lecho.
- Comparar paciente, práctica, fecha y autoría. No reutilizar una misma práctica consolidada para aprobar dos declaraciones profesionales.
- Admitir orden distinto de nombre y apellido, tildes y puntuación. No dar por equivalentes abreviaturas ambiguas; guardar equivalencias verificadas con autor y motivo.
- Una discrepancia de profesional entre fuentes requiere revisión visible.
- Con respaldo EGES, conservar su horario y las reglas vigentes. Para prácticas aportadas sólo por Netterm, usar exclusivamente fecha y hora de realización; nunca sustituirlas por pedido o informe.
- Sin realización completa o ante contradicción, dejar pendiente la clasificación económica.
- Aplicar reglas de rol, práctica, jornada, feriados y vigencia en el motor económico existente. Tener respaldo no certifica por sí solo cantidad económica, horario ni monto.
- Mostrar diferencias económicas antes de aplicarlas y exigir confirmación autorizada. No recalcular registros históricos en masa.

## Secuencia de implementación

La secuencia siguiente conserva el alcance acordado. El circuito actual permite confirmar y revertir ajustes de residentes ECO/Doppler y retirar fuentes con historial. Las correcciones contables de sesiones cerradas o pagadas se identifican, pero deben resolverse por separado: no se generan notas de crédito ni se reescribe lo pagado.

1. **Cerrar el respaldo desde consolidación.** Revisar el cambio pendiente de Copilot, comprobar deduplicaciones y realizaciones independientes con consolidaciones generadas por el recorrido real. Congelar o versionar la evidencia de autoría utilizada y hacer visibles contradicciones. Probar cambios posteriores de las fuentes y validez de aprobaciones.
2. **Incorporar horario Netterm.** Preparar una propuesta económica desde la realización consolidada con fuente explícita. Extender la trazabilidad, actualmente específica de EGES, sin simular una fila EGES. Mantener un único motor de cálculo. Agregar confirmación y reversión auditable.
3. **Inspeccionar impacto de reemplazo.** Acción de admin sólo para superusuario: seleccionar lote EGES o libro Netterm y mostrar filas, revisiones, consolidaciones, aprobaciones de respaldo, sesiones y ajustes económicos dependientes. Incluir referencias guardadas en JSON, no sólo relaciones de base de datos.
4. **Retirar o eliminar la fuente.** Eliminar físicamente sólo si no destruye historial protegido. Si existe historial, conservarlo e invalidar su uso vigente mediante eventos auditables; excluir la fuente retirada de nuevas selecciones y resultados vigentes. Invalidar consolidaciones completas que dependían del lote; nunca conservarlas parcialmente como aprobadas.
5. **Revertir efectos autorizados y reemplazar.** En sesiones modificables, mostrar una propuesta de reversión de los ajustes atribuibles a esa fuente, comprobando que no existan cambios posteriores incompatibles. Usar el circuito existente cuando corresponda. Registrar motivo, usuario y valores anteriores/nuevos. En períodos pagados no reescribir lo pagado: registrar corrección por el circuito contable correspondiente.
6. **Importar, consolidar y comparar nuevamente.** Vincular el lote sustituto con el retirado, mostrar diferencias de pacientes, prácticas y montos, y pedir nuevas confirmaciones. Conservar declaraciones profesionales originales. Permitir reemplazar por contenido idéntico sin romper deduplicación de importaciones ni otras versiones de Netterm.

## Hallazgos del código revisado

- Los cambios pendientes de respaldo incorporan `ProduccionValidada` como fuente opcional; pasaron las 31 pruebas focales existentes. Esto no demuestra todavía el funcionamiento de todo el circuito económico.
- La autoría se consulta desde filas actuales EGES/Netterm, mientras las prácticas provienen del resultado consolidado. Falta cerrar la política de versionado y probar cambios posteriores.
- Existen relaciones protegidas hacia lotes y filas, tanto de conciliación como de historial económico. No sustituir estas protecciones por borrado en cascada.
- Producciones confirmadas y validaciones de respaldo tienen referencias de fuentes en JSON: borrarlas del admin estándar no garantiza retirar todos sus efectos.
- Existe `revertir_lote_horario_eges_residentes`; verificar sus precondiciones y el historial vigente antes de reutilizarlo para una fuente retirada.
- El historial horario de residentes exige lote y fila EGES. La ampliación Netterm necesita representación explícita de origen y pruebas, no rellenar esos campos con datos artificiales.

## Verificación requerida

- Horario exacto de inicio y fin de franja, feriados, fin de semana, realización en otro día, dato ausente y diferencia con pedido/informe.
- Roles, prácticas y excepciones económicas existentes; ausencia de escrituras durante la vista previa.
- Autores equivalentes, homónimos, abreviaturas, contradicciones entre fuentes y cambios posteriores a una aprobación.
- Duplicados de una y ambas fuentes, prácticas independientes, componentes y otras regiones conservadas.
- Reemplazo de EGES y Netterm, referencias entre versiones Netterm, fuentes compartidas entre consolidaciones y dependencias económicas.
- Permisos, confirmación de impacto vigente, transacción, concurrencia, doble envío y reversión repetida.
- Registros profesionales conservados, sesiones pagadas intactas e historial de sustitución recuperable.

## Fuera de las acciones ejecutadas

Se aplicaron únicamente las tres migraciones de estructura nuevas en la base local después de respaldarla. Se verificaron iguales todos los registros anteriores de 144 tablas; Django agregó dos tipos de contenido y ocho permisos de administración. No se retiraron fuentes ni se cambiaron registros profesionales o montos reales. Los cambios previos del usuario o Copilot se conservan.

## Uso del circuito implementado

- Liquidación → Respaldo EGES + Netterm: seleccionar una consolidación vigente, revisar y confirmar respaldos. En registros de residentes, abrir **Revisar horario y monto desde lo consolidado**. La vista previa explica fuente, fecha, hora, clasificación y monto. Aplicar exige motivo y confirmación; un ajuste vigente puede revertirse desde la misma pantalla.
- Se exige respaldo confirmado de todas las prácticas descontables, cantidad económica inequívoca de una unidad y una franja común por registro. Casos de cantidades mayores, franjas mezcladas o sin autoría/realización confiable quedan pendientes; no se infieren cantidades económicas desde una deduplicación estadística.
- Admin → lotes EGES o Netterm → seleccionar un lote → **Retirar lote incorrecto y revisar sus efectos**. Sólo superusuario. La confirmación muestra el impacto e invalida el uso vigente de la fuente y sus consolidaciones, revierte los ajustes compatibles de sesiones modificables y conserva el historial. Las sesiones cerradas/pagadas quedan identificadas para corrección y se advierten en la pantalla de respaldo.
- Los controles y revisiones de una fuente retirada no sirven como aprobaciones vigentes. Sus versiones se mantienen sin reiniciar la numeración. Se admite reimportar filas o archivos retirados sin eliminar los originales históricos.
- El retiro no traslada automáticamente revisiones al archivo reemplazante. Hay que importar y consolidar nuevamente; los registros declarados por profesionales se conservan.

## Validación y límites conocidos

- Última comprobación focal: 54 pruebas de respaldo y horario aprobadas. También pasaron las cinco pruebas del controlador de consolidación.
- Migraciones completas verificadas en SQLite temporal, además de pruebas de los servicios y del recorrido de consolidación.
- La revisión inicial detectó diez fallos previos de Liquidación. Copilot corrigió el filtro de auditoría ECO, conservando Doppler con revisión EGES pendiente, y actualizó nueve pruebas desactualizadas de reglas históricas, exportación y textos. No se quitó la exigencia de respaldo horario desde octubre de 2026.
- Verificación conjunta del 03/12/2026: 865 pruebas de `eges_import` y `liquidacion`, sin fallos, una omitida. Se ejecutaron en SQLite en memoria con `TEST.MIGRATE=False`. Las cinco pruebas del controlador de consolidación también pasaron; no faltan migraciones por generar y `git diff --check` está limpio.
- No se probó concurrencia real entre transacciones PostgreSQL en este entorno SQLite. Se usan bloqueos, firma de propuesta y comprobación antes de escribir; resta validar ese comportamiento en PostgreSQL antes de desplegar.
