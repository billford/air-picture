"""Helicopters for the daily report.

A logged aircraft is a helicopter when its ICAO hex is a rotorcraft on the FAA
registry (registry.py), or when it broadcast ADS-B emitter category 8,
rotorcraft. The category also catches helicopters not on the US register.

The report is public, so this follows the same rule as the DRONES section:
what flew, when, how low and who operates it, and never where or how close.
Each helicopter is marked only as having passed close by or not, from the
closest position seen (db.min_dist_nm against config.HELI_NEARBY_NM).

Positions mostly come from OpenSky snapshots, one per scan every 15 to 30
minutes, so a quick pass overhead between scans is missed. The prompt says so,
so the briefing doesn't present the list as complete.

summarize() never raises: one section must not cost the day its report.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from zoneinfo import ZoneInfo

import config
import db
import registry

logger = logging.getLogger(__name__)

TZ = ZoneInfo("America/New_York")
CATEGORY_ROTORCRAFT = 8
MAX_LINES = 25

COVERAGE_NOTE = ("(Positions are sampled once per scan, every 15-30 minutes, so brief "
                 "passes between scans are missed. Treat this as a sample, not a full count.)")


def _ts(value: str) -> datetime:
    ts = datetime.fromisoformat(value)
    # Rows from before the scanner wrote offsets are UTC without one.
    return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)


def _clock(ts: datetime) -> str:
    return ts.astimezone(TZ).strftime("%I:%M %p").lstrip("0")


def _lowest(rows: list) -> Optional[int]:
    alts = [r[k] for r in rows for k in ("altitude_ft", "alt_at_min_ft") if r.get(k) is not None]
    return min(alts) if alts else None


def collect(flights: list, start: Optional[datetime] = None,
            end: Optional[datetime] = None) -> list:
    """One entry per helicopter among flight rows, closest passes first.

    Times are clipped to [start, end]: a record opened yesterday afternoon
    would otherwise show as "4:50 PM-4:20 PM" with no dates to explain it.
    """
    by_hex: dict = {}
    for f in flights:
        icao = (f["icao_hex"] or "").upper()
        reg = registry.lookup(icao)
        if reg is None and f.get("category") != CATEGORY_ROTORCRAFT:
            continue
        entry = by_hex.setdefault(icao, {"icao_hex": icao, "registry": reg, "rows": []})
        entry["rows"].append(f)

    out = []
    for entry in by_hex.values():
        rows = entry["rows"]
        dists = [r["min_dist_nm"] for r in rows if r.get("min_dist_nm") is not None]
        callsigns = sorted({r["callsign"].strip() for r in rows if r.get("callsign")})
        first = min(_ts(r["first_seen"]) for r in rows)
        last = max(_ts(r["last_seen"]) for r in rows)
        if start is not None:
            first = max(first, start)
        if end is not None:
            last = min(last, end)
        out.append({
            "icao_hex": entry["icao_hex"],
            "registry": entry["registry"],
            "callsigns": callsigns,
            "first": first,
            "last": last,
            "passes": len(rows),
            "lowest_ft": _lowest(rows),
            "nearby": bool(dists) and min(dists) <= config.HELI_NEARBY_NM,
        })
    out.sort(key=lambda h: (not h["nearby"], h["first"]))
    return out


def _line(h: dict) -> str:
    reg = h["registry"]
    if reg:
        name = f"{reg['reg']} {reg['make'].title()} {reg['model']}".strip()
        operator = reg["operator"] or "privately owned"
    else:
        name = f"{' / '.join(h['callsigns']) or h['icao_hex']} (rotorcraft, not on the US register)"
        operator = None
    first, last = h["first"].astimezone(TZ), h["last"].astimezone(TZ)
    if first.date() != last.date():
        when = f"{first:%a} {_clock(first)}-{last:%a} {_clock(last)}"
    elif last - first > timedelta(minutes=1):
        when = f"{_clock(first)}-{_clock(last)}"
    else:
        when = _clock(first)
    parts = [f"  {when}", name]
    if operator:
        parts.append(operator)
    if h["lowest_ft"] is not None:
        parts.append(f"lowest seen {h['lowest_ft']:,} ft")
    if h["passes"] > 1:
        parts.append(f"{h['passes']} separate passes")
    if h["nearby"]:
        parts.append("PASSED CLOSE BY")
    return " — ".join(parts)


def format_helicopters(helis: list) -> str:
    """Prompt text for the HELICOPTERS section."""
    if not helis:
        return "No helicopters logged.\n" + COVERAGE_NOTE
    close = sum(h["nearby"] for h in helis)
    head = (f"{len(helis)} helicopter{'s' * (len(helis) != 1)} logged in the area, "
            f"{close} of them passing close by:")
    lines = [_line(h) for h in helis[:MAX_LINES]]
    if len(helis) > MAX_LINES:
        lines.append(f"  ...and {len(helis) - MAX_LINES} more further out.")
    return "\n".join([head] + lines + [COVERAGE_NOTE])


def summarize(start: datetime, end: datetime) -> str:
    """HELICOPTERS section input for the report. Never raises."""
    try:
        registry.ensure_fresh()
        return format_helicopters(collect(db.get_window_flights_seen(start, end), start, end))
    except Exception as e:  # pylint: disable=broad-exception-caught
        logger.warning("helicopter summary failed: %s", e)
        return "Helicopter data unavailable today."
