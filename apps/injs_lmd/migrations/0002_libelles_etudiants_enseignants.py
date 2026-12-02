# Harmonisation des libellés : aucune donnée ni colonne renommée.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("auditeurs", "0004_libelles_etudiants_enseignants"),
        ("formations", "0038_libelles_etudiants_enseignants"),
        ("injs_lmd", "0001_initial"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="auditeurprofillmd",
            options={
                "verbose_name": "Profil académique LMD d'étudiant",
                "verbose_name_plural": "Profils académiques LMD d'étudiants",
            },
        ),
        migrations.AlterModelOptions(
            name="formateurprofillmd",
            options={"verbose_name": "Profil enseignant INJS", "verbose_name_plural": "Profils enseignants INJS"},
        ),
        migrations.AlterModelOptions(
            name="indisponibiliteformateur",
            options={
                "ordering": ["-date_debut", "formateur__nom"],
                "verbose_name": "Indisponibilité d'enseignant",
                "verbose_name_plural": "Indisponibilités d'enseignants",
            },
        ),
        migrations.AlterField(
            model_name="auditeurprofillmd",
            name="auditeur",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="profil_lmd",
                to="auditeurs.auditeur",
                verbose_name="Étudiant",
            ),
        ),
        migrations.AlterField(
            model_name="externalentitymapping",
            name="entity_type",
            field=models.CharField(
                choices=[
                    ("ANNEE_ACADEMIQUE", "Année académique"),
                    ("FILIERE", "Filière"),
                    ("PARCOURS", "Parcours / Offre"),
                    ("MAQUETTE", "Maquette LMD"),
                    ("NIVEAU", "Niveau académique"),
                    ("SEMESTRE", "Semestre LMD"),
                    ("FAMILLE_MODULE", "Famille de modules"),
                    ("UE", "Unité d'Enseignement"),
                    ("ECUE", "ECUE"),
                    ("FORMATION", "Formation SYGET"),
                    ("PERIODE", "Période de formation"),
                    ("MODULE", "Module SYGET"),
                    ("GROUPE", "Groupe / Sous-groupe"),
                    ("AUDITEUR", "Étudiant / Participant"),
                    ("FORMATEUR", "Enseignant / Intervenant"),
                    ("SITE", "Site"),
                    ("BATIMENT", "Bâtiment"),
                    ("SALLE", "Salle"),
                    ("VAGUE", "Vague / Cohorte"),
                    ("SEANCE", "Séance EDT"),
                ],
                db_index=True,
                max_length=32,
            ),
        ),
        migrations.AlterField(
            model_name="formateurprofillmd",
            name="formateur",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="profil_lmd",
                to="formations.formateur",
                verbose_name="Enseignant",
            ),
        ),
        migrations.AlterField(
            model_name="indisponibiliteformateur",
            name="formateur",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="indisponibilites",
                to="formations.formateur",
                verbose_name="Enseignant",
            ),
        ),
    ]
