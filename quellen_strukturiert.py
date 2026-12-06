"""Angebotsdaten und generischer Adapter für strukturierte Händlerseiten."""

import json
import re
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from typing import Literal
from urllib.parse import urljoin, urlsplit

from bs4 import Comment

from validierung import IMPORT_PRODUKT_ID

PORTASPLIT_EAN = "4048164122301"
PORTASPLIT_MODELLNUMMER = "10002696"
ZAHL_DE = r"\d+(?:\.\d{3})*(?:,\d{2}|,-)?"
EURO = rf"(?:(?:€|\bEUR)\s*({ZAHL_DE})|({ZAHL_DE})\s*(?:€|EUR\b))"
KEINE_NEUWARE = re.compile(
    r"\b(?:b[\s-]*ware|gebraucht(?:e[rmns]?)?|refurbished|retoure[n]?|generalüberholt"
    r"|open[ -]box|zweite[\s-]+chance|tweede[\s-]?kans|tweedehands)\b", re.I,
)
VORBESTELLUNG = "vorbestellung"
MONAT = r"(?:Jan(?:uar)?|Feb(?:ruar)?|März|Mär|Apr(?:il)?|Mai|Jun[iy]?|Jul[iy]?|Aug(?:ust)?|Sept?(?:ember)?|Okt(?:ober)?|Nov(?:ember)?|Dez(?:ember)?)"
DATUM = (
    rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}[./]\d{{1,2}}(?:[./]\d{{2,4}})?\.?"
    rf"|(?:\d{{1,2}}\.?\s+|(?:Anfang|Mitte|Ende)\s+)?{MONAT}\.?\b(?:\s+\d{{4}})?)"
)
LIEFERDATUM = re.compile(
    rf"\b(?:ab|vanaf|from|on|am|zum|für)\s+(?:dem\s+)?({DATUM})"
    rf"|\b(?:lieferwoche|kw|week)\s*[:.]?\s*(\d{{1,2}}(?:[/ -]\d{{4}})?)\b",
    re.I,
)
VORBESTELLTEXT = re.compile(
    rf"\b(?:vorbestell\w*|voorbestell\w*|voorverkoop|pre[\s-]?order\w*|back[\s-]?order\w*"
    rf"|pre[\s-]?sale|levertijd\s*(?::\s*)?onbekend"
    rf"|(?:liefertermin|lieferzeit)\s*(?::\s*)?unbekannt|voraussichtlich\s+lieferbar\s+ab"
    rf"|(?:lieferung|versand|lieferbar|verfügbar)\s*:?\s*ab\s+(?:dem\s+)?{DATUM})\b", re.I,
)
KEINE_LIEFERUNG = re.compile(
    r"nicht\s+(?:mehr\s+)?(?:lieferbar|verfügbar|auf lager|lagernd|vorrätig|bestellbar|versandfertig|möglich)"
    r"|keine\s+lieferung|nur\s+(?:im markt|abholung)|ausverkauft"
    r"|kein(?:en)?\s+(?:lager)?bestand|auf anfrage|nicht zur verfügung",
    re.I,
)
LIEFERUNG = re.compile(
    r"\b(?:lieferbar|sofort verfügbar|auf lager|lagernd|vorrätig|versandbereit|versandfertig|auf bestand)\b"
    r"|\b\d+\s*(?:werk|arbeits)?tagen?\b|\b\d+\s*(?:wochen|monaten?)\b"
    r"|liefer(?:ung|termin)\s*:?\s*(?:bis|am|zwischen)\s+\S"
    r"|\bbis\s+[^\n]{1,35}\bbei dir\b",
    re.I,
)
VERSAND_IM_PREIS = re.compile(r"\b(?:preis ist bereits inklusive versandkosten|versandkosten bereits im preis enthalten)\b", re.I)
STEUER = r"(?:MwSt\.?|USt\.?|Mehrwertsteuer|Umsatzsteuer|Steuern|VAT|btw|TVA|IVA)"
BRUTTO = re.compile(rf"\b(?:brutto(?:preis)?|(?:inkl\.?|inklusive|incl\.?|including|inclusief)\s+(?:\d+(?:[.,]\d+)?\s*%\s*)?{STEUER}|(?:{STEUER})\s+(?:incl\.?|included|inbegrepen))\b", re.I)
NETTO = re.compile(rf"\b(?:netto(?:preis)?|(?:zzgl\.?|exkl\.?|exklusive|ohne|excl\.?|excluding|exclusief)\s+(?:\d+(?:[.,]\d+)?\s*%\s*)?{STEUER}|(?:{STEUER})\s+(?:excl\.?|excluded))\b", re.I)
NICHT_PRODUKTBEREICH = re.compile(
    r"(?:^|[\s_-])(?:related|recommendations?|recently-viewed|cross-?sell|up-?sell|accessories|"
    r"zubehör|faq|footer|compare-at|was-price|old-price|visually-hidden|sr-only|hidden)(?:$|[\s_-])",
    re.I,
)
PREISZUSATZ = re.compile(
    r"\b(?:spare(?:n sie)?|rabatt|ersparnis|gutschein|versandkosten|uvp|statt"
    r"|(?:versand(?:kosten)?(?:frei)?|mindestbestellwert)\s+(?:ab|bis|unter|über))\s*:?\s*$", re.I,
)
BEDINGTER_PREIS = re.compile(r"^\s*(?:pro monat|/\s*monat|monatlich|mit (?:code|gutschein))\b", re.I)
AKTUELLER_PREIS = "product-price .price, [itemprop=price], .current-price, .price-item-sale, .price .screen-reader-text"
PREISANSAGE = re.compile(r"^(?:aktueller preis|current price)\b", re.I)
GETRENNTE_NACHKOMMASTELLEN = re.compile(r"(?<=\d)\s*,\s*(?=\d{2}\b)")
KEINE_STEUERPREISE = (frozenset(), frozenset(), frozenset())


