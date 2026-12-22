"""WSGI-Anwendung: Radicale (CalDAV/CardDAV) + Einrichtungsseite unter /admin/."""
import base64
import json
import os
import hashlib
import re
import secrets
import hmac
import html
import io
import time
import urllib.parse

import segno
from radicale import Application as RadicaleApp
from radicale import config as rconfig

from . import __channel__, __version__
from .notes import NotesDav
from .store import Store, local_ips

DAV_METHODS = "GET, HEAD, POST, PUT, DELETE, OPTIONS, PROPFIND, PROPPATCH, REPORT, MKCOL, MKCALENDAR, MOVE, COPY"
DAV_HEADERS = "Authorization, Content-Type, Depth, If-Match, If-None-Match, Prefer, Destination, Overwrite"
SESSION_TTL = 12 * 3600
STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
STATIC = {"favicon.ico": "image/x-icon", "icon-32.png": "image/png", "icon-192.png": "image/png", "apple-touch-icon.png": "image/png"}


def ver_label():
    return __version__ + {"nightly": " · Nightly", "dev": " · Entwicklung"}.get(__channel__, "")


def esc(x):
    return html.escape(str(x), quote=True)


def make_radicale(store):
    from . import rights
    rights.STORE = store
    store.apply_shared()
    conf = rconfig.load()
    conf.update({
        "auth": {"type": "htpasswd", "htpasswd_filename": store.htpasswd, "htpasswd_encryption": "bcrypt", "delay": "1"},
        "storage": {"filesystem_folder": store.collections},
        "rights": {"type": "tagwerk_server.rights"},
        "web": {"type": "none"},
        "logging": {"level": "warning"},
    }, "tagwerk", privileged=True)
    return RadicaleApp(conf)


