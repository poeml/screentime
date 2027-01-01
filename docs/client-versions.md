# Gemeinsame Client-Releases

Der Teststand 0.8.2 enthält geplante Pausen. Vor dem Update des Servers die
Datenbank sichern und laufende Sitzungen beenden. Schema 15 ist mit älteren
Serverversionen inkompatibel. Zuerst Server, dann Webportal samt statischen
Dateien und Desktop-Clients aktualisieren. Ältere Clients kennen den Countdown
nicht. Sie erhalten zur Fälligkeit den bisherigen Pausenbefehl. Ohne Verbindung
kann ein Gerät die Ankündigung oder ihre Aufhebung verpassen.

Der Client ergänzt bestehende MQTT-Anfragen um seine geladene Version.
Der Server merkt sich je gekoppeltem Gerät die zuletzt gemeldete Version
und den Empfangstag in Europe/Berlin. Ein älterer Client ohne Versionsfeld
erscheint als unbekannt. Die Anzeige ist keine Online-Erkennung. Es gibt
keine zusätzlichen Kontaktmeldungen. Beim Entfernen der letzten Kopplung
oder bei der Bereinigung nach 30 Kalendertagen entfällt der Eintrag.
Die Versionsangabe ist eine Selbstauskunft und hat keinen Einfluss auf
Freigaben oder die Abrechnung.

Die Protokollversion in wire.py bezeichnet das
Nachrichtenformat. Sie ändert sich nur bei einem inkompatiblen Wechsel.

    python3 tools/check-client-versions.py --windows /Pfad/zum/Windows-Quellbaum
    python3 tools/check-client-versions.py --windows /Pfad/zum/Windows-Quellbaum --release 0.8.0

Der zweite Aufruf muss für die gemeinsame Freigabe erfolgreich sein. Er
vergleicht Versionsangaben und die gemeinsamen Quelldateien vor dem Bau.
Er prüft weder installierte Programme noch die plattformspezifischen
Anpassungen beim Windows-Bau. Für jede Plattform zusätzlich Anmeldung,
Auszeit, erneute Freigabe, Nutzerwechsel, Verbindungsabbruch und Abrechnung
mit derselben Serverversion testen. Paketrevisionen dürfen unabhängig steigen,
solange der ausgelieferte Client unverändert bleibt.
