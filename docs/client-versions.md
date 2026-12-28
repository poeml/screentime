# Gemeinsame Client-Releases

Der laufende Test von macOS 0.1.9 behält seine Versionsnummer. Die zweite
Bauausgabe ändert nur den Pakettransport und die Prüfungen.

Für die erste gemeinsame Freigabe ist 0.8.0 vorgeschlagen. Vorher den
Windows-Bau auf denselben Quellstand umstellen und die Anpassungen in
windows/build.py prüfen. Die Protokollversion in wire.py bezeichnet das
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
