# Preiswächter

Der Preiswächter ist ein lokaler Preis- und Verfügbarkeitswächter für beliebige Produkte, der viele Händler prüft, passende Angebote per WhatsApp meldet und nie selbst bestellt.

![Preisübersicht mit Demoprodukten im hellen Farbschema](docs/bilder/uebersicht-hell.png)

## So sieht es aus

**Übersicht im dunklen Farbschema**

![Preisübersicht mit Demoprodukten im dunklen Farbschema](docs/bilder/uebersicht-dunkel.png)

**Produktdetail mit Quellen und Preisverlauf**

![Produktdetail mit Quellentabelle, Preisen und Preisverlauf](docs/bilder/produktdetail.png)

**Einstellungen für Prüfintervall und WhatsApp**

![Einstellungen für automatische Prüfung und WhatsApp](docs/bilder/einstellungen.png)

<details>
<summary>Handy-Ansicht</summary>

![Preisübersicht in der Handy-Ansicht](docs/bilder/uebersicht-handy.png)

</details>

## Wie es entstanden ist

Meine Freundin wollte unbedingt eine Midea PortaSplit – und die war überall ständig ausverkauft oder nur zu überhöhten Preisen zu bekommen. Statt jeden Tag zwanzig Shops von Hand abzuklappern, sollte ein kleines Programm das übernehmen und sich per WhatsApp melden, sobald das Gerät zu einem normalen Preis wirklich lieferbar ist.

Aus dem „Klima-Bot“ ist Schritt für Schritt ein allgemeiner Preiswächter geworden: mehrere Produkte, eigene Preisgrenzen, beliebige Händler, eine Weboberfläche und ein Symbol in der Taskleiste. Geplant und geprüft wurde das Projekt mit Claude, den Code hat Codex geschrieben.

## Was er kann

- Mehrere Produkte gleichzeitig überwachen, jeweils mit eigener Preisgrenze.
- Händler und Preisvergleiche in Deutschland und der EU prüfen.
- Angebote im Preislimit melden, wenn sie lieferbar sind und nach Deutschland versendet werden. Vorbestellungen, B-Ware und Nettopreise lösen keinen Alarm aus.
- Ein unverändertes Angebot nur einmal melden. Ein Preisrückgang oder bestätigte Wiederverfügbarkeit kann eine neue Meldung auslösen.
- WhatsApp-Nachrichten lokal über die eigene Nummer und ohne zusätzlichen Nachrichtendienst verschicken.
- Quellen und Preisverläufe in einer Weboberfläche mit hellem und dunklem Farbschema anzeigen.
- Ohne Konsolenfenster mit einem Symbol im Windows-Infobereich laufen. Konfiguration, Datenbank und Protokolle bleiben auf dem eigenen Rechner.

## Was er nicht tut

- Er gibt keine Bestellungen auf.
- Er umgeht keinen Bot-Schutz. Die Übersicht kennzeichnet blockierte Quellen. Bei wiederholten Blockaden prüft der Wächter die betroffene Domain seltener.

## Voraussetzungen

