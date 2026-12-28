#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# The default only inventories the test versions. No network or Python needed.
set -eu
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
cd /
mode=${1:---check}
die() { echo "$*" >&2; exit 1; }
[ "$#" -le 1 ] || die "Nur --check oder --purge angeben."
case "$mode" in --check|--purge) ;; *) die "Nur --check oder --purge angeben." ;; esac
[ "$(uname -s)" = Darwin ] && [ "$(id -u)" = 0 ] || die "Auf dem Mac mit sudo ausführen."
base=/Library/Zeitfarm
data=/var/db/zeitfarm
daemons=/Library/LaunchDaemons
plist_tool=/usr/bin/plutil
ctl=/bin/launchctl
sql=/usr/bin/sqlite3
for dir in "$base" "$data" "$data/usage" "$data/pairs"; do
  [ ! -L "$dir" ] || die "Symbolischer Link unerwartet: $dir"
  [ ! -e "$dir" ] || { [ -d "$dir" ] && [ "$(stat -f %u "$dir")" = 0 ]; } || die "Nicht erkannter Ordner: $dir"
done
if [ ! -d "$base" ]; then
  [ ! -d "$data" ] || die "Nur Daten vorhanden. Keine automatische Löschung."
  for f in "$daemons"/de.zeitfarm.client.*.plist; do
    [ ! -e "$f" ] || die "Startdatei ohne Installation: $f. Bitte prüfen."
  done
  echo "Keine lokale Installation gefunden."
  exit 0
fi
[ -f "$base/zf.py" ] && [ ! -L "$base/zf.py" ] || die "Installationskennung fehlt."
case "$(head -n 1 "$base/zf.py")" in
  '#!/Library/Zeitfarm/venv/bin/python3 -I') py="$base/venv/bin/python3"; version=0.1 ;;
  '#!/Library/Zeitfarm/python/bin/python3.13 -I') py="$base/python/bin/python3.13"; version="0.1.1–0.1.10" ;;
  *) die "Unbekannte Zeitfarm-Version." ;;
esac
[ -f "$base/screentime/mac.py" ] && [ -f "$base/screentime/pair_client.py" ] || die "Unvollständige Installation."
echo "Zeitfarm $version. Programmordner $base"
for f in "$base"/* "$base"/.[!.]* "$base"/..?*; do
  [ -e "$f" ] || [ -L "$f" ] || continue
  case "${f##*/}" in
    Zeitfarm.app|Status|screentime|venv|python|vendor|__pycache__|zf.py|README.md|LICENSE|uninstall.sh|.DS_Store) ;;
    *) die "Fremder Eintrag im Programmordner: $f. Abbruch." ;;
  esac
done
if [ -d "$data" ]; then
  echo "Lokale Kopplungen, Schlüssel, Protokolle und Abrechnung in $data"
  for f in "$data"/* "$data"/.[!.]* "$data"/..?*; do
    [ -e "$f" ] || [ -L "$f" ] || continue
    case "${f##*/}" in pairs|usage|[0-9]*.log|.DS_Store) ;; *) die "Fremder Dateneintrag: $f. Abbruch." ;; esac
  done
fi
jobs=""
for f in "$daemons"/de.zeitfarm.client.*.plist; do
  [ ! -L "$f" ] || die "Unerwarteter Link $f"
  [ -e "$f" ] || continue
  label=${f##*/}; label=${label%.plist}
  uid=${label#de.zeitfarm.client.}
  case "$uid" in ''|*[!0-9]*) die "Unbekannter Dienst: $label" ;; esac
  [ "$("$plist_tool" -extract Label raw -o - "$f")" = "$label" ] &&
  [ "$("$plist_tool" -extract ProgramArguments.0 raw -o - "$f")" = "$py" ] &&
  [ "$("$plist_tool" -extract ProgramArguments.2 raw -o - "$f")" = "$base/zf.py" ] &&
  [ "$("$plist_tool" -extract ProgramArguments.3 raw -o - "$f")" = run ] || die "Unerwartete Startdatei: $f"
  jobs="$jobs $label"
  echo "Dienst $label"
done
# A previous 'stop' could have removed a plist even when bootout failed.
check_system() {
  report=$("$ctl" print system) || die "launchd nicht erreichbar."
  for found in $(printf '%s\n' "$report" | grep -Eo 'de\.zeitfarm\.client\.[0-9]+' | sort -u); do
    case " $jobs " in *" $found "*) ;; *) die "Nicht zugeordneter launchd-Eintrag $found. Keine Löschung." ;; esac
  done
}
check_reports() {
  for db in "$data"/usage/*.db; do
    [ ! -L "$db" ] || die "Link statt Datenbank: $db"
    [ -e "$db" ] || continue
    n=$("$sql" -init /dev/null -readonly "$db" 'SELECT count(*) FROM reports;') || die "Abrechnung nicht lesbar. Keine Löschung."
    admissions=$("$sql" -init /dev/null -readonly "$db" "SELECT count(*) FROM sqlite_master WHERE type='table' AND name='admissions'") || die "Datenbank nicht lesbar."
    if [ "$admissions" = 1 ]; then
      pending=$("$sql" -init /dev/null -readonly "$db" 'SELECT count(*) FROM admissions;') || die "Freigabeanfragen nicht lesbar."
      [ "$pending" = 0 ] || die "Offene Freigabeanfragen. Zuerst online abrechnen lassen."
    fi
    [ "$n" = 0 ] || die "Noch $n aktive oder unbestätigte Abrechnungen. Kind abmelden, Dienst online abrechnen lassen und erneut prüfen."
  done
}
check_system
check_reports
if [ "$mode" = --check ]; then
  echo "Nur geprüft. --purge entfernt diese lokale Installation für alle Konten. Separates Python und Serverdaten bleiben erhalten."
  exit 0
fi
for label in $jobs; do
  if "$ctl" print "system/$label" >/dev/null 2>&1; then
    "$ctl" bootout "system/$label" || die "Dienst konnte nicht gestoppt werden. Keine Löschung."
  fi
  count=0
  while "$ctl" print "system/$label" >/dev/null 2>&1; do
    [ "$count" -lt 15 ] || die "$label läuft noch. Keine Löschung."
    sleep 1
    count=$((count+1))
  done
done
check_system
if ps -axo command= | grep -F "$base/zf.py run " | grep -v 'grep -F' >/dev/null; then
  die "Ein Client läuft noch. Dateien bleiben erhalten."
fi
check_reports
for label in $jobs; do rm -f "$daemons/$label.plist"; done
app=/Applications/Zeitfarm.app
if [ -L "$app" ] && [ "$(readlink "$app")" = "$base/Zeitfarm.app" ]; then
  rm -f "$app"
fi
rm -rf "$data" "$base"
echo "Alle lokalen Zeitfarm-Konten und der Client sind entfernt. Gekoppelte Mac-Geräte im Elternportal separat widerrufen."
