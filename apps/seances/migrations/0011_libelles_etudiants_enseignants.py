# Harmonisation des libellés : aucune donnée ni colonne renommée.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("formations", "0038_libelles_etudiants_enseignants"),
        ("seances", "0010_seance_formateur_referentiel"),
    ]

    operations = [
        migrations.AlterField(
            model_name="seance",
            name="formateur_email",
            field=models.EmailField(blank=True, default="", max_length=254, verbose_name="E-mail de l'enseignant"),
        ),
        migrations.AlterField(
            model_name="seance",
            name="formateur_nom",
            field=models.CharField(blank=True, default="", max_length=150, verbose_name="Nom de l'enseignant"),
        ),
        migrations.AlterField(
            model_name="seance",
            name="formateur_numero",
            field=models.CharField(blank=True, default="", max_length=30, verbose_name="Numéro de l'enseignant"),
        ),
        migrations.AlterField(
            model_name="seance",
            name="formateur_organisation",
            field=models.CharField(blank=True, default="", max_length=150, verbose_name="Organisation de l'enseignant"),
        ),
        migrations.AlterField(
            model_name="seance",
            name="formateur_prenom",
            field=models.CharField(blank=True, default="", max_length=150, verbose_name="Prénom de l'enseignant"),
        ),
        migrations.AlterField(
            model_name="seance",
            name="formateur_referentiel",
            field=models.ForeignKey(
                blank=True,
                help_text="Référence référentiel (collisions fiables) ; les champs nom restent le snapshot export.",
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="seances_planifiees",
                to="formations.formateur",
                verbose_name="Enseignant (référentiel)",
            ),
        ),
        migrations.AlterField(
            model_name="seance",
            name="formateur_telephone",
            field=models.CharField(blank=True, default="", max_length=30, verbose_name="Téléphone de l'enseignant"),
        ),
    ]
