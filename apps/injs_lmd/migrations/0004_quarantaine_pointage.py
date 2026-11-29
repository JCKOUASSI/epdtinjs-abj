from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("injs_lmd", "0003_proteger_parents_registre"),
    ]

    operations = [
        migrations.AddField(
            model_name="seancepublicationregistry",
            name="quarantaine_pointage_at",
            field=models.DateTimeField(
                blank=True,
                db_index=True,
                editable=False,
                help_text="Protection conservatoire après un callback contradictoire ; ne prouve pas un pointage réel.",
                null=True,
            ),
        ),
        migrations.CreateModel(
            name="NotificationPointageEnQuarantaine",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                (
                    "etat_pointage",
                    models.CharField(
                        choices=[
                            ("AUCUN", "Aucun pointage enregistré"),
                            ("OUVERTE_EN_COURS", "Séance QR ouverte / en cours"),
                            ("DEJA_POINTEE", "Au moins un pointage enregistré"),
                            ("CLOTUREE", "Présences clôturées"),
                        ],
                        max_length=20,
                    ),
                ),
                ("nb_pointages", models.PositiveIntegerField()),
                ("motif", models.CharField(max_length=40)),
                ("recu_at", models.DateTimeField(auto_now_add=True)),
                (
                    "registre",
                    models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="notifications_pointage_quarantaine",
                        to="injs_lmd.seancepublicationregistry",
                    ),
                ),
            ],
            options={
                "verbose_name": "Notification de pointage en quarantaine",
                "verbose_name_plural": "Notifications de pointage en quarantaine",
                "constraints": [
                    models.UniqueConstraint(
                        fields=("registre", "etat_pointage", "nb_pointages"),
                        name="uniq_quarantaine_signal_pointage",
                    )
                ],
            },
        ),
    ]
