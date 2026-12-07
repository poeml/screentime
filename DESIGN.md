# ScreenTime – technische Spezifikation

Stand: 6. Dezember 2026 · Entwurf 0.1 · Zielplattform Debian 13 / GNOME

## 1. Ziel und Nichtziele

ScreenTime verwaltet personenbezogenes, geräteübergreifendes Bildschirmzeitguthaben. Eltern gewähren oder entziehen Zeit in Home Assistant. Jedes Kind hat ein eigenes Konto; verschiedene Kinder können denselben Rechner verwenden. Standardmäßig gibt es kein Guthaben, keine täglichen Gutschriften und keinen Reset um Mitternacht. Restguthaben bleibt erhalten. Eine manuelle Sperre ist unabhängig vom Guthaben. Ein Kind darf standardmäßig höchstens einen Rechner aktiv nutzen. Spätere parallele Nutzung müsste jede aktive Sitzung separat belasten. Regelmäßige Gutschriften sind eine spätere Erweiterung und standardmäßig aus.

Keine Inhaltsüberwachung, keine Anwendungs- oder Webseitenhistorie, keine Cloud, kein eigener Webserver. Lokale Administratorkonten bleiben unbeschränkt. Ein regulärer Benutzer ohne administrative Rechte ist das Schutzmodell; ein Angreifer mit physischem Zugriff und freiem Booten eines Fremdsystems ist nicht allein durch Software aufzuhalten.

## 2. Komponenten und Verantwortlichkeit

```text
Home Assistant <--MQTT--> Mosquitto <--MQTT--> screentime-server
                              ^                       |
                              |                       SQLite
                              +--> screentime-client (PC A)
                              +--> screentime-client (PC B)
```

- Server: einzige Autorität über Zeitkonten, Zuordnung und Regeln; Buchungen, Reservierungen, Status, Discovery. Kann auf einem beliebigen Host laufen, sofern gewünscht; nicht zwingend auf dem HA-Host.
- Client: privilegierter systemd-Dienst, ermittelt Identität und Sitzungszustand selbst, setzt gültige Nutzungsberechtigungen lokal durch. Keine eigenständige Guthabenvergabe.
- Desktop-Client: unprivilegierte Anzeige, Warnungen und Anfragen; keine Autorität für Sperre oder Abrechnung.
- Home Assistant: Bedienung, Status und Benachrichtigungen. Ausfall von HA alleine beeinflusst die Zeitverwaltung nicht.
- Mosquitto: Transport, kein Guthabenspeicher. Eigene MQTT-Zugangsdaten für Server, HA und jeden Client; getrennte ACLs.

## 3. Identitäten und Nutzung

Stabile, zentral vergebene `child_id` und `device_id`, getrennt von Anzeigenamen und Linux-UID. Root-geschützte Client-Konfiguration bildet lokale Benutzer auf Kind-IDs ab. Der Server prüft erlaubte Kombinationen aus Gerät und Kind. Separate lokale Konten für jedes Kind; gemeinsam benutzte Zugangsdaten sind mit einer verlässlichen Zuordnung unvereinbar.

Vorgeschlagene Verbrauchsregel: aktive, lokale, grafische, entsperrte Sitzung verbraucht Zeit auch ohne Eingaben (Videos etc.). Gesperrt, inaktiv durch Benutzerwechsel, Suspend, ausgeschaltet oder Greeter: kein regulärer Verbrauch. SSH, TTY, Remote-Desktop und andere Sitzungsarten sind keine automatisch erlaubten Umgehungswege; vor Produktivbetrieb sind sie für verwaltete Konten zu sperren oder kontrolliert einzubinden. Hintergrundprozesse sind gesondert zu betrachten (Spiele, Audio, Downloads); die erste Version misst interaktive Bildschirmnutzung, nicht Prozesslaufzeit.

`Active`, `LockedHint`, `Type`, `Class`, `Seat`, `Remote` und Schlafzustand aus logind sind Ausgangspunkte, keine unabhängig verifizierten Sicherheitsbeweise. Insbesondere LockedHint darf nicht allein als Beweis tatsächlicher Sperrung dienen. Der Prototyp beobachtet diese Eigenschaften per loginctl; produktiv direkte D-Bus-Abonnements plus periodische Reconciliation. Zeitmessung mit monotoner Uhr, die Suspend nicht mitzählt; für harte Berechtigungsabläufe CLOCK_BOOTTIME (inkl. Suspend), damit alte Leases nach Schlaf nicht reaktiviert werden. Uhrzeitänderungen dürfen kein Guthaben erzeugen.

