import io
import json
import os
import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit

from bs4 import BeautifulSoup

from quellen import (
    Angebot, Quelle, Quellenfehler, abrufen, direkt_angebote, geizhals_angebote, html_laden, idealo_angebote, liefertext,
)
from quellen_strukturiert import produktkennung
from test_hilfen import DatenordnerTestCase
from waechter import (
    alarmieren, einzelinstanz, in_projektumgebung_starten, main, pruefen, stoppereignis, treffer_suchen,
)

URL = "https://shop.example.de/portasplit-cool"
PRODUKT = {"id": "portasplit", "name": "Midea PortaSplit Cool", "ean": "4048164122301"}


def html(inhalt):
    return BeautifulSoup(inhalt, "html.parser")


def produktseite(angebot, **extras):
    produkt = {"@type": "Product", "name": "Midea PortaSplit Cool", "gtin13": "4048164122301", "offers": angebot} | extras
    daten = {"@type": "BuyAction", "object": produkt}
    return html(f'<script type="application/ld+json">{json.dumps(daten)}</script>')


class QuellenTests(DatenordnerTestCase):
    def test_verschachteltes_produkt_mit_versand_und_ohne_serviceangebot(self):
        rate = {"shippingRate": {"value": "39.90", "currency": "EUR"},
                "shippingDestination": {"addressCountry": {"@type": "Country", "name": "DE"}}}
        angebot = {"@type": "Offer", "price": "789.99", "priceCurrency": "EUR", "availability": "OutOfStock",
                   "shippingDetails": rate, "addOn": {"@type": "Offer", "price": 0, "availability": "InStock"}}
        self.assertEqual(direkt_angebote(produktseite(angebot), "Saturn", URL, produkt=PRODUKT), [
            Angebot("Saturn", URL, Decimal("789.99"), Decimal("829.89"), False)
        ])

    def test_abholangebot_zaehlt_nicht_als_lieferbar(self):
        angebot = {"@type": "Offer", "availability": "https://schema.org/InStoreOnly", "price": 899.99,
                   "shippingDetails": {"@id": "#shippingDetails_OnSitePickup"}}
        seite = produktseite(angebot, shippingDetails=[{"@id": "#shippingDetails_OnSitePickup", "shippingRate": {"value": 0}}])
        [ergebnis] = direkt_angebote(seite, "OBI", URL, produkt=PRODUKT)
        self.assertIs(ergebnis.lieferbar, False)
        self.assertIsNone(ergebnis.gesamtpreis)

    def test_andere_ean_verhindert_alarm(self):
        seite = produktseite({"price": 123, "availability": "InStock"}, gtin13="4048164116478")
        with self.assertRaises(Quellenfehler):
            direkt_angebote(seite, "OBI", URL, produkt=PRODUKT)

    def test_8000_btu_unterscheidet_portasplit_cool_ohne_zusatz_im_namen(self):
        angebot = {"price": 899, "availability": "OutOfStock"}
        seite = produktseite(angebot, name="Midea PortaSplit Mobiles Split-Klimagerät – 8.000 BTU", gtin13=None)
        self.assertEqual(direkt_angebote(seite, "Evolar", URL, produkt=PRODUKT)[0].preis, Decimal(899))
        falsche_variante = produktseite(angebot, name="Midea PortaSplit Mobiles Split-Klimagerät – 12.000 BTU", gtin13=None)
        with self.assertRaises(Quellenfehler):
            direkt_angebote(falsche_variante, "Evolar", URL, produkt=PRODUKT)

    def test_neo_ohne_passende_ean_wird_nicht_als_cool_erkannt(self):
        angebot = {"price": 899, "availability": "InStock"}
        seite = produktseite(angebot, name="Midea PortaSplit-COOL-NEO-08WG 8000 BTU", gtin13=None)
        with self.assertRaises(Quellenfehler):
            direkt_angebote(seite, "Beispielshop", URL, produkt=PRODUKT)

    def test_eu_gesamtpreis_verwendet_versandrate_nach_deutschland(self):
        angebot = {"@type": "Offer", "price": "799.99", "priceCurrency": "EUR", "availability": "InStock",
                   "shippingDetails": [
                       {"shippingDestination": {"addressCountry": "AT"},
                        "shippingRate": {"value": 0, "currency": "EUR"}},
                       {"shippingDestination": {"addressCountry": "DE"},
                        "shippingRate": {"value": "39.90", "currency": "EUR"}},
                   ]}
        [ergebnis] = direkt_angebote(produktseite(angebot), "Beispielshop AT", URL, "AT", None, produkt=PRODUKT)
        self.assertEqual(ergebnis.preis, Decimal("799.99"))
        self.assertEqual(ergebnis.gesamtpreis, Decimal("839.89"))
        self.assertIs(ergebnis.versand_nach_de, True)

        [ausgeschlossen] = direkt_angebote(produktseite(angebot), "Beispielshop AT", URL, "AT", False, produkt=PRODUKT)
        self.assertIs(ausgeschlossen.versand_nach_de, False)

        angebot["shippingDetails"].pop()
        [nur_inland] = direkt_angebote(produktseite(angebot), "Beispielshop AT", URL, "AT", None, produkt=PRODUKT)
        self.assertEqual(nur_inland.preis, Decimal("799.99"))
        self.assertIsNone(nur_inland.gesamtpreis)
        self.assertIsNot(nur_inland.versand_nach_de, True)

        angebot["shippingDetails"].append({"shippingDestination": {"addressCountry": "DE"}, "doesNotShip": True})
        [kein_de_versand] = direkt_angebote(produktseite(angebot), "Beispielshop AT", URL, "AT", True, produkt=PRODUKT)
        self.assertIs(kein_de_versand.versand_nach_de, False)
        self.assertIsNone(kein_de_versand.gesamtpreis)

    def test_opengraph_preis_ohne_versandangabe(self):
        seite = html('''
            <h1>Midea PortaSplit Cool</h1>
            <meta property="product:price:amount" content="879.90">
            <meta property="product:price:currency" content="EUR">
            <meta property="product:availability" content="in stock">
        ''')
        [angebot] = direkt_angebote(seite, "Beispielshop FR", URL, "FR", True, produkt=PRODUKT)
        self.assertEqual(angebot.preis, Decimal("879.90"))
        self.assertIsNone(angebot.gesamtpreis)
        self.assertIs(angebot.lieferbar, True)

    def test_mikrodaten_mit_versand_nach_deutschland(self):
        seite = html('''
            <section itemscope itemtype="https://schema.org/Product">
              <h1 itemprop="name">Midea PortaSplit Cool</h1>
              <meta itemprop="gtin13" content="4048164122301">
              <div itemprop="offers" itemscope itemtype="https://schema.org/Offer">
                <meta itemprop="price" content="899.90">
                <meta itemprop="priceCurrency" content="EUR">
                <link itemprop="availability" href="https://schema.org/InStock">
                <div itemprop="shippingDetails" itemscope itemtype="https://schema.org/OfferShippingDetails">
                  <div itemprop="shippingDestination" itemscope itemtype="https://schema.org/DefinedRegion">
                    <meta itemprop="addressCountry" content="DE">
                  </div>
                  <div itemprop="shippingRate" itemscope itemtype="https://schema.org/MonetaryAmount">
                    <meta itemprop="value" content="50">
                    <meta itemprop="currency" content="EUR">
                  </div>
                </div>
              </div>
            </section>
        ''')
        self.assertEqual(direkt_angebote(seite, "Beispielshop NL", URL, "NL", None, produkt=PRODUKT), [
            Angebot("Beispielshop NL", URL, Decimal("899.90"), Decimal("949.90"), True, versand_nach_de=True),
        ])

    def test_geizhals_lieferzeit_und_preis_inkl_versand(self):
        seite = html('''
            <input id="offerfilter-shipping" checked>
            <div id="lazy-list--offers">
              <div class="offer offer--unavailable" id="offer-index-0">
                <div class="offer__price">
                  <span class="gh_price">€ 1.297,00</span>
                  <div class="offer__delivery-costs"><span class="gh_price">€ 1.148,00</span></div>
                </div>
                <div class="offer__clickout"><a data-merchant-name="Händler" href="/redir/x">Zum Angebot</a></div>
                <div class="offer__delivery-time">Lieferzeit 2-7 Werktage</div>
              </div>
            </div>
        ''')
        self.assertEqual(geizhals_angebote(seite, URL), [
            Angebot("Händler", "https://shop.example.de/redir/x", Decimal("1148.00"), Decimal("1297.00"), True)
        ])
        del seite.input["checked"]
        self.assertIsNone(geizhals_angebote(seite, URL)[0].gesamtpreis)

    def test_idealo_einzelangebot_mit_lieferdatum(self):
        seite = html('''
            <div class="productOffers-listItem">
              <a href="/relocator/test" data-gtm-payload='{"shop_name":"Beispielshop"}'>Angebot</a>
              <span class="productOffers-listItemOfferPrice">1.249,00 €</span>
              <span class="productOffers-listItemOfferShippingDetails">1.279,00 € inkl. Versand</span>
              <span class="productOffers-listItemOfferDeliveryTime">bis Mi., 2. Dez. bei dir</span>
            </div>
        ''')
        self.assertEqual(idealo_angebote(seite, URL, kennung=produktkennung(PRODUKT)), [
            Angebot("Beispielshop", "https://shop.example.de/relocator/test", Decimal("1249.00"), Decimal("1279.00"), True)
        ])

    def test_idealo_strukturiertes_angebot_ohne_gesamtpreis(self):
        for preis in (Decimal(899), None):
            with self.subTest(preis=preis):
                seite = produktseite({"price": str(preis) if preis is not None else None, "availability": "InStock",
                                      "seller": {"name": "Beispielshop"}})
                self.assertEqual(idealo_angebote(seite, URL, kennung=produktkennung(PRODUKT)), [
                    Angebot("Beispielshop", URL, preis, None, True)
                ])

    def test_negative_lieferangabe_hat_vorrang(self):
        self.assertIs(liefertext("Nicht lagernd, Lieferung am Donnerstag"), False)
        self.assertEqual(liefertext("Nicht lagernd, vorbestellbar in 5 Werktagen"), "vorbestellung")
        self.assertIsNone(liefertext("Siehe beim Händler"))

    def test_http_blockaden_werden_von_fehlenden_produktseiten_unterschieden(self):
        for code, blockiert in ((403, True), (429, True), (404, False)):
            with self.subTest(code=code), HTTPError(URL, code, "", None, io.BytesIO()) as antwort:
                with patch("quellen.urlopen", side_effect=antwort), self.assertRaises(Quellenfehler) as fehler:
                    html_laden(URL)
                self.assertIs(fehler.exception.blockiert, blockiert)
                self.assertIn(f"HTTP {code}", str(fehler.exception))

    def test_captcha_ist_auch_bei_erfolgreichem_http_abruf_eine_blockade(self):
        seite = html('<form action="/errors/validateCaptcha"><input name="token"></form>')
        with patch("quellen.html_laden", return_value=(seite, URL)), self.assertRaises(Quellenfehler) as fehler:
            abrufen("Beispielshop", URL, produkt=PRODUKT)
        self.assertTrue(fehler.exception.blockiert)

    def test_kasada_http_400_ist_eine_bot_sperre(self):
        antwort = HTTPError(URL, 400, "Bad Request", None, io.BytesIO(b"<script>window.KPSDK={}</script>"))
        with patch("quellen.urlopen", side_effect=antwort), self.assertRaises(Quellenfehler) as fehler:
            html_laden(URL)
        self.assertTrue(fehler.exception.blockiert)

    @patch("waechter.ausgeben")
    @patch("waechter.abrufen")
    def test_versandfreigrenze_gilt_nur_fuer_bestaetigten_de_versand(self, abrufen, _ausgeben):
        quelle = Quelle("Shop AT", URL, "AT", True, Decimal(50))
        abrufen.return_value = [
            Angebot("Shop AT", URL, Decimal(900), None, True, True),
            Angebot("Shop AT", URL, Decimal(49), None, True, True),
            Angebot("Shop AT", URL, Decimal(900), None, True, None),
            Angebot("Shop AT", URL, Decimal(900), Decimal(950), True, True),
        ]
        ergebnisse = pruefen({quelle.name: quelle}, produkt=PRODUKT)
        self.assertEqual([angebot.gesamtpreis for angebot in ergebnisse[quelle.name]], [Decimal(900), None, None, Decimal(950)])

    @patch("waechter.ausgeben")
    @patch("waechter.abrufen")
    @patch("waechter.time")
    def test_quellenfehler_laesst_andere_quellen_weiterlaufen(self, uhr, abrufen, ausgeben):
        uhr.monotonic.return_value = 0
        abrufen.side_effect = [Quellenfehler("HTTP 403"), []]
        self.assertEqual(pruefen({"idealo": URL, "OBI": URL, "Hornbach": ""}, produkt=PRODUKT), {"OBI": []})
        self.assertEqual(ausgeben.call_count, 3)
        uhr.sleep.assert_called_once()

    @patch("waechter.ausgeben")
    @patch("waechter.abrufen")
    @patch("waechter.time")
    def test_backoff_nach_drei_blockaden_und_ruecksetzung_nach_erfolg(self, uhr, abrufen, ausgeben):
        web = "https://example.fr/portasplit-cool"
        quellen = {"Auslandsshop": Quelle("Auslandsshop", web, "FR", None), "OBI": Quelle("OBI", URL, "DE", True)}
        sperren = {}
        blockiert = True

        def antwort(quelle, *_args, **_kwargs):
            if quelle == "Auslandsshop" and blockiert:
                raise Quellenfehler("HTTP 403", blockiert=True)
            return []

        abrufen.side_effect = antwort
        for sekunden in (0, 600, 1200, 4799):
            uhr.monotonic.return_value = sekunden
            self.assertEqual(pruefen(quellen, sperren, produkt=PRODUKT), {"OBI": []})

        aufrufe = [aufruf.args[0] for aufruf in abrufen.call_args_list]
        self.assertEqual(aufrufe.count("Auslandsshop"), 3)
        self.assertEqual(aufrufe.count("OBI"), 4)
        meldungen = "\n".join(aufruf.args[0] for aufruf in ausgeben.call_args_list)
        self.assertIn("FR", meldungen)
        self.assertIn("403", meldungen)

        uhr.monotonic.return_value = 4800
        self.assertEqual(pruefen(quellen, sperren, produkt=PRODUKT), {"OBI": []})
        uhr.monotonic.return_value = 8399
        self.assertEqual(pruefen(quellen, sperren, produkt=PRODUKT), {"OBI": []})
        self.assertEqual(sum(aufruf.args[0] == "Auslandsshop" for aufruf in abrufen.call_args_list), 4)

        blockiert = False
        uhr.monotonic.return_value = 8400
        self.assertEqual(pruefen(quellen, sperren, produkt=PRODUKT), {"Auslandsshop": [], "OBI": []})
        blockiert = True
        abrufen.reset_mock()
        for sekunden in (9000, 9600):
            uhr.monotonic.return_value = sekunden
            self.assertEqual(pruefen(quellen, sperren, produkt=PRODUKT), {"OBI": []})
        self.assertEqual(sum(aufruf.args[0] == "Auslandsshop" for aufruf in abrufen.call_args_list), 2)


