"""Prüfrunden und Benachrichtigungen für alle Produkte eines Datenordners."""

import hashlib
import json
import math
import subprocess
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from threading import BoundedSemaphore, Event, Lock, Thread
from urllib.parse import urlsplit

import waechter
from quellen import Quellenfehler, abrufen, geld

PARALLELE_ABRUFE = 4


def zeitstempel(sekunden):
    return datetime.fromtimestamp(sekunden, timezone.utc).isoformat() if sekunden is not None else None


def domain(url):
    return urlsplit(url).hostname.casefold().rstrip(".").removeprefix("www.")


def angebot_daten(angebot):
    return {
        "haendler": angebot.haendler, "url": angebot.url,
        "preis": str(angebot.preis) if angebot.preis is not None else None,
        "gesamtpreis": str(angebot.gesamtpreis) if angebot.gesamtpreis is not None else None,
        "lieferbar": angebot.lieferbar, "versand_nach_de": angebot.versand_nach_de,
        "lieferdatum": angebot.lieferdatum, "b_ware": angebot.b_ware, "preis_netto": angebot.preis_netto,
    }


def empfaenger_fuer(produkt, einstellungen):
    if einstellungen["whatsapp_modus"] == "aus":
        return []
    nummern = produkt.get("empfaenger") or einstellungen["empfaenger"]
    return list(dict.fromkeys(nummer.strip().lstrip("+") for nummer in nummern))


def empfaenger_key(nummer):
    return hashlib.sha256(nummer.encode("ascii")).hexdigest()


@dataclass
class Domainstatus:
    sperre: Lock = field(default_factory=Lock)
    abruf_ab: float = 0
    blockversuche: int = 0
    blockiert_bis: float = 0