## 4. Guthaben und Datenmodell

Ganzzahlige Sekunden, keine Fließkommazahlen in Buchungen. SQLite, Fremdschlüssel, transaktionale Schreibvorgänge (BEGIN IMMEDIATE), Schema-Version und geprüfte Migrationen. Zeitkonto initial null. Vorgeschlagene Tabellen:

| Tabelle | Zweck |
|---|---|
| children | ID, Anzeigename, manuelle Sperre, Regelversion |
| devices | ID, Anzeigename, autorisierte Zuordnungen |
| ledger | Unveränderliche Gutschriften, Abbuchungen und Korrekturen, eindeutige Vorgangs-ID, Zeit, Grund |
| leases | Lease-ID, Kind, Gerät, Sitzung, reservierte Sekunden, Zustand, Fristen, bestätigter Verbrauch |
| commands | Eindeutige Befehls-IDs, Ergebnis, Payload-Fingerprint zur Duplikaterkennung |

`verfügbar = gebuchtes Guthaben - offene Reservierungen`. Invariante: verfügbar >= 0. Abbuchung und Auflösung einer Reservierung erfolgen in derselben Transaktion. Reservierte Sekunden bleiben bis zur gesicherten Abrechnung gebunden; unklarer Verbrauch nach Absturz wird konservativ bis zur gesamten Reservierung abgerechnet. Eltern sehen verfügbares und reserviertes Guthaben getrennt. Abbuchungen dürfen nicht zu negativem verfügbarem Guthaben führen. Ein Reset oder eine größere Entziehung während einer offenen Reservierung löst eine Widerrufsanfrage aus und reduziert das verfügbare Guthaben sofort; verbleibende reservierte Sekunden werden erst nach gesicherter Beendigung verrechnet. Die UI zeigt ausstehende Wirkung, nicht falsche Sofortbestätigung.

## 5. Time Leases und Ausfälle

Vorschlag zum Testen: maximal 60 Sekunden pro Lease, Erneuerung rechtzeitig, aber insgesamt höchstens 60 Sekunden lokal verwendbare Autorisierung pro Kind. Lease enthält eindeutige ID, Sitzung, Gerätebindung, Regel-/Fencing-Version, reservierte Sekunden, harte Laufzeit und Request-ID. Server serialisiert die Zuteilung und lässt standardmäßig nur eine aktive Gerätebindung pro Kind zu. Jeder Grant benötigt einen frischen Request-Nonce; verspätete Antworten oder Antworten zu alten Requests werden verworfen. Lokale Deadline wird konservativ ab dem Sendezeitpunkt des Requests mit BOOTTIME gerechnet, nicht ab verspätetem Empfang. Server darf die Bindung nicht vor dem spätestmöglichen Ende der Berechtigung neu vergeben. Ein Server-Neustart rekonstruiert offene Reservierungen; bei unklaren Uhr-/Epoch-Verhältnissen konservative Quarantäne statt sofortiger Wiedervergabe. Konkrete Deadline-/Fencing-Implementierung ist vor dem ersten verteilten Prototyp zu formalisieren und mit simulierten Uhren zu testen.

1. Client fordert für die authentifizierte lokale Sitzung eine Lease an.
2. Server prüft Sperrstatus, Zuordnung, Guthaben und Exklusivität; reserviert atomar und sendet Grant oder Deny.
3. Client akzeptiert nur passende frische Grants; überwacht harte Deadline und Verbrauch. Bei Verbindungsverlust keine Erneuerung.
4. Beim Wechsel, Lock oder Logout stellt der Client zunächst sicher, dass er die Lease nicht mehr nutzen kann, markiert sie lokal unwiderruflich geschlossen, und meldet kumulierten Verbrauch. Erst nach gültiger Endabrechnung werden ungenutzte Sekunden erneut verfügbar.
5. Bei unklarer Abrechnung nach Ablauf: volle Reservierung abbuchen. Keine stillschweigende Rückbuchung auf Basis eines Timeouts.
6. Erneuerungen und Abschlussmeldungen sind idempotent. Bestätigter Verbrauch wird monoton erfasst und begrenzt auf reservierte Sekunden.

