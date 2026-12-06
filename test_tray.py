import logging
import sys
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch

from tray import Tray, _windows_symbol, tray_status


class Menuepunkt:
    def __init__(self, text, aktion, **optionen):
        self.text = text
        self.aktion = aktion
        self.optionen = optionen


class Menue(tuple):
    SEPARATOR = object()

    def __new__(cls, *punkte):
        return super().__new__(cls, punkte)


class TrayTests(TestCase):
    def setUp(self):
        self.dienst = Mock()
        self.bot = {"prueft": False, "angefordert": False, "pausiert": False, "fehler": None,
                    "letzte_pruefung": datetime(2026, 12, 4, 14, 5).astimezone().isoformat(),
                    "naechste_pruefung": datetime(2026, 12, 4, 14, 35).astimezone().isoformat()}
        self.dienst.status.return_value = self.bot
        self.dienst.speicher.produkte.return_value = []
        self.dienst.whatsapp_tray_abgemeldet.return_value = False
        self.beenden = Mock()
        self.logger = logging.getLogger("test.tray")
        self.tray = Tray(self.dienst, "http://127.0.0.1:18765/", Path("preiswaechter.ico"),
                         self.beenden, self.logger)

    def test_normalbetrieb_und_uhrzeiten(self):
        normal = tray_status(self.bot, [], False)
        self.assertEqual(normal.tooltip, "Preiswächter - läuft | letzte Prüfung 14:05 | nächste 14:35 | 0 Treffer")
        self.assertTrue(normal.pruefung_moeglich)
        start = tray_status(self.bot | {"letzte_pruefung": None, "naechste_pruefung": None}, [], False)
        self.assertEqual((start.letzte, start.naechste), ("--:--", "--:--"))

    def test_aktive_preistreffer_und_statusprioritaet(self):
        produkt = {"aktiv": True, "preis_max": "15.00", "bester_preis": 15.0}
        produkte = [produkt, produkt | {"aktiv": False}, produkt | {"bester_preis": None},
                    produkt | {"bester_preis": 15.01}]
        for werte, abgemeldet, modus, moeglich in (
            ({}, False, "Treffer!", True),
            ({"fehler": "Fehler"}, False, "Fehler", True),
            ({}, True, "WhatsApp abgemeldet", True),
            ({"prueft": True}, True, "prueft gerade", False),
            ({"pausiert": True}, False, "Testbetrieb", False),
            ({"angefordert": True}, False, "Treffer!", False),
        ):
            with self.subTest(modus=modus, werte=werte):
                status = tray_status(self.bot | werte, produkte, abgemeldet)
                self.assertEqual((status.modus, status.treffer, status.pruefung_moeglich), (modus, 1, moeglich))
                tooltip = replace(status, treffer=sys.maxsize).tooltip
                self.assertLessEqual(len(tooltip.encode("utf-16-le")) // 2, 127)

    @skipUnless(sys.platform == "win32", "Windows-Symbol benötigt Win32")
    def test_windows_uebergibt_unicode_tooltip(self):
        from pystray._win32 import Icon, win32

        aufrufe = []

        def pruefen(code, meldung):
            daten = meldung._obj
            self.assertTrue(daten.uFlags & win32.NIF_TIP)
            self.assertEqual(daten.szTip, self.tray.status.tooltip)
            aufrufe.append(code)
            return True

        with (patch.object(Icon, "_register_class"),
              patch.object(Icon, "_assert_icon_handle"),
              patch.object(win32, "Shell_NotifyIcon", side_effect=pruefen)):
            symbol = _windows_symbol(self.tray)
            bilder = {"laeuft": object(), "prueft gerade": object()}
            self.tray.aktualisieren(symbol, bilder)
            with patch.object(symbol, "_icon_handle", 1):
                symbol._show()
            self.assertIn("läuft", symbol.title)
            self.bot["prueft"] = True
            self.tray.aktualisieren(symbol, bilder)
            symbol._update_title()
            self.assertIn("prüft gerade", symbol.title)
        self.assertEqual(aufrufe, [win32.NIM_ADD, win32.NIM_MODIFY])

    def test_menue_oeffnet_browser_fordert_pruefung_an_und_beendet(self):
        symbol = Mock()
        bilder = {"laeuft": object(), "prueft gerade": object()}
        self.tray.aktualisieren(symbol, bilder)
        self.assertIs(symbol.icon, bilder["laeuft"])
        oeffnen, pruefen, _, letzte, naechste, _, beenden = self.tray.menue(Menue, Menuepunkt)
        self.assertEqual(oeffnen.text, "Oberfläche öffnen")
        self.assertEqual(pruefen.text, "Jetzt prüfen")
        self.assertTrue(oeffnen.optionen["default"])
        with (patch("tray.webbrowser.open") as browser,
              patch("tray.time.monotonic", side_effect=[10, 10.1])):
            oeffnen.aktion()
            oeffnen.aktion()
        browser.assert_called_once_with("http://127.0.0.1:18765/")
        pruefen.aktion()
        self.dienst.request_check.assert_called_once_with()
        beenden.aktion()
        self.beenden.assert_called_once_with()
        self.assertEqual(letzte.text(letzte), "Letzte Prüfung: 14:05")
        self.assertEqual(naechste.text(naechste), "Nächste Prüfung: 14:35")
        self.assertFalse(letzte.optionen["enabled"])
        self.assertFalse(naechste.optionen["enabled"])
        self.assertTrue(pruefen.optionen["enabled"](pruefen))

        self.bot["prueft"] = True
        self.tray.aktualisieren(symbol, bilder)
        self.assertIs(symbol.icon, bilder["prueft gerade"])
        self.assertIn("prüft gerade", symbol.title)
        self.assertFalse(pruefen.optionen["enabled"](pruefen))

    def test_fallback_loggt_einmal_und_beendet_dienst_nicht(self):
        for fehler in (ModuleNotFoundError("pystray"), RuntimeError("Kein Infobereich")):
            with self.subTest(fehler=fehler):
                tray = Tray(self.dienst, "http://127.0.0.1:18765/", Path("preiswaechter.ico"),
                            self.beenden, self.logger)
                with patch("tray._windows_symbol", side_effect=fehler), self.assertLogs(self.logger, "WARNING") as log:
                    tray.start()
                    tray._thread.join(2)
                    self.assertFalse(tray._thread.is_alive())
                    tray.stop()
                self.assertEqual(len(log.output), 1)
                self.assertIn("Tray-Symbol nicht verfügbar", log.output[0])
                self.beenden.assert_not_called()
                self.dienst.stop.assert_not_called()
