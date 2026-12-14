from django.db import migrations


def crear_grupos(apps, schema_editor):
    grupo = apps.get_model('auth', 'Group')
    for nombre in ('Registro de Consultorios', 'Administración de Consultorios'):
        grupo.objects.using(schema_editor.connection.alias).get_or_create(name=nombre)


class Migration(migrations.Migration):
    dependencies = [('consultorios', '0012_reutilizacion_puntual'), ('auth', '0012_alter_user_first_name_max_length')]
    operations = [migrations.RunPython(crear_grupos, reverse_code=migrations.RunPython.noop)]
