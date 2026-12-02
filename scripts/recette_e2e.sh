#!/usr/bin/env bash
# Recette E2E SYGET (MISSION 7) — exécution sur base jetable, rapport vérifiable.
#
# Ce script ne touche ni la base de l'aperçu, ni une base de production :
# il crée un fichier SQLite neuf dans un répertoire temporaire, y applique les
# migrations, joue le parcours `tests/recette` et écrit un rapport Markdown
# contenant la trace étape par étape produite par le test lui-même.
#
# Usage :
#   bash scripts/recette_e2e.sh                 # rapport horodaté dans artifacts/recette/
#   bash scripts/recette_e2e.sh --rapport FICHIER.md
#   PYTHON=… bash scripts/recette_e2e.sh        # interpréteur alternatif (venv de CI)
#
# Limites assumées : la recette est jouée sur SQLite en mémoire de test. Une
# exécution PostgreSQL et une exécution Docker restent à faire dans un
# environnement disposant de Docker (non disponible ici) : ce script ne
# prétend pas les remplacer.

set -euo pipefail

cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python3}"
RAPPORT=""
if [[ "${1:-}" == "--rapport" ]]; then
  RAPPORT="${2:?chemin de rapport attendu après --rapport}"
fi

HORODATAGE="$(date -u +%Y-%m-%dT%H-%M-%SZ)"
TRAVAIL="$(mktemp -d "${TMPDIR:-/tmp}/recette-syget-XXXXXX")"
TRACE="${TRAVAIL}/trace.json"
JUNIT="${TRAVAIL}/junit.xml"
export RECETTE_TRACE="${TRACE}"
export DJANGO_USE_SQLITE=1
export DJANGO_PRODUCTION=0
export DJANGO_SECRET_KEY="recette-cle-jetable-${HORODATAGE}"
export DJANGO_SQLITE_PATH="${TRAVAIL}/recette.sqlite3"

mkdir -p artifacts/recette
[[ -n "${RAPPORT}" ]] || RAPPORT="artifacts/recette/RAPPORT_RECETTE_${HORODATAGE}.md"

CODE=0
"${PYTHON}" -m pytest tests/recette -q -p no:cacheprovider --no-cov \
  --junitxml="${JUNIT}" || CODE=$?

"${PYTHON}" - "${TRACE}" "${JUNIT}" "${RAPPORT}" "${CODE}" <<'PY'
import json
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

trace_path, junit_path, rapport_path, code = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), int(sys.argv[4])

etapes = []
if trace_path.exists():
    etapes = json.loads(trace_path.read_text(encoding="utf-8")).get("etapes", [])

total = echecs = 0
cas = []
if junit_path.exists():
    for cas_xml in ET.parse(junit_path).iter("testcase"):
        total += 1
        statut = "OK"
        if cas_xml.find("failure") is not None or cas_xml.find("error") is not None:
            statut = "ÉCHEC"
            echecs += 1
        elif cas_xml.find("skipped") is not None:
            statut = "IGNORÉ"
        cas.append((cas_xml.get("name", "?"), statut, cas_xml.get("time", "?")))

lignes = [
    "# Rapport de recette E2E SYGET — parcours de publication inter-modules",
    "",
    f"- Exécution : {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%SZ')}",
    f"- Code de sortie pytest : {code}",
    f"- Cas de recette : {total - echecs}/{total} conformes",
    "",
    "## Étapes observées (trace produite par le test)",
    "",
    "| # | Étape | Statut | Détail observé |",
    "|---|-------|--------|----------------|",
]
for i, etape in enumerate(etapes, 1):
    lignes.append(f"| {i} | `{etape['etape']}` | {etape['statut']} | {etape.get('detail', '')} |")

lignes += ["", "## Cas exécutés", "", "| Cas | Statut | Durée (s) |", "|-----|--------|-----------|"]
for nom, statut, duree in cas:
    lignes.append(f"| `{nom}` | {statut} | {duree} |")

lignes += [
    "",
    "## Ce que cette recette prouve",
    "",
    "Publication par l'API, refus sans jeton, remise sans curseur, absence de double remise"
    " pendant le bail, acquittement et rejeu, dépublication/re-publication avec incrément de version,"
    " suspension par quarantaine (409) et reprise après levée tracée.",
    "",
    "## Ce que cette recette ne prouve pas",
    "",
    "- La réception réelle par Présences QR : le récepteur n'existe pas et le protocole n'est pas approuvé.",
    "- Le comportement sous PostgreSQL en recette isolée : seule la CI `postgres` couvre ce point.",
    "- Le comportement sous Docker : Docker est indisponible dans l'environnement d'exécution.",
]
Path(rapport_path).parent.mkdir(parents=True, exist_ok=True)
Path(rapport_path).write_text("\n".join(lignes) + "\n", encoding="utf-8")
print(f"\nRapport écrit : {rapport_path}")
print(f"Étapes consignées : {len(etapes)} — cas : {total} (échecs : {echecs})")
PY

rm -rf "${TRAVAIL}"
exit "${CODE}"
