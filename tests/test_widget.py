"""Drives the real GTK window against simulated devices. Needs a display (or xvfb-run)."""
import time

import pytest

gi = pytest.importorskip("gi")
try:
    gi.require_version("Gtk", "3.0")
    from smarthome import widget as widget_module
    from smarthome.widget import GLib, Gtk, SmartHomeWindow
except (ImportError, ValueError):
    pytest.skip("GTK 3 is not installed", allow_module_level=True)
if not Gtk.init_check()[0]:
    pytest.skip("no display", allow_module_level=True)


def wait_for(condition, timeout=5):
    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        context.iteration(False)
        time.sleep(0.002)


@pytest.fixture
def window(monkeypatch):
    monkeypatch.setattr(widget_module.backends, "load", _load_fast_demo)
    win = SmartHomeWindow(demo=True)
    win.show_all()
    wait_for(lambda: not win.polling)
    yield win
    wait_for(lambda: not win.polling)
    win.destroy()


def _load_fast_demo(_demo):
    from smarthome.demo import DemoBackend
    backend = DemoBackend()
    backend.LATENCY = 0.05
    return {"kasa": backend, "tuya": backend}


def switch_of(win, device_id):
    return win._row_widgets[device_id][3]


def test_first_poll_fills_the_rows(window):
    assert switch_of(window, "demo-lamp").get_state() is True
    assert switch_of(window, "demo-wall_2").get_state() is False
    assert switch_of(window, "demo-offline").get_sensitive() is False
    assert window._row_widgets["demo-lamp"][4].get_value() == 65


def test_toggle_updates_at_once_and_reaches_the_device(window):
    switch_of(window, "demo-plug").set_active(True)
    assert window.state["demo-plug"]["is_on"] is True
    assert window.state["demo-plug"]["switching"] is True
    wait_for(lambda: not window.state["demo-plug"]["switching"])
    assert window.backends["tuya"].states["demo-plug"]["is_on"] is True


def test_failed_toggle_rolls_back(window):
    window.backends["tuya"].set_state = lambda device, on: None
    switch_of(window, "demo-plug").set_active(True)
    wait_for(lambda: not window.state["demo-plug"]["switching"])
    assert window.state["demo-plug"]["is_on"] is False
    assert switch_of(window, "demo-plug").get_state() is False


def test_stale_poll_does_not_undo_a_toggle(window):
    before = dict(window._gen)
    stale = {k: dict(v) for k, v in window.backends["tuya"].states.items()}
    switch_of(window, "demo-plug").set_active(True)
    wait_for(lambda: not window.state["demo-plug"]["switching"])
    window._on_poll_done(stale, before)
    assert window.state["demo-plug"]["is_on"] is True


def test_brightness_is_sent(window):
    window._row_widgets["demo-lamp"][4].set_value(20)
    wait_for(lambda: window.backends["kasa"].states["demo-lamp"]["brightness"] == 20)
    wait_for(lambda: not window.state["demo-lamp"]["dimming"])


def test_all_off(window):
    window.all_off_btn.clicked()
    wait_for(lambda: not any(s["is_on"] for s in window.backends["kasa"].states.values()))
    wait_for(lambda: not window.all_off_btn.get_sensitive())
