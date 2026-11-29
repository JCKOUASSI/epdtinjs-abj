"""Oracle externe de réponses pour le contrat SYGET, sans lancement de processus.

Le contrôleur de confiance crée un plan de requêtes synthétiques et compare une
réponse *par invocation* dans son propre processus. Le sujet reçoit uniquement la
requête, jamais l'objet oracle ni les attentes. Ce module n'exécute aucun sujet,
n'importe aucun projet INJS et ne fournit aucun confinement ni transport.

Une réponse conforme ne prouve ni quel code l'a produite, ni l'exécution d'une
suite unittest, ni une propriété générale. Le jeton et la clé fictive transmis
au sujet ne l'authentifient pas. Un futur transport doit être isolé et supervisé
séparément, borner les flux et le temps, et fournir à l'oracle les sorties et
codes effectivement observés après fermeture de chaque invocation.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import secrets
import uuid
from dataclasses import dataclass
from typing import Any

VERSION_PROTOCOLE = 1
MAX_REPONSE_OCTETS = 64 * 1024
# Limite du parseur INJS examiné ; pas une limite convenue pour la production.
MAX_CORPS_EXAMINE = 256 * 1024
TYPES = (
    "SEANCE_PUBLIEE",
    "SEANCE_MODIFIEE",
    "SEANCE_DEPUBLIEE",
    "SEANCE_ANNULEE",
    "SEANCE_REPROGRAMMEE",
    "SEANCE_CLOTUREE",
)


@dataclass(frozen=True)
class _Cas:
    nom: str
    identifiant: str
    requete: bytes
    # JSON immuable d'une charge attendue ; None signifie refus attendu.
    charge_attendue: bytes | None


def _json_octets(valeur: Any) -> bytes:
    return json.dumps(valeur, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _entetes(corps: bytes, secret: str, cle: str, type_evenement: str) -> dict[str, str]:
    signature = hmac.new(secret.encode("utf-8"), corps, hashlib.sha256).hexdigest()
    return {
        "Content-Type": "application/json; charset=utf-8",
        "X-SYGET-Signature": "sha256=" + signature,
        "X-Idempotency-Key": cle,
        "X-SYGET-Event-Type": type_evenement,
    }


def _plan() -> tuple[_Cas, ...]:
    """Construire un plan privé de cas connus, à données fictives renouvelées."""
    secret = secrets.token_hex(32)
    seance = str(uuid.uuid4())
    # Un UUID tout numérique ne changerait pas sous upper().
    while seance.upper() == seance:
        seance = str(uuid.uuid4())
    version = secrets.randbelow(99) + 1
    trace = secrets.token_hex(16)
    cas: list[_Cas] = []
    identifiants: set[str] = set()

    def ajouter(nom: str, corps: bytes, entetes: dict, charge: dict | None, *, cle_secrete: str = secret) -> None:
        identifiant = secrets.token_hex(16)
        while identifiant in identifiants:
            identifiant = secrets.token_hex(16)
        identifiants.add(identifiant)
        requete = {
            "version": VERSION_PROTOCOLE,
            "id": identifiant,
            "corps_base64": base64.b64encode(corps).decode("ascii"),
            "entetes": entetes,
            "secret_fictif": cle_secrete,
        }
        cas.append(
            _Cas(nom, identifiant, _json_octets(requete) + b"\n", _json_octets(charge) if charge is not None else None)
        )

    def enveloppe(type_evenement: str) -> dict:
        cle = f"syget:{seance}:v{version}:{type_evenement}"
        return {
            "source": "SYGET-INJS",
            "seance_uuid": seance,
            "version": version,
            "event_type": type_evenement,
            "idempotency_key": cle,
            "donnees_fictives": {"defi": trace, "liste": [0, False, None, "Éléphant"]},
        }

    def ajouter_signe(nom: str, charge: dict, *, accepte: bool = False) -> None:
        corps = _json_octets(charge)
        ajouter(
            nom,
            corps,
            _entetes(corps, secret, charge["idempotency_key"], charge["event_type"]),
            charge if accepte else None,
        )

    for type_evenement in TYPES:
        ajouter_signe("accepte_" + type_evenement, enveloppe(type_evenement), accepte=True)

    base = enveloppe("SEANCE_PUBLIEE")
    corps = _json_octets(base)
    entetes = _entetes(corps, secret, base["idempotency_key"], base["event_type"])
    ajouter("entetes_minuscules", corps, {k.lower(): v for k, v in entetes.items()}, base)
    ajouter("signature_absente", corps, {k: v for k, v in entetes.items() if k != "X-SYGET-Signature"}, None)
    ajouter("corps_modifie", corps + b" ", entetes, None)
    mauvaise_signature = dict(entetes)
    mauvaise_signature["X-SYGET-Signature"] = "sha256=" + "0" * 64
    # Éviter la très improbable égalité avec une signature correcte.
    if mauvaise_signature["X-SYGET-Signature"] == entetes["X-SYGET-Signature"]:
        mauvaise_signature["X-SYGET-Signature"] = "sha256=" + "1" * 64
    ajouter("signature_invalide", corps, mauvaise_signature, None)
    ajouter("entete_duplique", corps, {**entetes, "x-syget-signature": entetes["X-SYGET-Signature"]}, None)
    ajouter("entete_type_incorrect", corps, {**entetes, "X-SYGET-Event-Type": "SEANCE_MODIFIEE"}, None)
    ajouter("entete_cle_incorrecte", corps, {**entetes, "X-Idempotency-Key": "autre"}, None)
    ajouter("entete_non_texte", corps, {**entetes, "X-SYGET-Event-Type": 1}, None)
    ajouter("secret_vide", corps, entetes, None, cle_secrete="")

    for nom, modifications in (
        ("source_inconnue", {"source": "AUTRE"}),
        (
            "uuid_non_canonique",
            {
                "seance_uuid": seance.upper(),
                "idempotency_key": f"syget:{seance.upper()}:v{version}:SEANCE_PUBLIEE",
            },
        ),
        ("version_booleenne", {"version": True, "idempotency_key": f"syget:{seance}:vTrue:SEANCE_PUBLIEE"}),
        ("version_nulle", {"version": 0, "idempotency_key": f"syget:{seance}:v0:SEANCE_PUBLIEE"}),
        ("type_inconnu", {"event_type": "AUTRE", "idempotency_key": f"syget:{seance}:v{version}:AUTRE"}),
        ("cle_corps_incorrecte", {"idempotency_key": "autre"}),
    ):
        ajouter_signe(nom, {**base, **modifications})

    def ajouter_corps_invalide(nom: str, valeur: bytes) -> None:
        ajouter(nom, valeur, _entetes(valeur, secret, base["idempotency_key"], base["event_type"]), None)

    ajouter_corps_invalide("objet_json_duplique", b'{"source":"AUTRE",' + corps[1:])
    ajouter_corps_invalide("objet_json_imbrique_duplique", corps[:-1] + b',"objet":{"a":1,"a":1}}')
    ajouter_corps_invalide("json_nan", corps[:-1] + b',"valeur":NaN}')
    ajouter_corps_invalide("json_infini", corps[:-1] + b',"valeur":1e999}')
    ajouter_corps_invalide("json_non_objet", b"[]")
    ajouter_corps_invalide("utf8_invalide", b"\xff")
    ajouter_corps_invalide("json_incomplet", b"{")
    ajouter_corps_invalide("json_trop_profond", corps[:-1] + b',"valeur":' + b"[" * 65 + b"0" + b"]" * 65 + b"}")
    volumineux = {**base, "remplissage_fictif": "X" * MAX_CORPS_EXAMINE}
    ajouter_corps_invalide("corps_trop_volumineux", _json_octets(volumineux))
    return tuple(cas)


def _objet_sans_doublons(paires: list[tuple[str, Any]]) -> dict:
    objet: dict[str, Any] = {}
    for cle, valeur in paires:
        if cle in objet:
            raise ValueError("clé JSON dupliquée")
        objet[cle] = valeur
    return objet


def _constante_interdite(_valeur: str) -> None:
    raise ValueError("constante JSON interdite")


def _flottant_fini(texte: str) -> float:
    valeur = float(texte)
    if not math.isfinite(valeur):
        raise ValueError("nombre non fini")
    return valeur


def _valeurs_identiques(gauche: Any, droite: Any) -> bool:
    """Comparaison structurelle sans confondre booléen, entier ou flottant."""
    pile = [(gauche, droite)]
    while pile:
        a, b = pile.pop()
        if type(a) is not type(b):
            return False
        if isinstance(a, dict):
            if a.keys() != b.keys():
                return False
            pile.extend((a[k], b[k]) for k in a)
        elif isinstance(a, list):
            if len(a) != len(b):
                return False
            pile.extend(zip(a, b))
        elif a != b:
            return False
    return True


class OracleContrat:
    """Machine d'observation stricte ; aucune opération sur le système soumis."""

    def __init__(self) -> None:
        self._cas = _plan()
        self._index = 0
        self._en_attente = False
        self._erreur: str | None = None

    def prochaine_requete(self) -> bytes:
        """Délivrer une requête à la fois ; les attentes restent dans le contrôleur."""
        if self._erreur:
            raise RuntimeError("Oracle arrêté après une réponse non conforme.")
        if self._en_attente:
            raise RuntimeError("Une réponse est déjà attendue.")
        if self._index == len(self._cas):
            raise StopIteration
        self._en_attente = True
        return self._cas[self._index].requete

    def enregistrer(self, *, stdout: bytes, stderr: bytes, code: int) -> bool:
        """Consommer l'unique sortie complète d'une invocation, après sa fin observée.

        C'est au transport de garantir l'origine de ces observations, leur
        collecte bornée et la fermeture effective du flux. Ce module ne peut
        pas vérifier qu'un appelant ne lui transmet pas des données fabriquées.
        """
        if self._erreur:
            raise RuntimeError("Oracle arrêté après une réponse non conforme.")
        if not self._en_attente or self._index == len(self._cas):
            self._erreur = "reponse_sans_requete"
            return False
        cas = self._cas[self._index]
        self._en_attente = False
        if type(code) is not int or code != 0:
            self._erreur = "code_non_nul_ou_inconnu"
            return False
        if type(stderr) is not bytes or stderr:
            self._erreur = "stderr_non_vide_ou_inconnu"
            return False
        if (
            type(stdout) is not bytes
            or len(stdout) > MAX_REPONSE_OCTETS
            or not stdout.endswith(b"\n")
            or stdout.count(b"\n") != 1
        ):
            self._erreur = "trame_invalide"
            return False
        try:
            reponse = json.loads(
                stdout.decode("utf-8"),
                object_pairs_hook=_objet_sans_doublons,
                parse_constant=_constante_interdite,
                parse_float=_flottant_fini,
            )
        except (UnicodeError, ValueError, RecursionError):
            self._erreur = "json_invalide"
            return False
        champs = {"version", "id", "issue"} | ({"valeur"} if cas.charge_attendue is not None else set())
        if (
            type(reponse) is not dict
            or set(reponse) != champs
            or type(reponse.get("version")) is not int
            or reponse["version"] != VERSION_PROTOCOLE
            or type(reponse.get("id")) is not str
            or reponse["id"] != cas.identifiant
            or type(reponse.get("issue")) is not str
        ):
            self._erreur = "schema_ou_correlation"
            return False
        issue_attendue = "accepte" if cas.charge_attendue is not None else "rejete"
        if reponse["issue"] != issue_attendue:
            self._erreur = "issue_inattendue"
            return False
        if cas.charge_attendue is not None and not _valeurs_identiques(
            reponse["valeur"], json.loads(cas.charge_attendue)
        ):
            self._erreur = "valeur_inattendue"
            return False
        self._index += 1
        return True

    def rapport(self) -> dict[str, Any]:
        """Rapport du contrôleur, jamais une attestation du code ou du confinement."""
        etat = (
            "non_conforme"
            if self._erreur
            else "observations_conformes" if self._index == len(self._cas) and not self._en_attente else "incomplet"
        )
        return {
            "etat": etat,
            "cas_conformes": self._index,
            "cas_prevus": len(self._cas),
            "raison": self._erreur,
            "preuve_execution_suite_projet": False,
            "authentification_du_sujet": False,
            "confinement_et_nettoyage_etablis": False,
        }
