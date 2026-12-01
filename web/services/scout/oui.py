"""OUI (Organizationally Unique Identifier) lookup.

Maps the first 3 bytes of a MAC address to its registered vendor.
Data source: IEEE Standards Association (https://standards-oui.ieee.org/).

The database is loaded once on first lookup() call and cached in memory.
Refresh the bundled JSON via scripts/update_oui.py before each release;
the OTA update mechanism then ships the new database to all units.
"""

import json
from functools import lru_cache
from pathlib import Path
from typing import Optional


# Path to the JSON database, relative to this module. The data folder is
# bundled inside the scout package so it travels along with the code in
# every Stagebox release (web/ is copied wholesale by create_release.sh).
_DATA_FILE = Path(__file__).parent / "data" / "oui.json"


@lru_cache(maxsize=1)
def _load_db() -> dict:
    """Load the OUI database into memory. Cached after first call."""
    if not _DATA_FILE.exists():
        raise FileNotFoundError(
            f"OUI database not found at {_DATA_FILE}. "
            f"Run 'python3 scripts/update_oui.py' from the stagebox root "
            f"to generate it."
        )
    with _DATA_FILE.open("r", encoding="utf-8") as f:
        return json.load(f)


def _normalize_mac(mac: str) -> str:
    """Normalize a MAC address to its 6-hex-digit OUI prefix (uppercase).

    Accepts common formats:
        AA:BB:CC:11:22:33
        AA-BB-CC-11-22-33
        AABBCC112233
        aabbcc-112233

    Raises ValueError for input that is too short or contains non-hex
    characters in the first 6 positions after stripping separators.
    """
    cleaned = mac.replace(":", "").replace("-", "").replace(".", "").upper()
    if len(cleaned) < 6:
        raise ValueError(f"MAC address too short: {mac!r}")
    prefix = cleaned[:6]
    if not all(c in "0123456789ABCDEF" for c in prefix):
        raise ValueError(f"Invalid hex characters in MAC: {mac!r}")
    return prefix


def lookup(mac: str) -> Optional[str]:
    """Look up the vendor name for a given MAC address.

    Args:
        mac: MAC address in any common format.

    Returns:
        Vendor name as string, or None if the OUI is not registered
        or the input is malformed.
    """
    try:
        prefix = _normalize_mac(mac)
    except ValueError:
        return None
    return _load_db().get(prefix)


def is_known(mac: str) -> bool:
    """Return True if the MAC address has a known vendor."""
    return lookup(mac) is not None


def db_size() -> int:
    """Return the number of OUI entries currently loaded.

    Useful for diagnostics and to distinguish demo data (~20 entries)
    from a full IEEE database (~50,000 entries).
    """
    return len(_load_db())
