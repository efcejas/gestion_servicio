from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('consultorios', '0016_referentes_publicacion_general'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='franjaresidencia',
            name='reserva_aprobada',
            field=models.ForeignKey(null=True, blank=True, on_delete=django.db.models.deletion.PROTECT,
                                    related_name='+', to='consultorios.bloquehorario'),
        ),
        migrations.CreateModel(
            name='PropuestaBloqueResidencia',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('fecha', models.DateField()),
                ('inicio', models.TimeField()),
                ('fin', models.TimeField()),
                ('anio', models.PositiveSmallIntegerField(choices=[(1, 'R1'), (2, 'R2'), (3, 'R3'), (4, 'R4')])),
                ('practica', models.CharField(max_length=20)),
                ('original', models.JSONField(blank=True, default=dict)),
                ('estado', models.CharField(choices=[('PENDIENTE', 'Pendiente de aprobación'), ('APROBADA', 'Aprobada'), ('DEVUELTA', 'Devuelta'), ('RECHAZADA', 'Rechazada')], default='PENDIENTE', max_length=12)),
                ('creada_en', models.DateTimeField(auto_now_add=True)),
                ('resuelta_en', models.DateTimeField(blank=True, null=True)),
                ('comentario', models.CharField(blank=True, max_length=500)),
                ('bloque_aprobado', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='consultorios.bloquehorario')),
                ('bloque_original', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to='consultorios.bloquehorario')),
                ('consultorio', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to='consultorios.consultorio')),
                ('resuelta_por', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
                ('solicitada_por', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='+', to=settings.AUTH_USER_MODEL)),
            ],
            options={
                'ordering': ('-creada_en', '-pk'),
                'constraints': [
                    models.CheckConstraint(condition=models.Q(fin__gt=models.F('inicio')), name='res_propuesta_horas_validas'),
                    models.CheckConstraint(condition=models.Q(anio__range=(1, 4)), name='res_propuesta_anio_valido'),
                ],
            },
        )
    ]
