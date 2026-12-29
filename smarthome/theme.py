"""Dark translucent look for the widget.

Loaded on top of the widget's own stylesheet at USER priority, so it only restyles
(typography, colour hierarchy, materials, controls) and never touches the sizes the
widget computes from its scale factor.

Colours follow the macOS dark system palette. Inter stands in for SF Pro.
"""

LABEL_1 = "rgba(255, 255, 255, 0.92)"
LABEL_2 = "rgba(235, 235, 245, 0.60)"
LABEL_3 = "rgba(235, 235, 245, 0.32)"

FILL_1 = "rgba(120, 120, 128, 0.36)"
FILL_2 = "rgba(120, 120, 128, 0.32)"
FILL_3 = "rgba(120, 120, 128, 0.24)"
FILL_4 = "rgba(120, 120, 128, 0.18)"

SEPARATOR = "rgba(255, 255, 255, 0.09)"

BLUE = "#0A84FF"
GREEN = "#30D158"

TEXT_FONT = '"Inter", "Ubuntu Sans", sans-serif'

RADIUS = 22  # macOS widget corner radius

# widget material: a dark translucent card with a faint top highlight and hairline edge
MATERIAL = "linear-gradient(to bottom, rgba(48, 48, 52, 0.80), rgba(26, 26, 28, 0.82))"
CARD_EDGE = "rgba(255, 255, 255, 0.11)"
CARD_SHADOW = "inset 0 1px rgba(255, 255, 255, 0.07)"

CSS = f"""
/* ---- typography ------------------------------- */
box.home-card {{
  font-family: {TEXT_FONT};
}}
box.home-card label,
box.home-card button {{
  font-family: {TEXT_FONT};
}}

/* ---- material ---------------------------------------------------------- */
box.home-card {{
  background-color: transparent;
  background-image: {MATERIAL};
  border: 1px solid {CARD_EDGE};
  border-radius: {RADIUS}px;
  box-shadow: {CARD_SHADOW};
}}
box.home-card.selected {{
  border: 1px solid {BLUE};
  box-shadow: {CARD_SHADOW}, 0 0 0 3px rgba(10, 132, 255, 0.35);
}}

/* ---- icon buttons: borderless, tertiary fill on hover -------------------- */
button.home-btn {{
  color: {LABEL_2};
  border-radius: 8px;
  transition: background-color 120ms ease-out, color 120ms ease-out;
}}
button.home-btn:hover {{
  color: {LABEL_1};
  background-color: {FILL_3};
  background-image: none;
  border-radius: 8px;
}}
button.home-btn:active {{
  background-color: {FILL_2};
}}

/* ---- shared label roles ---------------------------------------------------- */
label.sync-status {{ color: {LABEL_3}; }}
label.empty-state {{ color: {LABEL_2}; }}
separator.device-sep {{ background-color: {SEPARATOR}; }}

/* ---- device rows and toggles ----------------------------- */
box.home-card image {{ color: {LABEL_2}; }}
box.home-card switch image {{ color: transparent; }}
label.device-name {{ color: {LABEL_1}; font-weight: 500; }}
label.device-name.offline {{ color: {LABEL_3}; }}
label.device-sub {{ color: {LABEL_2}; }}
box.home-card switch {{
  background-color: {FILL_1};
  background-image: none;
  border: none;
  border-radius: 999px;
  padding: 2px;
  transition: background-color 150ms ease-out;
}}
box.home-card switch:checked {{ background-color: {GREEN}; }}
box.home-card switch slider {{
  background-color: #FFFFFF;
  background-image: none;
  border: none;
  border-radius: 999px;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.35);
}}
"""

_provider = None


def apply():
    """Install the theme once per process, above the widget's own stylesheet."""
    global _provider
    if _provider is not None:
        return
    from gi.repository import Gdk, Gtk
    _provider = Gtk.CssProvider()
    _provider.load_from_data(CSS.encode())
    Gtk.StyleContext.add_provider_for_screen(
        Gdk.Screen.get_default(), _provider, Gtk.STYLE_PROVIDER_PRIORITY_USER)