class ZustandsTests(DatenordnerTestCase):
    def setUp(self):
        super().setUp()
        self.zustand = {"quellen": {}, "gemeldet": {}, "preise": {}}

    def runde(self, **ergebnisse):
        treffer = list(treffer_suchen(ergebnisse, self.zustand, Decimal(1299)))
        for key, angebot in treffer:
            preis = angebot.vergleichspreis
            self.zustand["gemeldet"][key] = str(preis) if preis is not None else None
        return [angebot.vergleichspreis for _, angebot in treffer]

    def angebot(self, preis, lieferbar=True, name="Otto"):
        preis = Decimal(preis) if preis is not None else None
        return [Angebot(name, URL, preis, preis, lieferbar)]

    def test_preisgrenze_preissenkung_und_wiederverfuegbarkeit(self):
        self.assertEqual(self.runde(Otto=self.angebot(1299)), [1299])
        self.assertEqual(self.runde(Otto=self.angebot(1299)), [])
        self.assertEqual(self.runde(Otto=self.angebot(1250)), [1250])
        self.assertEqual(self.runde(Otto=self.angebot(1275)), [])
        self.assertEqual(self.runde(Otto=self.angebot(1260)), [1260])
        self.assertEqual(self.runde(Otto=self.angebot(1260, False)), [])
        self.assertEqual(self.runde(Otto=self.angebot(1260)), [1260])

    def test_ausgeschlossene_angebote_setzen_meldung_bis_zur_wiederverfuegbarkeit_zurueck(self):
        angebote = self.angebot(1200)
        self.assertEqual(self.runde(Otto=angebote), [1200])
        for aenderung in ({"lieferbar": "vorbestellung"}, {"b_ware": True}, {"preis_netto": True}):
            with self.subTest(aenderung=aenderung):
                ausgeschlossen = replace(angebote[0], preis=Decimal(900), gesamtpreis=Decimal(900), **aenderung)
                self.assertEqual(self.runde(Otto=[ausgeschlossen, *angebote]), [])
                self.assertEqual(self.runde(Otto=[ausgeschlossen]), [])
                self.assertEqual(self.runde(Otto=angebote), [1200])

    def test_duplikat_und_temporaerer_quellenfehler(self):
        self.assertEqual(self.runde(Otto=self.angebot(1200), idealo=self.angebot(1250, name="OTTO DE")), [1200])
        self.assertEqual(self.runde(idealo=self.angebot(1250, name="OTTO DE")), [])
        self.assertEqual(self.runde(Otto=self.angebot(1200), idealo=self.angebot(1250, name="OTTO DE")), [])

    def test_gesamtpreis_hat_vorrang_vor_artikelpreis(self):
        angebot = Angebot("OBI", URL, Decimal(1250), Decimal(1300), True)
        self.assertEqual(self.runde(OBI=[angebot]), [])
        self.assertEqual(self.runde(OBI=[replace(angebot, gesamtpreis=Decimal(1299))]), [1299])

    def test_artikelpreis_zaehlt_bei_unbekannten_versandkosten(self):
        angebot = Angebot("OBI", URL, Decimal(1300), None, True)
        an_der_grenze = replace(angebot, preis=Decimal(1299))
        self.assertEqual(self.runde(OBI=[angebot]), [])
        self.assertEqual(self.runde(OBI=[an_der_grenze]), [1299])
        self.assertEqual(self.runde(OBI=[an_der_grenze]), [])
        self.assertEqual(self.runde(OBI=[replace(angebot, preis=Decimal(1250))]), [1250])

    def test_unbekannter_preis_meldet_einmal_und_bekannter_preis_meldet_erneut(self):
        angeboten = self.angebot(None, name="OBI")
        self.assertEqual(self.runde(OBI=[replace(angeboten[0], lieferbar=None)]), [])
        self.assertEqual(self.runde(OBI=angeboten), [None])
        self.assertEqual(self.runde(OBI=angeboten), [])
        self.assertEqual(self.runde(OBI=self.angebot(1300, name="OBI")), [])
        self.assertEqual(self.runde(OBI=self.angebot(1299, name="OBI")), [1299])
        self.assertEqual(self.runde(OBI=angeboten), [])
        self.assertEqual(self.runde(OBI=self.angebot(None, False, name="OBI")), [])
        self.assertEqual(self.runde(OBI=angeboten), [None])

    def test_unbekannter_preis_verdraengt_kein_beziffertes_angebot_desselben_haendlers(self):
        self.assertEqual(self.runde(OBI=self.angebot(None, name="OBI"), idealo=self.angebot(900, name="OBI DE")), [900])

    def test_nur_angebote_mit_bestaetigtem_versand_nach_deutschland_melden(self):
        ergebnisse = {
            "Shop AT": [Angebot("Shop AT", URL, Decimal(799), Decimal(839), True, versand_nach_de=True)],
            "Shop FR": [Angebot("Shop FR", URL, Decimal(749), Decimal(749), True, versand_nach_de=False)],
            "Shop NL": [Angebot("Shop NL", URL, Decimal(759), Decimal(759), True, versand_nach_de=None)],
            "Shop IT": [Angebot("Shop IT", URL, Decimal(769), None, True, versand_nach_de=None)],
            "Shop ES": [Angebot("Shop ES", URL, None, None, True, versand_nach_de=None)],
        }
        treffer = list(treffer_suchen(ergebnisse, self.zustand, Decimal(1299)))
        self.assertEqual([angebot.haendler for _, angebot in treffer], ["Shop AT"])

    def test_auslandsangebot_verdeckt_keine_wiederverfuegbarkeit_in_deutschland(self):
        de = self.angebot(799, name="Beispielshop")
        nur_frankreich = [replace(de[0], versand_nach_de=False)]
        self.assertEqual(self.runde(DE=de, FR=nur_frankreich), [799])
        self.assertEqual(self.runde(DE=[replace(de[0], lieferbar=False)], FR=nur_frankreich), [])
        self.assertEqual(self.runde(DE=de, FR=nur_frankreich), [799])


