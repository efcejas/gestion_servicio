from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('consultorios', '0009_calendarioferiados_excepcionbloque')]
    operations = [
        migrations.AlterField(
            model_name='ausenciacobertura',
            name='estado',
            field=models.CharField(
                max_length=20, default='REPORTADA',
                choices=[
                    ('REPORTADA', 'Reportada'), ('PROPUESTA', 'Propuesta'),
                    ('CONFIRMADA', 'Confirmada'), ('CANCELADA', 'Cancelada'),
                    ('SIN_COBERTURA', 'Cerrada sin cobertura'),
                ],
                help_text='Estado del circuito de ausencia/cobertura',
            ),
        ),
    ]
