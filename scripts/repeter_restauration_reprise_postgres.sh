#!/usr/bin/env bash
# Répétition de sauvegarde/restauration de la reprise Outbox sur PostgreSQL (condition C5).
# Cluster PostgreSQL entièrement neuf et privé : aucun service, aucune base existante n'est utilisé.
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
  echo "Refus : initdb et la répétition doivent être exécutés sans privilèges root." >&2
  exit 1
fi

cd "$(dirname "$0")/.."

if [ -n "${SYGET_TEST_PG_BIN_DIR:-}" ]; then
  pg_bin="$SYGET_TEST_PG_BIN_DIR"
else
  pg_bin="$(pg_config --bindir)"
fi
for executable in initdb pg_ctl postgres createdb; do
  if [ ! -x "$pg_bin/$executable" ]; then
    echo "Binaire PostgreSQL absent : $pg_bin/$executable" >&2
    exit 1
  fi
done

umask 077
base="$(mktemp -d /tmp/syget-pg-restauration-XXXXXXXXXX)"
case "$base" in
  /tmp/syget-pg-restauration-*) ;;
  *) echo "Répertoire temporaire inattendu : arrêt." >&2; exit 1 ;;
esac

nettoyer() {
  resultat=$?
  trap - EXIT
  if [ -f "$base/donnees/postmaster.pid" ]; then
    if ! "$pg_bin/pg_ctl" -D "$base/donnees" -m fast -w stop; then
      echo "Arrêt non confirmé : répertoire conservé pour diagnostic : $base" >&2
      exit 1
    fi
  fi
  rm -rf -- "$base"
  exit "$resultat"
}
trap nettoyer EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir -m 700 "$base/socket"
"$pg_bin/initdb" -D "$base/donnees" -U syget_reprise --auth-local=trust --auth-host=reject \
  --no-locale --encoding=UTF8 > /dev/null
"$pg_bin/pg_ctl" -D "$base/donnees" -l "$base/postgres.log" \
  -o "-c listen_addresses= -c unix_socket_directories=$base/socket -c unix_socket_permissions=0700 -c port=55441" \
  -w start
"$pg_bin/createdb" -h "$base/socket" -p 55441 -U syget_reprise syget_reprise

echo "Base jetable : syget_reprise (socket privé, TCP désactivé)"

env -i PATH="$PATH" HOME="$HOME" LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 \
  DJANGO_PRODUCTION=1 DJANGO_USE_SQLITE=0 \
  DJANGO_SECRET_KEY=repetition-fictive ALLOWED_HOSTS=localhost,testserver \
  DB_NAME=syget_reprise DB_USER=syget_reprise DB_PASSWORD=fictif \
  DB_HOST="$base/socket" DB_PORT=55441 \
  INJS_LMD_BASE_URL='' INJS_LMD_API_TOKEN='' SYGET_INTEROP_API_TOKEN='' \
  "${PYTHON:-python}" manage.py migrate --no-input > /dev/null

env -i PATH="$PATH" HOME="$HOME" LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 \
  DJANGO_PRODUCTION=1 DJANGO_USE_SQLITE=0 \
  DJANGO_SECRET_KEY=repetition-fictive ALLOWED_HOSTS=localhost,testserver \
  DB_NAME=syget_reprise DB_USER=syget_reprise DB_PASSWORD=fictif \
  DB_HOST="$base/socket" DB_PORT=55441 \
  INJS_LMD_BASE_URL='' INJS_LMD_API_TOKEN='' SYGET_INTEROP_API_TOKEN='' \
  "${PYTHON:-python}" manage.py repeter_restauration_reprise_pg
