"""Rechte für Radicale: jeder Benutzer nur seine eigenen Kalender – plus geteilte Kalender.

Geteilte Kalender liegen einmal im Datenordner unter ``shared/<id>/`` und erscheinen bei
jedem Mitglied als Verknüpfung ``/<benutzer>/<id>/``. Ob ein Mitglied nur lesen oder auch
schreiben darf, steht in ``config.json`` und wird bei jeder Anfrage frisch geprüft.
"""
from radicale import pathutils
from radicale.rights import owner_only

STORE = None  # wird von make_radicale gesetzt


class Rights(owner_only.Rights):
    def authorization(self, user, *args):
        path = args[-1]
        perm = super().authorization(user, *args) if len(args) > 1 else super().authorization(user, set(), path)
        if not perm or STORE is None:
            return perm
        parts = pathutils.strip_path(path).split("/")
        if len(parts) >= 2 and parts[1].startswith("geteilt-"):
            return STORE.shared_perm(user, parts[1]) or ""
        return perm
