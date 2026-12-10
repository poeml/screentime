import unittest
from unittest.mock import patch
from screentime.pair_client import redeem

class PairMountTest(unittest.TestCase):
    def test_prefixed_url(self):
        for base in ("https://zeitfarm.de/app", "https://zeitfarm.de/app/",
                     "https://example.org", "https://example.org/"):
            with patch("screentime.pair_client.urllib.request.build_opener") as opener:
                opener.return_value.open.side_effect = RuntimeError("stop before network")
                with self.assertRaisesRegex(RuntimeError, "stop before network"):
                    redeem(base, "code", "csr")
                request = opener.return_value.open.call_args.args[0]
                self.assertEqual(request.full_url, base.rstrip("/") + "/api/v1/pair/")
                self.assertEqual(request.get_method(), "POST")
    def test_invalid_urls(self):
        for url in ("http://example.org/app", "https://example.org/../app",
                    "https://example.org/app?x=1", "https://example.org/app#x",
                    "https://example.org//app", "https://user@example.org/app"):
            with self.assertRaises(ValueError):
                redeem(url, "code", "csr")
