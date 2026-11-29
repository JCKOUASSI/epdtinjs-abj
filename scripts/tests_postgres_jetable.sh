#!/usr/bin/env bash
# Exécute pytest dans un cluster PostgreSQL entièrement neuf et privé.
# Aucun service ou base existants ne sont sélectionnés ni modifiés.
set -euo pipefail

if [ "$(id -u)" -eq 0 ]; then
  echo "Refus : initdb et les tests doivent être exécutés sans privilèges root." >&2
  exit 1
fi

if [ -n "${SYGET_TEST_PG_BIN_DIR:-}" ]; then
  pg_bin="$SYGET_TEST_PG_BIN_DIR"
else
  pg_bin="$(pg_config --bindir)"
fi
for executable in initdb pg_ctl postgres; do
  if [ ! -x "$pg_bin/$executable" ]; then
    echo "Binaire PostgreSQL absent : $pg_bin/$executable" >&2
    exit 1
  fi
done

umask 077
base="$(mktemp -d /tmp/syget-pg-ephemere-XXXXXXXXXX)"
case "$base" in
  /tmp/syget-pg-ephemere-*) ;;
  *) echo "Répertoire temporaire inattendu : arrêt." >&2; exit 1 ;;
esac

nettoyer() {
  resultat=$?
  trap - EXIT
  # Ne jamais effacer les fichiers tant qu'un serveur n'a pas été arrêté.
  if [ -f "$base/donnees/postmaster.pid" ]; then
    if ! "$pg_bin/pg_ctl" -D "$base/donnees" -m fast -w stop; then
      echo "Arrêt non confirmé : répertoire conservé pour diagnostic : $base" >&2
      exit 1
    fi
  fi
  if ! rm -rf -- "$base"; then
    echo "Nettoyage non confirmé : $base" >&2
    exit 1
  fi
  exit "$resultat"
}
trap nettoyer EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir -m 700 "$base/socket"
python -c 'import secrets; print(secrets.token_hex(32), end="")' > "$base/marqueur-test"

# Le socket est privé, TCP désactivé, et seul l'utilisateur de test est créé.
"$pg_bin/initdb" -D "$base/donnees" -U syget_test --auth-local=trust --auth-host=reject --no-locale --encoding=UTF8 > /dev/null
"$pg_bin/pg_ctl" -D "$base/donnees" -l "$base/postgres.log" \
  -o "-c listen_addresses= -c unix_socket_directories=$base/socket -c unix_socket_permissions=0700 -c port=55439" \
  -w start

# L'environnement de pytest ne contient ni .env ni adresse/secret hérité.
# Les arguments facultatifs permettent de cibler un sous-ensemble de tests.
env -i PATH="$PATH" HOME="$HOME" LC_ALL=C.UTF-8 PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 \
  DJANGO_SETTINGS_MODULE=tests.settings_postgres_jetable DJANGO_PRODUCTION=0 DJANGO_USE_SQLITE=0 \
  DJANGO_SECRET_KEY=cle-fictive DEBUG=1 ALLOWED_HOSTS=localhost,testserver \
  INJS_LMD_BASE_URL='' INJS_LMD_API_TOKEN='' SYGET_INTEROP_API_TOKEN='' \
  PRESENCES_QR_WEBHOOK_URL='' PRESENCES_QR_WEBHOOK_SECRET='' \
  SYGET_TEST_PG_REPERTOIRE="$base" SYGET_TEST_PG_MARQUEUR="$(cat "$base/marqueur-test")" \
  python -m pytest -q -p no:cacheprovider --no-cov "$@"
