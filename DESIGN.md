# Zeitfarm (ScreenTime) – aktuelle technische Architektur

Stand 0.7.2-13, 13. Dezember 2026. Diese Übersicht beschreibt den
implementierten Stand, nicht die ursprüngliche Planung. Der
[ursprüngliche Entwurf](https://github.com/poeml/screentime/blob/39435601de345426b9759b4db1e65471628ea8b4/DESIGN.md) und die
[ADRs](docs/adr/) dokumentieren die Entwicklungsgeschichte.

## Ziel und Nichtziele

Ein personenbezogenes Zeitkonto pro Kind, geräteübergreifend, initial null,
ohne Tagesreset oder automatische Gutschriften. Eltern buchen Zeit und
steuern unabhängig davon die Nutzungsberechtigung. Unbegrenzte Nutzung
bewahrt Guthaben; Pause bleibt wirksam. Mehrere Kinder können einen Rechner
mit getrennten Linux-Konten nutzen. Mehrere aktive Rechner eines Kindes
verbrauchen gleichzeitig aus dem gemeinsamen Guthaben.

Keine Inhaltsüberwachung, App-Klassifizierung, Hausaufgabenverwaltung,
native Eltern-App oder Unterstützung zur Sperrdurchsetzung auf anderen
Betriebssystemen. Home Assistant ist keine Voraussetzung. Die aktuelle
Erprobung umfasst Debian 13/GNOME 48.

## Komponenten und Vertrauensgrenzen

```
Elternbrowser / installierte Web-App
           | HTTPS, Django-Login, CSRF, Familienmitgliedschaft
Django-Portal + PostgreSQL (Identitäten, Geräte, Kopplung)
           | mTLS MQTT, privilegierter RPC
dedizierter Mosquitto-Broker
           | mTLS MQTT
SQLite-Ledger / screentime-server (einzige Zeitautorität)
           |
Broker <---+---> root-Client pro Kind/Rechner, lokale GNOME-Sitzung
```

Der Signierdienst am Broker stellt über einen geschützten Unix-Socket
Zertifikate aus und pflegt gerätebezogene ACLs. Der private Geräteschlüssel
entsteht lokal. Browser und Kind erhalten keinen privilegierten Broker-Key.
Die GNOME-Erweiterung stellt lediglich Informationen dar und erteilt keine
Freigaben. Der Dienst überwacht grafische Sitzungen und fordert Sperren an.

## Daten und Protokoll

- [Ledger, Schema 8](docs/ledger.md): append-only, ganzzahlige Sekunden,
  SQLite-Transaktionen, dauerhafte Operation-IDs, bezahlte und kostenlose
  Freigaben, Rückgabebarrieren und Korrekturen.
- [MQTT v1](docs/wire.md): gerätebezogene Freigaben, Eligibility, persistente
  Verbrauchsmeldungen, Rückgabe und Web-RPC.
- [Kopplung](docs/device-pair.md): klassische 192-Bit-Codes oder QR-/Vergleichs-
  code-Verfahren, CSR-Bindung, HTTPS und expliziter Elternentscheid.
- [Web](web/README.md): Django-Migration 0006, familienbezogene Abfragen,
  keine zweite Guthabendatenbank. Stillgelegte Konten bleiben intern erhalten.

Freigaben haben eine harte BOOTTIME-Laufzeit. Der Standardblock beträgt
15 Minuten; bei Erneuerung am letzten Drittel kann die verbleibende Offline-
Freigabe bis 20 Minuten betragen. Der Client misst mit MONOTONIC abrechenbare
Nutzung und sendet persistente Finalberichte. Keine neue Freigabe offline.
Die kostenlose Freigabe ist auf Fünf-Minuten-Blöcke mit Überlappung begrenzt.
Der alte 60-Sekunden-Entwurf gilt nicht mehr.

## Betrieb und Sicherheitsgrenzen

[Einrichtung](docs/setup.md), [Deployment](docs/deployment.md),
[Client](docs/client-runtime.md), [Endanwender](docs/user-guide.de.md).
Die Sperre arbeitet derzeit über logind und einen lokalen Denial-Latch;
eine belastbare PAM-/GDM-Eintrittssperre, ein unabhängiger Fail-closed-
Watchdog und sichere Epoch-/Boot-ID-Fencing-Semantik fehlen. Root und
kompromittierte Geräte sind nicht Teil einer garantierten Schutzgrenze.
Offline-Freigaben können nicht aus der Ferne garantiert vorzeitig beendet
werden. Die Anzeige im Portal oder ein erfolgreicher CI-Build beweisen
keine physische Sperre. Vor einem öffentlichen Produktivbetrieb sind
Sicherheits-, Mandanten-, Wiederherstellungs- und Praxistests erforderlich.

Derzeit kein öffentlicher Signup, kein eigener Face-ID-/Passkey-Schutz,
kein Eltern-Web-Push. Ab 0.7.2-14: installierbares Manifest mit PNG-Icons,
mobile Navigation, öffentliche Hilfe und ein Network-only-Service-Worker
für eine neutrale Offline-Ansicht. Keine Offline-Buchungen oder Cache-Speicherung
persönlicher Daten. Passkeys, Sitzungsoptimierung und Push sind getrennte
Entwicklungsarbeit.
