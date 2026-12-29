"""Interactive setup: store credentials, discover devices, choose which to show."""
import getpass

from . import config


def _yes(question):
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes")


def _credentials():
    if _yes("Configure Tuya / Smart Life?"):
        config.save_private(config.TUYA_CREDENTIALS_FILE, {
            "api_key": input("  Access ID: ").strip(),
            "api_secret": getpass.getpass("  Access Secret (hidden): ").strip(),
            "region": input("  Region (us, us-e, eu, eu-w, in, cn, sg): ").strip(),
        })
    if _yes("Configure Tapo? (Kasa needs no account)"):
        config.save_private(config.TAPO_CREDENTIALS_FILE, {
            "email": input("  TP-Link email: ").strip(),
            "password": getpass.getpass("  TP-Link password (hidden): "),
        })


def _discover():
    from . import kasa_devices, tuya_devices
    found = []
    for label, module in (("Kasa/Tapo", kasa_devices), ("Tuya", tuya_devices)):
        print(f"Looking for {label} devices...")
        try:
            found += module.discover_devices()
        except Exception as err:
            print(f"  {label} discovery failed: {type(err).__name__}")
    return found


def parse_selection(text, count):
    """'1,3' -> [0, 2]; empty means all. Raises ValueError on anything out of range."""
    if not text.strip():
        return list(range(count))
    picked = []
    for part in text.split(","):
        index = int(part) - 1
        if not 0 <= index < count:
            raise ValueError(part)
        if index not in picked:
            picked.append(index)
    return picked


def main():
    _credentials()
    devices = _discover()
    if not devices:
        print("No devices answered. Check that this computer is on the same network.")
        return 1
    for number, device in enumerate(devices, 1):
        print(f"  {number}. {device['name']} ({device['type']})")
    while True:
        try:
            picked = parse_selection(input("Devices to show, in order (e.g. 2,1; Enter = all): "),
                                     len(devices))
            break
        except ValueError:
            print("Use numbers from the list, separated by commas.")
    config.save_config({"selected": [devices[i] for i in picked]})
    print(f"Saved {len(picked)} device(s). Start the widget with: python3 -m smarthome")
    return 0
