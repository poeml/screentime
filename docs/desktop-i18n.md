# Desktop localization

The client uses GNU gettext (domain `screentime`); English is the source and fallback language. German is the first translated catalogue. The Debian client package installs the compiled catalogue under `/usr/share/locale/de/LC_MESSAGES/`. Django translations remain independent.

Each configured Linux user has an independent catalogue. The client reads LC_ALL, LC_MESSAGES, LANG and LANGUAGE from that user's systemd user manager, not from root's environment. It retries every ten seconds outside the metering loop; a missing manager initially falls back to English, and a temporary lookup failure retains the last successful language. The user manager environment must reflect the desktop language. A custom configured notification title is preserved unless it matches a catalogue entry. The duration abbreviations h, min and s are shared by English and German.

## Acceptance checks on Debian / GNOME

- With a logged-in child, run `sudo systemctl --user --machine=CHILD@.host show-environment` and inspect the locale variables. Replace CHILD with the actual Linux login.
- Run the existing `screentime-client --notify-test` and `--notify-critical-test` commands as root, using the same configuration argument as the child's installed client unit.
- Repeat for German and English accounts on the same PC. Confirm the normal and critical notices, remaining time, credit change and pause/denial text.
- Test login after service start, missing user manager, unsupported language, network loss and a real expired balance. Confirm notifications do not change lock deadlines or usage.
- Verify language lookup also works inside the hardened installed systemd service. This requires a real Debian/GNOME host; unit tests mock the locale lookup.

Build validation: `msgfmt --check` is part of the Debian build. `PYTHONPATH=src:tests python3 -m unittest test_i18n` exercises the catalogue and per-user isolation when gettext is installed. The setup assistant uses the same gettext domain in its desktop user's
language; the web portal uses its own Django catalogue and parent preference.