class App:
    def __init__(self, data_dir, tls=True):
        self.store = Store(data_dir)
        self.tls = tls
        self.dav = make_radicale(self.store)
        self.notes = NotesDav(self.store)
        self.store.setup_token()

    # ---------- WSGI ----------
    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO") or "/"
        method = environ.get("REQUEST_METHOD", "GET").upper()
        origin = environ.get("HTTP_ORIGIN")
        cors = self._cors(origin)
        name = path.rsplit("/", 1)[-1]
        if method in ("GET", "HEAD") and name in STATIC and path in ("/" + name, "/admin/" + name):
            return self._static(start_response, name)
        if path == "/admin" or path.startswith("/admin/"):
            return self.admin(environ, start_response)
        if method == "OPTIONS" and origin and environ.get("HTTP_ACCESS_CONTROL_REQUEST_METHOD"):
            start_response("204 No Content", cors + [("Content-Length", "0")])
            return [b""]
        if path == "/.well-known/tagwerk":
            # So erkennt die App den Tagwerk Server und den Notizen-Ordner
            body = json.dumps({"server": "tagwerk", "version": __version__, "notes": "/notes/{user}/"}).encode()
            start_response("200 OK", cors + [("Content-Type", "application/json"), ("Content-Length", str(len(body))), ("Cache-Control", "no-store")])
            return [body]
        if path == "/notes" or path.startswith("/notes/"):
            return self.notes(environ, start_response, cors)
        if path in ("/", "") and method in ("GET", "HEAD") and "HTTP_AUTHORIZATION" not in environ:
            start_response("302 Found", [("Location", "/admin/"), ("Content-Length", "0")])
            return [b""]

        parts = [p for p in path.split("/") if p]
        if method in ("DELETE", "MOVE") and len(parts) == 2 and parts[1].startswith("geteilt-"):
            body = "Geteilte Kalender verwaltet der Administrator auf der Verwaltungsseite.".encode()
            start_response("403 Forbidden", cors + [("Content-Type", "text/plain; charset=utf-8"), ("Content-Length", str(len(body)))])
            return [body]

        def sr(status, headers, exc_info=None):
            names = {h[0].lower() for h in headers}
            extra = [h for h in cors if h[0].lower() not in names]
            return start_response(status, list(headers) + extra, exc_info) if exc_info else start_response(status, list(headers) + extra)
        return self.dav(environ, sr)

    def _static(self, start_response, name):
        try:
            with open(os.path.join(STATIC_DIR, name), "rb") as f:
                data = f.read()
        except OSError:
            start_response("404 Not Found", [("Content-Length", "0")])
            return [b""]
        start_response("200 OK", [("Content-Type", STATIC[name]), ("Content-Length", str(len(data))), ("Cache-Control", "public, max-age=86400")])
        return [data]

    def _cors(self, origin):
        if not origin or origin not in self.store.cfg.get("cors_origins", []):
            return []
        return [
            ("Access-Control-Allow-Origin", origin),
            ("Vary", "Origin"),
            ("Access-Control-Allow-Methods", DAV_METHODS),
            ("Access-Control-Allow-Headers", DAV_HEADERS),
            ("Access-Control-Expose-Headers", "ETag, Location, DAV"),
            ("Access-Control-Allow-Private-Network", "true"),
            ("Access-Control-Max-Age", "600"),
        ]

    # ---------- Sitzung ----------
    def _sign(self, msg):
        return hmac.new(self.store.cfg["secret"].encode(), msg.encode(), hashlib.sha256).hexdigest()

    def _session(self, environ):
        c = environ.get("HTTP_COOKIE", "")
        for part in c.split(";"):
            k, _, v = part.strip().partition("=")
            if k == "tw_admin" and v:
                try:
                    raw = base64.urlsafe_b64decode(v.encode()).decode()
                    user, exp, sig = raw.rsplit("|", 2)
                    if hmac.compare_digest(sig, self._sign(user + "|" + exp)) and int(exp) > time.time():
                        if user in self.store.users():
                            return user
                except Exception:
                    return None
        return None

    def _cookie(self, user):
        exp = str(int(time.time()) + SESSION_TTL)
        raw = user + "|" + exp + "|" + self._sign(user + "|" + exp)
        v = base64.urlsafe_b64encode(raw.encode()).decode()
        sec = "; Secure" if self.tls else ""
        return ("Set-Cookie", f"tw_admin={v}; Path=/admin; HttpOnly; SameSite=Strict; Max-Age={SESSION_TTL}{sec}")

    def _csrf(self, user):
        return self._sign("csrf|" + user)[:32]

    # ---------- Antworten ----------
    def _html(self, start_response, body, status="200 OK", headers=()):
        data = body.encode("utf-8")
        start_response(status, [("Content-Type", "text/html; charset=utf-8"), ("Content-Length", str(len(data))),
                                ("Cache-Control", "no-store"), ("X-Frame-Options", "DENY"),
                                ("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; img-src 'self' data:; form-action 'self'"),
                                ("Referrer-Policy", "no-referrer")] + list(headers))
        return [data]

    def _redirect(self, start_response, to, headers=()):
        start_response("303 See Other", [("Location", to), ("Content-Length", "0")] + list(headers))
        return [b""]

    def _form(self, environ):
        try:
            n = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            n = 0
        raw = environ["wsgi.input"].read(min(n, 65536)).decode("utf-8", "replace") if n else ""
        return {k: v[0] for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}

    def _base_url(self, environ):
        host = environ.get("HTTP_HOST") or environ.get("SERVER_NAME", "localhost")
        scheme = "https" if self.tls else environ.get("wsgi.url_scheme", "http")
        return f"{scheme}://{host}"

    # ---------- Kalender der Benutzer (über Radicales Speicher, mit Sperre) ----------
    KINDS = {
        "both": ("VCALENDAR", "VEVENT,VTODO", "Termine und Aufgaben"),
        "events": ("VCALENDAR", "VEVENT", "Termine"),
        "tasks": ("VCALENDAR", "VTODO", "Aufgabenliste"),
        "contacts": ("VADDRESSBOOK", None, "Adressbuch"),
    }

    @staticmethod
    def _kind_of(meta):
        if meta.get("tag") == "VADDRESSBOOK":
            return "contacts"
        comps = set((meta.get("C:supported-calendar-component-set") or "VEVENT,VTODO").split(","))
        if "VEVENT" in comps and "VTODO" in comps:
            return "both"
        return "tasks" if "VTODO" in comps else "events"

    def calendars(self, user):
        out = []
        storage = self.dav._storage
        with storage.acquire_lock("r", user):
            for col in storage.discover(f"/{user}/", depth="1"):
                path = getattr(col, "path", "")
                if not path or path.strip("/") == user or not hasattr(col, "get_meta"):
                    continue
                meta = col.get_meta() or {}
                if meta.get("tag") not in ("VCALENDAR", "VADDRESSBOOK"):
                    continue
                try:
                    count = sum(1 for _ in col.get_all())
                except Exception:
                    count = 0
                slug = path.strip("/").split("/")[-1]
                out.append({"slug": slug, "name": meta.get("D:displayname") or slug,
                            "color": (meta.get("ICAL:calendar-color") or "")[:7], "kind": self._kind_of(meta), "count": count,
                            "shared": self.store.shared_perm(user, slug) if slug.startswith("geteilt-") else None})
        order = {"both": 0, "events": 1, "tasks": 2, "contacts": 3}
        return sorted(out, key=lambda c: (order[c["kind"]], c["name"].lower()))

    @staticmethod
    def _clean(name, color):
        name = " ".join((name or "").split())[:60]
        if not name:
            raise ValueError("Bitte einen Namen eingeben.")
        color = (color or "").strip()
        if color and not re.match(r"^#[0-9a-fA-F]{6}$", color):
            raise ValueError("Ungültige Farbe.")
        return name, color.upper()

    def cal_create(self, user, name, kind, color):
        name, color = self._clean(name, color)
        if kind not in self.KINDS:
            raise ValueError("Unbekannte Art.")
        tag, comps, _ = self.KINDS[kind]
        base = re.sub(r"[^a-z0-9]+", "-", name.lower().translate(str.maketrans("äöüß", "aous"))).strip("-")[:30] or "kalender"
        slug = f"{base}-{secrets.token_hex(2)}"
        props = {"tag": tag, "D:displayname": name}
        if comps:
            props["C:supported-calendar-component-set"] = comps
            props["ICAL:calendar-color"] = color or "#D4552C"
        storage = self.dav._storage
        with storage.acquire_lock("w", user):
            storage.create_collection(f"/{user}/{slug}/", props=props)
        return name

    def _find(self, storage, user, slug):
        if not re.match(r"^[A-Za-z0-9._-]+$", slug or ""):
            raise ValueError("Unbekannter Kalender.")
        if slug.startswith("geteilt-"):
            raise ValueError("Geteilte Kalender ändert der Administrator unter „Geteilte Kalender“.")
        cols = list(storage.discover(f"/{user}/{slug}/"))
        if not cols or not hasattr(cols[0], "get_meta"):
            raise ValueError("Diesen Kalender gibt es nicht (mehr).")
        return cols[0]

    def cal_update(self, user, slug, name, color):
        name, color = self._clean(name, color)
        storage = self.dav._storage
        with storage.acquire_lock("w", user):
            col = self._find(storage, user, slug)
            meta = dict(col.get_meta() or {})
            meta["D:displayname"] = name
            if color and meta.get("tag") == "VCALENDAR":
                meta["ICAL:calendar-color"] = color
            col.set_meta(meta)
        return name

    def cal_delete(self, user, slug):
        storage = self.dav._storage
        with storage.acquire_lock("w", user):
            col = self._find(storage, user, slug)
            name = (col.get_meta() or {}).get("D:displayname") or slug
            col.delete()
        return name

    @staticmethod
    def _members(f):
        return {k[2:]: v for k, v in f.items() if k.startswith("m_") and v in ("r", "rw")}

    def shared_update(self, sid, name, color):
        name, color = self._clean(name, color)
        if sid not in self.store.shared():
            raise ValueError("Diesen geteilten Kalender gibt es nicht (mehr).")
        storage = self.dav._storage
        with storage.acquire_lock("w"):
            meta = self.store.shared_meta(sid)
            meta["D:displayname"] = name
            if color and meta.get("tag") == "VCALENDAR":
                meta["ICAL:calendar-color"] = color
            p = os.path.join(self.store.shared_dir, sid, ".Radicale.props")
            with open(p + ".tmp", "w", encoding="utf-8") as fh:
                json.dump(meta, fh, ensure_ascii=False)
            os.replace(p + ".tmp", p)
        return name

    # ---------- /admin ----------
    def admin(self, environ, start_response):
        path = environ.get("PATH_INFO", "")
        method = environ.get("REQUEST_METHOD", "GET").upper()
        if path == "/admin":
            return self._redirect(start_response, "/admin/")
        sub = path[len("/admin/"):]
        st = self.store

        if not st.setup_done:
            if method == "POST" and sub == "setup":
                f = self._form(environ)
                token = st.setup_token()
                if not hmac.compare_digest((f.get("token") or "").strip().upper(), token or "-"):
                    time.sleep(1)
                    return self._html(start_response, page_setup(self, "Der Einrichtungscode stimmt nicht.", f), "400 Bad Request")
                if f.get("password") != f.get("password2"):
                    return self._html(start_response, page_setup(self, "Die Passwörter stimmen nicht überein.", f), "400 Bad Request")
                try:
                    user = st.add_user(f.get("user", ""), f.get("password", ""), admin=True)
                except ValueError as e:
                    return self._html(start_response, page_setup(self, str(e), f), "400 Bad Request")
                st.setup_token()
                return self._redirect(start_response, "/admin/?neu=1", [self._cookie(user)])
            return self._html(start_response, page_setup(self))

        user = self._session(environ)
        if sub == "login" and method == "POST":
            f = self._form(environ)
            u = (f.get("user") or "").strip().lower()
            if st.check(u, f.get("password") or ""):
                return self._redirect(start_response, "/admin/", [self._cookie(u)])
            time.sleep(1.5)
            return self._html(start_response, page_login("Anmeldung fehlgeschlagen."), "401 Unauthorized")
        if not user:
            return self._html(start_response, page_login())
        if sub == "logout":
            return self._redirect(start_response, "/admin/", [("Set-Cookie", "tw_admin=; Path=/admin; Max-Age=0")])
        if sub == "qr.svg":
            q = urllib.parse.parse_qs(environ.get("QUERY_STRING", ""))
            u = (q.get("user") or [""])[0]
            if u != user and not st.is_admin(user):
                u = user
            payload = connect_link(self._base_url(environ), u, st.fingerprint() if self.tls else None)
            buf = io.BytesIO()
            segno.make(payload, error="m").save(buf, kind="svg", scale=6, border=2, dark="#221C16")
            data = buf.getvalue()
            start_response("200 OK", [("Content-Type", "image/svg+xml"), ("Content-Length", str(len(data))), ("Cache-Control", "no-store")])
            return [data]

        msg = err = ""
        if method == "POST":
            f = self._form(environ)
            if not hmac.compare_digest(f.get("csrf", ""), self._csrf(user)):
                return self._html(start_response, "Ungültige Anfrage.", "403 Forbidden")
            act = f.get("act")
            admin_acts = {"add", "admin", "delete", "cors", "sh_add", "sh_edit", "sh_del"}
            try:
                if (act in admin_acts or (act == "passwd" and f.get("user") != user)) and not st.is_admin(user):
                    raise ValueError("Dafür brauchst du Administrator-Rechte.")
                if act == "cal_add":
                    n = self.cal_create(user, f.get("name", ""), f.get("kind", "both"), f.get("color", ""))
                    msg = f"„{n}“ angelegt – erscheint in der App nach dem Aktualisieren."
                elif act == "cal_edit":
                    n = self.cal_update(user, f.get("slug", ""), f.get("name", ""), f.get("color", ""))
                    msg = f"„{n}“ gespeichert."
                elif act == "cal_del":
                    if f.get("confirm") != "1":
                        raise ValueError("Bitte bestätige das Löschen mit dem Häkchen.")
                    n = self.cal_delete(user, f.get("slug", ""))
                    msg = f"„{n}“ wurde gelöscht."
                elif act == "sh_add":
                    sid, n = st.shared_create(f.get("name", ""), f.get("kind", "events"), f.get("color", ""), self._members(f))
                    msg = f"Geteilter Kalender „{n}“ angelegt – erscheint bei den Mitgliedern nach dem Aktualisieren."
                elif act == "sh_edit":
                    sid = f.get("sid", "")
                    n = self.shared_update(sid, f.get("name", ""), f.get("color", ""))
                    st.shared_set_members(sid, self._members(f))
                    msg = f"„{n}“ gespeichert."
                elif act == "sh_del":
                    if f.get("confirm") != "1":
                        raise ValueError("Bitte bestätige das Löschen mit dem Häkchen.")
                    n = st.shared_meta(f.get("sid", "")).get("D:displayname") or f.get("sid", "")
                    storage = self.dav._storage
                    with storage.acquire_lock("w", user):
                        st.shared_delete(f.get("sid", ""))
                    msg = f"Geteilter Kalender „{n}“ wurde gelöscht."
                elif act == "add":
                    if f.get("password") != f.get("password2"):
                        raise ValueError("Die Passwörter stimmen nicht überein.")
                    n = st.add_user(f.get("user", ""), f.get("password", ""), admin=f.get("admin") == "1")
                    st.apply_shared()
                    msg = f"Benutzer „{n}“ angelegt – mit den Kalendern Persönlich, Aufgaben und dem Adressbuch Kontakte."
                elif act == "passwd":
                    if f.get("password") != f.get("password2"):
                        raise ValueError("Die Passwörter stimmen nicht überein.")
                    st.set_password(f.get("user", ""), f.get("password", ""))
                    msg = f"Passwort für „{f.get('user')}“ geändert."
                elif act == "admin":
                    st.set_admin(f.get("user", ""), f.get("value") == "1")
                    msg = "Rechte geändert."
                elif act == "delete":
                    if f.get("user") == user:
                        raise ValueError("Du kannst dich nicht selbst löschen.")
                    st.delete_user(f.get("user", ""), with_data=f.get("data") == "1")
                    msg = f"Benutzer „{f.get('user')}“ gelöscht."
                elif act == "cors":
                    origins = [o.strip().rstrip("/") for o in (f.get("origins") or "").splitlines() if o.strip()]
                    for o in origins:
                        if not o.startswith(("http://", "https://")):
                            raise ValueError(f"„{o}“ ist keine gültige Adresse (http:// oder https://).")
                    st.cfg["cors_origins"] = origins
                    st.save()
                    msg = "Erlaubte Web-Adressen gespeichert."
            except ValueError as e:
                err = str(e)
            if not err:
                return self._redirect(start_response, "/admin/?ok=" + urllib.parse.quote(msg))
        q = urllib.parse.parse_qs(environ.get("QUERY_STRING", ""))
        msg = msg or (q.get("ok") or [""])[0]
        if q.get("neu"):
            msg = "Willkommen! Dein Tagwerk Server ist eingerichtet."
        return self._html(start_response, page_dashboard(self, environ, user, msg, err))


