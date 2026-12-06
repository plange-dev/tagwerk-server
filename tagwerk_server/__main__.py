"""Startet den Tagwerk Server: python -m tagwerk_server"""
import argparse
import os
import sys

from cheroot import wsgi
from cheroot.ssl.builtin import BuiltinSSLAdapter

from . import __version__
from .app import App
from .store import local_ips


def main():
    p = argparse.ArgumentParser(description="Tagwerk Server – Kalender, Aufgaben und Kontakte selbst hosten")
    p.add_argument("--data", default=os.environ.get("TAGWERK_DATA", "/var/lib/tagwerk"), help="Datenordner")
    p.add_argument("--host", default=os.environ.get("TAGWERK_HOST", "0.0.0.0"))
    p.add_argument("--port", type=int, default=int(os.environ.get("TAGWERK_PORT", "5232")))
    p.add_argument("--no-tls", action="store_true", default=os.environ.get("TAGWERK_TLS", "1") in ("0", "false", "no"),
                   help="ohne HTTPS (nur hinter Proxy/VPN mit eigener Verschlüsselung)")
    p.add_argument("--print-token", action="store_true", help="Einrichtungscode ausgeben und beenden")
    a = p.parse_args()

    app = App(a.data, tls=not a.no_tls)
    if a.print_token:
        print(app.store.setup_token() or "")
        return
    if not a.no_tls:
        app.store.ensure_cert()
    scheme = "http" if a.no_tls else "https"
    server = wsgi.Server((a.host, a.port), app, numthreads=8, server_name="Tagwerk Server")
    if not a.no_tls:
        server.ssl_adapter = BuiltinSSLAdapter(app.store.cert, app.store.key)

    print(f"Tagwerk Server {__version__} läuft auf Port {a.port} ({scheme})", flush=True)
    for ip in local_ips() or ["localhost"]:
        print(f"  Verwaltung: {scheme}://{ip}:{a.port}/admin/", flush=True)
    fp = app.store.fingerprint()
    if fp and not a.no_tls:
        print(f"  Zertifikat (SHA-256): {fp}", flush=True)
    tok = app.store.setup_token()
    if tok:
        print("", flush=True)
        print("  ┌────────────────────────────────────────────┐", flush=True)
        print(f"  │  Einrichtungscode:  {tok:<23}│", flush=True)
        print("  │  Im Browser unter /admin/ eingeben.        │", flush=True)
        print("  └────────────────────────────────────────────┘", flush=True)
    try:
        server.start()
    except KeyboardInterrupt:
        server.stop()
        sys.exit(0)


if __name__ == "__main__":
    main()
