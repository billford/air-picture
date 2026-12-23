"""Tests that the observer's location stays private."""

import unittest
from unittest import mock

import build_site
import config


class ObserverTest(unittest.TestCase):
    """Position comes from the environment only."""

    def test_position_returned(self):
        """A configured position is returned as a pair."""
        with mock.patch.object(config, "OBSERVER_LAT", 1.5), \
                mock.patch.object(config, "OBSERVER_LON", 2.5):
            self.assertEqual(config.observer_position(), (1.5, 2.5))

    def test_missing_position_fails_loudly(self):
        """An unset coordinate raises instead of guessing."""
        with mock.patch.object(config, "OBSERVER_LON", None):
            with self.assertRaises(RuntimeError):
                config.observer_position()


class RedactTest(unittest.TestCase):
    """Published text is scrubbed."""

    def test_coordinates_removed(self):
        """Both coordinate styles used in old reports are removed."""
        text = "UAL1 — 35,000 ft — @ 12.345,-67.890\nStation (12.34°N, 67.89°W) ok"
        self.assertEqual(build_site.redact(text), "UAL1 — 35,000 ft\nStation ok")

    def test_terms_replaced_longest_first(self):
        """Configured names become the observer name, ignoring case."""
        with mock.patch.object(config, "REDACT_TERMS", ["Testville", "Testville, ZZ"]):
            self.assertEqual(build_site.redact("Over TESTVILLE, ZZ today"),
                             "Over My house today")


if __name__ == "__main__":
    unittest.main()