- Windows.
- Python 3.14. Die mitgelieferten Startskripte sind auf diese Version eingestellt und `start.bat` prüft sie. [Python unter Windows](https://docs.python.org/3.14/using/windows.html)
- Node.js mit npm für WhatsApp. Die festgeschriebenen Abhängigkeiten verlangen mindestens Node.js 20.9 in der 20er-Reihe oder Node.js ab 22. Für die Einrichtung eignet sich Node.js 24 LTS. [Node.js-Versionen](https://nodejs.org/en/about/previous-releases) · [Anforderungen von sharp](https://sharp.pixelplumbing.com/install/#prerequisites)
- Ein WhatsApp-Konto für Benachrichtigungen.

## Einrichtung

1. Das Repository klonen oder als ZIP herunterladen und entpacken. Im Projektordner eine Windows-Eingabeaufforderung öffnen.
2. Die Python-Umgebung anlegen und die Python-Abhängigkeiten installieren.

   ```bat
   py -3.14 -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements.txt
   ```

3. Für WhatsApp die Node.js-Abhängigkeiten installieren und `koppeln.bat` ausführen. Auf dem Handy in WhatsApp unter **Verknüpfte Geräte** den angezeigten QR-Code scannen.

   ```bat
   cd whatsapp
   npm ci
   cd ..
   koppeln.bat
   ```

4. `oberflaeche.bat` öffnen. Für WhatsApp unter **Einstellungen** den Modus **Lokal** wählen, die Standardempfänger eintragen und speichern.
5. Unter **Produkte** auf **Produkt anlegen** klicken. Produktname, Preisgrenze und mindestens eine Händler- oder Preisvergleichsquelle eintragen, dann speichern und **Jetzt prüfen** wählen.

Ohne `config.json` und ohne vorhandene Datenbank startet der Preiswächter mit einer leeren Produktliste. Wer vor dem ersten Start ein Produkt per JSON einrichten möchte, kann die Beispieldatei als `config.json` kopieren und Produktdaten und URLs durch eigene Angaben ersetzen. Ein Produktimport braucht einen Namen und eine Preisgrenze. Der Platzhalter unter `whatsapp_empfaenger` lässt die Empfängerliste leer. Eine vollständige Konfiguration mit echten Händlerquellen zeigt das Praxisbeispiel. [Neutrale Beispieldatei](config.example.json) · [Praxisbeispiel zur Midea PortaSplit](beispiele/midea-portasplit.json)

## Start

`oberflaeche.bat` startet den Dienst bei Bedarf im Hintergrund und öffnet die [lokale Weboberfläche](http://127.0.0.1:8765/). Mit `start.bat` läuft der Dienst in der Konsole und lässt sich mit `Strg+C` beenden. `status.bat` zeigt den Prozessstatus und die letzten Logzeilen, `stopp.bat` beendet den Dienst.

Im Windows-Infobereich öffnet ein Linksklick auf das Symbol die Weboberfläche. Das Rechtsklick-Menü zeigt die Prüfzeiten und bietet **Oberfläche öffnen**, **Jetzt prüfen** und **Beenden**. Grün steht für den laufenden Dienst, Blau für eine laufende Prüfung, Gelb für Treffer und Rot für einen Hintergrundfehler oder eine erkannte WhatsApp-Abmeldung.

## Produkte und Quellen verwalten

1. **Produkt anlegen** wählen, Name und Preisgrenze eintragen. Eine EAN und Suchbegriffe helfen, das Produkt auf Händlerseiten mit abweichenden Titeln zu erkennen.
2. Mit **Quelle hinzufügen** eine Produkt-URL, den Ländercode und den Versand nach Deutschland angeben. Falls der Händler ab einem bestimmten Betrag kostenlos nach Deutschland liefert, die Versandfreigrenze eintragen.
3. **Quelle testen** zeigt erkannte Angebote oder einen Abruffehler. Das Produkt speichern und mit **Jetzt prüfen** eine Prüfrunde für alle aktiven Produkte anstoßen.

Die Produktdetails zeigen die Ergebnisse je Quelle, Treffer und den Preisverlauf. Bei einem neuen Treffer zeigt Windows eine Benachrichtigung an und der Standardbrowser öffnet das Angebot. Produkte lassen sich pausieren und reaktivieren. Beim Löschen eines Produkts entfallen auch dessen Preisverlauf und Treffer.

Für den Preisvergleich zählt der Gesamtpreis einschließlich Versand nach Deutschland. Bei bestätigtem Versand und unbekannten Versandkosten zählt der Artikelpreis mit dem Hinweis **zzgl. Versand**. Bei bestätigter Lieferbarkeit ohne Preisangabe kann der Wächter einmal zur manuellen Preisprüfung auffordern.

## WhatsApp

Die Standardempfänger gelten für alle Produkte ohne eigene Empfängerliste. Empfängernummern brauchen eine internationale Vorwahl und werden nach dem Speichern maskiert angezeigt. Der Modus **Aus** deaktiviert WhatsApp-Meldungen. Der Modus **CallMeBot** setzt einen zuvor importierten API-Schlüssel voraus.

Unter **Einstellungen** prüft **Kopplung prüfen** die Verbindung. Bei Bedarf lässt sich das Konto mit `koppeln.bat` erneut verknüpfen. **Testnachricht senden** sendet an den ersten gespeicherten Standardempfänger. Zwischen WhatsApp-Versandversuchen liegen mindestens zwei Minuten, auch nach einem Neustart.

## Daten und Prüfbetrieb

Der HTTP-Server lauscht auf `127.0.0.1:8765`. Der Dienst speichert Produkte, Einstellungen, Prüfergebnisse, Treffer und Meldezustand in `preiswaechter.sqlite3`. Beim ersten Start übernimmt er eine vorhandene `config.json` und gegebenenfalls den bisherigen Meldezustand aus `state.json`. Danach verwaltet die Oberfläche die laufende Konfiguration. Die Datenbank, die Konfigurationsdateien, die WhatsApp-Kopplung in `whatsapp/auth/` und die Logs bleiben lokal.

Der Preiswächter liest strukturierte Angebotsdaten von Händlerseiten und nutzt eigene Adapter für einige Plattformen, etwa Geizhals, idealo und Amazon. Er ruft bis zu vier Quellen gleichzeitig ab und hält je Domain mindestens eine Sekunde Abstand zwischen den Abrufen. Nach drei aufeinanderfolgenden Blockaden pausiert er die Domain für eine Stunde.

Die Tests verwenden temporäre Daten und simulierte Händler- und WhatsApp-Aufrufe. Sie lassen sich aus dem Projektordner starten.

```bat
.venv\Scripts\python.exe -m unittest
cd whatsapp
node --test
```

## Lizenz

[MIT](LICENSE)
