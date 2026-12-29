# Guia de estilo UX

Estado: borrador vivo
Alcance: sistema web de gestion de diagnostico por imagenes

## Proposito

Esta guia define los patrones visuales y de interaccion que deben compartir los modulos. No reemplaza las reglas funcionales o de permisos de cada modulo.
Las reglas acordadas se aplican a pantallas nuevas y a los cambios dentro de su
alcance; no requieren rediseñar de golpe las pantallas existentes.

## Principios

- La interfaz debe priorizar lectura rapida, claridad operativa y baja carga cognitiva.
- Las acciones principales deben ser visibles y consistentes; las acciones destructivas deben exigir confirmacion clara.
- La informacion clinica, administrativa y economica debe tener jerarquia visual distinta.
- La validacion debe ocurrir en backend y los errores deben aparecer junto al campo o accion que los provoca.
- Cada pantalla debe funcionar en desktop y mobile sin depender de hover.
- Preferir componentes reutilizables en `templates/components/` antes que repetir markup.

## Identidad visual actual

- Color primario: `#164569` (`medical-primary`).
- Color secundario: `#4b49c0` (`medical-secondary`).
- Exito: `#10b981`.
- Advertencia: `#f59e0b`.
- Error: `#ef4444`.
- Informacion: `#3b82f6`.
- Fondo claro: `#f8fafc`.
- Texto oscuro: `#0f172a`.
- Tipografia principal: `proxima-nova`, con fallback sans-serif.

Los colores deben consumirse mediante tokens `medical-*` o variables de tema. Evitar introducir colores hexadecimales nuevos directamente en templates.

## Layout

- Base operativa: `max-w-full px-4 sm:px-6 lg:px-10 py-4`.
- En portales centrados, usar `max-w-7xl mx-auto`.
- Separacion vertical habitual entre bloques: `gap-4`, `gap-6` o `space-y-6`.
- Las tablas y listados extensos deben permitir desplazamiento horizontal en mobile.
- No usar contenedores con altura fija cuando el contenido pueda crecer.

## Tipografia

- Titulos de pagina: una sola jerarquia principal, breve y orientada a la tarea.
- Subtitulos: describen el bloque, no repiten el titulo.
- Texto auxiliar: `text-sm` o `text-xs`, siempre con contraste suficiente.
- No usar mayusculas sostenidas para textos largos.
- Los mensajes de estado deben usar lenguaje directo: que ocurrio y que puede hacer el usuario.

## Botones y acciones

- Accion principal: fondo `medical-primary`, texto blanco, estado hover visible.
- Accion secundaria: fondo blanco, borde gris, texto `medical-primary`.
- Accion de exito: usar verde solo cuando confirme una operacion exitosa.
- Accion destructiva: usar rojo y confirmar antes de eliminar o cerrar datos sensibles.
- Estados `disabled`, `focus` y carga deben ser perceptibles.

### Iconos y accesibilidad

- En interfaces nuevas o modificadas, preferir Font Awesome ya disponible en
  la base de la pantalla. No usar emojis como iconos de navegación, acciones,
  títulos o estados. No agregar otra biblioteca solo para resolver un icono.
- Usar el mismo significado para el mismo icono dentro del módulo: por ejemplo,
  flecha izquierda para volver, calendario para agenda y círculo de advertencia
  para avisos. Elegir clases disponibles en la versión cargada por la pantalla.
- Las acciones importantes conservan texto visible: el icono acompaña, no
  reemplaza la acción ni es obligatorio en todos los botones. Un icono
  decorativo junto al texto lleva `aria-hidden="true"`.
- Si una acción compacta necesita mostrar solo un icono, debe ser un enlace o
  botón semántico con nombre accesible, por ejemplo `aria-label`, foco visible
  y un área que pueda utilizarse en móvil.
- Se pueden conservar SVG existentes cuando formen parte de un componente o
  patrón del módulo. No reemplazar símbolos que sean contenido proporcionado
  por usuarios ni modificar pantallas ajenas solo para quitar emojis.
- El estado, la prioridad y los errores deben entenderse también por texto,
  sin depender exclusivamente del icono o el color.

## Formularios

- Cada campo debe tener label visible y ayuda contextual solo cuando sea necesaria.
- Mantener una columna en mobile y agrupar campos relacionados en desktop.
- Mostrar errores server-side junto al campo y conservar los valores enviados.
- Para archivos, usar `request.FILES` y `multipart/form-data`; no confiar solo en `accept`.
- No usar placeholders como reemplazo del label.

