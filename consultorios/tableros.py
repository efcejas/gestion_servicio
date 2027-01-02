"""Resumen de Consultorios. Las vistas de destino siempre validan al usuario real."""
from collections import Counter
from datetime import date, timedelta
from urllib.parse import urlencode

from django.contrib.auth import get_user_model
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from .models import (
    AusenciaCobertura, BloqueHorario, EstadoAusenciaCobertura, EstadoSolicitudExtra,
    EstadoTareaEGES, ExcepcionBloque, SolicitudAgendaExtra, TareaAgendaEGES,
)
from .permisos import (
    GRUPO_REFERENTE_CONSULTORIOS, es_administracion_consultorios,
    es_bloque_de_residencia, es_coordinacion_consultorios, es_jefatura_consultorios,
    es_referente_consultorios, espera_acceso_consultorios,
)
from .residencia_models import FranjaResidencia, PropuestaBloqueResidencia
from .residencia_plan import plan_del_mes


PERFILES = {
    'jefatura': ('Jefatura de Servicio', 'Supervisión de consultorios', 'chart-line', 'Decisiones pendientes'),
    'referente': ('Referente de residencia', 'Planificación de residencia', 'graduation-cap', 'Requiere tu atención'),
    'residente': ('Residente', 'Mi agenda de residencia', 'graduation-cap', 'Disponibles para mí'),
    'administracion': ('Administración', 'Operación de consultorios', 'inbox', 'Prioridades de la bandeja'),
    'coordinacion': ('Coordinación', 'Agendas de planta', 'calendar-days', 'Bloques de planta'),
    'consulta': ('Solo lectura', 'Consultorios de hoy', 'hospital', 'Estado de las salas'),
}


def perfil_de(user):
    if es_jefatura_consultorios(user):
        return 'jefatura'
    if es_administracion_consultorios(user):
        return 'administracion'
    if es_referente_consultorios(user):
        return 'referente'
    if es_coordinacion_consultorios(user):
        return 'coordinacion'
    if not espera_acceso_consultorios(user) and getattr(user, 'rol', None) == 'medico_residente' and user.es_residente_activo():
        return 'residente'
    return 'consulta'


def url(nombre, *args, **params):
    destino = reverse('consultorios:' + nombre, args=args)
    return destino + ('?' + urlencode(params) if params else '')


def horario(sala, inicio, fin):
    return f'{sala} · {inicio:%H:%M} a {fin:%H:%M}'


def fila(fecha, titulo, detalle, accion, enlace, color='verde', icono='calendar-day'):
    return dict(fecha=fecha, titulo=titulo, detalle=detalle, accion=accion,
                enlace=enlace, color=color, icono=icono)


def indicador(texto, valor, color, icono, enlace):
    return dict(texto=texto, valor=valor, color=color, icono=icono, enlace=enlace)


def _personas(perfil):
    usuarios = get_user_model().objects.filter(is_active=True).prefetch_related('groups')
    if perfil == 'referente':
        usuarios = usuarios.filter(groups__name=GRUPO_REFERENTE_CONSULTORIOS)
    else:
        usuarios = usuarios.filter(rol='medico_residente', estado_residencia='ACTIVO')
    for u in usuarios.order_by('last_name', 'first_name', 'pk'):
        u._grupos_consultorios_cache = frozenset(g.name for g in u.groups.all())
        if perfil_de(u) == perfil:
            yield u


