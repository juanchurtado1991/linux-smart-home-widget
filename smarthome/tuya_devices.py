"""Tuya / Smart Life device discovery, state, and control (tinytuya).

Many smart plugs and switches sold under other brands are Tuya hardware and work the
same way. Controlling them locally needs each device's local key, which Tuya only
gives out through a Cloud Project (see the README).

discover_devices() merges three sources by device id:
  1. Tuya Cloud device list: names and local keys, but no reliable LAN address.
  2. LAN broadcast scan: each device's current IP and protocol version.
  3. Tuya Cloud device schema: which independent switches a unit has. A 3-gang wall
     switch is ONE device with three boolean datapoints, so it is expanded into one
     entry ("channel") per switch, all sharing the same host and key.

After discovery, reading and switching devices never touches the cloud.

Every public function blocks on network I/O: call them from a worker thread.
"""
import threading
from collections import defaultdict

import tinytuya

from . import config

DEFAULT_VERSION = 3.3
SCAN_MAXRETRY = 6  # tinytuya's own default is higher; devices answer fast on a home LAN

# Tuya's own category codes -- https://developer.tuya.com/en/docs/iot/category-list
CATEGORY_NAMES = {
    "kg": "WallSwitch",
    "cz": "Plug",
    "pc": "Strip",
    "dj": "Bulb",
    "dd": "LightStrip",
}

# a Tuya device accepts one TCP connection at a time, so a poll and a toggle of
# the same physical unit must take turns
_device_locks = defaultdict(threading.Lock)


def load_tuya_credentials():
    data = config.read_json(config.TUYA_CREDENTIALS_FILE)
    return data.get("api_key"), data.get("api_secret"), data.get("region")


def _cloud_client():
    api_key, api_secret, region = load_tuya_credentials()
    if not (api_key and api_secret and region):
        return None
    return tinytuya.Cloud(apiRegion=region, apiKey=api_key, apiSecret=api_secret)


def _switch_dp_ids(cloud, dev_id):
    """The boolean switch_N dp_ids for one device, in order -- everything
    else a wall switch reports (countdown timers, relay_status, etc.) is not
    a toggle we want to expose. Falls back to a single dp_id 1 if the schema
    lookup fails or reports nothing boolean, so a device we can't introspect
    still shows up as one basic on/off row instead of vanishing entirely."""
    try:
        functions = cloud.getdps(dev_id)["result"]["functions"]
    except Exception:
        return [1]
    dp_ids = sorted(
        f["dp_id"] for f in functions
        if f.get("type") == "Boolean" and str(f.get("code", "")).startswith("switch")
        and not str(f.get("code", "")).startswith("switch_inching")
    )
    return dp_ids or [1]


def discover_devices():
    """Blocking: one cloud call for id/name/local_key, one LAN broadcast for
    ip/version, and one dp-schema lookup per matched device to find its
    independent switch channels. Devices the cloud lists but the LAN scan
    doesn't find (powered off, different subnet) are skipped -- same "only
    report what actually answered" behavior as kasa_devices.py."""
    cloud = _cloud_client()
    if cloud is None:
        return []

    cloud_devices = cloud.getdevices()
    if not isinstance(cloud_devices, list):
        return []  # error_json dict -- bad credentials, expired subscription, etc.

    by_id = {dev["id"]: dev for dev in cloud_devices}

    scanned = tinytuya.deviceScan(poll=True, maxretry=SCAN_MAXRETRY)

    results = []
    for host, info in scanned.items():
        dev_id = info.get("gwId")
        cloud_dev = by_id.get(dev_id)
        if not cloud_dev or not cloud_dev.get("key"):
            continue  # found on the LAN but not one of ours / no local_key to control it with

        base_name = cloud_dev.get("name") or dev_id
        base_type = CATEGORY_NAMES.get(cloud_dev.get("category"), cloud_dev.get("category") or "Plug")
        base = {
            "host": host,
            "type": base_type,
            "model": cloud_dev.get("product_name"),
            "local_key": cloud_dev["key"],
            "version": float(info.get("version") or DEFAULT_VERSION),
            "source": "tuya",
        }

        dp_ids = _switch_dp_ids(cloud, dev_id)
        multi = len(dp_ids) > 1
        for dp_id in dp_ids:
            results.append({
                **base,
                "id": f"{dev_id}_{dp_id}",
                "physical_id": dev_id,
                "dps": dp_id,
                "name": f"{base_name} - Switch {dp_id}" if multi else base_name,
                "is_on": None,  # filled in by the first poll -- the LAN scan above can't decrypt dps yet
            })
    return results


