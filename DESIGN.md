# Zeitfarm – Architektur und Betrieb

Ein Kind hat ein gemeinsames Zeitkonto für alle gekoppelten Rechner. Jedes
Linux-Konto benötigt eine eigene Kopplung. Eltern verwalten die Zeit und die
Nutzungserlaubnis getrennt. Eine Gutschrift hebt eine Pause nicht auf.

## Weg einer Buchung

1. Der Browser sendet das Formular über HTTPS an Django. Django prüft die
   Sitzung, den CSRF-Schutz, die Familienzugehörigkeit und gegebenenfalls den
   App-Schutz. PostgreSQL verwaltet Identitäten, Rollen und Kopplungen.
2. Django sendet den Auftrag mit einer Vorgangs-ID über eine eigene
   MQTT-Verbindung mit Client-Zertifikat an den Zeitserver.
3. Der Zeitserver führt das verbindliche Konto in SQLite. Er speichert die
   Buchung und das Ergebnis atomar. Bei einer Wiederholung mit gleicher ID
   und gleichen Parametern erhält der Absender das gespeicherte Ergebnis.
4. Eine ausstehende Änderung kann die Rückgabe vorhandener Freigaben
   erfordern. Bis zur Rückgabe oder zum Ablauf können offline befindliche
   Rechner die bereits zugesagte Zeit nutzen. Bei fehlender Bestätigung
   zuerst den Verlauf prüfen.

## Weg einer Nutzungsfreigabe

Der Client beobachtet grafische Sitzungen über logind und fordert beim
Zeitserver eine befristete Freigabe an. Das Broker-ACL begrenzt den Zugriff
auf das zugeordnete Kind und Gerät. Der Server prüft Berechtigung, Pause,
ausstehende Änderungen, Auszeit und verfügbares Guthaben. Eine Freigabe
kann während der Nutzung verlängert werden. Bei Verbindungsverlust gilt
die lokale Frist weiter. Im Sperrmodus fordert der Client danach die
Bildschirmsperre an. Der Testmodus rechnet ebenfalls ab, sperrt aber nicht.

Der Client speichert den abschließenden Verbrauch vor dem Versand und
wiederholt die Meldung bis zur Bestätigung. Bei fehlendem Abschluss kann
der Server die Reservierung zunächst vollständig belasten und später
korrigieren. Pro Kind zählt jede Sekunde nur einmal. Pro Gerät und Kind
ist eine Freigabe möglich. Die Geräte behalten unabhängige Fristen.
Nutzt ein Kind den Laptop von 15:00 bis 15:10 und den Desktop von 15:05
bis 15:15, kostet das 15 Minuten. Der Verlauf zeigt für jedes Gerät
10 Minuten. Die Summe der Gerätezeiten kann den Verbrauch übersteigen.

Der Server reserviert die Vereinigungsmenge der Zeitfenster. Eine bloße
Gutschrift nach Sitzungsende würde den zweiten Rechner bei knappem Guthaben
zu früh sperren. Ein gemeinsames Freigabeobjekt würde die getrennte
Rückgabe und den Offlinebetrieb erschweren. Details zu verspäteten
Abschlüssen und zur zeitlichen Auflösung stehen im [Kontomodell](docs/ledger.md).

## Tagesregeln

Die optionale Auffüllung hebt das Guthaben einmal pro lokalem Kalendertag
auf einen Mindestwert an. Ein höherer Stand bleibt erhalten. Die tägliche
Auszeit begrenzt auch kostenlose Freigaben bei unbegrenzter Nutzung.
Ihr Beginn zählt zur Sperrzeit, ihr Ende zur erlaubten Zeit. Die Freigabe
nach einer Sperre setzt weiterhin die normale Anmeldung bzw. Entsperrung voraus.

## Weiterführende Dokumentation

- [Benutzung](docs/user-guide.de.md) und [Installation](docs/setup.md)
- [Betriebsrollen](docs/deployment.md) und [Elternzugang](docs/parent-security.md)
- [Zeitkonto und Datenhaltung](docs/ledger.md) und [Nachrichtenprotokolle](docs/wire.md)
- [Linux-Client](docs/client-runtime.md) und [GNOME-Anzeige](docs/gnome-lock-display.md)