class Quellenfehler(Exception):
    def __init__(self, meldung, *, blockiert=False):
        super().__init__(meldung)
        self.blockiert = blockiert


@dataclass(frozen=True)
class Quelle:
    name: str
    url: str
    land: str
    versand_nach_de: bool | None
    versandfrei_ab_de: Decimal | None = None


@dataclass(frozen=True)
class Angebot:
    haendler: str
    url: str
    preis: Decimal | None
    gesamtpreis: Decimal | None
    lieferbar: bool | Literal["vorbestellung"] | None
    versand_nach_de: bool | None = True
    lieferdatum: str | None = None
    b_ware: bool = False
    preis_netto: bool = False

    @property
    def vergleichspreis(self):
        return self.gesamtpreis if self.gesamtpreis is not None else self.preis

    @property
    def trefferfaehig(self):
        return self.lieferbar is True and not (self.b_ware or self.preis_netto)


def geld(wert):
    if isinstance(wert, bool) or not isinstance(wert, (str, int, float, Decimal)):
        return None
    zahl = str(wert).strip()
    if isinstance(wert, str):
        if re.fullmatch(ZAHL_DE, zahl) and ("," in zahl or re.fullmatch(r"\d{1,3}(?:\.\d{3})+", zahl)):
            zahl = zahl.replace(".", "").replace(",-", ".00").replace(",", ".")
        elif not re.fullmatch(r"\d+(?:\.\d{1,2})?", zahl):
            return None
    try:
        betrag = Decimal(zahl)
        return betrag if betrag.is_finite() and betrag >= 0 else None
    except InvalidOperation:
        return None


def euro_im_text(inhalt):
    treffer = re.search(EURO, inhalt)
    return geld(treffer.group(1) or treffer.group(2)) if treffer else None


def text(knoten):
    return knoten.get_text(" ", strip=True).replace("\u00ad", "") if knoten else ""


def sichtbar(knoten):
    for element in (knoten, *knoten.parents):
        if element.name in {"script", "style", "template", "noscript", "head", "nav", "footer", "option", "s", "del", "strike"}:
            return False
        kennung = " ".join([element.get("id", ""), *element.get("class", [])])
        if (element.has_attr("hidden") or str(element.get("aria-hidden", "")).lower() == "true"
                or NICHT_PRODUKTBEREICH.search(kennung)
                or re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)\b", element.get("style", ""), re.I)):
            return False
    return True


