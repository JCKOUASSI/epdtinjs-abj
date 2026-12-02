from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("injs_lmd", "0002_libelles_etudiants_enseignants"),
    ]

    operations = [
        migrations.AlterField(
            model_name="seancepublicationregistry",
            name="formation",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="registres_seances",
                to="formations.formation",
            ),
        ),
        migrations.AlterField(
            model_name="seancepublicationregistry",
            name="groupe_principal",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.PROTECT,
                related_name="registres_seances_principales",
                to="groupes.groupe",
            ),
        ),
    ]
