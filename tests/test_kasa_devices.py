from types import SimpleNamespace

import pytest

from smarthome import config, network
from smarthome import kasa_devices as kasa


class FakeDevice:
    def __init__(self, device_id, host, is_on=False):
        self.device_id, self.host, self.is_on, self.modules = device_id, host, is_on, {}

    async def update(self):
        pass

    async def turn_on(self):
        self.is_on = True

    async def turn_off(self):
        self.is_on = False


@pytest.fixture
def lan(monkeypatch):
    """host -> device, as the network looks right now."""
    devices = {}

    async def discover_single(host, **_):
        return devices.get(host)

    async def discover(target, **_):
        return dict(devices) if target == "192.0.2.255" else {}

    monkeypatch.setattr(kasa, "Discover", SimpleNamespace(discover_single=discover_single, discover=discover))
    monkeypatch.setattr(kasa, "broadcast_addresses", lambda: ["192.0.2.255"])
    return devices


def test_devices_that_swapped_ips_are_not_mixed_up(lan):
    selected = [{"id": "a", "host": "192.0.2.1"}, {"id": "b", "host": "192.0.2.2"}]
    config.save_config({"selected": selected})
    lan["192.0.2.1"] = FakeDevice("b", "192.0.2.1", is_on=True)
    lan["192.0.2.2"] = FakeDevice("a", "192.0.2.2", is_on=False)

    states = kasa.get_device_states(selected)

    assert (states["a"]["host"], states["a"]["is_on"]) == ("192.0.2.2", False)
    assert (states["b"]["host"], states["b"]["is_on"]) == ("192.0.2.1", True)
    assert [d["host"] for d in config.load_config()["selected"]] == ["192.0.2.2", "192.0.2.1"]


def test_command_goes_to_the_right_device_after_an_ip_change(lan):
    wrong = lan["192.0.2.1"] = FakeDevice("b", "192.0.2.1")
    right = lan["192.0.2.2"] = FakeDevice("a", "192.0.2.2")
    assert kasa.set_device_state("a", "192.0.2.1", True) == "192.0.2.2"
    assert (right.is_on, wrong.is_on) == (True, False)


def test_unreachable_device_fails(lan):
    assert kasa.set_device_state("a", "192.0.2.1", True) is None
    assert kasa.get_device_states([{"id": "a", "host": "192.0.2.1"}]) == {}


def test_broadcast_skips_vpn_tunnels(monkeypatch):
    output = """[
      {"ifname": "wlan0", "operstate": "UP",
       "addr_info": [{"local": "192.0.2.7", "broadcast": "192.0.2.255"}]},
      {"ifname": "tun0", "operstate": "UNKNOWN", "addr_info": [{"local": "198.51.100.2"}]}]"""
    monkeypatch.setattr(network.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=output))
    assert network.broadcast_addresses() == ["192.0.2.255"]


def test_broadcast_falls_back_without_ip_command(monkeypatch):
    def missing(*_, **__):
        raise FileNotFoundError
    monkeypatch.setattr(network.subprocess, "run", missing)
    assert network.broadcast_addresses() == [network.GLOBAL_BROADCAST]
