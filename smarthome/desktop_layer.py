"""Desktop-layer support for floating widgets on wlroots-style compositors (COSMIC).

On GNOME the widgets run under XWayland (GDK_BACKEND=x11) so move() keeps working.
On compositors that implement wlr-layer-shell (COSMIC, sway, Hyprland...) they run as
native Wayland layer surfaces on the BOTTOM layer instead: always under normal windows,
never tiled, not in the taskbar/alt-tab and untouched by "minimize all".

Layer surfaces have no position, only margins from the anchored edges, and the
compositor won't move or resize them, so attach() swaps the window's move(),
get_position(), begin_move_drag() and begin_resize_drag() for margin-based versions.
The widgets' own code (saved x/y, drag bar, arrow-key nudging, resize grip) keeps
working unchanged.

Dropping a widget after a drag or a resize snaps its edges to the screen margins and to
the other widgets' edges when they are close, keeping GAP between neighbours. Each
widget publishes its rectangle in RECTS_DIR so the others can snap against it.
"""
import glob
import json
import os
import time

_LAYER_SHELL_DESKTOPS = ("COSMIC", "sway", "Hyprland", "river", "niri", "wayfire", "labwc")
_DRAG_POLL_MS = 16

GAP = 16           # between widgets
EDGE = 24          # from the screen's left/right/bottom edges
TOP = 56           # clears the COSMIC top panel
SNAP_DISTANCE = 28

RECTS_DIR = os.path.join(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "linux-smart-home-widget-rects")


def choose_backend():
    """Pick the GDK backend before Gtk is imported."""
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "").split(":")
    if os.environ.get("WAYLAND_DISPLAY") and any(d in _LAYER_SHELL_DESKTOPS for d in desktops):
        os.environ["GDK_BACKEND"] = "wayland"
    else:
        # GNOME is Wayland-only and has no layer-shell; XWayland still honours move().
        os.environ["GDK_BACKEND"] = "x11"


def attach(window, namespace="smart-home-widget"):
    """Turn a not-yet-realized Gtk.Window into a desktop-layer surface, if supported.

    Returns True when the window became a layer surface.
    """
    if os.environ.get("GDK_BACKEND") != "wayland":
        return False
    import gi
    try:
        gi.require_version("GtkLayerShell", "0.1")
        from gi.repository import GtkLayerShell
    except (ValueError, ImportError):
        return False
    if not GtkLayerShell.is_supported():
        return False

    GtkLayerShell.init_for_window(window)
    GtkLayerShell.set_namespace(window, namespace)
    GtkLayerShell.set_layer(window, GtkLayerShell.Layer.BOTTOM)
    GtkLayerShell.set_anchor(window, GtkLayerShell.Edge.TOP, True)
    GtkLayerShell.set_anchor(window, GtkLayerShell.Edge.LEFT, True)
    # -1: margins count from the screen edge, ignoring the panel, like the old X11 x/y.
    GtkLayerShell.set_exclusive_zone(window, -1)
    # focus is needed for arrow-key nudging
    GtkLayerShell.set_keyboard_mode(window, GtkLayerShell.KeyboardMode.ON_DEMAND)

    _LayerGeometry(window, GtkLayerShell)
    _StayAboveIcons(window)
    return True


class _StayAboveIcons:
    """Keeps a widget above COSMIC's desktop-icons surface.

    cosmic-files-applet draws the desktop icons on a transparent, full-screen surface
    on the same BOTTOM layer as the widgets. Within a layer the last surface mapped is
    on top, so when the applet comes up after a widget (a race at every login) the
    widget still shows through but the applet takes all its clicks. A client can't see
    the stacking order, so re-map the widget once the applet has had time to create its
    surface: after the applet (re)starts and after monitors change."""

    PROCESS = "cosmic-files-applet"
    POLL_SECONDS = 3
    # two passes, the second in case the applet was slow to draw (busy login)
    SETTLE_SECONDS = (4, 15)

    def __init__(self, window):
        from gi.repository import Gdk, GLib
        self.window = window
        self.pid = None
        self.alive = True
        self.mapped_at = 0.0
        window.connect("map", self._on_map)
        window.connect("destroy", self._on_destroy)
        display = Gdk.Display.get_default()
        self.display = display
        self.handlers = [display.connect(sig, lambda *_: self._raise_later())
                         for sig in ("monitor-added", "monitor-removed")]
        self._poll()
        GLib.timeout_add_seconds(self.POLL_SECONDS, self._poll)

    def _on_map(self, *_):
        self.mapped_at = time.monotonic()

    def _on_destroy(self, *_):
        self.alive = False
        for handler in self.handlers:
            self.display.disconnect(handler)

    def _poll(self):
        if not self.alive:
            return False
        if self.pid is None or _process_name(self.pid) != self.PROCESS:
            self.pid = _find_process(self.PROCESS)
            if self.pid is not None:
                self._raise_later(_process_age(self.pid))
        return True

    def _raise_later(self, age=0.0):
        """Re-map at each settle time, counted from an event `age` seconds ago."""
        from gi.repository import GLib
        now = time.monotonic()
        for settle in self.SETTLE_SECONDS:
            due = now - age + settle
            if due > now:
                GLib.timeout_add(int((due - now) * 1000), self._raise, due)

    def _raise(self, due):
        from gi.repository import GLib, Gtk
        if not self.alive or not self.window.get_mapped() or self.mapped_at >= due:
            return False
        if Gtk.grab_get_current() is not None or _pointer_pressed(self.window):
            GLib.timeout_add(1000, self._raise, due)  # menu open or drag: don't cut it off
            return False
        self.window.hide()
        self.window.show()
        return False


