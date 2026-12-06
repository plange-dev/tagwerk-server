#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
#  Tagwerk Server deinstallieren (Debian, Ubuntu, Raspberry Pi OS, Proxmox-LXC)
#    sudo bash -c "$(curl -fsSL https://raw.githubusercontent.com/plange-dev/tagwerk-server/main/install/uninstall.sh)"
#  oder, wenn installiert:  tagwerk-uninstall
#  Ohne Rückfragen: YES=1 (Daten bleiben erhalten) · YES=1 PURGE=1 (Daten werden gelöscht, vorher Sicherung)
# ─────────────────────────────────────────────────────────────────────────────
set -Eeuo pipefail

APP_DIR=/opt/tagwerk-server
DATA_DIR=/var/lib/tagwerk
UNIT=/etc/systemd/system/tagwerk-server.service

CL=$'\033[m'; BOLD=$'\033[1m'; GN=$'\033[1;92m'; RD=$'\033[01;31m'; OR=$'\033[38;5;166m'
msg_ok(){ printf ' %s✔%s  %s\n' "$GN" "$CL" "$*"; }
die(){ printf ' %s✖%s  %s\n' "$RD" "$CL" "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "Bitte als root ausführen (sudo)."
[ -e "$UNIT" ] || [ -d "$APP_DIR" ] || [ -d "$DATA_DIR" ] || die "Tagwerk Server ist hier nicht installiert."

ask(){ # Frage, Standard (j/n)
  local a; [ -n "${YES:-}" ] && { [ "$2" = j ]; return; }
  read -r -p " $1 [$([ "$2" = j ] && echo J/n || echo j/N)] " a </dev/tty || a=""
  a=${a:-$2}; [[ "$a" =~ ^[jJyY] ]]; }

echo
printf '  %sTagwerk Server deinstallieren%s\n\n' "$BOLD" "$CL"
ask "Tagwerk Server (Programm und Dienst) entfernen?" j || die "Abgebrochen."

PURGE_DATA=0
if [ -d "$DATA_DIR" ]; then
  if [ -n "${YES:-}" ]; then [ -n "${PURGE:-}" ] && PURGE_DATA=1
  else
    printf '\n  %sDeine Daten%s (Termine, Aufgaben, Kontakte, Benutzer) liegen in %s.\n' "$OR" "$CL" "$DATA_DIR"
    ask "Daten ebenfalls löschen? (vorher wird eine Sicherung angelegt)" n && PURGE_DATA=1
  fi
fi

systemctl disable --now tagwerk-server >/dev/null 2>&1 || true
rm -f "$UNIT"
systemctl daemon-reload >/dev/null 2>&1 || true
msg_ok "Dienst gestoppt und entfernt"

rm -rf "$APP_DIR"
rm -f /usr/local/bin/tagwerk-update /usr/local/bin/tagwerk-uninstall
[ "$(readlink /usr/bin/update 2>/dev/null)" = /usr/local/bin/tagwerk-update ] && rm -f /usr/bin/update
grep -q "Tagwerk Server" /etc/motd 2>/dev/null && : >/etc/motd
msg_ok "Programm entfernt"

if [ "$PURGE_DATA" = 1 ]; then
  BK="/root/tagwerk-sicherung-$(date +%Y%m%d-%H%M%S).tar.gz"
  tar -czf "$BK" -C "$(dirname "$DATA_DIR")" "$(basename "$DATA_DIR")"
  chmod 600 "$BK"
  rm -rf "$DATA_DIR"
  userdel tagwerk >/dev/null 2>&1 || true
  msg_ok "Daten gelöscht – Sicherung: $BK"
else
  msg_ok "Daten behalten in $DATA_DIR (bei einer Neuinstallation sind sie wieder da)"
fi

if command -v tailscale >/dev/null 2>&1; then
  printf '\n  Tailscale ist noch installiert. Entfernen mit: %sapt-get remove --purge tailscale%s\n' "$BOLD" "$CL"
fi
echo
