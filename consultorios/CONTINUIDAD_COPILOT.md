# Continuidad de Consultorios

Registro de la revisión visual al 22/12/2026. Alcance: Consultorios; preservar
los cambios locales existentes y no adelantar formularios de otros módulos.
Al redactar este registro todavía no se había realizado commit, push ni despliegue.

## Organización de agendas de residencia

- En Residencia, la referente y Jefatura acceden a Agenda fija, Fecha puntual
  y Coberturas extraordinarias. Los demás residentes conservan su perfil.
- Agenda fija exige año y frecuencia semanal o quincenal. La aprobación de
  Jefatura se realiza una vez por propuesta. El plan mensual muestra las fechas
  vigentes y permite asignar o cambiar el nombre por fecha. La fecha final es
  opcional. Para modificar el horario se conserva el circuito de propuestas.
- Fecha puntual fuerza una sola fecha en el servidor. Ambos accesos usan
  la vista de propuestas existente. La entrada desde la grilla sigue disponible.
- Las ofertas extraordinarias admiten R1 a R4. Solo pueden tomar la oferta los
  residentes activos del año elegido que cumplan las condiciones de la franja.
  La referente puede confirmar por nombre. El cierre deja las franjas sin
  nombre sin cubrir y avisa a Administración.
- Pruebas focales en consultorios.test_agendas_referente. Validar también
  en el entorno completo las guardias, equipos, avisos y tareas de EGeS.

## Segmentos internos y navegación mensual

- Usar `_titulo_segmento.html` dentro de `co-panel`. El parámetro `plegable`
  genera un summary para los grupos que ya son desplegables. Mantener la apertura
  automática del grupo con la tarea enfocada. Los contadores indican filas
  mostradas, salvo el total de pendientes calculado por la vista.
- En Residencia, `_mes_residencia.html` usa GET con `mes=AAAA-MM`. Las flechas
  cambian un mes por vez. El panel muestra los doce meses en español.
  Elegir un mes navega directamente. Las flechas internas cambian solo el año
  del selector. Escape cierra el panel y devuelve el foco al control.
  La vista genera los doce enlaces iniciales aun sin JavaScript.
  El acceso al mes actual aparece solo al consultar otro período.
- Revisar diciembre/enero, febrero bisiesto, meses vacíos y acceso sin permisos
  de edición. La navegación deja intactos los formularios POST y las reservas.

## Encabezados y controles de la grilla — 31/12/2026

- La base del módulo carga `static/consultorios/css/cabeceras.css`. Para nuevas
  pantallas usar `co-cabecera`, `co-fila` y `co-acciones`. El grupo de acciones
  pasa debajo del título cuando el contenedor tiene hasta 720 px de ancho.
- Cada título lleva un ícono blanco de Font Awesome solid con aria-hidden.
  En propuestas y en el formulario de bloques el ícono cambia según la acción.
- En cada cabecera usar como máximo una acción `co-principal` (blanco con
  texto del tono del encabezado). Los enlaces de navegación de `co-fila`
  tienen fondo translúcido por defecto. Para volver o consultar el historial
  usar `co-terciaria`. Los íconos heredan el color del texto.
- En Resumen, `co-panel` y `co-seccion` agrupan título, cantidad de salas,
  disponibilidad según agenda y tarjetas. Conservar la condición de permiso de
  búsqueda. El cierre de jornada corresponde al horario operativo de las 20 h.
- En Grilla semanal, las flechas y Hoy usan las URL de la vista. Nuevo bloque
  conserva el permiso de gestión. Filtros se despliega con details y resume la
  selección aplicada. Estados y ayuda reúne la leyenda y las instrucciones.
  Mantener visibles las advertencias de feriados y las restricciones sobre huecos.
- Verificar a 320, 360, 390, 768, 900 y 1280 px. Probar la selección múltiple,
  Solo residentes, la conservación de filtros, el acceso de solo lectura y
  el cierre de la ayuda con Escape. La validación aislada usó datos ficticios
  y rutas simuladas. Falta probar la navegación con la aplicación completa.

