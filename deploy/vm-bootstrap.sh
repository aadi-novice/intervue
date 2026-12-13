#!/usr/bin/env bash
# First boot of the Intervue VM (Ubuntu 24.04, e2-micro). Idempotent: safe to run again.
# Usable as a GCE startup script. Installs Docker, adds 2 GB swap, fetches the compose files.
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
for f in docker-compose.vm.yml Caddyfile.api .env.vm.example; do
  curl -fsSL "https://raw.githubusercontent.com/aadi-novice/intervue/${REF}/${f}" -o "${f}"
done
echo "Ready. Create /opt/intervue/.env.vm from .env.vm.example, then:"
echo "  docker compose -f docker-compose.vm.yml --env-file .env.vm up -d"
