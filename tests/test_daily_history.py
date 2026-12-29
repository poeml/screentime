from unittest import TestCase
from unittest.mock import patch
from screentime import accounts, web_rpc
from screentime.store import Store


class DailyHistory(TestCase):
    def setUp(self):
        self.db = Store()
        self.db.migrate()
        self.addCleanup(self.db.close)
        self.db.add_child("c", "one", "One")
        self.db.add_device("d", "pc", "PC")
        self.db.authorise("a", "pc", "one", trusted_meter=True)
        self.db.credit("start", "one", 3600, "test", "2026-03-28T15:00:00Z")

    def snapshot(self, offset=0):
        with patch.object(accounts, "_timestamp", return_value="2026-03-29T10:00:00Z"):
            return web_rpc.dispatch(self.db, 110, dict(v=1, child="one", method="history_snapshot",
                                                      offset=offset, zone="Europe/Berlin"))

    def test_midnight_and_late_booking(self):
        self.db.grant_lease("g", "l", "one", "pc", "secret", 600, 700,
                            "2026-03-28T22:58:00Z", opened_boottime=100, metered=True)
        self.db.final_usage("one", "pc", "l", 300, "2026-03-29T08:00:00Z")
        data = self.snapshot()
        today, before = data["days"][:2]
        self.assertEqual(before["devices"], {"pc":120})
        self.assertEqual(today["seconds"], 180)
        self.assertEqual(today["spent"], 300)
        self.assertEqual(today["closing"], 3300)
        self.assertEqual(today["opening"], before["closing"])
        self.assertNotIn("secret", str(data["days"]))
        self.assertNotIn("22:58", str(data["days"]))

    def test_live_and_no_charge_for_reservations(self):
        self.db.grant_lease("g", "l", "one", "pc", "s", 600, 700,
                            "2026-03-29T09:00:00Z", opened_boottime=100)
        day = self.snapshot()["days"][0]
        self.assertTrue(day["pending"])
        self.assertEqual((day["seconds"], day["closing"]), (10,3600))

    def test_page_boundary(self):
        for i in range(25):
            self.db.credit(str(i), "one", 60, "test", "2026-03-29T09:00:00Z")
        a, b = self.snapshot(), self.snapshot(20)
        self.assertEqual(a["days"], b["days"])
        self.assertEqual(a["entries"][-1]["saldo"] - b["entries"][0]["saldo"], 60)
        self.assertEqual(a["days"][0]["credits"], 1500)
        self.assertEqual(b["entries"][-1]["saldo"], 3600)

    def test_free_legacy_time_is_unknown_not_charged(self):
        self.db._conn.execute("UPDATE children SET unlimited=1 WHERE child_id='one'")
        self.db.grant_lease("g", "l", "one", "pc", "s", 600, 700,
                            "2026-03-29T09:00:00Z", opened_boottime=100)
        day = self.snapshot()["days"][0]
        self.assertTrue(day["free"])
        self.assertEqual(day["closing"], 3600)
        self.assertEqual(day["devices"], {})

    def test_simultaneous_devices(self):
        self.db.add_device("d2", "mac", "Other")
        self.db.authorise("a2", "mac", "one", trusted_meter=True)
        for device in ["pc", "mac"]:
            self.db.grant_lease("g"+device, device, "one", device, "s", 600, 700,
                                "2026-03-29T09:00:00Z", opened_boottime=100)
        day = self.snapshot()["days"][0]
        self.assertEqual(day["devices"], {"pc":10, "mac":10})
        self.assertEqual(day["seconds"], 10)