## Tarjetas del Resumen de consultorios — 31/12/2026

- `templates/consultorios/dashboard.html` carga `static/consultorios/css/resumen.css`.
  La grilla usa cuatro columnas desde 1060 px de ancho disponible, dos desde
  550 px y una por debajo de ese valor.
- `templates/consultorios/_tarjeta_sala_resumen.html` muestra el nombre completo,
  la ubicación si existe, el estado del equipo, las ocupaciones actuales y el
  próximo bloque del día. Conserva los enlaces Agenda y Hoy con la fecha del resumen.
- Mantener los avisos de equipo aunque haya profesionales agendados. La fuente
  sigue siendo `obtener_disponibilidad_en_vivo()`. No se modificó la lógica de
  disponibilidad ni la tarjeta compartida de otras pantallas.
- Prueba aislada con Django y Chromium a 320, 390, 620, 900, 1150 y 1280 px con
  datos ficticios. Se revisaron nombres largos, superposiciones, ausencias,
  reemplazos, reservas, equipos y grilla vacía. Queda la prueba de la página
  completa con los recursos estáticos del entorno de destino.

## Ausencias simultáneas y cobertura — 29/12/2026

- En la planificación por ocurrencia, la asignación nominal y el alta o cambio
  efectivo de una ausencia comparten el bloqueo transaccional del residente.
  Se revisaron las entradas de Guardias y de ausencias de Consultorios, incluido
  el administrador Django; las escrituras deben pasar por `save()` o los
  servicios existentes. `update()` y `bulk_create()` omiten este protocolo y
  no deben emplearse para registrar o modificar ausencias efectivas.
- Una ausencia posterior conserva reserva, nombre anterior e historial, y
  deja solo las fechas afectadas pendientes de cobertura. No se asigna
  reemplazo automáticamente ni se restaura al anterior al cancelar la ausencia.
  La referente o un residente habilitado puede gestionar la cobertura según las
  reglas existentes, con revalidación de ausencias y conflictos. Al reactivar
  una ausencia cancelada se vuelve a reconciliar la ocurrencia y se conserva
  o crea la tarea de origen pendiente, sin duplicarla.
- La tarea interna de habilitación pendiente se suspende y se muestra para
  revisión; si la agenda ya estaba marcada ejecutada se crea una corrección.
  Una corrección pendiente se actualiza al asignar otro nombre, sin duplicarla.
  Las tareas vinculadas se consultan desde el administrador Django, pero se
  operan por el circuito de Consultorios. No se modifica EGeS.
- Guardias distinguía cancelaciones y ausencias resueltas con el mismo estado.
  La nueva marca `cancelada` identifica las cancelaciones nuevas; las
  históricas ambiguas **no se reclasifican** y conservan el criterio anterior.
  Deben revisarse por separado antes de cambiar ese criterio. La disponibilidad
  por rotación externa se gestiona aparte: la rotación sola no bloquea ni
  invalida asignaciones en Consultorios; Guardias conserva su propia lógica.
- Migraciones nuevas pendientes de revisión: `control_guardias.0012` incorpora
  la marca de cancelación y `consultorios.0021` el estado suspendido de tareas.
  Las migraciones anteriores de Consultorios `0019` y `0020` también siguen
  pendientes. Aplicarlas únicamente tras revisión y respaldo, antes de usar
  este código con una base existente; no se aplicaron a ninguna demo previa ni
  a producción.
- En PostgreSQL 17 nuevo, aislado y limitado a loopback, se verificaron ambas
  ordenaciones para cada fuente de ausencia, con espera real del lock y
  rechazo de asignación obsoleta. También se ensayaron licencia posterior,
  cancelación, idempotencia y reasignación tras tarea ejecutada. Son pruebas
  focales, no una prueba exhaustiva de carga ni de escrituras fuera del ORM.
- QA visual independiente con SQLite ficticia, correo/almacenamiento locales,
  CSP y red saliente bloqueada: bandeja y planificación en escritorio y
  móvil, aviso suspendido, historial y reasignación. La CSP bloqueó Typekit.
  No se tocaron las demos anteriores. El servidor temporal de QA se detuvo.
