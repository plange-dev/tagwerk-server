"""Notizen-Ordner: ein kleines WebDAV für Markdown-Dateien unter /notes/<benutzer>/.

Jede Notiz ist eine Datei (z. B. „Einkauf.md“) im Ordner <daten>/notes/<benutzer>/.
Unterstützt wird genau das, was die Tagwerk-App, Nextcloud-kompatible Notiz-Apps und
Datei-Manager brauchen: OPTIONS, PROPFIND, GET/HEAD, PUT, DELETE, MOVE, MKCOL.
"""
import base64
import hashlib
import hmac
import os
import re
import threading
import time
import urllib.parse
from email.utils import formatdate
from xml.sax.saxutils import escape

MAX_SIZE = 2 * 1024 * 1024
NAME_RE = re.compile(r"^[^/\\\x00-\x1f]{1,200}$")
_lock = threading.Lock()


class AuthCache:
    """Merkt sich erfolgreiche Anmeldungen kurz, damit nicht jede Anfrage bcrypt rechnet."""

    def __init__(self, store, ttl=300):
        self.store, self.ttl, self._ok = store, ttl, {}

    def check(self, user, password):
        key = hashlib.sha256(f"{user}\x00{password}".encode()).hexdigest()
        now = time.time()
        if self._ok.get(key, 0) > now:
            return True
        if self.store.check(user, password):
            self._ok[key] = now + self.ttl
            if len(self._ok) > 500:
                self._ok = {k: v for k, v in self._ok.items() if v > now}
            return True
        return False


def etag_of(data):
    return '"' + hashlib.sha1(data).hexdigest()[:20] + '"'


def http_date(ts):
    return formatdate(ts, usegmt=True)


