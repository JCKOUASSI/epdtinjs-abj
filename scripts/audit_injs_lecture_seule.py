#!/usr/bin/env python3
"""Inventaire INJS-LMD : métadonnées Git/Docker, sans SQL ni mutation.

Les valeurs d'environnement des conteneurs sont analysées en mémoire pour
comparer les déclarations de connexion, mais ne sont jamais affichées. Les
libellés host/base/réseau/montage sont arbitraires et limités à une exécution.
L'inventaire seul ne prouve pas l'isolation d'une instance.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote, urlsplit

POSTGRES_IMAGE = re.compile(r"(?:^|/)(?:postgres(?:ql)?|postgis|timescaledb)(?=[/:@-]|$)", re.IGNORECASE)
HEX_COMMIT = re.compile(r"^[0-9a-fA-F]{40}$")
TAG_COMMIT = re.compile(r":([0-9a-fA-F]{40})$")
ENV_KEYS = {
    "DATABASE_URL",
    "DB_HOST",
    "DB_NAME",
    "DB_PORT",
    "DJANGO_USE_SQLITE",
    "PGDATABASE",
    "PGHOST",
    "PGPORT",
    "POSTGRES_DB",
    "POSTGRES_HOST",
    "POSTGRES_PORT",
    "USE_SQLITE",
}


def execute(arguments):
    """Lit la sortie d'une commande, sans afficher les erreurs ou entrées brutes."""
    try:
        process = subprocess.run(arguments, capture_output=True, text=True, errors="replace", timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return process.stdout if process.returncode == 0 else None


def git_inventory(path):
    """Identifie le clone fourni ; aucune sortie Git brute ni lecture du remote."""
    path = str(Path(path).expanduser())
    prefix = ["git", "--no-optional-locks", "-C", path]
    top = execute(prefix + ["rev-parse", "--show-toplevel"])
    if not top:
        return {"path": path, "available": False}
    # Si le chemin est un sous-dossier, rapporter la racine effectivement trouvée.
    top = top.strip()
    commit = (execute(prefix + ["rev-parse", "--verify", "HEAD"]) or "").strip()
    branch = (execute(prefix + ["symbolic-ref", "--quiet", "--short", "HEAD"]) or "").strip()
    return {
        "path": path,
        "root": top,
        "available": True,
        "branch": branch or "HEAD détaché ou branche illisible",
        "commit": commit if HEX_COMMIT.fullmatch(commit) else "inconnu",
    }


def is_postgres_image(image):
    return bool(POSTGRES_IMAGE.search(image or ""))


def candidate(name, image, project, requested):
    values = (name, image, project)
    text = " ".join(values).lower()
    return (
        name in requested
        or any(
            word in text
            for word in ("injs", "lmd", "syget", "epdtcpfae", "epdtinjs", "qr-badge", "qr_badge", "presences-qr")
        )
        or is_postgres_image(image)
    )


def docker_local_endpoint():
    """Refuse une cible distante ou une surcharge de contexte non vérifiée."""
    if os.environ.get("DOCKER_HOST") or os.environ.get("DOCKER_CONTEXT"):
        return None
    raw = execute(["docker", "context", "inspect", "--format", "{{json .Endpoints.docker.Host}}"])
    try:
        endpoint = json.loads(raw or "null")
    except (TypeError, ValueError):
        return None
    return endpoint if isinstance(endpoint, str) and endpoint.startswith("unix://") else None


def docker_inventory(requested, endpoint):
    """Inspecte les candidats sur le socket vérifié, sans docker exec ni SQL."""
    docker = ["docker", "--host", endpoint]
    template = '{{.ID}}\t{{.Names}}\t{{.Image}}\t{{.State}}\t{{.Label "com.docker.compose.project"}}'
    listing = execute(docker + ["ps", "-a", "--no-trunc", "--format", template])
    if listing is None:
        return None, []
    containers = []
    seen = set()
    errors = []
    for line in listing.splitlines():
        parts = line.split("\t", 4)
        if len(parts) < 4:
            errors.append("une ligne Docker n'a pas pu être interprétée")
            continue
        container_id, name, image, state = parts[:4]
        project = parts[4] if len(parts) == 5 else ""
        seen.add(name)
        if not candidate(name, image, project, requested):
            continue
        raw = execute(docker + ["inspect", "--type", "container", container_id])
        try:
            entry = json.loads(raw or "null")
            details = entry[0] if isinstance(entry, list) and entry and isinstance(entry[0], dict) else None
        except (ValueError, TypeError, IndexError):
            details = None
        if details is None:
            errors.append("un conteneur candidat n'a pas pu être inspecté")
            continue
        # Ne garder que les métadonnées utiles : l'inspection brute peut contenir des secrets.
        containers.append(
            {"name": name, "image": image, "state": state, "project": project, "details": prepare_details(details)}
        )
    if set(requested) - seen:
        errors.append("au moins un conteneur demandé n'a pas été trouvé")
    return containers, errors


def env_values(details):
    """Lit les clés utiles ; DATABASE_URL peut contenir un mot de passe et reste en mémoire."""
    values = {}
    for item in (details.get("Config") or {}).get("Env") or []:
        if not isinstance(item, str) or "=" not in item:
            continue
        key, value = item.split("=", 1)
        if key in ENV_KEYS:
            values[key] = value
    return values


def declarations(env):
    """Déclarations observées, sans prétendre qu'elles sont celles chargées par l'app."""
    result = []
    for name, keys in (
        ("POSTGRES_*", ("POSTGRES_HOST", "POSTGRES_DB", "POSTGRES_PORT")),
        ("DB_*", ("DB_HOST", "DB_NAME", "DB_PORT")),
        ("PG*", ("PGHOST", "PGDATABASE", "PGPORT")),
    ):
        values = tuple(env.get(key, "") for key in keys)
        if any(values):
            result.append((name, *values))
    url = env.get("DATABASE_URL", "")
    if url:
        try:
            parsed = urlsplit(url)
            if parsed.scheme.lower() in {"postgres", "postgresql", "postgresql+psycopg2", "postgresql+psycopg"}:
                result.append(
                    (
                        "DATABASE_URL PostgreSQL",
                        parsed.hostname or "",
                        unquote(parsed.path.lstrip("/")),
                        str(parsed.port or ""),
                    )
                )
            else:
                result.append(("DATABASE_URL autre ou non reconnue", "", "", ""))
        except ValueError:
            result.append(("DATABASE_URL illisible", "", "", ""))
    return result


def prepare_details(details):
    """Élimine les environnements bruts et leurs secrets des métadonnées conservées."""
    config = details.get("Config") or {}
    env = env_values(details)
    networks = (details.get("NetworkSettings") or {}).get("Networks") or {}
    mounts = details.get("Mounts") or []
    return {
        "Image": details.get("Image"),
        "Revision": (config.get("Labels") or {}).get("org.opencontainers.image.revision", ""),
        "SQLite": any(
            env.get(key, "").lower() in {"1", "true", "yes", "on"} for key in ("USE_SQLITE", "DJANGO_USE_SQLITE")
        ),
        "Declarations": declarations(env),
        "Networks": list(networks),
        "Mounts": [
            {"Type": mount.get("Type"), "Name": mount.get("Name"), "Source": mount.get("Source")} for mount in mounts
        ],
    }


class Labels:
    """Attribue des pseudonymes à des valeurs sans les révéler dans le rapport."""

    def __init__(self):
        self.values = {}

    def label(self, category, value):
        if not value:
            return "non déclaré"
        # Un hôte DNS est insensible à la casse. Les noms de bases et les chemins ne le sont pas.
        value = str(value).lower() if category == "hôte" else str(value)
        bucket = self.values.setdefault(category, {})
        if value not in bucket:
            bucket[value] = f"{category}-{len(bucket) + 1}"
        return bucket[value]


def render_containers(containers):
    labels = Labels()
    print("\n=== Conteneurs candidats SYGET, INJS-LMD et PostgreSQL ===")
    if not containers:
        print("Aucun candidat détecté par les noms/images examinés ; résultat non exhaustif.")
        return
    for container in containers:
        details = container["details"]
        # Accepte aussi une inspection brute lors des tests unitaires ; l'inventaire réel la réduit avant stockage.
        if "Declarations" not in details:
            details = prepare_details(details)
        image = container["image"]
        print(f"\nConteneur : {container['name']} | état : {container['state']}")
        print(f"  image déclarée : {image} | projet Compose : {container['project'] or 'non renseigné'}")
        image_id = details.get("Image") or ""
        print(
            f"  identifiant image locale : {image_id if re.fullmatch(r'sha256:[0-9a-f]{64}', image_id) else 'inconnu'}"
        )
        revision = details.get("Revision") or ""
        print(f"  révision OCI déclarée : {revision if HEX_COMMIT.fullmatch(revision) else 'inconnue'}")
        tag = TAG_COMMIT.search(image)
        if tag:
            print(f"  tag ressemblant à un SHA Git : {tag.group(1)} (indice, pas preuve de provenance)")
        if is_postgres_image(image):
            print("  image PostgreSQL détectée ; les variables peuvent concerner son initialisation.")
        if details.get("SQLite"):
            print("  option SQLite déclarée ; configuration réellement chargée non vérifiée.")
        found = details.get("Declarations") or []
        if not found:
            print("  cible de base non déterminée à partir des variables inspectées.")
        for source, host, db, port in found:
            print(
                f"  {source} : hôte={labels.label('hôte', host)}, "
                f"base={labels.label('base', db)}, port={labels.label('port', port)}"
            )
        networks = details.get("Networks") or []
        network_labels = [labels.label("réseau", name) for name in sorted(networks)]
        print(f"  réseaux Docker déclarés : {', '.join(network_labels) if network_labels else 'aucun ou inconnu'}")
        mounts = details.get("Mounts") or []
        mount_labels = []
        for mount in mounts:
            kind = mount.get("Type", "autre")
            source = mount.get("Name") if kind == "volume" else mount.get("Source")
            if source:
                mount_labels.append(labels.label("montage", f"{kind}:{source}"))
        print(f"  montages déclarés : {', '.join(mount_labels) if mount_labels else 'aucun ou inconnu'}")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Inventaire Git/Docker INJS-LMD en lecture seule, sans secrets affichés."
    )
    parser.add_argument(
        "--repo",
        action="append",
        metavar="CHEMIN",
        help="Chemin d'un clone à inspecter, répétable (par défaut : /opt/injs/injs-lmd).",
    )
    parser.add_argument(
        "--conteneur",
        action="append",
        default=[],
        metavar="NOM",
        help="Conteneur supplémentaire à inspecter même si son nom/image ne contient pas INJS ou PostgreSQL.",
    )
    args = parser.parse_args(argv)
    print("INVENTAIRE EN LECTURE SEULE — aucune requête SQL ni opération de test")
    print("Les noms de bases, hôtes, ports, réseaux et sources de montage sont pseudonymisés pour cette exécution.")
    print("Les noms des conteneurs, images, projets et chemins Git restent visibles : relire avant partage.")
    print("\n=== Clones Git explicitement indiqués ===")
    incomplet = False
    for path in args.repo or ["/opt/injs/injs-lmd"]:
        repo = git_inventory(path)
        if not repo["available"]:
            print(f"{repo['path']} : dépôt inaccessible ou introuvable")
            incomplet = True
            continue
        if repo["commit"] == "inconnu":
            incomplet = True
        print(
            f"{repo['root']} : branche={repo['branch']} | commit={repo['commit']} (modifications locales non vérifiées)"
        )
    endpoint = docker_local_endpoint()
    if not endpoint:
        print(
            "\nDocker absent, contexte non local ou non vérifiable, ou DOCKER_HOST/DOCKER_CONTEXT défini : inspection refusée."
        )
        print("STATUT E2E : NON CONFIRMÉ. Vérifier le contexte Docker avec l'administrateur.")
        return 2
    containers, errors = docker_inventory(args.conteneur, endpoint)
    if containers is None:
        print("\nDocker absent, inaccessible ou en échec : aucun constat Docker/PostgreSQL possible.")
        print("STATUT E2E : NON CONFIRMÉ. Ne pas utiliser une base non identifiée pour les tests.")
        return 2
    render_containers(containers)
    if errors:
        print("\nInformations manquantes : " + "; ".join(errors) + ".")
    print("\n=== Limites impératives ===")
    print(
        "Les variables sont des déclarations, pas la preuve de la configuration ou de la connexion réellement utilisées."
    )
    print(
        "Des pseudonymes identiques indiquent seulement des valeurs déclarées identiques ; les alias Docker peuvent changer de cible selon le réseau."
    )
    print(
        "Des pseudonymes différents, images différentes ou montages différents ne prouvent pas l'isolation des bases ou services."
    )
    print(
        "Les montages regroupés ne sont pas nécessairement ceux de PostgreSQL. Une base externe peut être invisible ici."
    )
    print(
        "Un commit Git local ou un tag d'image ne prouve pas la version déployée ; vérifier la provenance et le conteneur effectivement servi."
    )
    print(
        "STATUT E2E : NON CONFIRMÉ tant que l'isolation des bases et services n'est pas vérifiée par l'administrateur."
    )
    return 2 if errors or incomplet or not containers else 0


if __name__ == "__main__":
    sys.exit(main())