class EinmallaufTests(DatenordnerTestCase):
    def test_frische_installation_ruft_ohne_produkt_keine_quellen_ab(self):
        with (patch("sys.argv", ["waechter.py", "--einmal", "--nur-abfragen"]),
              patch("waechter.pruefen") as pruefung, patch("waechter.ausgeben")):
            self.assertEqual(main(), 0)
        pruefung.assert_not_called()
        self.assertEqual(list(self.ordner.iterdir()), [])

    def test_nur_abfragen_prueft_quellen_ohne_zustand_und_benachrichtigungen(self):
        quellen = {"OBI": Quelle("OBI", URL, "DE", True)}
        config = {"name": PRODUKT["name"], "ean": PRODUKT["ean"], "preis_max": 1000, "quellen": {"OBI": URL},
                  "whatsapp_modus": "lokal"}
        angebot = Angebot("OBI", URL, Decimal(799), Decimal(839), True)
        with (
            patch("sys.argv", ["waechter.py", "--einmal", "--nur-abfragen"]),
            patch("waechter.config_lesen", return_value=config),
            patch("waechter.LOGGER"),
            patch("waechter.ausgeben"),
            patch("waechter.pruefen", return_value={"OBI": [angebot]}) as pruefung,
            patch("waechter.einzelinstanz") as sperre,
            patch("waechter.zustand_laden") as laden,
            patch("waechter.zustand_speichern") as speichern,
            patch("waechter.alarmieren") as alarm,
        ):
            self.assertEqual(main(), 0)
        pruefung.assert_called_once()
        self.assertEqual(pruefung.call_args.args[0], quellen)
        self.assertEqual(pruefung.call_args.kwargs["produkt"]["name"], config["name"])
        sperre.assert_not_called()
        laden.assert_not_called()
        speichern.assert_not_called()
        alarm.assert_not_called()
        self.assertEqual(list(self.ordner.iterdir()), [])


