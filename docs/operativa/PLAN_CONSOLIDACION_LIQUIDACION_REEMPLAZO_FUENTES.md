# Consolidación, respaldo económico y reemplazo de fuentes

Estado revisado al 03/12/2026: implementado en la rama `feature/eges-netterm`, conservando los cambios de Copilot. Estructura aplicada en local con respaldo. Sin retiros ni ajustes económicos ejecutados sobre datos reales. Avance preparado para commit e integración en `feature/liquidacion-copilot-specialization`; el despliegue de Heroku queda a cargo del usuario.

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
