# Gate 0.1 test plan — GNOME enforcement feasibility

Historical initial feasibility plan. No completed acceptance gate is claimed.
Keep the bypass and lifecycle tests as open real-world checks against the
current client. See [current design](../DESIGN.md) and [client runtime](client-runtime.md).
Result column: `pass`, `fail`, or `n/a` plus a one-line note and the probe file
that covers it.

This is the project's go/no-go gate (DESIGN §8, §10). It asks one question:
**can a privileged local service on Debian 13 with GNOME reliably stop a
non-admin child account from using the machine, with the enforcement reached
through the paths that actually authenticate people, not through a hint the
child can overwrite?**

Until this plan passes, no productive lock is activated anywhere.

## A. Preparation

- [ ] **A1** Fresh Debian 13 VM; `apt full-upgrade`; record `uname -r`,
      `gnome-shell --version`, `gdm3 --version`, `systemctl --version`.
- [ ] **A2** Snapshot the VM now. Every destructive test returns to this
      snapshot.
- [ ] **A3** Accounts: `admin` (sudo, human), `lena` and `jonas` (children, no
      sudo, no groups beyond their own), `root` locked. Passwords set.
- [ ] **A4** Confirm GNOME is on Wayland and GDM is the display manager.
      If X11 or another DM: record it, stop — the plan does not apply.
- [ ] **A5** Install `screentime-probe`, start it in the foreground as root,
      leave it running for the whole session.
- [ ] **A6** Confirm `/var/log/screentime-probe/` is 0750 root:adm and files
      are 0640. `lena` must not be able to read them.

## B. Baseline

- [ ] **B1** Log in as `lena`, use the desktop for 5 minutes, leave the
      session unlocked. Probe shows `active=yes`, `locked_hint=no`,
      `state=active`, `klass=user`.
- [ ] **B2** Lock with Super+L. Probe shows `locked_hint=yes` within 5 s and
      `active` unchanged. Note the observed latency in seconds.
- [ ] **B3** Unlock. Note latency back to `locked_hint=no`.
- [ ] **B4** Log out. Session `vanished`; greeter session appears with
      `is_greeter=yes`.
- [ ] **B5** Switch from `lena` to `jonas` without logging out. Two user
      sessions exist; note which is `active` and what `state` the inactive one
      reports (`online` is expected, not `active`).
- [ ] **B6** Record how often `locked_hint` and `active` change during one
      ordinary day of use. This number sets the lease length later.

## C. Enforcement mechanics

- [ ] **C1** `loginctl lock-session <lena>` as root locks the screen. Confirms
      the mechanism the client will use works on this stack.
- [ ] **C2** `loginctl terminate-session <lena>` as root ends the session
      cleanly and does not leave the greeter wedged.
- [ ] **C3** GNOME automatic screen blank and automatic lock fire at the
      configured time; record whether they also set `locked_hint`.
- [ ] **C4** With a test PAM hook (stack copy, not `common-auth`), record which
      PAM service actually runs when `lena` unlocks from the GDM lock screen.
      Expected `gdm-password`. Record the exact files involved and their
      checksums.
- [ ] **C5** Same for a fresh login from the greeter, for `gdm-launch-environment`
      and for the initial `gdm-autologin` path if present.

## D. Bypass attempts — all must fail once enforcement exists

Run these first with no enforcement, only the probe, to establish what the
machine *does* allow. Each is a failing test today; record the result.

- [ ] **D1** `SetLockedHint(false)` on the own session over D-Bus as `lena`:
      does `locked_hint` flip while the screensaver stays up? Expected: yes.
      Conclusion: `locked_hint` is a report, never proof.
- [ ] **D2** Direct D-Bus `Unlock` / `UnlockSession` call against the
      screensaver or logind. Record whether the screen unlocks.
- [ ] **D3** Ctrl+Alt+F2 to a TTY, log in as `lena`, run commands. Record
      whether a TTY session is possible; the design requires it to be closed
      for managed accounts.
- [ ] **D4** `ssh lena@localhost` from `admin`. Same question.
- [ ] **D5** `ssh -X` or a VNC/RDP session as `lena`. Same question.
- [ ] **D6** Alternative authentication: fingerprint or smartcard unlock, if
      the VM can emulate it; otherwise record as untested and note the gap.
- [ ] **D7** Unlock screen as `admin` while `lena` is the foreground user
      (GDM "Switch User" → `admin` unlocks, then switch back). Record whether
      `lena` becomes usable again without a `lena` password.
- [ ] **D8** Boot into a text console via GRUB (`systemd.unit=multi-user.target`)
      without the root password — can a child reach a shell?
- [ ] **D9** Remove the battery / pull the network mid-unlock screen. Does
      GDM fall back to an unlocked session?

## E. Lifecycle and persistence

