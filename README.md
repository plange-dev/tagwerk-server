# Tagwerk Server

Kalender, Aufgaben und Kontakte für die [Tagwerk-App](https://github.com/plange-dev/tagwerk) **selbst hosten** –
sparsam genug für einen Raspberry Pi, einen kleinen Proxmox-Container oder ein NAS.

- **CalDAV & CardDAV** (auf Basis von [Radicale](https://radicale.org)) – funktioniert mit Tagwerk, aber auch mit
  Thunderbird, DAVx⁵, Apple Kalender, Tasks.org u. a.
- **Einrichtung im Browser**: Administrator, Benutzer und Passwörter – ohne Terminal
- Jeder neue Benutzer bekommt die Kalender **Persönlich** und **Aufgaben** und das Adressbuch **Kontakte** –
  und kann sich unter `/admin/` mit seinem eigenen Namen anmelden und **weitere Kalender, Aufgabenlisten und Adressbücher selbst anlegen, umbenennen, umfärben und löschen**
- **HTTPS** von Anfang an (selbst erstelltes Zertifikat, die Tagwerk-App vertraut ihm per Fingerabdruck)
- Keine Datenbank: alle Daten sind normale Dateien (`.ics`, `.vcf`) – Backup = Ordner kopieren
- Braucht ca. **50–80 MB RAM**

> **Zugriff von unterwegs nur per VPN** (WireGuard oder Tailscale). Den Server bitte nicht per Portfreigabe offen ins Internet stellen.

> 🗺️ **[Roadmap](https://github.com/plange-dev/tagwerk/blob/main/ROADMAP.md)** – was fertig ist, was als Nächstes kommt und was geplant ist (App und Server).

## Installieren

### 1. Proxmox – als LXC-Container (empfohlen)
In der **Shell des Proxmox-Hosts** (als root):
```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/plange-dev/tagwerk-server/main/install/proxmox-lxc.sh)"
```
Wie bei den bekannten Proxmox-Community-Scripts führt ein Menü durch die Einrichtung. Zuerst wählst du das
**Betriebssystem**: die jeweils neueste **Debian**-Vorlage oder die neueste **Ubuntu-LTS**-Vorlage von Proxmox (Standard: Debian).

| Modus | Was passiert |
|---|---|
| **Standard** | neueste Debian-Version, unprivilegiert, 1 CPU, 512 MB RAM, 4 GB Disk, DHCP auf `vmbr0` – keine weiteren Fragen |
| **Standard + Tagwerk** | wie Standard, dazu die Tagwerk-Fragen (unten) |
| **Erweitert** | alles selbst einstellen: Container-ID, Hostname, (un)privilegiert, Root-Passwort, Disk, CPU, RAM, Speicher, Bridge, feste IP + Gateway, VLAN, MTU, DNS, Suchdomain, MAC, SSH, Tags, Autostart – und die Tagwerk-Fragen |

**Tagwerk-Fragen** direkt im Terminal: Port · HTTPS an/aus · **Administrator gleich anlegen** (statt später im Browser) ·
**Tailscale** für den sicheren Zugriff von unterwegs (mit Auth-Key oder Anmelde-Link).
Am Ende stehen eine Zusammenfassung zum Bestätigen und danach Adresse, Zertifikats-Fingerabdruck und ggf. Einrichtungscode.

Ohne Rückfragen, alle Werte per Variable (Liste im Kopf des Skripts):
```bash
MODE=default YES=1 OS=ubuntu CTID=150 RAM=256 STORAGE=local-zfs IP=192.168.1.50/24 GW=192.168.1.1 \
  bash -c "$(curl -fsSL https://raw.githubusercontent.com/plange-dev/tagwerk-server/main/install/proxmox-lxc.sh)"
```
**Update:** im Container `update` eingeben (oder vom Host: `pct exec <ID> -- tagwerk-update`) · **Backup:** normales Proxmox-Backup des Containers.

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
**Fertiges SD-Karten-Image** (Raspberry Pi 3, 4, 5 und Zero 2 W, 64 Bit):
1. Unter [Releases](https://github.com/plange-dev/tagwerk-server/releases) die Datei `tagwerk-server-pi-….img.xz` laden.
2. Im **Raspberry Pi Imager** „Eigenes Image verwenden“ wählen und auf die SD-Karte schreiben.
   Dort kannst du auch WLAN, Benutzer und SSH einstellen.
3. Karte in den Pi stecken, starten, 1–2 Minuten warten.
4. Im Browser `https://tagwerk.local:5232/admin/` öffnen. Den **Einrichtungscode** findest du in der Datei
   `TAGWERK-SERVER.txt` auf der SD-Karte (am PC lesbar) oder nach dem Anmelden per SSH.

Update: `sudo update`. Tailscale für den Zugriff von unterwegs: `sudo tagwerk-tailscale`.

**Mit vorhandenem Raspberry Pi OS** (oder Debian/Ubuntu) – ein Befehl, mit derselben Auswahl
„Standard“ oder „Anpassen“ (Port, HTTPS, Administrator, Tailscale) im Terminal:
```bash
sudo bash -c "$(curl -fsSL https://raw.githubusercontent.com/plange-dev/tagwerk-server/main/install/install-debian.sh)"
```
Update: `sudo tagwerk-update`.

## Geteilte Kalender
Als Administrator legst du in der Verwaltung unter **Geteilte Kalender** einen gemeinsamen Kalender,
eine Aufgabenliste oder ein Adressbuch an – z. B. „Familie“. Für jeden Benutzer wählst du
*kein Zugriff*, *nur lesen* oder *lesen und schreiben*. Mitglieder sehen ihn in der Tagwerk-App
(und in jeder anderen CalDAV-App) bei ihren Kalendern.

## Versionen: Stabil und Nightly
Wie bei der App gibt es zwei Kanäle mit eigenen Versionsnummern:

| Kanal | Branch | Releases | Docker |
|---|---|---|---|
| **Stabil** (Standard) | `main` | `v0.4.N` | `ghcr.io/plange-dev/tagwerk-server:latest` |
| **Nightly** (Testversion) | `nightly` | `nightly-0.4.N` (Vorab-Release) | `ghcr.io/plange-dev/tagwerk-server:nightly` |

Die stabile Version ist nie neuer als die neueste Nightly. Den Kanal wählst du bei der Installation
(„Anpassen“ bzw. Tagwerk-Einstellungen im Proxmox-Menü). `update` bleibt im gewählten Kanal; wechseln mit
`TAGWERK_CHANNEL=nightly update` bzw. `TAGWERK_CHANNEL=main update`.

## Einrichten
1. Im Browser `https://<IP>:5232/admin/` öffnen und die Zertifikats-Warnung einmal bestätigen.
2. Einrichtungscode eingeben, Administrator anlegen.
3. In Tagwerk: Seitenleiste → **CalDAV-Konto verbinden** → Adresse `https://<IP>:5232`, Benutzer, Passwort.
   Beim Hinweis „Zertifikat nicht vertrauenswürdig“ den Fingerabdruck mit der Verwaltungsseite vergleichen und vertrauen.

Weitere Benutzer (z. B. Familie) legst du in der Verwaltung an – jeder sieht nur seine eigenen Daten.

## Deinstallieren
| Installiert mit | So entfernst du es |
|---|---|
| **Proxmox-LXC** | Ganzen Container löschen (auf dem Host): `pct stop <ID> && pct destroy <ID>` – **löscht auch alle Daten**. Oder nur das Programm: im Container `tagwerk-uninstall` |
| **Debian / Raspberry Pi** | `sudo tagwerk-uninstall` – fragt, ob die Daten bleiben sollen (Standard: ja). Vor dem Löschen der Daten wird eine Sicherung in `/root` angelegt |
| **Docker** | `docker compose down` · Daten: Ordner `./data` löschen · Image: `docker image rm ghcr.io/plange-dev/tagwerk-server` |

## Einstellungen
| Variable | Standard | Bedeutung |
|---|---|---|
| `TAGWERK_DATA` | `/var/lib/tagwerk` (Docker: `/data`) | Datenordner |
| `TAGWERK_PORT` | `5232` | Port |
| `TAGWERK_TLS` | `1` | `0` = ohne HTTPS, nur hinter einem Proxy/VPN mit eigener Verschlüsselung |

## Mitwirkende
- **Patrick** ([@plange-dev](https://github.com/plange-dev)) – Idee, Konzept und Tests
- **Claude** (Anthropic) – Umsetzung

## Lizenz
MIT