### Ancho según el tipo de formulario

- **Formulario de trabajo:** si tiene varias secciones, fechas y horarios o se usa con frecuencia, aprovechar el ancho del contenedor principal con `w-full min-w-0`. No agregar un `max-w-*` interno que achique toda la pantalla. Alinear cabecera, tarjetas y acciones con los mismos márgenes del módulo.
- **Distribución interna:** una columna en celular; dos en pantallas intermedias y hasta tres en escritorio cuando sean campos cortos y relacionados. Los avisos, ayudas y textos largos pueden ocupar una fila completa sin estirar la lectura.
- **Formulario breve o confirmación:** mantener ancho compacto cuando haya pocas decisiones. El ancho completo no es un requisito automático.
- **Ejemplos:** «Publicar franjas» y «Proponer bloque» en Consultorios → Residencia usan el ancho del módulo; la información de aprobación queda arriba y no le quita una columna al formulario.

### Filtros compactos para bandejas operativas

En listados con muchas opciones de filtrado, separar la búsqueda frecuente de
los filtros secundarios para reducir la carga visual.

Patrón recomendado:

1. Encabezado breve orientado a la tarea, por ejemplo `Buscar estudios`.
2. Bloque principal siempre visible con:
   - un único campo de búsqueda rápida;
   - rango de fechas próximo al campo principal;
   - texto auxiliar que explique el alcance de la búsqueda;
   - acciones alineadas a la derecha o al final del bloque.
3. Bloque `Filtros adicionales` plegable mediante `<details>` y `<summary>`
   para estado, tipo, región, sistema, profesional u otros criterios menos
   frecuentes.
4. Acciones finales consistentes:
   - `Aplicar filtros` como acción secundaria destacada;
   - `Limpiar todo` como acción neutral.

La búsqueda rápida debe evitar campos superpuestos. Por ejemplo, preferir
`Paciente o N.º de estudio` antes que mostrar por separado nombre, apellido,
DNI y número de estudio. Debe aceptar las formas habituales de escritura del
usuario, como `Juan Pérez`, `Pérez Juan`, `Pérez, Juan`, espacios repetidos y
DNI con o sin puntos o guiones.

Cuando el alcance dependa de una pestaña, explicarlo debajo del campo. Ejemplos:

- `Mis asignados`: puede incluir coincidencias asignadas a otros profesionales.
- `Sin asignar`: busca solamente dentro de los estudios sin asignar.
- `Asignados a otros`: busca solamente dentro de esa bandeja.

Usar una superficie suave con borde semántico para agrupar ambos bloques, sin
convertir cada filtro en una tarjeta independiente. En mobile, apilar los
campos en una columna; desde tablet, distribuir la búsqueda y las fechas en una
grilla compacta.

## Tablas y listados

- Encabezados con jerarquia clara y sin exceso de decoracion.
- Alinear numeros y montos para facilitar comparacion.
- Mostrar estados con badges semanticos, no solo con color.
- Acciones por fila agrupadas y con orden consistente.
- Incluir estado vacio, carga y error cuando corresponda.

## Estados y feedback

Toda pantalla interactiva debe contemplar, cuando aplique:

- carga o procesamiento;
- resultado exitoso;
- error recuperable;
- estado vacio;
- permiso insuficiente;
- confirmacion antes de acciones irreversibles.

Los toast globales deben complementar, no reemplazar, los mensajes persistentes de formularios o procesos criticos.

## Navegacion

- Mantener el navbar dinamico y sus permisos en `accounts/context_processors.py`.
- No modificar `templates/includes/_nav.html` para resolver reglas de visibilidad; la autorizacion vive en backend.
- El item activo debe ser evidente en desktop y mobile.
- Los menus desplegables deben ser accesibles por teclado y no depender solo de hover.
- **Volver y Cancelar:** regresar al origen del flujo cuando sea conocido y
  seguro, conservando filtros, fecha y contexto relevantes. Si no hay origen
  válido, usar un destino predeterminado del módulo; no depender únicamente
  del historial del navegador.
- Validar en el servidor cualquier destino de retorno recibido de la solicitud
  y limitarlo a destinos internos apropiados para ese flujo. No confiar en un
  parámetro de URL para autorizar el acceso a la pantalla de destino.
- **Después de guardar o confirmar:** ir al siguiente paso acordado para el
  flujo, que puede ser distinto del origen, y mostrar qué ocurrió y qué sigue.
  Los errores deben conservar los datos ingresados cuando sea posible.