def sichtbarer_text(knoten):
    return " ".join(
        eintrag.strip().replace("\u00ad", "") for eintrag in knoten.strings if eintrag.strip() and sichtbar(eintrag.parent)
    )


def sichtbare_textbereiche(bereich, muster, *, max_zeichen=220):
    gesehen = set()
    for fragment in bereich.find_all(string=muster):
        if isinstance(fragment, Comment) or not sichtbar(fragment.parent):
            continue
        knoten = fragment.parent
        for _ in range(5):
            if knoten is None or knoten.name in {"html", "[document]"}:
                break
            ident = id(knoten)
            if ident in gesehen:
                break
            gesehen.add(ident)
            inhalt = text(knoten)
            if len(inhalt) > max_zeichen:
                break
            if inhalt:
                yield sichtbarer_text(knoten)
            if knoten is bereich:
                break
            knoten = knoten.parent


def vorbestellung_im_html(bereich):
    datum = None
    gefunden = False
    stichwort = re.compile(r"vorbestell|voorbestell|voorverkoop|(?:pre|back)[\s-]?(?:order|sale)|liefer|versand|verfügbar|levertijd", re.I)
    for inhalt in sichtbare_textbereiche(bereich, stichwort, max_zeichen=160):
        if not VORBESTELLTEXT.search(inhalt):
            continue
        gefunden = True
        datum = lieferdatum_im_text(inhalt)
        if datum:
            break
    return gefunden, datum


def b_ware_im_html(bereich, titel):
    if KEINE_NEUWARE.search(titel):
        return True
    return any(
        KEINE_NEUWARE.fullmatch(inhalt.strip(" :–-()"))
        or (re.search(r"\b(?:artikelzustand|zustand|condition|conditie|staat)\s*:"
                      r"|\b(?:dieser artikel ist|es handelt sich um)\s+", inhalt, re.I) and KEINE_NEUWARE.search(inhalt))
        for inhalt in sichtbare_textbereiche(bereich, KEINE_NEUWARE, max_zeichen=100)
    )


def sichtbare_steuerpreise(bereich):
    brutto, netto = set(), set()
    stichwort = re.compile(rf"{BRUTTO.pattern}|{NETTO.pattern}", re.I)
    for inhalt in sichtbare_textbereiche(bereich, stichwort):
        inhalt = GETRENNTE_NACHKOMMASTELLEN.sub(",", inhalt)
        betraege = list(re.finditer(EURO, inhalt, re.I))
        preise = []
        for i, treffer in enumerate(betraege):
            davor = inhalt[betraege[i - 1].end() if i else 0:treffer.start()]
            danach = inhalt[treffer.end():betraege[i + 1].start() if i + 1 < len(betraege) else len(inhalt)]
            if PREISZUSATZ.search(davor) or BEDINGTER_PREIS.search(danach):
                continue
            if preis := geld(treffer[1] or treffer[2]):
                preise.append((preis, davor, danach))
        for i, (preis, davor, danach) in enumerate(preise):
            # Steuerlabels mit abschließendem Doppelpunkt leiten den folgenden Betrag ein.
            if davor.rstrip().endswith(":") and stichwort.search(davor):
                steuertext = davor
            elif danach.rstrip().endswith(":") and i < len(preise) - 1:
                steuertext = davor if i == 0 else ""
            else:
                steuertext = danach if stichwort.search(danach) or i else davor + " " + danach
            ist_brutto = bool(BRUTTO.search(steuertext))
            ist_netto = bool(NETTO.search(steuertext))
            if ist_brutto != ist_netto:
                (brutto if ist_brutto else netto).add(preis)
        if len(preise) == 1 and not (BRUTTO.search(inhalt) and NETTO.search(inhalt)):
            # Auch ein Rabattbetrag zwischen Endpreis und Steuerhinweis bleibt außen vor.
            (brutto if BRUTTO.search(inhalt) else netto).add(preise[0][0])
    aktuell = set()
    for knoten in bereich.select(AKTUELLER_PREIS):
        if sichtbar(knoten):
            inhalt = sichtbarer_text(knoten)
            if "screen-reader-text" in knoten.get("class", []) and not PREISANSAGE.search(inhalt):
                continue
            inhalt = GETRENNTE_NACHKOMMASTELLEN.sub(",", inhalt)
            werte = list(re.finditer(EURO, inhalt, re.I))
            if len(werte) == 1 and not BEDINGTER_PREIS.search(inhalt[werte[0].end():]):
                preis = geld(werte[0][1] or werte[0][2])
                if preis:
                    aktuell.add(preis)
    return brutto, netto, aktuell


