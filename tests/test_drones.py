# pylint: disable=missing-function-docstring,missing-class-docstring
"""Tests for the DRONES section built from drone-watch's visit list."""

import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import drones

END = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)  # 10:00 AM EST
START = END - timedelta(hours=24)


def _visit(did, start, **kw):
    v = {"drone_id": did, "label": "Amazon", "serial": "178650114K", "ua_type": "Hybrid lift",
         "start": start, "end": start + 4, "positioned": True, "max_height_m": 120,
         "max_speed_ms": 31.3, "closest_m": 45, "receivers": ["rx_outside"]}
    v.update(kw)
    return v


def _payload(visits, updated=None):
    return {"hours": 48, "updated": updated or END.timestamp() - 60, "visits": visits}


class TestFormatVisits(unittest.TestCase):
    def test_unavailable(self):
        self.assertIn("unavailable", drones.format_visits(None, START, END))

    def test_none_heard(self):
        self.assertEqual(drones.format_visits(_payload([]), START, END), "No drones heard.")

    def test_visits_in_window_only(self):
        t = END.timestamp()
        text = drones.format_visits(_payload([
            _visit("a", t - 30 * 3600),  # before the window
            _visit("a", t - 4 * 3600),
            _visit("b", t - 3 * 3600, serial="178650111W", positioned=False,
                   max_height_m=None, max_speed_ms=None),
        ]), START, END)
        self.assertTrue(text.startswith("2 visits by 2 drones (Amazon):"))
        self.assertIn("6:00 AM, heard for 4 s — Amazon 50114K — hybrid lift — up to 120 m (394 ft)", text)
        self.assertIn("31 m/s (61 kts)", text)
        self.assertIn("Amazon 50111W — hybrid lift — identity only, no position heard", text)

    def test_never_mentions_distance(self):
        text = drones.format_visits(_payload([_visit("a", END.timestamp() - 100)]), START, END)
        self.assertNotIn("45", text)
        self.assertNotIn("rx_outside", text)

    def test_stale_data_flagged(self):
        text = drones.format_visits(_payload([], updated=END.timestamp() - 3 * 3600), START, END)
        self.assertIn("may be incomplete", text)

    def test_no_serial(self):
        text = drones.format_visits(_payload([_visit("op", END.timestamp() - 100, serial=None, label="unknown")]),
                                    START, END)
        self.assertIn("unknown (no serial heard)", text)


class TestSummarize(unittest.TestCase):
    def test_not_configured(self):
        with mock.patch.object(drones.config, "DRONE_MQTT_HOST", ""):
            self.assertEqual(drones.summarize(START, END), "Drone monitoring not configured.")

    def test_fetch_failure_does_not_raise(self):
        with mock.patch.object(drones.config, "DRONE_MQTT_HOST", "x"), \
             mock.patch.object(drones, "fetch", side_effect=RuntimeError("boom")):
            self.assertEqual(drones.summarize(START, END), "Drone data unavailable today.")


if __name__ == "__main__":
    unittest.main()
