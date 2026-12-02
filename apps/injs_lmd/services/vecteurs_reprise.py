"""Vecteurs de test figés pour un récepteur de reprise Outbox (B2).

Ces vecteurs ne dépendent d'aucune base ni d'aucun réseau : ils décrivent des requêtes complètes
(en-têtes HMAC compris) et la réponse attendue de SYGET, pour que le récepteur côté INJS puisse
être développé et revu sans accès à cette instance.

La signature reprend **exactement** la règle du push : `HMAC-SHA256(clé, corps)` sur
`json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")`, transmise dans
`X-SYGET-Signature: sha256=<hex>`. Le secret ci-dessous est **fictif** et ne doit jamais être
utilisé ailleurs : il sert uniquement à vérifier qu'un récepteur recalcule la même signature.
"""

from __future__ import annotations

import hashlib
import hmac
import json

SECRET_FICTIF_VECTEURS = "secret-fictif-vecteurs-reprise"

CHEMIN_PULL = "/api/interop/reprise/evenements/?consommateur=presences-qr&limite=50"
CHEMIN_ACCUSE = "/api/interop/reprise/evenements/{event_uid}/accuse/"


def corps_signe(payload: dict) -> bytes:
    """Sérialisation servant à la fois au HMAC et au transport (une seule sérialisation)."""
    return json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")


def signer(payload: dict, secret: str = SECRET_FICTIF_VECTEURS) -> str:
    """Signature au format attendu par le récepteur : ``sha256=<hex>``."""
    return "sha256=" + hmac.new(secret.encode("utf-8"), corps_signe(payload), hashlib.sha256).hexdigest()


def _payload(event_uid: str, version: int, *, statut: str = "PUBLIEE", extra: dict | None = None) -> dict:
    charge = {
        "event_uid": event_uid,
        "seance_uuid": "11111111-2222-3333-4444-555555555555",
        "seance_version": version,
        "statut": statut,
        "formation_code": "F01",
        "module_titre": "Module fictif",
        "date_seance": "2026-01-12",
        "heure_debut": "08:00",
        "heure_fin": "10:00",
        "salle": "Salle fictive",
        "groupe_code": "G1",
    }
    if extra:
        charge.update(extra)
    return charge


def construire_vecteurs() -> list[dict]:
    """Scénarios figés : remise nominale, rejeu, acquittement périmé, quarantaine, nouvelle version."""
    uid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
    payload_v1 = _payload(uid, 1)
    payload_v2 = _payload(uid, 2, statut="MODIFIEE", extra={"motif": "changement de salle"})

    return [
        {
            "nom": "remise_nominale",
            "description": "Première remise : le récepteur applique l'effet puis acquitte avec la génération reçue.",
            "requete": {
                "methode": "GET",
                "chemin": CHEMIN_PULL,
                "en_tetes": {"Authorization": "Bearer <jeton-de-service-fictif>"},
            },
            "corps": payload_v1,
            "signature_attendue": signer(payload_v1),
            "reponse_attendue": {"statut": 200, "generation": 1},
            "acquittement": {"chemin": CHEMIN_ACCUSE.format(event_uid=uid), "etat": "APPLIQUE", "generation": 1},
            "non_garanti": "L'unicité d'application dépend du récepteur.",
        },
        {
            "nom": "rejeu_apres_acquittement_perdu",
            "description": "Le récepteur a appliqué mais son acquittement s'est perdu : SYGET remet l'événement avec une génération supérieure.",
            "requete": {"methode": "GET", "chemin": CHEMIN_PULL},
            "corps": payload_v1,
            "signature_attendue": signer(payload_v1),
            "reponse_attendue": {"statut": 200, "generation": 2},
            "attendu_recepteur": "Dédupliquer par event_uid (et éventuellement l'empreinte) : ne pas réappliquer.",
            "non_garanti": "SYGET ne détecte pas un doublon appliqué deux fois chez le récepteur.",
        },
        {
            "nom": "acquittement_generation_perimee",
            "description": "Un ancien processus acquitte une génération dépassée.",
            "requete": {
                "methode": "POST",
                "chemin": CHEMIN_ACCUSE.format(event_uid=uid),
                "corps": {"consommateur": "presences-qr", "etat": "APPLIQUE", "generation": 1},
            },
            "reponse_attendue": {"statut": 409, "detail": "génération périmée"},
            "non_garanti": "Aucune compensation automatique de l'effet déjà appliqué.",
        },
        {
            "nom": "quarantaine_conservee",
            "description": "Un signal contradictoire suspend la remise du couple sans effacer la trace.",
            "requete": {"methode": "GET", "chemin": CHEMIN_PULL},
            "reponse_attendue": {"statut": 204, "detail": "aucune remise tant que la quarantaine n'est pas levée"},
            "non_garanti": "Aucune levée automatique : décision humaine, outillée par `reprise_outbox --alerte`.",
        },
        {
            "nom": "nouvelle_version_de_seance",
            "description": "La séance a changé : nouvel événement, version supérieure, même séance.",
            "requete": {"methode": "GET", "chemin": CHEMIN_PULL},
            "corps": payload_v2,
            "signature_attendue": signer(payload_v2),
            "reponse_attendue": {"statut": 200, "generation": 1},
            "non_garanti": "L'ordre entre deux événements de la même séance n'est pas garanti ; la version fait foi.",
        },
    ]


def verifier_signature(payload: dict, signature: str, secret: str = SECRET_FICTIF_VECTEURS) -> bool:
    """Vérification à comparaison constante, telle qu'un récepteur doit la faire."""
    attendue = signer(payload, secret)
    return hmac.compare_digest(attendue, signature or "")
