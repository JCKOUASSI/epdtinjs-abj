# Harmonisation des libellés : aucune donnée ni colonne renommée.

import django.core.validators
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("auditeurs", "0004_libelles_etudiants_enseignants"),
        ("groupes", "0003_groupe_rythme_mensuel_inherit"),
    ]

    operations = [
        migrations.AlterField(
            model_name="groupe",
            name="max_auditeurs",
            field=models.PositiveIntegerField(
                default=25,
                validators=[django.core.validators.MinValueValidator(1)],
                verbose_name="Capacité maximale d'étudiants",
            ),
        ),
        migrations.AlterField(
            model_name="groupeauditeur",
            name="auditeur",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="groupes",
                to="auditeurs.auditeur",
                verbose_name="Étudiant",
            ),
        ),
    ]
