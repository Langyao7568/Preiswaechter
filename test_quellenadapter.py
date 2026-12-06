import json
import unittest
from decimal import Decimal
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup

from quellen import Angebot, Quellenfehler, abrufen, direkt_angebote
from test_hilfen import DatenordnerTestCase
from validierung import IMPORT_PRODUKT_ID


URL = "https://shop.example.de/lautsprecher"
LAUTSPRECHER = {"id": "test-a", "name": "Klangbox Mini", "ean": "4000000000001", "suchbegriffe": []}


def html(inhalt):
    return BeautifulSoup(inhalt, "html.parser")


def produktseite(angebote, sichtbarer_inhalt="", **daten):
    produkt = {"@type": "Product", "name": LAUTSPRECHER["name"], "offers": angebote} | daten
    return html(f'<script type="application/ld+json">{json.dumps(produkt)}</script>{sichtbarer_inhalt}')


class QuellenadapterTests(DatenordnerTestCase):
    def test_sichtbare_vorbestellung_ueberstimmt_instock_mit_lieferwoche(self):
        seite = produktseite({"price": 1099, "availability": "InStock"}, '''
            <main>
                <h1>Klangbox Mini</h1>
                <div><span>Vorbestellung, voraussichtliche Lieferwoche</span> <strong>52</strong></div>
            </main>
        ''')
        [angebot] = direkt_angebote(seite, "Shop", URL, produkt=LAUTSPRECHER)
        self.assertEqual(angebot.lieferbar, "vorbestellung")
        self.assertEqual(angebot.lieferdatum, "KW 52")
        self.assertFalse(angebot.trefferfaehig)

    def test_vorbestellung_in_sichtbarem_text(self):
        for inhalt, datum in (
            ("Pre-Order", None), ("Backorder", None), ("Voorbestelling", None),
            ("Liefertermin unbekannt", None), ("Levertijd onbekend", None),
            ("Lieferung <b>ab</b> <time>15.01.2027</time>", "15.01.2027"),
            ("Lieferung ab dem 15. Januar 2027", "15. Januar 2027"),
            ("Voraussichtlich lieferbar ab Mitte Januar", "Mitte Januar"),
        ):
            with self.subTest(inhalt=inhalt):
                seite = produktseite({"price": 89, "availability": "InStock"}, f"<main><p>{inhalt}</p></main>")
                [angebot] = direkt_angebote(seite, "Shop", URL, produkt=LAUTSPRECHER)
                self.assertEqual((angebot.lieferbar, angebot.lieferdatum), ("vorbestellung", datum))

    def test_schema_vorbestellung_und_lieferdatum(self):
        for status in ("PreOrder", "BackOrder", "PreSale"):
            with self.subTest(status=status):
                seite = produktseite({
                    "price": 89, "availability": {"@id": f"https://schema.org/{status}"},
                    "availabilityStarts": "2027-01-15",
                })
                [angebot] = direkt_angebote(seite, "Shop", URL, produkt=LAUTSPRECHER)
                self.assertEqual((angebot.lieferbar, angebot.lieferdatum), ("vorbestellung", "2027-01-15"))

    def test_ausgeblendete_vorbestellung_und_zubehoer_werden_ignoriert(self):
        seite = produktseite({"price": 89, "availability": "InStock"}, '''
            <main>
                <span hidden>Vorbestellung</span>
                <div aria-hidden="true">Levertijd onbekend</div>
                <div class="product-recommendations"><p>Vorbestellung</p><p>B-Ware</p></div>
                <p>Lieferung ab 10 €</p>
            </main>
            <footer>Zweite Chance</footer>
        ''')
        [angebot] = direkt_angebote(seite, "Shop", URL, produkt=LAUTSPRECHER)
        self.assertIs(angebot.lieferbar, True)
        self.assertFalse(angebot.b_ware)

    def test_schema_zustand_markiert_nur_angebot_mit_b_ware(self):
        angebote = [{"price": 99, "availability": "InStock", "itemCondition": "NewCondition"}]
        angebote.extend({"price": 49, "availability": "InStock", "itemCondition": {"@id": "https://schema.org/" + zustand}}
                        for zustand in ("UsedCondition", "RefurbishedCondition", "DamagedCondition"))
        ausgabe = direkt_angebote(produktseite(angebote), "Shop", URL, produkt=LAUTSPRECHER)
        self.assertEqual([a.b_ware for a in ausgabe], [False, True, True, True])
        self.assertEqual([a.trefferfaehig for a in ausgabe], [True, False, False, False])

    def test_b_ware_in_sichtbarem_produktzustand_oder_titel(self):
        for inhalt in ("<h1>Klangbox Mini – Zweite Chance</h1>", "<p>B-Ware</p>", "<p>Zustand: gebraucht</p>",
                       "<p>Artikelzustand: Retoure, wie neu</p>", "<h1>Klangbox Mini – refurbished</h1>",
                       "<span>tweedekans</span>"):
            with self.subTest(inhalt=inhalt):
                seite = produktseite({"price": 75, "availability": "InStock"}, inhalt)
                [angebot] = direkt_angebote(seite, "Shop", URL, produkt=LAUTSPRECHER)
                self.assertTrue(angebot.b_ware)
                self.assertFalse(angebot.trefferfaehig)

    def test_alter_zweite_chance_url_pfad_kennzeichnet_keine_neuware_als_b_ware(self):
        seite = produktseite({"price": 99, "availability": "InStock"}, "<main><h1>Klangbox Mini</h1><p>Neu</p></main>")
        [angebot] = direkt_angebote(seite, "Shop", URL + "-zweite-chance-1", produkt=LAUTSPRECHER)
        self.assertFalse(angebot.b_ware)

    def test_bruttopreis_aus_preisspezifikationen_mit_versand(self):
        seite = produktseite({
            "price": "923.53", "availability": "InStock",
            "priceSpecification": [
                {"price": "923.53", "valueAddedTaxIncluded": False},
                {"price": "1099.00", "valueAddedTaxIncluded": True},
                {"price": "1299.00", "valueAddedTaxIncluded": True, "priceType": "StrikethroughPrice"},
            ],
            "shippingDetails": {"shippingDestination": {"addressCountry": "DE"}, "shippingRate": {"value": "25.00"}},
        })
        [angebot] = direkt_angebote(seite, "Shop", URL, produkt=LAUTSPRECHER)
        self.assertEqual((angebot.preis, angebot.gesamtpreis), (Decimal("1099.00"), Decimal("1124.00")))
        self.assertFalse(angebot.preis_netto)

    def test_sichtbarer_bruttopreis_vor_strukturiertem_preis_und_versteckter_variante(self):
        seite = produktseite({"price": "923.53", "availability": "InStock"}, '''
            <main>
                <div class="badge-stock-preorder">Vorbestellung – Lieferung ab Mitte Januar</div>
                <select hidden><option>€923,53</option></select>
                <div class="price">
                    <div class="price-container">
                        <div>Normaler Preis <span>€1.099,00</span></div>
                        <div>Spare €21,98 mit Code SKONTO</div>
                    </div>
                    <div class="vat-percentage">(19% inkl. MwSt.)</div>
                </div>
            </main>
        ''')
        [angebot] = direkt_angebote(seite, "Shop", URL, produkt=LAUTSPRECHER)
        self.assertEqual(angebot.preis, Decimal("1099.00"))
        self.assertFalse(angebot.preis_netto)
        self.assertEqual((angebot.lieferbar, angebot.lieferdatum), ("vorbestellung", "Mitte Januar"))

    def test_sichtbarer_endpreis_vor_strukturierten_duplikaten_und_uvp(self):
        offer = {"price": "1763.50", "availability": "OutOfStock"}
        duplikat = {"@type": "Product", "name": LAUTSPRECHER["name"], "offers": offer}
        seite = produktseite(offer, f'''
            <script type="application/ld+json">{json.dumps(duplikat)}</script>
            <main>
                <product-price>
                    <span><span class="price">2.098,57 €</span></span>
                    <span class="compare-at-price">2.378,33 €</span>
                </product-price>
            </main>
        ''')
        angebote = direkt_angebote(seite, "Shop", URL, produkt=LAUTSPRECHER)
        self.assertEqual([a.preis for a in angebote], [Decimal("2098.57")] * 2)

    def test_sichtbare_steuerlabels_vor_und_nach_dem_betrag(self):
        for inhalt in ("Netto: 923,53 € | Brutto: 1.099,00 €", "923,53 € netto | 1.099,00 € brutto"):
            with self.subTest(inhalt=inhalt):
                seite = produktseite({"price": "923.53", "availability": "InStock"}, f"<main><p>{inhalt}</p></main>")
                [angebot] = direkt_angebote(seite, "Shop", URL, produkt=LAUTSPRECHER)
                self.assertEqual(angebot.preis, Decimal("1099.00"))
                self.assertFalse(angebot.preis_netto)

    def test_versandfreigrenze_ist_kein_bruttopreis(self):
        seite = produktseite({"price": "1079.93", "availability": "InStock", "valueAddedTaxIncluded": True}, '''
            <main>
                <p class="price">
                    <del aria-hidden="true">2.102,34 €</del>
                    <span class="screen-reader-text">Ursprünglicher Preis war: 2.102,34 €.</span>
                    <ins aria-hidden="true">1.079,92 €</ins>
                    <span class="screen-reader-text">Aktueller Preis ist: 1.079,92 €.</span>
                </p>
                <p>inkl. 19 % MwSt. zzgl. Versand | Kostenloser Versand ab 300€ (ausg. Speditionsware)</p>
            </main>
        ''')
        [angebot] = direkt_angebote(seite, "Shop", URL, produkt=LAUTSPRECHER)
        self.assertEqual(angebot.preis, Decimal("1079.92"))
        self.assertFalse(angebot.preis_netto)

    def test_bruttopreis_mit_nachkommastellen_in_eigenem_html_element(self):
        seite = produktseite({"price": "899.98", "availability": "InStock"}, '''
            <main><p>899<span>,</span><sup>99</sup> € <span>inkl. 19 % MwSt.</span></p></main>
        ''')
        [angebot] = direkt_angebote(seite, "Shop", URL, produkt=LAUTSPRECHER)
        self.assertEqual(angebot.preis, Decimal("899.99"))

    def test_nettopreis_aus_sichtbarem_text_oder_preisspezifikation_hat_keinen_gesamtpreis(self):
        for inhalt, spez in (
            ("<main><p><strong>923,53 €</strong> zzgl. MwSt.</p></main>", {}),
            ("", {"priceSpecification": {"price": "923.53", "valueAddedTaxIncluded": "false"}}),
        ):
            with self.subTest(inhalt=inhalt, spez=spez):
                seite = produktseite({
                    "price": "923.53", "availability": "InStock",
                    "shippingDetails": {"shippingDestination": {"addressCountry": "DE"}, "shippingRate": {"value": 0}},
                } | spez, inhalt)
                [angebot] = direkt_angebote(seite, "Shop", URL, produkt=LAUTSPRECHER)
                self.assertEqual(angebot.preis, Decimal("923.53"))
                self.assertIsNone(angebot.gesamtpreis)
                self.assertTrue(angebot.preis_netto)
                self.assertFalse(angebot.trefferfaehig)

    def test_jsonld_waehlt_das_passende_produkt_mit_optionalem_gtin(self):
        angebote = []
        for ean, preis in (("4000000000002", "49.99"), ("04000000000001", "89.99")):
            angebote.append({
                "@type": "Product", "name": "Klangbox Mini", "gtin14": ean,
                "offers": {"price": preis, "availability": "InStock", "shippingDetails": {
                    "shippingDestination": {"addressCountry": "DE"}, "shippingRate": {"value": "4.99"},
                }},
            })
        seite = html(f'<script type="application/ld+json">{json.dumps({"@graph": angebote})}</script>')
        self.assertEqual(direkt_angebote(seite, "Shop", URL, "NL", None, produkt=LAUTSPRECHER), [
            Angebot("Shop", URL, Decimal("89.99"), Decimal("94.98"), True, True),
        ])

    def test_meta_suchbegriffe_wirken_ohne_ean_und_unabhaengig_vom_anzeigenamen(self):
        seite = html('''
            <h1>Klangbox: Mini (1. Generation)</h1>
            <meta property="product:price:amount" content="89.90">
            <meta property="product:availability" content="in stock">
        ''')
        produkt = {"name": "Lautsprecher fürs Büro", "suchbegriffe": ["klangbox mini", "1. Generation"]}
        self.assertEqual(direkt_angebote(seite, "Shop", URL, produkt=produkt), [
            Angebot("Shop", URL, Decimal("89.90"), None, True, True),
        ])
        with self.assertRaises(Quellenfehler):
            direkt_angebote(seite, "Shop", URL, produkt=produkt | {"suchbegriffe": ["klangbox mini", "2. Generation"]})

    def test_importierte_portasplit_behaelt_die_variantenpruefung(self):
        produkt = {"name": "Klimaanlage", "ean": "4048164122301", "suchbegriffe": []}
        seite = html('''
            <h1></h1>
            <meta itemprop="price" content="899.90">
            <meta itemprop="availability" content="OutOfStock">
        ''')
        erwartetes_angebot = Angebot("Shop", URL, Decimal("899.90"), None, False)
        for produkt_id in ("portasplit", IMPORT_PRODUKT_ID):
            with self.subTest(produkt_id=produkt_id):
                importiert = produkt | {"id": produkt_id}
                seite.h1.string = "Midea PortaSplit Mobile Klimaanlage (8.000 BTU)"
                self.assertEqual(direkt_angebote(seite, "Shop", URL, produkt=importiert), [erwartetes_angebot])
                seite.h1.string = "Midea PortaSplit Cool Neo (8.000 BTU)"
                with self.assertRaises(Quellenfehler):
                    direkt_angebote(seite, "Shop", URL, produkt=importiert)
        seite.h1.string = "Klimaanlage"
        self.assertEqual(direkt_angebote(seite, "Shop", URL, produkt=produkt | {"id": "manuell"}),
                         [erwartetes_angebot])

    @patch("quellen.html_laden")
    def test_geizhals_adapter_nutzt_url_domain_und_versandfilter(self, laden):
        seite = html('''
            <h1>Klangbox Mini</h1>
            <input id="offerfilter-shipping" checked>
            <div id="lazy-list--offers">
                <div class="offer offer--available" id="offer-index-0">
                    <div class="offer__clickout"><a href="/zum-shop" data-merchant-name="Shop">Zum Shop</a></div>
                    <div class="offer__price">
                        <div class="gh_price">99,90 €</div>
                        <div class="offer__delivery-costs"><div class="gh_price">89,90 €</div></div>
                    </div>
                </div>
            </div>
        ''')
        url = "https://www.geizhals.de/box.html?abc=1&t=x"
        laden.return_value = seite, url
        self.assertEqual(abrufen("Preisvergleich", url, produkt=LAUTSPRECHER), [
            Angebot("Shop", "https://www.geizhals.de/zum-shop", Decimal("89.90"), Decimal("99.90"), True),
        ])
        self.assertEqual(parse_qs(urlsplit(laden.call_args.args[0]).query), {"abc": ["1"], "t": ["v"]})

    @patch("quellen.html_laden")
    def test_ungueltiges_schema_oder_url_mit_zugangsdaten_wird_nicht_abgerufen(self, laden):
        for url in ("file:///config.json", "https://:passwort@shop.example.de", "https://shop.example.de:abc"):
            with self.subTest(url=url), self.assertRaises(Quellenfehler):
                abrufen("Shop", url, produkt=LAUTSPRECHER)
        laden.assert_not_called()


if __name__ == "__main__":
    unittest.main()