- Validación aislada: suite de Guardias **182/182**; suite de Consultorios
  **227 pruebas**, con cuatro pruebas PostgreSQL omitidas en SQLite y
  ejecutadas por separado en PostgreSQL **4/4**. También se verificaron la
  reactivación de una ausencia cancelada y la protección del administrador.
  `makemigrations --check --dry-run` y `git diff --check` sin errores.
  Los avisos de feriados corresponden al bloqueo de red.
- Comandos empleados desde esta sesión:

  ```powershell
  python C:\Users\efcce\.copilot\session-state\67425b6f-6614-4031-bf37-d14e7d2c6ae6\files\demo-residencia-20261228-1800\test_runner.py test consultorios
  python C:\Users\efcce\.copilot\session-state\67425b6f-6614-4031-bf37-d14e7d2c6ae6\files\demo-residencia-20261228-1800\test_runner.py test control_guardias
  python C:\Users\efcce\.copilot\session-state\67425b6f-6614-4031-bf37-d14e7d2c6ae6\files\demo-residencia-20261228-1800\test_runner.py migrations
  python C:\Users\efcce\.copilot\session-state\67425b6f-6614-4031-bf37-d14e7d2c6ae6\files\postgres-ausencias-qa-nuevo\test_runner.py
  git diff --check
  ```

  Los runners son artefactos temporales de esta sesión; el de PostgreSQL
  verifica el directorio, usuario y dirección del clúster descartable antes
  de crear su base de pruebas. No apuntarlo a una instancia existente.
- El resguardo previo está en
  `C:\Users\efcce\.copilot\session-state\67425b6f-6614-4031-bf37-d14e7d2c6ae6\files\resguardo-integracion-ausencias-20261228.zip`.
  El diff queda para revisión; no se hizo commit, push ni despliegue.

## Geometría de pendientes — 28/12/2026

- Las propuestas sin cruce se dibujan a ancho completo sobre el hueco, en su
  intervalo exacto, sin modificar la escala ni la disponibilidad. El hueco
  sigue seleccionable, incluso iniciando el arrastre sobre una propuesta;
  su detalle permite abrir la selección cuando cubre todo el hueco.
- Los cruces no cubren la agenda confirmada. El reloj junto al consultorio
  muestra fechas y detalle; también permite consultar franjas demasiado
  cortas para mostrar texto y propuestas fuera del eje visible.
- Se revisaron escritorio y móvil de 390 px con datos ficticios, CSP local y
  red saliente bloqueada, incluyendo dos pendientes en un hueco y un cruce.
- Suite completa: **213 pruebas aprobadas** en SQLite en memoria; tras el
  ajuste final del enlace se repitieron 19 pruebas focales.

## Ajustes visuales y verificación de Jefatura — 28/12/2026

- La guía de Administración utiliza el ancho disponible y distribuye sus
  cuatro tarjetas en cuatro, dos o una columna según el espacio.
- Una propuesta pendiente sin cruces aparece como tarjeta ámbar punteada,
  con reloj y texto adaptable; en franjas cortas el horario completo se
  consulta al abrirla. Los cruces se agrupan en un aviso accesible junto al
  consultorio, sin comprimir ni cubrir la agenda confirmada mientras está cerrado.
- Jefatura configurada y superusuario activos pueden actuar como respaldo de
  referente en Consultorios, sin modificar grupos. El envío sigue pendiente y
  requiere una aprobación explícita con prioridad. Se conserva el actor real
  en el historial y las tareas. La regla existente permite que quien propone
  apruebe su propia propuesta mediante esa decisión explícita; no se agregó
  separación de funciones.
- QA con usuarios ficticios en SQLite independiente y CSP local: se revisó
  la tarjeta normal y de cinco minutos, el aviso de cruces y su detalle,
  escritorio, móvil y teclado. La CSP bloqueó las fuentes externas.
