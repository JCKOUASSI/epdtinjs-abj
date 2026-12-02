#!/usr/bin/env bash
# Crée (ou réinitialise) le compte d'administration de la pile de recette.
#
# Une pile de recette fraîchement montée n'a aucun compte : l'écran de connexion refuse alors
# tout identifiant, ce qui donne l'impression d'une panne. Ce script crée le compte dans le
# conteneur `app` de la pile `syget-recette` **uniquement**, avec un mot de passe tiré au
# hasard s'il n'est pas fourni.
#
# Usage :
#   bash scripts/recette_compte_admin.sh
#   DEMO_MOT_DE_PASSE='…' IDENTIFIANT=demo bash scripts/recette_compte_admin.sh

set -euo pipefail

cd "$(dirname "$0")/.."

COMPOSE_FICHIER="deploy/recette/docker-compose.recette.yml"
IDENTIFIANT="${IDENTIFIANT:-admin}"

command -v docker >/dev/null 2>&1 || { echo "Docker indisponible : aucun compte créé." >&2; exit 2; }

compose() { docker compose -p syget-recette -f "${COMPOSE_FICHIER}" "$@"; }

if [[ -z "$(compose ps -q app 2>/dev/null)" ]]; then
  echo "La pile de recette n'est pas montée. Lancer d'abord : bash scripts/recette_docker.sh --verifier --garder" >&2
  exit 2
fi

MDP="${DEMO_MOT_DE_PASSE:-$(python3 -c 'import secrets; print(secrets.token_urlsafe(12))')}"

compose exec -T -e DEMO_MOT_DE_PASSE="${MDP}" app \
  python manage.py creer_compte_demo --identifiant "${IDENTIFIANT}" --je-confirme-recette

echo
echo "Identifiant : ${IDENTIFIANT}"
echo "Mot de passe : ${MDP}"
echo "Connexion   : http://127.0.0.1:${RECETTE_PORT:-18000}/login/"
