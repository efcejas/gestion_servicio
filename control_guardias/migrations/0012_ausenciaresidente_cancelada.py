from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('control_guardias', '0011_slot_vacante_integridad'),
    ]

    operations = [
        migrations.AddField(
            model_name='ausenciaresidente',
            name='cancelada',
            field=models.BooleanField(default=False),
        ),
    ]
