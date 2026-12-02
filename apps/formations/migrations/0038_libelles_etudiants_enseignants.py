# Harmonisation des libellés : aucune donnée ni colonne renommée.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("auditeurs", "0004_libelles_etudiants_enseignants"),
        ("formations", "0037_alter_formationmodule_volume_horaire"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="affectationformateurgroupe",
            options={
                "ordering": ["groupe__nom", "module__titre", "formateur__nom", "formateur__prenom"],
                "verbose_name": "Affectation d'enseignant au groupe",
                "verbose_name_plural": "Affectations d'enseignants aux groupes",
            },
        ),
        migrations.AlterModelOptions(
            name="formateur",
            options={"ordering": ["nom", "prenom"], "verbose_name": "Enseignant", "verbose_name_plural": "Enseignants"},
        ),
        migrations.AlterField(
            model_name="affectationformateurgroupe",
            name="formateur",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="affectations_groupes",
                to="formations.formateur",
                verbose_name="Enseignant",
            ),
        ),
        migrations.AlterField(
            model_name="formationmodule",
            name="formateur_email",
            field=models.EmailField(
                blank=True,
                default="",
                help_text="E-mail de l'enseignant",
                max_length=254,
                verbose_name="E-mail de l'enseignant",
            ),
        ),
        migrations.AlterField(
            model_name="formationmodule",
            name="formateur_nom",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Enseignant affecté au module (un seul nom)",
                max_length=150,
                verbose_name="Nom de l'enseignant",
            ),
        ),
        migrations.AlterField(
            model_name="formationmodule",
            name="formateur_numero",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Numéro de l'enseignant",
                max_length=30,
                verbose_name="Numéro de l'enseignant",
            ),
        ),
        migrations.AlterField(
            model_name="formationmodule",
            name="formateur_organisation",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Organisation de l'enseignant",
                max_length=150,
                verbose_name="Organisation de l'enseignant",
            ),
        ),
        migrations.AlterField(
            model_name="formationmodule",
            name="formateur_prenom",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Prénom de l'enseignant affecté au module",
                max_length=150,
                verbose_name="Prénom de l'enseignant",
            ),
        ),
        migrations.AlterField(
            model_name="formationmodule",
            name="formateur_telephone",
            field=models.CharField(
                blank=True,
                default="",
                help_text="Téléphone de l'enseignant",
                max_length=30,
                verbose_name="Téléphone de l'enseignant",
            ),
        ),
        migrations.AlterField(
            model_name="inscription",
            name="auditeur",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="inscriptions",
                to="auditeurs.auditeur",
                verbose_name="Étudiant",
            ),
        ),
    ]
