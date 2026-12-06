"""Startpunkt des Preiswächters und gemeinsame Benachrichtigungslogik."""

import argparse
import json
import logging
import math
import os
import re
import sqlite3
import subprocess
import sys
import time
import webbrowser
from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Event, Thread
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

ORDNER = Path(__file__).resolve().parent
WINDOWS_CREATIONFLAGS = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0


def in_projektumgebung_starten():
    if sys.platform != "win32":
        return None
    projektumgebung = ORDNER / ".venv"
    programm = "pythonw.exe" if sys.stdout is None else "python.exe"
    projektpython = projektumgebung / "Scripts" / programm
    if projektpython.is_file() and Path(sys.prefix).resolve() != projektumgebung:
        try:
            return subprocess.call(
                [str(projektpython), "-X", "utf8", __file__, *sys.argv[1:]], creationflags=WINDOWS_CREATIONFLAGS,
            )
        except KeyboardInterrupt:
            return 0


if __name__ == "__main__":
    startcode = in_projektumgebung_starten()
    if startcode is not None:
        sys.exit(startcode)
    sys.modules["waechter"] = sys.modules[__name__]

try:
    from quellen import Quelle, Quellenfehler, abrufen, geld, http_url
    from webapp import PORT as WEB_PORT
except ModuleNotFoundError as exc:
    if __name__ != "__main__" or exc.name != "bs4":
        raise
    sys.exit("Abhängigkeiten fehlen. Bitte start.bat ausführen.")

LOGGER = logging.getLogger("waechter")
PRODUKT = "Midea PortaSplit Cool"
PROBE_URL = "https://www.obi.de/p/2191158911022/midea-split-klimaanlage-portasplit-cool-mobil-weissgrau"
WHATSAPP_MINDESTABSTAND = 120
WHATSAPP_PROZESS_TIMEOUT = 65
WHATSAPP_FEHLERTEXTE = {
    "WhatsApp abgemeldet - koppeln.bat erneut ausführen",
    "WhatsApp ist nicht gekoppelt. Bitte koppeln.bat ausführen.",
    "WhatsApp-Sitzungsdateien konnten nicht gelesen werden.",
    "WhatsApp-Vorgang fehlgeschlagen. Bitte Verbindung und Kopplung prüfen.",
    "WhatsApp-Abhängigkeiten fehlen. Bitte start.bat oder koppeln.bat ausführen.",
    "WhatsApp-Verbindung ohne Statuscode geschlossen.",
    "WhatsApp-Zeitlimit beim Verbindungsaufbau erreicht.",
    "WhatsApp-Zeitlimit beim Warten auf die Serverbestätigung erreicht.",
    "WhatsApp-Zeitlimit für den Vorgang erreicht.",
}
WHATSAPP_CLOSE_GRUENDE = (
    "Zugriff verweigert", "WhatsApp-Web-Client abgelehnt", "Verbindung verloren oder Zeitlimit erreicht",
    "Mehrgeräte-Sitzung inkompatibel", "Verbindung geschlossen", "Verbindung ersetzt",
    "Sitzungs- oder Verbindungsfehler", "Dienst nicht verfügbar", "Neuverbindung erforderlich", "unbekannter Grund",
)
WHATSAPP_STATUSMELDUNG = re.compile(
    r"WhatsApp-Verbindung geschlossen \(Code [1-5][0-9]{2}: (?:"
    + "|".join(map(re.escape, WHATSAPP_CLOSE_GRUENDE)) + r")\)\."
    r"|WhatsApp(?:-Fehler beim Senden| hat den Versand nicht bestätigt)(?: \(Code [1-5][0-9]{2}\))?\."
)
DOMAIN_PAUSE = 1
BLOCKVERSUCHE = 3
BLOCKPAUSE = 3600


def ausgeben(meldung, stufe=logging.INFO):
    if sys.stdout is not None:
        print(meldung, flush=True)
    LOGGER.log(stufe, meldung)


