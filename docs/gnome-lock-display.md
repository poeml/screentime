# Experimental GNOME 48 lock-screen information

Install screentime-gnome alongside the matching client packages. Log out
and back in, then run as the managed desktop user (not root):

    gnome-extensions enable zeitfarm@zeitfarm.de

The root client publishes minimal expiring display state in
/run/zeitfarm-display/<uid>.json. The extension only reads it. It cannot
grant access, unlock the session or replace GNOME authentication. The
existing native switch-user mechanism remains available. Ordinary locks
without a Zeitfarm denial retain the original GNOME appearance.

This is a first visual prototype, not a secure custom lock screen.
GNOME's clock container is an internal API; verify it on Debian 13.
The card is not visible while the monitor is powered off; existing
blanking behaviour is unchanged. No automatic unlock is attempted:
a positive eligibility hint is not a lease. Paused/unknown credit is
not displayed as zero. The extension does not alter PAM or dconf.

Test with a disposable child account: normal lock, no credit, parent
pause, network outage, new credit, switching users, multiple monitors,
extension disable, daemon restart and stale state. Verify that native
authentication and enforcement remain functional. To roll back, disable
the extension or remove screentime-gnome. Do not remove the client.

The display file contains no child name, credential or balance. It is
readable locally by other users; it is not an authorisation channel.
Use one managed client per local login. No automatic activation.
