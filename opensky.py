"""OpenSky Network REST API fallback for when the local SDR is unavailable."""

import logging
import urllib.error
import urllib.request
import json
import math
from dataclasses import dataclass
from typing import Optional, List

import config

logger = logging.getLogger(__name__)

_OPENSKY_URL = "https://opensky-network.org/api/states/all"

# Real local SDR sessions only ever show contacts out to ~30-70 nm (modest
# ground antenna, not the ~150 nm VHF horizon a perfect setup could reach).
# OpenSky's REST API returns a full instantaneous snapshot of everything
# broadcasting in the box, which at 150 nm pulled in 10-20x the aircraft
# a real session sees (plus a flood of distant Canadian/cross-border
# traffic misflagged as anomalies) — scope it down to match reality.
_DEFAULT_RADIUS_NM = 60.0

_NM_PER_DEG_LAT = 60.0

_M_TO_FT = 3.28084
_MS_TO_KTS = 1.94384


@dataclass
class Aircraft:  # pylint: disable=too-many-instance-attributes
    """ADS-B contact returned by the OpenSky Network REST API."""

    icao_hex: str
    callsign: Optional[str]
    altitude_ft: Optional[int]
    speed_kts: Optional[float]
    heading_deg: Optional[float]
    lat: Optional[float]
    lon: Optional[float]
    # ADS-B emitter category, OpenSky's numbering (8 = rotorcraft). Only sent
    # with extended=1; None when the aircraft didn't broadcast one.
    category: Optional[int] = None


# OpenSky's category codes that say something. 0 and 1 mean "no information".
CATEGORY_ROTORCRAFT = 8


def _distance_nm(lat1, lon1, lat2, lon2) -> float:
    """Great-circle distance in nautical miles."""
    r = 3440.065  # Earth radius in nm
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _bounding_box(lat: float, lon: float, radius_nm: float) -> tuple:
    """Return (lat_min, lon_min, lat_max, lon_max) for a radius_nm box around (lat, lon)."""
    lat_delta = radius_nm / _NM_PER_DEG_LAT
    lon_delta = radius_nm / (_NM_PER_DEG_LAT * math.cos(math.radians(lat)))
    return lat - lat_delta, lon - lon_delta, lat + lat_delta, lon + lon_delta


def _fetch_states(url: str) -> list:
    """GET the OpenSky states endpoint and return the raw "states" list."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "air-picture/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read())
    except (urllib.error.URLError, OSError) as exc:
        logger.error("OpenSky fetch failed: %s", exc)
        return []
    return data.get("states") or []


def fetch_aircraft(radius_nm: float = _DEFAULT_RADIUS_NM) -> List[Aircraft]:
    """Return aircraft within radius_nm of the observer location via OpenSky."""
    lat, lon = config.OBSERVER_LAT, config.OBSERVER_LON
    bbox = _bounding_box(lat, lon, radius_nm)
    url = (f"{_OPENSKY_URL}?lamin={bbox[0]:.4f}&lomin={bbox[1]:.4f}"
           f"&lamax={bbox[2]:.4f}&lomax={bbox[3]:.4f}&extended=1")

    states = _fetch_states(url)
    aircraft = []

    for s in states:
        ac_lat = s[6]
        ac_lon = s[5]
        if ac_lat is None or ac_lon is None:
            continue
        if _distance_nm(lat, lon, ac_lat, ac_lon) > radius_nm:
            continue
        if s[8]:  # on_ground
            continue

        alt_m = s[7]
        speed_ms = s[9]
        aircraft.append(Aircraft(
            icao_hex=(s[0] or "").upper(),
            callsign=(s[1] or "").strip() or None,
            altitude_ft=round(alt_m * _M_TO_FT) if alt_m is not None else None,
            speed_kts=round(speed_ms * _MS_TO_KTS, 1) if speed_ms is not None else None,
            heading_deg=s[10],
            lat=ac_lat,
            lon=ac_lon,
            category=s[17] if len(s) > 17 and isinstance(s[17], int) and s[17] > 1 else None,
        ))

    logger.info("OpenSky: %d airborne contacts within %.0f nm", len(aircraft), radius_nm)
    return aircraft


def count_airborne(bbox: tuple) -> Optional[int]:
    """Number of airborne aircraft in bbox (lat_min, lon_min, lat_max, lon_max).

    None if the query failed, which callers must not confuse with zero: zero
    is what a national grounding looks like.
    """
    url = (f"{_OPENSKY_URL}?lamin={bbox[0]:.4f}&lomin={bbox[1]:.4f}"
           f"&lamax={bbox[2]:.4f}&lomax={bbox[3]:.4f}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "air-picture/1.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
    except (urllib.error.URLError, OSError, ValueError) as exc:
        logger.error("OpenSky national fetch failed: %s", exc)
        return None
    states = data.get("states") or []
    return sum(1 for s in states if not s[8])
