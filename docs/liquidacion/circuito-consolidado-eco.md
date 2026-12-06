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
