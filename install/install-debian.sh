#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
#  Tagwerk Server – Installation auf Debian, Ubuntu oder Raspberry Pi OS
#  (wird auch im Proxmox-LXC verwendet)
#    sudo bash -c "$(curl -fsSL https://raw.githubusercontent.com/plange-dev/tagwerk-server/main/install/install-debian.sh)"
#  Nochmal ausführen = Update (Daten bleiben erhalten).
#  Ohne Rückfragen: NONINTERACTIVE=1, Werte per TW_PORT TW_TLS TW_ADMIN TW_PASS TW_TS TW_TSKEY
#  Für das Raspberry-Pi-Image: TW_IMAGE=1 (nur installieren, nichts starten), TW_WHEEL=<lokale .whl>
# ─────────────────────────────────────────────────────────────────────────────
set -Eeuo pipefail

REPO="${TAGWERK_REPO:-plange-dev/tagwerk-server}"
APP_DIR=/opt/tagwerk-server
DATA_DIR=/var/lib/tagwerk
UNIT=/etc/systemd/system/tagwerk-server.service

CL=$'\033[m'; BOLD=$'\033[1m'; OR=$'\033[38;5;166m'; GN=$'\033[1;92m'; RD=$'\033[01;31m'
msg_info(){ printf ' %s⏳%s %s…\n' "$OR" "$CL" "$*"; }
msg_ok(){ printf ' %s✔%s  %s\n' "$GN" "$CL" "$*"; }
die(){ printf ' %s✖%s  %s\n' "$RD" "$CL" "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "Bitte als root ausführen (sudo)."
command -v apt-get >/dev/null || die "Dieses Skript braucht Debian, Ubuntu oder Raspberry Pi OS."
# Nicht direkt auf dem Proxmox-Host installieren – dafür gibt es das LXC-Skript
if { command -v pveversion >/dev/null || [ -d /etc/pve ]; } && [ -z "${TAGWERK_ALLOW_PVE:-}" ]; then
  die "Das ist ein Proxmox-Host. Bitte nicht hier installieren, sondern einen Container anlegen lassen:
     bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/${REPO}/main/install/proxmox-lxc.sh)\""
fi

UPDATE=0; [ -x "$APP_DIR/venv/bin/tagwerk-server" ] && UPDATE=1
# vorhandenen Port beibehalten
if [ -f "$UNIT" ] && [ -z "${TW_PORT:-}" ]; then TW_PORT=$(grep -oP 'TAGWERK_PORT=\K[0-9]+' "$UNIT" || true); fi
if [ -f "$UNIT" ] && [ -z "${TW_TLS:-}" ]; then TW_TLS=$(grep -oP 'TAGWERK_TLS=\K[01]' "$UNIT" || true); fi
# Kanal: main = stabile Releases, nightly = Testversionen (wie bei der App)
if [ -f "$UNIT" ] && [ -z "${TAGWERK_CHANNEL:-}" ]; then TAGWERK_CHANNEL=$(grep -oP 'TAGWERK_CHANNEL=\K[a-z]+' "$UNIT" || true); fi
TW_CHANNEL="${TAGWERK_CHANNEL:-main}"
case "$TW_CHANNEL" in main|nightly) ;; *) die "Unbekannter Kanal: $TW_CHANNEL (main oder nightly)";; esac
TW_PORT="${TW_PORT:-5232}"; TW_TLS="${TW_TLS:-1}"
TW_ADMIN="${TW_ADMIN:-}"; TW_PASS="${TW_PASS:-}"; TW_TS="${TW_TS:-no}"; TW_TSKEY="${TW_TSKEY:-}"
TW_HOSTNAME="${TW_HOSTNAME:-$(hostname)}"

TW_IMAGE="${TW_IMAGE:-}"; TW_WHEEL="${TW_WHEEL:-}"
INTERACTIVE=1
{ [ -z "${NONINTERACTIVE:-}" ] && [ -z "$TW_IMAGE" ] && [ -t 0 ] && [ -t 1 ]; } || INTERACTIVE=0