def connect_link(base, user, fp):
    q = {"url": base, "user": user}
    if fp:
        q["fp"] = fp.replace(":", "")
    return "tagwerk://caldav?" + urllib.parse.urlencode(q)


# ---------- Seiten ----------
CSS = """
:root{--bg:#F5EFE6;--panel:#FFFCF6;--ink:#221C16;--muted:#7D7366;--line:#E6DCCD;--soft:#EEE6D8;--accent:#D4552C;--ok:#2FA27A;--bad:#D9443F}
@media (prefers-color-scheme:dark){:root{--bg:#15120F;--panel:#1F1A15;--ink:#F3ECE1;--muted:#A3977F;--line:#332B22;--soft:#2A231C;--accent:#F07A4D}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{max-width:860px;margin:0 auto;padding:28px 18px 60px}
h1{font-size:28px;letter-spacing:-.02em;margin:0 0 4px}h1 em{font-style:normal;color:var(--accent)}
h2{font-size:17px;margin:0 0 10px}.sub{color:var(--muted);margin:0 0 22px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:18px 20px;margin-bottom:16px}
label{display:block;font-weight:600;font-size:13px;margin:10px 0 4px}
input[type=text],input[type=password],textarea{width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--ink);font:inherit}
textarea{min-height:80px;font-family:ui-monospace,monospace;font-size:13px}
button,.btn{display:inline-block;border:0;border-radius:10px;padding:10px 16px;font:inherit;font-weight:700;cursor:pointer;background:var(--accent);color:#fff;text-decoration:none}
button.ghost,.btn.ghost{background:var(--soft);color:var(--ink)}button.red{background:transparent;color:var(--bad);padding:6px 8px}
.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}.row>*{flex:1}
.msg{padding:10px 14px;border-radius:10px;margin-bottom:16px;font-weight:600}.msg.ok{background:color-mix(in srgb,var(--ok) 16%,transparent);color:var(--ok)}.msg.err{background:color-mix(in srgb,var(--bad) 14%,transparent);color:var(--bad)}
table{width:100%;border-collapse:collapse}td,th{text-align:left;padding:10px 6px;border-top:1px solid var(--line);vertical-align:top}th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.08em;border-top:0}
code,.mono{font-family:ui-monospace,monospace;font-size:12.5px;word-break:break-all}.muted{color:var(--muted);font-size:13px}
.badge{display:inline-block;font-size:11px;font-weight:700;padding:1px 8px;border-radius:99px;background:var(--soft);color:var(--muted);margin-left:6px}
details{margin-top:6px}summary{cursor:pointer;color:var(--accent);font-weight:600;font-size:13.5px}
.qr{display:flex;gap:18px;align-items:flex-start;flex-wrap:wrap}.qr img{width:200px;height:200px;border-radius:12px;background:#fff;padding:6px}
.steps{margin:0;padding-left:20px}.steps li{margin:4px 0}
.top{display:flex;justify-content:space-between;align-items:flex-start;gap:10px}
select{width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--ink);font:inherit}
.cal{display:flex;gap:12px;align-items:flex-start;padding:12px 0;border-top:1px solid var(--line)}.cal:first-of-type{border-top:0}
.calb{flex:1;min-width:0}.dot{flex:none;width:14px;height:14px;border-radius:50%;margin-top:5px}.dot.book{background:none;width:auto;height:auto;margin-top:0;font-style:normal}
.sws{display:flex;gap:8px;flex-wrap:wrap}.sw input{position:absolute;opacity:0}.sw i{display:block;width:28px;height:28px;border-radius:50%;background:var(--c);cursor:pointer;box-shadow:inset 0 0 0 1px rgba(0,0,0,.1)}
.sw input:checked+i{box-shadow:0 0 0 2px var(--panel),0 0 0 4px var(--ink)}.sw input:focus-visible+i{outline:2px solid var(--accent)}
"""


