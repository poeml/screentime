# GNOME 48: isolierter Interaktionstest / isolated interaction test

**Nicht produktiv einsetzen.** Ausschließlich mit einem entbehrlichen
Testkonto auf Debian 13 / GNOME 48 testen. Separaten, funktionierenden
Administratorzugang (SSH oder TTY) vorher prüfen. Keine echten
Passwörter oder persönlichen Informationen in das Testfeld eingeben.
**Wichtig: St.Entry implementiert selbst Zwischenablage- und Primary-Selection-
Zugriff (Ctrl+V, Shift+Insert, mittlere Maustaste).** Ob GNOME dies in
unlock-dialog abschirmt, ist offen. Ausschließlich ein separates Testkonto
mit wertlosen Testdaten und wertloser Zwischenablage verwenden. Vor
Produktiveinsatz muss jeder Zugriff auf zuvor kopierte Inhalte ausgeschlossen
werden; dieses Experiment implementiert keine Clipboard-Filter.
Der Prototyp ist ein Experiment, kein sicherheitsgeprüfter Sperrbildschirm.

## Grenzen

- Eigene UUID `zeitfarm-experimental@zeitfarm.de`, eigener lokaler Debian-Build.
- Keine automatische Aktivierung, keine Abhängigkeit von Zeitfarm-Paketen,
  keine Änderung an main, normaler Extension, Setup, MQTT, Server, Datenbanken.
- Erscheint auf dem normalen GNOME-Sperrbildschirm des Testkontos,
  unabhängig von tatsächlichem Zeitguthaben, sofern der native Uhrbereich
  sichtbar ist und die normale Zeitfarm-Extension nicht aktiv ist.
- 5/15/30 Minuten, freiwillige einzeilige Begründung (maximal 200
  Unicode-Codepoints), simuliertes Absenden, Zurückziehen, Genehmigen/Ablehnen.
- Eingaben nur im eigenen Widget im Arbeitsspeicher; beim Absenden,
  Wechsel zur Passwortansicht, Entsperren, Zerstören oder Deaktivieren
  verwerfen. Kein Text im Journal, keine Dateien, kein Netzwerk.
- Keine globalen Tastaturhandler, Grabs, Änderung an GNOME-TapAction,
  PAM, Passwortdialog, Authentifizierung oder Sperrdurchsetzung.
  Native Gesten haben Vorrang. Ein Klick kann die Passwortansicht öffnen;
  das wäre ein **Testergebnis**, nicht etwas, das wir durch einen Hook umgehen.

## Build und Installation

Im ausgecheckten Experiment-Branch aus dem Repository-Wurzelverzeichnis:

```sh
./experiments/gnome-lockscreen-interaction/build-deb.sh
dpkg-deb -c screentime-gnome-experimental_0.1~exp1_all.deb
sudo apt install ./screentime-gnome-experimental_0.1~exp1_all.deb
```

Das Paket enthält nur die drei Extension-Dateien und dieses README,
keine Maintainer-Skripte, keine Services. Vorhandene Produktivpakete
bleiben installiert. Nach Installation gegebenenfalls ab- und anmelden.
**Als normaler Desktopbenutzer des entbehrlichen Testkontos**, nicht root:

```sh
gnome-extensions list --enabled
# Notiere, ob die normale Extension vorher aktiviert war!
gnome-extensions disable zeitfarm@zeitfarm.de
gnome-extensions enable zeitfarm-experimental@zeitfarm.de
gnome-extensions info zeitfarm-experimental@zeitfarm.de
```

Falls die normale Extension nicht installiert war, entfällt ihr
disable-Befehl. Bei einer fehlenden Experiment-UUID zuerst neu anmelden.
Sperre regulär mit Super+L, zunächst ohne Zeitfarm-Enforcement.
Wechsle erst danach zu einem tatsächlich gekoppelten Testkonto und teste
mit normaler, unabhängig weiterlaufender Sperrdurchsetzung bei null Guthaben.
Die simulierte Genehmigung darf niemals die Sperre aufheben.

## Abnahme (alle Punkte offen)

Für jeden Test notieren: GNOME-Version, Session-Typ, Eingabegerät,
bestanden/nicht bestanden, beobachtetes Verhalten. Keine echten
Passwörter, Texte oder Schlüssel in Diagnoseausgaben.

- [ ] Zeitauswahl 5/15/30, Maus, Touch (wenn vorhanden), Tab/Fokus.
- [ ] Klick in St.Entry: bleibt die Uhransicht sichtbar? Kann man tippen?
- [ ] Umlaute, Emoji, 200-Zeichen-Grenze, Cursor, Löschen, Auswahl.
- [ ] Enter, Escape, Tab, Klick außerhalb, Wischen: keine störenden Effekte.
- [ ] Nur mit zuvor kopiertem Dummy-Text: Ctrl+V, Shift+Insert, mittlere
      Maustaste und Auswahl-/Kopierfunktionen prüfen. Jede Offenlegung von
      Clipboard-Inhalten aus der gesperrten Sitzung ist ein Ausschlusskriterium.
- [ ] Testanfrage absenden, zurückziehen, Genehmigung/Ablehnung simulieren.
- [ ] Wechsel zur nativen Passwortansicht verwirft den Text und entfernt das Widget.
- [ ] Native Passwortabfrage korrekt, falsches Passwort verweigert,
      Testtext erscheint nicht im Passwortfeld und umgekehrt.
- [ ] Benutzerwechsel bleibt möglich, kein Entsperren ohne Authentifizierung.
- [ ] Sperre mit null Guthaben: simulierte Genehmigung ändert nichts.
- [ ] Mindestens 20 Sperren/Entsperren; Suspend/Resume; Bildschirm aus/an;
      mehrere Monitore und kleine Auflösung, falls verfügbar.
- [ ] Deaktivierung und Deinstallation, Wiederaktivierung der Original-Extension.

Abbruch bei Authentifizierungsstörung, unbeabsichtigter Freigabe,
Shell-Absturz, hängender Eingabe oder Verdacht auf Vermischung von Text
und Passwort. Falls lediglich das Textfeld nicht funktioniert: Buttons
separat bewerten; keine Authentifizierungs-Hooks als Workaround.

Diagnose (im Testkonto, nach Entsperren):

```sh
gnome-shell --version
gnome-extensions info zeitfarm-experimental@zeitfarm.de
journalctl --user -b -o cat | grep -E 'Zeitfarm experimental|zeitfarm-experimental'
```

## Rückbau

Als Testbenutzer:

```sh
gnome-extensions disable zeitfarm-experimental@zeitfarm.de
# Nur wenn vorher aktiviert:
gnome-extensions enable zeitfarm@zeitfarm.de
```

Als Administrator:

```sh
sudo apt remove screentime-gnome-experimental
```

Falls GNOME hängt: unabhängig per SSH/TTY als Administrator einloggen,
das experimentelle Paket entfernen und die **Testsession** beenden oder
den Testrechner kontrolliert neu starten. Eine bereits geladene Extension
verschwindet durch Paketentfernung nicht garantiert sofort aus dem Speicher.
Keine produktiven Sitzungen beenden. Nach erneuter Anmeldung des
Testkontos die ursprüngliche Extension-Einstellung wiederherstellen.
Das Konto nicht löschen, wenn noch Testdaten benötigt werden.

Keine Integration in main oder OBS, bevor die Evaluation abgeschlossen ist.
