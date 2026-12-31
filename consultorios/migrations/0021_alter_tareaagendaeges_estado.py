from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('consultorios', '0020_franjaresidencia_historial_and_more'),
    ]

    operations = [
        migrations.AlterField(
            model_name='tareaagendaeges',
            name='estado',
            field=models.CharField(
                choices=[
                    ('PENDIENTE', 'Pendiente'),
                    ('EJECUTADO', 'Ejecutado en EGES'),
                    ('SUSPENDIDA', 'Suspendida por ausencia'),
                ],
                default='PENDIENTE',
                max_length=20,
            ),
        ),
    ]
