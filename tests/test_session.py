import unittest

from screentime.logind import Session
from screentime import session as sess


def make(**kwargs):
    base = dict(
        id="7", uid=1001, user="ada", seat="seat0", tty="seat0",
        display="", remote=False, service="gdm-password", type="wayland",
        klass="user", active=True, state="active", idle_hint=False,
        locked_hint=False, leader=1234,
    )
    base.update(kwargs)
    return Session(**base)


class ClassifyTest(unittest.TestCase):
    def test_a_normal_local_session_counts(self):
        self.assertEqual(sess.classify(make()).reason, "active, unlocked, graphical")

    def test_root_ssh_session_does_not_count(self):
        s = make(uid=0, user="root", seat="", type="tty", remote=True, service="sshd")
        self.assertFalse(sess.classify(s))

    def test_ssh_into_a_seatless_session_does_not_count(self):
        s = make(remote=False, seat="", type="tty", service="sshd")
        self.assertFalse(sess.classify(s))

    def test_greeter_does_not_count(self):
        s = make(id="c2", uid=114, user="Debian-gdm", klass="greeter",
                 service="gdm-launch-environment")
        self.assertFalse(sess.classify(s))

    def test_closing_session_does_not_count(self):
        self.assertFalse(sess.classify(make(state="closing")))

    def test_online_greeter_does_not_count_even_while_a_session_is_active(self):
        self.assertFalse(sess.classify(make(id="c2", state="online")))

    def test_locked_session_does_not_count(self):
        self.assertFalse(sess.classify(make(locked_hint=True)))

    def test_unknown_lock_state_does_not_count(self):
        self.assertFalse(sess.classify(make(locked_hint=None)))

    def test_session_without_uid_does_not_count(self):
        self.assertFalse(sess.classify(make(uid=None)))

    def test_inactive_session_does_not_count(self):
        self.assertFalse(sess.classify(make(active=False)))

    def test_tty_session_at_the_machine_does_not_count(self):
        self.assertFalse(sess.classify(make(seat="seat0", type="tty", service="login")))

    def test_idle_hint_is_not_consulted(self):
        self.assertTrue(sess.classify(make(idle_hint=True)))
        self.assertFalse(sess.classify(make(idle_hint=False, locked_hint=True)))

    def test_reasons_are_distinct(self):
        reasons = {
            sess.classify(make(uid=None)).reason,
            sess.classify(make(klass="greeter")).reason,
            sess.classify(make(remote=True)).reason,
            sess.classify(make(state="closing")).reason,
            sess.classify(make(locked_hint=True)).reason,
        }
        self.assertEqual(len(reasons), 5)


class ChargeableTest(unittest.TestCase):
    def snapshot(self):
        return {
            "2": make(id="2", uid=1001),
            "4": make(id="4", uid=0, user="root", seat="", type="tty", remote=True,
                      service="sshd"),
            "c2": make(id="c2", uid=114, user="Debian-gdm", klass="greeter",
                       state="online"),
            "9": make(id="9", uid=1002, user="bea", locked_hint=True),
        }

    def test_only_the_local_child_counts(self):
        self.assertEqual(list(sess.chargeable(self.snapshot())), ["2"])

    def test_several_children_on_one_machine(self):
        sessions = self.snapshot()
        sessions["10"] = make(id="10", uid=1002, user="bea")
        self.assertEqual(sess.users_in_use(sessions), {1001: ["2"], 1002: ["10"]})

    def test_filter_by_uid(self):
        sessions = self.snapshot()
        sessions["10"] = make(id="10", uid=1002, user="bea")
        self.assertEqual(list(sess.chargeable(sessions, uid=1002)), ["10"])

    def test_nobody_in_use(self):
        self.assertEqual(sess.users_in_use({}), {})


if __name__ == "__main__":
    unittest.main()
