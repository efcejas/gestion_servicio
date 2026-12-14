from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('consultorios', '0010_ausencia_sin_cobertura'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField(
            model_name='ausenciacobertura', name='reemplazo_interno',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name='reemplazos_profesionales_consultorios', to=settings.AUTH_USER_MODEL),
        ),
        migrations.AddField(
            model_name='ausenciacobertura', name='reemplazo_externo',
            field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name='reemplazos_profesionales_consultorios', to='consultorios.profesionalexterno'),
        ),
    ]
