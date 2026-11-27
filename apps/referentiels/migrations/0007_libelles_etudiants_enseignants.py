# Harmonisation des libellés : aucune donnée ni colonne renommée.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("referentiels", "0006_alter_module_specialite"),
    ]

    operations = [
        migrations.AlterField(
            model_name="module",
            name="specialite",
            field=models.ForeignKey(
                help_text="Spécialité du module. Pour l'affectation des enseignants : prise en compte de cette spécialité et de toute autre entrée du référentiel dont le code ou le libellé est identique au titre du module (insensible à la casse).",
                on_delete=django.db.models.deletion.PROTECT,
                related_name="modules",
                to="referentiels.specialite",
            ),
        ),
    ]
