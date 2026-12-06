"""Lokale Oberfläche und JSON-API des Preiswächters."""

import hashlib
import hmac
import json
import re
import secrets
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from validierung import nummer_maskieren, produkt_validieren, quelle_validieren


PORT = 8765
DIENST_KENNUNG = "preiswaechter"
WEBORDNER = Path(__file__).resolve().parent / "web"
DATEIEN = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/favicon.ico": ("../preiswaechter.ico", "image/vnd.microsoft.icon"),
    "/farbschema.js": ("farbschema.js", "text/javascript; charset=utf-8"),
    "/stil.css": ("stil.css", "text/css; charset=utf-8"),
    "/oberflaeche.js": ("oberflaeche.js", "text/javascript; charset=utf-8"),
}
PRODUKTPFAD = re.compile(r"/api/produkte/([A-Za-z0-9_-]{1,128})\Z")
MAX_BODY = 8 * 1024 * 1024


def empfaenger_maskieren(daten):
    return {**daten, "empfaenger": [nummer_maskieren(nummer) for nummer in daten["empfaenger"]]}


class Webserver(ThreadingHTTPServer):
    def __init__(self, store, service, port):
        super().__init__(("127.0.0.1", port), Anfrage)
        self.store = store
        self.service = service
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.host}"
        self.csrf_token = secrets.token_urlsafe(32)

    def handle_error(self, request, client_address):
        # HTTP-Anfragen und Fehler aus Verbindungen können Benutzerdaten enthalten.
        pass


