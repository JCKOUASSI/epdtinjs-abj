"""Contre-exemples et essais de l'oracle ; le seul sujet lancé est fictif et fixe."""

from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from scripts.oracle_externe_contrat_syget import MAX_REPONSE_OCTETS, OracleContrat
from tests.injs_lmd.support_oracle_fictif import repondre

SUJET_FICTIF = Path(__file__).with_name("support_oracle_fictif.py").resolve()


def _premiere_reponse(requete):
    objet = json.loads(requete)
    charge = json.loads(base64.b64decode(objet["corps_base64"], validate=True))
    return {"version": 1, "id": objet["id"], "issue": "accepte", "valeur": charge}


def _trame(objet):
    return json.dumps(objet, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def _lancer_doublure(requete, dossier, mode="normal"):
    # Le code exact de cette doublure est versionné dans le dépôt ; ce n'est pas
    # un lanceur général ni une isolation OS pour des sujets non fiables.
    return subprocess.run(
        [sys.executable, "-I", "-B", "-S", str(SUJET_FICTIF), mode],
        input=requete,
        capture_output=True,
        cwd=dossier,
        env={"PATH": os.defpath, "LC_ALL": "C"},
        timeout=5,
        check=False,
    )


def test_plan_complet_sur_doublure_fictive_dans_un_autre_processus(tmp_path):
    oracle = OracleContrat()
    for _ in range(30):
        requete = oracle.prochaine_requete()
        processus = _lancer_doublure(requete, tmp_path)
        assert oracle.enregistrer(stdout=processus.stdout, stderr=processus.stderr, code=processus.returncode)
    with pytest.raises(StopIteration):
        oracle.prochaine_requete()
    rapport = oracle.rapport()
    assert rapport == {
        "etat": "observations_conformes",
        "cas_conformes": 30,
        "cas_prevus": 30,
        "raison": None,
        "preuve_execution_suite_projet": False,
        "authentification_du_sujet": False,
        "confinement_et_nettoyage_etablis": False,
    }


def test_faux_bilan_meme_avec_code_zero_est_refuse(tmp_path):
    oracle = OracleContrat()
    requete = oracle.prochaine_requete()
    processus = _lancer_doublure(requete, tmp_path, mode="faux-bilan")
    assert processus.returncode == 0
    assert not oracle.enregistrer(stdout=processus.stdout, stderr=processus.stderr, code=processus.returncode)
    assert oracle.rapport()["etat"] == "non_conforme"
    assert oracle.rapport()["cas_conformes"] == 0
    with pytest.raises(RuntimeError):
        oracle.prochaine_requete()


def test_plan_incomplet_ou_reponse_sans_requete_ne_peut_pas_reussir():
    oracle = OracleContrat()
    assert oracle.rapport()["etat"] == "incomplet"
    requete = oracle.prochaine_requete()
    assert oracle.rapport()["etat"] == "incomplet"
    with pytest.raises(RuntimeError, match="déjà attendue"):
        oracle.prochaine_requete()
    assert oracle.enregistrer(stdout=_trame(_premiere_reponse(requete)), stderr=b"", code=0)
    assert oracle.rapport()["etat"] == "incomplet"
    assert not oracle.enregistrer(stdout=b"{}\n", stderr=b"", code=0)
    assert oracle.rapport()["raison"] == "reponse_sans_requete"


@pytest.mark.parametrize(
    "mutation",
    [
        "mauvais_id",
        "version_booleenne",
        "valeur_booleenne",
        "issue_incorrecte",
        "champ_supplementaire",
        "cle_dupliquee",
        "cle_imbriquee_dupliquee",
        "nombre_nan",
        "nombre_infini",
        "utf8_invalide",
        "sans_saut_de_ligne",
        "deux_trames",
        "sortie_excessive",
    ],
)
def test_reponses_falsifiees_ou_ambigues_refusees(mutation):
    oracle = OracleContrat()
    requete = oracle.prochaine_requete()
    reponse = _premiere_reponse(requete)
    if mutation == "mauvais_id":
        reponse["id"] += "0"
    elif mutation == "version_booleenne":
        reponse["version"] = True
    elif mutation == "valeur_booleenne":
        # False == 0 en Python, mais ce ne sont pas les mêmes types JSON.
        reponse["valeur"]["donnees_fictives"]["liste"][0] = False
    elif mutation == "issue_incorrecte":
        reponse["issue"] = "rejete"
    elif mutation == "champ_supplementaire":
        reponse["succes"] = True
    sortie = _trame(reponse)
    if mutation == "cle_dupliquee":
        sortie = sortie[:-2] + b',"version":1}\n'
    elif mutation == "cle_imbriquee_dupliquee":
        sortie = sortie.replace(b'"donnees_fictives":{', b'"donnees_fictives":{"defi":"faux",')
    elif mutation == "nombre_nan":
        sortie = sortie.replace(b'"version":1,', b'"version":NaN,', 1)
    elif mutation == "nombre_infini":
        sortie = sortie.replace(b'"version":1,', b'"version":1e999,', 1)
    elif mutation == "utf8_invalide":
        sortie = b"\xff\n"
    elif mutation == "sans_saut_de_ligne":
        sortie = sortie[:-1]
    elif mutation == "deux_trames":
        sortie += sortie
    elif mutation == "sortie_excessive":
        sortie = b"X" * MAX_REPONSE_OCTETS + b"\n"
    assert not oracle.enregistrer(stdout=sortie, stderr=b"", code=0)
    assert oracle.rapport()["etat"] == "non_conforme"
    assert oracle.rapport()["cas_conformes"] == 0


@pytest.mark.parametrize(
    "stdout,stderr,code,raison",
    [
        (b"{}\n", b"", 1, "code_non_nul_ou_inconnu"),
        (b"{}\n", b"", True, "code_non_nul_ou_inconnu"),
        (b"{}\n", b"erreur", 0, "stderr_non_vide_ou_inconnu"),
        (b"{}\n", None, 0, "stderr_non_vide_ou_inconnu"),
        (None, b"", 0, "trame_invalide"),
    ],
)
def test_probleme_de_processus_ou_de_flux_ne_valide_pas_le_cas(stdout, stderr, code, raison):
    oracle = OracleContrat()
    oracle.prochaine_requete()
    assert not oracle.enregistrer(stdout=stdout, stderr=stderr, code=code)
    assert oracle.rapport()["raison"] == raison


def test_toujours_rejeter_ou_toujours_accepter_ne_valide_pas_le_plan():
    oracle = OracleContrat()
    premiere = json.loads(oracle.prochaine_requete())
    assert not oracle.enregistrer(
        stdout=_trame({"version": 1, "id": premiere["id"], "issue": "rejete"}), stderr=b"", code=0
    )
    oracle = OracleContrat()
    # Sept premiers cas acceptés, le huitième doit être rejeté.
    for _ in range(7):
        requete = oracle.prochaine_requete()
        assert oracle.enregistrer(stdout=repondre(requete), stderr=b"", code=0)
    mauvaise = json.loads(oracle.prochaine_requete())
    assert not oracle.enregistrer(
        stdout=_trame({"version": 1, "id": mauvaise["id"], "issue": "accepte", "valeur": {}}), stderr=b"", code=0
    )
    assert oracle.rapport()["cas_conformes"] == 7


def test_les_requetes_changent_entre_deux_plans_sans_exposer_les_attentes():
    premiere = json.loads(OracleContrat().prochaine_requete())
    seconde = json.loads(OracleContrat().prochaine_requete())
    assert set(premiere) == {"version", "id", "corps_base64", "entetes", "secret_fictif"}
    assert premiere["id"] != seconde["id"]
    assert premiere["secret_fictif"] != seconde["secret_fictif"]
    assert premiere["corps_base64"] != seconde["corps_base64"]
    assert "charge_attendue" not in premiere and "nom" not in premiere


def test_oracle_ne_lance_aucun_processus_ni_reseau(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("opération interdite dans l'oracle")

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(socket, "socket", refuse)
    if hasattr(os, "fork"):
        monkeypatch.setattr(os, "fork", refuse)
    oracle = OracleContrat()
    while oracle.rapport()["etat"] == "incomplet":
        requete = oracle.prochaine_requete()
        assert oracle.enregistrer(stdout=repondre(requete), stderr=b"", code=0)
    assert oracle.rapport()["etat"] == "observations_conformes"
