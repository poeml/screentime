# Desktop localization

The client uses GNU gettext (domain `screentime`); English is the source and fallback language. German is the first translated catalogue. The Debian client package installs the compiled catalogue under `/usr/share/locale/de/LC_MESSAGES/`. Django translations remain independent.

Each configured Linux user has an independent catalogue. The client reads LC_ALL, LC_MESSAGES, LANG and LANGUAGE from that user's systemd user manager, not from root's environment. Since 0.7.2-19, the existing logind monitor triggers a background lookup when an active, unlocked graphical session becomes available. The language is cached, refreshed after five minutes while the session remains active, and retried after 30 seconds if unavailable. No lookups run for absent, locked, inactive or unknown sessions. Local systemctl transport connects only to the existing `/run/user/UID/systemd/private` socket, with the target user's UID/GID and no supplementary groups or PAM session. The old `--machine=USER@.host` transport could start an entire user manager for a logged-out account; do not use it for passive observation. A missing manager initially falls back to English, and a temporary lookup failure retains the last successful language. The lookup is asynchronous and must never delay a lock or lease, so an initial notification may use the cached or fallback language before the first successful lookup. The user manager environment must reflect the desktop language. A custom configured notification title is preserved unless it matches a catalogue entry. The duration abbreviations h, min and s are shared by English and German.

## Acceptance checks on Debian / GNOME

- In the already logged-in child's desktop terminal, run `systemctl --user show-environment | grep -E '^(LANG|LANGUAGE|LC_ALL|LC_MESSAGES)='`. Do not use the machine transport or open an extra PAM session for an offline account.
- With a managed child logged out and lingering disabled, observe `journalctl -u user@UID.service --since now -f` on the test host for several minutes. The running Zeitfarm client must not start this unit. Repeat after logout, lock/unlock and suspend/resume. Do not enable lingering to conceal repeated user-manager starts.
- Run the existing `screentime-client --notify-test` and `--notify-critical-test` commands as root, using the same configuration argument as the child's installed client unit.
- Repeat for German and English accounts on the same PC. Confirm the normal and critical notices, remaining time, credit change and pause/denial text.
- Test login after service start, missing user manager, unsupported language, network loss and a real expired balance. Confirm notifications do not change lock deadlines or usage.
- Verify language lookup also works inside the hardened installed systemd service. This requires a real Debian/GNOME host; unit tests mock the locale lookup.

Build validation: `msgfmt --check` is part of the Debian build. `PYTHONPATH=src:tests python3 -m unittest test_i18n` exercises the catalogue and per-user isolation when gettext is installed, as well as absent/wrong-owner socket handling, local transport and session-gated refresh. The setup assistant uses the same gettext domain in its desktop user's
language; the web portal uses its own Django catalogue and parent preference.