Sperrung durch Eltern: neue Leases sofort verweigern, vorhandene widerrufen, Client bestätigt die durchgesetzte Sperre. Ist ein Client offline, läuft nur seine verbleibende begrenzte Autorisierung bis zur harten Deadline. Keine Garantie eines augenblicklichen Widerrufs bei Netztrennung. Eine Lease wird bei Client-Neustart nicht aus einem Cache reaktiviert. Bei Server-/MQTT-Ausfall ist keine neue Nutzung möglich; bei HA-Ausfall alleine schon. Kurze Leases bedeuten, dass Netzwerkstörungen sichtbare Sperren erzeugen können; das ist eine bewusste Abwägung.

## 6. MQTT-Protokoll (Entwurf v1)

| Topic | Sender / Zweck |
|---|---|
| `screentime/v1/devices/<device>/request` | Client: Lease-Anfrage, Verbrauch, Abschluss, Heartbeat |
| `screentime/v1/devices/<device>/response` | Server: korrelierte Antworten und Widerruf |
| `screentime/v1/devices/<device>/availability` | Client: online/offline, LWT |
| `screentime/v1/admin/command` | HA/Admin: Gutschrift, Abzug, Sperre, Entsperre, Reset |
| `screentime/v1/children/<child>/state` | Server: Guthaben, Reservierung, Sperre, aktives Gerät |
| `screentime/v1/server/availability` | Server: Verfügbarkeit |
| `homeassistant/.../config` | Server: MQTT Discovery |

JSON mit `version`, `type`, `request_id`, bei Leases `lease_id`, `device_id`, `child_id`, `session_id`, und typabhängigen Feldern. Strikte Validierung, Größenbegrenzung und nichtnegative, begrenzte Integerwerte. QoS 1, explizite idempotente Verarbeitung; keine retained Steuerbefehle oder Grants. Retained Discovery/Status sind zulässig, müssen Verfügbarkeit und Frische korrekt darstellen. LWT ist kein Beweis, dass eine Sitzung gesperrt wurde. HA-Gutschriften benötigen stabile Vorgangs-IDs: native MQTT-Button-Payloads allein liefern nicht zwingend eine eindeutige ID pro Betätigung; im MVP HA-Skripte oder einen geeigneten Adapter mit einmaliger ID pro Aktion einsetzen. MQTT-ACLs: Client darf nur eigene Requests/Verfügbarkeit publizieren und eigene Responses lesen; keine Admin-Kommandos, kein fremder Gerätezugriff. Server validiert die Topic-Identität und die Zuordnung; TLS bei nicht vollständig vertrauenswürdigem Transport. Keine Passwörter oder Lease-Geheimnisse in Logs. Protokollversionierung und explizite Versionsaushandlung für rollierende Paketupdates.

## 7. Home Assistant

Server publiziert Discovery für Kind- und Geräteentitäten getrennt: verfügbares und reserviertes Guthaben, manueller Sperrstatus, aktives Gerät, Durchsetzungsstatus/ausstehender Widerruf, Erreichbarkeit. Aktionen: +15/+30/+60 Minuten, individueller Betrag, Abzug, Reset, Sperren ohne Guthabenverlust, Entsperren (nur mit Guthaben). Nicht optimistische Zustandsanzeige, sondern bestätigter Serverstatus. Später Freigabeanfragen mit deduplizierter ID und Actionable Notifications; Elternrechte in HA entsprechend einrichten. Keine Abhängigkeit von HA-Timern.

## 8. GNOME-Sperrdurchsetzung – kritischer Pfad

`loginctl lock-session` sendet eine Sperranforderung; es ist keine Anmeldeberechtigungsprüfung. Ein gesperrtes Kind darf nicht allein mit seinem Passwort weiterarbeiten können. PAM-Integration in den tatsächlich benutzten GDM-Authentifizierungs-/Account-Pfaden prüfen (auch Entsperrung und alternative Authentifizierung). Keine pauschale Veränderung von `common-auth` oder `common-account`. Root-/Admin-Konten müssen bei Agent-, Netzwerk- oder Datenbankausfall zugänglich bleiben. Der produktive PAM-Helfer muss nur lokale, root-geschützte, frische Autorisierungen abfragen, nicht direkt auf MQTT warten. Konkrete Login-/Unlock-Lease-Handshakes, Timeout und kurzlebige Freigabe müssen noch entworfen werden; der Testmarker dieses Prototyps ist KEIN Lease.

