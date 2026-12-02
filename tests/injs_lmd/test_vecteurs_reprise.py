"""Vecteurs de reprise : signature, déterminisme et couverture des réponses attendues.

Un récepteur ne peut être développé chez INJS que si les charges utiles et leurs signatures sont
figées. Ces tests garantissent que le fichier exporté n'est pas un exemple approximatif.
"""

from __future__ import annotations

import json

import pytest

from apps.injs_lmd.services.vecteurs_reprise import (
    SECRET_FICTIF_VECTEURS,
    construire_vecteurs,
    corps_signe,
    signer,
    verifier_signature,
)


def test_les_vecteurs_sont_deterministes():
    assert json.dumps(construire_vecteurs(), sort_keys=True) == json.dumps(construire_vecteurs(), sort_keys=True)


def test_chaque_vecteur_porte_les_elements_necessaires():
    vecteurs = construire_vecteurs()

    assert {vecteur["nom"] for vecteur in vecteurs} == {
        "remise_nominale",
        "rejeu_apres_acquittement_perdu",
        "acquittement_generation_perimee",
        "quarantaine_conservee",
        "nouvelle_version_de_seance",
    }
    for vecteur in vecteurs:
        assert vecteur["requete"]["methode"] in {"GET", "POST"}
        assert vecteur["reponse_attendue"]["statut"] in {200, 204, 409}
        assert vecteur["non_garanti"]


def test_les_signatures_correspondent_au_corps_exporte():
    for vecteur in construire_vecteurs():
        corps = vecteur.get("corps")
        if corps is None:
            continue
        assert verifier_signature(corps, vecteur["signature_attendue"])
        assert vecteur["signature_attendue"].startswith("sha256=")


def test_une_modification_du_corps_invalide_la_signature():
    vecteur = construire_vecteurs()[0]
    corps_altere = dict(vecteur["corps"], salle="Autre salle")

    assert not verifier_signature(corps_altere, vecteur["signature_attendue"])


def test_un_secret_different_produit_une_autre_signature():
    corps = construire_vecteurs()[0]["corps"]

    assert signer(corps, "autre-secret") != signer(corps, SECRET_FICTIF_VECTEURS)
    assert not verifier_signature(corps, signer(corps, "autre-secret"))


def test_la_serialisation_signe_est_celle_du_transport():
    corps = construire_vecteurs()[0]["corps"]

    assert json.loads(corps_signe(corps).decode("utf-8")) == corps


@pytest.mark.django_db
def test_la_commande_exporte_un_json_valide(tmp_path):
    from django.core.management import call_command

    sortie = tmp_path / "vecteurs-reprise.json"

    call_command("exporter_vecteurs_reprise", "--sortie", str(sortie))

    document = json.loads(sortie.read_text(encoding="utf-8"))
    assert document["secret_fictif"] == SECRET_FICTIF_VECTEURS
    assert len(document["vecteurs"]) == 5
    assert "sort_keys=True" in document["regle_signature"]