- Suite completa: **207 pruebas aprobadas**, en SQLite en memoria con correo
  y almacenamiento en memoria y red saliente Python bloqueada.
- En ese momento el riesgo de ausencia simultánea seguía pendiente; consultar
  la sección más reciente para la integración posterior con Guardias.

## Grilla y evaluación de concurrencia — 28/12/2026

- Las propuestas pendientes aparecen como superposición ámbar y punteada,
  sin reservar el hueco ni crear tareas. Se indican los solapamientos y se
  respeta la recurrencia; no se muestra el nombre de quien propuso. Al
  resolverlas deja de mostrarse la superposición pendiente.
- Los enlaces de propuestas aprobadas, planificación mensual y tareas
  vinculadas a la ocurrencia llevan al bloque, fecha y consultorio; la grilla
  centra y resalta temporalmente el bloque y conserva los filtros recibidos.
  Cuando una tarea histórica ya no tiene vínculo verificable con la ocurrencia,
  se ofrece «Ver semana en grilla»: no se inventa una asociación exacta.
- En los huecos se puede arrastrar con el mouse o introducir inicio y fin con
  teclado o pantalla táctil. Soltar solo prepara la selección; el formulario
  existente vuelve a validar disponibilidad en el servidor.
- Suite completa: **203 pruebas aprobadas** en SQLite en memoria, correo y
  almacenamiento en memoria, con red saliente Python bloqueada. Los avisos
  de actualización de feriados son consecuencia esperada del bloqueo.
  En navegador con CSP local se revisaron escritorio y móvil, selección,
  límites del hueco y localización de un bloque entre cuatro consultorios.
  La QA usó datos ficticios nuevos en el puerto 18780, sin modificar 18779.
- En un PostgreSQL 17 descartable en loopback se ensayaron dos tomas
  simultáneas: una se confirmó y la otra se rechazó, con una sola tarea.
  Dos cambios simultáneos al mismo nombre después de ejecutar la tarea
  produjeron una sola tarea de corrección. Son escenarios focales, no una
  prueba exhaustiva de carga.
- **Hallazgo histórico:** se reprodujo una asignación coexistiendo con una
  ausencia para el mismo residente y fecha, iniciada después de la consulta
  de disponibilidad mientras la asignación seguía abierta. El circuito
  de ausencias de otro módulo no coordina la resolución con esta asignación.
  No se modificó ese módulo: antes de habilitar el circuito en producción,
  acordar cómo sincronizar o reconciliar ambos procesos y repetir las pruebas
  concurrentes en PostgreSQL. La integración posterior y sus límites figuran
  en la sección más reciente.
- No se creó migración en este ajuste; las migraciones 0019 y 0020 son
  anteriores y siguen pendientes de revisión. No se realizó commit, push ni
  despliegue. Los cambios locales previos fueron preservados.

## Habilitar o revocar la referente de residencia

- Con una cuenta de Jefatura que sea superusuario de Django, ingresar a
  Administración → Usuarios y abrir la cuenta que corresponda. Si Jefatura
  no tiene acceso de administración y permisos suficientes para editar usuarios
  y sus grupos, debe solicitar la operación a quien sí los tenga; el rol de
  Jefatura por sí solo no otorga acceso al administrador de Django.
- Verificar que la cuenta esté activa, sea médica residente R4 y tenga la
  residencia activa. En «Permisos → Grupos», añadir el grupo existente
  **Referente de Residencia (Consultorios)** y guardar. No crear un grupo ni
  asignar permisos adicionales de administración.
- Para revocar, quitar ese mismo grupo y guardar. Comprobar con esa cuenta
  que no puede proponer, distribuir ni asignar nombres; tampoco puede aprobar.
  Como residente activa, conserva únicamente la posibilidad de tomarse a sí
  misma en una fecha permitida de su propio año, según las reglas vigentes.
- El grupo no convierte a una R1–R3 o residente inactiva en referente. No
  realizar cambios en cuentas reales durante la QA.

## Residencia: planificación mensual por ocurrencia — 28/12/2026