# ---------- Fragen beim Erstinstallieren ----------
if [ "$INTERACTIVE" = 1 ] && [ "$UPDATE" = 0 ]; then
  command -v whiptail >/dev/null || apt-get install -y -qq whiptail >/dev/null
  BT="Tagwerk Server – Installation"; W=72
  a_in(){ whiptail --backtitle "$BT" --title "$1" --inputbox "$2" 12 $W "$3" 3>&1 1>&2 2>&3 || die "Abgebrochen."; }
  a_pw(){ whiptail --backtitle "$BT" --title "$1" --passwordbox "$2" 12 $W 3>&1 1>&2 2>&3 || die "Abgebrochen."; }
  a_yn(){ whiptail --backtitle "$BT" --title "$1" --yes-button "Ja" --no-button "Nein" ${3:+--defaultno} --yesno "$2" 12 $W; }
  if whiptail --backtitle "$BT" --title "Tagwerk Server" --yes-button "Standard" --no-button "Anpassen" \
      --yesno "Mit Standard-Einstellungen installieren?\n\nStabile Version · Port $TW_PORT · HTTPS · Administrator später im Browser · ohne VPN" 12 $W; then :; else
    TW_CHANNEL=$(whiptail --backtitle "$BT" --title "Version" --default-item "$TW_CHANNEL" --menu "Welche Version soll installiert werden?" 14 $W 2 \
      main "Stabil (empfohlen)" nightly "Nightly – neueste Testversion" 3>&1 1>&2 2>&3) || die "Abgebrochen."
    TW_PORT=$(a_in "Port" "Port des Servers:" "$TW_PORT"); [[ "$TW_PORT" =~ ^[0-9]+$ ]] || die "Ungültiger Port."
    if a_yn "HTTPS" "HTTPS mit selbst erstelltem Zertifikat einschalten? (empfohlen)"; then TW_TLS=1; else TW_TLS=0; fi
    if a_yn "Administrator" "Administrator jetzt hier anlegen?\n\nNein = später im Browser mit dem Einrichtungscode."; then
      TW_ADMIN=$(a_in "Administrator" "Benutzername (Kleinbuchstaben):" "admin")
      TW_PASS=$(a_pw "Administrator" "Passwort (mind. 8 Zeichen):")
      [ "$TW_PASS" = "$(a_pw "Administrator" "Passwort wiederholen:")" ] || die "Die Passwörter stimmen nicht überein."
    fi
    if a_yn "Tailscale (VPN)" "Tailscale installieren – sicherer Zugriff von unterwegs ohne Portfreigabe?" no; then
      TW_TS=yes; TW_TSKEY=$(a_in "Tailscale" "Auth-Key (tskey-…) oder leer lassen und später über den Link anmelden:" "")
    fi
  fi
fi

# ---------- Installation ----------
export DEBIAN_FRONTEND=noninteractive
msg_info "Installiere Pakete"
apt-get update -qq
apt-get install -y -qq python3 python3-venv openssl ca-certificates curl >/dev/null
msg_ok "Pakete installiert"

id tagwerk >/dev/null 2>&1 || useradd --system --home "$DATA_DIR" --shell /usr/sbin/nologin tagwerk
mkdir -p "$APP_DIR" "$DATA_DIR"; chown tagwerk:tagwerk "$DATA_DIR"; chmod 750 "$DATA_DIR"

