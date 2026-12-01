"""Data models for ShellyScout.

The Device class is the central data container that flows through the
scan pipeline. Each pipeline stage fills in a different set of fields:

    Stage 1 (network.scan_subnet): ip, mac, responded_to_ping
    Stage 2 (oui.lookup):          vendor
    Stage 3 (shelly.probe):        is_shelly, shelly_gen,
                                   shelly_model, shelly_fw, ...
    Stage 4 (classify.enrich):     is_privacy_mac

A Device with only Stage 1 fields filled is still a valid, usable
object - downstream code must check for None on the optional fields.
"""

from dataclasses import dataclass, asdict, fields
from typing import Optional


@dataclass
class Device:
    """A device discovered on the local network.

    Required fields (always set):
        ip: IPv4 address as string (e.g. "192.168.1.42")
        mac: Normalized MAC address (e.g. "AA:BB:CC:11:22:33")

    Optional fields (filled progressively by pipeline stages):
        responded_to_ping: True if the host answered ICMP during scan
        vendor: Manufacturer name from OUI lookup (None if unknown)
        is_shelly: True if a Shelly probe (Gen1 or Gen2/3) succeeded
        shelly_gen: Shelly generation, 1, 2 or 3 (None for non-Shelly)
        shelly_model: Shelly app/model id (e.g. "S2PMG3" or "SHEM-3")
        shelly_hw_model: Shelly hardware model id (e.g. "S3SW-002P16EU")
        shelly_fw: Firmware version, normalized form (e.g. "1.7.4")
        shelly_hostname: Default device hostname (Gen2/3 only)
        shelly_name: User-assigned device name (often empty)
        is_privacy_mac: True if the MAC is locally administered
            (Apple Private Wi-Fi, Android randomization, virtual
             interfaces). The vendor field will typically be None
             for these devices because they don't have a registered
             IEEE OUI.
    """

    ip: str
    mac: str
    responded_to_ping: bool = False

    # Stage 2 - OUI lookup
    vendor: Optional[str] = None

    # Stage 3 - Shelly probe (all None for non-Shelly devices)
    is_shelly: bool = False
    shelly_gen: Optional[int] = None
    shelly_model: Optional[str] = None
    shelly_hw_model: Optional[str] = None
    shelly_fw: Optional[str] = None
    shelly_hostname: Optional[str] = None
    shelly_name: Optional[str] = None

    # Stage 4 - Classification flags
    is_privacy_mac: bool = False

    def to_dict(self) -> dict:
        """Serialize to a plain dict (for JSON export)."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Device":
        """Reconstruct from a dict.

        Unknown keys are silently ignored, which keeps the loader
        forward-compatible with future schema additions.
        """
        known = {f.name for f in fields(cls)}
        filtered = {k: v for k, v in data.items() if k in known}
        return cls(**filtered)
