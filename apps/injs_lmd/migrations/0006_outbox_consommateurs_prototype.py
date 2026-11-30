import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("injs_lmd", "0005_observation_historique_outbox"),
    ]

    operations = [
        migrations.CreateModel(
            name="ConsommateurOutboxPrototype",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("identifiant", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("nom", models.CharField(max_length=64, unique=True)),
            ],
            options={
                "verbose_name": "Consommateur Outbox expérimental",
                "verbose_name_plural": "Consommateurs Outbox expérimentaux",
            },
        ),
        migrations.CreateModel(
            name="ReceptionOutboxPrototype",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("evenement_uuid", models.UUIDField()),
                ("declaree_le", models.DateTimeField(auto_now_add=True)),
                (
                    "consommateur",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="receptions",
                        to="injs_lmd.consommateuroutboxprototype",
                    ),
                ),
            ],
            options={
                "verbose_name": "Réception Outbox expérimentale",
                "verbose_name_plural": "Réceptions Outbox expérimentales",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("consommateur", "evenement_uuid"), name="uniq_outbox_proto_reception"
                    )
                ],
            },
        ),
    ]
