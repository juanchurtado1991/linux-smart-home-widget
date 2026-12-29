"""Kasa/Tapo device discovery, state, and control (python-kasa).

Kasa devices need no credentials. Tapo devices need the TP-Link account
email/password for a handshake on the local network. python-kasa is asyncio-native;
every public function here is a plain blocking call, so run it from a worker thread.
"""
import asyncio

from kasa import Discover, Module

from . import config
from .network import broadcast_addresses

DISCOVERY_TIMEOUT = 5
DIRECT_TIMEOUT = 2  # trying a device's last-known host before a full rescan


def load_tapo_credentials():
    data = config.read_json(config.TAPO_CREDENTIALS_FILE)
    return data.get("email"), data.get("password")


def _creds_kwargs():
    email, password = load_tapo_credentials()
    return {"username": email, "password": password} if email and password else {}


def _device_type_name(device_type):
    # kasa.DeviceType.WallSwitch -> "WallSwitch", used both to pick an
    # icon and to show a friendly-enough label under the device name
    return str(device_type).rsplit(".", 1)[-1]


def _brightness_of(dev):
    """The device's current brightness (1-100) if it is dimmable -- Kasa/Tapo
    dimmer switches, bulbs and light strips all expose it through the common
    Light module's "brightness" feature -- or None for a plain on/off device
    (plugs and HS200-style wall switches either have no Light module or one
    without that feature)."""
    try:
        light = dev.modules.get(Module.Light)
        if light is not None and light.has_feature("brightness"):
            return int(light.brightness)
    except Exception:
        pass
    return None


def _state_of(dev):
    return {"is_on": dev.is_on, "host": dev.host, "brightness": _brightness_of(dev)}


async def _scan():
    """{host: device} for everything that answers on any local network."""
    scans = await asyncio.gather(
        *(Discover.discover(target=target, discovery_timeout=DISCOVERY_TIMEOUT, **_creds_kwargs())
          for target in broadcast_addresses()),
        return_exceptions=True)
    return {host: dev for scan in scans if isinstance(scan, dict) for host, dev in scan.items()}


async def _discover_async():
    devices = await _scan()
    results = []
    for host, dev in devices.items():
        try:
            await dev.update()
        except Exception:
            continue
        results.append({
            "id": dev.device_id,
            "host": host,
            "name": dev.alias or host,
            "type": _device_type_name(dev.device_type),
            "model": dev.model,
            "is_on": dev.is_on,
            "source": "kasa",
        })
    return results


def discover_devices():
    """Blocking: scans the local network for every Kasa/Tapo device it can
    reach. Run from a background thread."""
    return asyncio.run(_discover_async())


async def _connect_known(device_id, host):
    """Fast path: reconnect straight to a device's last-known IP instead
    of a full broadcast scan. Returns None (not an exception) if that
    host is unreachable or turned out to be a different device -- the
    caller falls back to discovery in that case (DHCP can reassign IPs)."""
    if not host:
        return None
    try:
        dev = await Discover.discover_single(host, discovery_timeout=DIRECT_TIMEOUT, **_creds_kwargs())
    except Exception:
        return None
    if dev is None or dev.device_id != device_id:
        return None
    try:
        await dev.update()
    except Exception:
        return None
    return dev


async def _get_device_states_async(selected):
    results = {}
    missing = []

    async def try_direct(item):
        dev = await _connect_known(item["id"], item.get("host"))
        if dev:
            results[item["id"]] = _state_of(dev)
        else:
            missing.append(item)

    await asyncio.gather(*(try_direct(item) for item in selected))

    if missing:
        try:
            devices = await _scan()
        except Exception:
            devices = {}
        wanted_ids = {item["id"] for item in missing}
        for dev in devices.values():
            try:
                await dev.update()
            except Exception:
                continue
            if dev.device_id in wanted_ids:
                results[dev.device_id] = _state_of(dev)
                config.update_host(dev.device_id, dev.host)

    return results


def get_device_states(selected):
    """selected: list of {"id", "host"}, where host is only the last known address.

    Returns {id: {"is_on", "host", "brightness"}} for the devices that answered;
    brightness is None when the device can't be dimmed. A missing id means the device
    didn't answer this time, not that it was removed."""
    return asyncio.run(_get_device_states_async(selected))


async def _find_device(device_id, host):
    dev = await _connect_known(device_id, host)
    if dev is None:
        devices = await _scan()
        dev = next((d for d in devices.values() if d.device_id == device_id), None)
        if dev:
            await dev.update()
            config.update_host(device_id, dev.host)
    return dev


async def _set_device_state_async(device_id, host, turn_on):
    dev = await _find_device(device_id, host)
    if dev is None:
        return None
    if turn_on:
        await dev.turn_on()
    else:
        await dev.turn_off()
    await dev.update()
    return dev.host


def set_device_state(device_id, host, turn_on):
    """Returns the device's (possibly updated) host on success, or None if
    it couldn't be reached at all."""
    return asyncio.run(_set_device_state_async(device_id, host, turn_on))


async def _set_device_brightness_async(device_id, host, brightness):
    dev = await _find_device(device_id, host)
    if dev is None:
        return None
    light = dev.modules.get(Module.Light)
    if light is None or not light.has_feature("brightness"):
        return None
    await light.set_brightness(max(1, min(100, int(brightness))))
    await dev.update()
    return dev.host


def set_device_brightness(device_id, host, brightness):
    """Sets brightness (1-100) on a dimmable Kasa/Tapo device. Same contract
    as set_device_state(): returns the (possibly updated) host on success,
    None if unreachable or not dimmable. Blocking -- background thread only."""
    return asyncio.run(_set_device_brightness_async(device_id, host, brightness))
