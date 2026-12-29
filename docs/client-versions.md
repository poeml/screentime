# Gemeinsame Client-Releases

Der Debian-Stand 0.8.1-1 enthält die gemeinsame Zeitabrechnung pro Kind.
Der Server migriert beim Start auf Schema 14. Vorher das Zeitkonto sichern
und laufende Freigaben möglichst beenden. Zuerst Server und Webanwendung
aktualisieren. Bestehende Clients mit Protokoll v1 bleiben kompatibel.
Der macOS-Quellstand trägt ebenfalls 0.8.1. Die letzte gemeinsame
Testversion einschließlich des separaten Windows-Quellbaums war 0.8.0.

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
