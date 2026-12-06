import json
import sqlite3
from decimal import Decimal

from quellen import Angebot
from speicher import DATENBANK, Speicher
from test_hilfen import DatenordnerTestCase
from validierung import IMPORT_PRODUKT_ID, nummer_maskieren, produkt_validieren, quelle_validieren
from waechter import treffer_suchen


URL = "https://shop.example.de/portasplit"
NUMMER = "+491234567890"


class SpeicherTests(DatenordnerTestCase):
    def test_frische_installation_ohne_konfiguration_startet_ohne_produkte(self):
        speicher = Speicher(self.ordner)
        self.assertEqual(speicher.produkte(), [])
        self.assertEqual(speicher.einstellungen(), {"intervall_minuten": 30, "whatsapp_modus": "lokal",
                                                     "empfaenger": []})
        self.assertEqual(Speicher(self.ordner).produkte(), [])
        self.assertFalse((self.ordner / "config.json").exists())

    def test_frische_installation_importiert_nur_konfiguriertes_produkt(self):
        quelle = {"name": "Beispielshop", "url": "https://www.example.com/leseleuchte"}
        config = {"name": "Leselicht Mondfalter", "preis_max": 65, "quellen": [quelle],
                  "whatsapp_empfaenger": "+49XXXXXXXXXX"}
        (self.ordner / "config.json").write_text(json.dumps(config), encoding="utf-8")
        speicher = Speicher(self.ordner)
        [produkt] = speicher.produkte()
        self.assertEqual(produkt["name"], config["name"])
        self.assertEqual(produkt["preis_max"], config["preis_max"])
        self.assertEqual(produkt["ean"], "")
        self.assertEqual([q["url"] for q in produkt["quellen"]], [quelle["url"]])
        self.assertEqual(speicher.einstellungen()["empfaenger"], [])

    def test_einstellungen_allein_legen_kein_produkt_an(self):
        (self.ordner / "config.json").write_text('{"intervall_minuten": 90}', encoding="utf-8")
        speicher = Speicher(self.ordner)
        self.assertEqual(speicher.produkte(), [])
        self.assertEqual(speicher.einstellungen()["intervall_minuten"], 90)

    def test_vorhandene_datenbank_hat_vorrang_vor_config_json(self):
        speicher = Speicher(self.ordner)
        vorhandenes = speicher.produkt_anlegen({"name": "Midea PortaSplit Cool", "preis_max": 1000})
        self._altdateien(name="Neues Beispielprodukt")
        spaeter = Speicher(self.ordner)
        self.assertEqual([p["id"] for p in spaeter.produkte()], [vorhandenes["id"]])
        self.assertEqual(spaeter.produkt(vorhandenes["id"]), vorhandenes)

    def _altdateien(self, **config_aenderungen):
        config = {"name": "Midea PortaSplit Cool", "ean": "4048164122301", "preis_max": 1000,
                  "intervall_minuten": 30, "whatsapp_modus": "lokal",
                  "whatsapp_empfaenger": NUMMER, "quellen": [
                      {"name": "OBI", "url": URL, "land": "DE", "versand_nach_de": True,
                       "versandfrei_ab_de": 500},
                      {"name": "Ausland", "url": "https://shop.example.nl/portasplit", "land": "NL",
                       "versand_nach_de": "unbekannt"},
                  ]} | config_aenderungen
        zustand = {"quellen": {"OBI": {"obi": True}, "Ausland": {"ausland": False}},
                   "gemeldet": {"obi": "899.99"}, "preise": {"obi": "899.99", "noch-offen": 990.0},
                   "whatsapp_offen": {"noch-offen": True}, "anderes_feld": [1, "unverändert"]}
        for datei, daten in (("config.json", config), ("state.json", zustand)):
            (self.ordner / datei).write_text(json.dumps(daten, ensure_ascii=False), encoding="utf-8-sig")
        return config, zustand

    def test_migration_bewahrt_zustand_quellen_und_originale(self):
        config, zustand = self._altdateien()
        originale = {name: (self.ordner / name).read_bytes() for name in ("config.json", "state.json")}
        speicher = Speicher(self.ordner)
        produkt = speicher.produkt(IMPORT_PRODUKT_ID)
        self.assertEqual(produkt["name"], "Midea PortaSplit Cool")
        self.assertEqual(produkt["preis_max"], 1000)
        self.assertEqual(produkt["ean"], "4048164122301")
        self.assertEqual([{k: v for k, v in q.items() if k != "id"} for q in produkt["quellen"]], config["quellen"])
        self.assertEqual(speicher.einstellungen(), {"intervall_minuten": 30, "whatsapp_modus": "lokal",
                                                     "empfaenger": [NUMMER]})
        self.assertEqual(speicher.produktzustand(IMPORT_PRODUKT_ID), zustand)
        self.assertEqual(produkt["trefferhistorie"], [{"haendler": "obi", "preis": "899.99",
                                                       "status": "migriert", "zeit": None}])
        db = sqlite3.connect(self.ordner / DATENBANK)
        try:
            self.assertEqual(dict(db.execute("SELECT datei, original FROM migration")), originale)
        finally:
            db.close()
        for name, original in originale.items():
            self.assertEqual((self.ordner / name).read_bytes(), original)

        spaeter = Speicher(self.ordner)
        self.assertEqual(spaeter.produkte()[0]["quellen"], produkt["quellen"])
        self.assertEqual(spaeter.produkt(IMPORT_PRODUKT_ID)["trefferhistorie"], produkt["trefferhistorie"])

    def test_migration_loest_keine_doppelte_meldung_aus(self):
        self._altdateien()
        speicher = Speicher(self.ordner)
        zustand = speicher.produktzustand(IMPORT_PRODUKT_ID)
        preis = Decimal("899.99")
        gleiches_angebot = Angebot("OBI.de", URL, preis, preis, True, True)
        self.assertEqual(list(treffer_suchen({"OBI": [gleiches_angebot]}, zustand, Decimal(1000))), [])
        guenstiger = Angebot("OBI", URL, Decimal("859.99"), Decimal("869.99"), True, True)
        self.assertEqual(list(treffer_suchen({"OBI": [guenstiger]}, zustand, Decimal(1000))), [("obi", guenstiger)])

    def test_callmebot_migration_nutzt_aktiven_empfaenger(self):
        self._altdateien(whatsapp_modus="callmebot", whatsapp_telefon="+491234567891", whatsapp_apikey="test")
        einstellungen = Speicher(self.ordner).einstellungen()
        self.assertEqual(einstellungen["empfaenger"], ["+491234567891"])
        self.assertEqual(einstellungen["whatsapp_apikey"], "test")

    def test_defekter_altzustand_verhindert_verlust_und_migration_bleibt_wiederholbar(self):
        self._altdateien()
        altzustand = self.ordner / "state.json"
        altzustand.write_text("{", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "state.json"):
            Speicher(self.ordner)
        self.assertEqual(altzustand.read_text(encoding="utf-8"), "{")
        self._altdateien()
        self.assertEqual(len(Speicher(self.ordner).produkte()), 1)

    def test_pruefungen_preise_und_treffer_sind_pro_produkt_getrennt(self):
        speicher = Speicher(self.ordner)
        angelegt = {"name": "Monitor", "preis_max": "130,00", "empfaenger": [NUMMER], "quellen": [{"url": URL}]}
        monitor = speicher.produkt_anlegen(angelegt)
        fernseher = speicher.produkt_anlegen(angelegt | {"name": "Fernseher"})
        quelle = monitor["quellen"][0]["id"]
        ergebnis = {quelle: {"geprueft_am": 1700000000, "angebote": [
            {"haendler": "Testshop", "preis": "81.29", "gesamtpreis": None, "lieferbar": True,
             "versand_nach_de": True},
            {"haendler": "Testshop", "preis": "80.00", "gesamtpreis": "80.00", "lieferbar": False,
             "versand_nach_de": True},
            {"haendler": "Ausland", "preis": "75.00", "gesamtpreis": "75.00", "lieferbar": True,
             "versand_nach_de": None},
        ]}}
        zustand = speicher.produktzustand(monitor["id"])
        zustand["gemeldet"]["testshop"] = "81.29"
        self.assertTrue(speicher.pruefung_speichern(monitor, zustand, ergebnis, [{"haendler": "Testshop"}],
                                                    zeit=1700000010))
        self.assertEqual(speicher.produktzustand(monitor["id"]), zustand)
        self.assertEqual(speicher.produktzustand(fernseher["id"])["gemeldet"], {})
        monitor = speicher.produkt_aendern(monitor["id"], {"aktiv": False})
        self.assertEqual(monitor["empfaenger"], [NUMMER])
        self.assertFalse(monitor["aktiv"])
        self.assertEqual(monitor["bester_preis"], 81.29)
        self.assertTrue(monitor["bester_preis_zzgl_versand"])
        self.assertEqual(monitor["preisverlauf"][0]["bester_preis"], 81.29)
        self.assertEqual(monitor["ergebnisse"][quelle]["zeit"], "2023-11-14T22:13:20+00:00")
        self.assertEqual(monitor["trefferhistorie"][0]["haendler"], "Testshop")
        self.assertEqual(speicher.produkt(fernseher["id"])["ergebnisse"], {})
        self.assertEqual(speicher.produkt(fernseher["id"])["preisverlauf"], [])
        speicher.produkt_loeschen(monitor["id"])
        self.assertEqual([p["id"] for p in speicher.produkte()], [fernseher["id"]])
        with self.assertRaises(KeyError):
            speicher.produkt(monitor["id"])

    def test_veralteter_prueflauf_wird_verworfen_aber_versandbestaetigung_erhalten(self):
        speicher = Speicher(self.ordner)
        alt = speicher.produkt_anlegen({"name": "Monitor", "preis_max": 120})
        speicher.produkt_aendern(alt["id"], {"preis_max": 110})
        zustand = speicher.produktzustand(alt["id"])
        zustand["gemeldet"]["shop"] = "100"
        self.assertFalse(speicher.pruefung_speichern(alt, zustand, {}))
        self.assertFalse(speicher.zustand_speichern(alt, zustand))
        self.assertEqual(speicher.produktzustand(alt["id"])["gemeldet"], {})
        self.assertTrue(speicher.versandzustand_speichern(alt["id"], zustand))
        self.assertEqual(speicher.produktzustand(alt["id"])["gemeldet"], {"shop": "100"})
        speicher.produkt_loeschen(alt["id"])
        self.assertFalse(speicher.versandzustand_speichern(alt["id"], zustand))

    def test_pruefung_und_zustand_werden_atomisch_gespeichert(self):
        speicher = Speicher(self.ordner)
        produkt = speicher.produkt_anlegen({"name": "Monitor", "preis_max": 120})
        zustand = speicher.produktzustand(produkt["id"])
        zustand["gemeldet"]["shop"] = "100"
        with self.assertRaises(TypeError):
            speicher.pruefung_speichern(produkt, zustand, {}, [object()])
        self.assertEqual(speicher.produkt(produkt["id"])["preisverlauf"], [])
        self.assertEqual(speicher.produktzustand(produkt["id"])["gemeldet"], {})


class ValidierungTests(DatenordnerTestCase):
    def test_url_nur_http_https_ohne_zugangsdaten(self):
        for url in ("file:///etc/hosts", "//test.example", "javascript:alert(1)", "http://", "https://kunde@test.example",
                    "https://:pass@test.example", "https://@test.example", "https://x.example:90000", "https://a\tb.de"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                quelle_validieren({"url": url})
        self.assertEqual(quelle_validieren({"url": "https://example.de/p", "land": "at"})["versand_nach_de"], "unbekannt")

    def test_produkte_validieren_und_nummern_maskieren(self):
        self.assertEqual(nummer_maskieren(NUMMER), "•••• 7890")
        for feld, wert in (("name", ""), ("preis_max", True), ("preis_max", "NaN"), ("ean", "unbekannt"),
                           ("aktiv", 1), ("empfaenger", ["123-45"]), ("quellen", [{"url": URL}, {"url": URL}])):
            with self.subTest(feld=feld), self.assertRaises(ValueError):
                produkt_validieren({"name": "Monitor", "preis_max": 120} | {feld: wert})
