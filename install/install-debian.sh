#!/usr/bin/env bash
# Tagwerk Server auf Debian, Ubuntu oder Raspberry Pi OS installieren (auch im Proxmox-LXC).
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/plange-dev/tagwerk-server/main/install/install-debian.sh)"
# Nochmal ausführen = Update (Daten bleiben erhalten).
set -euo pipefail

REPO="${TAGWERK_REPO:-plange-dev/tagwerk-server}"
REF="${TAGWERK_REF:-main}"
PORT="${TAGWERK_PORT:-5232}"
APP_DIR=/opt/tagwerk-server
DATA_DIR=/var/lib/tagwerk

say(){ printf '\033[1;38;5;166m▸\033[0m %s\n' "$*"; }
die(){ printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "Bitte als root ausführen (sudo)."
command -v apt-get >/dev/null || die "Dieses Skript braucht Debian, Ubuntu oder Raspberry Pi OS."

UPDATE=0; [ -d "$APP_DIR/venv" ] && UPDATE=1

say "Pakete installieren …"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 python3-venv openssl ca-certificates curl >/dev/null

id tagwerk >/dev/null 2>&1 || useradd --system --home "$DATA_DIR" --shell /usr/sbin/nologin tagwerk
mkdir -p "$APP_DIR" "$DATA_DIR"
chown tagwerk:tagwerk "$DATA_DIR"
chmod 750 "$DATA_DIR"

if [ "$UPDATE" = 1 ]; then say "Tagwerk Server aktualisieren …"; else say "Tagwerk Server installieren …"; fi
[ -d "$APP_DIR/venv" ] || python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install -q --upgrade pip
"$APP_DIR/venv/bin/pip" install -q --upgrade "https://github.com/${REPO}/archive/refs/heads/${REF}.tar.gz"

cat > /etc/systemd/system/tagwerk-server.service <<UNIT
[Unit]
Description=Tagwerk Server (Kalender, Aufgaben, Kontakte)
After=network-online.target
Wants=network-online.target

[Service]
User=tagwerk
Group=tagwerk
Environment=TAGWERK_DATA=${DATA_DIR}
Environment=TAGWERK_PORT=${PORT}
ExecStart=${APP_DIR}/venv/bin/tagwerk-server
Restart=on-failure
RestartSec=3
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=${DATA_DIR}
PrivateTmp=true

[Install]
WantedBy=multi-user.target
UNIT

cat > /usr/local/bin/tagwerk-update <<UPD
#!/usr/bin/env bash
# Tagwerk Server aktualisieren (Daten bleiben erhalten)
set -e
${APP_DIR}/venv/bin/pip install -q --upgrade "https://github.com/${REPO}/archive/refs/heads/${REF}.tar.gz"
systemctl restart tagwerk-server
echo "Tagwerk Server aktualisiert."
UPD
chmod +x /usr/local/bin/tagwerk-update

systemctl daemon-reload
systemctl enable -q tagwerk-server
systemctl restart tagwerk-server

say "Warte auf den Start …"
for _ in $(seq 1 30); do
  (exec 3<>/dev/tcp/127.0.0.1/"$PORT") 2>/dev/null && break
  sleep 1
done

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
TOKEN=$(sudo -u tagwerk TAGWERK_DATA="$DATA_DIR" "$APP_DIR/venv/bin/tagwerk-server" --print-token 2>/dev/null || runuser -u tagwerk -- env TAGWERK_DATA="$DATA_DIR" "$APP_DIR/venv/bin/tagwerk-server" --print-token)

echo
printf '\033[1m  Tagwerk Server läuft.\033[0m\n'
echo  "  Verwaltung:   https://${IP:-<IP>}:${PORT}/admin/"
if [ -n "$TOKEN" ]; then
  echo "  Einrichtungscode: ${TOKEN}"
  echo "  (Die Browser-Warnung zum Zertifikat einmal bestätigen – es ist selbst erstellt.)"
  cat > /etc/motd <<MOTD

  Tagwerk Server – Verwaltung: https://${IP:-<IP>}:${PORT}/admin/
  Einrichtungscode (bis zur Einrichtung): ${TOKEN}
  Aktualisieren: tagwerk-update

MOTD
else
  echo "  Bereits eingerichtet – Anmeldung mit deinem Admin-Benutzer."
fi
echo "  Später aktualisieren: tagwerk-update"
echo
