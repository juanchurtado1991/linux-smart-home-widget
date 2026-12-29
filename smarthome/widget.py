"""The desktop widget: a GTK 3 card listing devices with their controls.

Every backend call is blocking network I/O and runs in a worker thread. Toggles
update the UI at once and roll back if the device doesn't confirm.
"""
import threading
from concurrent.futures import ThreadPoolExecutor

from . import backends, config, desktop_layer, theme

desktop_layer.choose_backend()  # must run before GTK is imported

import gi  # noqa: E402

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

WIDTH, HEIGHT = 320, 280
RADIUS = 28
ACCENT = "#0A84FF"

GAP_X, GAP_Y = 24, 56  # default position

COL_CARD = "rgba(20, 20, 22, 0.72)"
COL_BORDER = "rgba(255,255,255,0.08)"

POLL_INTERVAL_SECONDS = 15
BRIGHTNESS_DEBOUNCE_MS = 300

# Kasa/Tapo types that are dimmable by nature: their brightness slider shows
# up right away (insensitive until the first poll), any other Kasa/Tapo
# device gets one as soon as a poll reports a brightness for it. Tuya has no
# brightness support yet (its dimmer DP isn't discovered/stored), so Tuya
# rows never get a slider.
DIMMABLE_TYPES = {"Dimmer", "Bulb", "LightStrip"}

DEVICE_TYPE_ICONS = {
    "Plug": "battery-full-charged-symbolic",
    "Strip": "battery-full-charged-symbolic",
    "WallSwitch": "system-shutdown-symbolic",
    "Dimmer": "display-brightness-symbolic",
    "Bulb": "weather-clear-symbolic",
    "LightStrip": "weather-clear-symbolic",
    "Fan": "weather-windy-symbolic",
}
DEVICE_DEFAULT_ICON = "battery-full-charged-symbolic"

BASE = {
    "card_margin": 10,
    "body_margin": 16,
    "card_spacing": 10,
    "grip_size": 14,
    "resize_margin": 8,
    "device_label": 14,
    "device_sub": 11,
    "empty_state": 13,
    "sync_status": 10,
    "slider_trough": 3,
    "slider_knob": 12,
    "pill_font": 11,
    "pill_pad_y": 2,
    "pill_pad_x": 10,
}


def build_css(scale=1.0):
    def s(key):
        return round(BASE[key] * scale, 1)

    return f"""
window.home-window {{ background-color: transparent; }}
box.home-card {{
  background-color: {COL_CARD};
  border: 1px solid {COL_BORDER};
  border-radius: {RADIUS}px;
}}
box.home-card.selected {{ border: 2px solid {ACCENT}; }}
label.sync-status {{ color: rgba(255,255,255,0.3); font-size: {s("sync_status")}px; }}
label.device-name {{ color: #E5E5E7; font-size: {s("device_label")}px; }}
label.device-name.offline {{ color: rgba(255,255,255,0.35); }}
label.device-sub {{ color: rgba(255,255,255,0.4); font-size: {s("device_sub")}px; }}
label.empty-state {{ color: rgba(255,255,255,0.4); font-size: {s("empty_state")}px; }}
separator.device-sep {{ background-color: rgba(255,255,255,0.08); min-width: 1px; }}
switch {{
  background-color: rgba(255,255,255,0.15);
  border: none;
  box-shadow: none;
  background-image: none;
}}
switch:checked {{ background-color: {ACCENT}; background-image: none; }}
switch slider {{ background-color: #fff; box-shadow: none; }}
button.home-btn {{
  background: transparent;
  border: none;
  box-shadow: none;
  color: rgba(255,255,255,0.55);
  font-size: 13px;
  min-width: 22px;
  min-height: 22px;
  padding: 0;
}}
button.home-btn:hover {{ color: #fff; background: rgba(255,255,255,0.12); border-radius: 6px; }}
button.home-pill {{
  background: {theme.FILL_3};
  background-image: none;
  border: none;
  box-shadow: none;
  border-radius: 999px;
  color: rgba(255,255,255,0.7);
  font-size: {s("pill_font")}px;
  min-height: 0;
  padding: {s("pill_pad_y")}px {s("pill_pad_x")}px;
}}
button.home-pill:hover {{ color: #fff; background: {theme.FILL_2}; }}
button.home-pill:disabled {{ color: rgba(255,255,255,0.3); background: {theme.FILL_4}; }}
scale.dim-slider {{ padding: 4px 0 0 0; margin: 0; min-height: 0; }}
scale.dim-slider trough {{
  min-height: {s("slider_trough")}px;
  border: none;
  border-radius: 999px;
  background-color: {theme.FILL_1};
  background-image: none;
  box-shadow: none;
}}
scale.dim-slider highlight {{
  min-height: {s("slider_trough")}px;
  border: none;
  border-radius: 999px;
  background-color: {ACCENT};
  background-image: none;
}}
scale.dim-slider slider {{
  min-width: {s("slider_knob")}px;
  min-height: {s("slider_knob")}px;
  margin: -{round(BASE["slider_knob"] * scale / 2, 1)}px 0;
  border: none;
  border-radius: 999px;
  background-color: #fff;
  background-image: none;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
}}
scale.dim-slider:disabled highlight {{ background-color: rgba(255,255,255,0.3); }}
scale.dim-slider:disabled slider {{ background-color: rgba(255,255,255,0.5); }}
"""