- Distinguir cancelar una edición de eliminar datos ya guardados. Si salir
  puede descartar cambios relevantes sin guardar, advertirlo según el flujo.

## Componentes compartidos

Antes de crear markup repetido, revisar:

- `templates/components/` para avatar, botones, badges y estados.
- `templates/layouts/base_tailwind.html` para la estructura global.
- `static/styles/styles.css` y `static/styles/tailwind-medical.css` para tokens y utilidades existentes.

Reutilizar bases y bloques Django para la estructura de pantalla; usar
`{% include %}` para piezas visuales compartidas como campos, tarjetas o
avisos cuando realmente mantengan el mismo comportamiento. Por ejemplo,
[avatar de usuario](../../templates/components/user_avatar.html),
[campo de formulario](../../templates/components/form_field.html) y
[tarjeta de sala](../../templates/consultorios/_tarjeta_sala.html).

- Revisar primero si ya existe un componente adecuado. Mantener el parcial
  dentro del módulo si es específico; ubicarlo en `templates/components/` si
  se comparte entre módulos.
- Pasar explícitamente con `with` los datos que la pieza necesita; usar `only`
  cuando sea apropiado para evitar dependencias accidentales del contexto.
  Respetar los datos de contexto y el token CSRF cuando el componente los use.
- Mantener autorización, validación y reglas de negocio en el backend. Reutilizar
  markup no debe cambiar permisos, destinos, mensajes ni comportamiento.
- Extraer cuando exista un patrón estable y reutilizable, sin crear un
  componente genérico para cada elemento ni unificar pantallas con necesidades
  distintas. Validar todas las pantallas afectadas por un componente compartido.

### Patrón validado para tableros del portal

El Portafolio de residentes establece el patrón de referencia para tableros
centrados que extienden `base_tailwind.html`:

- usar el bloque `page_header` del layout para la cabecera específica;
- heredar el contenedor `max-w-7xl mx-auto px-4 sm:px-6 lg:px-8` de la base;
- no agregar dentro de `content` otro contenedor con ancho y padding horizontal;
- cabecera institucional con gradiente `from-medical-primary` a
  `to-medical-secondary`, `rounded-2xl`, texto blanco y espaciado
  `p-5 md:p-8`;
- icono principal dentro de un círculo `bg-white/20`;
- contexto o estado mediante badge con texto, borde y fondo translúcido;
- indicadores homogéneos con título breve, cifra principal, ayuda e icono;
- detalle en superficies blancas con borde gris, `rounded-xl` y encabezado
  `bg-gray-50`;
- listados extensos con `overflow-x-auto`, estado vacío y acción textual.

Este patrón es apropiado para tableros y vistas de seguimiento. Los formularios
y bandejas operativas pueden requerir una cabecera más compacta. Si el mismo
markup estable se comparte entre módulos, evaluar su extracción a
`templates/components/`.

### Patrón validado para evaluaciones de residentes

El módulo de evaluaciones adopta el lenguaje visual institucional, con ajustes
para formularios docentes:

- usar el contenedor `max-w-7xl` provisto por `layouts/base_tailwind.html`;
- no agregar un segundo contenedor horizontal dentro de `content`;
- iniciar las pantallas principales con una cabecera en tarjeta usando
   `from-medical-primary` a `to-medical-secondary`, `rounded-2xl`, texto blanco,
   icono translúcido y badge de contexto;
- mantener el contenido operativo fuera de la cabecera, en superficies blancas
   con `rounded-xl`, borde gris y sombra leve;
- dividir formularios largos en secciones numeradas por pasos, con título,
   descripción breve y separación mediante borde inferior;
- preferir grillas disponibles en el CSS compilado, especialmente
   `grid-cols-1 md:grid-cols-2`, evitando clases arbitrarias no compiladas;
- mantener labels visibles, ayuda breve y errores junto al campo;
- en mobile, volver a una columna y apilar las acciones;
- usar radios tipo tarjeta para decisiones excluyentes y mostrar solo los campos
   correspondientes a la opción elegida;
- para selecciones múltiples de residentes, preferir Select2 con búsqueda,
   selección múltiple y etiquetas con nombre y año de residencia;
- limpiar y deshabilitar los campos de modos no activos para evitar envíos
   ambiguos;
- reservar `medical-primary` para acciones principales y usar botones secundarios
   blancos con borde y texto institucional.

