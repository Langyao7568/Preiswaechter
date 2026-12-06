"""Windows-Infobereich für den laufenden Preiswächter."""

import sys
import time
import webbrowser
from dataclasses import dataclass
from datetime import datetime
from threading import Event, Thread

from quellen import geld


@dataclass(frozen=True)
class TrayStatus:
    modus: str
    letzte: str
    naechste: str
    treffer: int
    pruefung_moeglich: bool

    @property
    def tooltip(self):
        modus = {"laeuft": "läuft", "prueft gerade": "prüft gerade"}.get(self.modus, self.modus)
        return (f"Preiswächter - {modus} | letzte Prüfung {self.letzte}"
                f" | nächste {self.naechste} | {self.treffer} Treffer")


def _uhrzeit(zeit):
    return datetime.fromisoformat(zeit).astimezone().strftime("%H:%M") if zeit else "--:--"


def tray_status(status, produkte, abgemeldet):
    treffer = sum(geld(produkt["bester_preis"]) <= geld(produkt["preis_max"])
                  for produkt in produkte if produkt["aktiv"] and produkt["bester_preis"] is not None)
    if status["pausiert"]:
        modus = "Testbetrieb"
    elif status["prueft"]:
        modus = "prueft gerade"
    elif status["fehler"]:
        modus = "Fehler"
    elif abgemeldet:
        modus = "WhatsApp abgemeldet"
    elif treffer:
        modus = "Treffer!"
    else:
        modus = "laeuft"
    return TrayStatus(modus, _uhrzeit(status["letzte_pruefung"]), _uhrzeit(status["naechste_pruefung"]),
                      treffer, not (status["pausiert"] or status["prueft"] or status["angefordert"]))


class Tray:
    def __init__(self, dienst, url, symbolpfad, beenden, logger):
        self.dienst = dienst
        self.url = url
        self.symbolpfad = symbolpfad
        self.beenden = beenden
        self.logger = logger
        self.ende = Event()
        self.status = None
        self._letzter_klick = float("-inf")
        self._thread = Thread(target=self._anzeigen, name="Windows-Infobereich", daemon=True)

    def start(self):
        try:
            self._thread.start()
        except RuntimeError as exc:
            self._warnen(exc)

    def stop(self):
        self.ende.set()
        if self._thread.ident is not None:
            self._thread.join(timeout=2)

    def _warnen(self, exc):
        self.logger.warning("Tray-Symbol nicht verfügbar: %s (%s).", exc, type(exc).__name__)

    def _anzeigen(self):
        try:
            if not self.ende.is_set():
                _windows_symbol(self).run()
        except Exception as exc:
            self._warnen(exc)

    def aktualisieren(self, symbol, bilder):
        status = tray_status(self.dienst.status(), self.dienst.speicher.produkte(),
                             self.dienst.whatsapp_tray_abgemeldet())
        if self.status is None or self.status.modus != status.modus:
            symbol.icon = bilder[status.modus]
        if self.status is None or self.status.tooltip != status.tooltip:
            symbol.title = status.tooltip
        self.status = status

    def menue(self, Menu, MenuItem):
        return Menu(
            MenuItem("Oberfläche öffnen", self._oberflaeche_oeffnen, default=True),
            MenuItem("Jetzt prüfen", lambda: self.dienst.request_check(),
                     enabled=lambda _: self.status.pruefung_moeglich),
            Menu.SEPARATOR,
            MenuItem(lambda _: f"Letzte Prüfung: {self.status.letzte}", None, enabled=False),
            MenuItem(lambda _: f"Nächste Prüfung: {self.status.naechste}", None, enabled=False),
            Menu.SEPARATOR,
            MenuItem("Beenden", self.beenden),
        )

    def _oberflaeche_oeffnen(self):
        jetzt = time.monotonic()
        if jetzt - self._letzter_klick >= 0.5:
            self._letzter_klick = jetzt
            webbrowser.open(self.url)