def layout(title, body):
    return f"""<!DOCTYPE html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} – Tagwerk Server</title>
<link rel="icon" href="/admin/favicon.ico" sizes="any"><link rel="icon" type="image/png" sizes="32x32" href="/admin/icon-32.png">
<link rel="icon" type="image/png" sizes="192x192" href="/admin/icon-192.png"><link rel="apple-touch-icon" href="/admin/apple-touch-icon.png"><meta name="theme-color" content="#D4552C"><style>{CSS}</style></head><body><main>{body}
<p class="muted" style="margin-top:30px">Tagwerk Server {esc(ver_label())} · <a href="https://github.com/plange-dev/tagwerk-server" style="color:var(--accent)">github.com/plange-dev/tagwerk-server</a></p></main></body></html>"""


def page_setup(app, err="", f=None):
    f = f or {}
    body = f"""<h1>Tag<em>werk</em> Server</h1><p class="sub">Ersteinrichtung – lege deinen Administrator an.</p>
{f'<div class="msg err">{esc(err)}</div>' if err else ''}
<form class="card" method="post" action="/admin/setup" autocomplete="off">
<label for="token">Einrichtungscode</label><input type="text" id="token" name="token" value="{esc(f.get('token',''))}" placeholder="z. B. 4F2A-9C1E-77B0" required>
<p class="muted">Der Code wurde bei der Installation angezeigt. Du findest ihn auch im Log des Servers (<code>docker logs tagwerk</code> bzw. <code>journalctl -u tagwerk-server</code>) oder in der Datei <code>setup-token</code> im Datenordner.</p>
<label for="user">Benutzername</label><input type="text" id="user" name="user" value="{esc(f.get('user',''))}" placeholder="z. B. patrick" required autocapitalize="none">
<div class="row"><div><label for="password">Passwort</label><input type="password" id="password" name="password" minlength="8" required></div>
<div><label for="password2">Passwort wiederholen</label><input type="password" id="password2" name="password2" minlength="8" required></div></div>
<p class="muted">Mit diesem Benutzer meldest du dich hier und in der Tagwerk-App an. Er bekommt die Kalender „Persönlich“ und „Aufgaben“ sowie das Adressbuch „Kontakte“.</p>
<button type="submit">Einrichten</button></form>"""
    return layout("Einrichtung", body)


