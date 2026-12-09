"""Selbsttest: Server starten, einrichten, CalDAV prüfen (ohne Netz, ohne TLS)."""
import io
import os
import re
import sys
import tempfile
import urllib.parse
from wsgiref.util import setup_testing_defaults

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from tagwerk_server.app import App  # noqa: E402


def call(app, method, path, body=b"", headers=None):
    env = {}
    setup_testing_defaults(env)
    env.update({"REQUEST_METHOD": method, "PATH_INFO": path, "wsgi.input": io.BytesIO(body), "CONTENT_LENGTH": str(len(body))})
    for k, v in (headers or {}).items():
        env["HTTP_" + k.upper().replace("-", "_") if k.lower() not in ("content-type",) else "CONTENT_TYPE"] = v
    out = {}

    def sr(status, hdrs, exc=None):
        out["status"] = int(status.split()[0])
        out["headers"] = dict(hdrs)
    data = b"".join(app(env, sr))
    return out["status"], out["headers"], data


with tempfile.TemporaryDirectory() as d:
    app = App(d, tls=False)
    tok = app.store.setup_token()
    assert re.match(r"^[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}$", tok), tok
    s, h, _ = call(app, "GET", "/")
    assert s == 302 and h["Location"] == "/admin/", (s, h)
    form = urllib.parse.urlencode({"token": tok, "user": "test", "password": "geheim123", "password2": "geheim123"}).encode()
    s, h, _ = call(app, "POST", "/admin/setup", form, {"content-type": "application/x-www-form-urlencoded"})
    assert s == 303 and "tw_admin=" in h.get("Set-Cookie", ""), (s, h)
    assert app.store.setup_token() is None
    import base64
    auth = "Basic " + base64.b64encode(b"test:geheim123").decode()
    s, _, body = call(app, "PROPFIND", "/test/", b'<?xml version="1.0"?><propfind xmlns="DAV:"><prop><displayname/></prop></propfind>', {"Depth": "1", "Authorization": auth})
    assert s == 207 and "Persönlich".encode() in body and b"Aufgaben" in body, (s, body[:300])
    s, _, _ = call(app, "PROPFIND", "/test/", b"", {"Depth": "0", "Authorization": "Basic " + base64.b64encode(b"test:falsch").decode()})
    assert s == 401, s
    # Kalender anlegen, umbenennen, löschen
    n = app.cal_create("test", "Arbeit", "events", "#1F7AA8")
    cals = {c["name"]: c for c in app.calendars("test")}
    assert "Arbeit" in cals and cals["Arbeit"]["kind"] == "events", cals
    app.cal_update("test", cals["Arbeit"]["slug"], "Job", "#C2335F")
    cals = {c["name"]: c for c in app.calendars("test")}
    assert "Job" in cals and cals["Job"]["color"] == "#C2335F", cals
    app.cal_delete("test", cals["Job"]["slug"])
    assert "Job" not in {c["name"] for c in app.calendars("test")}
    try:
        app.cal_delete("test", "../x")
        raise AssertionError("ungültiger Name wurde akzeptiert")
    except ValueError:
        pass
    # Notizen-Ordner
    s, _, body = call(app, "GET", "/.well-known/tagwerk")
    assert s == 200 and b'"notes"' in body, (s, body)
    h = {"Authorization": auth}
    s, hd, _ = call(app, "PUT", "/notes/test/Idee.md", "Idee\n- [ ] testen".encode(), dict(h, **{"If-None-Match": "*"}))
    assert s == 201, s
    etag = {k.lower(): v for k, v in hd.items()}["etag"]
    s, _, _ = call(app, "PUT", "/notes/test/Idee.md", b"x", dict(h, **{"If-Match": '"alt"'}))
    assert s == 412, s
    s, _, body = call(app, "PROPFIND", "/notes/test/", b"", dict(h, Depth="1"))
    assert s == 207 and b"Idee.md" in body and etag.encode() in body, (s, body[:300])
    s, _, _ = call(app, "MOVE", "/notes/test/Idee.md", b"", dict(h, Destination="http://x/notes/test/Neu.md"))
    assert s == 201, s
    s, _, body = call(app, "GET", "/notes/test/Neu.md", b"", h)
    assert s == 200 and body.startswith("Idee".encode()), (s, body)
    s, _, _ = call(app, "GET", "/notes/andere/Neu.md", b"", h)
    assert s == 403, s
    s, _, _ = call(app, "DELETE", "/notes/test/Neu.md", b"", h)
    assert s == 204, s
    print("Selbsttest ok")
