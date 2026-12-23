"""Daten auf der Platte: Einstellungen, Benutzer (htpasswd/bcrypt), Zertifikat, Standard-Kalender."""
import hashlib
import json
import os
import re
import secrets
import shutil
import socket
import ssl
import subprocess
import threading

import bcrypt

USER_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
_lock = threading.RLock()


class Store:
    def __init__(self, data_dir):
        self.dir = os.path.abspath(data_dir)
        self.cfg_path = os.path.join(self.dir, "config.json")
        self.htpasswd = os.path.join(self.dir, "users")
        self.collections = os.path.join(self.dir, "collections")
        self.tls_dir = os.path.join(self.dir, "tls")
        self.cert = os.path.join(self.tls_dir, "cert.pem")
        self.key = os.path.join(self.tls_dir, "key.pem")
        self.token_path = os.path.join(self.dir, "setup-token")
        self.shared_dir = os.path.join(self.dir, "shared")
        os.makedirs(self.collections, exist_ok=True)
        os.makedirs(self.tls_dir, exist_ok=True)
        if not os.path.exists(self.htpasswd):
            open(self.htpasswd, "a").close()
        os.chmod(self.htpasswd, 0o600)
        self.cfg = self._load()

    # ---------- Einstellungen ----------
    def _load(self):
        cfg = {}
        if os.path.exists(self.cfg_path):
            with open(self.cfg_path, encoding="utf-8") as f:
                cfg = json.load(f)
        changed = False
        defaults = {
            "secret": secrets.token_hex(32),
            "admins": [],
            "cors_origins": ["https://plange-dev.github.io", "https://localhost", "http://localhost"],
            "shared": {},
        }
        for k, v in defaults.items():
            if k not in cfg:
                cfg[k] = v
                changed = True
        if changed:
            self._write(cfg)
        return cfg

    def _write(self, cfg):
        tmp = self.cfg_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.cfg_path)

    def save(self):
        with _lock:
            self._write(self.cfg)

    @property
    def setup_done(self):
        return bool(self.cfg.get("admins")) and bool(self.users())

    def setup_token(self):
        """Einmal-Code für die Ersteinrichtung (steht im Log bzw. wird bei der Installation angezeigt)."""
        if self.setup_done:
            if os.path.exists(self.token_path):
                os.remove(self.token_path)
            return None
        if not os.path.exists(self.token_path):
            with open(self.token_path, "w") as f:
                f.write("-".join(secrets.token_hex(2).upper() for _ in range(3)))
            os.chmod(self.token_path, 0o600)
        with open(self.token_path) as f:
            return f.read().strip()

    # ---------- Benutzer ----------
    def _read_users(self):
        out = {}
        with open(self.htpasswd, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if ":" in line:
                    u, h = line.split(":", 1)
                    out[u] = h
        return out

    def _write_users(self, users):
        tmp = self.htpasswd + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            for u, h in sorted(users.items()):
                f.write(f"{u}:{h}\n")
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.htpasswd)

    def users(self):
        with _lock:
            return sorted(self._read_users())

    def is_admin(self, user):
        return user in self.cfg.get("admins", [])

    def check(self, user, password):
        with _lock:
            h = self._read_users().get(user)
        if not h:
            bcrypt.checkpw(b"x", bcrypt.hashpw(b"y", bcrypt.gensalt(4)))  # gleiche Laufzeit
            return False
        try:
            return bcrypt.checkpw(password.encode(), h.encode())
        except ValueError:
            return False

    def set_password(self, user, password):
        if len(password) < 8:
            raise ValueError("Das Passwort muss mindestens 8 Zeichen haben.")
        h = bcrypt.hashpw(password.encode(), bcrypt.gensalt(12)).decode()
        with _lock:
            users = self._read_users()
            if user not in users:
                raise ValueError("Diesen Benutzer gibt es nicht.")
            users[user] = h
            self._write_users(users)

    def add_user(self, user, password, admin=False):
        user = user.strip().lower()
        if not USER_RE.match(user):
            raise ValueError("Benutzername: nur Kleinbuchstaben, Ziffern, Punkt, Binde- und Unterstrich (max. 32 Zeichen).")
        if len(password) < 8:
            raise ValueError("Das Passwort muss mindestens 8 Zeichen haben.")
        with _lock:
            users = self._read_users()
            if user in users:
                raise ValueError("Diesen Benutzer gibt es schon.")
            users[user] = bcrypt.hashpw(password.encode(), bcrypt.gensalt(12)).decode()
            self._write_users(users)
            if admin and user not in self.cfg["admins"]:
                self.cfg["admins"].append(user)
                self.save()
        self.create_defaults(user)
        return user

    def set_admin(self, user, admin):
        with _lock:
            a = [x for x in self.cfg["admins"] if x != user]
            if admin:
                a.append(user)
            if not a:
                raise ValueError("Es muss mindestens einen Administrator geben.")
            self.cfg["admins"] = sorted(a)
            self.save()

    def delete_user(self, user, with_data=False):
        with _lock:
            users = self._read_users()
            if user not in users:
                return
            if self.cfg["admins"] == [user]:
                raise ValueError("Der letzte Administrator kann nicht gelöscht werden.")
            users.pop(user)
            self._write_users(users)
            self.cfg["admins"] = [x for x in self.cfg["admins"] if x != user]
            for sh in self.cfg.get("shared", {}).values():
                sh.get("members", {}).pop(user, None)
            self.save()
        if with_data:
            p = os.path.join(self.collections, "collection-root", user)
            if os.path.isdir(p):
                shutil.rmtree(p)
            n = os.path.join(self.dir, "notes", user)
            if os.path.isdir(n):
                shutil.rmtree(n)

    # ---------- Standard-Kalender für neue Benutzer ----------
    def create_defaults(self, user):
        base = os.path.join(self.collections, "collection-root", user)
        items = [
            ("persoenlich", {"tag": "VCALENDAR", "D:displayname": "Persönlich", "ICAL:calendar-color": "#D4552C",
                             "C:supported-calendar-component-set": "VEVENT,VTODO"}),
            ("aufgaben", {"tag": "VCALENDAR", "D:displayname": "Aufgaben", "ICAL:calendar-color": "#2FA27A",
                          "C:supported-calendar-component-set": "VTODO"}),
            ("kontakte", {"tag": "VADDRESSBOOK", "D:displayname": "Kontakte"}),
        ]
        for slug, props in items:
            d = os.path.join(base, slug)
            if os.path.exists(d):
                continue
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, ".Radicale.props"), "w", encoding="utf-8") as f:
                json.dump(props, f, ensure_ascii=False)

    def stats(self, user):
        base = os.path.join(self.collections, "collection-root", user)
        cals = items = 0
        if os.path.isdir(base):
            for slug in os.listdir(base):
                d = os.path.join(base, slug)
                if os.path.isdir(d) and not slug.startswith(".") and not os.path.islink(d):
                    cals += 1
                    items += sum(1 for x in os.listdir(d) if not x.startswith("."))
        return cals, items

    # ---------- Geteilte Kalender ----------
    SHARED_KINDS = {
        "both": {"tag": "VCALENDAR", "C:supported-calendar-component-set": "VEVENT,VTODO"},
        "events": {"tag": "VCALENDAR", "C:supported-calendar-component-set": "VEVENT"},
        "tasks": {"tag": "VCALENDAR", "C:supported-calendar-component-set": "VTODO"},
        "contacts": {"tag": "VADDRESSBOOK"},
    }

    def shared(self):
        return self.cfg.setdefault("shared", {})

    def shared_perm(self, user, sid):
        sh = self.cfg.get("shared", {}).get(sid)
        if not sh:
            return None
        p = sh.get("members", {}).get(user)
        return p if p in ("r", "rw") else None

    def shared_create(self, name, kind, color, members):
        name = " ".join((name or "").split())[:60]
        if not name:
            raise ValueError("Bitte einen Namen eingeben.")
        if kind not in self.SHARED_KINDS:
            raise ValueError("Unbekannte Art.")
        base = re.sub(r"[^a-z0-9]+", "-", name.lower().translate(str.maketrans("äöüß", "aous"))).strip("-")[:24] or "kalender"
        sid = f"geteilt-{base}-{secrets.token_hex(2)}"
        props = dict(self.SHARED_KINDS[kind], **{"D:displayname": name})
        if kind != "contacts":
            props["ICAL:calendar-color"] = color or "#7B52C7"
        d = os.path.join(self.shared_dir, sid)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, ".Radicale.props"), "w", encoding="utf-8") as f:
            json.dump(props, f, ensure_ascii=False)
        with _lock:
            self.shared()[sid] = {"members": self._clean_members(members)}
            self.save()
        self.apply_shared()
        return sid, name

    def _clean_members(self, members):
        users = set(self.users())
        return {u: p for u, p in (members or {}).items() if u in users and p in ("r", "rw")}

    def shared_set_members(self, sid, members):
        with _lock:
            if sid not in self.shared():
                raise ValueError("Diesen geteilten Kalender gibt es nicht (mehr).")
            self.shared()[sid]["members"] = self._clean_members(members)
            self.save()
        self.apply_shared()

    def shared_delete(self, sid):
        with _lock:
            if sid not in self.shared():
                raise ValueError("Diesen geteilten Kalender gibt es nicht (mehr).")
            self.shared().pop(sid)
            self.save()
        self.apply_shared()
        d = os.path.join(self.shared_dir, sid)
        if os.path.isdir(d) and not os.path.islink(d):
            shutil.rmtree(d)

    def shared_meta(self, sid):
        try:
            with open(os.path.join(self.shared_dir, sid, ".Radicale.props"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def shared_count(self, sid):
        d = os.path.join(self.shared_dir, sid)
        return sum(1 for x in os.listdir(d) if not x.startswith(".")) if os.path.isdir(d) else 0

    def apply_shared(self):
        """Verknüpfungen in den Kalenderordnern der Mitglieder anlegen bzw. entfernen."""
        root = os.path.join(self.collections, "collection-root")
        shared = self.cfg.get("shared", {})
        with _lock:
            for user in self.users():
                home = os.path.join(root, user)
                os.makedirs(home, exist_ok=True)
                for name in os.listdir(home):
                    p = os.path.join(home, name)
                    if name.startswith("geteilt-") and os.path.islink(p) and user not in shared.get(name, {}).get("members", {}):
                        os.unlink(p)
                for sid, sh in shared.items():
                    p = os.path.join(home, sid)
                    target = os.path.join(self.shared_dir, sid)
                    if user in sh.get("members", {}) and os.path.isdir(target) and not os.path.lexists(p):
                        os.symlink(os.path.relpath(target, home), p)

    # ---------- TLS ----------
    def ensure_cert(self):
        if os.path.exists(self.cert) and os.path.exists(self.key):
            return
        if not shutil.which("openssl"):
            raise RuntimeError("openssl fehlt – bitte installieren oder TAGWERK_TLS=0 setzen.")
        san = ["DNS:localhost", "DNS:" + socket.gethostname(), "IP:127.0.0.1"] + ["IP:" + ip for ip in local_ips()]
        subprocess.run([
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "3650",
            "-keyout", self.key, "-out", self.cert, "-subj", "/CN=Tagwerk Server/O=Tagwerk",
            "-addext", "subjectAltName=" + ",".join(dict.fromkeys(san)),
        ], check=True, capture_output=True)
        os.chmod(self.key, 0o600)

    def fingerprint(self):
        if not os.path.exists(self.cert):
            return None
        with open(self.cert) as f:
            der = ssl.PEM_cert_to_DER_cert(f.read())
        d = hashlib.sha256(der).hexdigest().upper()
        return ":".join(d[i:i + 2] for i in range(0, len(d), 2))


def local_ips():
    ips = []
    try:
        out = subprocess.run(["hostname", "-I"], capture_output=True, text=True, timeout=3).stdout
        ips = [x for x in out.split() if ":" not in x]
    except Exception:
        pass
    if not ips:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("10.255.255.255", 1))
            ips = [s.getsockname()[0]]
            s.close()
        except Exception:
            pass
    return ips
