# Zeitfarm – vom ersten Login bis zum Familienalltag

Zeitfarm wird derzeit im Familienalltag erprobt.
Der erste Familienadministrator benötigt einen bereitgestellten Zugang. Weitere
Eltern können per Einladung ein eigenes Konto erstellen. Für die
Serverinstallation siehe [Einrichtung](setup.md). Eine öffentliche
Selbstregistrierung gibt es nicht.

## 1. Was du brauchst

- Ein Eltern-Smartphone oder einen Browser, Internetzugang und deine Zugangsdaten.
- Einen Rechner des Kindes mit Debian 13 und GNOME 48; ein eigenes normales
  Linux-Benutzerkonto pro Kind, ohne Administratorrechte.
- Zugang zu einem separaten Administratorkonto auf dem Rechner. Gib dem Kind
  dessen Passwort nicht. Bei Fernverwaltung muss der SSH-Zugang unabhängig
  vom verwalteten Kinderkonto bleiben.

Zeitfarm ist ein Zeitguthaben, kein tägliches Limit. Ein Kind hat ein
gemeinsames Guthaben für alle gekoppelten Rechner. Es startet bei null und
verfällt nicht um Mitternacht. Tägliches Auffüllen ist optional.

## 2. Zum ersten Mal anmelden

Die Kurzanleitung ist auch ohne Anmeldung im Portal unter **Hilfe** erreichbar
([zeitfarm.de/app/help/](https://zeitfarm.de/app/help/)).

1. Öffne [zeitfarm.de/app/](https://zeitfarm.de/app/) mit deinem Elternzugang.
   Bei einem selbst betriebenen Server verwende dessen HTTPS-Portal.
2. Melde dich mit Benutzername und Passwort an. Wähle gegebenenfalls die
   Sprache; sie kann auch unter Einstellungen geändert werden.
3. Öffne im Menü **Meine Familie**. Lege deine Familie an, wenn noch keine
   vorhanden ist. Lege ein Kind mit einem Namen oder Spitznamen an.
   Alternativ kannst du es beim Koppeln direkt anlegen.
4. Überprüfe, dass das Zeitkonto eingerichtet ist. Falls seine Einrichtung
   nicht bestätigt wurde, wiederhole sie über die Familienverwaltung.
   Der vorhandene Kontostand wird dadurch nicht zurückgesetzt.

### Weitere Eltern oder Betreuungspersonen einladen

Öffne **Meine Familie → Weitere Person einladen**. Bestätige dein Passwort
und teile den einmalig gültigen Link vertraulich, z. B. per Signal. Der Link
verfällt nach 24 Stunden und kann in der Familienverwaltung widerrufen werden.
Der Empfänger öffnet den Link, prüft die Einladung und legt ein eigenes Konto
an oder meldet sich mit seinem vorhandenen Konto an. Er sieht dieselben
Kinder, Zeitkonten und Rechner. Es ist keine neue Rechnerkopplung nötig.

Alle Mitglieder können die Familie im Alltag verwalten. Nur
Familienadministratoren können weitere Personen einladen und andere
Mitgliedschaften entfernen. Diese Berechtigung kann bei der Einladung
ausdrücklich mitgegeben werden. Bestehende Elternmitgliedschaften behalten
sie beim Upgrade. Ein entferntes Mitglied verliert den Familienzugriff,
nicht sein eigenes Konto. Der letzte aktive Familienadministrator darf
nicht entfernt werden. Passkeys bleiben persönlich.

Teile keine Zugangsdaten mit anderen Personen. Ein Einladungslink ist ein
Zugangsschlüssel; jede Person, die ihn erhält, kann ihn verwenden.

## 3. Zeitfarm als App auf dem Smartphone

### iPhone/iPad

1. Öffne die Portal-Startseite in Safari.
2. Tippe auf Teilen (je nach Safari-Layout zunächst auf das Menü).
3. Wähle **Zum Home-Bildschirm**.
4. Falls angezeigt, aktiviere **Als Web-App öffnen**, dann **Hinzufügen**.
5. Starte Zeitfarm über das neue Symbol. Melde dich dort gegebenenfalls erneut an.

Das vorhandene Manifest ermöglicht eine eigenständige Web-App ohne
Browser-Adressleiste. Die App bietet eine feste mobile Navigation und eine Offline-Hinweisseite.
Der Service Worker speichert keine persönlichen Daten; Offline-Buchungen
und Push-Benachrichtigungen an Eltern gibt es noch nicht. Die Desktopmeldungen beim Kind sind
davon unabhängig.

### Schutz durch Face ID: bitte prüfen, nicht voraussetzen

Halte auf dem Home-Bildschirm das Zeitfarm-Symbol gedrückt. Falls iOS für
**diese Web-App** die Option „Face ID anfordern“ anbietet, aktiviere sie und
prüfe den Schutz durch Schließen, erneutes Öffnen und Aufruf derselben
Portaladresse in Safari. Apple beschreibt die Funktion für Apps allgemein;
Home-Screen-Web-Apps unterstützen sie nicht auf allen Versionen. Wenn
die Option fehlt, verwende den optionalen Zeitfarm-App-Schutz
und den Passkey-Login. Ein App-Symbol allein ist keine Sperre.

Verwende dann ein gesperrtes Elterntelefon mit eigenem, dem Kind unbekanntem
Gerätecode. Lass Kinder nicht mit einem bereits entsperrten Elterntelefon
oder einer angemeldeten Safari-Sitzung allein. Melde dich bei Bedarf
unter Einstellungen ab; auch in anderen Browsern/Sitzungen separat.
Face ID für gespeicherte Passwörter ist nicht dasselbe wie Schutz einer
bereits angemeldeten Sitzung. Die App-Sperre kann je nach iOS-Einstellungen
auch den Gerätecode als Ersatz zulassen.

Apple: [Website als Web-App hinzufügen](https://support.apple.com/de-de/guide/iphone/iphea86e5236/ios),
[Apps sperren oder ausblenden](https://support.apple.com/de-de/guide/iphone/iph00f208d05/ios).
Zur Einschränkung bei PWAs siehe auch [diese plattformspezifische Notiz](https://intercom.help/progressier/en/articles/11649686-can-you-use-require-face-id-to-limit-access-to-an-installed-pwa-on-ios).
Die konkrete Zeitfarm-Web-App wurde nicht auf allen iOS-Versionen getestet.

### Android

Öffne das Portal in Chrome. Wähle im Browsermenü „Zum Startbildschirm
hinzufügen“ bzw. „App installieren“, wenn angeboten, und öffne das Symbol.
Die Bezeichnungen und der App-Schutz hängen von Browser und Gerät ab.
Verwende die Gerätesperre und melde dich auf gemeinsam genutzten Geräten ab.

### Mit Passkey anmelden

Melde dich zunächst mit deinem Passwort an. Unter **Einstellungen →
Anmeldung & Sicherheit** kannst du einen Passkey anlegen. Vergib einen Namen,
bestätige dein aktuelles Passwort und folge der Geräteabfrage (Face ID,
Touch ID, Geräte-PIN oder Sicherheitsschlüssel). Danach kannst du beim
Anmelden „Mit Passkey anmelden“ wählen, ohne den Benutzernamen einzugeben.
Die Passkeys sind an den HTTPS-Host gebunden. Bewahre das Passwort als
Rückfallmöglichkeit auf. Die Anmeldung gilt 12 Stunden, oder bei ausdrücklicher
Auswahl 30 Tage. Bei Verlust eines Geräts: Passkey entfernen und auf allen
Geräten abmelden. Ein Passkey schützt nicht eine bereits geöffnete Sitzung.

## 4. Software auf dem Kinderrechner installieren

Auf einem Debian-13-Rechner mit bereits eingerichteter Paketquelle:

    sudo apt update
    sudo apt install screentime-setup

Ohne grafisches Setup genügt `sudo apt install screentime-client`.
Die GNOME-Erweiterung wird bei normaler APT-Installation empfohlen und
mitinstalliert. Falls die Paketquelle noch fehlt, siehe
[APT-Einrichtung](setup.md#1-package-repository). Verwende auf Server und Clients zueinander passende Paketstände.

## 5. Koppeln mit dem Setup-Tool (empfohlen)

1. Öffne **Zeitfarm Setup** als normaler Desktopbenutzer, nicht als root.
   Bestätige die Administratorabfrage zur Bestandsaufnahme.
2. Wähle „Rechner verbinden“ bzw. „Weitere Kopplung hinzufügen“.
   Wähle das vorhandene Linux-Konto des Kindes.
3. Wähle den Aktivierungsmodus:

   | Modus | Wirkung |
   | --- | --- |
   | Nur verbinden | Dienst bleibt aus, Sperrdurchsetzung für später konfiguriert |
   | Bildschirmzeitbegrenzung sofort aktivieren | Dienst startet und sperrt bei fehlender Freigabe |
   | Testmodus | Verbraucht echtes Guthaben, sperrt aber nicht |

   Für den normalen Betrieb wähle den zweiten Modus. Lasse die GNOME-
   Sperrbildschirmanzeige aktiviert. Bei null Guthaben ist eine Sperre
   zu erwarten; halte den Administratorzugang bereit.
4. Starte die Kopplung und bestätige PolicyKit. Der Vergleichscode erscheint
   groß oberhalb des QR-Codes. Scanne den QR-Code mit dem Eltern-Smartphone
   oder öffne im Elternportal Geräte / Neuen Rechner verbinden und gib den
   sechsstelligen Vergleichscode ein.
5. Melde dich gegebenenfalls an. Vergleiche Rechnername, Linux-Konto und
   Code. Wähle das Kind oder lege direkt auf der Seite ein neues Kind an.
   Ein vorhandenes Gerät kann ausgewählt werden, wenn weitere Kinder
   denselben Rechner nutzen. Bestätige erst nach dem Vergleich.
6. Warte auf die Abschlussmeldung im Setup. Prüfe, dass beim richtigen
   Linux-Konto der Dienst aktiv und die Sperre konfiguriert ist.
   „Testmodus“ bedeutet ausdrücklich, dass keine Sperre greift.

Die Anfrage gilt zehn Minuten. „Warten beenden“ beendet nur das lokale Warten;
eine bereits erteilte Freigabe im Portal wird nicht zurückgenommen. Bei
einer abgelaufenen oder teilweise erfolgreichen Kopplung den Bestand
prüfen und gegebenenfalls die alte Berechtigung widerrufen, nicht blind
weitere Kopplungen erzeugen. Technische Details erscheinen nur bei Inhalt.

## 6. Alternative: aus der Ferne per SSH koppeln

Melde dich als Administrator am Kinderrechner an. Das Linux-Konto muss
bereits existieren. Beispiel mit dem Login `johan`:

    sudo apt install screentime-client
    sudo screentime-pair --qr --user johan --start --enforce

Öffne die ausgegebene HTTPS-Adresse auf deinem Eltern-Gerät, vergleiche
den sechsstelligen Code und bestätige wie oben. Ein Smartphone oder eine
laufende GNOME-Sitzung auf dem Kinderrechner ist nicht erforderlich.

Alternativ erzeuge im Elternportal unter Geräte für ein Kind einen
klassischen Kopplungscode (15 Minuten gültig):

    sudo screentime-pair --user johan --start --enforce

Der lange Code wird verdeckt abgefragt. Nicht in Shell-History, Chats oder
Supportprotokolle kopieren. Der Vergleichscode der QR-Kopplung ist kein
solcher langer Einmalcode.

Ohne `--start` bleibt der Dienst aus. Ohne `--enforce` wird die
CLI-Konfiguration als Testmodus angelegt, auch bei `--start`.
`--no-gnome` verzichtet auf die GNOME-Erweiterung; `--url` wählt einen
anderen HTTPS-Server. Die GNOME-Anzeige wird sonst für genau dieses
Linux-Konto eingerichtet; gegebenenfalls ist Ab-/Anmelden nötig.
Ein Erfolg der Einstellung ist noch kein Nachweis der sichtbaren Anzeige.

## 7. Vor dem Alltag: kurze Funktionsprüfung

Teste mit einem normalen Kinderkonto, nicht mit deinem einzigen
Administratorzugang:

1. Bei null Guthaben anmelden: der Rechner darf nach der kurzen
   Anmelde-/Prüfphase nicht benutzbar bleiben.
2. Im Elternportal fünf Minuten hinzufügen **und buchen**. Das Kind muss
   sich gegebenenfalls selbst entsperren; Zeitfarm entsperrt nicht automatisch.
3. Warte auf die Warnung und den Ablauf. Prüfe die tatsächliche Sperre.
4. Gib erneut Zeit, sperre die Sitzung regulär oder wechsle den Benutzer.
   Kontrolliere, dass nicht verbrauchte Zeit nach dem Abgleich erhalten bleibt.
5. Prüfe Pause/Freigabe, unbegrenzte Nutzung und Rückkehr zur Begrenzung,
   auch bei zwei Rechnern. Beachte mögliche ausstehende Rückgaben.
6. Klappe den Laptop mit ausreichend Zeitguthaben zu. Öffne ihn nach
   einigen Minuten und entsperre ihn. Zeitfarm baut die Verbindung beim
   Aufwachen neu auf. Prüfe danach, ob das Guthaben zur Nutzungszeit passt.

### Warum erscheint nach der Anmeldung wieder der Sperrbildschirm?

Linux prüft das Passwort. Zeitfarm prüft, ob das Kind den Rechner gerade
nutzen darf. Fehlt die Freigabe, sperrt Zeitfarm die Sitzung sofort wieder.
Die GNOME-Erweiterung zeigt den Grund unter der Uhr und über dem Passwortfeld.
Der Countdown gilt nur für die ausführliche Erklärung. Nach zehn Sekunden
bleibt der kurze Hinweis stehen. Sobald wieder Zeit verfügbar ist, kann
das Kind die Sitzung selbst entsperren. Nach einem Update die GNOME-Sitzung
einmal vollständig abmelden und neu anmelden, damit die Erweiterung neu lädt.

Wenn der Rechner trotz Ablauf benutzbar bleibt, ist die Einrichtung
nicht erfolgreich abgenommen. Prüfe zuerst den Aktivierungsmodus.
GNOME-Logind-Sperren sind noch kein nachgewiesen manipulationssicherer
PAM-/GDM-Zugangsschutz; ein Client-Absturz oder alternative Sitzungen
bleiben relevante Testfälle.

## 8. Im Alltag

| Wunsch | So geht es |
| --- | --- |
| Mehr oder weniger Zeit | Auf der Übersicht +/− 5, 15, 30 Minuten kombinieren, dann **Buchen**. Vor dem Buchen ist es nur ein Entwurf. |
| Falscher Entwurf | Verwerfen; nach einer Buchung mit einer Gegenbuchung korrigieren. |
| Heute keine Nutzung | **Pausieren** wählen. Sofort oder in 30 Sekunden, 1 Minute oder 5 Minuten pausieren. Bis dahin läuft die Zeit normal weiter. **Geplante Pause aufheben** bricht den Countdown ab. |
| Nutzung wieder erlauben | **Nutzung erlauben**. Eine Zeitgutschrift hebt die Pause nicht auf. |
| Guthaben auf null setzen | Reset bestätigen. Die Historie bleibt. |
| Unbegrenzte Nutzung | **Unbegrenzte Bildschirmzeit erlauben**; vorhandenes Guthaben bleibt gespeichert. Pause und Auszeit haben Vorrang. |
| Wieder mit Guthaben begrenzen | **Zeitbegrenzung wieder aktivieren**. Ausstehende Freigaben müssen erst enden. |
| Verbrauch/Buchungen ansehen | Verlauf bzw. Link zum Verlauf des Kindes. |
| Weitere Rechner | Dasselbe Kind koppeln; kein zweites Zeitkonto anlegen. |

Zehn Minuten gleichzeitig an zwei Rechnern kosten insgesamt zehn Minuten.
Im Verlauf stehen bei beiden Geräten jeweils zehn Minuten. Nur der
überlappende Teil wird gemeinsam gezählt. Ein Gerät mit offener Freigabe ist
nicht unbedingt online. Bei Verbindungsverlust kann bereits erteilte Zeit
bis zur bestehenden Deadline genutzt werden; keine neue Freigabe ohne
Server. Eine Änderung kann deshalb als ausstehend angezeigt werden.
Bei Standardfreigaben von 15 Minuten sind nach einer Verlängerung bis zu
20 Minuten Restfreigabe möglich, begrenzt durch Guthaben und tatsächliche
Freigabe. Unbegrenzte Nutzung ist ebenfalls nur in kurzen Blöcken
freigegeben. Keine nachträgliche Offline-Buchung im Browser.

Der angezeigte Countdown ist eine Schätzung zwischen Serverantworten.
Bei Ausfall wird der Stand als veraltet bzw. nicht verfügbar angezeigt.
Nach einem Offline-Verbrauch kann der Server zunächst konservativ abbuchen
und später nicht verbrauchte Zeit korrigieren. Bei fehlender Buchungsbestätigung
denselben Vorgang erneut versuchen oder den Kontostand prüfen, nicht
blind eine zweite Gutschrift erzeugen.

### Tägliches Auffüllen

In der Kontoübersicht kann pro Kind unter „Tägliches Auffüllen“ ein Mindestguthaben in Minuten eingestellt werden. 0 deaktiviert die Funktion. Der Server füllt einmal pro Kalendertag (Zeitzone Europe/Berlin) auf mindestens diesen Wert auf; höheres Guthaben bleibt erhalten. Bei einem Ziel von 60 Minuten werden aus 15 Minuten 60, 80 Minuten bleiben unverändert. Nach der heutigen Prüfung wirkt eine Zieländerung erst am nächsten Kalendertag. Bei einem Ausfall werden verpasste Tage nicht aufsummiert. Bei erstmaliger Aktivierung erfolgt die erste Auffüllung bei der nächsten serverseitigen Verarbeitung, sofern an diesem Tag noch keine Auffüllung erfolgt ist.

### Tägliche Auszeit und Verlauf

Wähle die Minuten in Fünf-Minuten-Schritten. Bereits gespeicherte abweichende Minuten bleiben auswählbar.

In der Kontoübersicht kann pro Kind die tägliche Auszeit aktiviert und ein
Beginn sowie ein Ende gewählt werden (Europe/Berlin), z. B. 22:00–08:00 Uhr.
Die Auszeit gilt auch bei unbegrenzter Nutzung und verbraucht kein Guthaben.
Kennt der Client die Frist rechtzeitig, warnt er fünf Minuten und eine Minute vor Beginn. Im Sperrmodus fordert er bei Beginn die Bildschirmsperre an.
Nach Ende gelten wieder die normalen Regeln des Zeitkontos. Beim Deaktivieren
bleiben die eingestellten Uhrzeiten erhalten. Zum Aktivieren oder Ändern der Auszeit müssen offene Freigaben zuerst enden. Bei Bedarf die Nutzung pausieren, das Ende der Freigaben abwarten, speichern und die manuelle Pause wieder aufheben. Server und Clients gemeinsam aktualisieren; danach einmal ab-
und wieder anmelden, damit die GNOME-Erweiterung neu geladen wird.

Der ausführliche Verlauf pro Kind zeigt 20 Ereignisse pro Seite. Ältere und
neuere Einträge sind über die Blätternavigation erreichbar. Die gemeinsame
Übersicht zeigt weiterhin 10 Ereignisse je Kind.

Bei einer fehlgeschlagenen CSRF-Prüfung die Übersicht neu öffnen und den Verlauf prüfen, bevor du erneut buchst.

## 9. Kopplung oder Kind entfernen

- Im Setup vorhandene Kopplung bearbeiten (Stift): Linux-Login, Sperrmodus
  und Dienststart ändern. Keine neue Kopplung nötig, um den Testmodus zu verlassen.
- Im Elternportal Geräte: nur die Berechtigung des betreffenden Kindes
  widerrufen, wenn ein gemeinsam genutzter Rechner weiter verwendet wird.
  Vor dem Entfernen eines Gerätes müssen beanspruchte Zugänge widerrufen sein.
- Unter Meine Familie ein Kind entfernen und bestätigen. Dies legt das
  Konto dauerhaft still und widerruft seine Berechtigungen einschließlich
  unbegrenzter Nutzung. Bei einem Fehler den Vorgang wiederholen.
  Andere Kinder, Linux-Konten und der bisherige Verlauf bleiben erhalten.
  Eine vollständige personenbezogene Datenlöschung ist das nicht.
- Lokal die obsolete Kopplung im Setup entfernen. Die lokale Entfernung
  ist nicht automatisch ein erfolgreicher serverseitiger Widerruf; beide
  Seiten überprüfen. Bei Deinstallation siehe [Setup](graphical-setup.md).

## 10. Wenn etwas nicht funktioniert

Prüfe in der Übersicht des Setup-Tools Linux-Konto, Dienststatus und
Sperrmodus. Auf der Kommandozeile als Administrator:

    systemctl list-units 'screentime-client*' --all
    journalctl -u 'screentime-client*' -n 50 --no-pager
    apt-cache policy screentime-client

Die Zeile beim Dienststart nennt die effektive Sperrdurchsetzung:
`enforcement=on` bzw. `off (dry-run)`. Der reine Dienststatus sagt
noch nichts über die physische Sperre. Diagnosebericht bzw. ausgewählte
Logzeilen für Support nutzen; keine Schlüssel, Codes oder Passwörter weitergeben.
Bei fehlender GNOME-Anzeige siehe [GNOME-Integration](gnome-lock-display.md).

[Dokumentationsübersicht](README.md)

### Optionaler App-Schutz

Unter Einstellungen → Anmeldung & Sicherheit kannst du zusätzlich eine
Passkey-Bestätigung für die aktuelle Anmeldung verlangen. Standardmäßig
ist sie aus. Die gewählte Frist (1, 5, 15 oder 30 Minuten) läuft ab der
letzten Identitätsprüfung, auch bei Nutzung. Die Option zur Rückkehr in
die App nutzt Browser-Ereignisse und eine feste Ein-Minuten-Frist als
Rückfall. Im Menü kannst du sofort sperren. Optional muss unbegrenzte
Nutzung pro Kind gesondert bestätigt und anschließend erneut gewählt
werden. Beim Abmelden endet die geschützte Sitzung. Andere Anmeldungen
bleiben unverändert. Kein Ersatz für die Gerätesperre.


### Hilfe bei Kopplungsproblemen

Die Geräteverwaltung bietet den sechsstelligen Vergleichscode direkt an.
Lange manuelle Kopplungscodes bleiben als gesonderte Alternative erhalten.
Im Menü steht der aktuelle Benutzername. Wenn eine Kopplungsseite meldet,
dass keine Familie zugeordnet ist, prüfe zuerst das Elternkonto.
Abgelaufene oder beendete Anfragen müssen am Kinderrechner neu gestartet
werden. Findet Setup eine alte Client-Konfiguration, kannst du sie nach
Bestätigung sichern und den alten Dienst stoppen, ohne Zeitguthaben oder
Linux-Konten zu löschen. Erst danach die neue Kopplung aktivieren.


### Elternrollen und Buchungsverlauf

Unter **Meine Familie** können Familienadministratoren die Rolle eines
Mitglieds nachträglich ändern. Dazu ist das eigene aktuelle Passwort nötig.
Mindestens ein aktiver Familienadministrator muss erhalten bleiben.
Offene Einladungen eines herabgestuften Administrators werden widerrufen.
Die Rolle betrifft nur die Mitgliederverwaltung; alle Eltern und
Betreuungspersonen behalten die gemeinsamen Rechte an Kindern, Zeitguthaben
und Rechnern.

Bei neuen Buchungen und Änderungen der Nutzungserlaubnis zeigt der Verlauf
den Namen des verantwortlichen Elternkontos (vollständiger Name oder
Benutzername). Der Name bleibt als Momentaufnahme erhalten, auch nach
Namensänderung oder Austritt aus der Familie. Nur durch die Zeitautorität
bestätigte Einträge werden angezeigt. Alte Buchungen ohne gespeicherten
Namen und automatische Nutzungsbuchungen erhalten keine nachträglich
geratene Zuordnung.