def resumen(request, obtener_disponibilidad):
    real = perfil_de(request.user)
    jefe = real == 'jefatura'
    perfil = request.GET.get('vista', real) if jefe else real
    if perfil not in PERFILES:
        perfil = real
    usuario = request.user
    personas = []
    if jefe and perfil in ('referente', 'residente'):
        personas = list(_personas(perfil))
        usuario = next((u for u in personas if str(u.pk) == request.GET.get('persona')),
                       personas[0] if personas else None)
    hoy = timezone.localdate()
    mes = hoy.replace(day=1)
    mensual = perfil in ('jefatura', 'referente', 'residente')
    if mensual:
        try:
            elegido = date.fromisoformat(request.GET.get('mes', '') + '-01')
            if 1900 <= elegido.year <= 9998:
                mes = elegido
        except ValueError:
            pass
    etiqueta, titulo, icono, encabezado = PERFILES[perfil]
    if perfil == 'residente' and usuario:
        etiqueta += ' · R' + str(usuario.anio_residencia).upper().removeprefix('R')
    ctx = dict(perfil=perfil, etiqueta=etiqueta, titulo=titulo, icono=icono,
               encabezado=encabezado, jefe=jefe, previa=perfil != real,
               perfiles=PERFILES.items(), personas=personas, persona=usuario,
               hoy=hoy, mes=mes if mensual else None, indicadores=[], filas=[],
               lateral=[], accesos=[], progreso=[], sin_persona=usuario is None)
    if usuario is None:
        return ctx
    if mensual:
        _plan(ctx, usuario, mes, hoy)
    if perfil in ('jefatura', 'administracion'):
        _operacion(ctx, hoy)
    elif perfil == 'coordinacion':
        _planta(ctx, hoy)
    elif perfil == 'consulta':
        _salas(ctx, obtener_disponibilidad())
    if perfil != 'consulta':
        ctx['filas'].sort(key=lambda f: (f['fecha'] < hoy, f['fecha'] if f['fecha'] >= hoy
                                         else -f['fecha'].toordinal()))
    return ctx


