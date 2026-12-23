#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
#  Tagwerk Server – Proxmox VE LXC
#  Auf dem Proxmox-Host (Shell als root) ausführen:
#    bash -c "$(curl -fsSL https://raw.githubusercontent.com/plange-dev/tagwerk-server/main/install/proxmox-lxc.sh)"
#
#  Ohne Rückfragen (z. B. für Automatisierung):
#    MODE=default YES=1 bash -c "$(curl -fsSL …/proxmox-lxc.sh)"
#  Alle Werte lassen sich per Variable vorgeben: OS (debian|ubuntu) CTID HN CT_TYPE PW DISK CORES RAM STORAGE TPL_STORAGE
#  BRIDGE IP GW VLAN MTU DNS SD MAC SSH TAGS ONBOOT · TAGWERK_CHANNEL (main|nightly) TW_PORT TW_TLS TW_ADMIN TW_PASS TW_TS TW_TSKEY
# ─────────────────────────────────────────────────────────────────────────────
set -Eeuo pipefail

APP="Tagwerk Server"
REPO="${TAGWERK_REPO:-plange-dev/tagwerk-server}"
REF="${TAGWERK_REF:-main}"
RAW="https://raw.githubusercontent.com/${REPO}/${REF}"

# ---------- Darstellung ----------
CL=$'\033[m'; BOLD=$'\033[1m'; OR=$'\033[38;5;166m'; GN=$'\033[1;92m'; RD=$'\033[01;31m'; DIM=$'\033[2m'
msg_info(){ printf ' %s⏳%s %s…\n' "$OR" "$CL" "$*"; }
msg_ok(){ printf ' %s✔%s  %s\n' "$GN" "$CL" "$*"; }
msg_err(){ printf ' %s✖%s  %s\n' "$RD" "$CL" "$*" >&2; }
die(){ msg_err "$*"; exit 1; }
trap 'msg_err "Abbruch in Zeile $LINENO: $BASH_COMMAND"' ERR

