from django.db import migrations


def crear_grupo(apps, schema_editor):
    Group = apps.get_model('auth', 'Group')
    Group.objects.using(schema_editor.connection.alias).get_or_create(
        name='Coordinacion de Consultorios',
    )


class Migration(migrations.Migration):
    dependencies = [('consultorios', '0017_propuesta_bloque_residencia')]
    operations = [migrations.RunPython(crear_grupo, migrations.RunPython.noop)]
