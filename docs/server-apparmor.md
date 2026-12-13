# AppArmor: authority server

The shared screentime package ships /etc/apparmor.d/usr.bin.screentime-server
and uses dh_apparmor for the local include and profile reload. AppArmor is
optional. The profile attaches to /usr/bin/screentime-server, not to the
system-wide Python interpreter, the client, Mosquitto or Django.

New installations start in complain mode. No explicit deny rules are
shipped. Existing systemd sandbox restrictions remain in effect. An
administrator's changes to the profile are handled as Debian conffile
changes; do not overwrite a locally chosen enforce mode on upgrade.

After the profile is loaded, restart only the authority at a suitable
maintenance window to attach it to an already-running process. Verify:

    aa-status
    pid=$(systemctl show -p MainPID --value screentime-server)
    cat /proc/"$pid"/attr/current
    journalctl -k --since today | grep -F 'profile="/usr/bin/screentime-server"'

Expected process label: /usr/bin/screentime-server (complain).
If the profile was not loaded, check AppArmor availability and parser logs.
For a manual reload, use apparmor_parser -r -W -T
/etc/apparmor.d/usr.bin.screentime-server (one command on a single line).

Exercise normal operation, reconnects, SQLite migration, WAL checkpoint,
lease grants/returns, expiry, web RPCs, and service restart. Review the
observed access before changing policy. Custom database or TLS paths
belong in /etc/apparmor.d/local/usr.bin.screentime-server. Do not blindly
accept suggested rules or broaden access to all of /etc or /var/lib.

After validation, the administrator can explicitly run:

    aa-enforce /etc/apparmor.d/usr.bin.screentime-server

Return to observation if needed:

    aa-complain /etc/apparmor.d/usr.bin.screentime-server

Complain mode is observation, not an additional security boundary. The
initial policy has not been validated on every Debian configuration; do
not switch the production authority to enforce merely because the package
build succeeds.
