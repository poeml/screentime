# Zeitfarm für macOS 0.1.10

Ein Paket für Neuinstallation und Update auf Intel und Apple Silicon.
Das experimentelle Paket setzt macOS 12 (Monterey) oder neuer voraus.
Die Sperre verwendet eine private macOS-Funktion. Vor dem Einsatz mit einem
Kinderkonto auf dem jeweiligen Mac testen, insbesondere bei OpenCore Legacy Patcher.

## Paket bauen

Auf einem Mac mit Apples Command Line Tools und Internetzugang im ausgecheckten
Repository ausführen. Im separaten Baupaket geht auch ein Doppelklick auf
`Paket-erstellen.command`.

```sh
/bin/sh macos/Paket-erstellen.command
```

Der Bau läuft ohne sudo. Er lädt die über SHA-256 festgelegten Laufzeiten
für beide Architekturen, kompiliert die Hinweis-App für beide Prozessoren
und prüft das fertige Paket durch Entpacken. Eine vorhandene Ausgabedatei
bleibt unangetastet. Der Bau installiert nichts.

Nur `macos/Zeitfarm-0.1.10-universal.pkg` auf die Zielrechner kopieren.
Dort ist kein separates Python erforderlich. Der Installer arbeitet offline.
Die Hinweis-App ist ad hoc signiert. Das Paket selbst ist weder mit einer
Developer ID signiert noch von Apple notarisiert. Nur aus vertrauenswürdiger
Quelle verwenden.

## Neu einrichten

1. Im Elternkonto das Paket öffnen und die Installation mit Administratorrechten bestätigen.
2. Unter „Programme“ das Programm „Zeitfarm“ öffnen. Falls der Finder noch einen alten Verweis zeigt, direkt mit `open /Library/Zeitfarm/Zeitfarm.app` starten.
3. Das lokale Standardkonto des Kindes auswählen und mit dem Elternportal koppeln. Das Paket startet von sich aus keinen Überwachungsdienst.
4. Den Modus wählen. „Nur Abrechnung“ verbraucht echtes Guthaben. „Schutz aktiv“ sperrt zusätzlich, sobald die Nutzung nicht mehr erlaubt ist. „Dienst aus“ behält die Kopplung.
5. Mit einem Testkonto die Abrechnung, die Sperre und das Entsperren nach einer neuen Freigabe prüfen. Ein separates Administratorkonto erreichbar halten.

## Aktualisieren

Kinder zuvor abmelden, den Mac zur Abrechnung online lassen und die Eltern-App schließen.
Dasselbe Paket direkt über 0.1.4 bis 0.1.9 installieren.
Keine Deinstallation und keine neue Kopplung. Danach **den Mac einmal neu starten**.
Bis zum Neustart können alte Prozesse noch laufen und die App kann den Betrieb
als unbestätigt anzeigen. Im Elternkonto den Zustand je Kind kontrollieren.
Bei einer unklaren Anzeige „Mit Adminrechten prüfen“ verwenden.

Das Paket erkennt die ausgelieferten Programmdateien an ihren Prüfsummen.
Es erhält die private Laufzeit, die Startdateien, Kopplungen, Zertifikate,
Schlüssel und die Abrechnung unter `/var/db/zeitfarm`. Unter 0.1.4 und 0.1.5 entsteht
zusätzlich die lokale Statusanzeige für Administratoren. Bei einem Fehler
während des Austauschs versucht der Installer, die bisherigen Dateien wiederherzustellen.
Eine erneute Installation desselben 0.1.10-Pakets prüft den Bestand und repariert
einen fehlenden oder unlesbaren Zeitfarm-Verweis unter „Programme“.

Bei abweichenden Programmdateien, fremden Verweisen oder verwaisten Daten
bricht die Installation ab. In diesem Fall das Installationsprotokoll prüfen
und die vorhandenen Ordner erhalten. Keine Kopplung auf Verdacht löschen.
Für die Wiederherstellung nach einer verlorenen Freigabeantwort wird ein
Server mit Unterstützung für `HELLO_ABANDON` empfohlen.

## Mitteilungen im Kinderkonto

In der Menüleiste „Testmitteilung“ aufrufen. macOS muss „Zeitfarm Hinweise“
Mitteilungen erlauben. Für den Sperrbildschirm auch die Anzeige bei gesperrtem
Bildschirm und bei Bedarf Vorschauen aktivieren. Fokus-Einstellungen können
die Anzeige unterdrücken. Es handelt sich um einzelne Systemmitteilungen.
Eine permanente Restzeitanzeige auf dem Sperrbildschirm gibt es nicht.

## Diagnose und Entwicklung

Die folgenden Befehle im Administratorkonto zeigen die verfügbaren Befehle
und prüfen die vorhandene Installation ohne Löschung.

```sh
/Library/Zeitfarm/zf.py --help
sudo /bin/sh /Library/Zeitfarm/uninstall.sh --check
```

Für eine vollständige Entfernung alle Kinder abmelden und die Endabrechnung
abwarten. Die Option `--purge` am Deinstallationsskript löscht **alle lokalen
Kopplungen und Schlüssel**. Geräte im Elternportal separat widerrufen.

`macos/tests/run.sh` testet die zusammengestellten Python-Module und den
Installationsablauf in temporären Ordnern mit Python ab 3.11. Die Tests
simulieren die App-Signatur. Sie ersetzen keinen Test am Bildschirm.
`stage.sh` übernimmt die gemeinsamen Module direkt aus `src/screentime`.
Für eine neue Version die Liste erkannter Fingerabdrücke in
`installer/scripts/install.py` um den letzten veröffentlichten Stand ergänzen.

## Benutzerwechsel unter Sequoia prüfen

Das Kinderkonto muss für den Test angemeldet bleiben. Vor dem Update dagegen
alle Kinder abmelden und den Mac anschließend neu starten.

1. Guthaben und Uhrzeit festhalten. Vom Kind ins Elternkonto wechseln.
   Nach der Abrechnung darf im Hintergrund keine weitere Zeit ablaufen.
2. 30 Minuten im Elternkonto arbeiten, ohne den Mac schlafen zu legen.
   Auszeit einschalten und zurückwechseln. Sperrgrund und Uhrzeit prüfen.
3. Im Elternkonto die Auszeit deaktivieren und zurückwechseln. Erst die
   bestätigte Freigabe darf eine neue abrechenbare Sitzung starten.
4. Bei einem zweiten Durchlauf im Elternkonto WLAN ausschalten und ins
   Kinderkonto wechseln. Die Sperre muss auch ohne Netz greifen. Nach dem
   Wiederverbinden erneut anmelden und den Verlauf vergleichen.
5. Mitteilungen einschließlich Vorschau auf dem Sperrbildschirm im Kinderkonto
   prüfen. macOS bestimmt die Sichtbarkeit. Der Dienst wartet nicht auf die
   Zustellung einer Mitteilung, bevor er den Bildschirm sperrt.
