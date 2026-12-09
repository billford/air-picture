"""FAA aircraft registry: which ICAO hex codes belong to helicopters.

The FAA publishes every US civil registration as a daily zip
(ReleasableAircraft.zip, about 70 MB). MASTER.txt carries each aircraft's
Mode S hex, its type (6 = rotorcraft) and its registrant; ACFTREF.txt maps the
model code to a maker and model. refresh() keeps only the rotorcraft, about
30,000 of them, in a small JSON file beside the database.

The report is public, so the registrant's name is kept only when it is an
organisation: a corporation, LLC, non-citizen corporation or government.
Individuals, partnerships and co-owners are stored as None and never reach
the file, let alone the briefing.

lookup() never raises and never downloads: a report must not wait on, or fail
for, a 70 MB file. ensure_fresh() is the one place that downloads, and it
keeps the old file when the download fails.
"""

import csv
import io
import json
import logging
import time
import urllib.request
import zipfile
from pathlib import Path
from typing import Optional

import config

logger = logging.getLogger(__name__)

REGISTRY_URL = "https://registry.faa.gov/database/ReleasableAircraft.zip"
# The registry site refuses urllib's default User-Agent.
_USER_AGENT = "Mozilla/5.0 (compatible; air-picture registry refresh)"
MAX_AGE_DAYS = 30

TYPE_ROTORCRAFT = "6"
# TYPE REGISTRANT codes whose names are organisations, safe to publish:
# 3 corporation, 5 government, 7 LLC, 8 non-citizen corporation.
# Left out: 1 individual, 2 partnership, 4 co-owned, 9 non-citizen co-owned.
_ORG_REGISTRANTS = {"3", "5", "7", "8"}

# Read once per process. Tests clear it.
_CACHE: dict = {}


def _path() -> Path:
    return Path(config.ROTORCRAFT_PATH)


def parse(zip_bytes: bytes) -> dict:
    """{hex: {"reg", "make", "model", "operator"}} for every rotorcraft."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        models = {}
        with zf.open("ACFTREF.txt") as f:
            for row in csv.reader(io.TextIOWrapper(f, encoding="utf-8-sig")):
                if len(row) > 2:
                    models[row[0].strip()] = (row[1].strip(), row[2].strip())

        out = {}
        with zf.open("MASTER.txt") as f:
            reader = csv.reader(io.TextIOWrapper(f, encoding="utf-8-sig"))
            col = {name.strip(): i for i, name in enumerate(next(reader))}
            for row in reader:
                if len(row) <= col["MODE S CODE HEX"]:
                    continue
                if row[col["TYPE AIRCRAFT"]].strip() != TYPE_ROTORCRAFT:
                    continue
                hex_code = row[col["MODE S CODE HEX"]].strip().upper()
                if not hex_code:
                    continue
                make, model = models.get(row[col["MFR MDL CODE"]].strip(), ("", ""))
                org = row[col["TYPE REGISTRANT"]].strip() in _ORG_REGISTRANTS
                out[hex_code] = {
                    "reg": "N" + row[col["N-NUMBER"]].strip(),
                    "make": " ".join(make.split()),
                    "model": " ".join(model.split()),
                    "operator": " ".join(row[col["NAME"]].split()) if org else None,
                }
    return out


def refresh() -> int:
    """Download the registry and rewrite the rotorcraft file. Returns its size."""
    req = urllib.request.Request(REGISTRY_URL, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=300) as resp:
        data = resp.read()
    rotorcraft = parse(data)
    if not rotorcraft:
        # A changed file layout would otherwise replace a good list with nothing.
        raise ValueError("FAA registry parsed to zero rotorcraft; keeping the old list")
    tmp = _path().with_suffix(".tmp")
    tmp.write_text(json.dumps(rotorcraft, separators=(",", ":")), encoding="utf-8")
    tmp.replace(_path())
    _CACHE["rotorcraft"] = rotorcraft
    logger.info("FAA registry refreshed: %d rotorcraft", len(rotorcraft))
    return len(rotorcraft)


def ensure_fresh(max_age_days: float = MAX_AGE_DAYS) -> None:
    """Refresh when the file is missing or older than max_age_days. Never raises."""
    path = _path()
    if path.exists() and time.time() - path.stat().st_mtime < max_age_days * 86400:
        return
    try:
        refresh()
    except Exception as e:  # pylint: disable=broad-exception-caught
        logger.warning("FAA registry refresh failed (%s); %s", e,
                       "using the old list" if path.exists() else "no helicopter list yet")


def load() -> dict:
    """The rotorcraft table, read once per process. {} if there is none."""
    if "rotorcraft" not in _CACHE:
        try:
            _CACHE["rotorcraft"] = json.loads(_path().read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            logger.warning("No rotorcraft list at %s (%s)", _path(), e)
            _CACHE["rotorcraft"] = {}
    return _CACHE["rotorcraft"]


def lookup(icao_hex: str) -> Optional[dict]:
    """Registry entry if icao_hex is a US-registered helicopter, else None."""
    return load().get((icao_hex or "").upper())
