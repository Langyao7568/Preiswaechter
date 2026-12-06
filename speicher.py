"""SQLite-Speicher für Produkte, Prüfläufe und Meldungen des Preiswächters."""

import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from uuid import uuid4

from validierung import einstellungen_validieren, produkt_validieren


DATENBANK = "preiswaechter.sqlite3"
ALTPRODUKT_ID = "portasplit"
STANDARD = {"intervall_minuten": 30, "whatsapp_modus": "lokal", "empfaenger": []}
ZUSTANDSFELDER = ("quellen", "gemeldet", "preise", "whatsapp_offen")
SCHEMA = """
CREATE TABLE IF NOT EXISTS einstellungen (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    daten TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS produkte (
    id TEXT PRIMARY KEY NOT NULL,
    revision INTEGER NOT NULL,
    daten TEXT NOT NULL,
    zustand TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pruefungen (
    id INTEGER PRIMARY KEY,
    produkt_id TEXT NOT NULL REFERENCES produkte(id) ON DELETE CASCADE,
    zeit TEXT NOT NULL,
    matcher TEXT NOT NULL,
    quellen TEXT NOT NULL,
    ergebnisse TEXT NOT NULL,
    bester_preis REAL,
    zzgl_versand INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS pruefungen_pro_produkt ON pruefungen(produkt_id, id);
CREATE TABLE IF NOT EXISTS treffer (
    id INTEGER PRIMARY KEY,
    produkt_id TEXT NOT NULL REFERENCES produkte(id) ON DELETE CASCADE,
    zeit TEXT,
    daten TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS treffer_pro_produkt ON treffer(produkt_id, id);
CREATE TABLE IF NOT EXISTS migration (
    datei TEXT PRIMARY KEY NOT NULL,
    original BLOB NOT NULL
);
"""
PRODUKT_MIT_PRUEFUNG = """
SELECT p.id, p.revision, p.daten, r.zeit, r.matcher, r.quellen, r.ergebnisse
FROM produkte AS p
LEFT JOIN pruefungen AS r ON r.id = (
    SELECT id FROM pruefungen WHERE produkt_id = p.id ORDER BY id DESC LIMIT 1
)
"""


def _dezimal_json(wert):
    if isinstance(wert, Decimal):
        return str(wert)
    raise TypeError("Der Wert kann nicht als JSON gespeichert werden.")


def _json(daten):
    return json.dumps(daten, ensure_ascii=False, allow_nan=False, default=_dezimal_json)


def _alter_zustand():
    return {feld: {} for feld in ZUSTANDSFELDER}


def _zeitstempel(zeit=None):
    if isinstance(zeit, str):
        return zeit
    datum = datetime.now(timezone.utc) if zeit is None else datetime.fromtimestamp(zeit, timezone.utc)
    return datum.isoformat(timespec="seconds")


def _quellen_ids(produkt):
    for quelle in produkt["quellen"]:
        if "id" not in quelle:
            quelle["id"] = uuid4().hex


def _matcher(produkt):
    return {feld: produkt[feld] for feld in ("name", "ean", "suchbegriffe")}


def _betrag(wert):
    try:
        betrag = Decimal(str(wert))
    except InvalidOperation:
        return None
    return betrag if betrag.is_finite() and betrag >= 0 else None


def _bester_preis(ergebnisse):
    preise = []
    for ergebnis in ergebnisse.values():
        for angebot in ergebnis.get("angebote", []):
            if (angebot.get("lieferbar") is True and angebot.get("versand_nach_de") is True
                    and not angebot.get("b_ware") and not angebot.get("preis_netto")):
                gesamt = _betrag(angebot.get("gesamtpreis"))
                preis = gesamt if gesamt is not None else _betrag(angebot.get("preis"))
                if preis is not None:
                    preise.append((preis, gesamt is None))
    if not preise:
        return None, False
    preis, zzgl_versand = min(preise)
    return float(preis), zzgl_versand


def _altdatei(pfad):
    try:
        original = pfad.read_bytes()
    except FileNotFoundError:
        return None, None
    try:
        daten = json.loads(original)
    except (ValueError, UnicodeError):
        raise ValueError(f"{pfad.name} enthält kein gültiges JSON.") from None
    if not isinstance(daten, dict):
        raise ValueError(f"{pfad.name} muss ein JSON-Objekt enthalten.")
    return daten, original