def page_login(err=""):
    body = f"""<h1>Tag<em>werk</em> Server</h1><p class="sub">Anmelden – mit deinem Tagwerk-Benutzer</p>
{f'<div class="msg err">{esc(err)}</div>' if err else ''}
<form class="card" method="post" action="/admin/login"><label for="user">Benutzername</label><input type="text" id="user" name="user" required autocapitalize="none">
<label for="password">Passwort</label><input type="password" id="password" name="password" required><p></p><button type="submit">Anmelden</button></form>"""
    return layout("Anmelden", body)


KIND_LABEL = {"both": "Termine und Aufgaben", "events": "Termine", "tasks": "Aufgabenliste", "contacts": "Adressbuch"}
COLORS = ["#D4552C", "#E0A030", "#2FA27A", "#1F7AA8", "#7B52C7", "#C2335F", "#5A6B7B", "#8A6A4A"]


def connect_html(base, u, fp):
    return f"""<div class="qr" style="margin-top:10px"><img src="/admin/qr.svg?user={urllib.parse.quote(u)}" alt="QR-Code für {esc(u)}">
<ol class="steps muted"><li>In Tagwerk: Seitenleiste → <b>CalDAV-Konto verbinden</b> → <b>QR-Code scannen</b> – oder den Code einfach mit der Handy-Kamera scannen</li><li>Nur noch das Passwort eingeben – Adresse, Benutzer und Zertifikat sind schon drin</li><li>Ohne Kamera / am PC: diesen Link ins Adressfeld einfügen<div class="mono" style="margin-top:4px;user-select:all">{esc(connect_link(base, u, fp))}</div></li><li>Oder von Hand: Adresse <code>{esc(base)}</code>, Benutzer <code>{esc(u)}</code>{' – dann den Fingerabdruck vergleichen' if fp else ''}</li></ol></div>"""


