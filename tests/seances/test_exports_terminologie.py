"""Tests des synthèses DOCX et PDF après le renommage « Grade » → « Niveau ».

La synthèse UP portait la mention ``/ GRADE {grade}`` ; elle affiche désormais
``/ NIVEAU {grade}``. Ces tests exercent réellement les deux générateurs — le
DOCX est relu avec ``python-docx``, le PDF est produit puis ses textes sont
capturés — pour vérifier le libellé sans dépendre du rendu binaire.
"""

import datetime
from io import BytesIO

import pytest
from docx import Document

from apps.auditeurs.models import Auditeur
from apps.formations.models import FormationModule
from apps.groupes.models import Groupe, GroupeAuditeur
from apps.referentiels.models import Module
from apps.seances import pdf_export
from apps.seances.docx_synthese import SyntheseUPDocxService
from apps.seances.models import Seance
from apps.seances.pdf_export import ExportPlanningPDFService


def _creer_groupe_avec_seance(formation, specialite_generale, *, grade: str, nom_groupe: str):
    """Crée un module, un groupe et une séance pour alimenter les synthèses."""
    module = Module.objects.create(titre="Module Synthèse", specialite=specialite_generale)
    FormationModule.objects.create(
        formation=formation,
        module=module,
        volume_horaire=8,
        date_debut=formation.date_debut,
        date_fin=formation.date_fin,
        site_nom="SITE-A",
        batiment_nom="BAT-A",
        salle_nom="SALLE-A",
    )
    groupe = Groupe.objects.create(formation=formation, nom=nom_groupe, max_auditeurs=25)
    if grade:
        auditeur = Auditeur.objects.create(matricule=f"SYN-{nom_groupe}", nom="KONE", prenom="Awa", grade=grade)
        GroupeAuditeur.objects.create(groupe=groupe, auditeur=auditeur)
    Seance.objects.create(
        groupe=groupe,
        module=module,
        date=datetime.date(2025, 1, 6),
        heure_debut=datetime.time(8, 0),
        heure_fin=datetime.time(12, 0),
        duree_minutes=240,
        salle_nom="SALLE-A",
        site_nom="SITE-A",
        batiment_nom="BAT-A",
        formateur_nom="MARTIN",
        formateur_prenom="Paul",
    )
    return module, groupe


def _texte_docx(contenu: bytes) -> str:
    """Concatène le texte des paragraphes et des cellules du document produit."""
    document = Document(BytesIO(contenu))
    morceaux = [paragraphe.text for paragraphe in document.paragraphs]
    for table in document.tables:
        for ligne in table.rows:
            for cellule in ligne.cells:
                morceaux.append(cellule.text)
    return "\n".join(morceaux)


@pytest.mark.django_db
def test_synthese_docx_affiche_le_niveau(formation, specialite_generale):
    """Le DOCX généré mentionne « / NIVEAU A3 » et plus « GRADE »."""
    module, _ = _creer_groupe_avec_seance(formation, specialite_generale, grade="A3", nom_groupe="A3_GROUPE1")

    contenu = SyntheseUPDocxService().exporter(formation.pk, module.pk)

    assert contenu.startswith(b"PK")
    texte = _texte_docx(contenu).upper().replace("É", "E")
    assert "/ NIVEAU A3" in texte
    assert "/ GRADE" not in texte
    assert "GRADE" not in texte


@pytest.mark.django_db
def test_synthese_pdf_affiche_le_niveau(formation, specialite_generale, monkeypatch):
    """Le PDF produit contient « / NIVEAU A3 » dans ses textes, pas « GRADE »."""
    _, groupe = _creer_groupe_avec_seance(formation, specialite_generale, grade="A3", nom_groupe="A3_GROUPE1")

    textes: list[str] = []
    paragraphe_original = pdf_export.Paragraph

    def _espion(texte, *args, **kwargs):
        textes.append(str(texte))
        return paragraphe_original(texte, *args, **kwargs)

    monkeypatch.setattr(pdf_export, "Paragraph", _espion)

    contenu = ExportPlanningPDFService().exporter_groupe(groupe.pk)

    assert contenu.startswith(b"%PDF")
    assert textes, "aucun paragraphe capturé : la génération PDF n'a pas été exercée"
    assert any("/ NIVEAU A3" in texte.upper() for texte in textes)
    assert not any("GRADE" in texte.upper() for texte in textes)


@pytest.mark.django_db
def test_synthese_sans_niveau_n_affiche_pas_le_suffixe(formation, specialite_generale, monkeypatch):
    """Sans niveau connu chez les membres, aucune mention « / NIVEAU » n'est ajoutée."""
    _, groupe = _creer_groupe_avec_seance(formation, specialite_generale, grade="", nom_groupe="GROUPE SANS NIVEAU")

    textes: list[str] = []
    paragraphe_original = pdf_export.Paragraph

    def _espion(texte, *args, **kwargs):
        textes.append(str(texte))
        return paragraphe_original(texte, *args, **kwargs)

    monkeypatch.setattr(pdf_export, "Paragraph", _espion)

    ExportPlanningPDFService().exporter_groupe(groupe.pk)

    assert not any("/ NIVEAU" in texte.upper() for texte in textes)
