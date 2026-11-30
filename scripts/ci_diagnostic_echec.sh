#!/usr/bin/env bash
# Diagnostic temporaire de CI : publie sur le commit les premiers tests en
# échec, lisibles via l'API GitHub (les journaux bruts ne sont pas accessibles
# depuis l'environnement de travail). Usage : ci_diagnostic_echec.sh <journal>
set -uo pipefail
journal="${1:?journal pytest requis}"
resume=""
if [ -f "$journal" ]; then
  resume="$(grep -E '^(FAILED|ERROR) ' "$journal" | sed 's/ - .*//' | head -3 | tr '\n' ';' | cut -c1-135)"
fi
if [ -z "$resume" ]; then
  resume="aucun test nommé dans le journal"
fi
printf 'Diagnostic : %s\n' "$resume"
if [ -n "${GITHUB_REPOSITORY:-}" ] && [ -n "${GITHUB_SHA:-}" ] && command -v gh >/dev/null 2>&1; then
  gh api "repos/${GITHUB_REPOSITORY}/statuses/${GITHUB_SHA}" \
    -f state=failure -f context="pytest-diagnostic" -f description="$resume" >/dev/null || true
fi