def _plan(ctx, usuario, mes, hoy):
    perfil = ctx['perfil']
    residente = perfil == 'residente'
    plan = plan_del_mes(mes, usuario, referente=False, administracion=not residente)
    destino = url('residencia', mes=mes.strftime('%Y-%m'))
    asignadas, totales = Counter(), Counter()
    pendientes, propias, libres = [], [], []
    for r in plan:
        if not r['vigente']:
            continue
        f, b, dia = r['franja'], r['bloque'], r['fecha']
        anio = r['anio']
        nominal = f.residente_nominal_id if f and f.estado == 'CONFIRMADA' else None
        totales[anio] += 1
        enlace = destino + f"#fecha-{r['propuesta'].pk}-{dia.isoformat()}"
        info = horario(b.consultorio.nombre, b.hora_inicio, b.hora_fin)
        if nominal:
            asignadas[anio] += 1
            if residente and nominal == usuario.pk:
                propias.append(fila(dia, b.consultorio.nombre, info.split(' · ', 1)[1], 'Ver', enlace))
        elif residente and r['puede_tomar']:
            libres.append(fila(dia, f'Fecha disponible de R{anio}', info, 'Ver fecha', enlace, 'azul'))
        elif r['editable'] and not residente:
            pendientes.append(fila(dia, f'Falta asignar residente de R{anio}' if anio else 'Falta definir el año',
                                    info, 'Asignar', enlace, 'ambar'))
    ctx.update(lateral_titulo='Avance del mes' if perfil == 'referente' else 'Planificación de residencia',
               lateral_url=destino, lateral_texto='Ver planificación mensual')
    metricas = ctx['indicadores']
    if not residente:
        total, nominales = sum(totales.values()), sum(asignadas.values())
        ctx.update(total=total, asignadas=nominales, porcentaje=round(100 * nominales / total) if total else 0)
        for a in [1, 2, 3, 4] + ([None] if totales[None] else []):
            ctx['progreso'].append((f'R{a}' if a else 'Sin año', asignadas[a], totales[a],
                                    round(100 * asignadas[a] / totales[a]) if totales[a] else 0))
        propuestas = PropuestaBloqueResidencia.objects.select_related('consultorio')
        if perfil == 'jefatura':
            cola = url('residencia_propuestas')
            revisar = propuestas.filter(estado='PENDIENTE').order_by('fecha', 'inicio')
            metricas.append(indicador('Propuestas por revisar', revisar.count(), 'violeta', 'clipboard-check', cola))
            for p in revisar:
                ctx['filas'].append(fila(p.fecha, 'Cambio de horario' if p.bloque_original_id else 'Nueva agenda',
                    horario(p.consultorio.nombre, p.inicio, p.fin), 'Revisar', cola + f'#propuesta-{p.pk}',
                    'violeta', 'clipboard-check'))
            return
    extras = FranjaResidencia.objects.filter(propuesta_aprobada__isnull=True).select_related(
        'consultorio', 'publicacion', 'bloque', 'agenda_extra', 'ausencia_origen')
    ofertas = extras.filter(estado__in=['RESERVADA', 'OFRECIDA'], fecha__gte=hoy,
                            publicacion__cerrada_en__isnull=True, publicacion__plazo__gte=hoy)
    tandas = destino + '#tandas-residencia'
    if residente:
        nivel = str(usuario.anio_residencia).upper().removeprefix('R')
        ofertas = (ofertas.filter(estado='RESERVADA', anio=int(nivel)).exclude(descartada_por=usuario)
                   if nivel in ('1', '2', '3', '4') else ofertas.none())
        confirmadas = extras.filter(estado='CONFIRMADA', fecha__year=mes.year, fecha__month=mes.month, anio=int(nivel) if nivel in ('1', '2', '3', '4') else 0).filter(
            Q(bloque__profesional_interno=usuario) | Q(agenda_extra__profesional_interno=usuario)
            | Q(ausencia_origen__residente_asignado=usuario))
        for f in confirmadas:
            propias.append(fila(f.fecha, f.consultorio.nombre, f'{f.inicio:%H:%M} a {f.fin:%H:%M}',
                                'Ver', destino + f'#franja-{f.pk}'))
        propias.sort(key=lambda r: r['fecha'])
        ctx.update(filas=libres, lateral=propias, lateral_titulo='Mis agendas del mes',
                   lateral_texto='Ver mis agendas')
        metricas.extend([
            indicador('Ofertas para mi año', ofertas.count(), 'ambar', 'bell', tandas),
            indicador('Fechas disponibles', len(libres), 'azul', 'calendar-day', destino),
            indicador('Fechas confirmadas', len(propias), 'verde', 'circle-check', '#resumen-lateral'),
        ])
        ctx['accesos'] = [('calendar-days', 'Residencia', destino), ('table-cells', 'Grilla semanal', url('grilla_semanal')),
                          ('hospital', 'Consultorios', url('lista'))]
    else:
        mias = propuestas.filter(solicitada_por=usuario)
        devueltas = mias.filter(estado='DEVUELTA')
        cola = url('residencia_mis_propuestas')
        metricas.extend([
            indicador('Coberturas pendientes', ofertas.count(), 'rojo', 'user-clock', tandas),
            indicador('Fechas sin asignar', len(pendientes), 'ambar', 'calendar-day', destino),
            indicador('Propuestas devueltas', devueltas.count(), 'violeta', 'rotate-left', cola),
            indicador('En espera de aprobación', mias.filter(estado='PENDIENTE').count(), 'azul', 'hourglass-half', cola),
            indicador('Asignaciones confirmadas', nominales, 'verde', 'circle-check', destino),
        ])
        ctx['filas'] = pendientes
        for p in devueltas:
            ctx['filas'].append(fila(p.fecha, 'Propuesta devuelta', p.consultorio.nombre, 'Corregir',
                                     url('residencia_propuesta_editar', p.pk), 'violeta', 'rotate-left'))
        ctx['accesos'] = [('calendar-week', 'Agenda fija', url('residencia_proponer', modo='fija')),
                          ('calendar-plus', 'Fecha puntual', url('residencia_proponer', modo='puntual')),
                          ('user-clock', 'Coberturas extraordinarias', tandas)]
    for f in ofertas.order_by('fecha', 'inicio'):
        ctx['filas'].append(fila(f.fecha, 'Cobertura disponible' if residente else 'Cobertura pendiente',
            horario(f.consultorio.nombre, f.inicio, f.fin) + f' · Plazo {f.publicacion.plazo:%d/%m}',
            'Ver oferta' if residente else 'Resolver', destino + f'#franja-{f.pk}',
            'ambar' if residente else 'rojo', 'user-clock'))