Este patrón se validó inicialmente en la bandeja docente y en
`evaluaciones/crear/`. Las siguientes pantallas del módulo deben conservarlo.

### Patrón de Consultorios y Residencia · 17/12/2026

Esta es la referencia operativa del módulo. Conserva la identidad institucional
de la aplicación: la cabecera esmeralda se usa en formularios y bandejas de
Consultorios; el reporte de ausencias conserva la cabecera ámbar y la grilla
mantiene su cabecera violeta. Son acentos del módulo,
no una paleta nueva para el resto de la aplicación.

| Si se agrega o corrige… | Comparar primero con… |
| --- | --- |
| Navegación y estructura | [Base de Consultorios](../../templates/consultorios/base_consultorios.html). |
| Formulario operativo | [Nuevo Profesional Externo](../../templates/consultorios/profesional_form.html) y alta de [Nuevo bloque](../../templates/consultorios/bloque_form.html). |
| Tarjetas de salas | [Tarjeta compartida](../../templates/consultorios/_tarjeta_sala.html), usada por el resumen y el listado. |
| Agenda semanal | [Grilla](../../templates/consultorios/grilla_semanal.html) y [estilos del eje horario](../../static/css/consultorios-timeline.css). |
| Bandeja y revisión | [Bandeja de propuestas](../../templates/consultorios/residencia_propuestas.html) y [tarjeta de propuesta](../../templates/consultorios/_tarjeta_propuesta_residencia.html). |
| Publicación y respuesta | [Tablero de residencia](../../templates/consultorios/residencia.html). |

- **Cabeceras y tarjetas:** título de tarea y, si suma contexto, una bajada
  breve. El contenido operativo va fuera de la cabecera, en tarjetas blancas
  con borde suave, esquinas redondeadas y una jerarquía clara. La misma tarjeta
  debe conservar su aspecto aunque aparezca en otro listado.
- **Títulos y ayudas:** cuando aporten claridad, acompañar los títulos de
  tarjetas con un icono sobre fondo suave y los ítems de ayuda con iconos
  pequeños junto al texto, como en la [ficha de profesional](../../templates/consultorios/profesional_form.html).
  Agrupar avisos relacionados en una tarjeta informativa discreta. En listados
  de tarjetas, alinear títulos y bajadas de sección con el texto interior de
  las tarjetas, también en móvil; ver [Profesionales](../../templates/consultorios/profesionales_lista.html).
  Aplicar estos patrones en cambios nuevos, reutilizando componentes existentes
  cuando corresponda, sin agregar iconos ni contenedores innecesarios.
- **Formularios:** en los formularios completos del circuito de Consultorios,
  usar una tarjeta principal blanca con subtarjetas que agrupen los campos por
  tema, como horario y vigencia, consultorio y práctica. Tomar como referencia
  Nuevo Profesional Externo y el alta de Nuevo bloque.
- **Títulos de subtarjetas:** ubicar el título y un icono existente sobre el
  borde superior, usando `fieldset` y `legend` para identificar accesiblemente
  los grupos de campos. El icono decorativo lleva `aria-hidden="true"` y
  acompaña al texto, no lo reemplaza.
- Usar una columna en móvil y una grilla corta en escritorio. Combinar las
  acciones con iconos existentes y texto visible; permitir que se apilen en
  móvil. Mantener una acción principal por decisión, con verbo concreto;
  Volver y Cancelar son secundarios.
- Las acciones de navegación dentro de una cabecera móvil deben revisar su
  ancho de forma conjunta. Si la cabecera reserva una fila completa para
  «Volver» o una acción equivalente, mantener el botón a ancho completo;
  si conviene conservar una fila compacta, aplicarlo consistentemente a todas
  las cabeceras del módulo. No dejar acciones de la misma jerarquía con dos
  comportamientos distintos.
- Mostrar los errores de cada campo y el aviso general cuando corresponda.
  Conservar campos, valores, CSRF, validaciones, destinos, permisos y
  comportamiento. Revisar cada formulario y sus variantes antes de adaptarlo;
  los filtros y acciones breves no requieren subtarjetas innecesarias.