def _connect(device):
    # device["id"] is the synthetic per-channel id ("<physical_id>_<dp>"),
    # not the real Tuya device id -- the local protocol handshake needs the
    # actual physical gwId, which for a single-channel device (no
    # physical_id set) just is device["id"] itself
    dev_id = device.get("physical_id", device["id"])
    return tinytuya.Device(
        dev_id=dev_id, address=device.get("host"),
        local_key=device["local_key"], version=device.get("version", DEFAULT_VERSION),
        connection_timeout=4,
    )


def _status_dps(device):
    """dev.status()'s dps dict on success, None on *any* failure -- some
    tinytuya versions raise on a dead host, others just return an
    {"Error": ...} payload with no "dps" key, so both need to read as
    "unreachable" for the rescan fallback below to ever kick in."""
    try:
        result = _connect(device).status()
    except Exception:
        return None
    if not isinstance(result, dict) or "dps" not in result:
        return None
    return result["dps"]


def _rescan_host(physical_id):
    """LAN-only broadcast (no cloud call needed -- we already have the
    local_key) to find a device's *current* IP. DHCP handing out a new
    lease on router restart is the #1 reason a previously-working Tuya
    device suddenly shows as disconnected: the cached host in config.json
    just points at whichever device has that IP now, if anything does.
    Returns the new host, or None if it still doesn't answer."""
    try:
        scanned = tinytuya.deviceScan(poll=False, maxretry=SCAN_MAXRETRY)
    except Exception:
        return None
    for host, info in scanned.items():
        if info.get("gwId") == physical_id:
            return host
    return None


def get_device_states(selected):
    """selected: list of per-channel device dicts (id/host/local_key/version/
    dps -- discover_devices()'s shape). Channels that share a physical_id
    are queried with a single status() call -- Tuya devices only accept one
    TCP connection at a time, so toggling channel 1 and 2 of the same
    physical switch must not open two connections to it in the same round.
    Returns {id: {"is_on", "host"}} for whichever channels actually
    answered, mirroring kasa_devices.get_device_states()."""
    results = {}
    by_physical = {}
    for item in selected:
        if not item.get("host") or not item.get("local_key"):
            continue
        by_physical.setdefault(item.get("physical_id", item["id"]), []).append(item)

    for physical_id, channels in by_physical.items():
        with _device_locks[physical_id]:
            dps = _read_channels(physical_id, channels)
        if dps is None:
            continue
        for item in channels:
            key = str(item.get("dps", 1))
            if key in dps:
                results[item["id"]] = {"is_on": bool(dps[key]), "host": channels[0]["host"]}
    return results


def _read_channels(physical_id, channels):
    dps = _status_dps(channels[0])
    if dps is not None:
        return dps
    new_host = _rescan_host(physical_id)
    if not new_host:
        return None
    for item in channels:
        item["host"] = new_host
    config.update_host(physical_id, new_host)
    return _status_dps(channels[0])


def _send_switch(device, turn_on):
    """True only if the device accepted the command. tinytuya reports most
    failures by *returning* {"Error": ...} instead of raising, so the result
    has to be checked; None is a plain acknowledgement without data."""
    try:
        result = _connect(device).set_status(turn_on, switch=device.get("dps", 1))
    except Exception:
        return False
    return not (isinstance(result, dict) and "Error" in result)


def set_device_state(device, turn_on):
    """device: one channel dict as stored in config.json (needs id/host/
    local_key/version/dps). Returns the host on success, None if the device
    is unreachable or rejected the command."""
    physical_id = device.get("physical_id", device["id"])
    with _device_locks[physical_id]:
        if _send_switch(device, turn_on):
            return device.get("host")
        new_host = _rescan_host(physical_id)
        if not new_host:
            return None
        device["host"] = new_host
        config.update_host(physical_id, new_host)
        return new_host if _send_switch(device, turn_on) else None
