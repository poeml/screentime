"""Configuration is wiring: it must be readable, and it must not hold policy."""

import tempfile
import unittest
from pathlib import Path

from screentime import config


class ConfigTest(unittest.TestCase):
    def write(self, text):
        handle = tempfile.NamedTemporaryFile("w", suffix=".toml", delete=False)
        handle.write(text)
        handle.close()
        self.addCleanup(Path(handle.name).unlink)
        return Path(handle.name)

    def test_a_missing_broker_host_is_refused_by_name(self):
        """It used to default to localhost, and failed TLS verification later.

        That surfaced as "broker not reachable ... certificate is not valid for
        'localhost'", which sends people looking at firewalls for an evening.
        """
        path = self.write('[client]\nchild="ada"\ndevice="laptop"\n')
        with self.assertRaises(config.ConfigError) as caught:
            config.load_client(path)
        self.assertIn("[broker] host", str(caught.exception))
        self.assertIn("localhost", str(caught.exception))

    def test_a_sectioned_client_file_loads_its_broker_section(self):
        path = self.write(
            '[client]\nchild="ada"\ndevice="laptop"\nuser="ada"\n'
            '[broker]\nhost="broker.example.org"\nport=8883\n'
        )
        loaded = config.load_client(path)
        self.assertEqual(loaded.child, "ada")
        self.assertEqual(loaded.broker["host"], "broker.example.org")

    def test_a_flat_file_works_too(self):
        path = self.write(
            'child="ada"\ndevice="laptop"\n[broker]\nhost="broker.example.org"\n'
        )
        self.assertEqual(config.load_client(path).device, "laptop")

    def test_identity_is_required(self):
        path = self.write('device="laptop"\n[broker]\nhost="broker.example.org"\n')
        with self.assertRaises(config.ConfigError):
            config.load_client(path)

    def test_enforcing_without_a_user_is_refused(self):
        path = self.write(
            'child="a"\ndevice="b"\nenforce=true\n[broker]\nhost="broker.example.org"\n'
        )
        with self.assertRaises(config.ConfigError):
            config.load_client(path)

    def test_the_server_refuses_a_grant_length_that_is_not_a_block(self):
        path = self.write("chunk_seconds=420\n")
        with self.assertRaises(config.ConfigError):
            config.load_server(path)

    def test_a_missing_file_says_which_file(self):
        with self.assertRaises(config.ConfigError) as caught:
            config.load_client(Path("/nonexistent/client.toml"))
        self.assertIn("/nonexistent/client.toml", str(caught.exception))

    def test_broken_toml_is_reported_not_raised_raw(self):
        path = self.write("child = \n")
        with self.assertRaises(config.ConfigError):
            config.load_client(path)


if __name__ == "__main__":
    unittest.main()
