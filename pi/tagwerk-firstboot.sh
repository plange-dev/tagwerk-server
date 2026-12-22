#!/usr/bin/env bash
# Tagwerk Server auf dem Raspberry Pi – läuft bei jedem Start einmal:
# legt den Einrichtungscode auf die Boot-Partition (am PC lesbar) und aktualisiert die Begrüßung.
set -u
DATA=/var/lib/tagwerk
BOOT=/boot/firmware; [ -d "$BOOT" ] || BOOT=/boot
PORT=$(grep -oP 'TAGWERK_PORT=\K[0-9]+' /etc/systemd/system/tagwerk-server.service 2>/dev/null || echo 5232)
for _ in $(seq 1 60); do [ -s "$DATA/config.json" ] && break; sleep 2; done
IP=""; for _ in $(seq 1 30); do IP=$(hostname -I 2>/dev/null | awk '{print $1}'); [ -n "$IP" ] && break; sleep 2; done
HN=$(hostname)
TOKEN=$(cat "$DATA/setup-token" 2>/dev/null || true)
FP=$(runuser -u tagwerk -- env TAGWERK_DATA="$DATA" /opt/tagwerk-server/venv/bin/tagwerk-server --print-fingerprint 2>/dev/null || true)
INFO="$BOOT/TAGWERK-SERVER.txt"
if [ -n "$TOKEN" ]; then
  cat >"$INFO" <<TXT
Tagwerk Server auf deinem Raspberry Pi
======================================

1. Im Browser öffnen:  https://${HN}.local:${PORT}/admin/
   (oder über die IP:   https://${IP:-<IP-des-Pi>}:${PORT}/admin/)
   Die Warnung zum Zertifikat bestätigen – es ist selbst erstellt.

2. Einrichtungscode eingeben:  ${TOKEN}

3. Administrator anlegen – fertig. Danach in der Tagwerk-App
   „CalDAV-Konto verbinden“ → QR-Code von der Verwaltungsseite scannen.

Zertifikat-Fingerabdruck (SHA-256):
${FP}

Von unterwegs nur über VPN (z. B. Tailscale) – nicht offen ins Internet stellen.
Nach der Einrichtung verschwindet diese Datei beim nächsten Neustart.
TXT
else
  rm -f "$INFO"
fi
cat >/etc/motd <<TXT

  Tagwerk Server
  Verwaltung: https://${HN}.local:${PORT}/admin/  ·  https://${IP:-<IP>}:${PORT}/admin/${TOKEN:+
  Einrichtungscode: ${TOKEN}}
  Update: sudo update   ·   Tailscale (VPN): sudo tagwerk-tailscale

TXT
