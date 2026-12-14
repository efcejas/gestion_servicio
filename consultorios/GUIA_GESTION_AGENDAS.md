# Gestionar una agenda de Consultorios

## Recorrido para Administración

**Profesional → Buscar franja → Revisar impacto → Confirmar agenda → Actualizar EGeS**

1. **Identificar al profesional.** «Con usuario» (interno): ya tiene cuenta en la plataforma; elegí la existente. «Sin usuario» (externo): tiene o necesita una ficha para agendar, pero no inicia sesión por esa ficha. Buscá primero por nombre o matrícula para no duplicar. Esto no define relación laboral, especialidad ni habilitación.
2. **Buscar una franja.** Indicá práctica, día y horario, fecha de inicio y frecuencia (única, semanal o cada dos semanas). Para una quincenal, confirmá la primera fecha real de atención. Revisá sala, equipo y conflictos del profesional en todas las fechas evaluadas; si la búsqueda tiene un límite, mostralo.
3. **Elegir qué hacer.** Mostrá primero las franjas libres que sirvan para la práctica. Una franja de residentes marcada «Reubicable» no está libre: para usarla, el sistema debe mostrar quién queda afectado, qué fechas cambian y la alternativa concreta o la decisión explícita de dejarla pendiente. No desplaces automáticamente una reserva fija, una agenda de planta o una especializada. Si hay turnos en EGeS, revisalos antes de confirmar.
4. **Confirmar desde la primera fecha de cambio.** Mostrá antes y después: profesional, sala, práctica, horario, frecuencia, vigencia y las agendas afectadas. No cambies semanas pasadas ni la quincena alterna por error. Registrá responsable y fecha del cambio para supervisión.
5. **Cerrar en EGeS.** La bandeja indica el cambio pendiente. Actualizá EGeS y marcá la tarea como hecha solo después de comprobarlo. El tablero no escribe en EGeS.

## Accesos del piloto

- **Administración de Consultorios:** inicio, grilla, disponibilidad, profesionales, creación y edición de agendas, ausencias, reemplazos acordados, EGeS e historiales. La reubicación guiada de agendas de residentes requiere pruebas específicas; no equivale a habilitar el migrador completo.
- **Consulta:** disponibilidad, grilla y agenda de sala sin edición. No ve motivos de licencia ni accede al historial administrativo.
- **Jefatura:** supervisión, historial y excepciones sobre agendas fijas o especializadas. Sin cambios al resto de los módulos ni al rol administrativo general.

## Primer caso de prueba

Alta ficticia para ecografía general semanal. Comparar una sala libre con equipo y una franja ya ocupada por residentes. Probar que confirmar la primera no altera agendas ajenas; para la segunda, verificar que no se mueve nada sin revisar las fechas y el destino del bloque desplazado. Estado: guía del piloto; todavía no otorga permisos ni cambia agendas.

## Consultas y ausencias en la copia de prueba

- **Resumen → Buscar franjas disponibles:** probar una semana y una quincena. No crea una agenda ni hace reservas. Una alerta de reubicación no indica disponibilidad.
- **Grilla semanal:** combinar profesionales desde el selector o activar «Solo residentes» para incluir grupos sin persona asignada. Cuando un enlace apunta al bloque, verificar que se destaque brevemente.
- **Ausencia de un turno con cobertura residente:** confirmar al residente y, si el cambio manual ya está hecho, registrar EGeS en la misma pantalla. Si no, la tarea queda pendiente una sola vez. No hay comunicación automática a EGeS.
- **Ausencia especializada sin cobertura:** registrar la deshabilitación manual en EGeS y cerrar la ausencia. La agenda sale de pendientes, queda en historial y la franja sigue reservada.

## Cobertura de varias fechas y otro uso de sala

- Desde **Resolver ausencia**, confirmá la misma práctica con un profesional activo (usuario interno o ficha externa). Marcá solo las fechas aceptadas. Si alguna ya no está disponible, no se guarda ninguna de las seleccionadas. Las que no marcaste siguen como estaban.
- Si las fechas seleccionadas ya se actualizaron en EGeS, dejá constancia ahí mismo. Si no, queda una instrucción por fecha, sin duplicar la baja original pendiente.
- Para otra práctica, primero **Cerrar sin cobertura**, luego **Ofrecer franja para otra práctica** si verificaste sala, equipo y tipo de estudio. La oferta es manual, solo para ese día y no entra en el buscador de franjas recurrentes.
- Tras una aceptación, **Confirmar nueva agenda** genera una agenda extra para esa fecha, no un reemplazo de la práctica original. Al confirmar se vuelven a chequear cruces y equipamiento.
- Si reaparece el titular, no restituir ni cancelar automáticamente. La nueva agenda queda visible y el cambio requiere revisar los cruces de esa fecha.
- Siguiente etapa: habilitar el perfil específico de Administración de Consultorios, comprobar permisos por acceso directo y revisar el recorrido en pantalla chica, antes de integrar a Refactor. Ofertas y notificaciones a residentes quedan para después.

## Alta y baja de accesos

1. Compartir exclusivamente el acceso «Registro para Consultorios». Cada administrativa indica su nombre, correo y contraseña. Este registro no asigna un rol general: la cuenta entra en modo de solo lectura a Consultorios.
2. Desde Django Admin, Usuarios, abrir la cuenta solicitante y agregar el grupo «Administración de Consultorios». No marcar «Staff» ni «Superusuario», no asignar un rol general y conservar el grupo «Registro de Consultorios».
3. Para retirar el acceso, quitar solo «Administración de Consultorios». La cuenta vuelve a solo lectura, sin borrar su historial ni desactivar a las demás personas.
4. El grupo permite gestionar agendas, fichas de profesionales, ausencias y constancias de EGeS, y consultar Agendas extra. No permite configurar salas, borrar bloques, aprobar extras, migrar agendas completas ni entrar a otros módulos. Los médicos residentes mantienen solo lectura dentro de Consultorios; el cambio no les quita sus accesos en otros módulos. Jefatura conserva sus accesos vigentes.
5. Antes de habilitar cuentas reales, validar en el entorno de destino el ingreso, la revocación, los accesos directos y la política de asignación de roles del registro general, que no se modifica con este cambio.
