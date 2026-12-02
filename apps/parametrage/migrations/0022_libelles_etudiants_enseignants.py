# Harmonisation des libellés : aucune donnée ni colonne renommée.

import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("parametrage", "0021_remove_moduletypeformationniveau_uniq_module_type_niveau_injs_and_more"),
    ]

    operations = [
        migrations.AlterField(
            model_name="parametreformation",
            name="max_auditeurs_groupe_defaut",
            field=models.PositiveIntegerField(
                default=25,
                validators=[django.core.validators.MinValueValidator(1)],
                verbose_name="Nombre maximal d'étudiants par groupe",
            ),
        ),
        migrations.AlterField(
            model_name="parametreformation",
            name="tolerance_capacite_salle",
            field=models.PositiveIntegerField(
                default=0,
                help_text="Tolérance (étudiants) pour le veto de capacité salle : une salle est exclue si capacite_max < effectif − tolerance. 0 = veto strict (capacité ≥ effectif). Augmenter pour autoriser une légère surcharge (ex. 2 → tolère 2 étudiants en trop).",
            ),
        ),
        migrations.AlterField(
            model_name="parametregeneral",
            name="max_auditeurs_groupe_defaut",
            field=models.PositiveIntegerField(
                default=25,
                validators=[django.core.validators.MinValueValidator(1)],
                verbose_name="Nombre maximal d'étudiants par groupe",
            ),
        ),
        migrations.AlterField(
            model_name="parametregeneral",
            name="tolerance_capacite_salle",
            field=models.PositiveIntegerField(
                default=0,
                help_text="Tolérance (étudiants) pour le veto de capacité salle : une salle est exclue si capacite_max < effectif − tolerance. 0 = veto strict (capacité ≥ effectif). Augmenter pour autoriser une légère surcharge (ex. 2 → tolère 2 étudiants en trop).",
            ),
        ),
    ]
