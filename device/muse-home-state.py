#!/usr/bin/env python3
"""Muse gadget drop-in command: a fast snapshot of the house.

No LLM in the path, so it answers in well under a second — good for the
"is anyone home / is the garage open / how warm is it" questions a kitchen
gadget gets asked constantly.

stdin (all optional):

    {}                                  -> every group in GROUPS
    {"groups": ["presence", "climate"]} -> just those
    {"entities": ["sensor.foo"]}        -> those exact entity ids

stdout: a JSON object. Each entity is {"state": ..., "unit": ..., "name": ...};
unavailable entities are reported as such rather than hidden.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

CONF_PATH = os.environ.get("MUSE_HOME_CONF", "/etc/musegadget/hermes.env")
HTTP_TIMEOUT = 10

# Entity groups worth having on the counter.
# Every id here is a placeholder: replace them with your own before installing.
GROUPS = {
    "presence": [
        "person.owner",
        "person.partner",
    ],
    "climate": [
        "sensor.kitchen_temp_temperature",
        "climate.ac",
        "climate.car_climate",
    ],
    "outside": [
        "weather.forecast_home",
        "sensor.car_battery_range",
    ],
    "openings": [
        "binary_sensor.garage_door_contact",
        "lock.car_lock",
    ],
}


def load_conf(path: str) -> dict:
    conf = {}
    try:
        with open(path, errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                conf[key.strip()] = value.strip().strip('"').strip("'")
    except OSError as exc:
        raise SystemExit(json.dumps({
            "error": f"cannot read {path}: {type(exc).__name__}",
        }))
    return conf


def read_state(hass: str, token: str, entity_id: str) -> dict:
    req = urllib.request.Request(f"{hass}/api/states/{entity_id}")
    req.add_header("Authorization", "Bearer " + token)
    try:
        with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
            data = json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {"error": "no such entity"}
        return {"error": f"HTTP {exc.code}"}
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        return {"error": type(exc).__name__}

    attrs = data.get("attributes") or {}
    out = {"state": data.get("state")}
    if "unit_of_measurement" in attrs:
        out["unit"] = attrs["unit_of_measurement"]
    if attrs.get("friendly_name"):
        out["name"] = attrs["friendly_name"]
    if data.get("last_updated"):
        out["updated"] = data["last_updated"]
    return out


def main() -> None:
    raw = sys.stdin.read().strip() or "{}"
    try:
        params = json.loads(raw)
    except ValueError:
        print(json.dumps({"error": "parameters must be a JSON object"}))
        raise SystemExit(1)

    conf = load_conf(CONF_PATH)
    hass = (conf.get("HASS_URL") or "").rstrip("/")
    token = conf.get("HASS_TOKEN")
    if not hass or not token:
        print(json.dumps({"error": f"HASS_URL and HASS_TOKEN must be set in {CONF_PATH}"}))
        raise SystemExit(1)

    wanted = params.get("entities")
    if isinstance(wanted, list) and wanted and all(isinstance(e, str) for e in wanted):
        groups = {"entities": wanted}
    else:
        names = params.get("groups")
        if isinstance(names, list) and names:
            unknown = [n for n in names if n not in GROUPS]
            if unknown:
                print(json.dumps({"error": f"unknown groups: {unknown}",
                                  "known": sorted(GROUPS)}))
                raise SystemExit(1)
            groups = {n: GROUPS[n] for n in names}
        else:
            groups = GROUPS

    all_ids = [e for ids in groups.values() for e in ids]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = dict(zip(all_ids, pool.map(lambda e: read_state(hass, token, e), all_ids)))

    out = {name: {e: results[e] for e in ids} for name, ids in groups.items()}
    print(json.dumps(out, sort_keys=True))


if __name__ == "__main__":
    main()
