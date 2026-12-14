from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('consultorios', '0011_reemplazo_profesional')]
    operations = [
        migrations.AddField(model_name='ausenciacobertura', name='practica_alternativa',
            field=models.CharField(blank=True, max_length=20, choices=[
                ('ECO_GENERAL', 'Ecografía General'), ('ECO_DOPPLER', 'Ecografía Doppler'),
                ('ECO_OBSTETRICA', 'Ecografía Obstétrica'), ('ECO_PEDIATRICA', 'Ecografía Pediátrica'),
                ('ECO_MSK', 'Ecografía Musculoesquelética'), ('INTERV', 'Intervencionismo Ecoguiado'),
                ('OTRO', 'Otro'),
            ])),
        migrations.AddField(model_name='ausenciacobertura', name='detalle_practica_alternativa',
            field=models.CharField(blank=True, max_length=120)),
        migrations.AddField(model_name='ausenciacobertura', name='agenda_alternativa',
            field=models.OneToOneField(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT,
                related_name='ausencia_de_origen', to='consultorios.solicitudagendaextra')),
    ]
