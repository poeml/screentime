# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded aggregate server timings. No account IDs, topics or payloads."""
from bisect import bisect_left
from threading import Lock
from time import perf_counter

from . import wire

BUCKETS_MS = (0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 50, 100, 250, 500, 1000, 3000, 10000)
KINDS = wire.CLIENT_TYPES | wire.PARENT_TYPES | {"web_rpc", "invalid", "sweep", "error"}

class Histogram:
    def __init__(self):
        self.count = 0
        self.total = 0.0
        self.maximum = 0.0
        self.buckets = [0] * (len(BUCKETS_MS) + 1)

    def add(self, seconds):
        ms = max(0.0, seconds * 1000)
        self.count += 1
        self.total += ms
        self.maximum = max(self.maximum, ms)
        self.buckets[bisect_left(BUCKETS_MS, ms)] += 1

    def percentile(self, percent):
        threshold = (self.count * percent + 99) // 100
        seen = 0
        for index, count in enumerate(self.buckets):
            seen += count
            if seen >= threshold:
                return BUCKETS_MS[index] if index < len(BUCKETS_MS) else round(self.maximum, 3)
        return 0

    def summary(self):
        return {"count": self.count,
                "mean_ms": round(self.total / max(1, self.count), 3),
                "p50_ms_upper": self.percentile(50) if self.count else 0,
                "p95_ms_upper": self.percentile(95) if self.count else 0,
                "p99_ms_upper": self.percentile(99) if self.count else 0,
                "max_ms": round(self.maximum, 3)}

class ServerMetrics:
    def __init__(self):
        self._lock = Lock()
        self._started = perf_counter()
        self._rows = {}

    def record(self, kind, wait, work, failed=False):
        if kind not in KINDS:
            kind = "invalid"
        with self._lock:
            if kind not in self._rows:
                self._rows[kind] = (Histogram(), Histogram(), Histogram(), 0)
            waiting, handling, total, failures = self._rows[kind]
            waiting.add(wait)
            handling.add(work)
            total.add(wait + work)
            self._rows[kind] = waiting, handling, total, failures + int(failed)

    def drain(self):
        with self._lock:
            now = perf_counter()
            elapsed = max(now - self._started, 1e-9)
            rows, self._rows = self._rows, {}
            self._started = now
        result = {}
        for kind, (waiting, handling, total, failures) in sorted(rows.items()):
            result[kind] = {"rate_per_s": round(total.count / elapsed, 3),
                            "errors": failures, "lock_wait": waiting.summary(),
                            "handling": handling.summary(), "total": total.summary()}
        return {"interval_s": round(elapsed, 3), "operations": result}
