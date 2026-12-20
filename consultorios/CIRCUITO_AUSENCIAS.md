# Ausencias y coberturas: revisión operativa

## Qué cambia en esta rama

Desde **Ausencias → Reportar ausencia**, Jefatura puede buscar un profesional
interno o externo y revisar todas sus agendas nominales antes de confirmar,
incluso para un solo día. La vista previa identifica fechas canceladas,
alternancias y ausencias ya registradas. Si no hay ocurrencias nuevas, no se
guarda nada. Si hay asignaciones temporales vigentes en el período, el circuito
se bloquea para revisarlas aparte: todavía no registra esas ausencias.

Jefatura también puede iniciar el reporte desde Profesionales: la lista separa
usuarios médicos de fichas sin cuenta y permite buscar por nombre y filtrar por
estado, incluso si no tienen bloques. Solo los activos ofrecen el reporte; la
ficha externa ofrece el mismo acceso. El profesional queda precargado y la fecha se elige en el
formulario. Volver o cancelar conserva la pantalla de origen y sus filtros;
confirmar lleva siempre a la bandeja de Ausencias. Las acciones de reporte y
la lista de internos no se agregan a los demás perfiles.

1. Desde la grilla, **Reportar ausencia** abre con el profesional y la fecha del bloque. Para Jefatura usa la vista previa por profesional; Administración conserva por ahora el formulario anterior. Para un rango, se respetan vigencias, alternancias y cancelaciones puntuales.
2. La grilla semanal, el calendario por consultorio y la vista del día marcan **Ausente · necesita cobertura** o **Ausente · revisar agenda y sala**. Se conserva la reserva: no se promete una sala libre por el solo hecho de que falte el profesional. La etiqueta no revela el motivo.
3. **Resolver ausencia** permite a Administración revisar la fecha, ver candidatos cuando la práctica admite cobertura y confirmar solo después de acordarlo con alguien. No se envían mensajes a residentes. La pantalla excluye ausencias, rotaciones externas y cruces registrados, y los vuelve a comprobar al confirmar. Cuando el bloque exige un año, el selector lo respeta.
4. **Bandeja EGeS** es el paso manual final. Si la tarea de deshabilitar aún está pendiente, confirmar reemplazo la convierte en una tarea de reasignación en vez de sumar una orden contradictoria. Si la deshabilitación ya se ejecutó, queda en el historial y se crea una tarea nueva. La grilla distingue la confirmación interna de la ejecución manual en EGeS al llevar a estas dos pantallas; no escribe en EGeS.

## Qué haría después de validar este recorrido

- **Opción mínima para enero:** una bandeja por semana con grupos R2/R3/R4. La administrativa o el referente coordina la aceptación fuera del sistema y selecciona al residente en Consultorios. Recomendada para el piloto: muestra dónde falla el proceso antes de automatizarlo.
- **Opción con ofertas dentro del sistema:** sólo publicar las franjas aprobadas, en la bandeja del año habilitado. Notificar al referente con un resumen por lote, no a cada residente por cada franja. Aceptar, rechazar o vencer devuelven la oportunidad a pendientes. No ofrecer a otro año automáticamente hasta definir la regla. La aceptación se registra antes de confirmar a la persona y mandar la tarea a EGeS.
- **Opción con cupos y sugerencias:** configurar por año los cupos intra/extra y qué prácticas puede cubrir cada grupo. Ordenar por carga confirmada respecto del cupo; usar rotación o sorteo sólo para desempatar. Una oferta pendiente no consume cupo. Mantener disponibles las validaciones de licencia, rotación y horarios.
- **Especialistas y reutilización de sala:** el aviso no equivale a «libre». Confirmar primero si se conserva o se cierra la agenda original en EGeS; luego revisar sala, equipo, práctica y profesional antes de ofrecer otra agenda. Mantener separada esa decisión de la cobertura por residentes. No ofrecer un bloque especializado sólo porque la sala parece vacía.

## Prueba de escritorio con datos ficticios

- Una licencia de tres lunes debe marcar esos tres, no el cuarto. Probar un bloque quincenal dentro del mismo rango y una fecha ya cancelada.
- Probar una agenda general que admite residentes y una especializada que no. Ver las tres vistas, confirmar un residente y comprobar que se crea o se actualiza una sola tarea operativa en EGeS.
- Con una cuenta administrativa, abrir la tarea y marcarla ejecutada sólo después de completar el paso manual en el contexto de prueba. Con una cuenta de residente, comprobar que no se puede confirmar una cobertura.
