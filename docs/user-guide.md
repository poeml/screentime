# Getting started with Zeitfarm

[Ausführliche deutsche Anleitung](user-guide.de.md).
This is a family-testing release, not a certified tamper-proof parental
control system. You need a parent login from the operator or a family invitation
(no public self-registration), an ordinary non-admin account for each
child on Debian 13/GNOME 48, and independent administrator access.

## First sign-in and phone app

Visit https://zeitfarm.de/app/ (or your own HTTPS portal), sign in, choose
your language in Settings and create your family in My family if needed.
Add a child now or during device pairing. Each account starts at zero.

On iPhone/iPad, open the portal in Safari, use Share (possibly under the
menu), Add to Home Screen, Open as Web App if offered, and Add. Open the
new icon and sign in again if required. On Android/Chrome, use Add to Home
screen or Install app if offered. The manifest provides standalone display with mobile tabs, PNG
icons and a network-only worker with a public offline notice. No account data
are cached, and offline bookings and parent push are absent. The Help page
is also available before sign-in at https://zeitfarm.de/app/help/.

For Face ID, long-press the installed icon and check whether iOS actually
offers Require Face ID for that web app. If offered, enable and test it,
including access through Safari. Apple documents locking apps generally,
not universal PWA support. For session protection, use Settings → Sign-in &
security to create a passkey after confirming your password. Sign in with it
next time; your device verifies you. Sign-ins last 12 hours or 30 days by
explicit choice. Remove a lost passkey and sign out on all devices separately. Use a protected parent phone with a private device
passcode, do not hand an unlocked authenticated phone to a child, and sign
out when needed. Password autofill biometrics do not protect an existing
session. See [Apple's app-lock guide](https://support.apple.com/guide/iphone/iph00f208d05/ios)
and [web-app limitations](https://intercom.help/progressier/en/articles/11649686-can-you-use-require-face-id-to-limit-access-to-an-installed-pwa-on-ios).

## Install and pair

On the child's Debian 13 computer, [configure APT](setup.md#1-package-repository)
if needed, then install `sudo apt install screentime-setup`. Open Zeitfarm
Setup as a desktop user, authenticate as administrator, choose the child's
existing Linux login and activation mode. Connect only leaves the service
stopped; activate screen time limits now enables locking and starts the
service; test mode charges actual credit but does not lock. Leave the GNOME
display enabled unless unwanted.

Start pairing and compare the prominent six-digit code on the computer with
the parent page opened via the QR code. Alternatively enter that code under
Devices / Connect a new computer. Choose or create the child, optionally
select the existing physical device, compare and confirm. Check the setup
result: service active and locking configured, not test mode. The request
expires after ten minutes; stopping the local wait is not server-side
revocation.

For SSH/headless enrollment, install only screentime-client:

    sudo apt install screentime-client
    sudo screentime-pair --qr --user johan --start --enforce

Open the printed HTTPS URL on the parent's own device and compare the code.
Or issue a long enrollment code for a device/child in Devices and use:

    sudo screentime-pair --user johan --start --enforce

The long code is prompted without echo and expires after fifteen minutes.
Without --start the service remains stopped; without --enforce the CLI
configures test mode. --no-gnome opts out of the display; --url selects a
self-hosted portal. GNOME settings are applied for the specified login,
including offline accounts; actual extension loading may need a new login.

## Test, then use

Keep independent administrator access. Test a zero-credit login, add five
minutes and press Book, authenticate normally on the child's computer,
wait for warnings and actual locking, then grant time again. Test pause,
resume, unlimited mode and returning to limited use. The portal does not
automatically unlock a device. A running service is not proof of enforcement.

After waking the computer, Zeitfarm reconnects to check the child's time.
Linux can accept a password even if screen time is blocked. In that case
the session locks again immediately. The GNOME extension explains why on
the clock and password pages. The ten-second countdown applies only to
the details. The short reason remains visible. Once time is available,
the child can unlock normally. Log out of GNOME and sign in again after
upgrading the extension.

In the overview combine +/- five, fifteen or thirty minutes and Book;
Discard clears an unbooked draft. Reset requires confirmation and leaves
history. Suspend usage preserves credit; adding credit does not resume a
pause. Unlimited preserves paid credit, and suspension still wins. Use the
same child for every computer: ten minutes on two computers at once
cost ten minutes in total. Both device rows show ten minutes. Only the
overlap counts once. There is no nightly reset; automatic daily refill is optional.

Changes that withdraw existing grants may be pending until devices return
them or their deadlines expire. Offline devices cannot obtain new grants.
The normal 15-minute block may have up to 20 minutes remaining after a
renewal; free blocks are capped at five minutes plus renewal overlap.
The countdown is an estimate; stale/unavailable data are marked. Do not
book the same credit again if a response was lost: retry the same request
or check the balance. Unused time can be corrected after reconnect.

Under Devices revoke only the intended child's access to a shared machine.
My family allows permanent child retirement with explicit confirmation;
failed revocations are retryable, and history and Linux accounts remain.
It is not data erasure. In Setup, edit the existing pairing to change
activation mode or remove it locally; verify server revocation separately.
For diagnostics use the status overview and
`journalctl -u 'screentime-client*' -n 50 --no-pager`. Never share private
keys or pairing codes. See [graphical setup](graphical-setup.md) and
[GNOME display](gnome-lock-display.md) for troubleshooting.

### Optional app protection

Settings / Sign-in & security enables an additional passkey gate for this
session only, off by default. Choose a 1/5/15/30-minute absolute verification
window, or a return-to-app option with a one-minute server fallback. Browser
background detection is best effort. Lock manually from the menu. Optionally
confirm unlimited usage for the specific child and repeat the action. Sign-out
ends the protected session. Other sessions are unchanged; this is not an OS
app lock.

### Inviting another parent

Open My family / Invite another person. Confirm your password and share the
single-use 24-hour link privately. The recipient checks the invitation and
creates a personal account or signs into an existing one. Both manage the
same child accounts and devices. Only family administrators may invite and
remove other members; optionally grant that role on invitation. Existing
members retain administrator rights on upgrade. Revoke unused links or remove
members under My family. Removing membership leaves the account and credits
intact. The last active administrator cannot be removed through the portal.
The first family administrator still needs operator provisioning; no public signup.


### Parent roles and booking attribution

Family administrators can change a member's role in My family, confirming
their own current password. At least one active administrator must remain.
Demotion revokes that administrator's outstanding invitations. Ordinary
parents and administrators retain the same rights over children, time and
devices; the role governs membership administration only.

New portal bookings and permission changes display the parent's name
(full name or username) in history. The name is captured before sending
the operation to the authority, retained after membership removal, and
matched only to confirmed authority entries by operation ID and child.
Retries retain the original name. Historical entries without a captured
name and automatic usage entries are not assigned a guessed actor.
Upgrade the authority and web package together; the portal migration
0010 adds attribution metadata without changing balances or reservations.


### Daily refill

In each child’s account overview, open Daily refill and enter a minimum balance in minutes. Enter 0 to disable it. The server tops up to this minimum once per calendar day (Europe/Berlin); higher balances are preserved. For a 60-minute target, 15 minutes become 60 and 80 remain 80. Changing the target after today’s check takes effect on the next local day. Missed days do not accumulate. When first enabled, the next server processing pass applies the refill if the day has not already been processed.

### Daily downtime and history

Choose minutes in five-minute steps. Existing off-grid minutes remain selectable.

In the child’s account overview, enable Daily downtime and choose the start
and end (Europe/Berlin), for example 22:00–08:00. Downtime takes precedence
over unlimited use and does not consume credit. When the deadline is known in time, the client warns five minutes and one
minute beforehand. In enforcement mode it requests a lock at the start.
After the end the child
can use the computer again subject to the normal account rules. Disabling
downtime preserves the configured times. To enable or change the schedule, pause usage if necessary, wait for outstanding grants to close, save the change and resume usage.
Update server and clients together, and sign out and back in once to reload
the GNOME extension.

The full history for a child shows 20 events per page, with links to older
and newer entries. The overall history preview remains at 10 per child.

If CSRF verification fails, reopen the dashboard and check history before booking again.
