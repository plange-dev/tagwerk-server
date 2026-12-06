# Tagwerk Server

Kalender, Aufgaben und Kontakte für die [Tagwerk-App](https://github.com/plange-dev/tagwerk) **selbst hosten** –
sparsam genug für einen Raspberry Pi, einen kleinen Proxmox-Container oder ein NAS.

- **CalDAV & CardDAV** (auf Basis von [Radicale](https://radicale.org)) – funktioniert mit Tagwerk, aber auch mit
  Thunderbird, DAVx⁵, Apple Kalender, Tasks.org u. a.
- **Einrichtung im Browser**: Administrator, Benutzer und Passwörter – ohne Terminal
- Jeder neue Benutzer bekommt die Kalender **Persönlich** und **Aufgaben** und das Adressbuch **Kontakte**
- **HTTPS** von Anfang an (selbst erstelltes Zertifikat, die Tagwerk-App vertraut ihm per Fingerabdruck)
- Keine Datenbank: alle Daten sind normale Dateien (`.ics`, `.vcf`) – Backup = Ordner kopieren
- Braucht ca. **50–80 MB RAM**

> **Zugriff von unterwegs nur per VPN** (WireGuard oder Tailscale). Den Server bitte nicht per Portfreigabe offen ins Internet stellen.

## Installieren

### 1. Proxmox – als LXC-Container (empfohlen)
In der **Shell des Proxmox-Hosts** (als root):
```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/plange-dev/tagwerk-server/main/install/proxmox-lxc.sh)"
```
Legt einen unprivilegierten Debian-12-Container an (1 CPU, 512 MB RAM, 4 GB Disk, DHCP auf `vmbr0`), installiert
den Server und zeigt am Ende Adresse und **Einrichtungscode**. Eigene Werte per Variable, z. B.:
```bash
CTID=150 RAM=256 STORAGE=local-zfs IP=192.168.1.50/24 GW=192.168.1.1 bash -c "$(curl -fsSL https://raw.githubusercontent.com/plange-dev/tagwerk-server/main/install/proxmox-lxc.sh)"
```
Update: `pct exec <ID> -- tagwerk-update` · Backup: normales Proxmox-Backup des Containers.

### 2. Docker
```bash
mkdir tagwerk && cd tagwerk
curl -fsSLO https://raw.githubusercontent.com/plange-dev/tagwerk-server/main/docker-compose.yml
docker compose up -d
docker compose logs     # zeigt den Einrichtungscode
```
Images für **amd64** und **arm64** (Raspberry Pi 3/4/5 mit 64-Bit-System, Synology, Unraid …).
Daten liegen in `./data`. Update: `docker compose pull && docker compose up -d`.

### 3. Raspberry Pi
**Mit vorhandenem Raspberry Pi OS** (oder Debian/Ubuntu) – ein Befehl:
```bash
sudo bash -c "$(curl -fsSL https://raw.githubusercontent.com/plange-dev/tagwerk-server/main/install/install-debian.sh)"
```
Update: `sudo tagwerk-update`. Ein **fertiges SD-Karten-Image** für den Raspberry Pi Imager folgt.

## Einrichten
1. Im Browser `https://<IP>:5232/admin/` öffnen und die Zertifikats-Warnung einmal bestätigen.
2. Einrichtungscode eingeben, Administrator anlegen.
3. In Tagwerk: Seitenleiste → **CalDAV-Konto verbinden** → Adresse `https://<IP>:5232`, Benutzer, Passwort.
   Beim Hinweis „Zertifikat nicht vertrauenswürdig“ den Fingerabdruck mit der Verwaltungsseite vergleichen und vertrauen.

Weitere Benutzer (z. B. Familie) legst du in der Verwaltung an – jeder sieht nur seine eigenen Daten.

## Einstellungen
| Variable | Standard | Bedeutung |
|---|---|---|
| `TAGWERK_DATA` | `/var/lib/tagwerk` (Docker: `/data`) | Datenordner |
| `TAGWERK_PORT` | `5232` | Port |
| `TAGWERK_TLS` | `1` | `0` = ohne HTTPS, nur hinter einem Proxy/VPN mit eigener Verschlüsselung |

## Lizenz
MIT
