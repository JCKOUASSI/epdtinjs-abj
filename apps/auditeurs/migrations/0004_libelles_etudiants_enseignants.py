# Harmonisation des libellés : aucune donnée ni colonne renommée.

from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ("auditeurs", "0003_auditeur_nouveaux_champs"),
    ]

    operations = [
        migrations.AlterModelOptions(
            name="auditeur",
            options={"ordering": ["nom", "prenom"], "verbose_name": "Étudiant", "verbose_name_plural": "Étudiants"},
        ),
    ]
