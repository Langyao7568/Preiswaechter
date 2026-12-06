import json
import threading
import unittest
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import Mock, patch

from speicher import Speicher
from test_hilfen import DatenordnerTestCase
from webapp import create_server


TESTNUMMER = "+491234567890"
PRODUKT = {"name": "Testgerät", "preis_max": 100, "empfaenger": [TESTNUMMER],
           "quellen": [{"url": "https://shop.example/geraet"}]}


class WebappTests(DatenordnerTestCase):
    def setUp(self):
        super().setUp()
        self.store = Speicher(self.ordner)
        self.service = Mock()
        self.service.status.return_value = {"prueft": False, "naechste_pruefung": None}
        self.service.request_check.return_value = True
        self.service.test_source.return_value = {"angebote": [], "fehler": None}
        self.service.whatsapp_status.return_value = {"gekoppelt": True}
        self.service.test_message.return_value = {"gesendet": True}
        self.server = self.enterContext(create_server(self.store, self.service, port=0))
        thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .02})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.token = self.json_anfrage("GET", "/api/session")[1]["csrf_token"]

    def anfrage(self, methode, pfad, body=None, headers=None, *, binaer=False):
        with closing(HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)) as verbindung:
            verbindung.request(methode, pfad, body=body, headers=headers or {})
            antwort = verbindung.getresponse()
            inhalt = antwort.read()
            return antwort.status, inhalt if binaer else inhalt.decode("utf-8"), antwort.headers

    def json_anfrage(self, methode, pfad, daten=None, header=None):
        schreibend = methode != "GET"
        headers = ({"Origin": self.server.origin, "X-CSRF-Token": self.token,
                    "Content-Type": "application/json"} if schreibend else {})
        headers.update(header or {})
        body = json.dumps(daten or {}) if schreibend else None
        status, antwort, _ = self.anfrage(methode, pfad, body, headers)
        return status, json.loads(antwort)

    def test_dashboard_dateien_und_gesundheit(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        status, html, headers = self.anfrage("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("Preisübersicht", html)
        self.assertNotIn("https://", html)
        self.assertEqual(headers["Cache-Control"], "no-cache")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertEqual(self.anfrage("GET", "/stil.css")[0], 200)
        self.assertEqual(self.anfrage("GET", "/farbschema.js")[0], 200)
        self.assertEqual(self.anfrage("GET", "/oberflaeche.js")[0], 200)
        self.assertEqual(self.json_anfrage("GET", "/api/gesundheit"), (200, {"dienst": "preiswaechter"}))
        self.assertEqual(self.json_anfrage("GET", "/api/dashboard")[1]["produkte"], [])
        self.assertEqual(self.anfrage("GET", "/config.json")[0], 404)

    def test_favicon_wird_ausgeliefert(self):
        status, inhalt, headers = self.anfrage("GET", "/favicon.ico", binaer=True)
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/vnd.microsoft.icon")
        self.assertEqual(inhalt, Path(__file__).with_name("preiswaechter.ico").read_bytes())

    def test_statische_dateien_werden_mit_etag_revalidiert(self):
        webordner = self.ordner / "web"
        webordner.mkdir()
        with patch("webapp.WEBORDNER", webordner):
            for pfad, dateiname in (("/", "index.html"), ("/stil.css", "stil.css"),
                                    ("/farbschema.js", "farbschema.js"), ("/oberflaeche.js", "oberflaeche.js")):
                with self.subTest(pfad=pfad):
                    datei = webordner / dateiname
                    datei.write_text("Version 1", encoding="utf-8")
                    status, inhalt, headers = self.anfrage("GET", pfad)
                    self.assertEqual((status, inhalt), (200, "Version 1"))
                    self.assertEqual(headers["Cache-Control"], "no-cache")
                    etag = headers["ETag"]
                    self.assertTrue(etag)

                    bedingung = {"If-None-Match": f'"fremd", W/{etag}'}
                    status, inhalt, headers = self.anfrage("GET", pfad, headers=bedingung)
                    self.assertEqual((status, inhalt), (304, ""))
                    self.assertEqual(headers["Cache-Control"], "no-cache")
                    self.assertEqual(headers["ETag"], etag)

                    datei.write_text("Version 2", encoding="utf-8")
                    status, inhalt, headers = self.anfrage("GET", pfad, headers=bedingung)
                    self.assertEqual((status, inhalt), (200, "Version 2"))
                    self.assertNotEqual(headers["ETag"], etag)

        self.assertEqual(self.anfrage("GET", "/api/session")[2]["Cache-Control"], "no-store")

    def test_produkte_anlegen_anzeigen_pausieren_loeschen(self):
        status, produkt = self.json_anfrage("POST", "/api/produkte", PRODUKT)
        self.assertEqual(status, 201)
        self.assertNotIn(TESTNUMMER, json.dumps(produkt))
        self.assertTrue(produkt["empfaenger"][0].endswith("7890"))
        self.assertEqual(produkt["quellen"][0]["name"], "shop.example")
        pfad = f"/api/produkte/{produkt['id']}"
        self.assertEqual(self.json_anfrage("GET", pfad)[1]["trefferhistorie"], [])
        self.assertEqual(self.json_anfrage("POST", "/api/produkte", {"name": "Zweites Produkt", "preis_max": 234})[0], 201)
        status, daten = self.json_anfrage("PUT", pfad, {"aktiv": False})
        self.assertEqual(status, 200)
        self.assertFalse(daten["aktiv"])
        self.assertEqual(self.store.produkt(produkt["id"])["empfaenger"], [TESTNUMMER])
        dashboard = self.json_anfrage("GET", "/api/dashboard")[1]
        self.assertEqual(len(dashboard["produkte"]), 2)
        self.assertNotIn(TESTNUMMER, json.dumps(dashboard))
        self.assertEqual(self.json_anfrage("DELETE", pfad)[0], 200)
        self.assertEqual(self.json_anfrage("GET", pfad)[0], 404)
        self.assertEqual(len(self.json_anfrage("GET", "/api/dashboard")[1]["produkte"]), 1)

    def test_einstellungen_und_aktionen(self):
        status, daten = self.json_anfrage("PUT", "/api/einstellungen", {"intervall_minuten": 45, "empfaenger": [TESTNUMMER]})
        self.assertEqual(status, 200)
        self.assertEqual(daten["intervall_minuten"], 45)
        self.assertNotIn(TESTNUMMER, json.dumps(daten))
        self.assertEqual(self.json_anfrage("GET", "/api/einstellungen")[1], daten)
        self.assertEqual(self.store.einstellungen()["empfaenger"], [TESTNUMMER])
        self.service.settings_changed.assert_called_once()
        self.service.test_message.assert_not_called()
        self.assertEqual(self.json_anfrage("POST", "/api/pruefen")[0], 202)
        self.service.request_check.assert_called_once()
        self.assertEqual(self.json_anfrage("POST", "/api/whatsapp/status")[1], {"gekoppelt": True})
        self.service.whatsapp_status.assert_called_once()
        self.service.test_message.assert_not_called()
        self.assertEqual(self.json_anfrage("GET", "/api/whatsapp/testnachricht")[0], 404)
        self.service.test_message.assert_not_called()
        self.assertEqual(self.json_anfrage("POST", "/api/whatsapp/testnachricht")[1], {"gesendet": True})
        self.service.test_message.assert_called_once()

    def test_csrf_und_host_werden_vor_der_aktion_geprueft(self):
        for header in ({"X-CSRF-Token": "fremd"}, {"Origin": "http://fremd.example"}, {"Host": "fremd.example"}):
            with self.subTest(header=header):
                self.assertEqual(self.json_anfrage("POST", "/api/whatsapp/testnachricht", header=header)[0], 403)
        self.assertEqual(self.anfrage("POST", "/api/pruefen", "{}", {"X-CSRF-Token": self.token})[0], 403)
        self.assertEqual(self.anfrage("GET", "/api/session", headers={"Host": "fremd.example"})[0], 403)
        self.service.test_message.assert_not_called()
        self.service.request_check.assert_not_called()

    def test_validierung_vor_quellenabruf_und_speicherung(self):
        pfad = "/api/quellen/testen"
        for url in ("file:///config.json", "ftp://shop.example/geraet", "https://name:pass@shop.example/geraet"):
            with self.subTest(url=url):
                self.assertEqual(self.json_anfrage("POST", pfad, {"quelle": {"url": url}})[0], 400)
        self.assertEqual(self.json_anfrage("POST", pfad, {"quelle": PRODUKT["quellen"][0]}),
                         (400, {"fehler": "Bitte zuerst einen Produktnamen eingeben."}))
        self.service.test_source.assert_not_called()
        for daten in ({"preis_max": 0}, {"ean": "-123"}, {"empfaenger": ["keine Rufnummer"]}):
            self.assertEqual(self.json_anfrage("POST", "/api/produkte", PRODUKT | daten)[0], 400)
        self.assertEqual(self.json_anfrage("PUT", "/api/einstellungen", {"intervall_minuten": 0})[0], 400)
        self.assertEqual(self.store.produkte(), [])
        produkt = self.store.produkt_anlegen(PRODUKT)
        testdaten = {"quelle": PRODUKT["quellen"][0], "produkt_id": produkt["id"],
                     "produkt": {"name": "Entwurf", "suchbegriffe": ["Artikel 55"]}}
        self.assertEqual(self.json_anfrage("POST", pfad, testdaten)[0], 200)
        quelle, suchdaten = self.service.test_source.call_args.args
        self.assertEqual(quelle["url"], PRODUKT["quellen"][0]["url"])
        self.assertEqual(suchdaten["id"], produkt["id"])
        self.assertEqual(suchdaten["name"], "Entwurf")
        self.assertEqual(suchdaten["suchbegriffe"], ["Artikel 55"])
        self.assertNotIn(TESTNUMMER, json.dumps(suchdaten))


if __name__ == "__main__":
    unittest.main()
