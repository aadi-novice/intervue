#!/usr/bin/env bash
# First boot of the Intervue VM (Ubuntu 24.04, e2-micro). Idempotent: safe to run again.
# Used as the GCE startup script (runs on every boot). Installs Docker, adds 2 GB swap, refreshes the
# compose files and, once /opt/intervue/.env.vm exists, starts the stack via vm-up.sh.
set -euo pipefail

if ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  grep -q /swapfile /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  sysctl -w vm.swappiness=20 && echo 'vm.swappiness=20' > /etc/sysctl.d/99-intervue.conf
fi

if ! command -v docker >/dev/null; then
  curl -fsSL https://get.docker.com | sh
fi

install -d -m 755 /opt/intervue
cd /opt/intervue
REF="${INTERVUE_REF:-integration/prod-readiness}"
BASE="https://raw.githubusercontent.com/aadi-novice/intervue/${REF}"
# Refresh the deploy files each boot. If GitHub is unreachable, keep the copies from the last boot.
for f in docker-compose.vm.yml docker-compose.vm-minio.yml Caddyfile.api Caddyfile.vm-minio .env.vm.example deploy/vm-up.sh; do
  dest="$(basename "${f}")"
  if curl -fsSL "${BASE}/${f}" -o "${dest}.tmp"; then
    mv -f "${dest}.tmp" "${dest}"
  else
    rm -f "${dest}.tmp"
    [[ -f "${dest}" ]] || { echo "Could not download ${f}" >&2; exit 1; }
    echo "Could not refresh ${f}; keeping the existing copy." >&2
  fi
done
chmod 755 vm-up.sh

if [[ -f .env.vm ]]; then
  # Starts docker-compose.vm.yml, plus the MinIO overlay when .env.vm sets FILES_DOMAIN.
  bash /opt/intervue/vm-up.sh
else
  echo "Ready. Create /opt/intervue/.env.vm from .env.vm.example, then: sudo bash /opt/intervue/vm-up.sh --pull"
fi