- **Grilla:** posición y altura de un bloque según inicio y duración en un eje
  horario común. El filtro por consultorio se conserva al navegar de semana.
  Separar navegación semanal y filtros en controles legibles que se apilen en
  móvil. Los desplegables flotan sobre el contenido sin desplazarlo y deben
  permitir acceder a las acciones también en móvil. El control de huecos va
  junto a la grilla, separado de los filtros: son espacios de agenda, no
  disponibilidad garantizada de sala o equipo. Explicar cuándo los filtros
  impiden mostrarlos.
  Mantener los estados operativos visibles y agrupar las referencias de lectura
  y acciones en «Cómo leer la grilla», sin presentarlas como botones. Los iconos
  de acciones deben coincidir con los del menú emergente del bloque.
  La sala se distingue con un acento sutil, separado del color del profesional
  y de los estados. Un filtro no convierte una agenda oculta en disponibilidad.
  Los días y fechas permanecen visibles al bajar y se desplazan horizontalmente
  con sus columnas, sin reducir el ancho de las tarjetas. En móvil se abrevian
  los días, conservando el nombre completo para lectores de pantalla; los
  nombres de sala se ajustan preferentemente entre palabras.
- **Bandejas:** pendientes primero; historial aparte. Cuando se revisa un
  cambio, comparar el horario vigente con el propuesto lado a lado en
  escritorio y apilado en móvil. El color acompaña etiquetas explícitas como
  «Pendiente», «Aprobada» o «Devuelta»; no reemplaza el texto.

Los bloques fijos de la grilla muestran nombre, horario y toda la información
operativa en líneas diferenciadas. Si una ficha corta necesita más lugar, ajustar
ese tramo del eje compartido sin cambiar los horarios. El menú emergente contiene
solo las acciones autorizadas; si no hay acciones, no aparece.

#### Desplazamiento horizontal de la semana

En la [grilla semanal](../../templates/consultorios/grilla_semanal.html) y la
[agenda de FullCalendar](../../templates/consultorios/agenda_semanal.html), el
domingo debe poder verse completo sin bajar hasta la última sala. La barra
horizontal superior no es un requisito de la grilla semanal.

- En la agenda de FullCalendar, usar arriba una barra de desplazamiento
  **nativa**, igual a la inferior.
  Mantenerla fija durante el desplazamiento vertical dentro de la grilla.
  El navegador y el sistema controlan su aspecto y visibilidad al pasar el puntero.
  Se descartó el deslizador violeta de tipo `range` con botones laterales.
- En la agenda, sincronizar ambas barras en los dos sentidos. Si todo el contenido
  entra, ocultar la superior. Mantener fijos los horarios y, en la grilla, el consultorio.
  Las sombras laterales indican dónde queda contenido fuera de vista.
- Reutilizar la [plantilla compartida](../../templates/consultorios/_desplazamiento_semana.html),
  sus [estilos](../../static/css/consultorios-scroll.css) y la
  [sincronización](../../static/js/consultorios-scroll.js).

**Prueba de regresión.** Con cuatro consultorios y una ventana angosta, llegar
al domingo desde arriba y volver al lunes desde abajo. Comprobar que los horarios
siguen alineados y que se puede leer el último día completo. Ampliar la ventana
hasta que entre la semana y volver a reducirla. En FullCalendar alternar entre
Semana, Día y Semana y verificar que la barra se adapte al ancho del contenido.

## Proceso de evolucion

1. Relevar el patron existente y su problema de UX.
2. Proponer una regla o componente reusable.
3. Aplicarlo en una pantalla representativa.
4. Validar desktop, mobile, permisos y estados.
5. Documentar la decision y extenderla al resto del modulo.

### Lista corta antes de dar por terminado un cambio visual

- Anotar la pantalla de referencia y reutilizar su base y componentes antes de
  agregar otros. Si aparece un patrón mejor, actualizar primero su ejemplo y
  esta guía en el mismo cambio.
- Verificar en escritorio y ancho de móvil con una copia local y datos
  ficticios: carga inicial, acción principal, error y estado vacío.
- Comprobar teclado, foco, contraste, textos largos y que no se pierdan
  acciones, filtros, permisos ni mensajes de validación.
- Revisar iconos, texto accesible, retorno al origen y destino después de
  confirmar; conservar los componentes existentes cuando correspondan.
- Cuando el ajuste sea local a un módulo, no rediseñar los demás para
  uniformarlos de una sola vez.

## Deuda visual conocida

- Hay estilos Tailwind compilados y CSS legado en paralelo.
- Existen gradientes y radios de borde variados entre pantallas.
- `tailwind.config.js` mantiene una safelist muy amplia y clases de prueba historicas.
- La guia debe consolidar tokens antes de una limpieza global para evitar regresiones.
