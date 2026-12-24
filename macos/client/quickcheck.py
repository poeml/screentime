# SPDX-License-Identifier: GPL-3.0-or-later
"""One-shot diagnostic in the active GUI account, without enrollment."""
import os
from pathlib import Path
import platform
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from screentime import mac


def main():
    uid = os.getuid()
    if sys.platform != "darwin" or uid < 501 or os.geteuid() != uid:
        raise SystemExit("Das aktive lokale Standardkonto verwenden.")
    print("macOS", platform.mac_ver()[0], platform.machine())
    clock = mac.Clock()
    mac.read_boot_id()
    print("Zeitmessung aktiv", round(clock.boottime()), round(clock.monotonic()))
    sid = mac.console(uid, strict=True)
    if sid is None:
        raise SystemExit("Der Bildschirm muss entsperrt und das Testkonto im Vordergrund sein.")
    print("Aktive Sitzung", sid)
    print("Bitte Arbeit sichern und das Passwort zum Entsperren bereithalten.")
    if input("Bildschirm jetzt einmal sperren? [ja/Nein] ").strip().lower() != "ja":
        print("Kein Sperrversuch.")
        return
    mac.lock_screen(uid, sid, strict=True)
    print("Sperre oder Benutzerwechsel erkannt. Bitte prüfen, ob macOS eine Entsperrung verlangt hat.")
    print("Kein Dienst gestartet. Beim Beenden wird die temporäre Laufzeit entfernt.")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as exc:
        raise SystemExit(f"Test abgebrochen. {Path(exc.cmd[0]).name} meldet Exitcode {exc.returncode}.") from None
    except subprocess.TimeoutExpired as exc:
        raise SystemExit(f"Zeitüberschreitung bei {Path(exc.cmd[0]).name}.") from None
    except (OSError, ValueError, RuntimeError) as exc:
        raise SystemExit(f"Test abgebrochen. {exc}") from None
