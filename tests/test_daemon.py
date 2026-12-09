"""Legacy diagnostic loginctl and enforcement regression tests."""
import unittest
from types import SimpleNamespace
from screentime import enforce, logind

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
