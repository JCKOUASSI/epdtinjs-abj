#!/usr/bin/env bash
# Installer les dépendances comme avant, avec un diagnostic CI sans données du journal.
set -euo pipefail

journal="$(mktemp "${TMPDIR:-/tmp}/syget-ci-pip.XXXXXXXXXX")"
trap 'rm -f -- "$journal"' EXIT

set +e
python -m pip install -r requirements.txt 2>&1 | tee "$journal"
statuts=("${PIPESTATUS[@]}")
set -e

if [ "${statuts[0]}" -eq 0 ] && [ "${statuts[1]}" -eq 0 ]; then
  exit 0
fi

code="${statuts[0]}"
if [ "$code" -eq 0 ]; then
  code="${statuts[1]}"
fi

# Ne jamais recopier de ligne brute dans les annotations : un index privé peut
# contenir des identifiants. Seuls des messages prédéfinis sont publiés ici.
if grep -Eqi 'ResolutionImpossible|conflicting dependencies|conflict because' "$journal"; then
  raison="Conflit de résolution des dépendances."
elif grep -Eqi 'No matching distribution found|Could not find a version that satisfies' "$journal"; then
  raison="Aucune distribution compatible trouvée."
elif grep -Eqi 'No space left on device|Disk quota exceeded' "$journal"; then
  raison="Espace disque insuffisant sur le runner."
elif grep -Eqi 'CERTIFICATE_VERIFY_FAILED|SSLError|SSL certificate' "$journal"; then
  raison="Erreur TLS lors du téléchargement."
elif grep -Eqi 'timed out|Temporary failure in name resolution|Network is unreachable|Max retries exceeded' "$journal"; then
  raison="Échec réseau ou délai dépassé pendant le téléchargement."
elif grep -Eqi 'HTTP error 401|HTTP error 403|401 Client Error|403 Client Error' "$journal"; then
  raison="Accès au registre de paquets refusé."
else
  raison="Cause non classée ; consulter les journaux détaillés du job."
fi
printf '::error title=Installation des dépendances::%s\n' "$raison"
exit "$code"
