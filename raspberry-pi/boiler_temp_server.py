#!/usr/bin/python3
"""
Boiler temperature REST service.

Reads two DS18B20 sensors directly from the Raspberry Pi's 1-Wire bus (kernel
w1-gpio driver, exposed under /sys/bus/w1/devices) and serves the averaged
readings over HTTP on port 8080.

Sensor-to-role mapping (which physical sensor is TOP / BOTTOM) is done by the
sensors' unique 1-Wire IDs, e.g. 28-0123456789ab. Configure them with the
environment variables TOP_SENSOR_ID and BOTTOM_SENSOR_ID (see boiler_sensor.service
and /etc/default/boiler_sensor). Run `boiler_temp_server.py --list` to see the
sensors currently detected and their temperatures.
"""

import glob
import json
import logging
import os
import sys
import threading
import time

from bottle import route, run, response

W1_DEVICES_DIR = os.environ.get("W1_DEVICES_DIR", "/sys/bus/w1/devices")
TOP_SENSOR_ID = os.environ.get("TOP_SENSOR_ID", "").strip()
BOTTOM_SENSOR_ID = os.environ.get("BOTTOM_SENSOR_ID", "").strip()
SAMPLE_INTERVAL = 2  # seconds between samples
PORT = int(os.environ.get("BOILER_PORT", "8080"))
CACHE_SIZE = 150  # 150 samples at one sample every two seconds = 5 minutes
NO_DATA = -9999

# Values a DS18B20 returns when something is wrong (power-on reset value / bus error)
BAD_READINGS_C = (85.0, -127.0)

latest_temperatures = []
cache_lock = threading.Lock()
logger = logging.getLogger("boiler")


def list_sensor_ids():
    """Return the IDs of all DS18B20 (family code 28) sensors on all 1-Wire buses."""
    paths = glob.glob(os.path.join(W1_DEVICES_DIR, "28-*"))
    return sorted(os.path.basename(p) for p in paths)


def read_sensor(sensor_id):
    """Read one sensor. Returns the temperature in Celsius, or None on any failure."""
    path = os.path.join(W1_DEVICES_DIR, sensor_id, "w1_slave")
    try:
        with open(path) as f:
            lines = f.read().strip().splitlines()
    except OSError as e:
        logger.warning("Could not read sensor %s: %s", sensor_id, e)
        return None
    # Format:
    #   72 01 4b 46 7f ff 0e 10 57 : crc=57 YES
    #   72 01 4b 46 7f ff 0e 10 57 t=23125
    if len(lines) < 2 or not lines[0].endswith("YES"):
        logger.warning("Bad CRC / malformed data from sensor %s: %r", sensor_id, lines)
        return None
    pos = lines[1].find("t=")
    if pos < 0:
        logger.warning("No temperature in data from sensor %s: %r", sensor_id, lines)
        return None
    try:
        temp = int(lines[1][pos + 2:]) / 1000.0
    except ValueError:
        logger.warning("Unparsable temperature from sensor %s: %r", sensor_id, lines)
        return None
    if temp in BAD_READINGS_C:
        logger.warning("Sensor %s returned the error value %s, ignoring", sensor_id, temp)
        return None
    return temp


def resolve_sensor_ids():
    """Decide which sensor ID is TOP and which is BOTTOM."""
    top, bottom = TOP_SENSOR_ID, BOTTOM_SENSOR_ID
    if top and bottom:
        return top, bottom
    found = list_sensor_ids()
    if len(found) < 2:
        return top or None, bottom or None
    # Fallback when not configured: guess by ID order. This may swap TOP and BOTTOM!
    logger.warning(
        "TOP_SENSOR_ID / BOTTOM_SENSOR_ID are not set. Guessing from the sorted ID list %s "
        "(BOTTOM=first, TOP=second). Set them explicitly to be sure.", found)
    return top or found[1], bottom or found[0]


def read_sensors_loop():
    global latest_temperatures
    missing_logged_at = 0
    while True:
        try:
            top_id, bottom_id = resolve_sensor_ids()
            if not top_id or not bottom_id:
                if time.time() - missing_logged_at > 300:
                    logger.warning("Sensors not found on the 1-Wire bus (found: %s)", list_sensor_ids())
                    missing_logged_at = time.time()
                time.sleep(SAMPLE_INTERVAL)
                continue
            top = read_sensor(top_id)
            bottom = read_sensor(bottom_id)
            if top is not None and bottom is not None:
                with cache_lock:
                    latest_temperatures.append({"TOP": top, "BOTTOM": bottom, "ts": time.time()})
                    del latest_temperatures[:-CACHE_SIZE]
        except Exception:  # never let the reader thread die
            logger.exception("Unexpected error in sensor reader loop")
        time.sleep(SAMPLE_INTERVAL)


def snapshot():
    with cache_lock:
        return list(latest_temperatures)


def average(samples, key):
    return sum(d[key] for d in samples) / len(samples)


@route("/boiler_temp/current")
def get_temperature_summary():
    samples = snapshot()
    if not samples:
        return str(NO_DATA)
    cur_time = time.time()
    min_ts = min(d["ts"] for d in samples)
    max_ts = max(d["ts"] for d in samples)
    return {
        "TOP": average(samples, "TOP"),
        "BOTTOM": average(samples, "BOTTOM"),
        "minTS": min_ts,
        "maxTS": max_ts,
        "minTS_rel": cur_time - min_ts,
        "maxTS_rel": cur_time - max_ts,
        "len(latest_temperatures)": len(samples),
    }


@route("/boiler_temp/sensor1")
def get_temperature_sensor1():
    samples = snapshot()
    return str(average(samples, "TOP")) if samples else str(NO_DATA)


@route("/boiler_temp/sensor2")
def get_temperature_sensor2():
    samples = snapshot()
    return str(average(samples, "BOTTOM")) if samples else str(NO_DATA)


@route("/boiler_temp/dump_cache")
def dump_cache():
    response.content_type = "application/json"
    return json.dumps(snapshot())


def list_sensors():
    ids = list_sensor_ids()
    if not ids:
        print("No DS18B20 sensors found under %s" % W1_DEVICES_DIR)
        print("Check the wiring and that 'dtoverlay=w1-gpio' is in /boot/firmware/config.txt (then reboot).")
        return 1
    for sensor_id in ids:
        temp = read_sensor(sensor_id)
        role = " (TOP)" if sensor_id == TOP_SENSOR_ID else " (BOTTOM)" if sensor_id == BOTTOM_SENSOR_ID else ""
        print("%s%s: %s" % (sensor_id, role, "read error" if temp is None else "%.3f C" % temp))
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    if "--list" in sys.argv:
        sys.exit(list_sensors())

    threading.Thread(target=read_sensors_loop, daemon=True).start()
    run(host="0.0.0.0", port=PORT)