- En la grilla semanal, la referente autorizada dispone de la acción
  «Proponer para residencia» en el menú de cada franja libre vigente.
  Reutiliza el formulario existente con consultorio, fecha y horario
  precargados; la propuesta pendiente no reserva el espacio. Se conserva
  la acción de crear bloque para los perfiles que ya la tenían.
- El tablero muestra las fechas del mes de reservas aprobadas y vigentes:
  la referente distribuye las genéricas por año y puede asignar o cambiar
  nombres de ese año; cada residente solo puede tomarse a sí mismo en su año.
  Las reservas aprobadas para un año específico conservan ese año.
- La asignación se registra por reserva y fecha con historial, validaciones de
  permisos, vigencia, recurrencia, ausencias y conflictos. No finaliza ni duplica
  la reserva recurrente. La grilla muestra el año y nombre en la fecha asignada;
  las demás ocurrencias siguen disponibles según la reserva.
- Solo confirmar un nombre crea una tarea **interna** para administración.
  Un cambio actualiza la tarea pendiente o crea una tarea de reasignación si
  ya se había marcado ejecutada; se rechaza una confirmación con nombre obsoleto.
  No se ejecuta ninguna acción en EGeS.
- La migración `0020` agrega persistencia e impide dos ocurrencias del circuito
  nuevo para la misma reserva y fecha. No se aplicó a las demos existentes ni
  a producción. Las ofertas anteriores solo se adaptan automáticamente si la
  aprobación y su prioridad pueden verificarse; de lo contrario requieren revisión.
- La suite completa pasó 198 pruebas con SQLite en memoria, almacenamiento y
  correo en memoria y red saliente de Python bloqueada. `makemigrations
  --check --dry-run` no detectó cambios adicionales.
- La demo independiente `http://127.0.0.1:18779/consultorios/residencia/`
  utiliza SQLite nueva y datos ficticios. Usuarios: `demo_referente`, `demo_r1`
  a `demo_r4`, `demo_otro_r2`, `demo_admin` y `demo_jefe`; contraseña ficticia común:
  `residencia-demo-2026`. En enero de 2027 quedan fechas para probar; diciembre
  incluye asignaciones y tareas internas creadas en la validación. La CSP
  bloquea recursos externos, incluida Typekit, por lo que se usa tipografía
  alternativa. Su disponibilidad depende del proceso local temporal.
- Se comprobó en navegador la distribución por la referente, la toma propia
  de R1, la grilla de esa semana y la siguiente y las tareas en la bandeja
  administrativa, incluyendo el cambio de nombre y el aviso de corrección
  sin duplicar la tarea pendiente. Se revisó el tablero mensual en escritorio
  y móvil. No se utilizó EGeS real ni se tocaron los puertos 18777 y 18778.
- **Límites:** la evaluación PostgreSQL posterior y el riesgo de ausencia
  simultánea están registrados en la sección más reciente de este documento.

## Residencia: propuestas y aprobación — 28/12/2026

- La referente autorizada propone bloques sin año específico o para R1–R4,
  por una fecha, semanalmente o cada 15 días, con vigencia opcional. La
  primera fecha determina el día y la referencia de la recurrencia.
- Una propuesta pendiente no crea un bloque ni una tarea EGeS y se consulta en
  Mis propuestas/Aprobaciones y como overlay en la grilla. La referente no define la
  prioridad ni puede aprobar; Jefatura o superusuario debe elegir explícitamente
  blando o duro al aprobar.
- La aprobación masiva aplica un criterio explícito al conjunto seleccionado.
  Cada propuesta se procesa por separado: las válidas se aprueban y las
  restantes muestran el error y mantienen su estado. Se revalidan conflictos,
  disponibilidad de equipo y propuestas ya resueltas.
- Se conserva el historial de envíos y decisiones, incluso al devolver y
  reenviar. Para propuestas anteriores sin historial se conserva la última
  decisión disponible cuando se editan; no se puede reconstruir lo anterior.
