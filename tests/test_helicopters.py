# pylint: disable=missing-function-docstring,missing-class-docstring,protected-access
"""Tests for the FAA rotorcraft list and the HELICOPTERS section."""

import io
import json
import sqlite3
import types
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import config
import db
import helicopters
import opensky
import registry
import report

MASTER_HEADER = ("N-NUMBER,SERIAL NUMBER,MFR MDL CODE,ENG MFR MDL,YEAR MFR,TYPE REGISTRANT,NAME,"
                 "STREET,STREET2,CITY,STATE,ZIP CODE,REGION,COUNTY,COUNTRY,LAST ACTION DATE,"
                 "CERT ISSUE DATE,CERTIFICATION,TYPE AIRCRAFT,TYPE ENGINE,STATUS CODE,MODE S CODE,"
                 "FRACT OWNER,AIR WORTH DATE,OTHER NAMES(1),OTHER NAMES(2),OTHER NAMES(3),"
                 "OTHER NAMES(4),OTHER NAMES(5),EXPIRATION DATE,UNIQUE ID,KIT MFR, KIT MODEL,"
                 "MODE S CODE HEX,")


def _master_row(nnum, mdl, registrant, name, acft_type, hex_code):
    row = [""] * 34
    row[0], row[2], row[5], row[6], row[18], row[33] = (
        f"{nnum:<5}", mdl, registrant, f"{name:<50}", acft_type, f"{hex_code:<10}")
    return ",".join(row)


def _registry_zip():
    master = "\n".join([
        "﻿" + MASTER_HEADER,
        _master_row("308PH", "1234567", "7", "PHI HEALTH LLC", "6", "a33e57"),
        _master_row("8YJ", "7654321", "1", "SMITH JOHN Q", "6", "AADF5A"),
        _master_row("12345", "1111111", "3", "SOME AIRLINE INC", "5", "A00001"),
        _master_row("951CP", "2222222", "5", "CITY OF CLEVELAND", "6", "AD389E"),
    ]) + "\n"
    acftref = "\n".join([
        "﻿CODE,MFR,MODEL,TYPE-ACFT,",
        "1234567,EUROCOPTER DEUTSCH            ,EC 135 P2+          ,6,",
        "7654321,BELL                          ,206B                ,6,",
        "2222222,MD HELICOPTERS INC            ,369E                ,6,",
    ]) + "\n"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("MASTER.txt", master)
        zf.writestr("ACFTREF.txt", acftref)
    return buf.getvalue()


class TestRegistry(unittest.TestCase):
    def setUp(self):
        registry._CACHE.clear()

    def tearDown(self):
        registry._CACHE.clear()

    def test_parse_keeps_only_rotorcraft(self):
        out = registry.parse(_registry_zip())
        self.assertEqual(set(out), {"A33E57", "AADF5A", "AD389E"})
        self.assertEqual(out["A33E57"], {"reg": "N308PH", "make": "EUROCOPTER DEUTSCH",
                                         "model": "EC 135 P2+", "operator": "PHI HEALTH LLC"})

    def test_parse_drops_individual_owners_names(self):
        out = registry.parse(_registry_zip())
        self.assertIsNone(out["AADF5A"]["operator"])
        self.assertNotIn("SMITH", json.dumps(out))
        self.assertEqual(out["AD389E"]["operator"], "CITY OF CLEVELAND")

    def test_refresh_writes_file_and_lookup_reads_it(self):
        with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(_registry_zip())):
            self.assertEqual(registry.refresh(), 3)
        registry._CACHE.clear()
        self.assertTrue(Path(config.ROTORCRAFT_PATH).exists())
        self.assertEqual(registry.lookup("a33e57")["reg"], "N308PH")
        self.assertIsNone(registry.lookup("A00001"))

    def test_refresh_refuses_empty_result(self):
        Path(config.ROTORCRAFT_PATH).write_text('{"ABC123": {}}', encoding="utf-8")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("MASTER.txt", "﻿" + MASTER_HEADER + "\n")
            zf.writestr("ACFTREF.txt", "CODE,MFR,MODEL\n")
        with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(buf.getvalue())):
            with self.assertRaises(ValueError):
                registry.refresh()
        self.assertIn("ABC123", Path(config.ROTORCRAFT_PATH).read_text(encoding="utf-8"))

    def test_ensure_fresh_keeps_old_list_when_download_fails(self):
        Path(config.ROTORCRAFT_PATH).write_text('{"ABC123": {"reg": "N1"}}', encoding="utf-8")
        with mock.patch.object(registry.time, "time", return_value=9e12):
            registry.ensure_fresh()  # network is blocked in tests; must not raise
        self.assertEqual(registry.lookup("abc123"), {"reg": "N1"})

    def test_ensure_fresh_skips_recent_file(self):
        Path(config.ROTORCRAFT_PATH).write_text("{}", encoding="utf-8")
        with mock.patch.object(registry, "refresh") as refresh:
            registry.ensure_fresh()
        refresh.assert_not_called()

    def test_lookup_without_file_is_empty(self):
        self.assertIsNone(registry.lookup("A33E57"))