class Anfrage(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(15)
        super().setup()

    def log_message(self, format, *args):
        pass

    def antwort(self, status, inhalt, typ, *, etag=None):
        self.send_response(status)
        self.send_header("Content-Type", typ)
        if status != HTTPStatus.NOT_MODIFIED:
            self.send_header("Content-Length", str(len(inhalt)))
        self.send_header("Cache-Control", "no-cache" if etag else "no-store")
        if etag:
            self.send_header("ETag", etag)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
            "form-action 'self'; object-src 'none'",
        )
        self.end_headers()
        if status != HTTPStatus.NOT_MODIFIED:
            self.wfile.write(inhalt)

    def datei_antwort(self, datei, typ):
        inhalt = (WEBORDNER / datei).read_bytes()
        etag = f'"{hashlib.sha256(inhalt).hexdigest()}"'
        bedingung = ",".join(self.headers.get_all("If-None-Match", [])).strip()
        etags = {wert.strip().removeprefix("W/") for wert in bedingung.split(",")}
        status = HTTPStatus.NOT_MODIFIED if bedingung == "*" or etag in etags else HTTPStatus.OK
        self.antwort(status, inhalt, typ, etag=etag)

    def json_antwort(self, status, daten):
        inhalt = json.dumps(daten, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.antwort(status, inhalt, "application/json; charset=utf-8")

    def body_lesen(self):
        laengen = self.headers.get_all("Content-Length") or []
        if self.headers.get_all("Transfer-Encoding") or len(laengen) > 1:
            raise ValueError("Ungültige Länge der Anfrage.")
        if self.command == "DELETE" and (not laengen or laengen == ["0"]):
            return {}
        if not laengen or not re.fullmatch(r"[0-9]{1,7}", laengen[0]):
            raise ValueError("Ungültige Länge der Anfrage.")
        laenge = int(laengen[0])
        if not 0 < laenge <= MAX_BODY:
            raise ValueError("Ungültige Länge der Anfrage.")
        if not self.headers.get_all("Content-Type") or self.headers.get_content_type() != "application/json":
            raise ValueError("Die Anfrage muss JSON enthalten.")
        try:
            daten = json.loads(self.rfile.read(laenge).decode("utf-8"))
        except (ValueError, RecursionError):
            raise ValueError("Ungültiges JSON.") from None
        if not isinstance(daten, dict):
            raise ValueError("Die Anfrage muss ein JSON-Objekt enthalten.")
        return daten

    def do_GET(self):
        self.bearbeiten()

    def do_POST(self):
        self.bearbeiten()

    def do_PUT(self):
        self.bearbeiten()

    def do_DELETE(self):
        self.bearbeiten()

    def bearbeiten(self):
        if self.headers.get_all("Host") != [self.server.host]:
            self.json_antwort(HTTPStatus.FORBIDDEN, {"fehler": "Ungültiger Host."})
            return
        try:
            if self.command == "GET" and self.path in DATEIEN:
                self.datei_antwort(*DATEIEN[self.path])
                return
            if self.command != "GET":
                tokens = self.headers.get_all("X-CSRF-Token") or []
                if (self.headers.get_all("Origin") != [self.server.origin]
                        or len(tokens) != 1
                        or not hmac.compare_digest(tokens[0].encode("utf-8"), self.server.csrf_token.encode("ascii"))):
                    self.json_antwort(HTTPStatus.FORBIDDEN, {"fehler": "Ungültige Sitzung. Bitte die Seite neu laden."})
                    return
                daten = self.body_lesen()
            else:
                daten = {}
            status, ergebnis = self.api(daten)
        except KeyError:
            status, ergebnis = HTTPStatus.NOT_FOUND, {"fehler": "Produkt oder Seite wurde nicht gefunden."}
        except ValueError as exc:
            status, ergebnis = HTTPStatus.BAD_REQUEST, {"fehler": str(exc)}
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        except Exception:
            status, ergebnis = HTTPStatus.INTERNAL_SERVER_ERROR, {"fehler": "Die Anfrage konnte nicht verarbeitet werden."}
        self.json_antwort(status, ergebnis)

    def api(self, daten):
        store, service = self.server.store, self.server.service
        route = self.command, self.path
        if route == ("GET", "/api/gesundheit"):
            return HTTPStatus.OK, {"dienst": DIENST_KENNUNG}
        if route == ("GET", "/api/session"):
            return HTTPStatus.OK, {"csrf_token": self.server.csrf_token}
        if route == ("GET", "/api/dashboard"):
            return HTTPStatus.OK, {"bot": service.status(), "produkte": list(map(empfaenger_maskieren, store.produkte()))}
        if route == ("POST", "/api/pruefen"):
            if not service.request_check():
                return HTTPStatus.CONFLICT, {"fehler": "Eine Prüfung läuft bereits oder ist vorgemerkt."}
            return HTTPStatus.ACCEPTED, {"angefordert": True}
        if route == ("POST", "/api/produkte"):
            return HTTPStatus.CREATED, empfaenger_maskieren(store.produkt_anlegen(daten))
        if route == ("POST", "/api/quellen/testen"):
            if daten.keys() - {"quelle", "produkt", "produkt_id"}:
                raise ValueError("Unbekannte Felder beim Quellentest.")
            quelle = quelle_validieren(daten.get("quelle"))
            produkt = daten.get("produkt")
            produkt_id = daten.get("produkt_id")
            if produkt is not None:
                if not isinstance(produkt, dict) or produkt.keys() - {"name", "ean", "suchbegriffe"}:
                    raise ValueError("Beim Quellentest sind Produktname, EAN und Suchbegriffe möglich.")
                daten_validiert = produkt_validieren(produkt | {"preis_max": 1})
                produkt = {key: daten_validiert[key] for key in ("name", "ean", "suchbegriffe")}
            if produkt_id is not None:
                if not isinstance(produkt_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", produkt_id):
                    raise ValueError("Die Produkt-ID ist ungültig.")
                gespeichert = store.produkt(produkt_id)
                if produkt is None:
                    produkt = {key: gespeichert[key] for key in ("name", "ean", "suchbegriffe")}
                produkt["id"] = produkt_id
            if produkt is None:
                raise ValueError("Bitte zuerst einen Produktnamen eingeben.")
            return HTTPStatus.OK, service.test_source(quelle, produkt)
        if route == ("POST", "/api/whatsapp/status"):
            return HTTPStatus.OK, service.whatsapp_status()
        if route == ("POST", "/api/whatsapp/testnachricht"):
            return HTTPStatus.OK, service.test_message()
        if self.path == "/api/einstellungen":
            if self.command == "PUT":
                einstellungen = store.einstellungen_aendern(daten)
                service.settings_changed()
            elif self.command == "GET":
                einstellungen = store.einstellungen()
            else:
                raise KeyError
            sichtbar = {key: einstellungen[key] for key in ("empfaenger", "intervall_minuten", "whatsapp_modus")}
            return HTTPStatus.OK, empfaenger_maskieren(sichtbar)
        produktpfad = PRODUKTPFAD.fullmatch(self.path)
        if produktpfad:
            produkt_id = produktpfad[1]
            if self.command == "GET":
                return HTTPStatus.OK, empfaenger_maskieren(store.produkt(produkt_id))
            if self.command == "PUT":
                return HTTPStatus.OK, empfaenger_maskieren(store.produkt_aendern(produkt_id, daten))
            if self.command == "DELETE":
                store.produkt_loeschen(produkt_id)
                return HTTPStatus.OK, {"geloescht": True}
        raise KeyError


def create_server(store, service, port=PORT):
    return Webserver(store, service, port)
