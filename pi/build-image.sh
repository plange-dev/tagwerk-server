#!/usr/bin/env bash
# Baut ein Raspberry-Pi-Image mit fertig installiertem Tagwerk Server.
#   sudo pi/build-image.sh <tagwerk_server-….whl> <kanal> <ausgabe.img.xz>
# Grundlage: aktuelles Raspberry Pi OS Lite (64 Bit). Läuft in GitHub Actions (x86 + QEMU).
set -Eeuo pipefail
WHL=$(readlink -f "$1"); CH="$2"; OUT="$3"
HERE=$(cd "$(dirname "$0")" && pwd)
WORK=$(mktemp -d); MNT="$WORK/root"; LOOP=""
cleanup(){ set +e; for m in boot/firmware dev/pts dev proc sys run; do mountpoint -q "$MNT/$m" && umount -l "$MNT/$m"; done; mountpoint -q "$MNT" && umount -l "$MNT"; [ -n "$LOOP" ] && losetup -d "$LOOP"; }
trap cleanup EXIT

echo "== Raspberry Pi OS Lite laden"
curl -fsSL --retry 3 -o "$WORK/os.img.xz" "${RASPIOS_URL:-https://downloads.raspberrypi.com/raspios_lite_arm64_latest}"
xz -d -T0 "$WORK/os.img.xz"; IMG="$WORK/os.img"

echo "== Platz schaffen (+768 MB)"
truncate -s +768M "$IMG"
parted -s "$IMG" resizepart 2 100%
LOOP=$(losetup -fP --show "$IMG")
e2fsck -fy "${LOOP}p2" >/dev/null || true
resize2fs "${LOOP}p2" >/dev/null

mkdir -p "$MNT"; mount "${LOOP}p2" "$MNT"
mkdir -p "$MNT/boot/firmware"; mount "${LOOP}p1" "$MNT/boot/firmware"
for m in dev dev/pts proc sys run; do mount --bind "/$m" "$MNT/$m"; done
mv "$MNT/etc/resolv.conf" "$MNT/etc/resolv.conf.tw" 2>/dev/null || true
cp /etc/resolv.conf "$MNT/etc/resolv.conf"
# während des Baus keine Dienste starten
printf '#!/bin/sh\nexit 101\n' > "$MNT/usr/sbin/policy-rc.d"; chmod +x "$MNT/usr/sbin/policy-rc.d"

echo "== Tagwerk Server installieren"
cp "$WHL" "$MNT/tmp/"; cp "$HERE/../install/install-debian.sh" "$MNT/tmp/install.sh"
chroot "$MNT" /usr/bin/env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root LANG=C.UTF-8 \
  NONINTERACTIVE=1 TW_IMAGE=1 TAGWERK_CHANNEL="$CH" TW_WHEEL="/tmp/$(basename "$WHL")" TAGWERK_ALLOW_PVE=1 \
  bash /tmp/install.sh
chroot "$MNT" apt-get install -y -qq avahi-daemon >/dev/null 2>&1 || true
install -m 755 "$HERE/tagwerk-firstboot.sh" "$MNT/usr/local/sbin/tagwerk-firstboot"
install -m 755 "$HERE/tagwerk-tailscale.sh" "$MNT/usr/local/sbin/tagwerk-tailscale"
install -m 644 "$HERE/tagwerk-firstboot.service" "$MNT/etc/systemd/system/tagwerk-firstboot.service"
ln -sf /etc/systemd/system/tagwerk-firstboot.service "$MNT/etc/systemd/system/multi-user.target.wants/tagwerk-firstboot.service"
# Name im Netz: tagwerk.local (der Raspberry Pi Imager kann ihn beim Schreiben ändern)
echo tagwerk > "$MNT/etc/hostname"
sed -i 's/\braspberrypi\b/tagwerk/g' "$MNT/etc/hosts"
cat > "$MNT/boot/firmware/TAGWERK-SERVER.txt" <<TXT
Tagwerk Server für den Raspberry Pi

Beim ersten Start richtet sich der Server selbst ein (1–2 Minuten).
Danach steht hier der Einrichtungscode und die Adresse der Verwaltung:
SD-Karte kurz am PC einstecken oder im Browser https://tagwerk.local:5232/admin/ öffnen.
TXT

echo "== Aufräumen"
rm -f "$MNT/usr/sbin/policy-rc.d" "$MNT/tmp/install.sh" "$MNT/tmp/"*.whl
rm -f "$MNT/etc/resolv.conf"; mv "$MNT/etc/resolv.conf.tw" "$MNT/etc/resolv.conf" 2>/dev/null || true
chroot "$MNT" apt-get clean
rm -rf "$MNT/var/lib/apt/lists/"* "$MNT/root/.cache" "$MNT/var/lib/tagwerk/"*
cleanup; LOOP=""; trap - EXIT

echo "== Packen"
xz -T0 -6 -c "$IMG" > "$OUT"
sha256sum "$OUT" | sed "s#  .*/#  #" > "$OUT.sha256"
ls -lh "$OUT"
