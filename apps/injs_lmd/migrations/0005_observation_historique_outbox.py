from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("injs_lmd", "0004_quarantaine_pointage"),
    ]

    operations = [
        migrations.AddField(
            model_name="notificationpointageenquarantaine",
            name="historique_outbox_incoherent_observe",
            field=models.BooleanField(
                default=False,
                editable=False,
                help_text=(
                    "Historique courant incohérent observé lors d'un callback de ce couple ; "
                    "l'observation peut dater d'un rejeu postérieur à recu_at."
                ),
            ),
        ),
    ]
