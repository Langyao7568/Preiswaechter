"""Validierung von Konfiguration und Eingaben der lokalen Oberfläche."""

import re
from decimal import Decimal, InvalidOperation
from ipaddress import IPv6Address
from urllib.parse import urlsplit


WHATSAPP_MODI = ("lokal", "callmebot", "aus")
WHATSAPP_PLATZHALTER = "+49XXXXXXXXXX"
IMPORT_PRODUKT_ID = "importiert"
TELEFONNUMMER = re.compile(r"\+?[1-9][0-9]{6,14}")
DOMAINTEIL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", re.I)


def _felder(daten, erlaubt):
    if not isinstance(daten, dict) or daten.keys() - erlaubt:
        raise ValueError("Unbekannte Felder oder ungültiges Datenformat.")


def _text(wert, feld, laenge=160):
    if not isinstance(wert, str) or not wert.strip() or len(wert.strip()) > laenge:
        raise ValueError(f"{feld} muss 1 bis {laenge} Zeichen enthalten.")
    if not wert.strip().isprintable():
        raise ValueError(f"{feld} enthält unzulässige Zeichen.")
    return wert.strip()


def _zahl(wert, feld, minimum, maximum, *, nachkommastellen=None):
    if isinstance(wert, bool) or not isinstance(wert, (str, int, float, Decimal)):
        raise ValueError(f"{feld} muss eine Zahl sein.")
    eingabe = str(wert).strip()
    if isinstance(wert, str):
        if re.fullmatch(r"[0-9]{1,3}(?:\.[0-9]{3})+,[0-9]+", eingabe):
            eingabe = eingabe.replace(".", "")
        if not re.fullmatch(r"[0-9]+(?:[.,][0-9]+)?", eingabe):
            raise ValueError(f"{feld} muss eine Zahl sein.")
    try:
        zahl = Decimal(eingabe.replace(",", "."))
    except InvalidOperation:
        raise ValueError(f"{feld} muss eine Zahl sein.") from None
    if not zahl.is_finite() or not minimum <= zahl <= maximum:
        raise ValueError(f"{feld} muss zwischen {minimum} und {maximum} liegen.")
    if nachkommastellen is not None and zahl != round(zahl, nachkommastellen):
        raise ValueError(f"{feld} darf höchstens {nachkommastellen} Nachkommastellen haben.")
    return int(zahl) if zahl == zahl.to_integral_value() else float(zahl)


def empfaenger_validieren(wert):
    if not isinstance(wert, list) or len(wert) > 50:
        raise ValueError("Empfänger müssen als Liste mit höchstens 50 Telefonnummern angegeben werden.")
    nummern = {}
    for nummer in wert:
        if not isinstance(nummer, str) or not TELEFONNUMMER.fullmatch(nummer.strip()):
            raise ValueError("Telefonnummern brauchen 7 bis 15 Ziffern mit Landesvorwahl und optionalem +.")
        nummern.setdefault(nummer.strip().lstrip("+"), nummer.strip())
    return list(nummern.values())


def nummer_maskieren(nummer):
    if isinstance(nummer, str) and TELEFONNUMMER.fullmatch(nummer):
        return f"•••• {nummer[-4:]}"
    return "••••"


def _http_url(wert):
    url = _text(wert, "URL", 4096)
    try:
        teile = urlsplit(url)
        if (teile.scheme not in {"http", "https"} or not teile.hostname or teile.username is not None
                or teile.password is not None
                or "\\" in url or any(zeichen.isspace() for zeichen in url)
                or teile.port == 0):
            raise ValueError
        if ":" in teile.hostname:
            IPv6Address(teile.hostname)
        else:
            ascii_host = teile.hostname.removesuffix(".").encode("idna").decode("ascii")
            if len(ascii_host) > 253 or not all(DOMAINTEIL.fullmatch(label) for label in ascii_host.split(".")):
                raise ValueError
    except (ValueError, UnicodeError):
        raise ValueError("Die Quelle braucht eine gültige HTTP- oder HTTPS-URL ohne Zugangsdaten.") from None
    return url, teile.hostname