class Speicher:
    def __init__(self, datenordner):
        datenordner = Path(datenordner)
        datenordner.mkdir(parents=True, exist_ok=True)
        self.pfad = datenordner / DATENBANK
        with closing(sqlite3.connect(self.pfad, timeout=10)) as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript(SCHEMA)
        self._migrieren(datenordner)

    @contextmanager
    def _verbindung(self, schreiben=False):
        with closing(sqlite3.connect(self.pfad, timeout=10, isolation_level=None)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("BEGIN IMMEDIATE" if schreiben else "BEGIN")
            yield db
            db.commit()

    def _migrieren(self, datenordner):
        with self._verbindung(schreiben=True) as db:
            if db.execute("SELECT 1 FROM einstellungen WHERE id = 1").fetchone():
                return
            config, config_original = _altdatei(datenordner / "config.json")
            zustand, zustand_original = _altdatei(datenordner / "state.json")
            einstellungen = STANDARD.copy()
            if config is not None:
                try:
                    einstellungen = self._altprodukt_importieren(db, config, zustand)
                except ValueError as exc:
                    raise ValueError(f"Migration fehlgeschlagen: {exc}") from None
            elif zustand is not None:
                raise ValueError("Migration fehlgeschlagen: state.json ist vorhanden, config.json fehlt.")
            db.execute("INSERT INTO einstellungen VALUES (1, ?)", (_json(einstellungen),))
            for name, original in (("config.json", config_original), ("state.json", zustand_original)):
                if original is not None:
                    db.execute("INSERT INTO migration VALUES (?, ?)", (name, original))

    def _altprodukt_importieren(self, db, config, zustand):
        quellen = config.get("quellen")
        if isinstance(quellen, dict):
            quellen = [{"name": name, "url": url, "land": "DE", "versand_nach_de": True}
                       for name, url in quellen.items()]
        produkt = produkt_validieren({"name": "Midea PortaSplit Cool", "preis_max": config.get("preis_max", 1299),
                                     "ean": "4048164122301", "quellen": quellen})
        modus = config.get("whatsapp_modus", "lokal")
        telefonfeld = "whatsapp_telefon" if modus == "callmebot" else "whatsapp_empfaenger"
        empfaenger = config.get(telefonfeld, "")
        if isinstance(empfaenger, str):
            empfaenger = [empfaenger] if empfaenger.strip() else []
        einstellungen = einstellungen_validieren({"intervall_minuten": config.get("intervall_minuten", 10),
                                                 "whatsapp_modus": modus,
                                                 "empfaenger": empfaenger})
        for feld in ("telegram_token", "telegram_chat_id", "whatsapp_telefon", "whatsapp_apikey"):
            if feld in config:
                einstellungen[feld] = config[feld]
        zustand = _alter_zustand() | (zustand or {})
        if not all(isinstance(zustand.get(feld), dict) for feld in ZUSTANDSFELDER):
            raise ValueError("state.json enthält einen ungültigen Meldezustand.")
        if not all(isinstance(status, dict) for status in zustand["quellen"].values()):
            raise ValueError("state.json enthält ungültige Quellenstatus.")
        self._produkt_einfuegen(db, ALTPRODUKT_ID, produkt, zustand)
        for haendler, preis in zustand["gemeldet"].items():
            # Der alte Zustand enthält einen Vergleichspreis ohne Versanddetails und Prüfzeit.
            daten = {"haendler": haendler, "preis": preis, "status": "migriert"}
            db.execute("INSERT INTO treffer(produkt_id, daten) VALUES (?, ?)", (ALTPRODUKT_ID, _json(daten)))
        return einstellungen

    @staticmethod
    def _produkt_einfuegen(db, produkt_id, daten, zustand):
        _quellen_ids(daten)
        db.execute("INSERT INTO produkte VALUES (?, 1, ?, ?)", (produkt_id, _json(daten), _json(zustand)))

    @staticmethod
    def _produkt_mit_ergebnissen(zeile):
        produkt = json.loads(zeile["daten"]) | {"id": zeile["id"], "revision": zeile["revision"]}
        ergebnisse = {}
        if zeile["matcher"] and json.loads(zeile["matcher"]) == _matcher(produkt):
            altquellen = json.loads(zeile["quellen"])
            alte_ergebnisse = json.loads(zeile["ergebnisse"])
            ergebnisse = {q["id"]: alte_ergebnisse[q["id"]] for q in produkt["quellen"]
                          if altquellen.get(q["id"]) == q and q["id"] in alte_ergebnisse}
        preis, zzgl_versand = _bester_preis(ergebnisse)
        produkt.update(letzte_pruefung=zeile["zeit"], bester_preis=preis, bester_preis_zzgl_versand=zzgl_versand)
        return produkt, ergebnisse

    def produkte(self):
        with self._verbindung() as db:
            zeilen = db.execute(PRODUKT_MIT_PRUEFUNG + "ORDER BY p.rowid")
            return [self._produkt_mit_ergebnissen(zeile)[0] for zeile in zeilen]

    def produkt(self, produkt_id):
        with self._verbindung() as db:
            return self._produkt_lesen(db, produkt_id)

    def _produkt_lesen(self, db, produkt_id):
        zeile = db.execute(PRODUKT_MIT_PRUEFUNG + "WHERE p.id = ?", (produkt_id,)).fetchone()
        if zeile is None:
            raise KeyError(produkt_id)
        produkt, ergebnisse = self._produkt_mit_ergebnissen(zeile)
        verlauf = db.execute("""
            SELECT zeit, bester_preis, zzgl_versand FROM pruefungen
            WHERE produkt_id = ? ORDER BY id DESC LIMIT 200
            """, (produkt_id,)).fetchall()
        treffer = db.execute("""
            SELECT zeit, daten FROM treffer WHERE produkt_id = ? ORDER BY id DESC LIMIT 200
            """, (produkt_id,)).fetchall()
        produkt.update(
            ergebnisse=ergebnisse,
            preisverlauf=[{"zeit": punkt["zeit"], "bester_preis": punkt["bester_preis"],
                           "bester_preis_zzgl_versand": bool(punkt["zzgl_versand"])}
                          for punkt in reversed(verlauf)],
            trefferhistorie=[json.loads(t["daten"]) | {"zeit": t["zeit"]} for t in treffer],
        )
        return produkt

    def produkt_anlegen(self, daten):
        produkt = produkt_validieren(daten)
        produkt_id = uuid4().hex
        with self._verbindung(schreiben=True) as db:
            self._produkt_einfuegen(db, produkt_id, produkt, _alter_zustand())
            return self._produkt_lesen(db, produkt_id)

    def produkt_aendern(self, produkt_id, daten):
        if not isinstance(daten, dict):
            raise ValueError("Die Produktdaten müssen ein Objekt sein.")
        with self._verbindung(schreiben=True) as db:
            zeile = db.execute("SELECT daten FROM produkte WHERE id = ?", (produkt_id,)).fetchone()
            if zeile is None:
                raise KeyError(produkt_id)
            original = json.loads(zeile["daten"])
            neu = produkt_validieren(original | daten)
            _quellen_ids(neu)
            if neu != original:
                db.execute("UPDATE produkte SET daten = ?, revision = revision + 1 WHERE id = ?",
                           (_json(neu), produkt_id))
            return self._produkt_lesen(db, produkt_id)

    def produkt_loeschen(self, produkt_id):
        with self._verbindung(schreiben=True) as db:
            if db.execute("DELETE FROM produkte WHERE id = ?", (produkt_id,)).rowcount != 1:
                raise KeyError(produkt_id)

    def einstellungen(self):
        with self._verbindung() as db:
            return json.loads(db.execute("SELECT daten FROM einstellungen WHERE id = 1").fetchone()[0])

    def einstellungen_aendern(self, daten):
        neue_daten = einstellungen_validieren(daten)
        with self._verbindung(schreiben=True) as db:
            einstellungen = json.loads(db.execute("SELECT daten FROM einstellungen WHERE id = 1").fetchone()[0])
            einstellungen.update(neue_daten)
            db.execute("UPDATE einstellungen SET daten = ? WHERE id = 1", (_json(einstellungen),))
        return einstellungen

    def produktzustand(self, produkt_id):
        with self._verbindung() as db:
            zeile = db.execute("SELECT zustand FROM produkte WHERE id = ?", (produkt_id,)).fetchone()
            if zeile is None:
                raise KeyError(produkt_id)
            return json.loads(zeile[0])

    @staticmethod
    def _zustand_aktualisieren(db, produkt, zustand):
        return db.execute("UPDATE produkte SET zustand = ? WHERE id = ? AND revision = ?",
                          (_json(zustand), produkt["id"], produkt["revision"])).rowcount == 1

    def zustand_speichern(self, produkt, zustand):
        with self._verbindung(schreiben=True) as db:
            return self._zustand_aktualisieren(db, produkt, zustand)

    def versandzustand_speichern(self, produkt_id, zustand):
        """Bestätige begonnenen Versand auch bei einer gleichzeitigen Konfigurationsänderung.

        Der einzelne Prüf- und Versandthread schreibt den Meldezustand. Das Ändern der
        Produktkonfiguration lässt diesen Zustand bestehen.
        """
        with self._verbindung(schreiben=True) as db:
            return db.execute("UPDATE produkte SET zustand = ? WHERE id = ?",
                              (_json(zustand), produkt_id)).rowcount == 1

    def pruefung_speichern(self, produkt, zustand, ergebnisse, treffer=(), zeit=None):
        zeit = _zeitstempel(zeit)
        quellen = {quelle["id"]: quelle for quelle in produkt["quellen"]}
        ergebnisse = {key: ergebnis | {"zeit": _zeitstempel(ergebnis.get("geprueft_am", zeit))}
                      for key, ergebnis in ergebnisse.items() if key in quellen}
        preis, zzgl_versand = _bester_preis(ergebnisse)
        with self._verbindung(schreiben=True) as db:
            if not self._zustand_aktualisieren(db, produkt, zustand):
                return False
            db.execute("""
                INSERT INTO pruefungen(produkt_id, zeit, matcher, quellen, ergebnisse, bester_preis, zzgl_versand)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """, (produkt["id"], zeit, _json(_matcher(produkt)), _json(quellen), _json(ergebnisse), preis,
                      zzgl_versand))
            db.executemany("INSERT INTO treffer(produkt_id, zeit, daten) VALUES (?, ?, ?)",
                           ((produkt["id"], zeit, _json(eintrag)) for eintrag in treffer))
        return True
