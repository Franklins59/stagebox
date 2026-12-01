"""Classification of discovered devices.

Stage 4 of the ShellyScout pipeline. Annotates Device objects with
heuristic flags that help interpret the scan results:

    is_privacy_mac
        The MAC address is locally administered, indicating a
        randomized MAC. Common sources: Apple Private Wi-Fi Address
        (iOS, macOS), Android MAC randomization (Android 10+),
        Docker bridge interfaces, virtual machines.

This module is pure logic over the existing Device fields - no network
access, no external dependencies. It can be safely re-run on cached
or deserialized scan results.
"""

from web.services.scout.models import Device


def is_locally_administered(mac: str) -> bool:
    """Test whether a MAC address is locally administered.

    The check is the U/L bit (bit 1) of the first octet:
        0 = universally administered (IEEE-assigned, real vendor)
        1 = locally administered (random or generated)

    Examples:
        is_locally_administered("AA:BB:CC:DD:EE:FF") -> True   (AA = 1010 1010)
        is_locally_administered("EC:FA:BC:11:22:33") -> False  (EC = 1110 1100)
        is_locally_administered("00:17:88:11:22:33") -> False  (00 = 0000 0000)

    Args:
        mac: MAC address in any common format. Returns False on input
            that cannot be parsed (defensive default).
    """
    cleaned = mac.replace(":", "").replace("-", "").replace(".", "")
    if len(cleaned) < 2:
        return False
    try:
        first_octet = int(cleaned[:2], 16)
    except ValueError:
        return False
    return bool(first_octet & 0b00000010)


def enrich(devices: list[Device]) -> None:
    """Annotate each Device with classification flags in place.

    Currently sets:
        is_privacy_mac: True if the MAC is locally administered.

    Idempotent: safe to call multiple times - flags are deterministic
    from the Device's existing fields and never depend on prior state.
    """
    for d in devices:
        d.is_privacy_mac = is_locally_administered(d.mac)