NOW = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)
REG = {
    "A33E57": {"reg": "N308PH", "make": "EUROCOPTER DEUTSCH", "model": "EC 135 P2+",
               "operator": "PHI HEALTH LLC"},
    "AADF5A": {"reg": "N8YJ", "make": "BELL", "model": "206B", "operator": None},
}


def _row(icao, minutes_ago, **kw):
    t = (NOW - timedelta(minutes=minutes_ago)).isoformat()
    row = {"icao_hex": icao, "callsign": None, "altitude_ft": 1500, "alt_at_min_ft": None,
           "min_dist_nm": 10.0, "category": None, "first_seen": t, "last_seen": t}
    row.update(kw)
    return row


class TestCollect(unittest.TestCase):
    def setUp(self):
        registry._CACHE["rotorcraft"] = dict(REG)

    def tearDown(self):
        registry._CACHE.clear()

    def test_picks_registry_and_category_rotorcraft_only(self):
        helis = helicopters.collect([
            _row("A33E57", 60),
            _row("A12345", 50),                                   # airliner
            _row("C01234", 40, category=8, callsign="CGXYZ"),     # Canadian, by category
        ])
        self.assertEqual({h["icao_hex"] for h in helis}, {"A33E57", "C01234"})

    def test_nearby_first_and_lowest_altitude(self):
        helis = helicopters.collect([
            _row("A33E57", 120, min_dist_nm=15.0),
            _row("AADF5A", 30, min_dist_nm=0.8, altitude_ft=900, alt_at_min_ft=450),
        ])
        self.assertEqual([h["icao_hex"] for h in helis], ["AADF5A", "A33E57"])
        self.assertTrue(helis[0]["nearby"])
        self.assertEqual(helis[0]["lowest_ft"], 450)
        self.assertFalse(helis[1]["nearby"])

    def test_passes_merge_per_aircraft(self):
        helis = helicopters.collect([_row("A33E57", 300), _row("A33E57", 30, min_dist_nm=1.0)])
        self.assertEqual(len(helis), 1)
        self.assertEqual(helis[0]["passes"], 2)
        self.assertTrue(helis[0]["nearby"])

    def test_times_clipped_to_window(self):
        row = _row("A33E57", 0, first_seen=(NOW - timedelta(hours=30)).isoformat(),
                   last_seen=(NOW - timedelta(hours=1)).isoformat())
        h = helicopters.collect([row], NOW - timedelta(hours=24), NOW)[0]
        self.assertEqual(h["first"], NOW - timedelta(hours=24))
        self.assertEqual(h["last"], NOW - timedelta(hours=1))

    def test_old_rows_without_offset_are_utc(self):
        row = _row("A33E57", 0, first_seen="2026-12-09T14:00:00", last_seen="2026-12-09T14:30:00")
        h = helicopters.collect([row])[0]
        self.assertEqual(h["first"], datetime(2026, 12, 9, 14, 0, tzinfo=timezone.utc))


