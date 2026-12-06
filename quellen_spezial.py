"""Adapter für Preisvergleichsportale und Händler mit eigenem Seitenformat."""

import json
import re
from dataclasses import replace
from decimal import Decimal
from urllib.parse import parse_qsl, urlencode, urlsplit

from quellen_strukturiert import (
    EURO, KEINE_NEUWARE, PORTASPLIT_KENNUNG, VORBESTELLUNG, Angebot, Quellenfehler, euro_im_text, geld, http_url,
    jsonld_knoten, lieferdatum_im_text, liefertext, schema_angebote, schema_typ, sichtbare_steuerpreise,
    sichtbaren_preis_abgleichen, text,
)

KOSTENLOS = re.compile(r"kostenlos(?:e|er|en)?\s+(?:lieferung|versand)|versandkostenfrei|gratis\s+(?:versand|lieferung)", re.I)
LIEFERBEREICHE = {
    "euronics": ".product--details .alert.is--error",
    "obi": '[data-testid="pdp-buybox-hd-card"]',
    "mediamarkt": '[data-test^="mms-cofr-delivery_"]',
    "saturn": '[data-test^="mms-cofr-delivery_"]',
}
VERGLEICHSPORTALE = {
    "geizhals": ("de", "at", "eu", "pl", "uk"),
    "idealo": ("de", "at", "fr", "it", "es", "co.uk"),
}
AMAZON_LAENDER = ("de", "nl", "fr", "it", "es", "pl", "se", "co.uk", "com.be", "com")


def gehoert_zu(host, name, endungen):
    return any(host == f"{name}.{endung}" or host.endswith(f".{name}.{endung}") for endung in endungen)


def vergleichsportal(url):
    host = (urlsplit(url).hostname or "").rstrip(".")
    return next((name for name, endungen in VERGLEICHSPORTALE.items() if gehoert_zu(host, name, endungen)), None)


def geizhals_versandfilter(url):
    teile = urlsplit(url)
    parameter = [(name, wert) for name, wert in parse_qsl(teile.query, keep_blank_values=True) if name != "t"]
    return teile._replace(query=urlencode([("t", "v"), *parameter])).geturl()


def vergleichsprodukt_pruefen(soup, kennung):
    titel = text(soup.select_one("h1"))
    if kennung.portasplit:
        passt = kennung.name_passt(titel)
    else:
        produkte = [objekt for objekt in jsonld_knoten(soup) if schema_typ(objekt, "product")]
        passt = any(kennung.schema_passt(objekt) for objekt in produkte) if produkte else kennung.name_passt(titel)
    if not passt:
        raise Quellenfehler("Produkt nicht eindeutig auf der Vergleichsseite erkannt")


def ist_amazon(url):
    return gehoert_zu((urlsplit(url).hostname or "").rstrip("."), "amazon", AMAZON_LAENDER)


def haendler_preis(soup, quelle, url, versand_nach_de):
    preisbereich = soup.select_one("#attributes-calc-price .current-price-container")
    if preisbereich:
        preis = euro_im_text(text(preisbereich))
        status = liefertext(text(soup.select_one(".product-definition-shipping-time")))
        if preis is not None or status is not None:
            return [Angebot(quelle, url, preis, None, status, versand_nach_de)]
    return []


def haendler_lieferstatus(soup, quelle, url, angebote, versand_nach_de, *, portasplit):
    host = (urlsplit(url).hostname or "").rstrip(".")
    haendler = next((name for name in LIEFERBEREICHE if gehoert_zu(host, name, ("de",))), None)
    if haendler is None and portasplit:
        haendler = quelle.casefold()
    selektor = LIEFERBEREICHE.get(haendler)
    lieferung = text(soup.select_one(selektor)) if selektor else ""
    status = liefertext(lieferung)
    if status is False or status == VORBESTELLUNG:
        datum = lieferdatum_im_text(lieferung) if status == VORBESTELLUNG else None
        return [replace(a, lieferbar=status, lieferdatum=datum) if a.lieferbar != VORBESTELLUNG else a
                for a in angebote] or [
            Angebot(quelle, url, None, None, status, versand_nach_de, lieferdatum=datum)
        ]
    return angebote


def amazon_angebote(soup, url, quelle="Amazon.de", land="DE", versand_nach_de=True):
    verfuegbarkeit = text(soup.select_one("#availability"))
    status = liefertext(verfuegbarkeit)
    if status is None and re.search(r"currently unavailable|out of stock|niet (?:beschikbaar|op voorraad)", verfuegbarkeit, re.I):
        status = False
    elif status is None and re.search(r"\b(?:in stock|op voorraad)\b", verfuegbarkeit, re.I):
        status = True
    if status is None and soup.select_one("#buybox-see-all-buying-choices"):
        raise Quellenfehler("nur 'Alle Angebote', kein Hauptangebot mit Preis und Lieferstatus")
    if status is None:
        raise Quellenfehler("kein eindeutiger Lieferstatus im Amazon-Hauptangebot")
    preis = euro_im_text(text(soup.select_one("#corePrice_feature_div .a-offscreen, #corePriceDisplay_desktop_feature_div .a-offscreen")))
    lieferung = soup.select_one("#mir-layout-DELIVERY_BLOCK-slot-PRIMARY_DELIVERY_MESSAGE_LARGE, #deliveryBlockMessage")
    liefertext_angebot = text(lieferung)
    versand = Decimal(0) if KOSTENLOS.search(liefertext_angebot) else euro_im_text(liefertext_angebot)
    gesamt = preis + versand if preis is not None and versand is not None and land == "DE" and versand_nach_de is True else None
    haendler = text(soup.select_one("#sellerProfileTrigger")) or quelle
    return [Angebot(haendler, url, preis, gesamt, status, versand_nach_de,
                    lieferdatum=lieferdatum_im_text(verfuegbarkeit) if status == VORBESTELLUNG else None)]


