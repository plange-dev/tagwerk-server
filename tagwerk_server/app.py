"""WSGI-Anwendung: Radicale (CalDAV/CardDAV) + Einrichtungsseite unter /admin/."""
import base64
import hashlib
import hmac
import html
import io
import time
import urllib.parse

import segno
from radicale import Application as RadicaleApp
from radicale import config as rconfig

from . import __version__
from .store import Store, local_ips

DAV_METHODS = "GET, HEAD, POST, PUT, DELETE, OPTIONS, PROPFIND, PROPPATCH, REPORT, MKCOL, MKCALENDAR, MOVE, COPY"
DAV_HEADERS = "Authorization, Content-Type, Depth, If-Match, If-None-Match, Prefer, Destination, Overwrite"
SESSION_TTL = 12 * 3600


def esc(x):
    return html.escape(str(x), quote=True)


def make_radicale(store):
    conf = rconfig.load()
    conf.update({
        "auth": {"type": "htpasswd", "htpasswd_filename": store.htpasswd, "htpasswd_encryption": "bcrypt", "delay": "1"},
        "storage": {"filesystem_folder": store.collections},
        "rights": {"type": "owner_only"},
        "web": {"type": "none"},
        "logging": {"level": "warning"},
    }, "tagwerk", privileged=True)
    return RadicaleApp(conf)


class App:
    def __init__(self, data_dir, tls=True):
        self.store = Store(data_dir)
        self.tls = tls
        self.dav = make_radicale(self.store)
        self.store.setup_token()

    # ---------- WSGI ----------
    def __call__(self, environ, start_response):
        path = environ.get("PATH_INFO") or "/"
        method = environ.get("REQUEST_METHOD", "GET").upper()
        origin = environ.get("HTTP_ORIGIN")
        cors = self._cors(origin)
        if path == "/admin" or path.startswith("/admin/"):
            return self.admin(environ, start_response)
        if method == "OPTIONS" and origin and environ.get("HTTP_ACCESS_CONTROL_REQUEST_METHOD"):
            start_response("204 No Content", cors + [("Content-Length", "0")])
            return [b""]
        if path in ("/", "") and method in ("GET", "HEAD") and "HTTP_AUTHORIZATION" not in environ:
            start_response("302 Found", [("Location", "/admin/"), ("Content-Length", "0")])
            return [b""]

        def sr(status, headers, exc_info=None):
            names = {h[0].lower() for h in headers}
            extra = [h for h in cors if h[0].lower() not in names]
            return start_response(status, list(headers) + extra, exc_info) if exc_info else start_response(status, list(headers) + extra)
        return self.dav(environ, sr)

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
                        if user in self.store.users() and self.store.is_admin(user):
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
            if st.check(u, f.get("password") or "") and st.is_admin(u):
                return self._redirect(start_response, "/admin/", [self._cookie(u)])
            time.sleep(1.5)
            msg = "Anmeldung fehlgeschlagen." if not st.check(u, f.get("password") or "") else "Dieser Benutzer ist kein Administrator."
            return self._html(start_response, page_login(msg), "401 Unauthorized")
        if not user:
            return self._html(start_response, page_login())
        if sub == "logout":
            return self._redirect(start_response, "/admin/", [("Set-Cookie", "tw_admin=; Path=/admin; Max-Age=0")])
        if sub == "qr.svg":
            q = urllib.parse.parse_qs(environ.get("QUERY_STRING", ""))
            u = (q.get("user") or [""])[0]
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
            try:
                if act == "add":
                    if f.get("password") != f.get("password2"):
                        raise ValueError("Die Passwörter stimmen nicht überein.")
                    n = st.add_user(f.get("user", ""), f.get("password", ""), admin=f.get("admin") == "1")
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
"""


def layout(title, body):
    return f"""<!DOCTYPE html><html lang="de"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} – Tagwerk Server</title><style>{CSS}</style></head><body><main>{body}
<p class="muted" style="margin-top:30px">Tagwerk Server {esc(__version__)} · <a href="https://github.com/plange-dev/tagwerk-server" style="color:var(--accent)">github.com/plange-dev/tagwerk-server</a></p></main></body></html>"""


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
    body = f"""<h1>Tag<em>werk</em> Server</h1><p class="sub">Anmelden zur Verwaltung</p>
{f'<div class="msg err">{esc(err)}</div>' if err else ''}
<form class="card" method="post" action="/admin/login"><label for="user">Benutzername</label><input type="text" id="user" name="user" required autocapitalize="none">
<label for="password">Passwort</label><input type="password" id="password" name="password" required><p></p><button type="submit">Anmelden</button></form>"""
    return layout("Anmelden", body)


def page_dashboard(app, environ, me, msg, err):
    st = app.store
    base = app._base_url(environ)
    fp = st.fingerprint() if app.tls else None
    csrf = app._csrf(me)
    hidden = f'<input type="hidden" name="csrf" value="{csrf}">'
    port = environ.get("SERVER_PORT", "")
    addrs = [base] + [f"{'https' if app.tls else 'http'}://{ip}:{port}" for ip in local_ips() if ip not in base]
    rows = ""
    for u in st.users():
        cals, items = st.stats(u)
        adm = st.is_admin(u)
        rows += f"""<tr><td><b>{esc(u)}</b>{'<span class="badge">Admin</span>' if adm else ''}{'<span class="badge">du</span>' if u == me else ''}<div class="muted">{cals} Kalender/Listen · {items} Einträge</div>
