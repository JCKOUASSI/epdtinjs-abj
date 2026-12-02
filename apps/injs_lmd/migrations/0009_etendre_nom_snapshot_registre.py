from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("injs_lmd", "0008_baux_outbox_prototype"),
    ]

    operations = [
        migrations.AlterField(
            model_name="seancepublicationregistry",
            name="snapshot_formateur_nom",
            field=models.CharField(blank=True, default="", max_length=301),
        ),
    ]
