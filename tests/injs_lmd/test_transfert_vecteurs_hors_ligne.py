"""Transfert de fixtures fictives vers un faux clone uniquement, sans INJS réel."""

from __future__ import annotations

import socket
import subprocess
from pathlib import Path

import pytest

from scripts import transferer_vecteurs_cycle_hors_ligne as transfert

DOSSIER = Path(__file__).resolve().parents[2] / "docs/syget_injs_lmd/vecteurs_synthetiques"


@pytest.fixture
def clone_fictif(tmp_path):
    racine = tmp_path / "faux-injs"
    (racine / ".git").mkdir(parents=True)
    cible = racine / "backend/edts/tests/fixtures/syget"
    cible.mkdir(parents=True)
    for nom in transfert.INITIALES:
        (cible / nom).write_bytes((DOSSIER / nom).read_bytes())
    (racine / "backend/db.sqlite3").write_bytes(b"BASE-APERCU-FICTIVE-NE-PAS-TOUCHER")
    return racine, cible


def _assert_pas_de_cycle(cible):
    assert all(not (cible / nom).exists() and not (cible / nom).is_symlink() for nom in transfert.CYCLE)


def test_paquet_incorpore_correspond_aux_vecteurs_syget():
    assert transfert.charger_paquet() == {nom: (DOSSIER / nom).read_bytes() for nom in transfert.CYCLE}


def test_paquet_dans_la_consigne_correspond_au_script():
    document = DOSSIER.parent / "CONSIGNE_TRANSFERT_HORS_LIGNE.md"
    texte = document.read_text(encoding="utf-8")
    paquet = texte.split("\nPAQUET :\n", 1)[1].split("\n\nVérifie que les cinq noms", 1)[0]
    assert "".join(paquet.split()) == transfert.PAQUET_BASE64
    assert transfert.SHA_PAQUET in texte
    assert all(f"{empreinte}  {nom}" in texte for nom, empreinte in {**transfert.INITIALES, **transfert.CYCLE}.items())


def test_copie_exacte_sans_reseau_ni_modification_base(clone_fictif, monkeypatch):
    racine, cible = clone_fictif
    initiaux = {nom: (cible / nom).read_bytes() for nom in transfert.INITIALES}

    def interdit(*_args, **_kwargs):
        raise AssertionError("Le transfert ne doit exécuter ni réseau ni sous-processus.")

    monkeypatch.setattr(socket, "socket", interdit)
    monkeypatch.setattr(subprocess, "Popen", interdit)
    assert transfert.copier_fixtures(racine) == list(transfert.CYCLE)
    for nom in transfert.CYCLE:
        assert (cible / nom).read_bytes() == (DOSSIER / nom).read_bytes()
    assert {nom: (cible / nom).read_bytes() for nom in transfert.INITIALES} == initiaux
    assert (racine / "backend/db.sqlite3").read_bytes() == b"BASE-APERCU-FICTIVE-NE-PAS-TOUCHER"


def test_refuse_deuxieme_copie_sans_ecraser(clone_fictif):
    racine, cible = clone_fictif
    transfert.copier_fixtures(racine)
    avant = {nom: (cible / nom).read_bytes() for nom in transfert.CYCLE}
    with pytest.raises(transfert.ErreurTransfert, match="déjà présente"):
        transfert.copier_fixtures(racine)
    assert {nom: (cible / nom).read_bytes() for nom in transfert.CYCLE} == avant


def test_refuse_fixture_cible_existante_sans_creer_les_autres(clone_fictif):
    racine, cible = clone_fictif
    existante = cible / "annulation.json"
    existante.write_bytes(b"NE-PAS-ECRASER")
    with pytest.raises(transfert.ErreurTransfert, match="déjà présente"):
        transfert.copier_fixtures(racine)
    assert existante.read_bytes() == b"NE-PAS-ECRASER"
    assert all(not (cible / nom).exists() for nom in transfert.CYCLE if nom != existante.name)


def test_refuse_fixture_cible_lien_meme_sil_est_casse(clone_fictif):
    racine, cible = clone_fictif
    lien = cible / "annulation.json"
    lien.symlink_to(racine / "inexistant")
    with pytest.raises(transfert.ErreurTransfert, match="déjà présente"):
        transfert.copier_fixtures(racine)
    assert lien.is_symlink()
    assert all(not (cible / nom).exists() for nom in transfert.CYCLE if nom != lien.name)


def test_refuse_fixture_initiale_modifiee(clone_fictif):
    racine, cible = clone_fictif
    (cible / "cloture.json").write_bytes(b"MODIFIE")
    with pytest.raises(transfert.ErreurTransfert, match="Empreinte de fixture initiale"):
        transfert.copier_fixtures(racine)
    _assert_pas_de_cycle(cible)


def test_refuse_fixture_initiale_liee(clone_fictif):
    racine, cible = clone_fictif
    initiale = cible / "publication.json"
    initiale.unlink()
    initiale.symlink_to(DOSSIER / "publication.json")
    with pytest.raises(transfert.ErreurTransfert, match="Fixture initiale absente ou lien"):
        transfert.copier_fixtures(racine)
    _assert_pas_de_cycle(cible)


def test_refuse_parents_rediriges_hors_du_depot(tmp_path):
    racine = tmp_path / "faux-injs"
    (racine / ".git").mkdir(parents=True)
    parent = racine / "backend/edts/tests"
    parent.mkdir(parents=True)
    externe = tmp_path / "hors-depot"
    cible_externe = externe / "syget"
    cible_externe.mkdir(parents=True)
    for nom in transfert.INITIALES:
        (cible_externe / nom).write_bytes((DOSSIER / nom).read_bytes())
    (parent / "fixtures").symlink_to(externe, target_is_directory=True)
    with pytest.raises(transfert.ErreurTransfert, match="sortent du dépôt"):
        transfert.copier_fixtures(racine)
    _assert_pas_de_cycle(cible_externe)


def test_refuse_paquet_altere_avant_ecriture(clone_fictif, monkeypatch):
    racine, cible = clone_fictif
    monkeypatch.setattr(transfert, "PAQUET_BASE64", transfert.PAQUET_BASE64[:-4] + "AAAA")
    with pytest.raises(transfert.ErreurTransfert, match="Empreinte du paquet"):
        transfert.copier_fixtures(racine)
    _assert_pas_de_cycle(cible)


def test_refuse_racine_sans_git(tmp_path):
    with pytest.raises(transfert.ErreurTransfert, match="clone Git existant"):
        transfert.copier_fixtures(tmp_path)