def _process_name(pid):
    # cmdline, not comm: the kernel truncates comm to 15 characters
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return os.path.basename(f.read().split(b"\0", 1)[0].decode(errors="replace"))
    except OSError:
        return None


def _find_process(name):
    uid = os.getuid()
    for entry in os.scandir("/proc"):
        try:
            if entry.name.isdigit() and entry.stat().st_uid == uid \
                    and _process_name(entry.name) == name:
                return int(entry.name)
        except OSError:
            continue
    return None


def _process_age(pid):
    try:
        with open(f"/proc/{pid}/stat") as f:
            start_ticks = int(f.read().rsplit(")", 1)[1].split()[19])
        return max(0.0, time.clock_gettime(time.CLOCK_BOOTTIME)
                   - start_ticks / os.sysconf("SC_CLK_TCK"))
    except (OSError, ValueError, IndexError):
        return 0.0


def _pointer_pressed(window):
    from gi.repository import Gdk
    gdk_window = window.get_window()
    if gdk_window is None:
        return False
    pointer = Gdk.Display.get_default().get_default_seat().get_pointer()
    if pointer is None:
        return False
    return bool(gdk_window.get_device_position(pointer)[3] & Gdk.ModifierType.BUTTON1_MASK)


class _LayerGeometry:
    """Margin-backed replacements for the window-manager geometry calls."""

    def __init__(self, window, layer_shell):
        self.window = window
        self.layer_shell = layer_shell
        self.configure_source = None
        window.move = self.move
        window.get_position = self.get_position
        window.begin_move_drag = self.begin_move_drag
        window.begin_resize_drag = self.begin_resize_drag
        # a layer surface is sized by the window's size request, not by its default
        # size or resize(), so route both through set_size_request()
        window.set_default_size = self.resize
        window.resize = self.resize
        width, height = window.get_default_size()
        if width > 0 and height > 0:
            self.resize(width, height)

        from gi.repository import GLib
        self.rect_file = os.path.join(RECTS_DIR, f"{os.getpid()}-{id(window)}.json")
        window.connect("map", lambda *_: GLib.timeout_add(300, self._publish_rect))
        window.connect("destroy", lambda *_: self._remove_rect())

    def resize(self, width, height):
        self.window.set_size_request(max(1, int(width)), max(1, int(height)))

    def get_position(self):
        edge = self.layer_shell.Edge
        return (self.layer_shell.get_margin(self.window, edge.LEFT),
                self.layer_shell.get_margin(self.window, edge.TOP))

    def move(self, x, y):
        # keep the whole widget on screen: a saved position from another monitor
        # layout (or a runaway drag) would otherwise leave it invisible
        screen_width, screen_height = self._monitor_size()
        width, height = self.window.get_size()
        x = min(max(0, int(x)), max(0, screen_width - width))
        y = min(max(0, int(y)), max(0, screen_height - height))
        edge = self.layer_shell.Edge
        self.layer_shell.set_margin(self.window, edge.LEFT, x)
        self.layer_shell.set_margin(self.window, edge.TOP, y)
        self._schedule_configure()

    def _monitor_size(self):
        from gi.repository import Gdk
        display = Gdk.Display.get_default()
        monitor = self.layer_shell.get_monitor(self.window)
        if monitor is None and self.window.get_window() is not None:
            monitor = display.get_monitor_at_window(self.window.get_window())
        if monitor is None:
            monitor = display.get_primary_monitor() or display.get_monitor(0)
        geometry = monitor.get_geometry()
        return geometry.width, geometry.height

    def begin_move_drag(self, _button, _x_root, _y_root, _time):
        self._track_pointer(self._drag_step, self._snap_position)

    def begin_resize_drag(self, _edge, _button, _x_root, _y_root, _time):
        # the widgets only resize from their south-east grip
        width, height = self.window.get_size()
        self.resize_start = (width, height)
        self._track_pointer(self._resize_step, self._snap_size)

    # the compositor doesn't run interactive moves for layer surfaces, so follow the
    # pointer ourselves while button 1 stays down
    def _track_pointer(self, step, on_release):
        from gi.repository import Gdk, GLib
        gdk_window = self.window.get_window()
        if gdk_window is None:
            return
        self.pointer = Gdk.Display.get_default().get_default_seat().get_pointer()
        _, self.press_x, self.press_y, _ = gdk_window.get_device_position(self.pointer)
        last = (self.press_x, self.press_y)

        def poll():
            nonlocal last
            _, x, y, mask = gdk_window.get_device_position(self.pointer)
            if not mask & Gdk.ModifierType.BUTTON1_MASK:
                on_release()
                # let the snapped size/position settle before saving it
                GLib.timeout_add(120, self._emit_configure)
                return GLib.SOURCE_REMOVE
            # the pointer position only refreshes on a real motion event; COSMIC doesn't
            # send one just because the surface moved under a still pointer, so an
            # unchanged reading is stale and applying it again makes the widget run away
            if (x, y) != last:
                last = (x, y)
                step(x, y)
            return GLib.SOURCE_CONTINUE

        GLib.timeout_add(_DRAG_POLL_MS, poll)

    def _drag_step(self, x, y):
        # the surface follows the pointer, so the pointer returns to the same spot
        # inside it: the offset from the press point is the motion since the last poll
        dx, dy = x - self.press_x, y - self.press_y
        if dx or dy:
            left, top = self.get_position()
            self.move(left + dx, top + dy)

    def _resize_step(self, x, y):
        start_width, start_height = self.resize_start
        self.window.resize(max(1, start_width + x - self.press_x),
                           max(1, start_height + y - self.press_y))

    # margin changes don't produce a configure-event; the widgets save their position
    # from that signal, so synthesize one once the position settles
    def _schedule_configure(self):
        from gi.repository import GLib
        if not self.window.get_realized() or self.configure_source:
            return
        self.configure_source = GLib.timeout_add(100, self._emit_configure)

    def _emit_configure(self):
        from gi.repository import Gdk
        self.configure_source = None
        if not self.window.get_realized():
            return False
        event = Gdk.Event.new(Gdk.EventType.CONFIGURE)
        event.configure.window = self.window.get_window()
        event.configure.x, event.configure.y = self.get_position()
        event.configure.width, event.configure.height = self.window.get_size()
        self.window.emit("configure-event", event)
        self._publish_rect()
        return False

    # -- snapping --------------------------------------------------------------
    def _snap_position(self):
        x, y = self.get_position()
        w, h = self.window.get_size()
        screen_w, screen_h = self._monitor_size()
        others = self._other_rects()
        x_targets = [EDGE, screen_w - EDGE - w]
        y_targets = [TOP, screen_h - EDGE - h]
        for ox, oy, ow, oh in others:
            # align with a neighbour's edge, or sit GAP away from it
            x_targets += [ox, ox + ow - w, ox + ow + GAP, ox - GAP - w]
            y_targets += [oy, oy + oh - h, oy + oh + GAP, oy - GAP - h]
        self.move(_nearest(x, x_targets), _nearest(y, y_targets))

    def _snap_size(self):
        x, y = self.get_position()
        w, h = self.window.get_size()
        screen_w, screen_h = self._monitor_size()
        right_targets = [screen_w - EDGE]
        bottom_targets = [screen_h - EDGE]
        for ox, oy, ow, oh in self._other_rects():
            right_targets += [ox + ow, ox - GAP]
            bottom_targets += [oy + oh, oy - GAP]
        right = _nearest(x + w, right_targets)
        bottom = _nearest(y + h, bottom_targets)
        self.resize(right - x, bottom - y)

    def _publish_rect(self):
        if not self.window.get_realized():
            return False
        x, y = self.get_position()
        w, h = self.window.get_size()
        try:
            os.makedirs(RECTS_DIR, exist_ok=True)
            tmp = self.rect_file + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"x": x, "y": y, "w": w, "h": h}, f)
            os.replace(tmp, self.rect_file)
        except OSError:
            pass
        return False

    def _remove_rect(self):
        try:
            os.remove(self.rect_file)
        except OSError:
            pass

    def _other_rects(self):
        rects = []
        for path in glob.glob(os.path.join(RECTS_DIR, "*.json")):
            if path == self.rect_file:
                continue
            pid = os.path.basename(path).split("-", 1)[0]
            if not os.path.exists(f"/proc/{pid}"):
                self._remove_stale(path)
                continue
            try:
                with open(path) as f:
                    r = json.load(f)
                rects.append((r["x"], r["y"], r["w"], r["h"]))
            except (OSError, ValueError, KeyError):
                continue
        return rects

    @staticmethod
    def _remove_stale(path):
        try:
            os.remove(path)
        except OSError:
            pass


def _nearest(value, targets):
    """The closest target within SNAP_DISTANCE, or the value itself."""
    best = min(targets, key=lambda t: abs(t - value), default=value)
    return best if abs(best - value) <= SNAP_DISTANCE else value
