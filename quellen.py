"""Produktseiten abrufen und an den passenden Quellenadapter übergeben."""

from dataclasses import replace
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from quellen_spezial import (
    amazon_angebote, geizhals_angebote, geizhals_versandfilter, haendler_lieferstatus,
    haendler_preis, idealo_angebote, ist_amazon, vergleichsportal, vergleichsprodukt_pruefen,
)
from quellen_strukturiert import (
    Angebot, Quelle, Quellenfehler, b_ware_im_html, geld, http_url, jsonld_mikrodaten_angebote,
    liefertext, meta_angebote, produktkennung, sichtbare_angebotsdaten, sichtbare_steuerpreise,
    sichtbaren_preis_abgleichen, text, vorbestellung_im_html,
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "de-DE,de;q=0.9,en;q=0.7",
}
MAX_HTML = 8 * 1024 * 1024
ABRUF_TIMEOUT = 10


def html_laden(url):
    try:
        with urlopen(Request(url, headers=HEADERS), timeout=ABRUF_TIMEOUT) as antwort:
            if antwort.headers.get("cf-mitigated") == "challenge":
                raise Quellenfehler("Bot-Schutzseite", blockiert=True)
            html = antwort.read(MAX_HTML + 1)
            if len(html) > MAX_HTML:
                raise Quellenfehler("HTML-Antwort zu groß")
            if antwort.headers.get_content_type() not in {"text/html", "application/xhtml+xml"}:
                raise Quellenfehler("Antwort enthält keine HTML-Produktseite")
            soup = BeautifulSoup(html, "html.parser", from_encoding=antwort.headers.get_content_charset())
            return soup, antwort.url
    except HTTPError as exc:
        grund = {
            403: "Zugriff verweigert", 404: "Produktseite nicht erreichbar",
            429: "Abruflimit erreicht", 503: "Dienst nicht verfügbar",
        }.get(exc.code, "Abruf fehlgeschlagen")
        blockiert = exc.code in {403, 429} or bool(exc.headers and exc.headers.get("cf-mitigated") == "challenge")
        with exc:
            if not blockiert and exc.code in {400, 503}:
                try:
                    blockiert = b"window.KPSDK" in exc.read(64 * 1024)
                except OSError:
                    pass
        if blockiert and exc.code not in {403, 429}:
            grund = "Bot-Schutz"
        raise Quellenfehler(f"HTTP {exc.code} ({grund})", blockiert=blockiert) from exc
    except URLError as exc:
        raise Quellenfehler("Netzwerkfehler beim Abruf") from exc
    except TimeoutError as exc:
        raise Quellenfehler("Zeitlimit beim Abruf erreicht") from exc


def bot_schutz(soup):
    return bool(soup.select_one('form[action*="validateCaptcha"], #challenge-form, #px-captcha')) or text(soup.title).casefold().strip(" .…") in {
        "access denied", "just a moment", "robot check", "attention required! | cloudflare",
    }


def direkt_angebote(soup, quelle, url, land="DE", versand_nach_de=True, *, produkt=None):
    kennung = produktkennung(produkt)
    titel = text(soup.select_one("#productTitle, h1"))
    bereich = soup.select_one("main, [role=main]") or soup.body or soup
    steuerpreise = sichtbare_steuerpreise(bereich)
    angebote, erkannt = jsonld_mikrodaten_angebote(
        soup, quelle, url, land, versand_nach_de, kennung, steuerpreise=steuerpreise,
    )
    name_passt = kennung.name_passt(titel)
    if not angebote and name_passt and (ist_amazon(url) or kennung.portasplit and quelle.startswith("Amazon.")):
        angebote = amazon_angebote(soup, url, quelle, land, versand_nach_de)
        angebote = [mit_sichtbarem_preis(a, steuerpreise) for a in angebote]
    if not angebote:
        angebote = meta_angebote(soup, quelle, url, titel, land, versand_nach_de, kennung, steuerpreise=steuerpreise)
    if not angebote and name_passt:
        angebote = haendler_preis(soup, quelle, url, versand_nach_de)
        angebote = [mit_sichtbarem_preis(a, steuerpreise) for a in angebote]
    if angebote or erkannt or name_passt:
        if not angebote and (any(steuerpreise) or vorbestellung_im_html(bereich)[0] or b_ware_im_html(bereich, titel)):
            angebote = [mit_sichtbarem_preis(Angebot(quelle, url, None, None, None, versand_nach_de), steuerpreise)]
        angebote = haendler_lieferstatus(soup, quelle, url, angebote, versand_nach_de, portasplit=kennung.portasplit)
        if angebote:
            return sichtbare_angebotsdaten(bereich, angebote, titel)
        raise Quellenfehler("keine auswertbaren Einzelangebote auf der Produktseite")
    raise Quellenfehler("Produkt nicht eindeutig auf der Produktseite erkannt")


def mit_sichtbarem_preis(angebot, steuerpreise):
    preis, netto = sichtbaren_preis_abgleichen(angebot.preis, angebot.preis_netto, steuerpreise, eindeutig=True)
    gesamt = angebot.gesamtpreis
    if netto:
        gesamt = None
    elif gesamt is not None and angebot.preis is not None:
        gesamt += preis - angebot.preis
    return replace(angebot, preis=preis, gesamtpreis=gesamt, preis_netto=netto)


def abrufen(quelle, url, land="DE", versand_nach_de=True, *, produkt=None):
    url = http_url(url)
    if not url:
        raise Quellenfehler("ungültige HTTP(S)-Produkt-URL")
    portal = vergleichsportal(url)
    if portal == "geizhals":
        url = geizhals_versandfilter(url)
    soup, ziel = html_laden(url)
    if bot_schutz(soup):
        raise Quellenfehler("Bot-Schutzseite oder CAPTCHA", blockiert=True)
    portal = vergleichsportal(ziel)
    if portal:
        kennung = produktkennung(produkt)
        vergleichsprodukt_pruefen(soup, kennung)
        if portal == "geizhals":
            return geizhals_angebote(soup, ziel, land, versand_nach_de)
        return idealo_angebote(soup, ziel, quelle, land, versand_nach_de, kennung=kennung)
    return direkt_angebote(soup, quelle, ziel, land, versand_nach_de, produkt=produkt)
