# Continuidad de Consultorios

Registro de la revisión visual al 20/12/2026. Alcance: Consultorios; preservar
los cambios locales existentes y no adelantar formularios de otros módulos.
Al redactar este registro todavía no se había realizado commit, push ni despliegue.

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

- Revisar **todos** los formularios del circuito para detectar los que aún no
  siguen el estilo; la lista siguiente no es exhaustiva.
- Adaptar **Planificación de residencia** y agregar íconos a **Buscar franjas
  disponibles**, que ya tiene tarjetas.
- Revisar **Resolver ausencia** en su pantalla real y sus variantes: la QA
  anterior no tenía ausencias pendientes. Una preparación aislada quedó
  pausada y no debe confundirse una maqueta con la pantalla validada.
- Continuar la revisión de **Migrar agenda** con el usuario. No probar
  aplicación ni modificar agendas sin autorización y un entorno ficticio
  apropiado.

Las QA locales 18773 y 18774 se prepararon con datos ficticios para revisión
visual; la segunda permite solo la pantalla de migración y bloquea los envíos.
Su disponibilidad depende de los procesos temporales y no debe asumirse en
otra sesión. No usar datos reales, EGeS ni Heroku para estas revisiones.