def sichtbare_angebotsdaten(bereich, angebote, titel):
    vorbestellung, datum = vorbestellung_im_html(bereich)
    b_ware = b_ware_im_html(bereich, titel)
    return [
        replace(
            angebot,
            lieferbar=VORBESTELLUNG if vorbestellung else angebot.lieferbar,
            lieferdatum=datum or angebot.lieferdatum, b_ware=b_ware or angebot.b_ware,
        )
        for angebot in angebote
    ]


def sichtbaren_preis_abgleichen(preis, preis_netto, steuerpreise, *, eindeutig):
    brutto, netto, aktuell = steuerpreise
    if eindeutig and len(brutto) == 1:
        return next(iter(brutto)), False
    if preis in brutto:
        return preis, False
    if preis in netto or eindeutig and not brutto and netto and (preis is None or preis_netto or not aktuell - netto):
        if preis not in netto and len(netto) == 1:
            preis = next(iter(netto))
        return preis, True
    if eindeutig and not preis_netto and not brutto and len(aktuell) == 1 and not netto:
        return next(iter(aktuell)), False
    return preis, preis_netto


def http_url(wert, basis=""):
    if not isinstance(wert, str) or not wert.strip():
        return ""
    try:
        url = urljoin(basis, wert.strip())
        teile = urlsplit(url)
        if (teile.scheme in {"http", "https"} and teile.hostname and teile.username is None
                and teile.port != 0 and not re.search(r"[\s\\\x00-\x1f\x7f]", url)):
            return url
    except ValueError:
        pass
    return ""


def liefertext(wert):
    if VORBESTELLTEXT.search(wert):
        return VORBESTELLUNG
    if KEINE_LIEFERUNG.search(wert):
        return False
    if LIEFERUNG.search(wert):
        return True
    return None


def lieferdatum_im_text(wert):
    treffer = LIEFERDATUM.search(wert)
    if treffer:
        return treffer[1] or f"KW {treffer[2]}"
    treffer = re.search(DATUM, wert, re.I) if VORBESTELLTEXT.search(wert) else None
    return treffer[0] if treffer else None


def schema_name(wert):
    if isinstance(wert, dict):
        wert = wert.get("@id") or wert.get("name")
    return re.split(r"[/#:]+", str(wert).rstrip("/"))[-1].casefold()


def schema_lieferbar(wert):
    status = schema_name(wert)
    if status in {"preorder", "presale", "backorder"}:
        return VORBESTELLUNG
    if status in {"instock", "limitedavailability", "onlineonly"}:
        return True
    if status in {"outofstock", "soldout", "instoreonly", "discontinued", "reserved"}:
        return False
    return None


def schema_b_ware(wert):
    name = schema_name(wert)
    return bool(KEINE_NEUWARE.fullmatch(name)) or name in {
        "usedcondition", "refurbishedcondition", "damagedcondition", "used", "refurbished", "damaged",
    }


def objekte(wert):
    if isinstance(wert, dict):
        return [wert]
    if isinstance(wert, list):
        return [eintrag for eintrag in wert if isinstance(eintrag, dict)]
    return []


def jsonld_knoten(soup):
    def durchlaufen(wert):
        for objekt in objekte(wert):
            yield objekt
            for key in ("@graph", "mainEntity", "object", "hasVariant"):
                yield from durchlaufen(objekt.get(key))

    for script in soup.select('script[type="application/ld+json"]'):
        try:
            daten = json.loads(script.string or script.get_text(), parse_float=Decimal)
        except (ValueError, TypeError):
            continue
        yield from durchlaufen(daten)


