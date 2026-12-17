# Perfiles de Consultorios

Los permisos de este circuito no se otorgan cambiando el cargo general, el acceso al panel de Django ni el estado de superusuario.

| Perfil | Qué puede hacer | Cómo se asigna |
| --- | --- | --- |
| Planta | Ver quién ocupa cada sala, horario y disponibilidad. No crea ni edita bloques. | Mantener su rol habitual, sin grupo adicional de Consultorios. |
| Residentes | Consultan la misma grilla. Si reciben una oferta, pueden responder por su cuenta, sin editar la agenda. | Mantener su rol y año habituales. No agregar el grupo de referente a todos los R4. |
| Administrativa de consulta | Ver la grilla, la disponibilidad y quién ocupa cada sala. Sin acceso a ausencias ni a la bandeja EGeS. | Grupo **Registro de Consultorios** para una cuenta exclusiva del módulo. |
| Administrativa operativa | Reportar y resolver ausencias, buscar reemplazo de planta, ofrecer a Residencia y registrar en la bandeja que la acción se hizo en EGeS. Puede consultar franjas; no modifica la agenda base. | Grupo **Administración de Consultorios**. Si ya estaba en Registro, no hace falta quitarlo: quitar solo Administración vuelve a dejarla en consulta. |
| Coordinadora | Crear y editar bloques de planta desde la grilla. No puede crear, editar ni duplicar bloques de residentes ni aprobar sus propuestas. | Mantener el rol médico de planta y agregar **Coordinacion de Consultorios**. |
| Referente | Propone altas y cambios de bloques de residentes, y activa los aprobados según el circuito de Residencia. No aprueba su propia propuesta ni ocupa un horario por el solo hecho de proponerlo. | Agregar **Referente de Residencia (Consultorios)** solo a la persona designada, con rol de Jefatura/Instructor de Residentes o R4 activo. |
| Jefatura del servicio | Gestiona la agenda y las coberturas, y aprueba o devuelve propuestas de Residencia. El borrado, la migración de agenda y el archivo técnico de pruebas conservan el resguardo de superusuario. | Superusuario o ID de la cuenta designada en **CONSULTORIOS_APROBADOR_RESIDENCIA_ID**. El cargo «Jefe de servicio» por sí solo no da estos permisos. |

## Cómo habilitar o revocar

1. Antes de desplegar, verificar que la cuenta de Enso sea superusuario o que su ID esté configurado en **CONSULTORIOS_APROBADOR_RESIDENCIA_ID**. No habilitar el estado de superusuario para resolver un permiso operativo. El despliegue crea el grupo de Coordinación vacío; no incorpora personas.
2. En el panel de administración de Django, entrar a **Usuarios → cuenta de la persona → Permisos → Grupos**. Agregar el grupo que corresponda y guardar, sin cambiar **Es staff** ni **Es superusuario**. No combinar Coordinación o Referencia con un perfil administrativo limitado.
3. Probar primero con una cuenta por perfil. En consulta, comprobar la grilla y la disponibilidad con nombres. En Operativa, comprobar Ausencias y EGeS sin edición de bloques. En Coordinación, intentar editar un bloque de planta y luego uno de residentes. En Residencia, comprobar «Mis propuestas» y que la aprobación solo abra para la cuenta de Enso o un superusuario.
4. Si cambia la referente, retirar el grupo a la persona saliente y asignárselo a la nueva. No compartir cuentas. Las propuestas previas mantienen su autoría y pueden seguir revisándose desde Jefatura.