def _operacion(ctx, hoy):
    jefe = ctx['perfil'] == 'jefatura'
    ausencias = AusenciaCobertura.objects.filter(
        estado__in=[EstadoAusenciaCobertura.REPORTADA, EstadoAusenciaCobertura.PROPUESTA],
        archivado_prueba_en__isnull=True).select_related('bloque__consultorio').order_by(
            'fecha_ausencia', 'bloque__hora_inicio')
    cola = url('ausencias_pendientes')
    bandeja = url('bandeja_eges')
    ctx['indicadores'].append(indicador('Ausencias pendientes', len(ausencias), 'rojo', 'user-clock', cola))
    for a in ausencias:
        b = a.bloque
        ctx['filas'].append(fila(a.fecha_ausencia, 'Cobertura sin confirmar',
            horario(b.consultorio.nombre, b.hora_inicio, b.hora_fin), 'Resolver',
            url('resolver_ausencia', a.pk), 'rojo', 'user-clock'))
    if jefe:
        extras = SolicitudAgendaExtra.objects.filter(estado=EstadoSolicitudExtra.PENDIENTE).select_related(
            'consultorio').order_by('fecha_solicitada', 'hora_inicio')
        destino = url('solicitudes_extra_lista')
        ctx['indicadores'].append(indicador('Agendas extra por revisar', len(extras), 'ambar', 'calendar-plus', destino))
        for s in extras:
            ctx['filas'].append(fila(s.fecha_solicitada, 'Solicitud de agenda extra',
                horario(s.consultorio.nombre, s.hora_inicio, s.hora_fin), 'Revisar',
                destino + f'#solicitud-{s.pk}', 'ambar', 'calendar-plus'))
        ctx['accesos'] = [('clipboard-check', 'Aprobaciones', url('residencia_propuestas')),
                          ('table-cells', 'Grilla semanal', url('grilla_semanal')), ('inbox', 'Bandeja EGeS', bandeja)]
        return
    tareas = TareaAgendaEGES.objects.filter(archivado_prueba_en__isnull=True)
    pendientes = tareas.filter(estado=EstadoTareaEGES.PENDIENTE).select_related('consultorio').order_by('hora_inicio', 'pk')
    proximas = sum(hoy <= a.fecha_ausencia <= hoy + timedelta(weeks=4) for a in ausencias)
    ctx['indicadores'].extend([
        indicador('Pendientes en EGeS', len(pendientes), 'azul', 'inbox', bandeja),
        indicador('Sin cubrir · 4 semanas', proximas, 'ambar', 'calendar-xmark', cola),
    ])
    cantidades = Counter(t.accion for t in pendientes)
    for t in pendientes:
        ctx['filas'].append(fila(t.fecha_afectada or t.fecha_desde or hoy, t.get_accion_display(),
            t.consultorio.nombre + ' · EGeS', 'Ver tarea', url('bandeja_eges', tarea=t.pk), 'azul', 'inbox'))
    ctx.update(lateral_titulo='Bandeja EGeS', lateral_url=bandeja, lateral_texto='Abrir bandeja EGeS')
    for clave, texto, color, icono in [('HABILITAR', 'Habilitar agendas', 'azul', 'calendar-plus'),
                                      ('REASIGNAR', 'Reasignar agendas', 'violeta', 'people-arrows'),
                                      ('DESHABILITAR', 'Deshabilitar agendas', 'rojo', 'calendar-minus')]:
        ctx['lateral'].append(fila(None, texto, 'Pendientes', cantidades[clave], bandeja, color, icono))
    ctx['lateral'].append(fila(None, 'Tareas suspendidas', 'Revisar antes de ejecutar',
        tareas.filter(estado=EstadoTareaEGES.SUSPENDIDA).count(), bandeja + '#tareas-suspendidas', 'ambar', 'pause'))
    ctx['accesos'] = [('user-clock', 'Ausencias pendientes', cola),
                      ('calendar-plus', 'Publicar franjas', url('residencia') + '#publicar-franjas'),
                      ('table-cells', 'Grilla semanal', url('grilla_semanal'))]


