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


class ClientLoggingTest(unittest.TestCase):
    def test_user_mode_and_process_are_in_all_client_records(self):
        import logging
        from screentime.daemon import client_log_formatter
        record = logging.LogRecord("screentime.mqtt", logging.INFO, __file__,
                                   1, "broker connected", (), None)
        for user, dry_run, mode in (("ada", True, "dry-run"), ("bob", False, "enforcing")):
            line = client_log_formatter(user, dry_run).format(record)
            self.assertIn("user=" + user, line)
            self.assertIn("mode=" + mode, line)
            self.assertIn("pid=" + str(record.process), line)
            self.assertIn("broker connected", line)
