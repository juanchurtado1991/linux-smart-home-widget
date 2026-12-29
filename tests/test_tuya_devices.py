import pytest

from smarthome import config
from smarthome import tuya_devices as tuya

OFFLINE = {"Error": "Network Error: Device Unreachable", "Err": "905", "Payload": None}


class FakeNetwork:
    """Stands in for tinytuya: devices keyed by their current address."""

    def __init__(self):
        self.devices = {}    # host -> {"id", "dps"}
        self.connections = []

    def Device(self, dev_id, address, **_):
        network = self
        network.connections.append((dev_id, address))

        class Device:
            def _unit(self):
                unit = network.devices.get(address)
                return unit if unit and unit["id"] == dev_id else None

            def status(self):
                unit = self._unit()
                return {"dps": dict(unit["dps"])} if unit else OFFLINE

            def set_status(self, on, switch):
                unit = self._unit()
                if not unit:
                    return OFFLINE  # tinytuya returns errors, it does not raise them
                unit["dps"][str(switch)] = on
                return None

        return Device()

    def deviceScan(self, **_):
        return {host: {"gwId": unit["id"], "version": "3.4"} for host, unit in self.devices.items()}


@pytest.fixture
def network(monkeypatch):
    fake = FakeNetwork()
    monkeypatch.setattr(tuya, "tinytuya", fake)
    return fake


def channel(number, host="10.0.0.5"):
    return {"id": f"wall_{number}", "physical_id": "wall", "dps": number,
            "host": host, "local_key": "test-key", "version": 3.4}


def test_command_reaches_only_its_own_channel(network):
    network.devices["10.0.0.5"] = {"id": "wall", "dps": {"1": False, "2": False}}
    assert tuya.set_device_state(channel(2), True) == "10.0.0.5"
    assert network.devices["10.0.0.5"]["dps"] == {"1": False, "2": True}


def test_returned_error_is_a_failure(network):
    assert tuya.set_device_state(channel(1), True) is None


def test_command_follows_a_device_to_its_new_ip(network):
    config.save_config({"selected": [channel(1), channel(2)]})
    network.devices["10.0.0.9"] = {"id": "wall", "dps": {"1": False, "2": False}}
    assert tuya.set_device_state(channel(1), True) == "10.0.0.9"
    assert network.devices["10.0.0.9"]["dps"]["1"] is True
    assert {d["host"] for d in config.load_config()["selected"]} == {"10.0.0.9"}


def test_channels_of_one_unit_share_one_connection(network):
    network.devices["10.0.0.5"] = {"id": "wall", "dps": {"1": True, "2": False}}
    states = tuya.get_device_states([channel(1), channel(2)])
    assert {k: v["is_on"] for k, v in states.items()} == {"wall_1": True, "wall_2": False}
    assert len(network.connections) == 1


def test_offline_device_is_left_out(network):
    assert tuya.get_device_states([channel(1)]) == {}


def test_discovery_expands_a_multi_gang_switch(network, monkeypatch):
    class Cloud:
        def getdevices(self):
            return [{"id": "wall", "name": "Kitchen", "key": "test-key", "category": "kg"},
                    {"id": "gone", "name": "Not on this network", "key": "test-key"}]

        def getdps(self, _):
            return {"result": {"functions": [
                {"code": "switch_2", "type": "Boolean", "dp_id": 2},
                {"code": "switch_1", "type": "Boolean", "dp_id": 1},
                {"code": "countdown_1", "type": "Integer", "dp_id": 9},
                {"code": "switch_inching", "type": "Boolean", "dp_id": 19},
            ]}}

    monkeypatch.setattr(tuya, "_cloud_client", Cloud)
    network.devices["10.0.0.5"] = {"id": "wall", "dps": {}}
    found = tuya.discover_devices()
    assert [(d["id"], d["name"], d["type"]) for d in found] == [
        ("wall_1", "Kitchen - Switch 1", "WallSwitch"),
        ("wall_2", "Kitchen - Switch 2", "WallSwitch"),
    ]