class TestFormat(unittest.TestCase):
    def setUp(self):
        registry._CACHE["rotorcraft"] = dict(REG)

    def tearDown(self):
        registry._CACHE.clear()

    def test_none(self):
        text = helicopters.format_helicopters([])
        self.assertIn("No helicopters logged", text)
        self.assertIn("sample", text)

    def test_line_content_has_no_distance(self):
        text = helicopters.format_helicopters(helicopters.collect([
            _row("A33E57", 60, min_dist_nm=0.4, alt_at_min_ft=450),
            _row("AADF5A", 30, min_dist_nm=12.0),
        ]))
        self.assertIn("2 helicopters logged in the area, 1 of them passing close by", text)
        self.assertIn("N308PH Eurocopter Deutsch EC 135 P2+ — PHI HEALTH LLC", text)
        self.assertIn("lowest seen 450 ft", text)
        self.assertIn("PASSED CLOSE BY", text)
        self.assertIn("N8YJ Bell 206B — privately owned", text)
        self.assertNotIn("nm", text)
        self.assertNotIn("0.4", text)

    def test_range_over_midnight_names_days(self):
        row = _row("A33E57", 0, first_seen="2026-12-08T21:50:00+00:00",
                   last_seen="2026-12-09T14:20:00+00:00")
        text = helicopters.format_helicopters(helicopters.collect([row]))
        self.assertIn("Tue 4:50 PM-Wed 9:20 AM", text)

    def test_unregistered_rotorcraft_named_by_callsign(self):
        text = helicopters.format_helicopters(helicopters.collect([
            _row("C01234", 10, category=8, callsign="CGXYZ")]))
        self.assertIn("CGXYZ (rotorcraft, not on the US register)", text)

    def test_capped(self):
        rows = [_row(f"C{i:05X}", i, category=8) for i in range(40)]
        text = helicopters.format_helicopters(helicopters.collect(rows))
        self.assertIn("...and 15 more", text)

    def test_summarize_never_raises(self):
        with mock.patch.object(db, "get_window_flights_seen", side_effect=sqlite3.Error("x")):
            self.assertEqual(helicopters.summarize(NOW - timedelta(days=1), NOW),
                             "Helicopter data unavailable today.")


def _ac(icao, lat=None, lon=None, alt=None, category=None):
    return types.SimpleNamespace(icao_hex=icao, callsign=None, altitude_ft=alt, speed_kts=None,
                                 heading_deg=None, lat=lat, lon=lon, category=category)