def schema_typ(objekt, typ):
    typen = objekt.get("@type", [])
    return any(schema_name(name) == typ for name in (typen if isinstance(typen, list) else [typen]))


def portasplit_name_passt(name):
    return bool(re.search(r"\bmidea\b.*\bporta[ -]*split\b(?:[ -]+cool\b|.*\b8[. ]?000\s*BTU\b)", name, re.I)) and not re.search(
        r"\bporta[ -]*split[ -]+cool[ -]+neo\b|\b(?:halterung|schlauch|ersatzteil|fensterabdichtung|fernbedienung)\s+für\b",
        name, re.I,
    )


def wortfolge(wert):
    return " ".join(re.findall(r"[^\W_]+", wert.casefold()))


@dataclass(frozen=True)
class Produktkennung:
    name: str
    ean: str | None = None
    suchbegriffe: tuple[str, ...] = ()
    portasplit: bool = False

    def name_passt(self, name):
        if self.portasplit:
            return portasplit_name_passt(name)
        begriffe = tuple(wortfolge(wort) for wort in self.suchbegriffe or (self.name,))
        name = " " + wortfolge(name) + " "
        return all(wort and f" {wort} " in name for wort in begriffe)

    def schema_passt(self, produkt):
        name = str(produkt.get("name") or "")
        if self.ean:
            ean = self.ean.lstrip("0") or "0"
            gtins = {
                str(produkt[k]).strip().lstrip("0") or "0"
                for k in ("gtin", "gtin8", "gtin12", "gtin13", "gtin14", "ean") if produkt.get(k)
            }
            if gtins:
                return ean in gtins
            if produkt.get("sku") and (str(produkt["sku"]).strip().lstrip("0") or "0") == ean:
                return True
        if self.portasplit and str(produkt.get("mpn")) == PORTASPLIT_MODELLNUMMER:
            return True
        return self.name_passt(name)


def produktkennung(produkt):
    ean = produkt.get("ean")
    begriffe = tuple(produkt.get("suchbegriffe") or ())
    # Importierte Konfigurationen für dieses Modell erkennen weiterhin BTU-Angabe und Modellnummer.
    portasplit = produkt.get("id") in ("portasplit", IMPORT_PRODUKT_ID) and ean == PORTASPLIT_EAN and not begriffe
    return Produktkennung(produkt["name"], ean, begriffe, portasplit)


def deutsches_versandziel(ziel):
    land = ziel.get("addressCountry")
    if isinstance(land, dict):
        land = land.get("identifier") or land.get("name")
    laender = land if isinstance(land, list) else [land]
    return any(str(name).strip().casefold() in {"de", "deu", "deutschland", "germany"} for name in laender) and not any(
        ziel.get(feld) for feld in ("postalCode", "postalCodeRange", "addressRegion")
    )


def versand_nach_de_ermitteln(details, referenzen, land, vorgabe):
    if vorgabe is False:
        return False, None
    preise = []
    bestaetigt = ausgeschlossen = fremdes_ziel = False
    for detail in objekte(details):
        ident = str(detail.get("@id", ""))
        detail = referenzen.get(ident, detail)
        if re.search(r"pickup|abholung", ident + str(detail.get("name", "")), re.I):
            continue
        ziele = detail.get("shippingDestination")
        if ziele:
            ziele = ziele if isinstance(ziele, list) else [ziele]
            ziele = [referenzen.get(ziel.get("@id"), ziel) if isinstance(ziel, dict) else {"addressCountry": ziel} for ziel in ziele]
        deutschland = any(deutsches_versandziel(ziel) for ziel in ziele or [])
        gesperrt = str(detail.get("doesNotShip", "false")).casefold() in {"true", "1"}
        if deutschland and gesperrt:
            ausgeschlossen = True
        if ziele and not deutschland and not gesperrt:
            fremdes_ziel = True
        if gesperrt or not deutschland and (ziele or land != "DE" or vorgabe is not True):
            continue
        bestaetigt |= deutschland
        for rate in objekte(detail.get("shippingRate")):
            if str(rate.get("currency", "EUR")).upper() == "EUR":
                preis = geld(rate.get("value"))
                if preis is not None:
                    preise.append(preis)
    if ausgeschlossen:
        return False, None
    if bestaetigt:
        return True, min(preise, default=None)
    if fremdes_ziel and not preise:
        return None, None
    return vorgabe, min(preise, default=None)


