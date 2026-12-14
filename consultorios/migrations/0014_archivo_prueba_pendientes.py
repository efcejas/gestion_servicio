from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ('consultorios', '0013_grupos_consultorios'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        operation
        for model_name in ('ausenciacobertura', 'tareaagendaeges')
        for operation in (
            migrations.AddField(
                model_name=model_name, name='archivado_prueba_en',
                field=models.DateTimeField(blank=True, null=True),
            ),
            migrations.AddField(
                model_name=model_name, name='archivado_prueba_por',
                field=models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='+', to=settings.AUTH_USER_MODEL,
                ),
            ),
        )
    ]
