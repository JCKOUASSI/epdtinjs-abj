#!/usr/bin/env bash
# Recette isolée SYGET sous Docker (MISSION 6) — montage, vérification, démontage.
#
# Ce script ne s'adresse QU'À la pile `deploy/recette/docker-compose.recette.yml`.
# Il n'utilise jamais de volume nommé, ne supprime aucun volume, ne touche à aucune
# pile de production, et n'exécute pas `docker compose down -v`.
#
# Usage :
#   bash scripts/recette_docker.sh --verifier     # monte, vérifie, démonte, rapport
#   bash scripts/recette_docker.sh --verifier --garder   # laisse la pile en place
#
# Codes de sortie : 0 = tous les contrôles conformes ; 1 = au moins un contrôle en échec ;
# 2 = Docker indisponible (aucun contrôle exécuté — ce n'est pas un succès).

set -euo pipefail

cd "$(dirname "$0")/.."

COMPOSE_FICHIER="deploy/recette/docker-compose.recette.yml"
PORT="${RECETTE_PORT:-18000}"
BASE="http://127.0.0.1:${PORT}"
GARDER=0
[[ "${1:-}" == "--verifier" ]] || { echo "Usage : $0 --verifier [--garder]" >&2; exit 2; }
if [[ "${2:-}" == "--garder" ]]; then GARDER=1; fi

if ! command -v docker >/dev/null 2>&1; then
  echo "Docker indisponible : aucun contrôle exécuté (NON VÉRIFIABLE, pas conforme)." >&2
  exit 2
fi
if ! docker info >/dev/null 2>&1; then
  echo "Démon Docker injoignable : aucun contrôle exécuté (NON VÉRIFIABLE, pas conforme)." >&2
  exit 2
fi

compose() { docker compose -p syget-recette -f "${COMPOSE_FICHIER}" "$@"; }

RESUME="${RECETTE_RESUME:-recette-resume.txt}"
: > "${RESUME}"
noter() { echo "$*" | tee -a "${RESUME}"; }

ECHECS=0
controle() { # nom, attendu, obtenu
  local nom="$1" attendu="$2" obtenu="$3"
  if [[ "${attendu}" == "${obtenu}" ]]; then
    printf '  OK    %-42s %s\n' "${nom}" "${obtenu}" | tee -a "${RESUME}"
  else
    printf '  ÉCHEC %-42s attendu=%s obtenu=%s\n' "${nom}" "${attendu}" "${obtenu}" | tee -a "${RESUME}" >&2
    ECHECS=$((ECHECS + 1))
  fi
}
code_http() { curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$@" || echo "000"; }

nettoyer() {
  [[ "${GARDER}" -eq 1 ]] && return 0
  compose down >/dev/null 2>&1 || true
}
trap 'nettoyer' EXIT

noter "== Montage de la pile de recette (projet syget-recette) =="
if ! compose up -d --build; then
  noter "ECHEC_MONTAGE : docker compose up a retourné une erreur"
  docker compose -p syget-recette -f "${COMPOSE_FICHIER}" ps -a >>"${RESUME}" 2>&1 || true
  exit 1
fi

echo "== Attente de l'état sain du service app =="
SANTE="inconnu"
for _ in $(seq 1 60); do
  SANTE="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}sans-sonde{{end}}' \
    "$(compose ps -q app 2>/dev/null)" 2>/dev/null || echo inconnu)"
  [[ "${SANTE}" == "healthy" ]] && break
  sleep 3
done
controle "app saine (healthcheck compose)" "healthy" "${SANTE}"
docker compose -p syget-recette -f "${COMPOSE_FICHIER}" ps -a >>"${RESUME}" 2>&1 || true

echo "== Contrôles HTTP =="
controle "page de connexion" "200" "$(code_http -L "${BASE}/login/")"
controle "contrat OpenAPI protégé (anonyme)" "302" "$(code_http "${BASE}/api/openapi.yaml")"
controle "interop reprise fermée (sans jeton)" "401" "$(code_http "${BASE}/api/interop/reprise/evenements/?consommateur=presences-qr")"
controle "interop séances fermée (sans jeton)" "401" "$(code_http "${BASE}/api/interop/seances/")"
controle "interop événements fermée (sans jeton)" "401" "$(code_http "${BASE}/api/interop/evenements/")"

echo "== Contrôle des migrations appliquées =="
CODE_MIGRATIONS=0
compose exec -T app python manage.py showmigrations --plan >/dev/null 2>&1 || CODE_MIGRATIONS=$?
controle "showmigrations sans erreur" "0" "${CODE_MIGRATIONS}"

if [[ "${GARDER}" -eq 1 ]]; then
  echo "== Pile conservée à la demande (${BASE}) =="
else
  echo "== Démontage (sans suppression de volume : il n'y en a aucun) =="
fi

if [[ "${ECHECS}" -gt 0 ]]; then
  noter "RESULTAT : ${ECHECS} contrôle(s) en échec."
  exit 1
fi
noter "RESULTAT : tous les contrôles sont conformes."