def geizhals_angebote(soup, url, land="DE", versand_nach_de=True):
    inklusive = soup.select_one("#offerfilter-shipping[checked]") is not None
    angebote = []
    zeilen = soup.select('#lazy-list--offers .offer[id^="offer-index-"]')
    for zeile in zeilen:
        clickout = zeile.select_one(".offer__clickout a[href]")
        haendler = clickout.get("data-merchant-name") if clickout else ""
        if not haendler:
            raise Quellenfehler("Händlername fehlt in Geizhals-Angebotszeile")
        bezeichnung = text(zeile.select_one(".offer__details"))
        anzeige = euro_im_text(text(zeile.select_one(".offer__price > .gh_price")))
        preis = euro_im_text(text(zeile.select_one(".offer__delivery-costs .gh_price"))) if inklusive else anzeige
        lieferung = text(zeile.select_one(".offer__delivery-time"))
        status = liefertext(lieferung)
        if status is None and {"offer--available", "offer--shortly"}.intersection(zeile.get("class", [])):
            status = True
        gesamt = anzeige if inklusive and land == "DE" and preis is not None and versand_nach_de is True else None
        preis, netto = sichtbaren_preis_abgleichen(preis, False, sichtbare_steuerpreise(zeile), eindeutig=False)
        angebote.append(Angebot(
            haendler, http_url(clickout.get("href"), url) or url, preis, None if netto else gesamt, status, versand_nach_de,
            lieferdatum=lieferdatum_im_text(lieferung) if status == VORBESTELLUNG else None,
            b_ware=bool(KEINE_NEUWARE.search(bezeichnung)), preis_netto=netto,
        ))
    if not zeilen and not re.search(r"\bkeine (?:angebote|treffer)\b", text(soup.select_one("#lazy-list--offers")), re.I):
        raise Quellenfehler("Geizhals-Angebotsliste fehlt oder hat ein unbekanntes Format")
    return angebote


def idealo_angebote(soup, url, quelle="idealo", land="DE", versand_nach_de=True, *, kennung=PORTASPLIT_KENNUNG):
    knoten = list(jsonld_knoten(soup))
    produkte = [d for d in knoten if schema_typ(d, "product") and kennung.schema_passt(d)]
    strukturierte_angebote = [a for a in schema_angebote(produkte, knoten, quelle, url, land, versand_nach_de)
                              if a.haendler != quelle and (land != "DE" or a.lieferbar is not None)]
    angebote = []
    zeilen = soup.select(".productOffers-listItem")
    if not zeilen:
        if strukturierte_angebote:
            return strukturierte_angebote
        raise Quellenfehler("idealo-Angebotsliste fehlt oder hat ein unbekanntes Format")
    for zeile in zeilen:
        preisbereich = zeile.select_one(".productOffers-listItemOfferPrice")
        link = zeile.select_one('a[href*="/relocator/"], a[href*="offerId="], a.productOffers-listItemOfferPrice[href]')
        shop = zeile.select_one("[data-shop-name], .productOffers-listItemShopName, .productOffers-listItemOfferShopName")
        haendler = (shop.get("data-shop-name") or text(shop)) if shop else ""
        for aktion in zeile.select("[data-gtm-payload]") if not haendler else []:
            try:
                daten = json.loads(aktion["data-gtm-payload"])
            except ValueError:
                continue
            if isinstance(daten, dict) and isinstance(daten.get("shop_name"), str):
                haendler = daten["shop_name"]
                break
        if not haendler:
            logo = zeile.select_one('img[src*="/shop/"], img[class*="ShopLogo"]')
            haendler = logo.get("alt", "") if logo else ""
        if not haendler:
            raise Quellenfehler("Händlername fehlt in idealo-Angebotszeile")
        preis = euro_im_text(text(preisbereich))
        versand = text(zeile.select_one(".productOffers-listItemOfferShippingDetails, .productOffers-listItemShippingPrice"))
        gesamttext = re.search(rf"{EURO}\s*inkl\.?\s+versand", versand, re.I)
        if gesamttext:
            gesamt = geld(gesamttext.group(1) or gesamttext.group(2))
        elif KOSTENLOS.search(versand):
            gesamt = preis
        else:
            kosten = euro_im_text(versand)
            gesamt = preis + kosten if preis is not None and kosten is not None and "zzgl." in versand.casefold() else None
        lieferung = text(zeile.select_one(".productOffers-listItemOfferDeliveryTime, .productOffers-listItemDelivery"))
        status = liefertext(lieferung)
        angebot_url = http_url(link.get("href"), url) if link else ""
        preis, netto = sichtbaren_preis_abgleichen(preis, False, sichtbare_steuerpreise(zeile), eindeutig=False)
        angebote.append(Angebot(
            haendler, angebot_url or url, preis, gesamt if land == "DE" and not netto else None, status, versand_nach_de,
            lieferdatum=lieferdatum_im_text(lieferung) if status == VORBESTELLUNG else None,
            b_ware=bool(KEINE_NEUWARE.search(text(zeile))), preis_netto=netto,
        ))
    return list(dict.fromkeys(angebote + strukturierte_angebote))
