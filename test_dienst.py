import json
import subprocess
from dataclasses import replace
from decimal import Decimal
from threading import Event
from unittest.mock import patch

from dienst import Preiswaechter
from quellen import Angebot, Quellenfehler
from speicher import Speicher
from test_hilfen import DatenordnerTestCase
from validierung import IMPORT_PRODUKT_ID


def quelle(name="Shop", url="https://shop.example/produkt", **daten):
    return {"name": name, "url": url, "land": "DE", "versand_nach_de": True} | daten


class DienstTests(DatenordnerTestCase):
    def setUp(self):
        super().setUp()
        self.speicher = Speicher(self.ordner)
        self.dienst = Preiswaechter(self.speicher, self.ordner)
        self.enterContext(patch("dienst.waechter.DOMAIN_PAUSE", 0))
        self.abruf = self.enterContext(patch("dienst.abrufen"))
        self.alarm = self.enterContext(patch("dienst.waechter.treffer_anzeigen"))
        self.versand = self.enterContext(patch("dienst.waechter.whatsapp_senden", return_value=True))
        self.angebot = Angebot("Shop", quelle()["url"], Decimal("12"), None, True)
        self.abruf.return_value = [self.angebot]

    def produkt(self, name="Produkt", **daten):
        return self.speicher.produkt_anlegen({"name": name, "preis_max": 15, "quellen": [quelle()]} | daten)

    def test_getrennte_grenzen_pausierung_preisverlauf_und_deduplizierung(self):
        guenstig = self.produkt("Erstes")
        teuer = self.produkt("Zweites", preis_max=10)
        pausiert = self.produkt("Drittes", aktiv=False)
        self.dienst.check_once()
        self.dienst.check_once()

        self.assertEqual(self.abruf.call_count, 4)
        self.alarm.assert_called_once()
        erstes = self.speicher.produkt(guenstig["id"])
        zweites = self.speicher.produkt(teuer["id"])
        self.assertEqual(len(erstes["trefferhistorie"]), 1)
        self.assertEqual(len(erstes["preisverlauf"]), 2)
        self.assertTrue(erstes["bester_preis_zzgl_versand"])
        self.assertEqual(erstes["bester_preis"], 12)
        self.assertEqual(zweites["trefferhistorie"], [])
        self.assertIsNone(self.speicher.produkt(pausiert["id"])["letzte_pruefung"])

    def test_versandfilter_und_versandfreigrenze(self):
        produkt = self.produkt(quellen=[quelle(versandfrei_ab_de=10)])
        self.abruf.return_value = [replace(self.angebot, versand_nach_de=False)]
        self.dienst.check_once()
        self.alarm.assert_not_called()
        self.assertIsNone(self.speicher.produkt(produkt["id"])["bester_preis"])

        self.abruf.return_value = [self.angebot]
        self.dienst.check_once()
        detail = self.speicher.produkt(produkt["id"])
        self.assertEqual(detail["bester_preis"], 12)
        self.assertFalse(detail["bester_preis_zzgl_versand"])

    def test_quellentest_und_pruefrunde_zeigen_ausgeschlossene_angebote(self):
        produkt = self.produkt(quellen=[quelle(versandfrei_ab_de=10)], empfaenger=["+49123456000"])
        shop = produkt["quellen"][0]
        self.abruf.return_value = [
            replace(self.angebot, lieferbar="vorbestellung", lieferdatum="31.12.2026"),
            replace(self.angebot, b_ware=True),
            replace(self.angebot, preis_netto=True),
        ]
        angebote = self.dienst.test_source(shop, produkt)["angebote"]
        self.assertEqual(angebote[0]["lieferbar"], "vorbestellung")
        self.assertEqual(angebote[0]["lieferdatum"], "31.12.2026")
        self.assertTrue(angebote[1]["b_ware"])
        self.assertTrue(angebote[2]["preis_netto"])
        self.assertIsNone(angebote[2]["gesamtpreis"])
        self.assertIsNone(self.speicher.produkt(produkt["id"])["letzte_pruefung"])

        with self.assertLogs("waechter", level="INFO") as protokoll:
            self.dienst.check_once()
        for hinweis in ("Vorbestellung ab 31.12.2026", "B-Ware", "Preis netto - bitte prüfen"):
            self.assertIn(hinweis, "\n".join(protokoll.output))
        detail = self.speicher.produkt(produkt["id"])
        self.assertEqual(detail["ergebnisse"][shop["id"]]["angebote"], angebote)
        self.assertEqual(detail["trefferhistorie"], [])
        self.assertIsNone(detail["bester_preis"])
        self.assertIsNone(detail["preisverlauf"][0]["bester_preis"])
        self.dienst.versand_verarbeiten()
        self.alarm.assert_not_called()
        self.versand.assert_not_called()

    def test_domain_backoff_gilt_fuer_weitere_produkte_und_quellentest(self):
        for nr in range(5):
            self.produkt(str(nr), quellen=[quelle(url=f"https://www.shop.example/{nr}")])
        self.abruf.side_effect = Quellenfehler("Bot-Schutzseite", blockiert=True)
        self.dienst.check_once()
        test = self.dienst.test_source(quelle(), self.speicher.produkte()[0])
        self.assertEqual(self.abruf.call_count, 3)
        self.assertTrue(test["blockiert"])
        self.assertGreater(test["blockiert_bis"], test["geprueft_am"])

    def test_empfaenger_retry_nach_neustart_ohne_doppelversand(self):
        self.speicher.einstellungen_aendern({"empfaenger": ["+49123456000"]})
        eigenes = self.produkt("Eigene Empfänger", empfaenger=["+49123456001", "+49123456002"])
        globales = self.produkt("Standardempfänger")
        self.versand.side_effect = [True, True, False, True]
        self.dienst.check_once()
        self.dienst.versand_verarbeiten()

        restart = Preiswaechter(Speicher(self.ordner), self.ordner)
        restart.check_once()
        with patch.object(restart, "_sendezeit", return_value=10**12):
            self.assertEqual(restart.versand_verarbeiten(), 10**12)
        restart.versand_verarbeiten()
        restart.versand_verarbeiten()
        restart.versand_verarbeiten()

        nummern = [aufruf.args[0]["whatsapp_empfaenger"] for aufruf in self.versand.call_args_list]
        self.assertEqual(nummern, ["49123456001", "49123456000", "49123456002", "49123456002"])
        self.assertEqual(self.alarm.call_count, 2)
        for produkt in (eigenes, globales):
            self.assertEqual(self.speicher.produktzustand(produkt["id"])["gemeldet"], {"shop": "12"})
            self.assertEqual(len(self.speicher.produkt(produkt["id"])["trefferhistorie"]), 1)

    def test_preissenkung_erreicht_auch_bereits_benachrichtigte_empfaenger(self):
        self.produkt(empfaenger=["+49123456000", "+49123456001"])
        self.dienst.check_once()
        self.dienst.versand_verarbeiten()

        self.abruf.return_value = [replace(self.angebot, preis=Decimal("11"))]
        self.dienst.check_once()
        self.dienst.versand_verarbeiten()
        self.dienst.versand_verarbeiten()

        aufrufe = self.versand.call_args_list
        self.assertEqual([aufruf.args[0]["whatsapp_empfaenger"] for aufruf in aufrufe],
                         ["49123456000", "49123456000", "49123456001"])
        self.assertIn("11,00 €", aufrufe[-1].args[1])

    def test_pruefschleife_startet_und_nimmt_manuellen_auftrag_an(self):
        erster_lauf, zweiter_lauf, weiter = Event(), Event(), Event()
        laeufe = iter((erster_lauf, zweiter_lauf))

        def auf_versand_warten():
            next(laeufe).set()
            weiter.wait(5)
            return float("inf")

        with patch.object(self.dienst, "versand_verarbeiten", side_effect=auf_versand_warten):
            self.dienst.start()
            try:
                self.assertTrue(erster_lauf.wait(5))
                self.assertIsNotNone(self.dienst.status()["naechste_pruefung"])
                self.assertTrue(self.dienst.request_check())
                self.assertFalse(self.dienst.request_check())
                weiter.set()
                self.assertTrue(zweiter_lauf.wait(5))
            finally:
                weiter.set()
                self.dienst.stop()
                self.dienst.join()

    def test_kopplungsstatus_und_probenaufruf(self):
        self.speicher.einstellungen_aendern({"empfaenger": ["+49123456000", "+49123456001"]})
        prozess = subprocess.CompletedProcess(args=[], returncode=0, stdout="Gekoppelt: ja.", stderr="")
        with patch("dienst.subprocess.run", return_value=prozess) as node:
            self.assertTrue(self.dienst.whatsapp_status()["gekoppelt"])
        self.assertEqual(node.call_args.args[0][-1], "--pruefen")
        self.versand.assert_not_called()
        self.assertTrue(self.dienst.test_message()["gesendet"])
        self.versand.assert_called_once()
        self.assertEqual(self.versand.call_args.args[0]["whatsapp_empfaenger"], "49123456000")

    def test_tray_merkt_abmeldung_bis_zur_neuen_kopplung(self):
        abgemeldet = subprocess.CompletedProcess(args=[], returncode=2, stdout="", stderr="Gekoppelt: nein.")
        with (patch.object(self.dienst, "_whatsapp_sitzungsstand", return_value=123) as sitzung,
              patch("dienst.subprocess.run", return_value=abgemeldet) as node):
            self.assertFalse(self.dienst.whatsapp_tray_abgemeldet())
            node.assert_not_called()
            self.assertFalse(self.dienst.whatsapp_status()["gekoppelt"])
            self.assertTrue(self.dienst.whatsapp_tray_abgemeldet())
            sitzung.return_value = 456
            self.assertFalse(self.dienst.whatsapp_tray_abgemeldet())
            sitzung.return_value = None
            self.assertTrue(self.dienst.whatsapp_tray_abgemeldet())
            self.speicher.einstellungen_aendern({"whatsapp_modus": "aus"})
            self.assertFalse(self.dienst.whatsapp_tray_abgemeldet())
        node.assert_called_once()
        self.versand.assert_not_called()