- Los bloques existentes sin prioridad explícita conservan su criterio previo.
  Las reservas sin residente nominal no generan tarea EGeS; la asignación
  nominal del flujo existente sí genera una tarea interna, no una acción real
  en EGeS. La asignación por fecha utiliza ahora la planificación mensual
  descrita arriba, también para reservas semanales y quincenales.
- Fue necesaria una migración nueva de Consultorios para persistir recurrencia,
  prioridad, año opcional e historial. No se aplicó a la demo 18777 ni a una
  base existente. Antes de probar estos cambios allí, preparar y verificar una
  base ficticia aislada con el esquema actualizado; no reiniciar ni resetear
  la demo vigente sin coordinarlo.
- Las pruebas automatizadas se ejecutaron con SQLite en memoria, correo y
  almacenamiento locales y conexiones salientes de Python bloqueadas: 184
  pruebas de Consultorios y, tras el ajuste de duplicación, 21 focales de
  residencia y permisos. `makemigrations --check --dry-run` no detectó
  cambios adicionales. Se
  recorrieron con datos ficticios el envío de una propuesta y la aprobación
  masiva en una instancia temporal. El navegador intentó cargar fuentes
  externas Typekit: su red no estaba bloqueada. Para la próxima revisión
  visual se debe aislar también el navegador; no se verificó la interfaz
  final después del último ajuste de agrupación de campos.

## Estilo acordado