def _statusbilder(symbolpfad):
    from PIL import Image, ImageDraw

    with Image.open(symbolpfad) as datei:
        basis = datei.convert("RGBA").resize((128, 128), Image.Resampling.LANCZOS)
    bilder = {}
    for modus, farbe in {
        "laeuft": "#20814e",
        "prueft gerade": "#207ce4",
        "Treffer!": "#ffca28",
        "Fehler": "#d52231",
        "WhatsApp abgemeldet": "#d52231",
        "Testbetrieb": "#627384",
    }.items():
        bild = basis.copy()
        zeichnung = ImageDraw.Draw(bild)
        zeichnung.ellipse((56, 56, 126, 126), fill=farbe, outline="#15202b", width=6)
        if modus == "Treffer!":
            zeichnung.line([(75, 92), (86, 103), (108, 80)], fill="#15202b", width=9)
        elif modus in {"Fehler", "WhatsApp abgemeldet"}:
            zeichnung.rectangle((87, 72, 95, 94), fill="white")
            zeichnung.ellipse((87, 100, 95, 108), fill="white")
        elif modus == "prueft gerade":
            zeichnung.line([(91, 73), (91, 92), (105, 92)], fill="white", width=7)
        bilder[modus] = bild
    return bilder


def _windows_symbol(tray):
    if sys.platform != "win32":
        raise RuntimeError("Windows-Infobereich nicht vorhanden")

    import ctypes
    from ctypes import wintypes

    from pystray import Menu, MenuItem
    from pystray._win32 import Icon, win32

    bilder = _statusbilder(tray.symbolpfad)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    timer_setzen = user32.SetTimer
    timer_setzen.argtypes = (wintypes.HWND, wintypes.WPARAM, wintypes.UINT, ctypes.c_void_p)
    timer_setzen.restype = wintypes.WPARAM
    wm_timer = 0x0113

    class WindowsSymbol(Icon):
        def __init__(self):
            super().__init__("Preiswaechter", menu=tray.menue(Menu, MenuItem))
            self._fehler = None
            self._menu_handle = None
            self._menue_offen = False
            self._message_handlers[wm_timer] = self._timer

        def run(self):
            # Der Windows-Loop läuft bereits in unserem Tray-Thread. Pystrays
            # zusätzlicher Setup-Thread würde bei einem Fensterfehler weiter warten.
            self._run()
            if self._fehler is not None:
                raise self._fehler
            if not tray.ende.is_set():
                raise RuntimeError("Windows hat den Tray-Loop beendet")

        def _mark_ready(self):
            try:
                if tray.ende.is_set():
                    win32.PostQuitMessage(0)
                    return
                tray.aktualisieren(self, bilder)
                self.visible = True
                if not timer_setzen(self._hwnd, 1, 1000, None):
                    raise ctypes.WinError(ctypes.get_last_error())
                tray.logger.info("Tray-Symbol initialisiert.")
            except Exception as exc:
                self._fehler = exc
                win32.PostQuitMessage(0)

        def _timer(self, wparam, lparam):
            if not tray.ende.is_set():
                try:
                    tray.aktualisieren(self, bilder)
                    return
                except Exception as exc:
                    self._fehler = exc
            if self._menue_offen:
                user32.EndMenu()
            self._stop()

        def _on_notify(self, wparam, lparam):
            if lparam == win32.WM_RBUTTONUP and not self._menue_offen:
                self.update_menu()
                self._menue_offen = True
                try:
                    return super()._on_notify(wparam, lparam)
                finally:
                    self._menue_offen = False
            if not self._menue_offen:
                return super()._on_notify(wparam, lparam)

        def _message(self, code, flags, **daten):
            # Pystray ignoriert den Rückgabewert. Ohne erreichbaren Explorer
            # liefert NIM_ADD False, auch wenn die Tray-Fenster angelegt wurden.
            if code == win32.NIM_ADD and not daten.get("hIcon"):
                raise RuntimeError("Windows konnte die Symboldatei nicht laden")
            meldung = win32.NOTIFYICONDATAW(cbSize=ctypes.sizeof(win32.NOTIFYICONDATAW),
                                           hWnd=self._hwnd, uID=1, uFlags=flags, **daten)
            erfolgreich = win32.Shell_NotifyIcon(code, ctypes.byref(meldung))
            if code == win32.NIM_ADD and not erfolgreich:
                raise RuntimeError("Windows konnte das Symbol im Infobereich nicht registrieren")

    return WindowsSymbol()
