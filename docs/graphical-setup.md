# Graphical setup and local management

Install screentime-setup on Debian 13. Launch Zeitfarm Setup from the
application menu, as an ordinary user. Enter the portal URL (including
/app for the hosted service), a pairing code and the child's local account.
PolicyKit asks for administrator authentication.

The helper shares pair_client with the CLI. The secret travels on stdin,
never in command arguments or diagnostic output. Only fixed step/status
events are shown and copied. The broker check requires a successful MQTT
CONNACK over mutual TLS; it does not check topic ACLs or request a lease.
Choose one explicit activation mode: connect only (default; service stopped,
locking configured for later activation), activate screen time limits now,
or test mode (real time credit is charged without locking). The configuration
is written before any service start. Existing installations are not changed
by upgrading. To enable enforcement on an existing pairing, edit it and
enable both screen locking and service startup. The CLI retains its old
safe default; use screentime-pair --start --enforce to activate both.
The configuration is installed even if later broker verification fails.

Use the inventory and edit functions for existing pairings. If pairing succeeded but a subsequent step failed,
inspect the existing configuration and service rather than generating
another credential. A failed pre-install enrollment can use the same
code and local account, as with the CLI. No raw subprocess errors are
displayed. Test PolicyKit interaction, GTK, service startup and broker
connection on a real Debian desktop before release.

## Local overview

The assistant now reads the local inventory through the existing authenticated
PolicyKit helper at startup and after pairing. It lists configured Linux logins,
the portal hostname (if recorded), systemd ActiveState and the configured
locking mode. No keys, certificate contents, broker credentials, or ledger IDs
are returned as status data. A running service is not proof of connectivity or
of actual lock enforcement. Refresh is read-only and requires administrator
authentication. Existing logins are excluded from new enrollment; legacy or
unreadable configurations require manual review. The success message returns
to the overview, with diagnostics still available. QR is the default for
zeitfarm.de; the GUI requires the classic code for other portals.

## GNOME display

The client recommends screentime-gnome, installed by default by APT
without pulling in GNOME Shell. The overview shows the
per-account extension setting and offers Enable/Disable through the existing
administrator-authenticated helper. New graphical pairings enable it by
default unless deselected. CLI pairings do likewise unless --no-gnome is
specified. Existing preferences are not overwritten on package upgrade. Failure or absence of the optional extension does
not undo a successful pairing. No global GNOME setting is changed. See
[gnome-lock-display.md](gnome-lock-display.md) for limitations.

## Edit or remove an existing pairing

Each enrolled account offers Edit and Remove. Edit can change the local
Linux login (not the server-side child), enforcement mode and whether the
service should run now and at boot. The helper validates the account and
rejects duplicate logins, serializes with enrollment, stops the instance,
updates only the two local configuration keys, and starts it if requested.
A failed restart is reported; check the refreshed state before retrying.
Legacy single-file configurations require manual administration.

Remove requires explicit confirmation and administrator authentication.
It disables and stops only the selected service, verifies it is stopped,
then removes its local pairing directory. It does not delete the OS account,
server history or durable usage journal. Unacknowledged usage may be charged
conservatively on expiry; local removal cannot revoke the server certificate.
Revoke the corresponding device access in the parent portal separately.
After removing the last pairing of a login, the helper also attempts to
turn off that user's Zeitfarm GNOME extension. Failure is reported separately
from successful local removal. Other extension settings remain untouched.

## Uninstalling after a trial

The overview contains an Uninstall Zeitfarm help button. Remove the local
pairings first and revoke their server access. Then use APT:

    sudo apt remove screentime-setup screentime-client screentime-gnome

Review APT's proposed changes. The shared screentime package may still be
needed by a server or other tools; do not remove it blindly. The durable
usage journal is retained, not silently deleted. Legacy installations must
be stopped and cleaned up manually. No Linux account or server history is
deleted by the setup tool.

During QR enrollment the form is replaced by a compact waiting view with the
verification code above the QR image. Technical details appear only when the
report contains text. Parents can add a child from the approval page without
starting another pairing request, then explicitly compare and approve.


## Alte oder unvollständige Client-Konfiguration (ab 0.7.2-18)

Setup unterscheidet die alte Einzelkonfiguration /etc/screentime/client.toml
von heutigen Kopplungen und meldet fehlende TLS-Dateien. Die lokale
Dateiprüfung ist kein Nachweis gültiger Zertifikate oder einer aktiven
Broker-Verbindung. Für eine alte Konfiguration gibt es nach ausdrücklicher
Bestätigung die Aktion „Sicherung erstellen“. Sie stoppt und deaktiviert
nur den alten screentime-client.service, prüft den Dienststopp und verschiebt
client.toml in ein privates Verzeichnis legacy-backup-<UUID> unter
/etc/screentime. Andere Kopplungen, Zertifikate und Zeitverlauf werden nicht
gelöscht. Danach kann neu gekoppelt werden. Vor Aktivierung einer neuen
Kopplung besteht für den alten Client keine Sperrdurchsetzung mehr.
Bei unvollständigen modernen Kopplungen zunächst das Backup der
Zugangsdaten prüfen, andernfalls gezielt lokal entfernen und serverseitig
widerrufen, bevor neu gekoppelt wird. Keine automatische Migration von
Legacy-Identitäten.
