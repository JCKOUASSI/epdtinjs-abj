"""Baux expérimentaux : la table existe même si le service est désactivé."""

import uuid

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("injs_lmd", "0007_proteger_receptions_prototype"),
    ]

    operations = [
        migrations.CreateModel(
            name="BailOutboxPrototype",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("identifiant", models.UUIDField(default=uuid.uuid4, editable=False, unique=True)),
                ("generation", models.PositiveBigIntegerField(default=1)),
                ("expire_le", models.DateTimeField()),
                ("reception_declaree_le", models.DateTimeField(blank=True, null=True)),
                (
                    "consommateur",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="baux",
                        to="injs_lmd.consommateuroutboxprototype",
                    ),
                ),
                (
                    "evenement",
                    models.ForeignKey(
                        db_column="evenement_uuid",
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="baux_prototype",
                        to="injs_lmd.syncoutboxevent",
                        to_field="event_uuid",
                    ),
                ),
            ],
            options={
                "verbose_name": "Bail Outbox expérimental",
                "verbose_name_plural": "Baux Outbox expérimentaux",
                "constraints": [
                    models.UniqueConstraint(fields=("consommateur", "evenement"), name="uniq_outbox_proto_bail"),
                    models.CheckConstraint(check=models.Q(generation__gte=1), name="ck_outbox_proto_bail_generation"),
                ],
            },
        ),
    ]
