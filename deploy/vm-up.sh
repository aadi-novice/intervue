#!/usr/bin/env bash
# (Re)start the Intervue stack on the VM. Idempotent; vm-bootstrap.sh runs it on every boot.
#   sudo bash /opt/intervue/vm-up.sh           # start / apply config changes
#   sudo bash /opt/intervue/vm-up.sh --pull    # pull newer images first (redeploy)
# The interim MinIO overlay is included when .env.vm sets FILES_DOMAIN; leave it empty to use R2 (or any external S3).
set -euo pipefail

cd "${INTERVUE_DIR:-/opt/intervue}"

pull=0
for arg in "$@"; do
  case "$arg" in
    --pull) pull=1 ;;
    *) echo "usage: $0 [--pull]" >&2; exit 2 ;;
  esac
done

if [[ ! -f .env.vm ]]; then
  echo "$(pwd)/.env.vm is missing; create it from .env.vm.example first." >&2
  exit 1
fi

# Last FILES_DOMAIN= line wins; drop inline comments, surrounding whitespace and quotes. No match -> empty.
files_domain="$( { grep -E '^[[:space:]]*FILES_DOMAIN=' .env.vm || true; } | tail -n 1 | cut -d= -f2- \
  | tr -d '\r' | sed -E 's/[[:space:]]+#.*$//; s/^[[:space:]]+//; s/[[:space:]]+$//; s/^"(.*)"$/\1/; s/^'\''(.*)'\''$/\1/')"

compose=(docker compose -f docker-compose.vm.yml)
if [[ -n "$files_domain" ]]; then
  compose+=(-f docker-compose.vm-minio.yml)
  echo "Storage: interim MinIO on ${files_domain}"
else
  echo "Storage: external S3/R2 (FILES_DOMAIN not set)"
fi
compose+=(--env-file .env.vm)

if (( pull )); then
  "${compose[@]}" pull -q
fi
"${compose[@]}" up -d --remove-orphans
