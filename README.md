# Linux Smart Home Widget

A desktop widget that controls **Tuya / Smart Life** and **Kasa / Tapo** devices from one place, over the local network.

![The widget running in demo mode](docs/demo.png)

## Features

- On/off control for plugs, wall switches and bulbs, and brightness for Kasa/Tapo dimmers
- Multi-gang Tuya switches appear as one control per switch
- Finds devices again when the router changes their IP, even with a VPN active
- Interface updates at once and rolls back if the device doesn't confirm
- Local control: Tuya's cloud is used only during setup
- Native desktop layer on COSMIC, Sway and Hyprland; XWayland on GNOME

## Try it without hardware

Requires Python 3.11+ and GTK 3. On Ubuntu, Debian or Pop!_OS:

```bash
sudo apt install python3-venv python3-gi gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1
git clone https://github.com/juanchurtado1991/linux-smart-home-widget.git
cd linux-smart-home-widget
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e .
.venv/bin/python -m smarthome --demo
```

## Use it with your devices

```bash
.venv/bin/python -m smarthome --setup
.venv/bin/python -m smarthome
```

Setup asks for credentials, scans the network and lets you choose what to show:

| Brand | What you need |
|---|---|
| Kasa | Nothing |
| Tapo | Your TP-Link email and password, used for the local handshake |
| Tuya / Smart Life | Access ID, Access Secret and region of a [Tuya Cloud project](https://developer.tuya.com/en/docs/iot) linked to your app account |

## How it works

```mermaid
flowchart LR
    UI[GTK widget] --> B[Backend interface]
    B --> K[Kasa / Tapo]
    B --> T[Tuya]
    B --> D[Demo]
    K -->|LAN| H1[Devices]
    T -->|LAN| H2[Devices]
    T -.->|setup only: names, keys, schema| C[Tuya Cloud]
```

- **One interface per brand.** The widget only knows `get_states`, `set_state` and `set_brightness` ([backends.py](smarthome/backends.py)). A new brand is a new module.
- **No stale state.** Each user action bumps a per-device counter. A poll that started before the action is ignored for that device, so old data can't undo a newer change.
- **One connection per Tuya unit.** These devices accept a single connection, so polls and commands take turns, and all channels of a wall switch are read in one request.
- **Identity over address.** Devices are matched by ID, never by IP. If an address now belongs to another device, the widget searches each LAN interface directly and saves the new one.

## Privacy

Credentials and local keys stay in `~/.config/linux-smart-home-widget/`, readable only by your user.

## Limitations

- Single home and single user: Tuya access uses your own project key, not per-user OAuth
- No brightness control for Tuya dimmers yet
- Newer Tapo firmware may need *Third-Party Compatibility* enabled in the Tapo app

## Development

```bash
.venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check .
xvfb-run -a .venv/bin/pytest
```

The tests use simulated devices and also drive the real GTK window.

## License

[MIT](LICENSE)