class MigrationsDienstTests(DatenordnerTestCase):
    def test_migrierter_treffer_bleibt_auch_nach_echter_pruefrunde_gemeldet(self):
        for name, daten in {
            "config": {"name": "Beispielgerät", "preis_max": 1000, "quellen": [quelle()],
                       "whatsapp_empfaenger": "+49123456000"},
            "state": {"gemeldet": {"shop": "899.00"}, "quellen": {"Shop": {"shop": True}},
                      "preise": {"shop": "899.00"}, "whatsapp_offen": {}},
        }.items():
            (self.ordner / f"{name}.json").write_text(json.dumps(daten), encoding="utf-8")
        speicher = Speicher(self.ordner)
        dienst = Preiswaechter(speicher, self.ordner)
        angebot = Angebot("Shop", quelle()["url"], Decimal("899.00"), Decimal("899.00"), True)
        with (patch("dienst.abrufen", return_value=[angebot]),
              patch("dienst.waechter.whatsapp_senden") as senden,
              patch("dienst.waechter.treffer_anzeigen") as anzeigen):
            dienst.check_once()
            dienst.versand_verarbeiten()
            senden.assert_not_called()
            anzeigen.assert_not_called()
        self.assertEqual(len(speicher.produkt(IMPORT_PRODUKT_ID)["trefferhistorie"]), 1)
