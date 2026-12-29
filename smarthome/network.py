"""Local network helpers."""
import json
import subprocess

GLOBAL_BROADCAST = "255.255.255.255"


def broadcast_addresses():
    """The broadcast address of each active LAN interface.

    The global 255.255.255.255 follows the default route, so with a VPN up discovery
    packets go into the tunnel and no local device ever sees them. Addressing each LAN
    directly avoids that. Falls back to the global address if none can be listed."""
    try:
        output = subprocess.run(["ip", "-j", "-4", "addr", "show", "up"],
                                capture_output=True, text=True, timeout=2, check=True).stdout
        interfaces = json.loads(output)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return [GLOBAL_BROADCAST]
    found = [address["broadcast"]
             for interface in interfaces if interface.get("operstate") == "UP"
             for address in interface.get("addr_info", []) if address.get("broadcast")]
    return list(dict.fromkeys(found)) or [GLOBAL_BROADCAST]