def color_picker(name, value):
    value = value or COLORS[0]
    opts = "".join(f'<label class="sw" style="--c:{c}"><input type="radio" name="{name}" value="{c}" {"checked" if c.upper() == value.upper() else ""}><i></i></label>' for c in COLORS)
    custom = "" if value.upper() in COLORS else f'<label class="sw" style="--c:{esc(value)}"><input type="radio" name="{name}" value="{esc(value)}" checked><i></i></label>'
    return f'<div class="sws">{opts}{custom}</div>'


PERM_LABEL = {"": "kein Zugriff", "r": "nur lesen", "rw": "lesen und schreiben"}


def member_fields(users, members):
    rows = ""
    for u in users:
        cur = members.get(u, "")
        opts = "".join(f'<option value="{k}" {"selected" if k == cur else ""}>{v}</option>' for k, v in PERM_LABEL.items())
        rows += f'<div class="row" style="margin:4px 0"><span style="flex:1">{esc(u)}</span><select name="m_{esc(u)}" style="flex:1.3">{opts}</select></div>'
    return rows


def shared_card(app, hidden):
    st = app.store
    users = st.users()
    rows = ""
    for sid, sh in sorted(st.shared().items(), key=lambda kv: (st.shared_meta(kv[0]).get("D:displayname") or "").lower()):
        meta = st.shared_meta(sid)
        kind = app._kind_of(meta)
        name = meta.get("D:displayname") or sid
        color = (meta.get("ICAL:calendar-color") or "")[:7]
        mem = sh.get("members", {})
        who = ", ".join(f"{esc(u)}{'' if p == 'rw' else ' (lesen)'}" for u, p in sorted(mem.items())) or "noch niemand"
        dot = f'<i class="dot" style="background:{esc(color or "#8A7B6A")}"></i>' if kind != "contacts" else '<i class="dot book">👥</i>'
        n = st.shared_count(sid)
        rows += f"""<div class="cal">{dot}<div class="calb"><b>{esc(name)}</b><div class="muted">{KIND_LABEL[kind]} · {n} Einträge · {who}</div>
<details><summary>Bearbeiten und Mitglieder</summary><form method="post" style="margin-top:8px">{hidden}<input type="hidden" name="act" value="sh_edit"><input type="hidden" name="sid" value="{esc(sid)}">
<label>Name</label><input type="text" name="name" value="{esc(name)}" maxlength="60" required>{'' if kind == 'contacts' else '<label>Farbe</label>' + color_picker('color', color)}
<label>Mitglieder</label>{member_fields(users, mem)}<p></p><button class="ghost">Speichern</button></form></details>
<details><summary style="color:var(--bad)">Löschen</summary><form method="post" style="margin-top:8px">{hidden}<input type="hidden" name="act" value="sh_del"><input type="hidden" name="sid" value="{esc(sid)}">
<label style="font-weight:400"><input type="checkbox" name="confirm" value="1" required> „{esc(name)}“ für alle Mitglieder mit allen {n} Einträgen endgültig löschen</label><button class="red">Löschen</button></form></details></div></div>"""
    if not rows:
        rows = '<p class="muted">Noch keine geteilten Kalender.</p>'
    return f"""<div class="card"><h2>Geteilte Kalender</h2><p class="muted" style="margin-top:0">Ein gemeinsamer Kalender, eine Aufgabenliste oder ein Adressbuch für mehrere Benutzer – z. B. „Familie“. Jedes Mitglied sieht ihn in der App bei seinen Kalendern; wer „nur lesen“ hat, kann nichts ändern.</p>{rows}
<details style="margin-top:12px"><summary>+ Geteilten Kalender anlegen</summary><form method="post" style="margin-top:8px">{hidden}<input type="hidden" name="act" value="sh_add">
<label>Name</label><input type="text" name="name" placeholder="z. B. Familie, Müllabfuhr, Einkauf" maxlength="60" required>
<label>Art</label><select name="kind"><option value="events">Termine</option><option value="both">Termine und Aufgaben</option><option value="tasks">Aufgabenliste</option><option value="contacts">Adressbuch</option></select>
<label>Farbe</label>{color_picker('color', COLORS[4])}
<label>Mitglieder</label>{member_fields(users, {u: 'rw' for u in users})}<p></p><button>Anlegen</button></form></details></div>"""


