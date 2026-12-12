# Experimental GNOME 48 lock-screen information

Install screentime-gnome alongside the matching client packages. In Zeitfarm
Setup, enable the GNOME lock screen display for the child's paired Linux
account. New graphical pairings select this option by default. Existing
pairings offer Enable/Disable. A login or a logout/login may be needed for
GNOME to load a newly installed extension. Alternatively, as the managed
 desktop user (not root), run:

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
not displayed as zero. The extension does not alter PAM or dconf itself. The setup helper changes
only its UUID in the target user's enabled/disabled extension lists, running
Gio as that user. It uses their session bus if available and a temporary
private bus otherwise. Other extensions, the global extension switch and
administrator lockdown remain untouched. The displayed status reflects
settings, not proof that GNOME has successfully loaded the extension.

Test with a disposable child account: normal lock, no credit, parent
pause, network outage, new credit, switching users, multiple monitors,
extension disable, daemon restart and stale state. Verify that native
authentication and enforcement remain functional. To roll back, disable
the extension or remove screentime-gnome. Do not remove the client.

The display file contains no child name, credential or balance. It is
readable locally by other users; it is not an authorisation channel.
Use one managed client per local login. No automatic activation outside the graphical pairing option.

## Notifications after a lock

Denial notices are normal-urgency transient hints rather than persistent
critical notifications. This avoids saving an obsolete "time is up" message
in the notification history across unlock. A short asynchronous delay allows
an already queued eligibility or grant response to supersede the hint before
it is sent. The native lock request and its deadline are unchanged. Urgent
pre-expiry warnings remain critical. Notification presentation and expiration
are ultimately controlled by the desktop; old notifications created by older
client versions may need to be dismissed once.