header(){
  clear 2>/dev/null || true
  cat <<EOF
${OR}  _____             __        __        _
 |_   _|_ _  __ _   \ \      / /__ _ __| | __
   | |/ _\` |/ _\` |___\ \ /\ / / _ \ '__| |/ /
   | | (_| | (_| |____\ V  V /  __/ |  |   <
   |_|\__,_|\__, |     \_/\_/ \___|_|  |_|\_\\
            |___/     ${CL}${BOLD}Server – Proxmox LXC${CL}
  ${DIM}Kalender, Aufgaben und Kontakte selbst hosten · github.com/${REPO}${CL}

EOF
}

INTERACTIVE=1
{ [ -t 0 ] && [ -t 1 ] && command -v whiptail >/dev/null; } || INTERACTIVE=0
[ -n "${YES:-}" ] && INTERACTIVE=0
BT="Tagwerk Server – Proxmox LXC"
W=72

# whiptail-Helfer: bei „Abbrechen“ wird das Skript beendet
ask_input(){ # Titel Text Standard
  local v; v=$(whiptail --backtitle "$BT" --title "$1" --inputbox "$2" 12 $W "$3" 3>&1 1>&2 2>&3) || die "Abgebrochen."; printf '%s' "$v"; }
ask_pass(){
  local v; v=$(whiptail --backtitle "$BT" --title "$1" --passwordbox "$2" 12 $W 3>&1 1>&2 2>&3) || die "Abgebrochen."; printf '%s' "$v"; }
ask_yesno(){ # Titel Text [default no]
  if [ "${3:-}" = no ]; then whiptail --backtitle "$BT" --title "$1" --defaultno --yes-button "Ja" --no-button "Nein" --yesno "$2" 12 $W; else whiptail --backtitle "$BT" --title "$1" --yes-button "Ja" --no-button "Nein" --yesno "$2" 12 $W; fi; }
ask_menu(){ # Titel Text Standard tag beschr …
  local t=$1 x=$2 d=$3; shift 3; local v
  v=$(whiptail --backtitle "$BT" --title "$t" --default-item "$d" --menu "$x" 18 $W 8 "$@" 3>&1 1>&2 2>&3) || die "Abgebrochen."; printf '%s' "$v"; }

# ---------- Prüfungen ----------
header
command -v pct >/dev/null && command -v pveam >/dev/null || die "Das ist kein Proxmox-Host (pct/pveam fehlen)."
[ "$(id -u)" = 0 ] || die "Bitte als root ausführen."
PVE_VER=$(pveversion 2>/dev/null | grep -oE 'pve-manager/[0-9]+' | cut -d/ -f2 || echo 0)
[ "${PVE_VER:-0}" -ge 8 ] || die "Proxmox VE 8 oder neuer wird benötigt (gefunden: $(pveversion 2>/dev/null || echo unbekannt))."
case "$(dpkg --print-architecture 2>/dev/null || uname -m)" in amd64|x86_64) ARCH=amd64;; arm64|aarch64) ARCH=arm64;; *) die "Nicht unterstützte Architektur.";; esac

# ---------- Standardwerte ----------
CTID="${CTID:-$(pvesh get /cluster/nextid)}"
HN="${HN:-tagwerk}"
CT_TYPE="${CT_TYPE:-1}"          # 1 = unprivilegiert
PW="${PW:-}"                     # leer = automatische Anmeldung an der Konsole
DISK="${DISK:-4}"; CORES="${CORES:-1}"; RAM="${RAM:-512}"
BRIDGE="${BRIDGE:-vmbr0}"; IP="${IP:-dhcp}"; GW="${GW:-}"; VLAN="${VLAN:-}"; MTU="${MTU:-}"
DNS="${DNS:-}"; SD="${SD:-}"; MAC="${MAC:-}"
SSH="${SSH:-no}"; TAGS="${TAGS:-tagwerk;kalender}"; ONBOOT="${ONBOOT:-1}"
TW_PORT="${TW_PORT:-5232}"; TW_TLS="${TW_TLS:-1}"
TW_CHANNEL="${TAGWERK_CHANNEL:-main}"
TW_ADMIN="${TW_ADMIN:-}"; TW_PASS="${TW_PASS:-}"
TW_TS="${TW_TS:-no}"; TW_TSKEY="${TW_TSKEY:-}"

STORES=$(pvesm status -content rootdir 2>/dev/null | awk 'NR>1 && $3=="active"{print $1"|"$2"|"int($6/1048576)}')
TSTORES=$(pvesm status -content vztmpl 2>/dev/null | awk 'NR>1 && $3=="active"{print $1"|"$2"|"int($6/1048576)}')
[ -n "$STORES" ] || die "Kein aktiver Speicher für Container gefunden."
[ -n "$TSTORES" ] || die "Kein aktiver Speicher für Vorlagen (vztmpl) gefunden."
STORAGE="${STORAGE:-$(echo "$STORES" | head -1 | cut -d'|' -f1)}"
TPL_STORAGE="${TPL_STORAGE:-$(grep -m1 '^local|' <<<"$TSTORES" | cut -d'|' -f1 || true)}"
TPL_STORAGE="${TPL_STORAGE:-$(echo "$TSTORES" | head -1 | cut -d'|' -f1)}"

# ---------- Betriebssystem: neueste Debian- bzw. Ubuntu-Vorlage ----------
msg_info "Prüfe verfügbare Vorlagen"
pveam update >/dev/null 2>&1 || true
AVAIL=$( { pveam available --section system 2>/dev/null | awk '{print $2}'; pveam list "$TPL_STORAGE" 2>/dev/null | awk 'NR>1{print $1}' | sed 's#.*/##'; } | sort -u)
latest_tpl(){ # debian|ubuntu
  echo "$AVAIL" | grep -E "^$1-[0-9.]+-standard_[^ ]*_${ARCH}\.tar\.(zst|gz|xz)$" | sort -V | tail -1 || true; }
tpl_label(){ # Vorlagenname -> "Debian 13.1" / "Ubuntu 25.04"
  local n=$1 os ver; os=${n%%-*}; ver=$(echo "$n" | sed -E 's/^[a-z]+-[0-9.]+-standard_([0-9.]+).*/\1/')
  case "$os" in debian) echo "Debian $ver";; ubuntu) echo "Ubuntu $ver LTS";; *) echo "$n";; esac; }
# Ubuntu: nur LTS-Versionen (Jahr gerade, Monat 04 – z. B. 24.04, 26.04)
latest_ubuntu_lts(){
  echo "$AVAIL" | grep -E "^ubuntu-[0-9]{2}\.04-standard_[^ ]*_${ARCH}\.tar\.(zst|gz|xz)$" \
    | awk -F'[-.]' '($2 % 2) == 0' | sort -V | tail -1 || true; }
DEB_TPL=$(latest_tpl debian); UBU_TPL=$(latest_ubuntu_lts)
[ -n "$DEB_TPL$UBU_TPL" ] || die "Weder Debian- noch Ubuntu-Vorlage gefunden (pveam available)."
OS="${OS:-debian}"
[ "$OS" = debian ] && [ -z "$DEB_TPL" ] && OS=ubuntu
[ "$OS" = ubuntu ] && [ -z "$UBU_TPL" ] && OS=debian
msg_ok "Vorlagen: ${DEB_TPL:+$(tpl_label "$DEB_TPL")}${DEB_TPL:+${UBU_TPL:+ · }}${UBU_TPL:+$(tpl_label "$UBU_TPL")}"

choose_os(){
  local args=()
  [ -n "$DEB_TPL" ] && args+=(debian "$(tpl_label "$DEB_TPL") – neueste Debian-Version (empfohlen)")
  [ -n "$UBU_TPL" ] && args+=(ubuntu "$(tpl_label "$UBU_TPL") – neueste Ubuntu-LTS-Version")
  [ ${#args[@]} -le 2 ] && return
  OS=$(ask_menu "Betriebssystem" "Welches System soll im Container laufen?" "$OS" "${args[@]}")
}

# Befehle im Container – mit neutraler Spracheinstellung (sonst Locale-Warnungen vom Host)
ct(){ pct exec "$CTID" -- env LANG=C.UTF-8 LC_ALL=C.UTF-8 LANGUAGE= "$@"; }

pick_storage(){ # Liste Titel Standard
  local list=$1 title=$2 def=$3 args=()
  [ "$(echo "$list" | wc -l)" -le 1 ] && { echo "$def"; return; }
  while IFS='|' read -r n t free; do args+=("$n" "$(printf '%-8s %6s GB frei' "$t" "$free")"); done <<<"$list"
  ask_menu "$title" "Wo soll gespeichert werden?" "$def" "${args[@]}"
}

# ---------- Einstellungen: Container ----------
container_settings(){
  CTID=$(ask_input "Container-ID" "ID des neuen Containers:" "$CTID")
  pct status "$CTID" >/dev/null 2>&1 && die "Die ID $CTID ist schon vergeben."
  HN=$(ask_input "Hostname" "Name des Containers (Kleinbuchstaben, Ziffern, Bindestrich):" "$HN")
  [[ "$HN" =~ ^[a-z0-9][a-z0-9-]{0,62}$ ]] || die "Ungültiger Hostname."
  CT_TYPE=$(ask_menu "Container-Typ" "Unprivilegiert ist sicherer und für Tagwerk ausreichend." "$CT_TYPE" 1 "Unprivilegiert (empfohlen)" 0 "Privilegiert")
  PW=$(ask_pass "Root-Passwort" "Root-Passwort für den Container.\nLeer lassen = automatische Anmeldung an der Proxmox-Konsole, kein Passwort-Login per SSH.")
  if [ -n "$PW" ]; then
    local pw2; pw2=$(ask_pass "Root-Passwort" "Passwort wiederholen:")
    [ "$PW" = "$pw2" ] || die "Die Passwörter stimmen nicht überein."
  fi
  DISK=$(ask_input "Festplatte" "Größe in GB:" "$DISK");   [[ "$DISK" =~ ^[0-9]+$ ]] || die "Ungültige Größe."
  CORES=$(ask_input "CPU" "Anzahl CPU-Kerne:" "$CORES"); [[ "$CORES" =~ ^[0-9]+$ ]] || die "Ungültige Zahl."
  RAM=$(ask_input "Arbeitsspeicher" "RAM in MB (Tagwerk braucht ca. 80 MB, 256–512 MB sind bequem):" "$RAM"); [[ "$RAM" =~ ^[0-9]+$ ]] || die "Ungültige Zahl."
  STORAGE=$(pick_storage "$STORES" "Speicher für den Container" "$STORAGE")
  TPL_STORAGE=$(pick_storage "$TSTORES" "Speicher für die Vorlage" "$TPL_STORAGE")
}

# ---------- Einstellungen: Netzwerk ----------
network_settings(){
  BRIDGE=$(ask_input "Netzwerk-Bridge" "Bridge (z. B. vmbr0):" "$BRIDGE")
  if [ "$(ask_menu "IPv4" "Wie bekommt der Container seine Adresse?" "$([ "$IP" = dhcp ] && echo dhcp || echo static)" dhcp "Automatisch (DHCP)" static "Feste IP-Adresse")" = static ]; then
    IP=$(ask_input "Feste IP" "IP-Adresse mit Präfix, z. B. 192.168.1.50/24:" "$([ "$IP" = dhcp ] && echo "" || echo "$IP")")
    [[ "$IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}/[0-9]{1,2}$ ]] || die "Ungültige IP-Adresse (Format 192.168.1.50/24)."
    GW=$(ask_input "Gateway" "Gateway, z. B. 192.168.1.1:" "$GW")
    [[ "$GW" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || die "Ungültiges Gateway."
  else IP=dhcp; GW=""; fi
  VLAN=$(ask_input "VLAN" "VLAN-Tag (leer = keins):" "$VLAN")
  MTU=$(ask_input "MTU" "MTU (leer = Standard):" "$MTU")
  DNS=$(ask_input "DNS-Server" "DNS-Server (leer = vom Proxmox-Host):" "$DNS")
  SD=$(ask_input "DNS-Suchdomain" "Suchdomain (leer = vom Proxmox-Host):" "$SD")
  MAC=$(ask_input "MAC-Adresse" "Feste MAC-Adresse (leer = automatisch):" "$MAC")
  if [ -n "$PW" ] && ask_yesno "SSH" "Root-Anmeldung per SSH mit Passwort erlauben?" no; then SSH=yes; else SSH=no; fi
  TAGS=$(ask_input "Tags" "Proxmox-Tags (mit ; getrennt):" "$TAGS")
  if ask_yesno "Autostart" "Container beim Start von Proxmox automatisch starten?"; then ONBOOT=1; else ONBOOT=0; fi
}

# ---------- Einstellungen: Tagwerk ----------
tagwerk_settings(){
  TW_CHANNEL=$(ask_menu "Tagwerk – Version" "Welche Version soll installiert werden?" "$TW_CHANNEL" main "Stabil (empfohlen)" nightly "Nightly – neueste Testversion")
  TW_PORT=$(ask_input "Tagwerk – Port" "Port des Servers:" "$TW_PORT"); [[ "$TW_PORT" =~ ^[0-9]+$ ]] || die "Ungültiger Port."
  if ask_yesno "Tagwerk – HTTPS" "HTTPS mit selbst erstelltem Zertifikat einschalten?\n\nEmpfohlen. Nur ausschalten, wenn ein Reverse-Proxy davor die Verschlüsselung übernimmt."; then TW_TLS=1; else TW_TLS=0; fi
  if ask_yesno "Tagwerk – Administrator" "Administrator jetzt hier im Terminal anlegen?\n\nNein = später im Browser mit dem Einrichtungscode."; then
    TW_ADMIN=$(ask_input "Administrator" "Benutzername (Kleinbuchstaben):" "${TW_ADMIN:-admin}")
    [[ "$TW_ADMIN" =~ ^[a-z0-9][a-z0-9._-]{0,31}$ ]] || die "Ungültiger Benutzername."
    TW_PASS=$(ask_pass "Administrator" "Passwort (mind. 8 Zeichen):")
    [ ${#TW_PASS} -ge 8 ] || die "Das Passwort muss mindestens 8 Zeichen haben."
    local p2; p2=$(ask_pass "Administrator" "Passwort wiederholen:")
    [ "$TW_PASS" = "$p2" ] || die "Die Passwörter stimmen nicht überein."
  else TW_ADMIN=""; TW_PASS=""; fi
  if ask_yesno "Tagwerk – Tailscale (VPN)" "Tailscale installieren?\n\nDamit erreichst du den Server sicher von unterwegs – ohne Portfreigabe am Router. Du brauchst ein (kostenloses) Tailscale-Konto." no; then
    TW_TS=yes
    TW_TSKEY=$(ask_input "Tailscale" "Auth-Key (tskey-…) eintragen – oder leer lassen und später über den angezeigten Link anmelden:" "$TW_TSKEY")
  else TW_TS=no; TW_TSKEY=""; fi
}

summary(){
  local s
  s="System: $OS_LABEL\n\nContainer\n  ID: $CTID   Name: $HN   Typ: $([ "$CT_TYPE" = 1 ] && echo unprivilegiert || echo privilegiert)\n"
  s+="  CPU: $CORES   RAM: $RAM MB   Disk: $DISK GB ($STORAGE)\n"
  s+="  Root: $([ -n "$PW" ] && echo "Passwort gesetzt$([ "$SSH" = yes ] && echo ", SSH erlaubt")" || echo "automatische Konsolen-Anmeldung")\n\n"
  s+="Netzwerk\n  $BRIDGE · IP: $IP${GW:+ · GW $GW}${VLAN:+ · VLAN $VLAN}${MTU:+ · MTU $MTU}\n"
  s+="  DNS: ${DNS:-Host}${SD:+ · $SD}   Autostart: $([ "$ONBOOT" = 1 ] && echo ja || echo nein)\n\n"
  s+="Tagwerk\n  Version: $([ "$TW_CHANNEL" = nightly ] && echo "Nightly (Testversion)" || echo stabil) · Port $TW_PORT · $([ "$TW_TLS" = 1 ] && echo HTTPS || echo "HTTP (ohne Verschlüsselung)")\n"
  s+="  Admin: $([ -n "$TW_ADMIN" ] && echo "$TW_ADMIN (wird angelegt)" || echo "später im Browser")\n"
  s+="  Tailscale: $([ "$TW_TS" = yes ] && echo "ja${TW_TSKEY:+ (mit Auth-Key)}" || echo nein)"
  whiptail --backtitle "$BT" --title "Zusammenfassung" --yes-button "Anlegen" --no-button "Abbrechen" --yesno "$s" 22 $W || die "Abgebrochen."
}

# ---------- Ablauf ----------
MODE="${MODE:-}"
if [ "$INTERACTIVE" = 1 ] && [ -z "$MODE" ]; then
  MODE=$(ask_menu "$APP" "Wie möchtest du installieren?\n\nStandard: $(tpl_label "${DEB_TPL:-$UBU_TPL}") · $CORES CPU · $RAM MB RAM · $DISK GB · DHCP auf $BRIDGE\nDas Betriebssystem (Debian oder Ubuntu) wählst du im nächsten Schritt." default \
    default "Standard-Einstellungen" \
    tagwerk "Standard + Tagwerk-Einstellungen (Port, Admin, VPN)" \
    advanced "Erweitert – alles selbst einstellen")
fi
MODE="${MODE:-default}"
[ "$INTERACTIVE" = 1 ] && choose_os
TPL=$([ "$OS" = ubuntu ] && echo "$UBU_TPL" || echo "$DEB_TPL")
OS_LABEL=$(tpl_label "$TPL")
case "$MODE" in
  advanced) container_settings; network_settings; tagwerk_settings;;
  tagwerk)  tagwerk_settings;;
  default)  ;;
  *) die "Unbekannter Modus: $MODE";;
esac
pct status "$CTID" >/dev/null 2>&1 && die "Die ID $CTID ist schon vergeben."
[ "$INTERACTIVE" = 1 ] && summary
header
printf '  %s%s%s\n' "$BOLD" "$OS_LABEL" "$CL"
printf '  %sID%s %s  %sName%s %s  %sCPU%s %s  %sRAM%s %s MB  %sDisk%s %s GB  %sIP%s %s\n\n' \
  "$BOLD" "$CL" "$CTID" "$BOLD" "$CL" "$HN" "$BOLD" "$CL" "$CORES" "$BOLD" "$CL" "$RAM" "$BOLD" "$CL" "$DISK" "$BOLD" "$CL" "$IP"

# ---------- Vorlage ----------
if ! grep -q "$TPL" <<<"$(pveam list "$TPL_STORAGE" 2>/dev/null)"; then
  msg_info "Lade $OS_LABEL ($TPL)"
  pveam download "$TPL_STORAGE" "$TPL" >/dev/null
fi
msg_ok "Vorlage: $OS_LABEL"

# ---------- Container anlegen ----------
NET="name=eth0,bridge=${BRIDGE},ip=${IP}"
[ -n "$GW" ]   && NET+=",gw=${GW}"
[ -n "$VLAN" ] && NET+=",tag=${VLAN}"
[ -n "$MTU" ]  && NET+=",mtu=${MTU}"
[ -n "$MAC" ]  && NET+=",hwaddr=${MAC}"
OPTS=(--hostname "$HN" --cores "$CORES" --memory "$RAM" --swap 256
      --rootfs "${STORAGE}:${DISK}" --net0 "$NET" --unprivileged "$CT_TYPE"
      --features "nesting=1" --onboot "$ONBOOT" --tags "$TAGS" --timezone host --ostype "$OS"
      --description "<b>Tagwerk Server</b><br>Kalender, Aufgaben und Kontakte.<br>Verwaltung: https://&lt;IP&gt;:${TW_PORT}/admin/<br><a href='https://github.com/${REPO}'>github.com/${REPO}</a>")
[ -n "$DNS" ] && OPTS+=(--nameserver "$DNS")
[ -n "$SD" ]  && OPTS+=(--searchdomain "$SD")
[ -n "$PW" ]  && OPTS+=(--password "$PW")

msg_info "Lege Container $CTID an"
pct create "$CTID" "${TPL_STORAGE}:vztmpl/${TPL}" "${OPTS[@]}" >/dev/null
if [ "$TW_TS" = yes ]; then
  # Tailscale braucht /dev/net/tun im Container
  cat >>"/etc/pve/lxc/${CTID}.conf" <<EOF
lxc.cgroup2.devices.allow: c 10:200 rwm
lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file
EOF
fi
msg_ok "Container $CTID angelegt"

msg_info "Starte Container"
pct start "$CTID"
for _ in $(seq 1 60); do ct getent hosts github.com >/dev/null 2>&1 && break; sleep 2; done
ct getent hosts github.com >/dev/null 2>&1 || die "Der Container hat kein Internet – Bridge, IP, Gateway und DNS prüfen."
msg_ok "Netzwerk bereit"

msg_info "Grundsystem einrichten"
ct bash -c "export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get -y -qq upgrade >/dev/null && apt-get install -y -qq curl ca-certificates sudo >/dev/null"
if [ -z "$PW" ]; then
  ct bash -c 'mkdir -p /etc/systemd/system/container-getty@1.service.d && cat >/etc/systemd/system/container-getty@1.service.d/override.conf <<EOF
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin root --noclear --keep-baud tty%I 115200,38400,9600 \$TERM
EOF
systemctl daemon-reload; systemctl restart container-getty@1.service || true'
fi
if [ "$SSH" = yes ]; then
  ct bash -c "sed -i 's/^#\?PermitRootLogin.*/PermitRootLogin yes/' /etc/ssh/sshd_config && systemctl restart ssh || true"
fi
msg_ok "Grundsystem bereit"

# Einstellungen sicher in den Container übergeben (nicht über die Kommandozeile)
ENVF=$(mktemp); chmod 600 "$ENVF"
{
  printf 'NONINTERACTIVE=1\nTAGWERK_REPO=%q\nTAGWERK_CHANNEL=%q\nTW_PORT=%q\nTW_TLS=%q\nTW_ADMIN=%q\nTW_TS=%q\nTW_TSKEY=%q\nTW_HOSTNAME=%q\n' \
    "$REPO" "$TW_CHANNEL" "$TW_PORT" "$TW_TLS" "$TW_ADMIN" "$TW_TS" "$TW_TSKEY" "$HN"
  printf 'TW_PASS=%q\n' "$TW_PASS"
} >"$ENVF"
pct push "$CTID" "$ENVF" /root/.tagwerk-setup.env --perms 600
rm -f "$ENVF"

msg_info "Lade Installationsskript"
DL="curl -fsSL --connect-timeout 10 --max-time 120 --retry 3 --retry-delay 2 -o /root/tagwerk-install.sh 'https://raw.githubusercontent.com/${REPO}/${TW_CHANNEL}/install/install-debian.sh'"
if ! ct bash -c "$DL && grep -q 'Tagwerk Server' /root/tagwerk-install.sh"; then
  msg_info "Erneuter Versuch nur über IPv4"
  ct bash -c "${DL/curl /curl -4 } && grep -q 'Tagwerk Server' /root/tagwerk-install.sh" \
    || die "Installationsskript konnte im Container nicht geladen werden. Test: pct exec $CTID -- curl -I https://raw.githubusercontent.com"
  ct bash -c "echo 'Acquire::ForceIPv4 \"true\";' >/etc/apt/apt.conf.d/99force-ipv4"
fi
msg_ok "Installationsskript geladen"
msg_info "Installiere Tagwerk Server"
ct bash -c "set -a; . /root/.tagwerk-setup.env; set +a; rm -f /root/.tagwerk-setup.env; bash /root/tagwerk-install.sh; rc=\$?; rm -f /root/tagwerk-install.sh; exit \$rc" \
  || die "Die Installation im Container ist fehlgeschlagen (siehe Meldungen oben). Erneut versuchen: pct exec $CTID -- bash -c \"\$(curl -fsSL ${RAW}/install/install-debian.sh)\""
ct systemctl is-active -q tagwerk-server || die "Der Dienst tagwerk-server läuft nicht – Logs: pct exec $CTID -- journalctl -u tagwerk-server -n 50"

echo
msg_ok "Fertig – Container $CTID ($HN) ist eingerichtet."
printf '  %sUpdate:%s  pct exec %s -- tagwerk-update   (oder im Container: update)\n' "$BOLD" "$CL" "$CTID"
printf '  %sBackup:%s  Proxmox-Backup des Containers\n\n' "$BOLD" "$CL"
