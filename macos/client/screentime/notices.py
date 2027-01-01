# SPDX-License-Identifier: GPL-3.0-or-later
"""One native alert per account at a time. Never participate in authorisation."""
import asyncio
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import time

from . import wire

APP = Path(__file__).with_name("Zeitfarm Hinweise.app")
BIN = APP / "Contents/MacOS/Hinweise"
log = logging.getLogger("zeitfarm.notices")

# The original meter runs with NullTranslations. Only copy fixed phrases and
# numeric durations to the GUI. No server strings, account or device names.
_D = r"([0-9]+ (?:h|min|s|minutes?|seconds?)(?: [0-9]+ (?:min|s))*)"
_TRANSLATIONS = (
    (r"Your parents are pausing screen time in ([0-5]:[0-5][0-9])\.",
     "Deine Eltern pausieren deine Bildschirmzeit in {}."),
    (r"Save your work\.", "Speichere jetzt."),
    (r"You keep your remaining credit\.", "Dein Restguthaben bleibt erhalten."),
    (r"The planned pause was cancelled\.", "Die geplante Pause wurde aufgehoben."),
    (rf"Screen time available: {_D}\.", "Du hast noch {} Bildschirmzeit."),
    (rf"Only {_D} of screen time left\.", "Nur noch {} Bildschirmzeit."),
    (rf"Screen time remaining: {_D}\.", "Noch {} Bildschirmzeit."),
    (rf"Your daily downtime begins in {_D}\.", "Deine Auszeit beginnt in {}."),
    (rf"You received {_D} of screen time\.", "Du hast {} dazubekommen."),
    (rf"Account balance: {_D}\.", "Guthaben: {}."),
    (r"Screen time is currently unlimited\.", "Deine Bildschirmzeit ist unbegrenzt."),
    (r"The screen time limit is active again\.", "Das Zeitlimit gilt wieder."),
    (r"Screen time has been enabled again\.", "Deine Bildschirmzeit ist wieder freigegeben."),
    (r"Usage is still suspended\.", "Die Pause gilt weiterhin."),
    (r"Your screen time is almost up\.", "Deine Bildschirmzeit ist gleich um."),
    (r"The screen will lock shortly\.", "Der Bildschirm wird gleich gesperrt."),
    (r"The screen may lock in a few seconds unless more time is confirmed\.",
     "Ohne neue Freigabe sperrt sich der Bildschirm in wenigen Sekunden."),
)
_UNITS = {"minute": "Minute", "minutes": "Minuten", "second": "Sekunde", "seconds": "Sekunden"}


def wording(body):
    german = []
    if not isinstance(body, str) or not 1 <= len(body) <= 256:
        return None
    for part in re.split(r"(?<=\.) ", body):
        for pattern, translated in _TRANSLATIONS:
            match = re.fullmatch(pattern, part)
            if match:
                args = [" ".join(_UNITS.get(w, w) for w in duration.split())
                        for duration in match.groups()]
                german.append(translated.format(*args))
                break
        else:
            return None
    return " ".join(german), body


def reason_text(reason):
    if reason == wire.DOWNTIME:
        return ("Jetzt ist Auszeit. Dein Guthaben bleibt erhalten.",
                "Downtime has started. You keep your remaining screen time.")
    if reason in (wire.PAUSED, "parent changed screen time"):
        return ("Deine Bildschirmzeit ist pausiert.", "Your screen time is paused.")
    if reason in (wire.NO_CREDIT, wire.TIME_UP, "no time left"):
        return ("Deine Bildschirmzeit ist aufgebraucht.", "You are out of screen time.")
    if reason in (wire.PENDING, "waiting for usage settlement", "replacement grant not confirmed"):
        return ("Dein Zeitkonto wird aktualisiert. Versuch es gleich noch einmal.",
                "Your time account is being updated. Try again shortly.")
    if reason in ("authorisation unavailable", "no answer to the first hello in 30s"):
        return ("Zeitfarm erhält keine Antwort. Prüfe das WLAN und versuche es erneut.",
                "No reply from Zeitfarm. Check Wi-Fi and try again.")
    return ("Zeitfarm kann gerade keine weitere Zeit bestätigen.",
            "Zeitfarm cannot confirm more time right now.")


def send(uid, kind, texts, started):
    # Drop a stale frame, in particular after wake, logout or fast user switch.
    owner = os.stat("/dev/console").st_uid
    if owner != uid and not (kind == "denied" and owner == 0):
        return
    if not 0 <= time.time() - started <= 8:
        return
    raw = json.dumps(dict(at=started, kind=kind, de=texts[0], en=texts[1]),
                     ensure_ascii=False).encode("utf-8")
    if len(raw) > 2048:
        return
    # No user-controlled output, paths, or shell. The child's process can
    # only report a diagnostic exit code. The monitor never waits for it.
    result = subprocess.run(
        ["/bin/launchctl", "asuser", str(uid), "/usr/bin/sudo", "-n", "-H",
         "-u", "#" + str(uid), "--", str(BIN), "--pipe"],
        input=raw, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=22, cwd="/", close_fds=True)
    label = {0: "accepted", 10: "permission denied", 11: "authorization failed",
             12: "delivery failed", 13: "stale or inactive", 14: "invalid input",
             15: "timeout", 16: "alerts disabled", 17: "bundle registration failed"}
    log.log(logging.INFO if result.returncode == 0 else logging.WARNING,
            "Notice %s: %s (%s)", kind, label.get(result.returncode, "helper failed"),
            result.returncode)


class Notices:
    """Bounded latest-state queue on the meter loop, with a separate worker."""
    def __init__(self, uid, banner=None):
        self.banner = banner
        self.uid = uid
        self.pending = None
        self.worker = None
        self.closed = False

    def notify(self, title, body):
        self._text("update", body)

    def urgent(self, title, body):
        self._text("warning", body)

    def _text(self, kind, body):
        try:
            texts = wording(body)
            if texts:
                if self.banner:
                    self.pending = None
                    if kind == "warning" or "almost up" in body or "few seconds" in body:
                        kind = "urgent"
                    elif "downtime" in body or "Only " in body:
                        kind = "warning"
                    self.banner(kind, texts)
                else:
                    self.enqueue(kind, texts)
            else:
                log.warning("Notice: unsupported message format")
        except Exception:
            log.exception("Notice formatting failed")

    def denied(self, reason):
        self.enqueue("denied", reason_text(reason))

    def enqueue(self, kind, texts):
        if self.closed:
            return
        try:
            self.pending = (kind, texts, time.time())
            if self.worker is None or self.worker.done():
                self.worker = asyncio.create_task(self.drain())
        except Exception:
            log.exception("Notice scheduling failed")

    async def drain(self):
        while self.pending is not None and not self.closed:
            # Merge the entry notice and a threshold crossed at the same tick.
            await asyncio.sleep(.15)
            if self.closed:
                return
            # Let the normal macOS lock transition complete before posting.
            # A newer credit/resume event may supersede this in the meantime.
            if self.pending and self.pending[0] == "denied":
                await asyncio.sleep(.85)
                if self.closed:
                    return
            if self.pending is None:
                return
            item, self.pending = self.pending, None
            try:
                await asyncio.to_thread(send, self.uid, *item)
            except Exception:
                log.exception("Notice delivery failed")

    def close(self):
        self.closed = True
        self.pending = None
        if self.worker is not None:
            self.worker.cancel()