class NotesDav:
    def __init__(self, store):
        self.store = store
        self.root = os.path.join(store.dir, "notes")
        os.makedirs(self.root, exist_ok=True)
        self.auth = AuthCache(store)

    # ---------- Hilfen ----------
    def user_dir(self, user):
        d = os.path.join(self.root, user)
        os.makedirs(d, exist_ok=True)
        return d

    def count(self, user):
        d = os.path.join(self.root, user)
        return sum(1 for f in os.listdir(d) if not f.startswith(".")) if os.path.isdir(d) else 0

    def _auth(self, environ):
        h = environ.get("HTTP_AUTHORIZATION", "")
        if not h.lower().startswith("basic "):
            return None
        try:
            user, _, pw = base64.b64decode(h[6:].strip()).decode("utf-8").partition(":")
        except Exception:
            return None
        user = user.strip().lower()
        if user in self.store.users() and self.auth.check(user, pw):
            return user
        time.sleep(1)
        return None

    @staticmethod
    def _resp(start_response, status, body=b"", headers=()):
        if isinstance(body, str):
            body = body.encode("utf-8")
        hs = [("Content-Length", str(len(body))), ("Cache-Control", "no-store")] + list(headers)
        start_response(status, hs)
        return [body]

    def _parse(self, path):
        """/notes/<user>/[datei] → (user, dateiname oder None)"""
        parts = path.split("/")
        # ['', 'notes', user, file?]
        if len(parts) < 3 or parts[1] != "notes" or not parts[2]:
            return None, None, False
        user = urllib.parse.unquote(parts[2]).lower()
        rest = [urllib.parse.unquote(p) for p in parts[3:] if p != ""]
        if len(rest) > 1:
            return user, None, True  # Unterordner werden nicht unterstützt
        return user, (rest[0] if rest else None), False

    def _file(self, user, name):
        if not name or not NAME_RE.match(name) or name in (".", "..") or name.startswith("."):
            return None
        return os.path.join(self.user_dir(user), name)

    # ---------- WSGI ----------
    def __call__(self, environ, start_response, cors=()):
        method = environ.get("REQUEST_METHOD", "GET").upper()
        path = environ.get("PATH_INFO") or "/"
        base_hdr = list(cors) + [("DAV", "1"), ("MS-Author-Via", "DAV")]

        def sr(status, headers, exc_info=None):
            names = {h[0].lower() for h in headers}
            return start_response(status, list(headers) + [h for h in base_hdr if h[0].lower() not in names])

        if method == "OPTIONS":
            return self._resp(sr, "200 OK", headers=[("Allow", "OPTIONS, GET, HEAD, PUT, DELETE, PROPFIND, MKCOL, MOVE")])
        me = self._auth(environ)
        if not me:
            return self._resp(sr, "401 Unauthorized", "Anmeldung erforderlich",
                              [("WWW-Authenticate", 'Basic realm="Tagwerk Server", charset="UTF-8"'), ("Content-Type", "text/plain; charset=utf-8")])
        user, name, nested = self._parse(path)
        if nested:
            return self._resp(sr, "403 Forbidden", "Unterordner werden nicht unterstützt")
        if user is None:
            if method == "PROPFIND":  # /notes/ → nur der eigene Ordner
                return self._propfind_list(sr, environ, me, root_only=True)
            return self._resp(sr, "404 Not Found")
        if user != me:
            return self._resp(sr, "403 Forbidden", "Nur der eigene Notizen-Ordner")
        if name is None:
            if method == "PROPFIND":
                return self._propfind_list(sr, environ, me)
            if method == "MKCOL":
                return self._resp(sr, "405 Method Not Allowed", "Den Ordner gibt es schon")
            if method in ("GET", "HEAD"):
                files = sorted(f for f in os.listdir(self.user_dir(me)) if not f.startswith("."))
                return self._resp(sr, "200 OK", "\n".join(files) + "\n", [("Content-Type", "text/plain; charset=utf-8")])
            return self._resp(sr, "405 Method Not Allowed")
        fp = self._file(me, name)
        if not fp:
            return self._resp(sr, "400 Bad Request", "Ungültiger Dateiname")
        with _lock:
            if method in ("GET", "HEAD"):
                return self._get(sr, fp, method)
            if method == "PROPFIND":
                if not os.path.isfile(fp):
                    return self._resp(sr, "404 Not Found")
                return self._multistatus(sr, [self._entry(path, fp)])
            if method == "PUT":
                return self._put(sr, environ, fp)
            if method == "DELETE":
                return self._delete(sr, environ, fp)
            if method == "MOVE":
                return self._move(sr, environ, fp, me)
            if method == "MKCOL":
                return self._resp(sr, "403 Forbidden", "Unterordner werden nicht unterstützt")
        return self._resp(sr, "405 Method Not Allowed")

    # ---------- Methoden ----------
    def _get(self, sr, fp, method):
        if not os.path.isfile(fp):
            return self._resp(sr, "404 Not Found")
        with open(fp, "rb") as f:
            data = f.read()
        ctype = "text/markdown; charset=utf-8" if fp.lower().endswith(".md") else "text/plain; charset=utf-8"
        hs = [("Content-Type", ctype), ("ETag", etag_of(data)), ("Last-Modified", http_date(os.path.getmtime(fp)))]
        if method == "HEAD":
            sr("200 OK", hs + [("Content-Length", str(len(data)))])
            return [b""]
        return self._resp(sr, "200 OK", data, hs)

    def _current_etag(self, fp):
        if not os.path.isfile(fp):
            return None
        with open(fp, "rb") as f:
            return etag_of(f.read())

    def _preconditions(self, environ, fp):
        cur = self._current_etag(fp)
        im = environ.get("HTTP_IF_MATCH")
        inm = environ.get("HTTP_IF_NONE_MATCH")
        if im and (cur is None or (im.strip() != "*" and cur not in [x.strip() for x in im.split(",")])):
            return False
        if inm and inm.strip() == "*" and cur is not None:
            return False
        return True

    def _put(self, sr, environ, fp):
        if not self._preconditions(environ, fp):
            return self._resp(sr, "412 Precondition Failed")
        try:
            n = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            n = 0
        if n > MAX_SIZE:
            return self._resp(sr, "413 Payload Too Large", "Notiz zu groß (max. 2 MB)")
        data = environ["wsgi.input"].read(n) if n else b""
        existed = os.path.isfile(fp)
        tmp = fp + ".tmp-tagwerk"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, fp)
        return self._resp(sr, "204 No Content" if existed else "201 Created", headers=[("ETag", etag_of(data))])

    def _delete(self, sr, environ, fp):
        if not os.path.isfile(fp):
            return self._resp(sr, "404 Not Found")
        if not self._preconditions(environ, fp):
            return self._resp(sr, "412 Precondition Failed")
        os.remove(fp)
        return self._resp(sr, "204 No Content")

    def _move(self, sr, environ, fp, me):
        if not os.path.isfile(fp):
            return self._resp(sr, "404 Not Found")
        if not self._preconditions(environ, fp):
            return self._resp(sr, "412 Precondition Failed")
        dest = environ.get("HTTP_DESTINATION", "")
        dpath = urllib.parse.urlparse(dest).path if dest else ""
        duser, dname, nested = self._parse(dpath)
        if nested or duser != me or not dname:
            return self._resp(sr, "403 Forbidden", "Ziel muss im eigenen Notizen-Ordner liegen")
        target = self._file(me, dname)
        if not target:
            return self._resp(sr, "400 Bad Request", "Ungültiger Dateiname")
        exists = os.path.isfile(target)
        if exists and environ.get("HTTP_OVERWRITE", "T").upper() == "F" and os.path.abspath(target) != os.path.abspath(fp):
            return self._resp(sr, "412 Precondition Failed")
        os.replace(fp, target)
        return self._resp(sr, "204 No Content" if exists else "201 Created")

    def _entry(self, href, fp=None, is_dir=False, name=None):
        if is_dir:
            props = (f"<D:displayname>{escape(name or '')}</D:displayname><D:resourcetype><D:collection/></D:resourcetype>"
                     f"<D:getlastmodified>{http_date(os.path.getmtime(fp))}</D:getlastmodified>")
        else:
            with open(fp, "rb") as f:
                data = f.read()
            ctype = "text/markdown" if fp.lower().endswith(".md") else "text/plain"
            props = (f"<D:displayname>{escape(os.path.basename(fp))}</D:displayname><D:resourcetype/>"
                     f"<D:getcontentlength>{len(data)}</D:getcontentlength><D:getcontenttype>{ctype}</D:getcontenttype>"
                     f"<D:getetag>{escape(etag_of(data))}</D:getetag><D:getlastmodified>{http_date(os.path.getmtime(fp))}</D:getlastmodified>")
        return f"<D:response><D:href>{escape(href)}</D:href><D:propstat><D:prop>{props}</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>"

    def _multistatus(self, sr, entries):
        body = '<?xml version="1.0" encoding="utf-8"?><D:multistatus xmlns:D="DAV:">' + "".join(entries) + "</D:multistatus>"
        return self._resp(sr, "207 Multi-Status", body, [("Content-Type", "application/xml; charset=utf-8")])

    def _propfind_list(self, sr, environ, me, root_only=False):
        d = self.user_dir(me)
        q = urllib.parse.quote
        if root_only:
            return self._multistatus(sr, [self._entry(f"/notes/{q(me)}/", d, True, "Notizen")])
        entries = [self._entry(f"/notes/{q(me)}/", d, True, "Notizen")]
        if environ.get("HTTP_DEPTH", "1") != "0":
            for f in sorted(os.listdir(d)):
                p = os.path.join(d, f)
                if f.startswith(".") or not os.path.isfile(p):
                    continue
                entries.append(self._entry(f"/notes/{q(me)}/{q(f)}", p))
        return self._multistatus(sr, entries)