def config_lesen():
    config = json.loads((ORDNER / "config.json").read_text(encoding="utf-8-sig"), parse_float=Decimal)
    if not isinstance(config, dict):
        raise ValueError("config.json muss ein JSON-Objekt enthalten")
    return config


def config_laden():
    config = config_lesen()
    preis_max = geld(config.get("preis_max", 1299))
    intervall = geld(config.get("intervall_minuten", 10))
    if preis_max is None or preis_max <= 0:
        raise ValueError("preis_max muss eine positive Zahl in Euro sein")
    sekunden = float(intervall) * 60 if intervall is not None else 0
    if not math.isfinite(sekunden) or sekunden <= 0:
        raise ValueError("intervall_minuten muss eine positive Zahl sein")
    return preis_max, sekunden, quellen_laden(config.get("quellen")), config


def quellen_laden(eintraege):
    if isinstance(eintraege, dict) and eintraege:
        return {name: Quelle(name, url, "DE", True) for name, url in eintraege.items()}
    if not isinstance(eintraege, list) or not eintraege:
        raise ValueError("quellen muss eine Liste mit Produktquellen sein")
    quellen = {}
    for eintrag in eintraege:
        if not isinstance(eintrag, dict):
            raise ValueError("Jede Quelle muss ein JSON-Objekt sein")
        name, url, land, versand = (eintrag.get(feld) for feld in ("name", "url", "land", "versand_nach_de"))
        if not isinstance(name, str) or not name.strip() or name in quellen:
            raise ValueError("Jede Quelle braucht einen eindeutigen Namen")
        if not http_url(url):
            raise ValueError(f"{name} braucht eine gültige HTTP(S)-Produkt-URL")
        if not isinstance(land, str) or not re.fullmatch(r"[A-Z]{2}", land):
            raise ValueError(f"{name} braucht einen zweistelligen Ländercode")
        if not isinstance(versand, bool) and versand != "unbekannt":
            raise ValueError(f"{name}: versand_nach_de muss true, false oder 'unbekannt' sein")
        grenze = geld(eintrag.get("versandfrei_ab_de"))
        if "versandfrei_ab_de" in eintrag and (grenze is None or versand is not True):
            raise ValueError(f"{name}: versandfrei_ab_de braucht einen Betrag in Euro und bestätigten DE-Versand")
        quellen[name] = Quelle(name, url, land, versand if isinstance(versand, bool) else None, grenze)
    return quellen


def zustand_laden(pfad):
    try:
        zustand = json.loads(pfad.read_text(encoding="utf-8"))
        if not isinstance(zustand, dict) or not all(isinstance(zustand.get(k), dict) for k in ("quellen", "gemeldet")):
            raise ValueError("unbekanntes Format")
        if not all(isinstance(eintrag, dict) for eintrag in zustand["quellen"].values()):
            raise ValueError("unbekanntes Quellenformat")
        if not isinstance(zustand.setdefault("preise", {}), dict):
            raise ValueError("unbekanntes Preisformat")
        if not isinstance(zustand.setdefault("whatsapp_offen", {}), dict):
            raise ValueError("unbekanntes Format für offene WhatsApp-Meldungen")
        return zustand
    except FileNotFoundError:
        pass
    except (ValueError, UnicodeError) as exc:
        ausgeben(f"state.json konnte nicht gelesen werden ({exc}). Der Zustand wird neu aufgebaut.", logging.WARNING)
    return {"quellen": {}, "gemeldet": {}, "preise": {}}


