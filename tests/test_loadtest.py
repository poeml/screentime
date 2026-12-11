import unittest
from screentime.loadtest import benchmark

class LoadtestTests(unittest.TestCase):
    def test_small_mixed_workload(self):
        report = benchmark(clients=10, active_ratio=.3, locked_ratio=.2,
                           duration=1200, poll=30, history=2)
        self.assertEqual(report["unexpected_replies"], 0)
        self.assertEqual(report["invariant_problems"], [])
        self.assertEqual(report["active"], 3)
        self.assertEqual(report["locked"], 2)
        self.assertIn("beat", report["timings"]["operations"])
        self.assertIn("usage/final", report["timings"]["operations"])