def steuerstatus(wert):
    wert = schema_name(wert)
    if wert in {"true", "1"}:
        return True
    if wert in {"false", "0"}:
        return False
    return None


def schema_referenz(objekt, referenzen):
    ident = objekt.get("@id")
    return referenzen.get(ident, objekt) if isinstance(ident, str) else objekt


def schema_preis(angebot, referenzen):
    waehrung = str(angebot.get("priceCurrency", "EUR")).upper()
    preise = []
    for spez in objekte(angebot.get("priceSpecification")):
        spez = schema_referenz(spez, referenzen)
        if (schema_name(spez.get("priceType", "")) not in {"", "saleprice"}
                or any(spez.get(feld) for feld in ("validForMemberTier", "membershipPointsEarned", "billingDuration",
                                                   "billingIncrement", "eligibleQuantity", "referenceQuantity"))
                or str(spez.get("priceCurrency", waehrung)).upper() != "EUR"):
            continue
        preise.append((geld(spez.get("price")) or None, steuerstatus(spez.get("valueAddedTaxIncluded"))))

    betrag = (geld(angebot.get("price")) or None) if waehrung == "EUR" else None
    steuer = steuerstatus(angebot.get("valueAddedTaxIncluded"))
    if steuer is None:
        passend = {inklusive for preis, inklusive in preise if preis in {None, betrag} and inklusive is not None}
        if len(passend) == 1:
            steuer = passend.pop()
    preise.insert(0, (betrag, steuer))
    for inklusive in (True, None, False):
        for preis, status in preise:
            if preis is not None and status is inklusive:
                # Sobald ein Nettobetrag ausgewiesen ist, braucht ein abweichender Betrag eine Steuerkennzeichnung.
                if inklusive is None and any(s is False for _, s in preise):
                    continue
                return preis, inklusive is False
    return None, steuer is False


def schema_angebote(produkte, knoten, quelle, url, land="DE", versand_nach_de=True, *, steuerpreise=KEINE_STEUERPREISE):
    referenzen = {d["@id"]: d for d in knoten if isinstance(d.get("@id"), str)}
    kandidaten = []
    for produkt in produkte:
        refs = referenzen | {
            d["@id"]: d for d in objekte(produkt.get("shippingDetails")) if isinstance(d.get("@id"), str)
        }
        for eintrag in objekte(produkt.get("offers")):
            angebot = schema_referenz(eintrag, refs)
            if schema_typ(angebot, "aggregateoffer") or str(angebot.get("priceCurrency", "EUR")).upper() != "EUR":
                continue
            zielurl = http_url(angebot.get("url"), url) or url
            kandidaten.append((produkt, angebot, refs, zielurl, schema_preis(angebot, refs)))

    eindeutig = len({(zielurl, preis) for _, _, _, zielurl, preis in kandidaten}) == 1
    ergebnis = []
    for produkt, angebot, refs, zielurl, (preis, preis_netto) in kandidaten:
        preis, preis_netto = sichtbaren_preis_abgleichen(preis, preis_netto, steuerpreise, eindeutig=eindeutig)
        lieferbar = schema_lieferbar(angebot.get("availability"))
        start = angebot.get("availabilityStarts")
        lieferdatum = re.match(DATUM, start.strip(), re.I) if lieferbar == VORBESTELLUNG and isinstance(start, str) else None
        b_ware = (
            schema_b_ware(angebot.get("itemCondition")) or schema_b_ware(produkt.get("itemCondition"))
            or any(KEINE_NEUWARE.search(str(d.get("name") or "")) for d in (produkt, angebot))
        )
        details = angebot.get("shippingDetails")
        versandziel, versand = versand_nach_de_ermitteln(details, refs, land, versand_nach_de)
        if versandziel is True and land == "DE" and not details and VERSAND_IM_PREIS.search(str(produkt.get("description", ""))):
            versand = Decimal(0)
        gesamt = preis + versand if preis is not None and versand is not None and not preis_netto else None
        seller = angebot.get("seller") or angebot.get("offeredBy") or {}
        haendler = seller.get("name") if isinstance(seller, dict) else seller
        ergebnis.append(Angebot(
            haendler if isinstance(haendler, str) and haendler.strip() else quelle,
            zielurl, preis, gesamt, lieferbar, versandziel,
            lieferdatum=lieferdatum[0] if lieferdatum else None, b_ware=b_ware, preis_netto=preis_netto,
        ))
    return ergebnis


