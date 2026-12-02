#!/usr/bin/env bash
# Répétition de restauration de la reprise Outbox (condition C5) sur une base SQLite jetable.
# N'utilise jamais la base de l'aperçu : chemin dédié, effacé avant et après l'exercice.
set -euo pipefail
cd "$(dirname "$0")/.."

PYTHON="${PYTHON:-python}"
DOSSIER="${DOSSIER:-/tmp/syget-repetition-restauration}"
BASE="$DOSSIER/reprise.sqlite3"

rm -rf "$DOSSIER" && mkdir -p "$DOSSIER"

export DJANGO_USE_SQLITE=1 DJANGO_PRODUCTION=0 DEBUG=1
export DJANGO_SECRET_KEY="${DJANGO_SECRET_KEY:-repetition-fictive}"
export ALLOWED_HOSTS="localhost,testserver"
export DJANGO_SQLITE_PATH="$BASE"

echo "Base jetable : $BASE"
"$PYTHON" manage.py migrate --no-input >/dev/null
"$PYTHON" manage.py repeter_restauration_reprise
echo "Exercice terminé ; base conservée pour inspection : $DOSSIER"
