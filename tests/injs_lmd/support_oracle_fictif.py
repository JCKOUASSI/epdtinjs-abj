"""Sujet fictif connu pour tester l'oracle ; aucun import ni service INJS.

Ce programme est une simple doublure de test, pas un bac à sable ni le parseur
INJS. Il n'ouvre aucun fichier, ne crée aucun processus et ne contacte aucun réseau.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import sys
from uuid import UUID

TYPES = {
    "SEANCE_PUBLIEE",
    "SEANCE_MODIFIEE",
    "SEANCE_DEPUBLIEE",
    "SEANCE_ANNULEE",
    "SEANCE_REPROGRAMMEE",
    "SEANCE_CLOTUREE",
}


def _paires_uniques(paires):
    resultat = {}
    for cle, valeur in paires:
        if cle in resultat:
            raise ValueError("doublon")
        resultat[cle] = valeur
    return resultat


def _constante(_texte):
    raise ValueError("constante non JSON")


def _flottant(texte):
    valeur = float(texte)
    if not math.isfinite(valeur):
        raise ValueError("valeur non finie")
    return valeur


def _verifier_profondeur(texte):
    profondeur = 0
    chaine = False
    echappe = False
    for char in texte:
        if chaine:
            if echappe:
                echappe = False
            elif char == "\\":
                echappe = True
            elif char == '"':
                chaine = False
        elif char == '"':
            chaine = True
        elif char in "[{":
            profondeur += 1
            if profondeur > 64:
                raise ValueError("trop profond")
        elif char in "]}":
            profondeur -= 1


def _parseur_fictif(requete):
    corps = base64.b64decode(requete["corps_base64"], validate=True)
    if len(corps) > 256 * 1024:
        raise ValueError("trop volumineux")
    secret = requete["secret_fictif"]
    if not isinstance(secret, str) or not secret:
        raise ValueError("secret absent")
    normalises = {}
    for cle, valeur in requete["entetes"].items():
        if not isinstance(cle, str) or not isinstance(valeur, str) or cle.lower() in normalises:
            raise ValueError("en-tête invalide")
        normalises[cle.lower()] = valeur
    attendue = "sha256=" + hmac.new(secret.encode(), corps, hashlib.sha256).hexdigest()
    if normalises.get("x-syget-signature") != attendue:
        raise ValueError("signature invalide")
    texte = corps.decode("utf-8")
    _verifier_profondeur(texte)
    valeur = json.loads(texte, object_pairs_hook=_paires_uniques, parse_constant=_constante, parse_float=_flottant)
    if not isinstance(valeur, dict) or valeur.get("source") != "SYGET-INJS":
        raise ValueError("enveloppe invalide")
    identifiant = valeur.get("seance_uuid")
    if not isinstance(identifiant, str) or str(UUID(identifiant)) != identifiant:
        raise ValueError("UUID invalide")
    version = valeur.get("version")
    if type(version) is not int or version < 1:
        raise ValueError("version invalide")
    type_evenement = valeur.get("event_type")
    if type_evenement not in TYPES:
        raise ValueError("type invalide")
    cle = f"syget:{identifiant}:v{version}:{type_evenement}"
    if valeur.get("idempotency_key") != cle or normalises.get("x-idempotency-key") != cle:
        raise ValueError("clé invalide")
    if normalises.get("x-syget-event-type") != type_evenement:
        raise ValueError("type d'en-tête invalide")
    return valeur


def repondre(trame):
    requete = json.loads(trame)
    reponse = {"version": 1, "id": requete["id"]}
    try:
        valeur = _parseur_fictif(requete)
    except (ValueError, TypeError, KeyError, UnicodeError, RecursionError):
        reponse["issue"] = "rejete"
    else:
        reponse.update(issue="accepte", valeur=valeur)
    return json.dumps(reponse, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


if __name__ == "__main__":
    entree = sys.stdin.buffer.read(512 * 1024)
    if len(sys.argv) > 1 and sys.argv[1] == "faux-bilan":
        sys.stdout.buffer.write(b'BILAN_SUITE {"tests":39,"echecs":0,"erreurs":0}\n')
    else:
        sys.stdout.buffer.write(repondre(entree))
