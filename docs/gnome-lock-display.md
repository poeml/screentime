# GNOME 48 lock-screen information

The client recommends screentime-gnome, so ordinary APT installations
include the extension without pulling in GNOME Shell on other desktops.
New pairings enable it for the child's Linux account by default when GNOME
and the extension are installed. Opt out in Zeitfarm Setup or pass
--no-gnome to screentime-pair. Existing pairings offer Enable/Disable;
package upgrades do not rewrite existing user preferences. A login or a logout/login may be needed for
GNOME to load a newly installed extension. Alternatively, as the managed
 desktop user (not root), run:

    gnome-extensions enable zeitfarm@zeitfarm.de

The root client publishes minimal expiring display state in
/run/zeitfarm-display/<uid>.json. The extension only reads it. It cannot
grant access, unlock the session or replace GNOME authentication. The
existing native switch-user mechanism remains available. Ordinary locks
without a Zeitfarm denial retain the original GNOME appearance.

This is a standard visual feature on GNOME 48, not a secure custom lock screen.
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
Use one managed client per local login. Activation is scoped to new pairings
and explicit changes in Setup; no global GNOME defaults are modified.

## Notifications after a lock

Denial notices are normal-urgency transient hints rather than persistent
critical notifications. This avoids saving an obsolete "time is up" message
in the notification history across unlock. A short asynchronous delay allows
an already queued eligibility or grant response to supersede the hint before
it is sent. The native lock request and its deadline are unchanged. Urgent
pre-expiry warnings remain critical. Notification presentation and expiration
are ultimately controlled by the desktop; old notifications created by older
client versions may need to be dismissed once.

## Daily downtime

The client writes the state `downtime` to the expiring display file when
scheduled downtime causes the lock. The extension distinguishes this from
a manual pause. If the correct state is present but no message appears after
an extension upgrade, sign out of GNOME and sign in again to reload it.