def _planta(ctx, hoy):
    lunes = hoy - timedelta(days=hoy.weekday())
    domingo = lunes + timedelta(days=6)
    bloques = BloqueHorario.objects.activos().filter(consultorio__esta_activo=True,
        fecha_inicio_vigencia__lte=domingo).filter(Q(fecha_fin_vigencia__isnull=True) |
        Q(fecha_fin_vigencia__gte=lunes)).select_related('consultorio', 'profesional_interno',
        'profesional_externo').order_by('dia_semana', 'hora_inicio')
    excepciones = set(ExcepcionBloque.objects.filter(fecha__range=(lunes, domingo)).values_list('bloque_id', 'fecha'))
    salas, profesionales = Counter(), set()
    for b in bloques:
        dia = lunes + timedelta(days=b.dia_semana)
        if es_bloque_de_residencia(b) or (b.pk, dia) in excepciones or not b.esta_vigente(dia):
            continue
        salas[b.consultorio.nombre] += 1
        if b.profesional_interno_id or b.profesional_externo_id:
            profesionales.add((b.profesional_interno_id, b.profesional_externo_id))
        ctx['filas'].append(fila(dia, b.nombre_profesional(),
            horario(b.consultorio.nombre, b.hora_inicio, b.hora_fin), 'Editar',
            url('bloque_editar', b.pk, next=reverse('consultorios:mi_tablero')), 'violeta', 'user-doctor'))
    grilla = url('grilla_semanal')
    listado = url('profesionales_lista')
    ctx.update(periodo=f'{lunes:%d/%m} al {domingo:%d/%m}', lateral_titulo='Bloques por sala',
               lateral_url=grilla, lateral_texto='Ver grilla semanal')
    ctx['indicadores'] = [indicador('Bloques de planta', len(ctx['filas']), 'violeta', 'calendar-week', grilla),
                          indicador('Profesionales de planta', len(profesionales), 'azul', 'user-doctor', listado),
                          indicador('Salas con bloques', len(salas), 'verde', 'hospital', '#resumen-lateral')]
    for sala, n in sorted(salas.items()):
        ctx['lateral'].append(fila(None, sala, 'Bloques de planta', n, grilla, 'violeta', 'hospital'))
    ctx['accesos'] = [('plus', 'Nuevo bloque', url('bloque_crear', next=reverse('consultorios:mi_tablero'))),
                      ('magnifying-glass', 'Buscar franjas', url('pantalla_buscar_franjas')),
                      ('user-doctor', 'Profesionales', listado)]


def _salas(ctx, disponibilidad):
    estados = {'OCUPADO': 'En uso', 'LIBRE': 'Disponible', 'MANTENIMIENTO': 'Equipo fuera de servicio',
               'SIN_EQUIPO': 'Sin ecógrafo', 'EQUIPO_INCIERTO': 'Equipo sin verificar',
               'RESERVADO': 'Reservado sin cobertura', 'FUERA_HORARIO': 'Fuera de horario'}
    salas = disponibilidad['consultorios']
    ahora = disponibilidad['fecha_hora']
    conteo = Counter(s['estado'] for s in salas)
    destino = url('resumen')
    ctx.update(periodo=f'{ahora:%d/%m · %H:%M}', lateral_titulo='Próximos horarios',
               lateral_url=url('grilla_semanal'), lateral_texto='Ver grilla semanal')
    ctx['indicadores'] = [
        indicador('En uso', conteo['OCUPADO'], 'azul', 'user-doctor', destino),
        indicador('Disponibles', conteo['LIBRE'], 'verde', 'door-open', destino),
        indicador('Otros estados', len(salas)-conteo['OCUPADO']-conteo['LIBRE'], 'ambar', 'clock', destino)]
    for s in salas:
        sala, estado, prox = s['consultorio'], s['estado'], s.get('proximo_turno')
        enlace = url('agenda_consultorio', sala.pk, fecha=ahora.date())
        detalle = estados.get(estado, 'Revisar agenda')
        if estado == 'OCUPADO':
            detalle += ' · ' + ', '.join(str(t['profesional']) if not t.get('ausencia_pendiente')
                                          else 'Ausencia pendiente' for t in s['ocupando'])
        if estado == 'LIBRE' and s.get('disponible_hasta'):
            detalle += f" hasta las {s['disponible_hasta']:%H:%M}"
        color, icono = {'LIBRE': ('verde', 'door-open'), 'OCUPADO': ('azul', 'user-doctor')}.get(estado, ('ambar', 'clock'))
        ctx['filas'].append(fila(None, sala.nombre, detalle, 'Agenda', enlace, color, icono))
        if prox:
            ctx['lateral'].append(fila(prox['hora_inicio'], sala.nombre,
                                       'Sin cobertura' if prox.get('ausencia_cerrada') else (
                                           'Ausencia pendiente' if prox.get('ausencia_pendiente') else prox['profesional']),
                                       prox['hora_inicio'].strftime('%H:%M'), enlace, 'azul', 'clock'))
    ctx['lateral'].sort(key=lambda f: f['fecha'])
    ctx['accesos'] = [('table-cells', 'Grilla semanal', url('grilla_semanal')),
                      ('hospital', 'Consultorios', url('lista')), ('calendar-day', 'Agenda del día', destino)]