if [ "$UPDATE" = 1 ]; then msg_info "Aktualisiere Tagwerk Server"; else msg_info "Installiere Tagwerk Server"; fi
[ -d "$APP_DIR/venv" ] || python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install -q --upgrade pip
# Paket aus dem passenden GitHub-Release (stabil oder Nightly); notfalls direkt vom Branch
release_wheel(){
  curl -fsSL --connect-timeout 10 --max-time 30 "https://api.github.com/repos/${REPO}/releases?per_page=30" 2>/dev/null | python3 -c '
import json, sys
ch = sys.argv[1]
try:
    rels = json.load(sys.stdin)
except Exception:
    sys.exit(0)
for r in rels:
    t = r.get("tag_name", "")
    if r.get("draft") or (ch == "main" and (r.get("prerelease") or not t.startswith("v"))) or (ch == "nightly" and not t.startswith("nightly-")):
        continue
    for a in r.get("assets", []):
        if a["name"].endswith(".whl"):
            print(a["browser_download_url"]); sys.exit(0)
' "$1" || true; }
if [ -n "$TW_WHEEL" ]; then WHL="$TW_WHEEL"; else WHL=$(release_wheel "$TW_CHANNEL"); fi
if [ -n "$WHL" ]; then
  "$APP_DIR/venv/bin/pip" install -q --upgrade "$WHL"
  "$APP_DIR/venv/bin/pip" install -q --force-reinstall --no-deps "$WHL"
else
  printf '   (kein Release gefunden – installiere direkt vom Branch %s)\n' "$TW_CHANNEL"
  "$APP_DIR/venv/bin/pip" install -q --upgrade "https://github.com/${REPO}/archive/refs/heads/${TW_CHANNEL}.tar.gz"
fi
VER=$("$APP_DIR/venv/bin/python" -c 'import tagwerk_server as t;print(t.__version__+(" (Nightly)" if getattr(t,"__channel__","")=="nightly" else ""))')
msg_ok "Tagwerk Server $VER"

cat >"$UNIT" <<EOF
[Unit]
Description=Tagwerk Server (Kalender, Aufgaben, Kontakte)
After=network-online.target
Wants=network-online.target

[Service]
User=tagwerk
Group=tagwerk
Environment=TAGWERK_DATA=${DATA_DIR}
Environment=TAGWERK_PORT=${TW_PORT}
Environment=TAGWERK_TLS=${TW_TLS}
Environment=TAGWERK_CHANNEL=${TW_CHANNEL}
ExecStart=${APP_DIR}/venv/bin/tagwerk-server
Restart=on-failure
RestartSec=3
AmbientCapabilities=$([ "$TW_PORT" -lt 1024 ] && echo CAP_NET_BIND_SERVICE)
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=${DATA_DIR}
PrivateTmp=true

[Install]
WantedBy=multi-user.target
EOF

cat >/usr/local/bin/tagwerk-update <<EOF
#!/usr/bin/env bash
# Tagwerk Server aktualisieren (Daten bleiben erhalten)
set -e
T=\$(mktemp)
curl -fsSL --retry 3 -o "\$T" https://raw.githubusercontent.com/${REPO}/${TW_CHANNEL}/install/install-debian.sh
NONINTERACTIVE=1 TAGWERK_REPO='${REPO}' bash "\$T"; rc=\$?; rm -f "\$T"; exit \$rc
EOF
chmod +x /usr/local/bin/tagwerk-update
cat >/usr/local/bin/tagwerk-uninstall <<EOF
#!/usr/bin/env bash
# Tagwerk Server deinstallieren (fragt, ob die Daten bleiben sollen)
T=\$(mktemp); curl -fsSL --retry 3 -o "\$T" https://raw.githubusercontent.com/${REPO}/${TW_CHANNEL}/install/uninstall.sh && bash "\$T"; rc=\$?; rm -f "\$T"; exit \$rc
EOF
chmod +x /usr/local/bin/tagwerk-uninstall
# wie bei den Proxmox-Community-Scripts: „update“ im Container
[ -e /usr/bin/update ] || ln -s /usr/local/bin/tagwerk-update /usr/bin/update

# Raspberry-Pi-Image: nur einrichten – Zertifikat, Schlüssel und Einrichtungscode entstehen beim ersten Start auf dem Pi
if [ -n "$TW_IMAGE" ]; then
  systemctl enable tagwerk-server >/dev/null 2>&1 || ln -sf "$UNIT" /etc/systemd/system/multi-user.target.wants/tagwerk-server.service
  msg_ok "Tagwerk Server $VER für das Image vorbereitet"
  exit 0
fi

as_tw(){ runuser -u tagwerk -- env TAGWERK_DATA="$DATA_DIR" TAGWERK_TLS="$TW_TLS" "$APP_DIR/venv/bin/tagwerk-server" "$@"; }
[ "$TW_TLS" = 1 ] && as_tw --print-fingerprint >/dev/null

if [ -n "$TW_ADMIN" ] && [ -n "$TW_PASS" ]; then
  if printf '%s\n' "$TW_PASS" | as_tw --add-user "$TW_ADMIN" --admin >/dev/null 2>&1; then msg_ok "Administrator „$TW_ADMIN“ angelegt"
  else printf '%s\n' "$TW_PASS" | as_tw --set-password "$TW_ADMIN" >/dev/null 2>&1 && msg_ok "Passwort für „$TW_ADMIN“ gesetzt" || die "Administrator konnte nicht angelegt werden."; fi
fi
TW_PASS=""

systemctl daemon-reload
systemctl enable -q tagwerk-server
systemctl restart tagwerk-server
msg_info "Warte auf den Start"
for _ in $(seq 1 30); do (exec 3<>/dev/tcp/127.0.0.1/"$TW_PORT") 2>/dev/null && break; sleep 1; done
systemctl is-active -q tagwerk-server || die "Der Dienst startet nicht – siehe: journalctl -u tagwerk-server"
msg_ok "Dienst läuft"

# ---------- Tailscale ----------
TS_URL=""
if [ "$TW_TS" = yes ]; then
  msg_info "Installiere Tailscale"
  [ -c /dev/net/tun ] || die "/dev/net/tun fehlt – im Proxmox-LXC muss TUN freigegeben sein (macht das Proxmox-Skript automatisch)."
  command -v tailscale >/dev/null || curl -fsSL https://tailscale.com/install.sh | sh >/dev/null 2>&1
  systemctl enable -q --now tailscaled
  if [ -n "$TW_TSKEY" ]; then
    tailscale up --authkey="$TW_TSKEY" --hostname="$TW_HOSTNAME" --accept-dns=false >/dev/null && msg_ok "Tailscale verbunden"
  else
    nohup tailscale up --hostname="$TW_HOSTNAME" --accept-dns=false >/tmp/tailscale-up.log 2>&1 &
    for _ in $(seq 1 20); do TS_URL=$(grep -oE 'https://login\.tailscale\.com/[^ ]+' /tmp/tailscale-up.log | head -1 || true); [ -n "$TS_URL" ] && break; sleep 1; done
    msg_ok "Tailscale installiert"
  fi
fi

# ---------- Ergebnis ----------
SCHEME=$([ "$TW_TLS" = 1 ] && echo https || echo http)
IP=$(hostname -I 2>/dev/null | awk '{print $1}')
TSIP=$(command -v tailscale >/dev/null && tailscale ip -4 2>/dev/null | head -1 || true)
TOKEN=$(as_tw --print-token 2>/dev/null || true)
FP=$([ "$TW_TLS" = 1 ] && as_tw --print-fingerprint 2>/dev/null || true)

echo
printf '  %s%sTagwerk Server %s läuft.%s\n\n' "$BOLD" "$GN" "$VER" "$CL"
printf '  %sVerwaltung:%s   %s://%s:%s/admin/\n' "$BOLD" "$CL" "$SCHEME" "${IP:-<IP>}" "$TW_PORT"
[ -n "$TSIP" ] && printf '  %svon unterwegs:%s %s://%s:%s  (Tailscale)\n' "$BOLD" "$CL" "$SCHEME" "$TSIP" "$TW_PORT"
[ -n "$TS_URL" ] && printf '  %sTailscale anmelden:%s %s\n' "$BOLD" "$CL" "$TS_URL"
if [ -n "$TOKEN" ]; then printf '  %sEinrichtungscode:%s %s  (im Browser eingeben)\n' "$BOLD" "$CL" "$TOKEN"
elif [ -n "$TW_ADMIN" ]; then printf '  %sAnmelden mit:%s  %s\n' "$BOLD" "$CL" "$TW_ADMIN"; fi
[ -n "$FP" ] && printf '  %sZertifikat:%s   %s\n' "$BOLD" "$CL" "$FP"
printf '  %sIn der App:%s   CalDAV-Konto verbinden → %s://%s:%s\n' "$BOLD" "$CL" "$SCHEME" "${TSIP:-${IP:-<IP>}}" "$TW_PORT"
printf '  %sUpdate:%s       update   (Kanal: %s – wechseln: TAGWERK_CHANNEL=%s update)\n\n' "$BOLD" "$CL" "$TW_CHANNEL" "$([ "$TW_CHANNEL" = main ] && echo nightly || echo main)"

cat >/etc/motd <<EOF

  Tagwerk Server ${VER}
  Verwaltung: ${SCHEME}://${IP:-<IP>}:${TW_PORT}/admin/${TSIP:+
  Tailscale:  ${SCHEME}://${TSIP}:${TW_PORT}}${TOKEN:+
  Einrichtungscode: ${TOKEN}}
  Update: update  (oder tagwerk-update)

EOF