class SmartHomeWindow(Gtk.Window):
    def __init__(self, demo=False):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        desktop_layer.attach(self)
        theme.apply()
        self.demo = demo
        self.backends = backends.load(demo)
        if demo:
            from .demo import DEVICES
            self.devices = [dict(d) for d in DEVICES]
        else:
            self.devices = config.load_config()["selected"]
        # per-device transient runtime state, keyed by id: is_on / online /
        # a "switching" flag so a poll landing mid-toggle can't stomp the
        # optimistic UI update with stale data
        self.state = {d["id"]: self._new_state(d) for d in self.devices}
        self.polling = False
        # a poll requested while another is in flight (e.g. the refresh after
        # "All off") must not be dropped: it runs as soon as that one ends
        self._poll_again = False
        # per-device action generation, bumped on every toggle / brightness
        # send / "All off" (start and completion). A poll snapshots these
        # when it starts and ignores any device whose generation moved since,
        # so a slow poll that began before a user action can't overwrite the
        # newer state with stale data
        self._gen = {}

        saved = None if demo else config.read_json(config.WINDOW_STATE_FILE) or None
        start_w, start_h = (saved["w"], saved["h"]) if saved else (WIDTH, HEIGHT)

        self.set_decorated(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)
        self.set_type_hint(Gdk.WindowTypeHint.UTILITY)
        self.set_resizable(True)
        self.set_default_size(start_w, start_h)
        self.get_style_context().add_class("home-window")

        geom = Gdk.Geometry()
        geom.min_width, geom.min_height = 240, 160
        self.set_geometry_hints(None, geom, Gdk.WindowHints.MIN_SIZE)

        if saved:
            self.move(saved["x"], saved["y"])
        else:
            self.move(GAP_X, GAP_Y)

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual and screen.is_composited():
            self.set_visual(visual)

        self.scale = max(0.5, min(2.5, start_w / WIDTH))
        self._pending_w, self._pending_h = start_w, start_h
        self._state_save_source = None
        self._deselect_source = None
        self.css_provider = Gtk.CssProvider()
        self.css_provider.load_from_data(build_css(self.scale).encode())
        Gtk.StyleContext.add_provider_for_screen(
            screen, self.css_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        self.card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BASE["card_spacing"])
        self.card.get_style_context().add_class("home-card")
        self.add(self.card)

        self.card.pack_start(self._build_header(), False, False, 0)
        self.card.pack_start(self._build_content(), True, True, 0)
        self.resize_row = self._build_resize_row()
        self.card.pack_start(self.resize_row, False, False, 0)

        self._apply_margins()
        self._render_devices()

        self.connect("configure-event", self._on_window_configure)

        # click-to-select + arrow-key nudging: a click on the drag bar
        # grabs keyboard focus so arrow keys move the window afterward;
        # losing focus (clicking the desktop or another window) clears
        # the highlight
        self.set_can_focus(True)
        self.connect("focus-out-event", self._on_focus_out)
        self.connect("key-press-event", self._on_key_press)

        self._poll_async()
        GLib.timeout_add_seconds(POLL_INTERVAL_SECONDS, self._on_poll_tick)

    @staticmethod
    def _new_state(device):
        # brightness side: "dimmable" decides if the slider shows at all;
        # "dragging" (finger on the slider), "dim_source" (debounce timer
        # pending) and "dimming" (a set_brightness call in flight) each mean
        # the slider's value belongs to the user right now, so a poll result
        # landing then must not overwrite it
        return {
            "is_on": None, "online": False, "switching": False,
            "brightness": None,
            "dimmable": device.get("source") != "tuya" and device.get("type") in DIMMABLE_TYPES,
            "dragging": False, "dim_source": None, "dimming": False, "dim_want": None,
        }

    def _st(self, device):
        return self.state.setdefault(device["id"], self._new_state(device))

    def _backend(self, device):
        return self.backends[device.get("source", "kasa")]

    def _bump_gen(self, device_id):
        self._gen[device_id] = self._gen.get(device_id, 0) + 1

    # -- layout ------------------------------------------------------------
    def _apply_margins(self):
        b = BASE["body_margin"] * self.scale
        m = BASE["card_margin"] * self.scale

        self.card.set_margin_top(m)
        self.card.set_margin_bottom(m)
        self.card.set_margin_start(m)
        self.card.set_margin_end(m)

        self.header_bar.set_margin_start(b)
        self.header_bar.set_margin_end(b)
        self.header_bar.set_margin_top(b * 0.7)

        self.content.set_margin_start(b)
        self.content.set_margin_end(b)
        self.content.set_margin_bottom(b)

        self.resize_row.set_margin_end(BASE["resize_margin"] * self.scale)
        self.resize_row.set_margin_bottom(BASE["resize_margin"] * self.scale * 0.5)
        self.grip_area.set_size_request(
            int(BASE["grip_size"] * self.scale), int(BASE["grip_size"] * self.scale))

    def _on_window_configure(self, _widget, event):
        new_scale = max(0.5, min(2.5, event.width / WIDTH))
        self._pending_w, self._pending_h = event.width, event.height

        if self._state_save_source:
            GLib.source_remove(self._state_save_source)
        self._state_save_source = GLib.timeout_add(500, self._save_window_state)

        if abs(new_scale - self.scale) < 0.02:
            return False
        self.scale = new_scale
        self._do_rescale()
        return False

    def _do_rescale(self):
        self.css_provider.load_from_data(build_css(self.scale).encode())
        self._apply_margins()
        GLib.idle_add(self._clamp_growth)
        return False

    def _clamp_growth(self):
        w, h = self.get_size()
        if w > self._pending_w or h > self._pending_h:
            self.resize(self._pending_w, self._pending_h)
        return False

    def _save_window_state(self):
        x, y = self.get_position()
        w, h = self.get_size()
        if not self.demo:
            config.save_private(config.WINDOW_STATE_FILE, {"x": x, "y": y, "w": w, "h": h})
        self._state_save_source = None
        return False

    # -- header --------------------------------------------------------
    def _build_header(self):
        bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self.header_bar = bar

        drag = Gtk.EventBox()
        drag.set_visible_window(False)
        drag.add(Gtk.Label(label=""))
        drag.connect("button-press-event", self._on_drag)
        bar.pack_start(drag, True, True, 0)

        self.sync_btn = Gtk.Button(label="⟳")
        self.sync_btn.get_style_context().add_class("home-btn")
        self.sync_btn.set_tooltip_text("Refresh")
        self.sync_btn.connect("clicked", lambda *_: self._poll_async())
        bar.pack_end(self.sync_btn, False, False, 0)

        self.all_off_btn = Gtk.Button(label="All off")
        self.all_off_btn.get_style_context().add_class("home-pill")
        self.all_off_btn.set_tooltip_text("Turn off every device that is on")
        self.all_off_btn.set_valign(Gtk.Align.CENTER)
        self.all_off_btn.set_can_focus(False)
        self.all_off_btn.connect("clicked", self._on_all_off_clicked)
        bar.pack_end(self.all_off_btn, False, False, 6)

        self.sync_status_label = Gtk.Label(label="")
        self.sync_status_label.get_style_context().add_class("sync-status")
        bar.pack_end(self.sync_status_label, False, False, 8)

        return bar

    def _build_resize_row(self):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        row.pack_start(Gtk.Label(label=""), True, True, 0)
        row.pack_end(self._build_resize_grip(), False, False, 0)
        return row

    def _build_resize_grip(self):
        grip = Gtk.EventBox()
        area = Gtk.DrawingArea()
        area.set_size_request(14, 14)
        area.connect("draw", self._draw_grip)
        grip.add(area)
        grip.connect("button-press-event", self._on_resize)
        self.grip_area = area
        return grip

    @staticmethod
    def _draw_grip(_widget, cr):
        cr.set_source_rgba(1, 1, 1, 0.35)
        for i in range(3):
            off = i * 4 + 3
            cr.move_to(12, 12 - off)
            cr.line_to(12 - off, 12)
        cr.set_line_width(1.4)
        cr.stroke()
        return False

    def _on_drag(self, _widget, event):
        if event.button == 1:
            # begin_move_drag() hands control to the window manager for an
            # interactive move grab -- applying the CSS class + redraw
            # synchronously right before that (even for a plain click with
            # no actual motion) never makes it to screen, confirmed live.
            # Deferring to the next idle slice lets it render after the
            # drag grab has settled instead of racing it.
            GLib.idle_add(self._select)
            self.begin_move_drag(event.button, int(event.x_root), int(event.y_root), event.time)
        return True

    # -- selection + keyboard nudging ---------------------------------------
    def _select(self):
        if self._deselect_source:
            # cancels a deselect that was only pending because of the
            # spurious focus-out below -- this click is what re-focused us
            GLib.source_remove(self._deselect_source)
            self._deselect_source = None
        self.card.get_style_context().add_class("selected")
        self.card.queue_draw()
        self.grab_focus()

    def _deselect(self):
        self.card.get_style_context().remove_class("selected")
        self.card.queue_draw()

    def _on_focus_out(self, _widget, _event):
        # begin_move_drag()'s interactive move grab fires a focus-out/
        # focus-in pair around the very click that selects this window,
        # even when it's just a click with no real drag motion -- deselecting
        # immediately here is what made the border flash on and back off
        # by itself. Deferring the check lets a genuine focus loss (the
        # user actually clicked elsewhere) still clear it, while that
        # same-click blip gets cancelled by the _select() above once focus
        # returns a moment later.
        self._deselect_source = GLib.timeout_add(150, self._on_deselect_timeout)
        return False

    def _on_deselect_timeout(self):
        self._deselect_source = None
        if not self.is_active():
            self._deselect()
        return False

    def _on_key_press(self, _widget, event):
        step = 10 if (event.state & Gdk.ModifierType.SHIFT_MASK) else 1
        dx = dy = 0
        if event.keyval == Gdk.KEY_Left:
            dx = -step
        elif event.keyval == Gdk.KEY_Right:
            dx = step
        elif event.keyval == Gdk.KEY_Up:
            dy = -step
        elif event.keyval == Gdk.KEY_Down:
            dy = step
        else:
            return False
        x, y = self.get_position()
        # just move -- the resulting configure-event already schedules
        # the debounced save via _on_window_configure, same as a drag
        self.move(x + dx, y + dy)
        return True

    def _on_resize(self, _widget, event):
        if event.button == 1:
            self.begin_resize_drag(
                Gdk.WindowEdge.SOUTH_EAST, event.button,
                int(event.x_root), int(event.y_root), event.time)
        return True

    # -- content: device list ---------------------------------------------
    def _build_content(self):
        self.content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.content.set_vexpand(True)
        self.content.set_hexpand(True)

        self.devices_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.add(self.devices_box)

        self.empty_label = Gtk.Label(
            label="No devices yet. Run\npython3 -m smarthome --setup",
            justify=Gtk.Justification.CENTER)
        self.empty_label.get_style_context().add_class("empty-state")
        self.empty_label.set_valign(Gtk.Align.CENTER)
        self.empty_label.set_halign(Gtk.Align.CENTER)
        self.empty_label.set_vexpand(True)
        self.empty_label.set_hexpand(True)

        self.detail_stack = Gtk.Stack()
        self.detail_stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self.detail_stack.add_named(scroller, "devices")
        self.detail_stack.add_named(self.empty_label, "empty")
        self.content.pack_start(self.detail_stack, True, True, 0)
        return self.content

    def _build_device_row(self, device):
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        row.set_margin_top(14)
        row.set_margin_bottom(14)

        icon_name = DEVICE_TYPE_ICONS.get(device.get("type"), DEVICE_DEFAULT_ICON)
        icon = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.LARGE_TOOLBAR)
        icon.set_valign(Gtk.Align.CENTER)
        row.pack_start(icon, False, False, 0)

        text_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        text_col.set_valign(Gtk.Align.CENTER)
        name_label = Gtk.Label(label=device.get("name") or device.get("id", "?"), xalign=0)
        name_label.get_style_context().add_class("device-name")
        # long device names shorten with "…" instead of widening the whole widget
        name_label.set_ellipsize(Pango.EllipsizeMode.END)
        text_col.pack_start(name_label, False, False, 0)
        sub_label = Gtk.Label(label="", xalign=0)
        sub_label.get_style_context().add_class("device-sub")
        sub_label.set_ellipsize(Pango.EllipsizeMode.END)
        sub_label.set_no_show_all(True)
        sub_label.hide()
        text_col.pack_start(sub_label, False, False, 0)

        dim = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1, 100, 1)
        dim.get_style_context().add_class("dim-slider")
        dim.set_draw_value(False)
        dim.set_hexpand(True)
        # no keyboard focus: arrow keys stay reserved for nudging the window
        dim.set_can_focus(False)
        dim.set_tooltip_text("Brightness")
        dim.connect("value-changed", self._on_dim_changed, device)
        dim.connect("button-press-event", self._on_dim_press, device)
        dim.connect("button-release-event", self._on_dim_release, device)
        dim.set_no_show_all(True)
        dim.hide()
        text_col.pack_start(dim, False, False, 0)
        row.pack_start(text_col, True, True, 0)

        switch = Gtk.Switch()
        switch.set_valign(Gtk.Align.CENTER)
        switch.connect("state-set", self._on_switch_toggled, device)
        row.pack_end(switch, False, False, 0)

        device_id = device["id"]
        self._row_widgets = getattr(self, "_row_widgets", {})
        self._row_widgets[device_id] = (row, name_label, sub_label, switch, dim)
        return row

    def _render_devices(self):
        for child in list(self.devices_box.get_children()):
            self.devices_box.remove(child)
        self._row_widgets = {}

        if not self.devices:
            self.detail_stack.set_visible_child_name("empty")
            return
        self.detail_stack.set_visible_child_name("devices")

        first = True
        for device in self.devices:
            if not first:
                sep = Gtk.Separator()
                sep.get_style_context().add_class("device-sep")
                self.devices_box.pack_start(sep, False, False, 0)
            first = False
            self.devices_box.pack_start(self._build_device_row(device), False, False, 0)
        self.devices_box.show_all()
        self._update_all_row_ui()

    def _update_all_row_ui(self):
        for device_id, st in self.state.items():
            self._update_row_ui(device_id, st)

    def _update_row_ui(self, device_id, st):
        widgets = self._row_widgets.get(device_id)
        if not widgets:
            return
        _row, name_label, sub_label, switch, dim = widgets
        self._update_dim_ui(st, dim)
        style = name_label.get_style_context()
        if st["online"]:
            style.remove_class("offline")
            sub_label.hide()
            switch.set_sensitive(not st["switching"])
            switch.handler_block_by_func(self._on_switch_toggled)
            # GtkSwitch's ::state-set contract: returning True from the
            # handler (below) tells GTK "I'll confirm this myself", which
            # means *we* are responsible for calling set_state() -- the
            # :checked CSS pseudo-class (and thus the accent color) tracks
            # that "state" property, not "active". Setting only .active
            # moves the knob but silently leaves the old color's state
            # flag in place until something else nudges it.
            switch.set_state(bool(st["is_on"]))
            switch.set_active(bool(st["is_on"]))
            switch.handler_unblock_by_func(self._on_switch_toggled)
        else:
            style.add_class("offline")
            sub_label.set_text("Offline")
            sub_label.show()
            switch.set_sensitive(False)
        self._update_all_off_ui()

    def _update_dim_ui(self, st, dim):
        if not st.get("dimmable"):
            dim.hide()
            return
        dim.show()
        dim.set_sensitive(bool(st["online"]) and st.get("brightness") is not None)
        if self._dim_owned_by_user(st) or st.get("brightness") is None:
            return
        if int(dim.get_value()) != st["brightness"]:
            dim.handler_block_by_func(self._on_dim_changed)
            dim.set_value(st["brightness"])
            dim.handler_unblock_by_func(self._on_dim_changed)

    @staticmethod
    def _dim_owned_by_user(st):
        return st.get("dragging") or st.get("dim_source") is not None or st.get("dimming")

    # -- brightness control ------------------------------------------------
    def _on_dim_press(self, _dim, _event, device):
        self._st(device)["dragging"] = True
        return False  # let GtkScale handle the actual drag

    def _on_dim_release(self, dim, _event, device):
        st = self._st(device)
        st["dragging"] = False
        # release sends right away instead of waiting out the debounce --
        # GtkScale's own release handler (which may still nudge the value)
        # runs after this, so read the final value on the next idle slice
        GLib.idle_add(self._flush_dim, device, dim)
        return False

    def _on_dim_changed(self, dim, device):
        st = self._st(device)
        if st["dim_source"] is not None:
            GLib.source_remove(st["dim_source"])
        st["dim_source"] = GLib.timeout_add(BRIGHTNESS_DEBOUNCE_MS, self._flush_dim, device, dim)

    def _flush_dim(self, device, dim):
        st = self._st(device)
        if st["dim_source"] is not None:
            GLib.source_remove(st["dim_source"])
            st["dim_source"] = None
        value = int(round(dim.get_value()))
        if value == st.get("brightness") and not st["dimming"]:
            return False
        st["dim_want"] = value
        if not st["dimming"]:
            self._start_dim(device, value)
        # else: _on_dim_done picks up dim_want once the in-flight call returns
        return False

    def _start_dim(self, device, value):
        st = self._st(device)
        st["dimming"] = True
        st["dim_sent"] = value
        self._bump_gen(device["id"])
        threading.Thread(target=self._dim_worker, args=(device, value), daemon=True).start()

    def _dim_worker(self, device, value):
        try:
            new_host = self._backend(device).set_brightness(device, value)
        except Exception:
            new_host = None
        GLib.idle_add(self._on_dim_done, device, value, new_host)

    def _on_dim_done(self, device, value, new_host):
        st = self._st(device)
        st["dimming"] = False
        self._bump_gen(device["id"])
        if new_host is not None:
            st["brightness"] = value
            st["online"] = True
            device["host"] = new_host
        want = st.get("dim_want")
        if new_host is not None and want is not None and want != value and st["dim_source"] is None:
            self._start_dim(device, want)  # the user kept moving it while this call was in flight
            return False
        st["dim_want"] = None
        # on failure (or nothing left to send) this snaps the slider back to
        # the last value the device actually confirmed
        self._update_row_ui(device["id"], st)
        return False

    # -- "All off" -------------------------------------------------------
    def _update_all_off_ui(self):
        if not hasattr(self, "all_off_btn"):
            return
        any_on = any(
            st["online"] and st["is_on"] and not st["switching"] for st in self.state.values())
        self.all_off_btn.set_sensitive(any_on)

    def _on_all_off_clicked(self, _btn):
        targets = []
        for device in self.devices:
            st = self._st(device)
            if st["online"] and st["is_on"] and not st["switching"]:
                st["rollback_is_on"] = st["is_on"]
                st["is_on"] = False  # optimistic, same as a single toggle
                st["switching"] = True
                self._bump_gen(device["id"])
                self._update_row_ui(device["id"], st)
                targets.append(device)
        if targets:
            threading.Thread(target=self._all_off_worker, args=(targets,), daemon=True).start()

    def _all_off_worker(self, targets):
        # Kasa/Tapo devices each get their own thread; Tuya channels of the
        # same physical switch only accept one TCP connection at a time, so
        # those go sequentially inside one job per physical device
        jobs = []
        tuya_groups = {}
        for device in targets:
            if device.get("source") == "tuya":
                tuya_groups.setdefault(device.get("physical_id", device["id"]), []).append(device)
            else:
                jobs.append([device])
        jobs.extend(tuya_groups.values())

        def run(group):
            for device in group:
                self._set_state_worker(device, False)

        with ThreadPoolExecutor(max_workers=max(1, len(jobs))) as pool:
            list(pool.map(run, jobs))
        GLib.idle_add(self._poll_after_all_off)

    def _poll_after_all_off(self):
        self._poll_async()
        return False

    # -- switch control ------------------------------------------------
    def _on_switch_toggled(self, switch, requested_state, device):
        device_id = device["id"]
        st = self._st(device)
        st["rollback_is_on"] = st["is_on"]
        st["is_on"] = requested_state  # optimistic -- flips instantly, corrected below if the call fails
        st["switching"] = True
        self._bump_gen(device_id)
        self._update_row_ui(device_id, st)
        threading.Thread(
            target=self._set_state_worker, args=(device, requested_state), daemon=True).start()
        return True  # we drive switch.set_active ourselves once the call resolves

    def _set_state_worker(self, device, turn_on):
        try:
            new_host = self._backend(device).set_state(device, turn_on)
        except Exception:
            new_host = None
        GLib.idle_add(self._on_set_state_done, device, turn_on, new_host)

    def _on_set_state_done(self, device, requested_on, new_host):
        device_id = device["id"]
        st = self._st(device)
        st["switching"] = False
        self._bump_gen(device_id)
        if new_host is not None:
            st["is_on"] = requested_on
            st["online"] = True
            device["host"] = new_host
        else:
            # the optimistic flip didn't stick -- roll back to what we knew
            # before this toggle instead of leaving the UI showing a state
            # the device never actually reached
            st["is_on"] = st.get("rollback_is_on", st["is_on"])
        self._update_row_ui(device_id, st)
        return False

    # -- polling ---------------------------------------------------------
    def _on_poll_tick(self):
        self._poll_async()
        return True

    def _poll_async(self):
        if not self.devices:
            return
        if self.polling:
            self._poll_again = True
            return
        self.polling = True
        self._poll_again = False
        self.sync_status_label.set_text("Updating…")
        gen_snapshot = dict(self._gen)
        threading.Thread(target=self._poll_worker, args=(gen_snapshot,), daemon=True).start()

    def _poll_worker(self, gen_snapshot):
        groups = {}
        for device in self.devices:
            groups.setdefault(device.get("source", "kasa"), []).append(device)

        def poll(source):
            try:
                return self.backends[source].get_states(groups[source])
            except Exception:
                return {}  # these devices show as offline; the other brands still update

        results = {}
        with ThreadPoolExecutor(max_workers=max(1, len(groups))) as pool:
            for states in pool.map(poll, groups):
                results.update(states)
        GLib.idle_add(self._on_poll_done, results, gen_snapshot)

    def _on_poll_done(self, results, gen_snapshot):
        self.polling = False
        self.sync_status_label.set_text("")
        for device in self.devices:
            device_id = device["id"]
            st = self._st(device)
            if st["switching"]:
                continue  # a toggle in flight owns this device's UI right now
            if self._gen.get(device_id, 0) != gen_snapshot.get(device_id, 0):
                continue  # user acted on it after this poll started: its data is stale
            info = results.get(device_id)
            if info:
                st["is_on"] = info["is_on"]
                st["online"] = True
                device["host"] = info["host"]
                brightness = info.get("brightness")
                if brightness is not None:
                    st["dimmable"] = True
                    if not self._dim_owned_by_user(st):
                        st["brightness"] = brightness
            else:
                st["online"] = False
            self._update_row_ui(device_id, st)
        if self._poll_again:
            self._poll_again = False
            self._poll_async()
        return False


def main(demo=False):
    GLib.set_prgname("linux-smart-home-widget")
    win = SmartHomeWindow(demo=demo)
    win.connect("destroy", Gtk.main_quit)
    win.show_all()
    win.detail_stack.set_visible_child_name("devices" if win.devices else "empty")
    Gtk.main()