class HintergrundTests(DatenordnerTestCase):
    def test_einmallauf_schreibt_ohne_standardausgabe_ins_log(self):
        config = {"name": PRODUKT["name"], "preis_max": 1000,
                  "quellen": {"OBI": URL, "Otto": "https://otto.example.de/portasplit-cool"}}
        with (
            patch("sys.argv", ["waechter.py", "--einmal"]),
            patch("sys.stdout", None),
            patch("sys.stderr", None),
            patch("waechter.config_lesen", return_value=config),
            patch("waechter.abrufen", side_effect=[RuntimeError("Testfehler"), []]),
        ):
            self.assertEqual(main(), 0)

        log = (self.ordner / "waechter.log").read_text(encoding="utf-8")
        self.assertIn("Midea PortaSplit Cool — Preisgrenze", log)
        self.assertIn("Unerwarteter Quellenfehler bei OBI [DE]", log)
        self.assertIn("RuntimeError: Testfehler", log)
        self.assertIn("Otto [DE] — keine Angebote gefunden", log)

    @unittest.skipUnless(hasattr(subprocess, "CREATE_NO_WINDOW"), "Windows-Prozessstart")
    def test_venv_neustart_ohne_standardausgabe_verwendet_pythonw_ohne_fenster(self):
        skripte = self.ordner / ".venv" / "Scripts"
        skripte.mkdir(parents=True)
        (skripte / "python.exe").touch()
        pythonw = skripte / "pythonw.exe"
        pythonw.touch()
        with (
            patch("sys.stdout", None),
            patch("sys.stderr", None),
            patch("waechter.subprocess.call", return_value=3) as aufruf,
        ):
            self.assertEqual(in_projektumgebung_starten(), 3)

        aufruf.assert_called_once()
        self.assertEqual(aufruf.call_args.args[0][0], str(pythonw))
        self.assertEqual(aufruf.call_args.kwargs["creationflags"], subprocess.CREATE_NO_WINDOW)

    @unittest.skipUnless(hasattr(subprocess, "CREATE_NO_WINDOW"), "Windows-Stoppereignis")
    def test_stoppereignis_signalisiert_den_prozess_der_sperrdatei(self):
        import _winapi

        if not hasattr(_winapi, "OpenEventW"):
            self.skipTest("OpenEventW benötigt Python 3.13")

        sperrpfad = self.ordner / ".waechter.lock"
        with stoppereignis(sperrpfad) as stoppen, sperrpfad.open("rb", buffering=0) as sperrdatei:
            sperrdatei.seek(1)
            self.assertEqual(sperrdatei.read(), f"{os.getpid()}\n".encode("ascii"))
            self.assertFalse(stoppen())

            handle = _winapi.OpenEventW(0x0002, False, f"Global\\Preiswaechter-{os.getpid()}")
            try:
                _winapi.SetEvent(handle)
                self.assertTrue(stoppen())
            finally:
                _winapi.CloseHandle(handle)

        self.assertEqual(sperrpfad.read_bytes(), b"")