class Preiswaechter:
    def __init__(self, speicher, datenordner, *, offline=False):
        self.speicher = speicher
        self.datenordner = datenordner
        self.offline = offline
        self._ende = Event()
        self._wecken = Event()
        self._statussperre = Lock()
        self._whatsapp = Lock()
        self._domains = {}
        self._netzplaetze = BoundedSemaphore(PARALLELE_ABRUFE)
        self._quellentest = Lock()
        self._worker = Thread(target=self._schleife, name="Prüfschleife", daemon=True)
        self._prueft = False
        self._angefordert = False
        self._letzter_start = None
        self._letzte_pruefung = None
        self._naechste_pruefung = None
        self._fehler = None
        self._whatsapp_abgemeldet_bei = None

    def start(self):
        if not self.offline:
            self._worker.start()

    def stop(self):
        self._ende.set()
        self._wecken.set()

    def join(self):
        if self._worker.ident is not None:
            self._worker.join()

    def status(self):
        with self._statussperre:
            return {
                "prueft": self._prueft, "angefordert": self._angefordert, "pausiert": self.offline,
                "letzte_pruefung": zeitstempel(self._letzte_pruefung),
                "naechste_pruefung": zeitstempel(self._naechste_pruefung), "fehler": self._fehler,
            }

    def request_check(self):
        with self._statussperre:
            if self.offline or self._ende.is_set() or self._prueft or self._angefordert:
                return False
            self._angefordert = True
        self._wecken.set()
        return True

    def settings_changed(self):
        self._wecken.set()

    def _schleife(self):
        versand_ab = 0
        while not self._ende.is_set():
            self._wecken.clear()
            jetzt = time.time()
            try:
                einstellungen = self.speicher.einstellungen()
                intervall = float(einstellungen["intervall_minuten"]) * 60
                with self._statussperre:
                    pruefung_ab = jetzt if self._letzter_start is None else self._letzter_start + intervall
                    self._naechste_pruefung = pruefung_ab
                    pruefen = self._angefordert or jetzt >= pruefung_ab
                    if pruefen:
                        self._angefordert = False
                        self._prueft = True
                        self._letzter_start = jetzt
                        self._naechste_pruefung = jetzt + intervall
                if pruefen:
                    try:
                        self.check_once()
                    finally:
                        with self._statussperre:
                            self._prueft = False
                            self._letzte_pruefung = time.time()
                    versand_ab = 0
                if (pruefen or jetzt >= versand_ab) and not self._ende.is_set():
                    versand_ab = self.versand_verarbeiten()
                with self._statussperre:
                    self._fehler = None
                    naechster_termin = min(self._naechste_pruefung, versand_ab)
                self._wecken.wait(max(0, naechster_termin - time.time()))
            except Exception as exc:
                with self._statussperre:
                    self._fehler = "Die letzte Aktion konnte nicht abgeschlossen werden."
                waechter.LOGGER.error("Hintergrundaktion fehlgeschlagen (%s)", type(exc).__name__)
                self._wecken.wait(10)

    def _quelle_pruefen(self, quelle, produkt):
        host = domain(quelle["url"])
        with self._statussperre:
            status = self._domains.setdefault(host, Domainstatus())
        with status.sperre:
            if self._ende.wait(max(0, status.abruf_ab - time.monotonic())):
                return None, None
            jetzt = time.time()
            daten = {"geprueft_am": jetzt, "angebote": [], "fehler": None, "blockiert": False}
            angebote = None
            if status.blockiert_bis > jetzt:
                daten.update(fehler="Abruf wegen wiederholter Blockade zurückgestellt.", blockiert=True)
            else:
                with self._netzplaetze:
                    if self._ende.is_set():
                        return None, None
                    try:
                        versand = quelle["versand_nach_de"]
                        angebote = abrufen(quelle["name"], quelle["url"], quelle["land"],
                                           versand if isinstance(versand, bool) else None, produkt=produkt)
                        freigrenze = geld(quelle.get("versandfrei_ab_de"))
                        if freigrenze is not None:
                            angebote = [
                                replace(a, gesamtpreis=a.preis) if a.versand_nach_de is True
                                and not a.preis_netto and a.gesamtpreis is None and a.preis is not None
                                and a.preis >= freigrenze else a
                                for a in angebote
                            ]
                        daten["angebote"] = [angebot_daten(angebot) | {"land": quelle["land"]} for angebot in angebote]
                        status.blockversuche = 0
                        status.blockiert_bis = 0
                    except Quellenfehler as exc:
                        daten.update(fehler=str(exc), blockiert=exc.blockiert)
                        status.blockversuche = status.blockversuche + 1 if exc.blockiert else 0
                        status.blockiert_bis = (time.time() + waechter.BLOCKPAUSE
                                                if status.blockversuche >= waechter.BLOCKVERSUCHE else 0)
                    except Exception as exc:
                        angebote = None
                        daten["fehler"] = "Produktseite konnte nicht ausgewertet werden."
                        status.blockversuche = 0
                        status.blockiert_bis = 0
                        waechter.LOGGER.warning("Quellenabruf fehlgeschlagen (%s)", type(exc).__name__)
                    finally:
                        status.abruf_ab = time.monotonic() + waechter.DOMAIN_PAUSE
            daten.update(blockversuche=status.blockversuche, blockiert_bis=status.blockiert_bis or None)
            return daten, angebote

    def test_source(self, quelle, produkt=None):
        if self.offline:
            raise ValueError("Quellentests sind in diesem Testbetrieb deaktiviert.")
        if not self._quellentest.acquire(blocking=False):
            raise ValueError("Ein Quellentest läuft bereits.")
        try:
            daten, _ = self._quelle_pruefen(quelle, produkt)
            if daten is None:
                raise ValueError("Der Wächter wird beendet.")
            return daten
        finally:
            self._quellentest.release()

    def _domain_pruefen(self, eintraege):
        ergebnisse = []
        for produkt, quelle in eintraege:
            daten, angebote = self._quelle_pruefen(quelle, produkt)
            if daten is None:
                break
            for angebot in angebote or ():
                if angebot.lieferbar == "vorbestellung" or angebot.b_ware or angebot.preis_netto:
                    waechter.LOGGER.info("%s / %s: %s", produkt["name"], quelle["name"],
                                         waechter.angebotszeile(angebot))
            ergebnisse.append((produkt["id"], quelle, daten, angebote))
        return ergebnisse

    def check_once(self):
        if self.offline or self._ende.is_set():
            return
        produkte = [produkt for produkt in self.speicher.produkte() if produkt["aktiv"]]
        einstellungen = self.speicher.einstellungen()
        quellen_pro_domain = defaultdict(list)
        for produkt in produkte:
            for quelle in produkt["quellen"]:
                quellen_pro_domain[domain(quelle["url"])].append((produkt, quelle))
        ergebnisse, erfolgreich = defaultdict(dict), defaultdict(dict)
        with ThreadPoolExecutor(max_workers=PARALLELE_ABRUFE, thread_name_prefix="Quellen") as pool:
            for stapel in pool.map(self._domain_pruefen, quellen_pro_domain.values()):
                for produkt_id, quelle, daten, angebote in stapel:
                    ergebnisse[produkt_id][quelle["id"]] = daten
                    if angebote is not None:
                        erfolgreich[produkt_id][quelle["name"]] = angebote
        if self._ende.is_set():
            return
        for produkt in produkte:
            produkt_id = produkt["id"]
            self._runde_speichern(produkt, einstellungen, ergebnisse[produkt_id], erfolgreich[produkt_id])
        waechter.LOGGER.info("Prüfrunde abgeschlossen (%d aktive Produkte, %d Quellen)", len(produkte),
                             sum(map(len, ergebnisse.values())))

    def _runde_speichern(self, produkt, einstellungen, ergebnisse, erfolgreich):
        try:
            zustand = self.speicher.produktzustand(produkt["id"])
        except KeyError:
            return  # Produkt wurde während des Abrufs gelöscht.
        quellen_namen = {q["name"] for q in produkt["quellen"] if q["versand_nach_de"] is not False}
        zustand["quellen"] = {name: status for name, status in zustand["quellen"].items() if name in quellen_namen}
        offen = zustand.setdefault("whatsapp_offen", {})
        wartend = zustand.setdefault("wartende_angebote", {})
        empfaenger = empfaenger_fuer(produkt, einstellungen)
        neue_treffer = []
        jetzt = time.time()
        for eintrag in wartend.values():
            eintrag["versandbereit"] = False
        for key, angebot in waechter.treffer_suchen(erfolgreich, zustand, geld(produkt["preis_max"])):
            preis = angebot.vergleichspreis
            eintrag = wartend.get(key)
            alter_preis = geld(eintrag["preis"]) if eintrag else None
            guenstiger = (eintrag and eintrag["bestaetigt"] and preis is not None
                          and (alter_preis is None or preis < alter_preis))
            if key not in offen or guenstiger:
                neue_treffer.append(angebot)
            if not empfaenger:
                offen.pop(key, None)
                zustand["gemeldet"][key] = str(preis) if preis is not None else None
                continue
            offen[key] = True
            eintrag = wartend.setdefault(key, {"seit": jetzt, "letzter_versuch": 0, "bestaetigt": []})
            if guenstiger:
                eintrag["bestaetigt"].clear()
            eintrag.update(versandbereit=True, revision=produkt["revision"],
                           preis=str(preis) if preis is not None else None,
                           nachricht=f"{produkt['name']}\n{waechter.angebotszeile(angebot)}\n{angebot.url}")
        zustand["wartende_angebote"] = {key: eintrag for key, eintrag in wartend.items() if key in offen}
        if self.speicher.pruefung_speichern(produkt, zustand, ergebnisse, map(angebot_daten, neue_treffer)):
            for angebot in neue_treffer:
                waechter.treffer_anzeigen(produkt["name"], angebot, einstellungen)

    def _sendezeit(self):
        try:
            daten = json.loads((self.datenordner / ".whatsapp.json").read_text(encoding="utf-8"))
            termin = daten["gesperrt_bis"]
            if type(termin) in {int, float} and 0 <= termin < math.inf:
                return termin
        except FileNotFoundError:
            return 0
        except (OSError, ValueError, KeyError, TypeError):
            pass
        return time.time() + waechter.WHATSAPP_MINDESTABSTAND

    def _whatsapp_senden(self, einstellungen, nummer, nachricht):
        konfiguration = dict(einstellungen, whatsapp_empfaenger=nummer, whatsapp_telefon=nummer)
        if einstellungen["whatsapp_modus"] == "callmebot" and not einstellungen.get("whatsapp_apikey"):
            return False
        return waechter.whatsapp_senden(konfiguration, nachricht, datenordner=self.datenordner,
                                       kopplung_melden=self._kopplung_melden)

    def _whatsapp_sitzungsstand(self):
        try:
            return (waechter.ORDNER / "whatsapp" / "auth" / "creds.json").stat().st_mtime_ns
        except OSError:
            return None

    def _kopplung_melden(self, gekoppelt):
        self._whatsapp_abgemeldet_bei = None if gekoppelt else self._whatsapp_sitzungsstand()

    def whatsapp_tray_abgemeldet(self):
        if self.offline or self.speicher.einstellungen()["whatsapp_modus"] != "lokal":
            return False
        stand = self._whatsapp_sitzungsstand()
        return stand is None or stand == self._whatsapp_abgemeldet_bei

    def versand_verarbeiten(self):
        """Bearbeitet höchstens einen Versand und gibt den nächsten möglichen Termin zurück."""
        if self.offline or self._ende.is_set():
            return math.inf
        einstellungen = self.speicher.einstellungen()
        offen = []
        for produkt in self.speicher.produkte():
            if not produkt["aktiv"]:
                continue
            try:
                zustand = self.speicher.produktzustand(produkt["id"])
            except KeyError:
                continue
            for key, eintrag in list(zustand.get("wartende_angebote", {}).items()):
                if eintrag["versandbereit"] and eintrag["revision"] == produkt["revision"]:
                    offen.append((produkt, zustand, key, eintrag))
        for produkt, zustand, key, eintrag in sorted(offen, key=lambda x: (x[3]["letzter_versuch"], x[3]["seit"])):
            nummern = empfaenger_fuer(produkt, einstellungen)
            fehlend = {empfaenger_key(nummer): nummer for nummer in nummern}
            for bestaetigt in eintrag["bestaetigt"]:
                fehlend.pop(bestaetigt, None)
            if not fehlend:
                self._versand_abschliessen(produkt, zustand, key, eintrag)
                continue
            if not self._whatsapp.acquire(blocking=False):
                return time.time() + 2
            try:
                jetzt = time.time()
                fruehestens = self._sendezeit()
                if jetzt < fruehestens:
                    return fruehestens
                try:
                    aktuell = self.speicher.produkt(produkt["id"])
                except KeyError:
                    continue
                if aktuell["revision"] != produkt["revision"] or self._ende.is_set():
                    continue
                ident, nummer = next(iter(fehlend.items()))
                eintrag["letzter_versuch"] = jetzt
                gesendet = self._whatsapp_senden(einstellungen, nummer, eintrag["nachricht"])
                if gesendet:
                    eintrag["bestaetigt"].append(ident)
                if gesendet and len(fehlend) == 1:
                    self._versand_abschliessen(produkt, zustand, key, eintrag)
                else:
                    self.speicher.versandzustand_speichern(produkt["id"], zustand)
                return max(self._sendezeit(), time.time() + waechter.WHATSAPP_MINDESTABSTAND)
            finally:
                self._whatsapp.release()
        return math.inf

    def _versand_abschliessen(self, produkt, zustand, key, eintrag):
        zustand["gemeldet"][key] = eintrag["preis"]
        del zustand["whatsapp_offen"][key]
        del zustand["wartende_angebote"][key]
        self.speicher.versandzustand_speichern(produkt["id"], zustand)

    def whatsapp_status(self):
        if self.offline:
            return {"gekoppelt": None, "meldung": "WhatsApp ist im Testbetrieb deaktiviert."}
        if not self._whatsapp.acquire(blocking=False):
            return {"gekoppelt": None, "meldung": "WhatsApp ist gerade beschäftigt. Bitte erneut prüfen."}
        try:
            with waechter.einzelinstanz(self.datenordner / ".whatsapp.lock"):
                prozess = subprocess.run(
                    ["node", str(waechter.ORDNER / "whatsapp" / "send.js"), "--pruefen"],
                    capture_output=True, encoding="utf-8", errors="replace", check=False,
                    timeout=waechter.WHATSAPP_PROZESS_TIMEOUT, creationflags=waechter.WINDOWS_CREATIONFLAGS,
                )
                abgemeldet = prozess.returncode == 2 or "Gekoppelt: nein." in prozess.stderr
                if prozess.returncode == 0 or abgemeldet:
                    self._kopplung_melden(not abgemeldet)
        except (OSError, RuntimeError, subprocess.TimeoutExpired):
            return {"gekoppelt": None, "meldung": "Der WhatsApp-Status konnte nicht geprüft werden."}
        finally:
            self._whatsapp.release()
        if prozess.returncode == 0:
            return {"gekoppelt": True, "meldung": "WhatsApp ist gekoppelt und verbunden."}
        if abgemeldet:
            return {"gekoppelt": False, "meldung": "WhatsApp ist nicht gekoppelt. Bitte koppeln.bat ausführen."}
        if "Gekoppelt: ja (lokale Sitzung vorhanden)." in prozess.stderr:
            return {"gekoppelt": True, "meldung": "Eine lokale Kopplung liegt vor. Die Verbindung ist ungeprüft."}
        return {"gekoppelt": None, "meldung": "Der WhatsApp-Status konnte nicht ermittelt werden."}

    def test_message(self):
        if self.offline:
            raise ValueError("WhatsApp ist im Testbetrieb deaktiviert.")
        einstellungen = self.speicher.einstellungen()
        nummern = empfaenger_fuer({}, einstellungen)
        if not nummern:
            raise ValueError("Bitte WhatsApp aktivieren und einen Standardempfänger speichern.")
        if not self._whatsapp.acquire(blocking=False):
            raise ValueError("WhatsApp ist gerade beschäftigt. Bitte später erneut versuchen.")
        try:
            if self._sendezeit() > time.time():
                raise ValueError("Der WhatsApp-Mindestabstand läuft noch. Bitte später erneut versuchen.")
            gesendet = self._whatsapp_senden(einstellungen, nummern[0], "Testnachricht vom Preiswächter.")
        finally:
            self._whatsapp.release()
        return {"gesendet": gesendet, "meldung": "Testnachricht gesendet." if gesendet
                else "Die Testnachricht konnte nicht gesendet werden. Bitte Kopplung und Log prüfen."}
