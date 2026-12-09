"""Drones for the daily report, from drone-watch.

drone-watch is a separate project (on xmas) that listens for FAA Remote ID,
the broadcast every drone over 250 g must send. It keeps a retained MQTT
message, drone_watch/visits, holding the last 48 hours of visits and
refreshed every few minutes. The report reads it once.

The report is public (site, Facebook, email), so this passes on what flew,
when, how high and how fast, and nothing about where: no positions and no
distances from the receivers, which sit at a house.

summarize() never raises. Drones are one section of the briefing, and a
broker that is down must not cost the day its report; the section then says
the data was unavailable instead of claiming an empty sky.
"""

import json
import logging
import threading
import time
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

import config

logger = logging.getLogger(__name__)

TZ = ZoneInfo("America/New_York")
# drone-watch republishes every 5 minutes; older than this, it has stopped.
STALE_S = 3600


def fetch(timeout: float = 10.0) -> Optional[dict]:
    """The retained drone_watch/visits payload, or None."""
    if not config.DRONE_MQTT_HOST:
        return None
    import paho.mqtt.client as mqtt  # pylint: disable=import-outside-toplevel

    got: dict = {}
    done = threading.Event()

    def on_connect(client, _userdata, _flags, reason_code, _properties):
        if reason_code.is_failure:
            got["error"] = f"broker refused: {reason_code}"
            done.set()
        else:
            client.subscribe(config.DRONE_MQTT_TOPIC)

    def on_message(_client, _userdata, msg):
        try:
            got["payload"] = json.loads(msg.payload)
        except ValueError as e:
            got["error"] = f"bad payload: {e}"
        done.set()

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"air-picture-{int(time.time())}")
    if config.DRONE_MQTT_USER:
        client.username_pw_set(config.DRONE_MQTT_USER, config.DRONE_MQTT_PASS)
    client.on_connect = on_connect
    client.on_message = on_message
    try:
        client.connect(config.DRONE_MQTT_HOST, config.DRONE_MQTT_PORT, keepalive=30)
        client.loop_start()
        done.wait(timeout)
    except OSError as e:
        got["error"] = str(e)
    finally:
        client.loop_stop()
        client.disconnect()
    if "error" in got or "payload" not in got:
        logger.warning("drone-watch visits unavailable: %s", got.get("error", "no retained message"))
        return None
    return got["payload"]


def _clock(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%I:%M %p").lstrip("0")


def _name(v: dict) -> str:
    serial = v.get("serial") or ""
    return f"{v.get('label') or 'unknown'} {serial[-6:]}".strip() if serial else (
        f"{v.get('label') or 'unknown'} (no serial heard)")


def _line(v: dict) -> str:
    dur = round(max(0, v["end"] - v["start"]))
    parts = [f"  {_clock(v['start'])}, heard for {dur} s", _name(v)]
    if v.get("ua_type"):
        parts.append(v["ua_type"].lower())
    if v.get("positioned"):
        if v.get("max_height_m") is not None:
            parts.append(f"up to {v['max_height_m']} m ({v['max_height_m'] * 3.281:,.0f} ft) above takeoff")
        if v.get("max_speed_ms") is not None:
            parts.append(f"{v['max_speed_ms']:.0f} m/s ({v['max_speed_ms'] * 1.944:.0f} kts)")
    else:
        parts.append("identity only, no position heard")
    return " — ".join(parts)


def format_visits(payload: Optional[dict], start: datetime, end: datetime) -> str:
    """Prompt text for visits overlapping [start, end]."""
    if payload is None:
        return "Drone data unavailable today (drone-watch could not be reached)."
    lo, hi = start.timestamp(), end.timestamp()
    visits = [v for v in payload.get("visits", []) if v["end"] >= lo and v["start"] <= hi]
    stale = ""
    updated = payload.get("updated")
    if updated is None or hi - updated > STALE_S:
        when = _clock(updated) if updated else "unknown"
        stale = f"\n  (Data last refreshed {when}; drone-watch may have been down, so this may be incomplete.)"
    if not visits:
        return "No drones heard." + stale
    drones = {v["drone_id"] for v in visits}
    labels = sorted({v.get("label") or "unknown" for v in visits})
    head = (f"{len(visits)} visit{'s' * (len(visits) != 1)} by {len(drones)} "
            f"drone{'s' * (len(drones) != 1)} ({', '.join(labels)}):")
    return "\n".join([head] + [_line(v) for v in visits]) + stale


def summarize(start: datetime, end: datetime) -> str:
    """DRONES section input for the report. Never raises."""
    if not config.DRONE_MQTT_HOST:
        return "Drone monitoring not configured."
    try:
        return format_visits(fetch(), start, end)
    except Exception as e:  # pylint: disable=broad-exception-caught
        logger.warning("drone summary failed: %s", e)
        return "Drone data unavailable today."
