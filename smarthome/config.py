"""Where the app keeps its files, and the selected-devices config.

config.json holds each Tuya device's local key, so it is always written 0600.
"""
import json
import os
import threading

from .safe_write import write_json

CONFIG_DIR = os.environ.get("SMARTHOME_CONFIG_DIR") or os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "linux-smart-home-widget")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
WINDOW_STATE_FILE = os.path.join(CONFIG_DIR, "window_state.json")
TUYA_CREDENTIALS_FILE = os.path.join(CONFIG_DIR, "tuya_credentials.json")
TAPO_CREDENTIALS_FILE = os.path.join(CONFIG_DIR, "tapo_credentials.json")

_lock = threading.Lock()  # worker threads update hosts concurrently


def read_json(path):
    try:
        with open(path) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_private(path, data):
    os.makedirs(CONFIG_DIR, mode=0o700, exist_ok=True)
    write_json(path, data, indent=2, mode=0o600)


def load_config():
    data = read_json(CONFIG_FILE)
    return data if isinstance(data.get("selected"), list) else {"selected": []}


def save_config(config):
    with _lock:
        save_private(CONFIG_FILE, config)


def update_host(physical_id, new_host):
    """Remember a device's new IP for every channel of that physical device."""
    with _lock:
        config = load_config()
        changed = False
        for item in config["selected"]:
            if item.get("physical_id", item.get("id")) == physical_id and item.get("host") != new_host:
                item["host"] = new_host
                changed = True
        if changed:
            save_private(CONFIG_FILE, config)
