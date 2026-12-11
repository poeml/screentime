import unittest

from screentime.server_metrics import ServerMetrics, Histogram
from screentime import wire
from test_server import make_server

class MetricsTests(unittest.TestCase):
    def test_histogram_bounded(self):
        hist = Histogram()
        for value in (0.001, 0.002, 0.100):
            hist.add(value)
        result = hist.summary()
        self.assertEqual(result["count"], 3)
        self.assertEqual(result["p95_ms_upper"], 100)
        self.assertEqual(result["max_ms"], 100)

    def test_aggregate_and_reset(self):
        metrics = ServerMetrics()
        metrics.record(wire.ACCESS_CHECK, .001, .002)
        metrics.record("user-supplied-label", 0, .003, True)
        data = metrics.drain()["operations"]
        self.assertEqual(set(data), {wire.ACCESS_CHECK, "invalid"})
        self.assertEqual(data[wire.ACCESS_CHECK]["total"]["mean_ms"], 3)
        self.assertEqual(data["invalid"]["errors"], 1)
        self.assertEqual(metrics.drain()["operations"], {})

    def test_real_dispatch(self):
        server, store, broker, clock = make_server()
        try:
            server.metrics = ServerMetrics()
            server.on_message(wire.topic_up("ada", "laptop"),
                              wire.encode(wire.message(wire.ACCESS_CHECK, "check")))
            server.sweep()
            result = server.metrics.drain()["operations"]
            self.assertEqual(result[wire.ACCESS_CHECK]["total"]["count"], 1)
            self.assertEqual(result["sweep"]["total"]["count"], 1)
            self.assertTrue(broker.last(wire.topic_down("ada", "laptop"))["possible"])
        finally:
            store.close()
