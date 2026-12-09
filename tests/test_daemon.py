"""The client's loop: what it must never conclude from a failed lookup.

The session it charges has to be found through logind.  When that lookup
fails, the honest answer is "I don't know right now" -- not "the child is
gone".  The difference matters: the second answer tells the server to settle
the block and stops the clock, which is a way out of being measured.
"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from screentime import daemon, enforce, logind


class Stop(Exception):
    """Raised by the fake clock to break out of the forever-loop."""


class DaemonTest(unittest.TestCase):
    def config(self, user="ada"):
        handle = tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False)
        handle.write(
            f'[client]\nchild="ada"\ndevice="laptop"\nuser="{user}"\n'
            '[broker]\nhost="broker.example.org"\n'
        )
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        return handle.name

    def run_loop(self, answers, sleeps=2, patch=(), deny=False):
        """Drive ``client_main`` for a few turns with a scripted logind."""
        said = []
        turns = iter(answers)

        def active_session(user):
            answer = next(turns)
            if isinstance(answer, Exception):
                raise answer
            return answer

        class FakeClient:
            session = "3"
            locked = False

            def __init__(self, *args, **kwargs):
                said.append("new")

            def tick(self):
                said.append("tick")
                if deny:
                    self.locked = True

            def goodbye(self):
                said.append("goodbye")

            def on_message(self, *args):
                pass

        class FakeLink:
            def __init__(self, *args, **kwargs):
                pass

            def connect(self):
                pass

            def loop_start(self):
                pass

            def subscribe(self, topic, handler):
                pass

            def stop(self):
                said.append("stop")

        slept = []
        now = [0.0]

        def sleep(seconds):
            slept.append(seconds)
            now[0] += seconds
            if len(slept) >= sleeps:
                raise Stop()

        class Patches:
            def __init__(self):
                self.saved = []

            def set(self, owner, name, value):
                self.saved.append((owner, name, getattr(owner, name)))
                setattr(owner, name, value)

            def restore(self):
                for owner, name, value in reversed(self.saved):
                    setattr(owner, name, value)

        patches = Patches()
        patches.set(enforce, "active_session", active_session)
        patches.set(daemon, "Client", FakeClient)
        patches.set(daemon, "MqttLink", FakeLink)
        patches.set(daemon, "desktop_notifier", lambda user: None)
        patches.set(daemon.signal, "signal", lambda *args: None)
        patches.set(daemon.time, "sleep", sleep)
        patches.set(daemon.SystemClock, "boottime", lambda self: now[0])
        for owner, name, value in patch:
            patches.set(owner, name, value)
        try:
            with self.assertRaises(Stop):
                daemon.client_main(["--config", self.config()])
        finally:
            patches.restore()
        return said, slept

    def test_a_failed_lookup_does_not_end_the_session(self):
        session = SimpleNamespace(id="3", user="ada")
        said, _ = self.run_loop([session, logind.LogindError("logind is gone")])
        self.assertIn("new", said)
        self.assertNotIn("goodbye", said, "an unreadable logind is not a logout")
        # The clock kept running: the client was asked to tick again.
        self.assertGreaterEqual(said.count("tick"), 2)

    def test_a_failed_lookup_is_reported_once_with_what_it_means(self):
        session = SimpleNamespace(id="3", user="ada")
        with self.assertLogs("screentime", level="WARNING") as logs:
            self.run_loop([session, logind.LogindError("logind is gone")])
        text = " ".join(logs.output)
        self.assertIn("cannot read logind", text)
        self.assertIn("logind is gone", text)

    def test_a_vanished_session_still_says_goodbye(self):
        # The ordinary case must keep working: logind answered, and the answer
        # was that nobody is logged in.
        session = SimpleNamespace(id="3", user="ada")
        said, _ = self.run_loop([session, None])
        self.assertIn("goodbye", said)


    def test_denied_dry_run_closes_link_and_backs_off(self):
        session = SimpleNamespace(id="3", user="ada")
        said, _ = self.run_loop([session] * 35, sleeps=35, deny=True)
        self.assertEqual(said.count("new"), 2)
        self.assertEqual(said.count("stop"), 2)

    def test_new_session_does_not_inherit_dry_run_backoff(self):
        one = SimpleNamespace(id="3", user="ada")
        two = SimpleNamespace(id="4", user="ada")
        said, _ = self.run_loop([one, None, two], sleeps=3, deny=True)
        self.assertEqual(said.count("new"), 2)
        self.assertEqual(said.count("stop"), 2)


class ActiveSessionTest(unittest.TestCase):
    def test_unreadable_logind_is_raised_not_swallowed(self):
        saved = logind.sessions
        logind.sessions = lambda: (_ for _ in ()).throw(logind.LogindError("boom"))
        try:
            with self.assertRaises(logind.LogindError):
                enforce.active_session("ada")
        finally:
            logind.sessions = saved


class MessageTest(unittest.TestCase):
    def test_a_killed_loginctl_names_the_signal(self):
        import subprocess

        saved = subprocess.run
        subprocess.run = lambda *a, **k: SimpleNamespace(
            returncode=-15, stdout="", stderr=""
        )
        try:
            with self.assertRaises(logind.LogindError) as caught:
                logind.list_session_ids()
        finally:
            subprocess.run = saved
        text = str(caught.exception)
        self.assertIn("SIGTERM", text)
        self.assertNotIn("(-15)", text)

    def test_a_failing_loginctl_without_stderr_has_no_dangling_colon(self):
        import subprocess

        saved = subprocess.run
        subprocess.run = lambda *a, **k: SimpleNamespace(
            returncode=1, stdout="", stderr=""
        )
        try:
            with self.assertRaises(logind.LogindError) as caught:
                logind.list_session_ids()
        finally:
            subprocess.run = saved
        self.assertFalse(str(caught.exception).rstrip().endswith(":"))
