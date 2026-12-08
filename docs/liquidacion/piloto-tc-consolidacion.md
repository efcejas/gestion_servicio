# Piloto TC: consolidar EGeS y Netterm sin duplicar producción

Estado: criterios y pruebas pendientes de implementar y ejecutar. Alcance: **Estadísticas → Validar producción**, sin cambiar ECO ni tocar importes, cierres o datos de producción en esta etapa. Liquidación reutilizará la consolidación confirmada.

## Riesgo encontrado en la rama

En `eges_import/services_conciliacion.py`, el cruce exacto busca DNI + código + fecha de pedido de Netterm contra la fecha de turno de EGeS. En `services_produccion.py`, una coincidencia inequívoca se conserva como una sola práctica. Lo que no encuentra pareja puede quedar como `SOLO_NETTERM` y sumarse. En TC, «no encontré pareja exacta» no equivale a «es otra práctica»: el código y la fecha pueden diferir entre fuentes. Agregar una barrera de duplicados antes de dar por confirmado el aporte Netterm, limitada al piloto TC.

## Reglas

1. Conservar filas originales, lotes, modalidad, identificadores, fechas de pedido/turno/realización/informe y autoría. Consolidar versiones repetidas de una fila Netterm sin sumar otra realización; si no se puede decidir vigencia, mostrar una excepción. No usar paciente + día ni número de pedido como clave única. En la muestra hay pedidos con varias prácticas definitivas.
2. Vincular **una sola vez** cuando las fuentes describen el mismo acto y hay evidencia inequívoca: identidad verificada, código igual o equivalencia de TC aprobada, fechas compatibles y, cuando ayude a distinguir actos, hora/referencia disponible. Guardar referencias de ambas fuentes. No reutilizar la misma práctica para respaldar dos filas de honorarios. Una regla de varios componentes que representen una sola práctica debe estar explícitamente validada, no inferirse por texto parecido.
3. Antes de permitir `SOLO_NETTERM` en el total confirmado, buscar una posible contraparte de TC con identidad y fechas compatibles aunque cambie el código. Candidato incierto (fecha desplazada, código no homologado, varias prácticas posibles o fuente EGeS de cobertura incompleta) va a revisión y **no suma como adicional** hasta decidir. Mostrar por qué y qué evidencia se comparó. Mantener los dos actos cuando haya evidencia de que son distintos.
4. Excluir insumos de producción médica sin borrar el origen. `3010000/0` es un marcador de la TC asociada, no un segundo estudio ni un adicional de honorario. Si hay varias candidatas, no propagarlo a todas. Contraste solo oral conserva tarifa de TC sin contraste. No asumir vía a partir de un marcador ambiguo. Procedimientos guiados conservan categoría separada hasta validar reglas propias.
5. **Estadísticas:** fecha de realización. **Liquidación:** fecha de informe definitivo y médico informante. Preservar ambas fechas en el acto consolidado. Que un informe pase al mes siguiente no crea una segunda práctica.

## Aceptación del piloto

- Misma TC en las dos fuentes → total confirmado **1**, con dos referencias. Cambiar código por una equivalencia aprobada o desplazar fecha de pedido manteniendo la misma realización no agrega una segunda práctica. Caso parecido sin evidencia suficiente → alerta, no aporte adicional.
- Dos TC distintas del mismo paciente/día → **2** cuando se distinguen por práctica o evidencia del acto. Un pedido con varios componentes no se colapsa ni se expande sin regla aprobada.
- Segunda carga del mismo archivo o de una versión que reemplaza «pendiente» por «definitivo» → no se agrega otra práctica. Omitir un registro en un Excel filtrado no equivale a anularlo.
- TC más marcador de contraste más insumos → **1** práctica; si el marcador puede pertenecer a más de una, mostrar excepción. TC realizada en octubre e informada en noviembre → una realización en octubre y una eventual liquidación en noviembre, nunca duplicada.
- Mostrar conteos separados: base EGeS, enlazadas (sin aporte adicional), aporte nuevo de Netterm validado, posibles duplicados pendientes y excluidas por motivo. La reconciliación debe cerrar: total confirmado = base EGeS incluida + aporte nuevo Netterm validado.
- Primero pruebas sintéticas y después vista previa de octubre en el entorno autorizado, sin publicar, aprobar honorarios ni incorporar datos de pacientes al repositorio.

**Regla confirmada para Estadísticas:** si el mismo examen figura en EGeS como «TC abdomen y pelvis» y en Netterm figura desglosado como «abdomen» y «pelvis», se cuenta **una práctica combinada** cuando la identidad, el pedido o evidencia del acto y las fechas permiten vincular inequívocamente las tres filas. Conservar ambas referencias Netterm como componentes de la práctica; ninguna suma aporte adicional. Si hay dos exámenes independientes o la evidencia no alcanza, no agrupar automáticamente. Prueba específica: 1 fila combinada EGeS + las 2 filas componentes Netterm del mismo examen → 1 práctica confirmada, con las 3 referencias intactas. Esta regla no define la tarifa ni cuántas unidades de honorario aplicar.