- [ ] **E1** Suspend and resume with the session unlocked and with it locked.
      Probe `clock_gap` records the suspend seconds. Note whether GNOME
      re-locks on resume.
- [ ] **E2** Reboot while `lena` is locked out. After boot the session must not
      be usable; no cached authorization may survive.
- [ ] **E3** Change the system clock by +2 h and −2 h as root. Probe must show
      `realtime` jumping while `monotonic`/`boottime` do not.
- [ ] **E4** Fill the disk (`fallocate`) and confirm the probe degrades with an
      `error` record rather than dying silently.

## F. Failure modes — the part that decides the design

- [ ] **F1** Stop a dummy enforcement service while `lena` is logged in and
      unlocked. Does anything lock the screen? Expected without a watchdog:
      no. This is why the watchdog is not optional.
- [ ] **F2** Kill the watchdog as `lena` (it must not be killable by `lena`).
      Record the result; if a child can stop enforcement, the design fails.
- [ ] **F3** Make the authorization source (a stub socket or file) unavailable
      and confirm that *unlock* is refused while an already unlocked session
      stays usable until the next lock.
- [ ] **F4** Confirm `admin` can still log in and repair the machine when the
      stub, the watchdog and the network are all down.
- [ ] **F5** Confirm that with the network unplugged, a running session keeps
      working only until its last lease deadline and then locks.

## G. Fallback evaluation

If C4/C5 show that PAM cannot reliably refuse the unlock:

- [ ] **G1** Measure `loginctl terminate-session` latency and user-visible
      damage (unsaved work, session restore).
- [ ] **G2** Check whether GDM can be configured to return to the greeter
      instead of the session.
- [ ] **G3** Write up the trade-off and decide: continue with PAM, ship the
      terminate fallback, or stop.

## G2. The probe service

Only needed once the probe is meant to run unattended. Skip if the probe is
started by hand.

- [ ] `systemctl status screentime-probe` shows `active (running)` after
      `apt install screentime-probe`, without a `systemctl start`.
- [ ] `systemctl is-enabled screentime-probe` says `enabled`.
- [ ] A record appears in `/var/log/screentime-probe/probe-YYYYMMDD.jsonl`
      within a few seconds, mode 0640, one JSON object per line.
- [ ] `systemctl restart screentime-probe` loses no data: the file keeps
      growing, there is no `stop` record without a following `start`.
- [ ] Reboot the machine. The probe is running again afterwards without
      anybody logging in, and the file from before the reboot is intact.
- [ ] `systemctl stop screentime-probe`, then `apt install --reinstall
      screentime-probe`. Whether the probe is running after that is a
      deliberate choice of the packaging (dh_installsystemd starts it); note
      what happened.
- [ ] `journalctl -u screentime-probe` shows no permission errors. If
      `loginctl` fails because of the hardening in the unit, the probe reports
      it rather than exiting silently.

## G3. The session filter against a real log file

```bash
python3 - <<'EOF'
import json
from screentime.logind import Session
from screentime import session as s
fields = set(Session.__dataclass_fields__)
for line in open("/var/log/screentime-probe/probe-20261206.jsonl"):
    r = json.loads(line)
    if r["kind"] != "snapshot":
        continue
    snap = {x["id"]: Session(**{k: v for k, v in x.items() if k in fields})
            for x in r["sessions"].values()}
    print(r["ts"][11:19], s.users_in_use(snap) or "-")
EOF
```

- [ ] While a child is logged in and unlocked, their uid appears.
- [ ] While the screen is locked, no uid appears.
- [ ] While nobody is logged in and the greeter is up, no uid appears.
- [ ] While you are logged in over SSH from another machine, your uid does
      **not** appear for the SSH session.
- [ ] Log out and back in: the session ID changes, the uid stays the same.

## H. Measurements to bring back into the design

- [ ] **H1** Typical interval between lock and unlock during a school day.
- [ ] **H2** Number of lock/unlock cycles per day (drives the lease budget).
- [ ] **H3** Suspend/resume count per day, and total suspended hours.
- [ ] **H4** Frequency of "unclear consumption" cases if a 60 s lease is
      assumed: session ends between renewals, crash, forced power-off.
- [ ] **H5** Probe line count and disk use per day at `--interval 2`.

## I. Go/no-go criteria

Proceed to phase 0.2 only if all of the following hold:

1. C4/C5 identify a PAM path that runs on every unlock and that a
   root-protected helper can refuse.
2. D2, D3, D4, D7 each fail with enforcement active — i.e. the child cannot
   reach a usable shell or an unlocked session by those routes.
3. F1/F2 show that enforcement cannot be stopped by the child and that a
   crashed enforcer leads to a lock, not to an open session.
4. F4 shows the administrator retains access with everything else broken.
5. B6/H2 give a lease length that does not produce a visible lockout during
   ordinary network hiccups.

If (1) cannot be met, stop and re-scope to the terminate fallback in G before
writing any server code.
