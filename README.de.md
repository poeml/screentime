# Zeitfarm (ScreenTime)

**Zeitguthaben statt starrer Tageslimits.**

Deutsch | [English](README.md)

Zeitfarm hilft Familien, Bildschirmzeit auf Debian-/GNOME-Rechnern zu
verwalten. Eltern verwalten das Zeitkonto jedes Kindes in einem eigenen
Webportal. Kinder verbrauchen ihr Guthaben geräteübergreifend. Es gibt
weder einen täglichen Reset noch eine automatische Aufladung: Gutgeschriebene
Zeit bleibt erhalten, bis sie verbraucht wird.

> **Entwicklungsstand:** frühe Erprobung im Familienalltag, noch kein
> produktionsreifes Kinderschutzsystem. Sperrverhalten und Zeitabrechnung
> müssen sich in weiteren Praxistests bewähren.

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
- **Vorsichtiger Einstieg:** Neu gekoppelte Clients starten ohne aktive
  Sperrdurchsetzung. Die Zeit wird auch in diesem Modus erfasst und abgebucht.

## Installation

Debian 13 (trixie), aus dem openSUSE Build Service-Projekt `home:poeml`:

```bash
echo 'deb http://download.opensuse.org/repositories/home:/poeml/Debian_13/ /' \
  | sudo tee /etc/apt/sources.list.d/home:poeml.list

curl -fsSL https://download.opensuse.org/repositories/home:/poeml/Debian_13/Release.key \
  | gpg --dearmor | sudo tee /etc/apt/trusted.gpg.d/home_poeml.gpg > /dev/null

sudo apt update
# Auf dem Rechner des Kindes:
sudo apt install screentime-client
# Auf dem Zeitkonto-Server bzw. Broker-Host:
sudo apt install --no-install-recommends screentime
# Auf dem Host des Elternportals:
sudo apt install screentime-web
```

Paketquellen existieren auch für `Debian_12` und `Debian_Unstable`.
Den Namen sowohl in der Paketquellen- als auch in der Schlüssel-URL ersetzen.
Primäre Testplattform für den Desktop ist Debian 13 mit GNOME.

| Paket | Zweck |
| --- | --- |
| `screentime` | Gemeinsame Bibliothek, Zeitkonto-Server, Administration und Broker-Einrichtung |
| `screentime-client` | Desktop-Client, Kopplungswerkzeug und systemd-Dienste |
| `screentime-web` | Django-Elternportal mit optionaler MQTT-Anbindung an den Zeitkonto-Server |
| `screentime-probe` | Optionales, rein beobachtendes logind-Diagnosewerkzeug |

Die Paketinstallation allein konfiguriert keinen Webserver und verbindet
das Portal nicht mit einem produktiven Zeitkonto. Vor Aktivierung der
Sperrdurchsetzung bitte die Dokumentation beachten.

## Entwicklungsstand

| Komponente | Stand in main |
| --- | --- |
| Zeitkonten, MQTT und Zeitfreigaben | Implementiert; Regressionstests vorhanden |
| Abrechnung und Offline-Betrieb | Persistente Verbrauchsmeldungen, Berücksichtigung des Ruhezustands und nachträglicher Abgleich implementiert |
| Elternportal | Responsive Oberfläche auf Deutsch und Englisch, Familien- und Kinderverwaltung, Guthaben und Verlauf |
| Live-Steuerung durch Eltern | Gutschrift, Abzug, Reset, Pause/Freigabe und Rücknahme laufender Zeitfreigaben implementiert |
| Gerätekopplung | HTTPS-Kopplung, individuelle Zugangsdaten, Widerruf und systemd-Instanzen implementiert |
| GNOME-Client | Ereignisbasierte Sitzungsüberwachung, Sperranforderungen und persistierende Nutzungsverweigerung implementiert; Praxistests laufen bzw. stehen noch aus |
| Desktopmeldungen | Restzeit, dringende Warnungen, Gutschriften und Sperrgründe implementiert; deutsche und englische Lokalisierung in main, Validierung ausstehend |
| Debian-Pakete | OBS-Paketierung für Server, Client, Webportal und Probe |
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
| [Manuelle Einrichtung](docs/setup.md) | Ältere Checkliste für Broker, Server und Client; teilweise vor Einführung des Elternportals entstanden |
| [Elternportal](web/README.md) | Web-Einrichtung und Entwicklungsversion |
| [Web-Betrieb](web/deployment.md) | Zugriffsbeschränkter HTTPS-Betrieb |
| [Client-Laufzeit](docs/client-runtime.md) | Linux-Client und Inbetriebnahmetests |
| [Desktop-Lokalisierung](docs/desktop-i18n.md) | Sprachwahl und Abnahmetests |
| [Zeitkonten](docs/ledger.md) / [Protokoll](docs/wire.md) | Kontomodell und Nachrichten |
| [Entwurf](DESIGN.md) / [ADRs](docs/adr/) | Technische Spezifikation und Architekturentscheidungen |

Einige technische Anleitungen beschreiben frühere Entwicklungsphasen.
Vor Änderungen an einer laufenden Installation den Changelog und aktuellen
Quellcode berücksichtigen.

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
