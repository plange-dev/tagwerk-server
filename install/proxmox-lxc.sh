#!/usr/bin/env bash
# Tagwerk Server als LXC-Container auf Proxmox VE anlegen.
# Auf dem Proxmox-Host (Shell als root) ausführen:
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/plange-dev/tagwerk-server/main/install/proxmox-lxc.sh)"
# Einstellungen lassen sich per Umgebungsvariable vorgeben, z. B.:
#   CTID=150 RAM=512 BRIDGE=vmbr1 IP=192.168.1.50/24 GW=192.168.1.1 bash -c "$(curl …)"
set -euo pipefail

REPO="${TAGWERK_REPO:-plange-dev/tagwerk-server}"
REF="${TAGWERK_REF:-main}"

say(){ printf '\033[1;38;5;166m▸\033[0m %s\n' "$*"; }
die(){ printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

command -v pct >/dev/null && command -v pveam >/dev/null || die "Das ist kein Proxmox-Host (pct/pveam fehlen)."
[ "$(id -u)" = 0 ] || die "Bitte als root ausführen."

CTID="${CTID:-$(pvesh get /cluster/nextid)}"
HOSTNAME="${HOSTNAME_CT:-tagwerk}"
RAM="${RAM:-512}"
CORES="${CORES:-1}"
DISK="${DISK:-4}"
BRIDGE="${BRIDGE:-vmbr0}"
IP="${IP:-dhcp}"
GW="${GW:-}"
TPL_STORAGE="${TPL_STORAGE:-local}"
if [ -z "${STORAGE:-}" ]; then
  STORAGE=$(pvesm status -content rootdir 2>/dev/null | awk 'NR>1 && $3=="active"{print $1; exit}')
  [ -n "$STORAGE" ] || die "Kein Speicher für Container gefunden – bitte STORAGE=… angeben."
fi

echo
printf '\033[1m  Tagwerk Server – Proxmox-LXC\033[0m\n'
echo "  Container-ID: $CTID   Name: $HOSTNAME"
echo "  CPU: $CORES   RAM: ${RAM} MB   Disk: ${DISK} GB auf $STORAGE"
echo "  Netz: $BRIDGE, IP: $IP${GW:+, Gateway: $GW}"
echo
if [ -t 0 ] && [ -z "${YES:-}" ]; then
  read -r -p "  Mit diesen Einstellungen anlegen? [J/n] " a
  case "${a:-j}" in j|J|y|Y|ja|Ja) ;; *) die "Abgebrochen.";; esac
fi

say "Debian-Vorlage suchen …"
pveam update >/dev/null 2>&1 || true
TPL=$(pveam available --section system | awk '{print $2}' | grep -E '^debian-12-standard_.*_amd64\.tar\.(zst|gz|xz)$' | sort -V | tail -1)
[ -n "$TPL" ] || die "Keine Debian-12-Vorlage gefunden."
if ! pveam list "$TPL_STORAGE" | grep -q "$TPL"; then
  say "Lade $TPL …"
  pveam download "$TPL_STORAGE" "$TPL" >/dev/null
fi

NET="name=eth0,bridge=${BRIDGE},ip=${IP}"
[ -n "$GW" ] && NET="${NET},gw=${GW}"

say "Container $CTID anlegen …"
pct create "$CTID" "${TPL_STORAGE}:vztmpl/${TPL}" \
  --hostname "$HOSTNAME" --cores "$CORES" --memory "$RAM" --swap 256 \
  --rootfs "${STORAGE}:${DISK}" --net0 "$NET" \
  --unprivileged 1 --features nesting=1 --onboot 1 \
  --description "Tagwerk Server – Kalender, Aufgaben und Kontakte. https://github.com/${REPO}" >/dev/null
pct start "$CTID"

say "Warte auf Netzwerk …"
for _ in $(seq 1 60); do
  pct exec "$CTID" -- getent hosts github.com >/dev/null 2>&1 && break
  sleep 2
done
pct exec "$CTID" -- getent hosts github.com >/dev/null 2>&1 || die "Der Container hat kein Internet – Netz-Einstellungen prüfen (BRIDGE/IP/GW)."

say "Tagwerk Server im Container installieren …"
pct exec "$CTID" -- bash -c "apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl ca-certificates >/dev/null"
pct exec "$CTID" -- bash -c "TAGWERK_REPO='${REPO}' TAGWERK_REF='${REF}' bash -c \"\$(curl -fsSL https://raw.githubusercontent.com/${REPO}/${REF}/install/install-debian.sh)\""

echo
echo "  Fertig. Container $CTID ($HOSTNAME) startet künftig automatisch mit."
echo "  Update später: pct exec $CTID -- tagwerk-update"
echo "  Backups: einfach mit dem Proxmox-Backup des Containers."
echo
