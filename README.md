# Preiswächter

Der Preiswächter prüft mehrere Produkte auf Preis und Lieferbarkeit. Die Oberfläche läuft lokal unter [http://127.0.0.1:8765/](http://127.0.0.1:8765/).

## Einrichtung nach dem Klonen

Python 3.14 sowie Node.js 24 mit npm installieren und im Projektordner eine Windows-Eingabeaufforderung öffnen.

1. Die Python-Umgebung anlegen und die Abhängigkeiten installieren.

   ```bat
   py -3.14 -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

2. Die Node.js-Abhängigkeiten im Ordner `whatsapp` installieren.

   ```bat
   cd whatsapp
   npm install
   cd ..
   ```

3. `copy config.example.json config.json` ausführen. In `config.json` den Platzhalter in `whatsapp_empfaenger` vor dem ersten Start durch die eigene Nummer im internationalen Format ersetzen. Preisgrenze, Prüfintervall und Quellen bei Bedarf anpassen.
4. `koppeln.bat` ausführen und in WhatsApp unter **Verknüpfte Geräte** den QR-Code scannen.
5. Den Bot mit `start.bat` starten.

Die lokale `config.json`, die WhatsApp-Kopplung in `whatsapp/auth/`, die Datenbank und die Logs liegen bewusst außerhalb des Repositorys. Der Bot bestellt nie selbst.

## Start und Wechsel von der alten Version

1. Falls der bisherige PortaSplit-Wächter läuft, `stopp.bat` ausführen und warten, bis der Prozess beendet ist. `status.bat` zeigt den Prozessstatus und die letzten Logzeilen.
2. `oberflaeche.bat` öffnen. Sie startet bei Bedarf den Dienst im Hintergrund und öffnet das Dashboard im Standardbrowser.
3. Im Dashboard **Midea PortaSplit Cool** öffnen. Unter **Einstellungen** lassen sich Prüfintervall und Standardempfänger kontrollieren.

Die Windows-Aufgabe für den PortaSplit-Wächter (`PortaSplit-Waechter`) kann bei ihrem bestehenden Aufruf von `start_unsichtbar.vbs` bleiben. `start.bat` startet denselben Dienst in der Konsole. Dort kann er mit `Strg+C` beendet werden. Die Startsperre gilt für beide Varianten und auch für den bisherigen Wächter.

In einer Windows-Desktopsitzung erscheint das Symbol des Preiswächters im Infobereich, gegebenenfalls unter den ausgeblendeten Symbolen. Grün steht für den laufenden Dienst, Blau für eine laufende Prüfung, Gelb für Treffer und Rot für einen Hintergrundfehler oder eine erkannte WhatsApp-Abmeldung. Der Tooltip zeigt die lokalen Prüfuhrzeiten und zählt aktive Produkte mit einem lieferbaren Angebot im Preislimit laut letzter Prüfung.

Ein Linksklick öffnet das Dashboard. Das Rechtsklick-Menü zeigt die Prüfzeiten und bietet **Oberfläche öffnen**, **Jetzt prüfen** und **Beenden**. Wenn Windows das Symbol nicht anzeigen kann, läuft der Dienst weiter und schreibt einen Hinweis ins Log.

`start.bat` richtet bei Bedarf die `.venv` mit Python 3.14 und den Paketen in `requirements.txt` ein. Für den lokalen WhatsApp-Helfer sind Node.js 24 und npm erforderlich. Die Python-Abhängigkeiten lassen sich auch direkt installieren.

```bat
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Produkte und Quellen verwalten

1. Im Dashboard **Produkt anlegen** wählen, Name und Preisgrenze eintragen. Eine EAN hilft bei der Identifikation. Falls der Titel auf Händlerseiten vom Produktnamen abweicht, passende Suchbegriffe eintragen.
2. Im Produkteditor **Quelle hinzufügen** wählen. Produkt-URL, Land und Versand nach Deutschland angeben. Bei bekannter Versandfreigrenze den Mindestbetrag ergänzen.
3. **Testen** ruft die Seite ab und zeigt die erkannten Angebote oder den Abruffehler. **Speichern** übernimmt Produkt und Quellen. **Jetzt prüfen** stößt eine Prüfrunde für alle aktiven Produkte an.

Im Produktdetail stehen Quellenergebnisse, Treffer und Preisverlauf. Produkte lassen sich pausieren und reaktivieren. Löschen entfernt auch den Preisverlauf und die Treffer des betreffenden Produkts.

Für Treffer zählt der Gesamtpreis inklusive Versand nach Deutschland. Sind die Versandkosten unbekannt und der Versand nach Deutschland bestätigt, zählt der Artikelpreis mit dem Hinweis **zzgl. Versand**. Bei bestätigter Lieferbarkeit und fehlendem Preis kann der Wächter einmal zur manuellen Preisprüfung hinweisen. Der Wächter meldet Preisrückgänge und bestätigte Wiederverfügbarkeit erneut.

## WhatsApp

In **Einstellungen** den Modus und die Standardempfänger speichern. Telefonnummern brauchen eine internationale Vorwahl und werden anschließend maskiert angezeigt. Eine eigene Empfängerliste am Produkt ersetzt die Standardliste für dieses Produkt.

Für den Modus **Lokal** bei Bedarf `koppeln.bat` öffnen und in WhatsApp unter **Verknüpfte Geräte** den QR-Code scannen. Eine vorhandene Kopplung wird weiterverwendet. **Kopplung prüfen** ruft den WhatsApp-Helfer mit `--pruefen` auf. **Testnachricht senden** sendet an den ersten Standardempfänger. Der CallMeBot-Modus verwendet einen aus der Vorgängerversion importierten API-Schlüssel, falls vorhanden.

Der Abstand zwischen WhatsApp-Versandversuchen beträgt mindestens zwei Minuten, auch nach einem Neustart. Ausstehende Empfänger werden einzeln weiterverarbeitet. Bestätigte Zustellungen werden gespeichert. Windows-Toast, Angebotslink im Browser und gegebenenfalls das migrierte Telegram-Konto bleiben für Treffer verfügbar.

## Daten und Prüfbetrieb

HTTP-Server und Prüfschleife laufen im selben Prozess. Der Server lauscht auf `127.0.0.1:8765` und prüft bei Änderungen den Ursprung sowie ein CSRF-Token. Die Oberfläche lädt ihre Dateien lokal. Händlerseiten werden über einen generischen JSON-LD-, Microdata- und Meta-Adapter oder über Spezialadapter etwa für Geizhals, idealo und Amazon ausgewertet. Es laufen höchstens vier Abrufe gleichzeitig. Zwischen Abrufen je Domain liegt mindestens eine Sekunde. Nach drei aufeinanderfolgenden Blockaden wartet der Wächter für diese Domain eine Stunde.

SQLite speichert Produkte, Einstellungen, Prüfergebnisse, Treffer und Meldezustand in `preiswaechter.sqlite3`. Transaktionen schützen zusammengehörige Änderungen, auch wenn zur selben Zeit die Oberfläche und die Prüfschleife auf die Daten zugreifen.

Beim ersten Start importiert der Dienst `config.json` und `state.json` in einer Transaktion. Die vorhandene Konfiguration ergibt **Midea PortaSplit Cool** mit 25 Quellen, 1.000 € Preisgrenze und 30 Minuten Prüfintervall. Bereits gemeldete Angebote werden mit ihren Melde- und Preisschlüsseln übernommen. Beide JSON-Dateien bleiben als Sicherung erhalten und werden zusätzlich bytegenau in der Datenbank archiviert. Nach dem Import verwaltet die Oberfläche die laufende Konfiguration.

Die Unit-Tests verwenden temporäre Daten und gemockte Händler- und WhatsApp-Aufrufe.

```bat
.venv\Scripts\python.exe -m unittest
```
