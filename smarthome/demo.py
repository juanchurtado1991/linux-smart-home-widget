"""Simulated devices, to try the interface without any hardware (--demo)."""
import time

DEVICES = [
    {"id": "demo-lamp", "name": "Living room lamp", "type": "Dimmer", "source": "kasa"},
    {"id": "demo-wall_1", "physical_id": "demo-wall", "name": "Kitchen - Switch 1",
     "type": "WallSwitch", "source": "tuya"},
    {"id": "demo-wall_2", "physical_id": "demo-wall", "name": "Kitchen - Switch 2",
     "type": "WallSwitch", "source": "tuya"},
    {"id": "demo-plug", "name": "Desk plug", "type": "Plug", "source": "tuya"},
    {"id": "demo-offline", "name": "Garage plug", "type": "Plug", "source": "kasa"},
]


class DemoBackend:
    LATENCY = 0.3

    def __init__(self):
        self.states = {
            "demo-lamp": {"is_on": True, "host": "demo", "brightness": 65},
            "demo-wall_1": {"is_on": True, "host": "demo"},
            "demo-wall_2": {"is_on": False, "host": "demo"},
            "demo-plug": {"is_on": False, "host": "demo"},
        }  # demo-offline never answers

    def get_states(self, devices):
        time.sleep(self.LATENCY)
        return {d["id"]: dict(self.states[d["id"]]) for d in devices if d["id"] in self.states}

    def set_state(self, device, on):
        time.sleep(self.LATENCY)
        if device["id"] not in self.states:
            return None
        self.states[device["id"]]["is_on"] = on
        return "demo"

    def set_brightness(self, device, value):
        time.sleep(self.LATENCY)
        if device["id"] not in self.states:
            return None
        self.states[device["id"]]["brightness"] = value
        return "demo"