class WhatsAppTests(DatenordnerTestCase):
    def setUp(self):
        super().setUp()
        self.telefon = "+490000000000"
        self.apikey = "test-api-key"
        self.config = {"whatsapp_modus": "callmebot", "whatsapp_telefon": self.telefon,
                       "whatsapp_apikey": self.apikey}
        self.lokal = {"whatsapp_empfaenger": self.telefon}
        self.angebot = Angebot("Händler & Söhne", URL + "?aktion=1&farbe=weiss",
                               Decimal("899.99"), Decimal("939.89"), True)
        self.sendezeit = self.ordner / ".whatsapp.json"
        self.node = self.enterContext(patch("waechter.subprocess.run"))
        self.node.return_value = subprocess.CompletedProcess(args=[], returncode=0, stderr="")
        self.aufruf = self.enterContext(patch("waechter.urlopen"))
        self.aufruf.return_value.__enter__.return_value.status = 200
        self.popup = self.enterContext(patch("waechter.toast_anzeigen"))
        self.enterContext(patch("waechter.webbrowser.open", return_value=True))
        self.standardausgabe = self.enterContext(redirect_stdout(io.StringIO()))
        self.fehlerausgabe = self.enterContext(redirect_stderr(io.StringIO()))

    def treffer(self, config):
        alarmieren(PRODUKT["name"], self.angebot, config)

    def probe(self, config):
        with (
            patch("sys.argv", ["waechter.py", "--test-benachrichtigung"]),
            patch("waechter.config_lesen", return_value=config),
            patch("waechter.RotatingFileHandler"),
            patch("waechter.LOGGER"),
        ):
            self.assertEqual(main(), 0)

    def test_treffer_sendet_get_mit_kodierten_angebotsdaten(self):
        self.treffer(self.config)

        self.popup.assert_called_once()
        self.node.assert_not_called()
        self.aufruf.assert_called_once()
        anfrage = self.aufruf.call_args.args[0]
        self.assertEqual(anfrage.get_method(), "GET")
        self.assertIsNone(anfrage.data)
        ziel = urlsplit(anfrage.full_url)
        self.assertEqual((ziel.scheme, ziel.netloc, ziel.path),
                         ("https", "api.callmebot.com", "/whatsapp.php"))
        parameter = parse_qs(ziel.query)
        self.assertEqual(parameter["phone"], [self.telefon])
        self.assertEqual(parameter["apikey"], [self.apikey])
        [meldung] = parameter["text"]
        for bestandteil in (self.angebot.haendler, "939,89 € inkl. Versand", "lieferbar ja", self.angebot.url):
            self.assertIn(bestandteil, meldung)

    def test_unvollstaendige_konfiguration_sendet_nichts(self):
        for config in ({}, {"whatsapp_empfaenger": ""}, {"whatsapp_empfaenger": "+49XXXXXXXXXX"},
                       {"whatsapp_modus": "aus", **self.lokal},
                       {"whatsapp_telefon": self.telefon, "whatsapp_apikey": self.apikey},
                       {"whatsapp_modus": "callmebot", "whatsapp_telefon": self.telefon},
                       {"whatsapp_modus": "callmebot", "whatsapp_apikey": self.apikey}):
            with self.subTest(felder=tuple(config)):
                self.popup.reset_mock()
                self.treffer(config)
                self.popup.assert_called_once()
                self.aufruf.assert_not_called()
                self.node.assert_not_called()
        self.assertFalse(self.sendezeit.exists())

    def test_versandfehler_wird_ohne_zugangsdaten_geloggt_und_popup_bleibt_aktiv(self):
        query = urlencode({"phone": self.telefon, "apikey": self.apikey})
        url = "https://api.callmebot.com/whatsapp.php?" + query
        fehlertext = f"{url} {self.telefon} {self.apikey}"
        for fehler in (HTTPError(url, 403, fehlertext, None, None), URLError(fehlertext)):
            with self.subTest(fehler=type(fehler).__name__):
                self.sendezeit.unlink(missing_ok=True)
                self.popup.reset_mock()
                self.aufruf.side_effect = fehler
                with self.assertLogs("waechter", level="WARNING") as log:
                    self.treffer(self.config)

                self.popup.assert_called_once()
                self.assertIn("WhatsApp", "\n".join(log.output))
                konsole = self.standardausgabe.getvalue() + self.fehlerausgabe.getvalue()
                self.assertNotIn("WhatsApp", konsole)
                ausgabe = "\n".join(log.output) + konsole
                for vertraulich in (self.telefon, self.telefon[1:], self.apikey, url):
                    self.assertNotIn(vertraulich, ausgabe)

    def test_lokaler_versand_uebergibt_utf8_text_ueber_stdin(self):
        with self.assertLogs("waechter", level="INFO") as log:
            self.treffer(self.lokal)

        self.popup.assert_called_once()
        self.aufruf.assert_not_called()
        self.node.assert_called_once()
        args, kwargs = self.node.call_args
        self.assertEqual(args, (["node", str(self.ordner / "whatsapp" / "send.js"), "--an", self.telefon],))
        erwartet = dict(
            input=f"Midea PortaSplit Cool\nHändler & Söhne | 939,89 € inkl. Versand | lieferbar ja\n{self.angebot.url}",
            encoding="utf-8", stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=65, check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual({name: kwargs[name] for name in erwartet}, erwartet)
        self.assertIn("INFO:waechter:WhatsApp gesendet", log.output)
        self.assertNotIn(self.telefon, self.sendezeit.read_text(encoding="utf-8"))

    def test_popup_und_whatsapp_weisen_auf_fehlende_preisangaben_hin(self):
        for preis, hinweis in ((Decimal("899.99"), "899,99 € zzgl. Versand (unbekannt)"),
                               (None, "Preis unbekannt – Preis bitte prüfen")):
            with self.subTest(preis=preis):
                self.sendezeit.unlink(missing_ok=True)
                angebot = replace(self.angebot, preis=preis, gesamtpreis=None)
                alarmieren(PRODUKT["name"], angebot, self.lokal)
                self.assertIn(hinweis, self.popup.call_args.args[1])
                meldung = self.node.call_args.kwargs["input"]
                self.assertIn(hinweis, meldung)
                self.assertIn("lieferbar ja", meldung)

    def test_lokale_versandfehler_werden_ohne_nummer_geloggt(self):
        for fehler, returncode, hinweis in (
            (None, 2, "koppeln.bat"),
            (None, 3, "Zeitlimit"),
            (subprocess.TimeoutExpired(["node", self.telefon], 65), 0, "Zeitlimit"),
            (OSError(self.telefon), 0, "Node.js"),
        ):
            with self.subTest(hinweis=hinweis, returncode=returncode):
                self.sendezeit.unlink(missing_ok=True)
                self.popup.reset_mock()
                self.node.side_effect = fehler
                self.node.return_value.returncode = returncode
                with self.assertLogs("waechter", level="WARNING") as log:
                    self.treffer(self.lokal)
                self.popup.assert_called_once()
                self.assertIn(hinweis, "\n".join(log.output))
                self.assertNotIn(self.telefon[1:], "\n".join(log.output))
        self.assertNotIn("WhatsApp", self.standardausgabe.getvalue() + self.fehlerausgabe.getvalue())

    def test_lokaler_versand_loggt_sicheren_close_grund_aus_stderr(self):
        fremde_nummer = "490123456789@s.whatsapp.net"
        sitzungsschluessel = "BeispielNurFuerTests0fj20j4k="
        grund = "WhatsApp-Verbindung geschlossen (Code 428: Verbindung geschlossen)."
        self.node.return_value.returncode = 1
        self.node.return_value.stderr = (
            f"{grund}\n{self.telefon} {fremde_nummer} privateKey={sitzungsschluessel}\n"
        )

        with self.assertLogs("waechter", level="WARNING") as log:
            self.treffer(self.lokal)

        protokoll = "\n".join(log.output)
        self.assertIn(grund, protokoll)
        for vertraulich in (self.telefon[1:], fremde_nummer, sitzungsschluessel):
            self.assertNotIn(vertraulich, protokoll)
        self.assertNotIn("WhatsApp gesendet", protokoll)

    def test_lokaler_versand_loggt_abmeldung_mit_kopplungshinweis(self):
        hinweis = "WhatsApp abgemeldet - koppeln.bat erneut ausführen"
        self.node.return_value.returncode = 2
        self.node.return_value.stderr = hinweis + "\n"

        with self.assertLogs("waechter", level="WARNING") as log:
            self.treffer(self.lokal)

        self.assertIn(hinweis, "\n".join(log.output))

    def test_fehlgeschlagene_whatsapp_treffer_werden_bis_zum_erfolg_erneut_versucht(self):
        config = {"name": PRODUKT["name"], "preis_max": 1000, "quellen": {"OBI": URL}} | self.lokal
        guenstiger = replace(self.angebot, gesamtpreis=Decimal("919.89"))
        noch_guenstiger = replace(self.angebot, gesamtpreis=Decimal("909.89"))
        runden = (
            (self.angebot, 1, None, 1, 1),
            (self.angebot, 0, "939.89", 2, 1),
            (self.angebot, 0, "939.89", 2, 1),
            (guenstiger, 1, "939.89", 3, 2),
            (guenstiger, 0, "919.89", 4, 2),
            (guenstiger, 0, "919.89", 4, 2),
            (noch_guenstiger, 1, "919.89", 5, 3),
            (replace(noch_guenstiger, lieferbar=False), 0, None, 5, 3),
        )
        with (
            patch("sys.argv", ["waechter.py", "--einmal"]),
            patch("waechter.config_lesen", return_value=config),
            patch("waechter.stoppereignis") as stoppereignis,
            patch("waechter.pruefen") as pruefung,
            patch("waechter.time.time") as uhr,
        ):
            stoppereignis.return_value.__enter__.return_value.return_value = False
            for nummer, (angebot, exitcode, preis, node_aufrufe, popups) in enumerate(runden, start=1):
                with self.subTest(runde=nummer):
                    uhr.return_value = 10_000 + 600 * nummer
                    pruefung.return_value = {"OBI": [angebot]}
                    self.node.return_value.returncode = exitcode
                    self.assertEqual(main(), 0)
                    gemeldet = json.loads((self.ordner / "state.json").read_text(encoding="utf-8"))["gemeldet"]
                    self.assertEqual(list(gemeldet.values()), [preis] if preis is not None else [])
                    self.assertEqual(self.node.call_count, node_aufrufe)
                    self.assertEqual(self.popup.call_count, popups)

    @patch("waechter.time")
    def test_mindestabstand_gilt_nach_neustart_und_zwischen_versandarten(self, uhr):
        uhr.time.side_effect = [1000, 1020]
        self.treffer(self.lokal)
        self.assertEqual(json.loads(self.sendezeit.read_text(encoding="utf-8")), {"gesperrt_bis": 1140})

        uhr.time.side_effect = None
        uhr.time.return_value = 1139
        self.treffer(self.config)
        self.probe(self.lokal)
        self.node.assert_called_once()
        self.aufruf.assert_not_called()
        self.assertEqual(self.popup.call_count, 3)

        uhr.time.return_value = 1140
        self.treffer(self.config)
        self.aufruf.assert_called_once()
        self.assertEqual(self.popup.call_count, 4)

    def test_test_benachrichtigung_sendet_probe_bei_laufendem_waechter(self):
        with einzelinstanz(self.ordner / ".waechter.lock"):
            self.probe(self.lokal)

        self.popup.assert_called_once()
        self.node.assert_called_once()
        self.aufruf.assert_not_called()
        meldung = self.node.call_args.kwargs["input"]
        self.assertEqual(meldung, "Testnachricht vom Preiswächter.")
        self.popup.assert_called_with("Preiswächter · Test", meldung)


if __name__ == "__main__":
    unittest.main()
