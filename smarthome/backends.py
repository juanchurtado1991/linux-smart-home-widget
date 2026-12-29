"""One interface over every brand.

A backend is anything with these three calls. They block on network I/O, so run them
from a worker thread:

    get_states(devices)            -> {id: {"is_on", "host", "brightness"?}}
    set_state(device, on)          -> host on success, None if the device did not confirm
    set_brightness(device, value)  -> host on success, None on failure

To add a brand, write its module and register it in load().
"""


class KasaBackend:
    def get_states(self, devices):
        from . import kasa_devices
        return kasa_devices.get_device_states(devices)

    def set_state(self, device, on):
        from . import kasa_devices
        return kasa_devices.set_device_state(device["id"], device.get("host"), on)

    def set_brightness(self, device, value):
        from . import kasa_devices
        return kasa_devices.set_device_brightness(device["id"], device.get("host"), value)


class TuyaBackend:
    def get_states(self, devices):
        from . import tuya_devices
        return tuya_devices.get_device_states(devices)

    def set_state(self, device, on):
        from . import tuya_devices
        return tuya_devices.set_device_state(device, on)

    def set_brightness(self, device, value):
        return None  # Tuya dimmers are not supported yet


def load(demo=False):
    if demo:
        from .demo import DemoBackend
        backend = DemoBackend()
        return {"kasa": backend, "tuya": backend}
    return {"kasa": KasaBackend(), "tuya": TuyaBackend()}
