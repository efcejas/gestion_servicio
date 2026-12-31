from django.conf import settings
from django.db import models


class PublicacionResidencia(models.Model):
    titulo = models.CharField(max_length=100)
    plazo = models.DateField()
    publicada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    cerrada_en = models.DateTimeField(null=True, blank=True)


class FranjaResidencia(models.Model):
    publicacion = models.ForeignKey(PublicacionResidencia, on_delete=models.CASCADE, related_name='franjas')
    consultorio = models.ForeignKey('consultorios.Consultorio', on_delete=models.PROTECT)
    fecha = models.DateField()
    inicio = models.TimeField()
    fin = models.TimeField()
    anio = models.PositiveSmallIntegerField(choices=[(i, f'R{i}') for i in range(1, 5)], null=True, blank=True)
    descartada_por = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='+')
    planta_revisada = models.BooleanField(default=False)
    practica = models.CharField(max_length=20)
    ausencia_origen = models.OneToOneField('consultorios.AusenciaCobertura', null=True, blank=True, on_delete=models.PROTECT)
    agenda_extra = models.OneToOneField('consultorios.SolicitudAgendaExtra', null=True, blank=True, on_delete=models.PROTECT)
    bloque = models.OneToOneField('consultorios.BloqueHorario', null=True, blank=True, on_delete=models.PROTECT)
    reserva_aprobada = models.ForeignKey('consultorios.BloqueHorario', null=True, blank=True,
                                       on_delete=models.PROTECT, related_name='+')
    propuesta_aprobada = models.ForeignKey(
        'consultorios.PropuestaBloqueResidencia', null=True, blank=True,
        on_delete=models.PROTECT, related_name='ocurrencias',
    )
    prioridad_aprobada = models.CharField(max_length=6, blank=True)
    residente_nominal = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.PROTECT, related_name='+',
    )
    tarea_eges = models.ForeignKey(
        'consultorios.TareaAgendaEGES', null=True, blank=True, on_delete=models.PROTECT, related_name='+',
    )
    historial = models.JSONField(default=list, blank=True)
    estado = models.CharField(max_length=16, default='OFRECIDA', choices=[
        ('OFRECIDA', 'Ofrecida'), ('RESERVADA', 'Reservada por año'),
        ('CONFIRMADA', 'Confirmada con nombre'), ('SIN_COBERTURA', 'Sin cubrir'),
    ])

    @property
    def hora_inicio(self):
        return self.inicio

    @property
    def hora_fin(self):
        return self.fin

    class Meta:
        ordering = ('fecha', 'inicio', 'pk')
        constraints = [
            models.CheckConstraint(condition=models.Q(fin__gt=models.F('inicio')), name='residencia_franja_horas_validas'),
            models.CheckConstraint(condition=models.Q(anio__range=(1, 4)), name='residencia_franja_anio_valido'),
            models.UniqueConstraint(
                fields=('reserva_aprobada', 'fecha'),
                condition=models.Q(propuesta_aprobada__isnull=False),
                name='res_ocurrencia_reserva_fecha',
            ),
            models.CheckConstraint(
                condition=models.Q(propuesta_aprobada__isnull=True) | models.Q(reserva_aprobada__isnull=False),
                name='res_ocurrencia_tiene_reserva',
            ),
        ]

class PropuestaBloqueResidencia(models.Model):
    ESTADOS = [('PENDIENTE', 'Pendiente de aprobación'), ('APROBADA', 'Aprobada'),
               ('DEVUELTA', 'Devuelta'), ('RECHAZADA', 'Rechazada')]
    consultorio = models.ForeignKey('consultorios.Consultorio', on_delete=models.PROTECT)
    solicitada_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    bloque_original = models.ForeignKey('consultorios.BloqueHorario', on_delete=models.PROTECT,
                                        null=True, blank=True, related_name='+')
    bloque_aprobado = models.ForeignKey('consultorios.BloqueHorario', on_delete=models.PROTECT,
                                        null=True, blank=True, related_name='+')
    fecha = models.DateField()
    inicio = models.TimeField()
    fin = models.TimeField()
    anio = models.PositiveSmallIntegerField(choices=[(i, f'R{i}') for i in range(1, 5)], null=True, blank=True)
    fecha_fin = models.DateField(null=True, blank=True)
    frecuencia = models.CharField(max_length=20, default='UNICA', choices=[
        ('UNICA', 'Una fecha'), ('SEMANAL', 'Semanal'), ('QUINCENAL', 'Quincenal'),
    ])
    historial = models.JSONField(default=list, blank=True)
    practica = models.CharField(max_length=20)
    original = models.JSONField(default=dict, blank=True)
    estado = models.CharField(max_length=12, default='PENDIENTE', choices=ESTADOS)
    creada_en = models.DateTimeField(auto_now_add=True)
    resuelta_en = models.DateTimeField(null=True, blank=True)
    resuelta_por = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT,
                                     null=True, blank=True, related_name='+')
    comentario = models.CharField(max_length=500, blank=True)

    class Meta:
        ordering = ('-creada_en', '-pk')
        constraints = [
            models.CheckConstraint(condition=models.Q(fin__gt=models.F('inicio')), name='res_propuesta_horas_validas'),
            models.CheckConstraint(condition=models.Q(anio__isnull=True) | models.Q(anio__range=(1, 4)), name='res_propuesta_anio_valido'),
        ]
