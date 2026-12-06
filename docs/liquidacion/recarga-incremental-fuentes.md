# Recarga incremental de EGES y Netterm

Fecha: 2026-12-06. Estado: propuesta para desarrollo, todavía no implementada.

## Objetivo

Permitir subir nuevamente el Excel de un período para incorporar estudios nuevos y cambios de estado, profesional u otros datos relevantes, sin duplicar producción ni perder las revisiones ya realizadas. Las declaraciones del profesional son otro origen: sus nuevas cargas se detectan al volver a consultar Liquidación; no provienen de estos Excel.

## Comportamiento verificado antes del desarrollo

- EGES: el mismo archivo por huella devuelve el lote existente. Un archivo diferente incorpora filas nuevas; la deduplicación actual puede omitir una actualización de una fila ya conocida, incluso pendiente → informado. No afirmar que actualiza todos los cambios.
- Netterm: el mismo archivo devuelve el lote existente. Otro archivo conserva observaciones nuevas, reiteradas o actualizadas con referencias anteriores; no sobrescribe la historia. Elegir versiones distintas puede requerir resolver vigencia incierta.
- Las producciones confirmadas son fotografías históricas. Importar no modifica por sí solo esa producción, sus respaldos aprobados ni sus importes.

## Recorrido propuesto

1. Subir el nuevo Excel, identificando fuente, modalidad y período cubierto.
2. Mostrar una vista previa: sin cambios, nuevos, actualizados y ambiguos. Para cada actualización, mostrar antes/después y campos afectados.
3. Confirmar la incorporación. Conservar el original y una versión nueva; marcar cuál es vigente sólo cuando la identidad de la fila sea inequívoca.
4. Preparar una nueva revisión de consolidación con las fuentes vigentes. No sumar simultáneamente la versión anterior y la nueva.
5. Recuperar decisiones previas únicamente cuando siguen siendo válidas para la misma práctica y la evidencia pertinente no cambió. Mostrar qué se conserva y qué se reabre.
6. Confirmar explícitamente la nueva producción y su selección para Liquidación. Conservar la producción anterior y el motivo del reemplazo.
7. Revisar sólo los respaldos y propuestas económicas afectados. Ninguna importación aprueba montos, cierra sesiones ni cambia pagos por sí sola.

## Identidad y datos a comparar

- Separar clave estable de la práctica y huella de contenido. Estado, profesional y horarios que pueden actualizarse no deben impedir reconocer una versión de la misma fila.
- Auditar las columnas reales de ambos importadores antes de fijar la clave: identificador de ingreso/pedido cuando exista, paciente, práctica/código y discriminador de línea. Un pedido puede incluir varias prácticas y dos filas iguales pueden ser realizaciones distintas.
- No usar sólo DNI + día + código ni sólo cercanía horaria para deduplicar.
- Comparar estado/anulación, paciente/documento, práctica/código, cantidad, profesional EGES, informante y técnico Netterm, fechas y horas de turno/pedido/realización/informe, sector, atención y cobertura disponibles.
- Distinguir cambios de escritura normalizables (mayúsculas, tildes, espacios) de cambios de identidad, autoría o clínica. No eliminar el valor original.
- Cambios en campos ajenos a una decisión no deberían reabrirla innecesariamente. Un cambio de autoría, cantidad o fuente horaria debe revalidar los controles que dependen de ese dato.
- Pendiente → definitivo puede habilitar una práctica que aún no contaba; no crea otra realización si es la misma línea. Una regresión o anulación también se conserva y requiere revisar su efecto.
- Una fila ausente del archivo nuevo no equivale a anulación: puede ser un Excel filtrado o incompleto. El reemplazo total del período necesita alcance explícito.
- La versión más reciente no gana automáticamente cuando hay conflicto de identidad o múltiples candidatas.

## Protección de revisiones y dinero

Mantener IDs/eventos originales; agregar relación de versiones y trazabilidad de reemplazo. No eliminar revisiones para limpiar la interfaz. Propagar invalidación sólo a evidencias afectadas, sin transferir confirmaciones basándose únicamente en nombres o números de fila internos.

Para sesiones abiertas/en revisión, mostrar diferencias y proponer recálculo usando el motor económico existente con confirmación explícita. Para cerradas/facturadas/pagadas, conservar lo aprobado y pagado; usar el circuito de reapertura/corrección auditable que corresponda. Nunca recalcular historia al importar.

## Etapas de implementación

1. Diagnóstico y pruebas de claves/columnas de EGES y Netterm con archivos sintéticos.
2. Vista previa de diferencias y persistencia de versiones. Prueba especial de EGES pendiente → informado.
3. Selección de versiones vigentes en la consolidación, sin duplicar realizaciones.
4. Recuperación selectiva de decisiones y reapertura sólo de los controles afectados.
5. Integración explícita con Liquidación y sus propuestas económicas.

## Pruebas de aceptación

- Repetir el mismo archivo no suma filas vigentes ni prácticas.
- Agregar un estudio conserva los anteriores e incorpora sólo el nuevo.
- Pendiente → definitivo habilita la misma práctica una vez.
- Actualizar profesional/técnico, cantidad u hora reabre sólo la verificación pertinente.
- Dos realizaciones legítimas siguen siendo dos; varios pedidos de una sola realización siguen pudiendo resolverse como una.
- Una exportación parcial no elimina las filas ausentes.
- Dos importaciones concurrentes o repetir una confirmación no duplican versiones vigentes.
- Las revisiones previas y producciones históricas permanecen consultables.
- Ninguna recarga modifica importes ni pagos automáticamente.

## Configuración de Copilot observada

Al revisar el 2026-12-06, la rama remota de especialización coincide con el commit `398ba97a`. No aparecieron nuevos commits remotos pendientes de integrar en esa rama. Hay siete carpetas locales sin seguimiento bajo `.github/skills/`: arranque de sesión, revisión crítica, arquitectura UX de guardias, decisión funcional de Liquidación, retoma de grupos tarifarios, roadmap de IA clínica y home de cardiología. No fueron incorporadas ni modificadas como parte de esta documentación; requieren revisión de su contenido antes de integrarlas.