Erwünschter Ablauf: bei Ablauf Warnung vorab, Sitzung sperren und Zugang verweigern; nach neuer Freigabe normale Authentifizierung, keine automatische Entsperrung ohne Kind-Passwort. Bestehende Anwendungen sollen möglichst erhalten bleiben. Falls GNOME/PAM dies nicht verlässlich erzwingt, muss eine alternative Durchsetzung (z.B. kontrollierter Sitzungsabschluss als klar gekennzeichneter Fallback) bewertet werden; keine Produktivfreigabe ohne nachgewiesenen Schutz. Ein Logind-Hint, den der Benutzer oder Sitzungscontroller beeinflussen kann, ist keine hinreichende Sicherheit. Ebenso müssen direkte D-Bus-Unlock-Pfade und GDM-Benutzerwechsel getestet werden. Ein nichtprivilegierter Desktop-Client darf beendet werden, ohne die Sperre zu umgehen. Ein Dienstabsturz muss auch in einer bereits entsperrten Sitzung zur Sperre führen: unabhängiger lokaler Watchdog bzw. getrennte Enforcement-Komponente mit hartem Ablauf; Restart= allein reicht nicht. Keine Aktivierung der produktiven Sperre vor bestandenen Tests.

## 9. Pakete und Betrieb

Ziel: gemeinsames Quellpaket `screentime`, Binärpakete `screentime-common`, `screentime-server`, `screentime-client`. Möglichst Architecture: all, Debian-eigene Bibliotheken (Python 3, Paho MQTT, D-Bus), systemd, SQLite. OBS Debian-13-Targets für amd64/arm64. Der jetzige Machbarkeitsprototyp ist bewusst ein separates Paket `screentime-probe`, ohne aktivierten Dienst und ohne PAM-Änderungen. Maintainer und Lizenz sind Platzhalter; vor Veröffentlichung entscheiden. Keine OBS-Zugangsdaten erforderlich.

Server-Konfiguration `/etc/screentime/server.toml`, Client `/etc/screentime/client.toml`, Geheimnisse root-lesbar, Serverdaten `/var/lib/screentime/ledger.sqlite3`, lokale Zustände `/run/screentime/`. Systemd-Hardening getrennt für Server und privilegierten Enforcement-Dienst. Updates dürfen Guthaben, Konten, Zuordnung und Schlüssel nicht überschreiben. Backups der SQLite-Datenbank konsistent (Backup-API), migrationsgetestet, Wiederherstellung ohne Wiederbelebung alter Leases. Automatische Updates über APT hängen von unattended-upgrades-Policy und Paketquellen ab, nicht allein von OBS.

## 10. Entwicklungs-Gates

| Phase | Freigabekriterium |
|---|---|
| 0.1 | Testplan auf Debian 13/GNOME abgearbeitet; Sperrung und Entsperrung, Suspend, Benutzerwechsel, alternative Anmeldewege und Notfallzugang verifiziert |
| 0.2 | SQLite-Invarianten, Idempotenz, konkurrierende Buchungen, Crash-/Migrationstests |
| 0.3 | MQTT/Lease-Protokoll, parallele Anfragen, Netztrennung, Replay, Client-/Server-Neustart |
| 0.4 | HA Discovery, bestätigte Aktionen, Status und manuelle Sperre |
| 0.5 | Drei Debian-Pakete, OBS-Builds, saubere Installation/Upgrade/Removal |
| 0.6 | Desktop-Warnungen und Freigabeanfragen |
| 0.7+ | Regelmäßige Gutschriften optional, erweiterte Richtlinien |
| 1.0 | Integrations-, Sicherheits- und Ausfalltests bestanden |

## 11. Referenzen und offene Punkte

- Debian 13 loginctl: https://manpages.debian.org/trixie/systemd/loginctl.1.en.html
- Debian 13 logind D-Bus API: https://manpages.debian.org/trixie/systemd/org.freedesktop.login1.5.en.html
- Debian python3-dbus: https://packages.debian.org/trixie/python3-dbus
- HA MQTT Discovery: https://www.home-assistant.io/integrations/mqtt/#mqtt-discovery
- PAM/GDM konkrete Stack-Konfiguration vor Ort prüfen; keine aus anderen Distributionen kopieren.
- Offene Entscheidungen: genaue Lease- und Sperrfristen, GNOME-Enforcement und Watchdog, Authentifizierungsvarianten, Maintainer/Lizenz, OBS-Projektpfad, reale Geräteliste. Die vorgeschlagenen 60 Sekunden sind kein bereits gemessener Sicherheitswert.