def mikrodaten(knoten):
    daten = {"@type": knoten.get("itemtype", "").split()}
    for feld in knoten.select("[itemprop]"):
        if feld.find_parent(attrs={"itemscope": True}) is not knoten:
            continue
        wert = mikrodaten(feld) if feld.has_attr("itemscope") else (
            feld.get("content") or feld.get("href") or feld.get("value") or text(feld)
        )
        for name in feld["itemprop"].split():
            if name in {"offers", "priceSpecification", "shippingDetails", "shippingDestination", "shippingRate"}:
                daten.setdefault(name, []).append(wert)
            else:
                daten.setdefault(name, wert)
    if schema_typ(daten, "offer") and "availability" not in daten:
        bereich = knoten.select_one('[data-availability], [class*="-availability"]')
        status = liefertext(text(bereich))
        if status is not None:
            daten["availability"] = {True: "InStock", False: "OutOfStock", VORBESTELLUNG: "PreOrder"}[status]
    return daten


def meta_angebote(soup, quelle, url, titel, land, versand_nach_de, kennung, *, steuerpreise=KEINE_STEUERPREISE):
    felder = {}
    for meta in soup.select("meta[content]"):
        for attribut in ("property", "name", "itemprop"):
            if meta.get(attribut):
                felder.setdefault(meta[attribut].casefold(), meta["content"])
    kandidat = {
        "name": titel or felder.get("og:title") or text(soup.title),
        "gtin13": felder.get("product:gtin13") or felder.get("product:ean") or felder.get("gtin13"),
        "gtin": felder.get("product:gtin") or felder.get("gtin"),
    }
    if not kennung.schema_passt(kandidat):
        return []
    preis = felder.get("product:price:amount") or felder.get("og:price:amount") or felder.get("product:price") or felder.get("price")
    status = felder.get("product:availability") or felder.get("og:availability") or felder.get("availability", "")
    if preis is None and not status:
        return []
    kandidat["offers"] = {
        "price": preis,
        "priceCurrency": (felder.get("product:price:currency") or felder.get("og:price:currency")
                          or felder.get("pricecurrency") or "EUR"),
        "availability": re.sub(r"[ _-]", "", schema_name(status)) or None,
        "itemCondition": felder.get("product:condition"),
    }
    return schema_angebote([kandidat], [], quelle, url, land, versand_nach_de, steuerpreise=steuerpreise)


def jsonld_mikrodaten_angebote(soup, quelle, url, land, versand_nach_de, kennung, *, steuerpreise=KEINE_STEUERPREISE):
    knoten = list(jsonld_knoten(soup))
    produkte = [objekt for objekt in knoten if schema_typ(objekt, "product")]
    passende = [objekt for objekt in produkte if kennung.schema_passt(objekt)]
    if produkte and not passende:
        raise Quellenfehler("Produkt nicht eindeutig auf der Produktseite erkannt")
    angebote = schema_angebote(passende, knoten, quelle, url, land, versand_nach_de, steuerpreise=steuerpreise)
    if angebote:
        return angebote, True

    produkte = [
        mikrodaten(knoten) for knoten in soup.select("[itemscope][itemtype]")
        if any(schema_name(typ) == "product" for typ in knoten["itemtype"].split())
    ]
    passende_mikro = [objekt for objekt in produkte if kennung.schema_passt(objekt)]
    if produkte and not passende_mikro and not passende:
        raise Quellenfehler("Produkt nicht eindeutig auf der Produktseite erkannt")
    return (
        schema_angebote(passende_mikro, [], quelle, url, land, versand_nach_de, steuerpreise=steuerpreise),
        bool(passende or passende_mikro),
    )