def zustand_speichern(pfad, zustand):
    temp = pfad.with_suffix(".tmp")
    temp.write_text(json.dumps(zustand, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(pfad)


@contextmanager
def einzelinstanz(pfad):
    import msvcrt

    with pfad.open("a+b") as datei:
        datei.seek(0)
        try:
            msvcrt.locking(datei.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("Für diesen Ordner läuft bereits ein Wächter") from exc
        yield datei


@contextmanager
def stoppereignis(sperr_pfad):
    import _winapi

    pid = os.getpid()
    ereignis = _winapi.CreateEventW(0, True, False, f"Global\\PortaSplit-Waechter-{pid}")

    def stoppen(sekunden=0):
        ende = time.monotonic() + sekunden
        while True:
            millisekunden = math.ceil(min(sekunden, 3600) * 1000)
            # So bleibt die Wartezeit auch im sichtbaren Betrieb per Strg+C unterbrechbar.
            status = _winapi.WaitForMultipleObjects([ereignis], False, millisekunden)
            if status == _winapi.WAIT_OBJECT_0:
                return True
            sekunden = ende - time.monotonic()
            if sekunden <= 0:
                return False

    try:
        with einzelinstanz(sperr_pfad) as sperrdatei:
            try:
                # Byte 0 bleibt gesperrt. stopp.bat liest die PID ab Byte 1.
                sperrdatei.truncate(0)
                sperrdatei.write(f"\n{pid}\n".encode("ascii"))
                sperrdatei.flush()
                yield stoppen
            finally:
                sperrdatei.truncate(0)
    finally:
        _winapi.CloseHandle(ereignis)


def euro(betrag):
    return f"{betrag:,.2f}".translate(str.maketrans(",.", ".,")) + " €"


def haendlerschluessel(name):
    name = " ".join(name.casefold().split())
    for haendler in ("amazon", "bauhaus", "mediamarkt", "obi", "otto", "saturn", "toom"):
        if name in {haendler, f"{haendler}.de", f"www.{haendler}.de", f"{haendler} de"}:
            return haendler
    return name


def angebotspreis(angebot):
    if angebot.preis_netto:
        hinweis = "Preis netto - bitte prüfen"
        return f"{euro(angebot.preis)} ({hinweis})" if angebot.preis is not None else hinweis
    if angebot.gesamtpreis is not None:
        return f"{euro(angebot.gesamtpreis)} inkl. Versand"
    if angebot.preis is not None:
        return f"{euro(angebot.preis)} zzgl. Versand (unbekannt)"
    return "Preis unbekannt – Preis bitte prüfen" if angebot.lieferbar is True else "Preis unbekannt"


def angebotszeile(angebot):
    status = {
        True: "lieferbar ja", False: "lieferbar nein", None: "Lieferstatus nicht ermittelbar",
        "vorbestellung": "Vorbestellung",
    }[angebot.lieferbar]
    if angebot.lieferbar == "vorbestellung" and angebot.lieferdatum:
        status += f" ab {' '.join(angebot.lieferdatum.split())}"
    zustand = " | B-Ware" if angebot.b_ware else ""
    return f"{' '.join(angebot.haendler.split())} | {angebotspreis(angebot)} | {status}{zustand}"


def toast_anzeigen(titel, meldung, url):
    from windows_toasts import InteractableWindowsToaster, Toast, ToastAudio

    toaster = InteractableWindowsToaster("PortaSplit-Wächter")
    toaster.show_toast(Toast([titel, meldung], audio=ToastAudio(), launch_action=url))


def telegram_senden(token, chat_id, meldung):
    if not re.fullmatch(r"\d+:[A-Za-z0-9_-]+", token):
        raise ValueError("ungültiges Token-Format")
    daten = json.dumps({"chat_id": chat_id, "text": meldung}).encode("utf-8")
    anfrage = Request(f"https://api.telegram.org/bot{token}/sendMessage", data=daten,
                      headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(anfrage, timeout=10) as antwort:
        if not json.load(antwort).get("ok"):
            raise RuntimeError("Telegram hat die Nachricht abgelehnt")


def whatsapp_fehlergrund(stderr):
    # Nur die festen Statusmeldungen des Helfers übernehmen. Fremde Diagnosen können Sitzungsdaten enthalten.
    if not isinstance(stderr, str):
        return ""
    zeilen = (zeile for zeile in stderr.splitlines() if zeile in WHATSAPP_FEHLERTEXTE
              or WHATSAPP_STATUSMELDUNG.fullmatch(zeile))
    return " / ".join(list(dict.fromkeys(zeilen))[:2])


def whatsapp_lokal_senden(telefon, meldung, *, kopplung_melden=None):
    try:
        ergebnis = subprocess.run(
            ["node", str(ORDNER / "whatsapp" / "send.js"), "--an", telefon],
            input=meldung, encoding="utf-8", errors="replace", stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            timeout=WHATSAPP_PROZESS_TIMEOUT, check=False, creationflags=WINDOWS_CREATIONFLAGS,
        )
    except subprocess.TimeoutExpired:
        LOGGER.warning("WhatsApp-Versand fehlgeschlagen (Zeitlimit erreicht)")
    except OSError:
        LOGGER.warning("WhatsApp-Versand fehlgeschlagen (Node.js konnte nicht gestartet werden)")
    else:
        if kopplung_melden is not None and ergebnis.returncode in (0, 2):
            kopplung_melden(ergebnis.returncode == 0)
        if ergebnis.returncode == 0:
            LOGGER.info("WhatsApp gesendet")
            return True
        grund = whatsapp_fehlergrund(ergebnis.stderr)
        if not grund:
            grund = {2: "bitte koppeln.bat ausführen", 3: "Zeitlimit erreicht"}.get(
                ergebnis.returncode, f"lokaler Helfer, Exitcode {ergebnis.returncode}",
            )
        LOGGER.warning("WhatsApp-Versand fehlgeschlagen (%s)", grund)
    return False


def whatsapp_callmebot_senden(telefon, apikey, meldung):
    try:
        parameter = urlencode({"phone": telefon, "text": meldung, "apikey": apikey})
        anfrage = Request(f"https://api.callmebot.com/whatsapp.php?{parameter}", method="GET")
        with urlopen(anfrage, timeout=10) as antwort:
            if not 200 <= antwort.status < 300:
                LOGGER.warning("WhatsApp-Versand fehlgeschlagen (HTTP %d)", antwort.status)
                return False
    except HTTPError as exc:
        with exc:
            LOGGER.warning("WhatsApp-Versand fehlgeschlagen (HTTP %d)", exc.code)
    except Exception:
        # Fehlermeldungen können die vollständige URL mit den Zugangsdaten enthalten.
        LOGGER.warning("WhatsApp-Versand fehlgeschlagen")
    else:
        LOGGER.info("WhatsApp gesendet")
        return True
    return False


def whatsapp_senden(config, meldung, *, datenordner=None, kopplung_melden=None):
    modus = config.get("whatsapp_modus", "lokal")
    if modus == "aus":
        return True
    if modus == "lokal":
        telefon = config.get("whatsapp_empfaenger", "")
        if isinstance(telefon, str) and not telefon.strip():
            return True
        if not isinstance(telefon, str) or not re.fullmatch(r"\+?[1-9][0-9]{6,14}", telefon.strip()):
            LOGGER.warning("WhatsApp-Versand fehlgeschlagen (ungültige Empfängernummer)")
            return False
    elif modus == "callmebot":
        telefon = config.get("whatsapp_telefon", "")
        apikey = config.get("whatsapp_apikey", "")
        if not isinstance(telefon, str) or not isinstance(apikey, str):
            LOGGER.warning("WhatsApp-Versand fehlgeschlagen (ungültige CallMeBot-Konfiguration)")
            return False
        if not telefon.strip() or not apikey.strip():
            return True
    else:
        LOGGER.warning("WhatsApp-Versand fehlgeschlagen (ungültiger Modus)")
        return False

    datenordner = ORDNER if datenordner is None else datenordner
    sperr_pfad = datenordner / ".whatsapp.json"
    gesendet = False
    try:
        with einzelinstanz(datenordner / ".whatsapp.lock"):
            try:
                sperre = json.loads(sperr_pfad.read_text(encoding="utf-8"))
            except FileNotFoundError:
                sperre = {}
            bis = sperre.get("gesperrt_bis", 0) if isinstance(sperre, dict) else None
            if not isinstance(bis, (int, float)) or not 0 <= bis < math.inf:
                raise ValueError("ungültige Sendezeit")
            jetzt = time.time()
            if jetzt < bis:
                LOGGER.info("WhatsApp-Versand übersprungen (Mindestabstand von zwei Minuten)")
                return False

            # Die vorab gespeicherte Sperre deckt einen Abbruch während des Versands ab.
            zustand_speichern(sperr_pfad, {"gesperrt_bis": jetzt + WHATSAPP_PROZESS_TIMEOUT + WHATSAPP_MINDESTABSTAND})
            try:
                if modus == "lokal":
                    gesendet = whatsapp_lokal_senden(telefon.strip(), meldung, kopplung_melden=kopplung_melden)
                else:
                    gesendet = whatsapp_callmebot_senden(telefon.strip(), apikey.strip(), meldung)
            finally:
                zustand_speichern(sperr_pfad, {"gesperrt_bis": time.time() + WHATSAPP_MINDESTABSTAND})
    except (OSError, ValueError, RuntimeError):
        LOGGER.warning("WhatsApp-Sendezeit konnte nicht gelesen, gesperrt oder gespeichert werden")
    return gesendet


def whatsapp_treffer_senden(angebot, config):
    return whatsapp_senden(config, f"{PRODUKT}\n{angebotszeile(angebot)}\n{angebot.url}")


def treffer_anzeigen(produktname, angebot, config):
    meldung = f"{angebot.haendler} · {angebotspreis(angebot)}"
    ausgeben("Ein passendes Angebot wurde gefunden.")
    try:
        toast_anzeigen(produktname, f"{meldung}\n{angebot.url}", angebot.url)
    except Exception:
        ausgeben("Windows-Popup fehlgeschlagen.", logging.WARNING)
    try:
        if not webbrowser.open(angebot.url, new=2):
            ausgeben("Der Standardbrowser konnte nicht geöffnet werden.", logging.WARNING)
    except Exception:
        ausgeben("Browser konnte nicht geöffnet werden.", logging.WARNING)

    token = str(config.get("telegram_token") or "").strip()
    chat_id = str(config.get("telegram_chat_id") or "").strip()
    if token and chat_id:
        try:
            telegram_senden(token, chat_id, f"{produktname}\n{meldung}\n{angebot.url}")
        except HTTPError as exc:
            ausgeben(f"Telegram fehlgeschlagen (HTTP {exc.code})", logging.WARNING)
        except Exception as exc:
            # TLS- oder Request-Fehler können die URL mit dem Bot-Token enthalten.
            ausgeben(f"Telegram fehlgeschlagen ({type(exc).__name__})", logging.WARNING)


def alarmieren(angebot, config):
    treffer_anzeigen(PRODUKT, angebot, config)
    return whatsapp_treffer_senden(angebot, config)


def pruefen(quellen, sperren=None, stoppen=None):
    if sperren is None:
        sperren = {}
    ergebnisse = {}
    letzter_abruf = {}
    for name, eintrag in quellen.items():
        if stoppen is not None and stoppen():
            break
        quelle = eintrag if isinstance(eintrag, Quelle) else Quelle(name, eintrag, "DE", True)
        url = quelle.url
        titel = f"{quelle.name} [{quelle.land}]"
        if not url or isinstance(url, str) and not url.strip():
            ausgeben(f"{titel} — keine Produkt-URL hinterlegt")
            continue
        if not http_url(url):
            ausgeben(f"{titel} — Fehler: ungültige HTTP(S)-Produkt-URL", logging.WARNING)
            continue
        fehler, bis = sperren.get(name, (0, 0))
        jetzt = time.monotonic()
        if bis > jetzt:
            ausgeben(f"{titel} — blockiert, nächster Versuch in {math.ceil((bis - jetzt) / 60)} Min.")
            continue
        domain = urlsplit(url.strip()).hostname.removeprefix("www.")
        if domain in letzter_abruf and (pause := DOMAIN_PAUSE - (jetzt - letzter_abruf[domain])) > 0:
            time.sleep(pause)
        try:
            angebote = abrufen(quelle.name, url, quelle.land, quelle.versand_nach_de)
            if quelle.versandfrei_ab_de is not None:
                angebote = [replace(a, gesamtpreis=a.preis) if a.versand_nach_de is True and not a.preis_netto
                            and a.gesamtpreis is None and a.preis is not None and a.preis >= quelle.versandfrei_ab_de
                            else a for a in angebote]
            sperren.pop(name, None)
            ergebnisse[name] = angebote
            zeilen = []
            for angebot in angebote:
                zeile = angebotszeile(angebot)
                if angebot.versand_nach_de is False:
                    zeile += " | kein Versand nach DE"
                elif angebot.versand_nach_de is None:
                    zeile += " | Versand nach DE unbestätigt"
                elif quelle.land != "DE":
                    zeile += " | Versand nach DE bestätigt"
                zeilen.append(zeile)
            ausgeben(f"{titel} — {' / '.join(dict.fromkeys(zeilen)) or 'keine Angebote gefunden'}")
        except Quellenfehler as exc:
            if exc.blockiert:
                fehler += 1
                bis = time.monotonic() + BLOCKPAUSE if fehler >= BLOCKVERSUCHE else 0
                sperren[name] = (fehler, bis)
                hinweis = "nächster Versuch in 60 Min." if bis else f"{fehler}/{BLOCKVERSUCHE} Blockaden"
                ausgeben(f"{titel} — blockiert: {exc} ({hinweis})", logging.WARNING)
            else:
                sperren.pop(name, None)
                ausgeben(f"{titel} — Fehler: {exc}", logging.WARNING)
        except Exception as exc:
            sperren.pop(name, None)
            LOGGER.exception("Unerwarteter Quellenfehler bei %s", titel)
            if sys.stdout is not None:
                print(f"{titel} — Fehler: {type(exc).__name__}: {exc}", flush=True)
        finally:
            letzter_abruf[domain] = time.monotonic()
    return ergebnisse


def preis_sortierschluessel(angebot):
    preis = angebot.vergleichspreis
    return preis is None, preis, angebot.gesamtpreis is None


def treffer_suchen(ergebnisse, zustand, preis_max):
    frisch = {}
    for quelle, angebote in ergebnisse.items():
        status = {}
        for angebot in angebote:
            if angebot.versand_nach_de is not True:
                continue
            key = haendlerschluessel(angebot.haendler)
            lieferbar = angebot.trefferfaehig
            if angebot.lieferbar is None and not angebot.b_ware and not angebot.preis_netto:
                lieferbar = None
            # Positive und unbekannte Einzelangebote überstimmen ein negatives Angebot desselben Händlers.
            if key not in status or status[key] is False or lieferbar is True:
                status[key] = lieferbar
            if lieferbar is True:
                if key not in frisch or preis_sortierschluessel(angebot) < preis_sortierschluessel(frisch[key]):
                    frisch[key] = angebot
        zustand["quellen"][quelle] = status

    # Die letzte Beobachtung einer gerade ausgefallenen Quelle bleibt als Lieferstatus erhalten.
    moeglich = {key for status in zustand["quellen"].values() for key, wert in status.items() if wert is not False}
    ungeprueft = {
        key for quelle, status in zustand["quellen"].items() if quelle not in ergebnisse
        for key, wert in status.items() if wert is not False
    }
    gemeldet = zustand["gemeldet"]
    preise = zustand["preise"]
    whatsapp_offen = zustand.setdefault("whatsapp_offen", {})
    for key in gemeldet.keys() - moeglich:
        del gemeldet[key]
    for key in preise.keys() - moeglich:
        del preise[key]
    for key in whatsapp_offen.keys() - moeglich:
        del whatsapp_offen[key]

    for key, angebot in sorted(frisch.items(), key=lambda paar: preis_sortierschluessel(paar[1])):
        preis = angebot.vergleichspreis
        if preis is None:
            if key not in gemeldet or key in whatsapp_offen:
                yield key, angebot
            continue
        vorher = geld(preise.get(key, gemeldet.get(key)))
        if key not in ungeprueft or vorher is None or preis < vorher:
            preise[key] = str(preis)
        if preis <= preis_max and (key in whatsapp_offen or geld(gemeldet.get(key)) is None
                                   or vorher is not None and preis < vorher):
            yield key, angebot


def webdienst_starten(datenordner, port, offline):
    from dienst import Preiswaechter
    from speicher import Speicher
    from tray import Tray
    from webapp import create_server

    with stoppereignis(datenordner / ".waechter.lock") as stoppen:
        speicher = Speicher(datenordner)
        dienst = Preiswaechter(speicher, datenordner, offline=offline)
        with create_server(speicher, dienst, port) as server:
            url = f"{server.origin}/"
            tray_stopp = Event()
            tray = Tray(dienst, url, ORDNER / "preiswaechter.ico", tray_stopp.set, LOGGER)
            webserver = Thread(target=server.serve_forever, name="Lokaler Webserver", daemon=True)
            webserver.start()
            try:
                dienst.start()
                tray.start()
                ausgeben(f"Preiswächter läuft. Oberfläche: {url}")
                while not tray_stopp.is_set() and not stoppen(0.25):
                    if not webserver.is_alive():
                        raise RuntimeError("Der lokale Webserver wurde unerwartet beendet.")
            finally:
                dienst.stop()
                tray.stop()
                server.shutdown()
                webserver.join()
                dienst.join()
    ausgeben("Wächter beendet.")
    return 0


def diagnose_neu(datenordner, args):
    from dienst import Preiswaechter
    from speicher import Speicher

    if args.nur_abfragen:
        speicher = Speicher(datenordner)
        dienst = Preiswaechter(speicher, datenordner)
        for produkt in speicher.produkte():
            if produkt["aktiv"]:
                for quelle in produkt["quellen"]:
                    daten = dienst.test_source(quelle, produkt)
                    ausgeben(f"{produkt['name']} · {quelle['name']} — "
                             f"{daten['fehler'] or str(len(daten['angebote'])) + ' Angebote'}")
        return 0
    if args.test_benachrichtigung:
        raise ValueError("Bitte die Testnachricht unter Einstellungen in der Oberfläche auslösen.")
    with stoppereignis(datenordner / ".waechter.lock"):
        dienst = Preiswaechter(Speicher(datenordner), datenordner)
        dienst.check_once()
        dienst.versand_verarbeiten()
    return 0


def main():
    parser = argparse.ArgumentParser(description="Preiswächter mit lokaler Weboberfläche")
    optionen = parser.add_mutually_exclusive_group()
    optionen.add_argument("--einmal", action="store_true", help="alle Quellen einmal abrufen")
    optionen.add_argument("--test-benachrichtigung", action="store_true",
                          help="Windows-Popup und optional WhatsApp testen")
    parser.add_argument("--nur-abfragen", action="store_true", help="Einmallauf ohne Benachrichtigungen oder Zustandsdateien")
    parser.add_argument("--datenordner", type=Path, help="alternativer Datenordner für den Webdienst")
    parser.add_argument("--port", type=int, default=WEB_PORT, help=f"lokaler HTTP-Port (Standard {WEB_PORT})")
    parser.add_argument("--offline", action="store_true", help="Weboberfläche ohne Quellenabrufe oder Benachrichtigungen")
    args = parser.parse_args()
    if args.nur_abfragen and not args.einmal:
        parser.error("--nur-abfragen setzt --einmal voraus")
    if not 1 <= args.port <= 65535:
        parser.error("--port muss zwischen 1 und 65535 liegen")
    if (args.einmal or args.test_benachrichtigung) and (args.offline or args.datenordner or args.port != WEB_PORT):
        parser.error("--offline, --datenordner und --port gelten für den Webdienst")

    datenordner = args.datenordner.resolve() if args.datenordner else ORDNER
    if args.datenordner:
        datenordner.mkdir(parents=True, exist_ok=True)

    if args.nur_abfragen:
        handler = logging.NullHandler()
    else:
        handler = RotatingFileHandler(datenordner / "waechter.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    from speicher import DATENBANK

    webdienst = not (args.einmal or args.test_benachrichtigung)
    if webdienst or (datenordner / DATENBANK).is_file():
        try:
            if webdienst:
                return webdienst_starten(datenordner, args.port, args.offline)
            return diagnose_neu(datenordner, args)
        except KeyboardInterrupt:
            ausgeben("Wächter beendet.")
            return 0
        except (OSError, ValueError, RuntimeError, sqlite3.Error) as exc:
            ausgeben(f"Start fehlgeschlagen — {exc}", logging.ERROR)
            return 1
        finally:
            LOGGER.removeHandler(handler)
            handler.close()

    zustand_pfad = ORDNER / "state.json"
    sperr_pfad = ORDNER / ".waechter.lock"

    if args.test_benachrichtigung:
        popup_status = 0
        try:
            toast_anzeigen(f"Test · {PRODUKT}", "OBI · 899,99 € (Beispielpreis)\n" + PROBE_URL, PROBE_URL)
        except Exception as exc:
            ausgeben(f"Probe-Popup fehlgeschlagen ({exc})", logging.ERROR)
            popup_status = 1
        else:
            ausgeben(f"Windows-Probe-Popup ausgelöst — OBI | 899,99 € (Beispielpreis) | {PROBE_URL}")
        try:
            config = config_lesen()
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            LOGGER.warning("WhatsApp-Probe übersprungen (config.json konnte nicht gelesen werden)")
        else:
            whatsapp_senden(
                config, f"Test · {PRODUKT}\nOBI | 899,99 € inkl. Versand (Beispielpreis) | lieferbar ja\n{PROBE_URL}",
            )
        return popup_status

    try:
        preis_max, intervall, quellen, config = config_laden()
        if args.nur_abfragen:
            ausgeben(f"{PRODUKT} — Preisgrenze {euro(preis_max)} (nur Abfrage)")
            pruefen(quellen)
            return 0
        with stoppereignis(sperr_pfad) as stoppen:
            zustand = zustand_laden(zustand_pfad)
            zustand["quellen"] = {name: s for name, s in zustand["quellen"].items() if name in quellen
                                  and http_url(quellen[name].url) and quellen[name].versand_nach_de is not False}
            ausgeben(f"{PRODUKT} — Preisgrenze {euro(preis_max)}")
            sperren = {}
            while not stoppen():
                beginn = time.monotonic()
                ergebnisse = pruefen(quellen, sperren, stoppen)
                if stoppen():
                    break
                whatsapp_offen = zustand.setdefault("whatsapp_offen", {})
                for key, angebot in treffer_suchen(ergebnisse, zustand, preis_max):
                    if key in whatsapp_offen:
                        gesendet = whatsapp_treffer_senden(angebot, config)
                    else:
                        gesendet = alarmieren(angebot, config)
                    if gesendet:
                        whatsapp_offen.pop(key, None)
                        preis = angebot.vergleichspreis
                        zustand["gemeldet"][key] = str(preis) if preis is not None else None
                    else:
                        whatsapp_offen[key] = True
                    if stoppen():
                        break
                try:
                    zustand_speichern(zustand_pfad, zustand)
                except OSError as exc:
                    ausgeben(f"state.json konnte nicht gespeichert werden ({exc})", logging.ERROR)
                if args.einmal:
                    return 0
                if stoppen(max(0, intervall - (time.monotonic() - beginn))):
                    break
            ausgeben("Wächter beendet.")
            return 0
    except KeyboardInterrupt:
        ausgeben("Wächter beendet.")
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        ausgeben(f"Start fehlgeschlagen — {exc}", logging.ERROR)
        return 1
    except Exception:
        if sys.stderr is not None:
            raise
        LOGGER.exception("Wächter fehlgeschlagen")
        return 1
    finally:
        LOGGER.removeHandler(handler)
        handler.close()


if __name__ == "__main__":
    sys.exit(main())