<details><summary>Mit der App verbinden</summary><div class="qr" style="margin-top:10px"><img src="/admin/qr.svg?user={urllib.parse.quote(u)}" alt="QR-Code für {esc(u)}">
<ol class="steps muted"><li>In Tagwerk: Seitenleiste → <b>CalDAV-Konto verbinden</b> → <b>QR-Code scannen</b> – oder den Code einfach mit der Handy-Kamera scannen</li><li>Nur noch das Passwort eingeben – Adresse, Benutzer und Zertifikat sind schon drin</li><li>Ohne Kamera / am PC: diesen Link ins Adressfeld einfügen<div class="mono" style="margin-top:4px;user-select:all">{esc(connect_link(base, u, fp))}</div></li><li>Oder von Hand: Adresse <code>{esc(base)}</code>, Benutzer <code>{esc(u)}</code>{' – dann den Fingerabdruck oben vergleichen' if fp else ''}</li></ol></div></details>
<details><summary>Passwort ändern</summary><form method="post" class="row" style="margin-top:8px">{hidden}<input type="hidden" name="act" value="passwd"><input type="hidden" name="user" value="{esc(u)}">
<input type="password" name="password" placeholder="Neues Passwort" minlength="8" required><input type="password" name="password2" placeholder="Wiederholen" minlength="8" required><button class="ghost" style="flex:0">Ändern</button></form></details></td>
<td style="width:1%;white-space:nowrap">{'' if u == me else f'''<form method="post">{hidden}<input type="hidden" name="act" value="admin"><input type="hidden" name="user" value="{esc(u)}"><input type="hidden" name="value" value="{'0' if adm else '1'}"><button class="ghost" style="padding:6px 10px;font-size:13px">{'Admin entziehen' if adm else 'Zum Admin machen'}</button></form>
<details><summary style="color:var(--bad)">Löschen</summary><form method="post">{hidden}<input type="hidden" name="act" value="delete"><input type="hidden" name="user" value="{esc(u)}"><label style="font-weight:400"><input type="checkbox" name="data" value="1"> auch alle Termine, Aufgaben und Kontakte löschen</label><button class="red">Endgültig löschen</button></form></details>'''}</td></tr>"""
    body = f"""<div class="top"><div><h1>Tag<em>werk</em> Server</h1><p class="sub">Angemeldet als {esc(me)}</p></div><a class="btn ghost" href="/admin/logout">Abmelden</a></div>
{f'<div class="msg ok">{esc(msg)}</div>' if msg else ''}{f'<div class="msg err">{esc(err)}</div>' if err else ''}
<div class="card"><h2>Verbindung</h2>
<p class="muted" style="margin-top:0">In der Tagwerk-App unter „CalDAV-Konto verbinden“ eintragen – auch Thunderbird, DAVx⁵, Apple Kalender &amp; Co. funktionieren.</p>
{''.join(f'<div><code>{esc(a)}</code></div>' for a in dict.fromkeys(addrs))}
{f'<label>Zertifikat-Fingerabdruck (SHA-256)</label><div class="mono">{esc(fp)}</div><p class="muted">Der Server nutzt ein selbst erstelltes Zertifikat. Die App fragt beim ersten Verbinden nach – vergleiche dann diesen Fingerabdruck. Am PC im Browser einmal <code>{esc(base)}</code> öffnen und die Warnung bestätigen.</p>' if fp else '<p class="muted">HTTPS ist aus (TAGWERK_TLS=0) – nur hinter einem Proxy oder VPN mit eigener Verschlüsselung nutzen.</p>'}
<p class="muted">Von unterwegs: nur über VPN (WireGuard oder Tailscale) – den Server nicht offen ins Internet stellen.</p></div>
<div class="card"><h2>Benutzer</h2><table><tr><th>Name</th><th></th></tr>{rows}</table>
<details style="margin-top:12px"><summary>+ Benutzer anlegen</summary><form method="post" style="margin-top:8px" autocomplete="off">{hidden}<input type="hidden" name="act" value="add">
<label>Benutzername</label><input type="text" name="user" required autocapitalize="none" placeholder="z. B. anna">
<div class="row"><div><label>Passwort</label><input type="password" name="password" minlength="8" required></div><div><label>Wiederholen</label><input type="password" name="password2" minlength="8" required></div></div>
<label style="font-weight:400"><input type="checkbox" name="admin" value="1"> darf den Server verwalten (Admin)</label><p></p><button>Anlegen</button></form></details></div>
<div class="card"><h2>Erlaubte Web-Adressen (PC-Version)</h2><p class="muted" style="margin-top:0">Von diesen Adressen darf die Tagwerk-Web-App im Browser auf den Server zugreifen (eine pro Zeile).</p>
<form method="post">{hidden}<input type="hidden" name="act" value="cors"><textarea name="origins">{esc(chr(10).join(st.cfg.get('cors_origins', [])))}</textarea><p></p><button class="ghost">Speichern</button></form></div>
<div class="card"><h2>Info</h2><div class="muted">Version {esc(__version__)} · Daten in <code>{esc(st.dir)}</code></div></div>"""
    return layout("Verwaltung", body)
