# Zeitfarm (ScreenTime)

**Zeitguthaben statt starrer Tageslimits.**

Deutsch | [English](README.md)

Zeitfarm hilft Familien, Bildschirmzeit auf Debian-/GNOME-Rechnern zu
verwalten. Eltern verwalten das Zeitkonto jedes Kindes in einem eigenen
Webportal. Kinder verbrauchen ihr Guthaben geräteübergreifend. Es gibt
keinen täglichen Reset: Nicht verbrauchtes Guthaben bleibt erhalten. Optional
können Eltern pro Kind ein tägliches Mindestguthaben und eine tägliche Auszeit
festlegen.

> **Entwicklungsstand:** frühe Erprobung im Familienalltag, noch kein
> produktionsreifes Kinderschutzsystem. Sperrverhalten und Zeitabrechnung
> müssen sich in weiteren Praxistests bewähren.

Für den [experimentellen macOS-Client](macos/README.md) gibt es ein gemeinsames Installationspaket für neue Macs und Updates. Zeitkonten und Freigaben werden geräteübergreifend genutzt.

## So funktioniert es

- **Ein Zeitkonto pro Kind**, unabhängig vom Computer. Mehrere Kinder können
  sich einen Rechner teilen, ein Kind kann mehrere Rechner nutzen.
- **Eltern entscheiden:** Zeit gutschreiben, abziehen, das Guthaben auf null
  setzen oder die Nutzung unabhängig vom Restguthaben pausieren und freigeben.
- **Zentrale Zeitabrechnung:** Der Server verbucht Guthaben und Verbrauch.
  Clients erhalten über MQTT zeitlich begrenzte Freigaben, die auch offline
  bis zu ihrem Ablauf gültig bleiben können.
- **Linux-Client:** überwacht grafische Sitzungen, erfasst die abrechenbare
  Nutzung, warnt vor Zeitablauf und fordert bei Bedarf eine Bildschirmsperre an.
- **Bewusste Aktivierung:** Nur verbinden, Zeitbegrenzung sofort aktivieren oder
  ausdrücklich den Testmodus ohne Sperre wählen. Unbegrenzte Nutzung bewahrt Guthaben.

## Installation

Debian 13 (trixie), aus dem openSUSE Build Service-Projekt `home:poeml`:

Falls die Paketquelle fehlt, siehe [APT-Einrichtung](docs/setup.md#1-package-repository).

```bash
# Auf dem Kinderrechner mit grafischem Setup:
sudo apt install screentime-setup
# Alternativ nur Kommandozeile/SSH:
sudo apt install screentime-client
# Auf dem Zeitkonto-Server bzw. Broker-Host:
sudo apt install --no-install-recommends screentime
# Auf dem Host des Elternportals:
sudo apt install screentime-web
```

Primäre Testplattform ist Debian 13 mit GNOME 48. Debian Unstable wird
ebenfalls gebaut; Debian 12 ist in den jüngsten OBS-Ergebnissen deaktiviert.

| Paket | Zweck |
| --- | --- |
| `screentime` | Gemeinsame Bibliothek, Zeitkonto-Server, Administration und Broker-Einrichtung |
| `screentime-client` | Desktop-Client, Kopplungswerkzeug und systemd-Dienste |
| `screentime-web` | Django-Elternportal mit optionaler MQTT-Anbindung an den Zeitkonto-Server |
| `screentime-probe` | Optionales, rein beobachtendes logind-Diagnosewerkzeug |
| `screentime-setup` | Grafische Kopplung und lokale Verwaltung |
| `screentime-gnome` | GNOME-48-Sperrbildschirmanzeige, vom Client empfohlen |
| `screentime-loadtest` | Isolierter synthetischer Lasttest |

Die Paketinstallation allein konfiguriert keinen Webserver und verbindet
das Portal nicht mit einem produktiven Zeitkonto. Vor Aktivierung der
Sperrdurchsetzung bitte die Dokumentation beachten.

## Entwicklungsstand

| Komponente | Umsetzung |
| --- | --- |
| Zeitkonten, MQTT und Zeitfreigaben | Implementiert; Regressionstests vorhanden |
| Abrechnung und Offline-Betrieb | Persistente Verbrauchsmeldungen, Berücksichtigung des Ruhezustands und nachträglicher Abgleich implementiert |
| Elternportal | Responsive Oberfläche auf Deutsch und Englisch, Familien- und Kinderverwaltung, Passkeys, Einladungen und Verlauf |
| Live-Steuerung durch Eltern | Gutschrift, Abzug, Reset, Pause/Freigabe, tägliches Auffüllen, Auszeit, unbegrenzte Nutzung und Rücknahme laufender Zeitfreigaben implementiert |
| Gerätekopplung | HTTPS-/QR-Kopplung, direkte Kinderanlage, individuelle Zugangsdaten, Stilllegung und systemd-Instanzen implementiert |
| GNOME-Client | Ereignisbasierte Sitzungsüberwachung, Sperranforderungen und persistierende Nutzungsverweigerung implementiert; Praxistests laufen bzw. stehen noch aus |
| Desktopmeldungen | Restzeit, dringende Warnungen, Gutschriften und Sperrgründe implementiert; deutsche und englische Lokalisierung |
| Debian-Pakete | Sieben Pakete, automatisierte Tests vor OBS-Veröffentlichung |
| Authentifizierte lokale Elternfreigabe und robuste Sperrdurchsetzung | Weitere Entwicklung und Tests erforderlich |

Der aktuelle Paketänderungsverlauf steht in [debian/changelog](debian/changelog).
Funktionen in main müssen noch nicht in veröffentlichten Paketen enthalten
sein. Implementiert bedeutet weder sicherheitsgeprüft noch im Familienalltag
abschließend getestet.

## Dokumentation

Die weiterführenden technischen Anleitungen sind überwiegend englisch.

| Anleitung | Inhalt |
| --- | --- |
| [Dokumentationsübersicht](docs/README.md) | Technische Anleitungen |
| [Erste Schritte und Alltag](docs/user-guide.de.md) | Kompletter Ablauf für Eltern: Anmeldung, Web-App, Kopplung und Verwaltung |
| [Einrichtung](docs/setup.md) | Aktuelle Paketinstallation und Selfhosting |
| [Elternportal](web/README.md) | Web-Einrichtung und Entwicklungsversion |
| [Web-Betrieb](web/deployment.md) | Zugriffsbeschränkter HTTPS-Betrieb |
| [Client-Laufzeit](docs/client-runtime.md) | Linux-Client und Inbetriebnahmetests |
| [Desktop-Lokalisierung](docs/desktop-i18n.md) | Sprachwahl und Abnahmetests |
| [Zeitkonten](docs/ledger.md) / [Protokoll](docs/wire.md) | Kontomodell und Nachrichten |
| [Entwurf](DESIGN.md) | Technische Spezifikation und Architekturentscheidungen |

## Für Entwickler

```bash
PYTHONPATH=src python3 -m pytest -q
```

Der Debian-Build kompiliert außerdem die Übersetzungskataloge und führt die
Web- und Kerntests aus, sofern sie nicht über DEB_BUILD_OPTIONS deaktiviert
werden. Siehe [debian/rules](debian/rules) und
[packaging/obs/README.md](packaging/obs/README.md).
Der OBS-Quellpaketgenerator übernimmt die Metadaten aus debian/changelog
und debian/control.

Das optionale Diagnosewerkzeug protokolliert logind-Sitzungszustände,
ohne PAM zu verändern oder MQTT-Nachrichten zu veröffentlichen.
Siehe [docs/service.md](docs/service.md).
