#!/usr/bin/env bash
# Tailscale auf dem Pi einrichten: sicherer Zugriff von unterwegs, ohne Portfreigabe
set -e
[ "$(id -u)" = 0 ] || { echo "Bitte mit sudo ausführen."; exit 1; }
command -v tailscale >/dev/null || curl -fsSL https://tailscale.com/install.sh | sh
systemctl enable --now tailscaled
tailscale up --hostname="$(hostname)" --accept-dns=false
echo
echo "Fertig. In der Tagwerk-App von unterwegs: https://$(tailscale ip -4 | head -1):$(grep -oP 'TAGWERK_PORT=\K[0-9]+' /etc/systemd/system/tagwerk-server.service || echo 5232)"
