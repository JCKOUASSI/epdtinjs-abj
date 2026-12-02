#!/usr/bin/env bash
# Démonstration locale (aperçu) — instance hors arbre de travail, base SQLite neuve,
# compte de démonstration connu, serveur accessible sur 0.0.0.0.
#
# Pourquoi hors de l'arbre : les tests écrivent `test.sqlite3` à la racine du dépôt ;
# servir l'aperçu depuis une copie évite de faire tourner l'application sur une base de test.
#
# Usage :
#   bash scripts/demo_locale.sh                       # aperçu sur le port 8000
#   PORT=8100 bash scripts/demo_locale.sh             # autre port
#   DEMO_MOT_DE_PASSE='…' bash scripts/demo_locale.sh # mot de passe imposé
#
# Le compte créé est un superutilisateur de démonstration. Il n'a de sens que sur une base
# jetable : la commande `creer_compte_demo` refuse de s'exécuter en production.

set -euo pipefail

SOURCE="$(cd "$(dirname "$0")/.." && pwd)"
CIBLE="${CIBLE:-/tmp/syget-demo-src}"
PORT="${PORT:-8000}"
IDENTIFIANT="${IDENTIFIANT:-admin}"
MDP="${DEMO_MOT_DE_PASSE:-Syget-Demo-2026}"
PYTHON="${PYTHON:-python3}"

case "${CIBLE}" in
  /tmp/*) ;;
  *)
    echo "Refusé : la cible doit être un répertoire temporaire (/tmp/…), reçu : ${CIBLE}" >&2
    exit 2
    ;;
esac

command -v tar >/dev/null 2>&1 || { echo "tar requis pour copier les sources." >&2; exit 2; }

# Copie reproductible sans rsync (absent de certains environnements) : on vide la cible
# puis on y extrait une archive filtrée de l'arbre de travail.
rm -rf "${CIBLE:?}"
mkdir -p "${CIBLE}"
tar -C "${SOURCE}" -cf - \
  --exclude=.git \
  --exclude=.coverage \
  --exclude=node_modules \
  --exclude=__pycache__ \
  --exclude=test.sqlite3 \
  --exclude='*.sqlite3' \
  . | tar -C "${CIBLE}" -xf -

cd "${CIBLE}"

export DJANGO_USE_SQLITE=1
export DJANGO_PRODUCTION=0
export DJANGO_SECRET_KEY="${DJANGO_SECRET_KEY:-demo-locale}"
export ALLOWED_HOSTS="${ALLOWED_HOSTS:-localhost,127.0.0.1,.e2b.app}"
export CSRF_TRUSTED_ORIGINS="${CSRF_TRUSTED_ORIGINS:-https://*.e2b.app}"
export DJANGO_ALLOW_IFRAME="${DJANGO_ALLOW_IFRAME:-1}"

"${PYTHON}" manage.py migrate --noinput
"${PYTHON}" manage.py seed_roles >/dev/null

DEMO_MOT_DE_PASSE="${MDP}" "${PYTHON}" manage.py creer_compte_demo \
  --identifiant "${IDENTIFIANT}" --je-confirme-recette

echo "Aperçu : http://0.0.0.0:${PORT}  — identifiant : ${IDENTIFIANT}"
echo "Mot de passe : celui fourni par DEMO_MOT_DE_PASSE (défaut de démonstration si non fourni)."

exec "${PYTHON}" manage.py runserver "0.0.0.0:${PORT}" --noreload
