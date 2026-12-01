"""Réconciliation par identifiants stables (A8, R-07).

Un échange inter-applicatif qui décide « qui est qui » à partir d'un nom casse à la première
homonymie. Ces garde-fous vérifient que la couche interop s'appuie sur des identifiants
(`uuid`, `matricule`, `numero`) et jamais sur un nom ou un prénom.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

RACINE = Path(__file__).resolve().parents[2] / "apps" / "injs_lmd"

# Recherche d'un nom dans une requête ORM sur un étudiant ou un enseignant.
MOTIFS_INTERDITS = [
    re.compile(r"Auditeur[^\n]{0,120}\.(?:objects\.)?(?:filter|get)\([^\n]*\bnom"),
    re.compile(r"Formateur[^\n]{0,120}\.(?:objects\.)?(?:filter|get)\([^\n]*\bnom"),
    re.compile(r"(?:filter|get)\(\s*nom=(?!.*consommateur)"),
    re.compile(r"nom__iexact"),
]


# Fichiers d'échange de données sur des personnes : ceux où une réconciliation par nom serait
# une erreur. Les commandes d'exploitation Outbox cherchent un *consommateur* par son nom, ce
# qui est légitime et explicitement hors de ce garde-fou.
FICHIERS_DE_PERSONNES = ("api_views.py", "scope.py", "services/sync_presences.py", "services/importer.py")


def _sources() -> list[Path]:
    return [RACINE / chemin for chemin in FICHIERS_DE_PERSONNES if (RACINE / chemin).exists()]


def test_aucune_reconciliation_par_nom_dans_la_couche_interop():
    coupables = []
    for source in _sources():
        contenu = source.read_text(encoding="utf-8")
        for motif in MOTIFS_INTERDITS:
            for correspondance in motif.finditer(contenu):
                ligne = contenu[: correspondance.start()].count("\n") + 1
                coupables.append(f"{source.relative_to(RACINE)}:{ligne}")
    assert not coupables, (
        "La couche interop ne doit pas identifier un étudiant ou un enseignant par son nom : " f"{coupables}"
    )


def test_les_payloads_portent_des_identifiants_stables():
    """Chaque charge utile de synchronisation doit exposer un identifiant non ambigu."""
    source = (RACINE / "services" / "sync_presences.py").read_text(encoding="utf-8")

    for identifiant in ("seance_uuid", "dossier_etudiant_uuid", "idempotency_key"):
        assert identifiant in source, f"la charge utile doit porter {identifiant}"


@pytest.mark.django_db
def test_deux_etudiants_homonymes_restent_distincts(formation):
    """Deux inscrits de même nom ne doivent jamais être confondus par un identifiant."""
    from apps.auditeurs.models import Auditeur
    from apps.formations.models import Inscription

    premier = Auditeur.objects.create(matricule="MAT-0001", nom="KONE", prenom="Awa")
    second = Auditeur.objects.create(matricule="MAT-0002", nom="KONE", prenom="Awa")
    for auditeur in (premier, second):
        Inscription.objects.create(formation=formation, auditeur=auditeur)

    assert Auditeur.objects.filter(nom="KONE").count() == 2
    assert Auditeur.objects.get(matricule="MAT-0001").pk != Auditeur.objects.get(matricule="MAT-0002").pk
    assert premier.pk != second.pk
