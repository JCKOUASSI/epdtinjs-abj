#!/usr/bin/env python3
"""Copie cinq fixtures SYGET fictives dans un clone INJS, sans réseau.

Revoir ce script avant usage. Il ne crée que des fichiers de test absents et
ne touche ni à la base ni aux médias ; ce n'est pas une isolation système.
Le paquet est une donnée UTF-8 comprimée, jamais du code exécutable.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import sys
import zlib
from pathlib import Path

INITIALES = {
    "publication.json": "1d43556fa0890221c93b014bf33947e96708a84874a7968885e796468da81773",
    "modification.json": "3635c346ff36dcd165e83b751f4a6db1697a96b18b43d1aca3649013aa1e7539",
    "cloture.json": "a7654eef1ec3088e94b7d7c9be4991d18b77ef2aea3b784799736cf5ae6dc89d",
    "manifeste.json": "b530de482f5748fa5a2e955896fa2fa416b8bf9a23cedcdca26a1ca36411a748",
}
CYCLE = {
    "depublication.json": "8915cfd2d2ac49106d552e4bb51791a8ae1b324b97a299f062da358e0e90bc2e",
    "republication.json": "5759d3df6186faadb2f8c7109219f6714cfd7ac08cc6794f9d04b0dd29c5a162",
    "annulation.json": "58554aacb337a41256188d237545e6c3b6c0f011f0d3932d3e265f301a99d585",
    "reprogrammation.json": "a1b9400d40c8c9248979b009f91ac915cb6f5f287348d732548fefa5b358ad50",
    "manifeste_cycle.json": "bbc4d00abca4f21223745b1320c37779f32ea33367256efc7245ca353797b1f3",
}
CLE_PUBLIQUE = "CLE_PUBLIQUE_FICTIVE_A_NE_JAMAIS_UTILISER"
SHA_PAQUET = "c5e3b22fa513e030d19b4ebf3df5f7f358305acf976d64b4b4c7c3e52025d6f6"
PAQUET_BASE64 = (
    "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"
    "vUt0klV/9SeIs7+j"
)


class ErreurTransfert(Exception):
    """Une vérification préalable ou une écriture exclusive a échoué."""


def _sha256(donnees: bytes) -> str:
    return hashlib.sha256(donnees).hexdigest()


def charger_paquet() -> dict[str, bytes]:
    """Décode uniquement des données et vérifie empreintes et signatures fictives."""
    try:
        compresse = base64.b64decode(PAQUET_BASE64, validate=True)
        if _sha256(compresse) != SHA_PAQUET:
            raise ErreurTransfert("Empreinte du paquet incorrecte.")
        fichiers = json.loads(zlib.decompress(compresse).decode("utf-8"))
        if not isinstance(fichiers, dict) or set(fichiers) != set(CYCLE):
            raise ErreurTransfert("Liste des fichiers inattendue.")
        fichiers = {nom: contenu.encode("utf-8") for nom, contenu in fichiers.items()}
        if any(_sha256(fichiers[nom]) != empreinte for nom, empreinte in CYCLE.items()):
            raise ErreurTransfert("Empreinte d'un vecteur incorrecte.")
        manifeste = json.loads(fichiers["manifeste_cycle.json"])
        if manifeste["secret_test_public"] != CLE_PUBLIQUE:
            raise ErreurTransfert("Clé publique fictive inattendue.")
        evenements = manifeste["evenements"]
        if len(evenements) != 4 or {evt["fichier"] for evt in evenements} != set(CYCLE) - {"manifeste_cycle.json"}:
            raise ErreurTransfert("Liste des événements du manifeste inattendue.")
        for evt in evenements:
            corps = fichiers[evt["fichier"]]
            signature = "sha256=" + hmac.new(CLE_PUBLIQUE.encode("utf-8"), corps, hashlib.sha256).hexdigest()
            if _sha256(corps) != evt["sha256"] or not hmac.compare_digest(
                signature, evt["headers"]["X-SYGET-Signature"]
            ):
                raise ErreurTransfert("Signature ou empreinte du manifeste incorrecte.")
        return fichiers
    except (ValueError, TypeError, KeyError, AttributeError, zlib.error) as exc:
        raise ErreurTransfert("Paquet de fixtures illisible ou invalide.") from exc


def copier_fixtures(racine: Path) -> list[str]:
    """Vérifie tout avant de créer les fichiers, sans écraser de chemin existant."""
    try:
        racine = racine.resolve(strict=True)
        if not racine.is_dir() or not (racine / ".git").exists():
            raise ErreurTransfert("La racine indiquée n'est pas un clone Git existant.")
        cible = racine / "backend/edts/tests/fixtures/syget"
        if cible.is_symlink() or not cible.is_dir():
            raise ErreurTransfert("Dossier de fixtures absent ou lien symbolique.")
        try:
            cible.resolve(strict=True).relative_to(racine)
        except ValueError as exc:
            raise ErreurTransfert("Les parents résolus sortent du dépôt.") from exc
        for nom, empreinte in INITIALES.items():
            fichier = cible / nom
            if fichier.is_symlink() or not fichier.is_file():
                raise ErreurTransfert(f"Fixture initiale absente ou lien : {nom}.")
            if _sha256(fichier.read_bytes()) != empreinte:
                raise ErreurTransfert(f"Empreinte de fixture initiale différente : {nom}.")
        fichiers = charger_paquet()
        for nom in CYCLE:
            fichier = cible / nom
            if fichier.is_symlink() or fichier.exists():
                raise ErreurTransfert(f"Fixture cible déjà présente : {nom}.")
    except OSError as exc:
        raise ErreurTransfert("Impossible de vérifier les chemins ou fixtures initiales.") from exc

    crees = []
    try:
        for nom in CYCLE:
            # 'xb' refuse atomiquement tout fichier ou lien apparu après le contrôle.
            with (cible / nom).open("xb") as fichier:
                crees.append(nom)
                fichier.write(fichiers[nom])
    except OSError as exc:
        raise ErreurTransfert(f"Écriture interrompue ; fichiers déjà créés : {', '.join(crees) or 'aucun'}.") from exc
    return crees


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("racine", type=Path, help="racine du clone INJS déjà existant")
    args = parser.parse_args()
    try:
        fichiers = copier_fixtures(args.racine)
    except ErreurTransfert as exc:
        print(f"Arrêt sans écrasement : {exc}", file=sys.stderr)
        return 2
    print(f"{len(fichiers)} fixtures synthétiques copiées et vérifiées ; aucun réseau ni test exécuté.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