def page_dashboard(app, environ, me, msg, err):
    st = app.store
    is_admin = st.is_admin(me)
    base = app._base_url(environ)
    fp = st.fingerprint() if app.tls else None
    csrf = app._csrf(me)
    hidden = f'<input type="hidden" name="csrf" value="{csrf}">'
    port = environ.get("SERVER_PORT", "")
    addrs = [base] + [f"{'https' if app.tls else 'http'}://{ip}:{port}" for ip in local_ips() if ip not in base]

    # ----- Meine Kalender -----
    cal_rows = ""
    for c in app.calendars(me):
        dot = f'<i class="dot" style="background:{esc(c["color"] or "#8A7B6A")}"></i>' if c["kind"] != "contacts" else '<i class="dot book">👤</i>'
        unit = "Kontakte" if c["kind"] == "contacts" else "Einträge"
        if c.get("shared"):
            cal_rows += f"""<div class="cal">{dot}<div class="calb"><b>{esc(c['name'])}</b><span class="badge">👥 geteilt</span><div class="muted">{KIND_LABEL[c['kind']]} · {c['count']} {unit} · {'du kannst lesen und schreiben' if c['shared'] == 'rw' else 'nur lesen'}</div></div></div>"""
            continue
        cal_rows += f"""<div class="cal">{dot}<div class="calb"><b>{esc(c['name'])}</b><div class="muted">{KIND_LABEL[c['kind']]} · {c['count']} {unit}</div>
<details><summary>Bearbeiten</summary><form method="post" style="margin-top:8px">{hidden}<input type="hidden" name="act" value="cal_edit"><input type="hidden" name="slug" value="{esc(c['slug'])}">
<label>Name</label><input type="text" name="name" value="{esc(c['name'])}" maxlength="60" required>{'' if c['kind'] == 'contacts' else '<label>Farbe</label>' + color_picker('color', c['color'])}<p></p><button class="ghost">Speichern</button></form></details>
<details><summary style="color:var(--bad)">Löschen</summary><form method="post" style="margin-top:8px">{hidden}<input type="hidden" name="act" value="cal_del"><input type="hidden" name="slug" value="{esc(c['slug'])}">
<label style="font-weight:400"><input type="checkbox" name="confirm" value="1" required> „{esc(c['name'])}“ mit allen {c['count']} {unit} endgültig löschen</label><button class="red">Löschen</button></form></details></div></div>"""
    if not cal_rows:
        cal_rows = '<p class="muted">Noch keine Kalender.</p>'
    cal_card = f"""<div class="card"><h2>Meine Kalender</h2>{cal_rows}
<details style="margin-top:12px" {'open' if not app.calendars(me) else ''}><summary>+ Kalender anlegen</summary><form method="post" style="margin-top:8px">{hidden}<input type="hidden" name="act" value="cal_add">
<label>Name</label><input type="text" name="name" placeholder="z. B. Arbeit, Familie, Sport" maxlength="60" required>
<label>Art</label><select name="kind"><option value="both">Termine und Aufgaben</option><option value="events">Nur Termine</option><option value="tasks">Aufgabenliste</option><option value="contacts">Adressbuch</option></select>
<label>Farbe</label>{color_picker('color', COLORS[3])}<p></p><button>Anlegen</button></form></details>
<p class="muted">Neue oder geänderte Kalender erscheinen in der Tagwerk-App nach dem Aktualisieren (Symbol beim CalDAV-Konto in der Seitenleiste).</p>
<div class="cal"><i class="dot book">📝</i><div class="calb"><b>Notizen</b><div class="muted">{app.notes.count(me)} Notizen als .md-Dateien · Ordner <code>{esc(base)}/notes/{esc(me)}/</code> – in der Tagwerk-App unter Notizen → Synchronisieren</div></div></div></div>"""

    # ----- Verbindung -----
    conn_card = f"""<div class="card"><h2>Mit der App verbinden</h2>{connect_html(base, me, fp)}
<div class="muted" style="margin-top:12px">Adresse{'n' if len(dict.fromkeys(addrs)) > 1 else ''}: {' · '.join(f'<code>{esc(a)}</code>' for a in dict.fromkeys(addrs))}</div>
{f'<label>Zertifikat-Fingerabdruck (SHA-256)</label><div class="mono">{esc(fp)}</div>' if fp else '<p class="muted">HTTPS ist aus (TAGWERK_TLS=0) – nur hinter einem Proxy oder VPN mit eigener Verschlüsselung nutzen.</p>'}
<p class="muted">Von unterwegs nur über VPN (WireGuard oder Tailscale) – den Server nicht offen ins Internet stellen.</p></div>"""

    pw_card = f"""<div class="card"><h2>Mein Passwort</h2><form method="post" class="row">{hidden}<input type="hidden" name="act" value="passwd"><input type="hidden" name="user" value="{esc(me)}">
<input type="password" name="password" placeholder="Neues Passwort" minlength="8" required><input type="password" name="password2" placeholder="Wiederholen" minlength="8" required><button class="ghost" style="flex:0">Ändern</button></form>
<p class="muted">Danach in der Tagwerk-App beim CalDAV-Konto das neue Passwort eintragen.</p></div>"""

    admin_cards = ""
    if is_admin:
        rows = ""
        for u in st.users():
            cals, items = st.stats(u)
            adm = st.is_admin(u)
            rows += f"""<tr><td><b>{esc(u)}</b>{'<span class="badge">Admin</span>' if adm else ''}{'<span class="badge">du</span>' if u == me else ''}<div class="muted">{cals} Kalender/Listen · {items} Einträge</div>
{'' if u == me else f'<details><summary>Mit der App verbinden</summary>{connect_html(base, u, fp)}</details>'}
<details><summary>Passwort ändern</summary><form method="post" class="row" style="margin-top:8px">{hidden}<input type="hidden" name="act" value="passwd"><input type="hidden" name="user" value="{esc(u)}">
<input type="password" name="password" placeholder="Neues Passwort" minlength="8" required><input type="password" name="password2" placeholder="Wiederholen" minlength="8" required><button class="ghost" style="flex:0">Ändern</button></form></details></td>
<td style="width:1%;white-space:nowrap">{'' if u == me else f'''<form method="post">{hidden}<input type="hidden" name="act" value="admin"><input type="hidden" name="user" value="{esc(u)}"><input type="hidden" name="value" value="{'0' if adm else '1'}"><button class="ghost" style="padding:6px 10px;font-size:13px">{'Admin entziehen' if adm else 'Zum Admin machen'}</button></form>
<details><summary style="color:var(--bad)">Löschen</summary><form method="post">{hidden}<input type="hidden" name="act" value="delete"><input type="hidden" name="user" value="{esc(u)}"><label style="font-weight:400"><input type="checkbox" name="data" value="1"> auch alle Termine, Aufgaben und Kontakte löschen</label><button class="red">Endgültig löschen</button></form></details>'''}</td></tr>"""
        admin_cards = f"""<h2 style="margin:28px 0 10px">Verwaltung <span class="badge">Admin</span></h2>
<div class="card"><h2>Benutzer</h2><p class="muted" style="margin-top:0">Jeder Benutzer meldet sich hier mit seinem eigenen Namen an und verwaltet seine Kalender selbst.</p><table><tr><th>Name</th><th></th></tr>{rows}</table>
<details style="margin-top:12px"><summary>+ Benutzer anlegen</summary><form method="post" style="margin-top:8px" autocomplete="off">{hidden}<input type="hidden" name="act" value="add">
<label>Benutzername</label><input type="text" name="user" required autocapitalize="none" placeholder="z. B. anna">
<div class="row"><div><label>Passwort</label><input type="password" name="password" minlength="8" required></div><div><label>Wiederholen</label><input type="password" name="password2" minlength="8" required></div></div>
<label style="font-weight:400"><input type="checkbox" name="admin" value="1"> darf den Server verwalten (Admin)</label><p></p><button>Anlegen</button></form></details></div>
{shared_card(app, hidden)}
<div class="card"><h2>Erlaubte Web-Adressen (PC-Version)</h2><p class="muted" style="margin-top:0">Von diesen Adressen darf die Tagwerk-Web-App im Browser auf den Server zugreifen (eine pro Zeile).</p>
<form method="post">{hidden}<input type="hidden" name="act" value="cors"><textarea name="origins">{esc(chr(10).join(st.cfg.get('cors_origins', [])))}</textarea><p></p><button class="ghost">Speichern</button></form></div>
<div class="card"><h2>Info</h2><div class="muted">Version {esc(ver_label())} · Daten in <code>{esc(st.dir)}</code></div></div>"""

    body = f"""<div class="top"><div><h1>Tag<em>werk</em> Server</h1><p class="sub">Angemeldet als {esc(me)}{' · Administrator' if is_admin else ''}</p></div><a class="btn ghost" href="/admin/logout">Abmelden</a></div>
{f'<div class="msg ok">{esc(msg)}</div>' if msg else ''}{f'<div class="msg err">{esc(err)}</div>' if err else ''}
{cal_card}{conn_card}{'' if is_admin else pw_card}{admin_cards}"""
    return layout("Mein Konto", body)