Usar [Nuevo Profesional Externo](../templates/consultorios/profesional_form.html)
como referencia: tarjeta principal, subtarjetas y títulos con íconos sobre el
borde. El patrón para grupos de campos está documentado en la
[guía UX](../docs/ux/guia-estilo.md#patrón-de-consultorios-y-residencia--17122026).
Su revisión visual incluyó la parte inferior, pero no fue una validación
funcional integral.

## Realizado

- **Nuevo bloque:** se adaptó el alta al estilo acordado; como la plantilla
  también sirve para edición, el estilo nuevo se condicionó al alta. Se
  revisaron escritorio y móvil en una QA ficticia.
- **Migrar agenda:** se adaptó el formulario visualmente, conservando las
  acciones de evaluación y aplicación. «Bloque origen» mantiene su semántica
  de sección informativa y su título se ubicó sobre el borde; «Destino
  propuesto» agrupa campos con `fieldset` y `legend`.
- En Migrar agenda se corrigió el formato de la fecha inicial para que el
  selector de fecha del navegador pueda mostrarla. No se modificaron las reglas
  de validación ni la lógica de migración.
- El usuario consideró bien **Editar consultorio**, **Reportar ausencia** y
  **Nueva solicitud de agenda extra** durante la revisión anterior.
- El 22/12/2026 se revisó con datos ficticios, escritorio y móvil:
  **Editar Bloque Horario**, **Proponer cambio de horario**, **Reportar
  ausencia**, **Resolver ausencia**, **Aprobaciones de residencia** y
  **Planificación de residencia**.
- Se corrigió Editar Bloque para igualar el alta: todos los grupos usan
  `fieldset` y `legend`, con el título y el icono sobre el borde.
- Se corrigió «Horario y fecha» en la propuesta de residencia al mismo patrón
  de leyenda sobre el borde.
- Se corrigió «Detalle de la ausencia» en Resolver ausencia al mismo patrón.
- Reportar ausencia, Resolver ausencia, Aprobaciones de residencia y
  Planificación de residencia quedaron aprobados visualmente por el usuario.
  Reportar ausencia conserva el ajuste de cabecera móvil pendiente.

## Validación ejecutada

- Pasaron 12 pruebas focales de residencia.
- Pasaron 4 pruebas focales del circuito de ausencias.
- La revisión visual se hizo con una base SQLite aislada, usuarios ficticios,
  un bloque, una ausencia, una tanda y una propuesta. Se comprobó escritorio
  y móvil sin enviar acciones ni modificar EGeS.
- `git diff --check` no encontró errores de formato.

## Validación y límites

- La QA ficticia de Migrar agenda se abrió en escritorio y móvil: se observó
  el título sobre el borde y la fecha inicial visible. Es una vista de solo
  lectura; evaluar y aplicar están bloqueados. La revisión del usuario de la
  versión corregida queda abierta.
- Pasó una prueba focal que comprueba la fecha inicial y su conservación al
  mostrar un error de horario, con SQLite, almacenamiento y correo en memoria
  y red saliente bloqueada. Antes pasaron dos pruebas aisladas de la vista de
  migración, incluida una evaluación ficticia sin aplicar cambios.
- En una tanda anterior pasaron 154 pruebas aisladas de Consultorios; no fue
  la suite completa. Ninguna de estas comprobaciones implica validación
  funcional integral ni migración real.

## Pendiente

- Uniformar a ancho completo las acciones de cabecera móvil que todavía
  aparecen angostas. El caso específico señalado fue «Volver a ausencias»;
  revisarlo junto con las demás cabeceras para no aplicar el cambio de forma
  aislada.
- Revisar si quedan variantes funcionales sin validación visual: confirmar/
  devolver/rechazar propuestas, confirmar coberturas, cerrar sin cobertura,
  vista previa de una ausencia y estados vacíos.
- Completar la revisión de otros formularios breves o especializados si se
  agregan al circuito. Los filtros y acciones compactas no requieren
  subtarjetas innecesarias.
- Continuar la revisión de **Migrar agenda** con el usuario. No probar
  aplicación ni modificar agendas sin autorización y un entorno ficticio
  apropiado.

Las QA locales 18773 y 18774 se prepararon con datos ficticios para revisión
visual; la segunda permite solo la pantalla de migración y bloquea los envíos.
Su disponibilidad depende de los procesos temporales y no debe asumirse en
otra sesión. No usar datos reales, EGeS ni Heroku para estas revisiones.

## Entorno QA completo

**Advertencia:** el comando siguiente no verifica que la base sea aislada y
`--reset` elimina registros por prefijo y usuarios QA. No ejecutarlo sobre una
base compartida o existente ni usarlo de nuevo hasta endurecer su aislamiento.

Desde una base SQLite aislada se puede recrear el circuito completo con:

```bash
python manage.py preparar_qa_consultorios --reset
```

El comando usa nombres y matrículas con prefijo `QA` y crea:

- Jefatura/superusuario `qa_jefe`.
- Administración `qa_administracion`.
- Coordinación `qa_coordinacion`.
- Referente R4 `qa_referente_r4`.
- Residentes R2 y R3.
- Staff nominal y profesional externo.
- Consultorios generales y especializado.
- Bloques semanales, genérico R2 y especializado.
- Una ausencia pendiente de cobertura.
- Una franja publicada y una propuesta pendiente de residencia.

Contraseña ficticia compartida: `qa-consultorios-2026`.

Puntos de entrada:

- Grilla: `/consultorios/grilla/`.
- Ausencias pendientes: `/consultorios/ausencias/pendientes/`.
- Residencia: `/consultorios/residencia/`.
- Propuestas: `/consultorios/residencia/propuestas/`.
- Buscar franja: `/consultorios/buscar-franjas/`.

El seed no crea configuraciones reales ni envía información a EGeS.

## Resumen por perfil · rama de prueba

El tablero se calcula en consultorios/tableros.py con los permisos existentes.
Jefatura puede consultar otra vista con vista y elegir persona para residencia.
La navegación superior conserva la identidad real. La previsualización no ofrece
acciones operativas ni modifica la sesión. El parámetro mes solo cambia la
planificación mensual. Las colas operativas siguen mostrando pendientes abiertos.
Mi tablero y Resumen tienen rutas independientes. El ingreso general abre
Resumen para consulta y Mi tablero para los perfiles operativos y residentes.
El enlace anterior con ?salas=1 sigue abriendo Resumen. Los enlaces directos a
las pestañas mantienen su destino para todos los perfiles autorizados.
Verificar los seis perfiles, la navegación desde los indicadores y el retorno
a Jefatura antes de integrar. No requiere migraciones.