class TestDbClosestApproach(unittest.TestCase):
    def setUp(self):
        db.init_db()

    def test_keeps_closest_position_and_its_altitude(self):
        far = (config.OBSERVER_LAT + 0.5, config.OBSERVER_LON)
        near = (config.OBSERVER_LAT + 0.01, config.OBSERVER_LON)
        db.log_aircraft([_ac("A33E57", *far, alt=2000, category=8)], "s1")
        db.log_aircraft([_ac("A33E57", *near, alt=600)], "s2")
        db.log_aircraft([_ac("A33E57", *far, alt=2500)], "s3")
        row = db.get_today_flights()[0]
        self.assertAlmostEqual(row["min_dist_nm"], 0.6, delta=0.05)
        self.assertEqual(row["alt_at_min_ft"], 600)
        self.assertEqual(row["altitude_ft"], 2500)
        self.assertEqual(row["category"], 8)

    def test_no_position_leaves_distance_empty(self):
        db.log_aircraft([_ac("A33E57", alt=2000)], "s1")
        row = db.get_today_flights()[0]
        self.assertIsNone(row["min_dist_nm"])
        self.assertIsNone(row["alt_at_min_ft"])

    def test_migrates_existing_table(self):
        with sqlite3.connect(config.DB_PATH) as conn:
            conn.execute("DROP TABLE flights")
            conn.execute("""CREATE TABLE flights (id INTEGER PRIMARY KEY, icao_hex TEXT NOT NULL,
                callsign TEXT, altitude_ft INTEGER, speed_kts REAL, heading_deg REAL, lat REAL,
                lon REAL, scan_time TIMESTAMP NOT NULL, first_seen TIMESTAMP NOT NULL,
                last_seen TIMESTAMP NOT NULL, session_id TEXT NOT NULL)""")
            conn.execute("""INSERT INTO flights (icao_hex, altitude_ft, lat, lon, scan_time,
                first_seen, last_seen, session_id) VALUES ('A33E57', 700, ?, ?, 't', 't', 't', 's'),
                ('A12345', 30000, NULL, NULL, 't', 't', 't', 's')""",
                         (config.OBSERVER_LAT + 0.01, config.OBSERVER_LON))
        db.init_db()
        db.init_db()  # second run must be a no-op
        with sqlite3.connect(config.DB_PATH) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(flights)")}
            rows = conn.execute("SELECT icao_hex, min_dist_nm, alt_at_min_ft FROM flights "
                                "ORDER BY icao_hex").fetchall()
        self.assertTrue({"min_dist_nm", "alt_at_min_ft", "category"} <= cols)
        self.assertEqual(rows[0], ("A12345", None, None))
        self.assertAlmostEqual(rows[1][1], 0.6, delta=0.05)
        self.assertEqual(rows[1][2], 700)

    def test_window_seen_includes_flight_started_before_window(self):
        db.log_aircraft([_ac("A33E57", alt=2000)], "s1")
        now = datetime.now(timezone.utc)
        self.assertEqual(len(db.get_window_flights_seen(now - timedelta(minutes=5),
                                                        now + timedelta(minutes=1))), 1)
        self.assertEqual(db.get_window_flights_seen(now + timedelta(hours=1),
                                                    now + timedelta(hours=2)), [])


class TestOpenSkyCategory(unittest.TestCase):
    def _state(self, category):
        s = ["a33e57", "N308PH  ", "United States", 0, 0, config.OBSERVER_LON,
             config.OBSERVER_LAT, 300.0, False, 50.0, 90.0, 0, None, 310.0, None, False, 0]
        return s + [category] if category is not None else s

    def test_category_kept_when_meaningful(self):
        states = [self._state(8), self._state(1), self._state(None)]
        with mock.patch.object(opensky, "_fetch_states", return_value=states) as fetch:
            out = opensky.fetch_aircraft()
        self.assertIn("extended=1", fetch.call_args[0][0])
        self.assertEqual([a.category for a in out], [8, None, None])


class TestReportPrompt(unittest.TestCase):
    def test_helicopter_section_reaches_prompt(self):
        db.init_db()
        client = mock.MagicMock()
        client.messages.create.return_value.content = [types.SimpleNamespace(text="BRIEFING")]
        with mock.patch.object(report.anthropic, "Anthropic", return_value=client), \
                mock.patch.object(report.helicopters, "summarize", return_value="HELI-INPUT"), \
                mock.patch.object(report.drones, "summarize", return_value="DRONE-INPUT"), \
                mock.patch.object(report.context, "summarize_nas", return_value=""), \
                mock.patch.object(report.context, "summarize_national", return_value=""):
            self.assertEqual(report.generate_report(), "BRIEFING")
        prompt = client.messages.create.call_args.kwargs["messages"][0]["content"]
        self.assertIn("HELI-INPUT", prompt)
        self.assertIn("HELICOPTERS section", prompt)


if __name__ == "__main__":
    unittest.main()