def quelle_validieren(daten):
    _felder(daten, {"id", "name", "url", "land", "versand_nach_de", "versandfrei_ab_de"})
    url, host = _http_url(daten.get("url"))
    name = _text(daten.get("name", host.removeprefix("www.")), "Quellenname")
    land = daten.get("land", "DE")
    if not isinstance(land, str) or not re.fullmatch(r"[A-Za-z]{2}", land.strip()):
        raise ValueError("Das Land braucht einen zweistelligen Ländercode, etwa DE.")
    land = land.strip().upper()
    versand = daten.get("versand_nach_de", True if land == "DE" else "unbekannt")
    if type(versand) is not bool and versand != "unbekannt":
        raise ValueError("Versand nach Deutschland muss bestätigt, ausgeschlossen oder unbekannt sein.")
    quelle = {"name": name, "url": url, "land": land, "versand_nach_de": versand}
    if "id" in daten:
        if not isinstance(daten["id"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", daten["id"]):
            raise ValueError("Die Quellen-ID ist ungültig.")
        quelle["id"] = daten["id"]
    if daten.get("versandfrei_ab_de") is not None:
        if versand is not True:
            raise ValueError("Die Versandfreigrenze setzt bestätigten Versand nach Deutschland voraus.")
        quelle["versandfrei_ab_de"] = _zahl(daten["versandfrei_ab_de"], "Versandfreigrenze", 0, 100000000,
                                             nachkommastellen=2)
    return quelle


def produkt_validieren(daten):
    _felder(daten, {"name", "aktiv", "preis_max", "ean", "suchbegriffe", "quellen", "empfaenger"})
    name = _text(daten.get("name"), "Produktname")
    aktiv = daten.get("aktiv", True)
    if type(aktiv) is not bool:
        raise ValueError("Der Aktivstatus muss wahr oder falsch sein.")
    preis = _zahl(daten.get("preis_max"), "Preisgrenze", Decimal("0.01"), 100000000, nachkommastellen=2)
    ean = daten.get("ean", "")
    if not isinstance(ean, str) or (ean.strip() and not re.fullmatch(r"[0-9]{8}|[0-9]{12,14}", ean.strip())):
        raise ValueError("Die EAN braucht 8, 12, 13 oder 14 Ziffern.")
    suchbegriffe = daten.get("suchbegriffe", [])
    if not isinstance(suchbegriffe, list) or len(suchbegriffe) > 50:
        raise ValueError("Es sind bis zu 50 Suchbegriffe möglich.")
    suchbegriffe = list(dict.fromkeys(_text(begriff, "Suchbegriff") for begriff in suchbegriffe))
    quellen = daten.get("quellen", [])
    if not isinstance(quellen, list) or len(quellen) > 250:
        raise ValueError("Pro Produkt sind bis zu 250 Quellen möglich.")
    quellen = [quelle_validieren(quelle) for quelle in quellen]
    quellennamen = {quelle["name"].casefold() for quelle in quellen}
    ids = [quelle["id"] for quelle in quellen if "id" in quelle]
    if len(quellennamen) != len(quellen) or len(set(ids)) != len(ids):
        raise ValueError("Jede Quelle eines Produkts braucht einen eindeutigen Namen und eine eindeutige ID.")
    return {"name": name, "aktiv": aktiv, "preis_max": preis, "ean": ean.strip(), "suchbegriffe": suchbegriffe,
            "quellen": quellen, "empfaenger": empfaenger_validieren(daten.get("empfaenger", []))}


def produkt_aus_config(config):
    produkt = {feld: config[feld] for feld in ("name", "aktiv", "preis_max", "ean", "suchbegriffe", "quellen")
               if feld in config}
    if not produkt:
        return None
    quellen = produkt.get("quellen")
    if isinstance(quellen, dict):
        produkt["quellen"] = [{"name": name, "url": url, "land": "DE", "versand_nach_de": True}
                             for name, url in quellen.items()]
    return produkt_validieren(produkt)


def einstellungen_validieren(daten):
    _felder(daten, {"intervall_minuten", "whatsapp_modus", "empfaenger"})
    ergebnis = {}
    if "intervall_minuten" in daten:
        ergebnis["intervall_minuten"] = _zahl(daten["intervall_minuten"], "Prüfintervall in Minuten", 1, 10080)
    if "whatsapp_modus" in daten:
        if daten["whatsapp_modus"] not in WHATSAPP_MODI:
            raise ValueError("Der WhatsApp-Modus ist ungültig.")
        ergebnis["whatsapp_modus"] = daten["whatsapp_modus"]
    if "empfaenger" in daten:
        ergebnis["empfaenger"] = empfaenger_validieren(daten["empfaenger"])
    return ergebnis
