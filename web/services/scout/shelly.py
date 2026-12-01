"""Shelly RPC probe - Gen1, Gen2, Gen3.

Identifies Shelly devices on the network by trying both the modern
JSON-RPC endpoint (Gen2/Gen3) and the legacy /shelly REST endpoint
(Gen1). The probe is non-invasive: only read-only calls, no state is
changed on the target.

Stage 3 of the ShellyScout pipeline:
    network.scan_subnet()  -> ip, mac, responded_to_ping
    oui.lookup()           -> vendor
    shelly.enrich()        -> is_shelly, shelly_gen, shelly_model, ...

The probe returns a *normalized* schema, regardless of generation:

    {
        "model":    str,           # e.g. "S2PMG3" or "SHEM-3"
        "fw":       str | None,    # normalized version, e.g. "1.7.4"
        "hostname": str | None,    # Gen2/3 only, None for Gen1
        "name":     str,           # user name, "" if unset
        "gen":      int,           # 1, 2, or 3
    }

This keeps the caller (enrich()) free of generation-specific logic.

Auth-protected devices: V1 considers them non-Shelly because the
probe call may be blocked by some Pro firmware configurations. A
future version could detect this case and mark such devices as
'Shelly with auth required'.
"""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from web.services.scout.models import Device


# Default timeout per probe attempt, in seconds. Shellys typically respond
# in 50-300 ms on a healthy LAN, but a Shelly with a busy BT companion
# (e.g. a BT weather station feeding telemetry through it) can stall its
# HTTP server for 2+ seconds. 3 s leaves enough margin for those cases
# without making non-Shelly hosts unreasonably slow to filter out.
DEFAULT_TIMEOUT_S = 3.0

# Number of retries per generation. 2 retries (= up to 3 attempts)
# covers Shellys with heavy BT load (e.g. acting as gateway for a BT
# weather station with continuous telemetry traffic). With 1 retry we
# saw ~20% miss rate on those devices; with 2 retries the miss rate
# drops to near zero.
DEFAULT_RETRIES = 2

# Pause between retry attempts, in seconds. 500 ms is enough for a busy
# Shelly to finish a BT polling cycle and free its HTTP server, but
# small enough that the total scan time stays acceptable even when
# every device needs all retries.
RETRY_BACKOFF_S = 0.5

# Number of concurrent probes. The Shelly RPC server is single-threaded
# per device, so high concurrency is fine - we only hit each IP once.
DEFAULT_WORKERS = 20

# Pattern for extracting a semantic version from Gen1 firmware strings
# like "20230913-114008/v1.14.0-gcb84623" -> "1.14.0".
# The leading 'v' is required to avoid matching the date prefix
# (e.g. '20230913'). Pre-release suffixes and commit hashes are
# intentionally dropped to keep the displayed firmware version clean.
_GEN1_FW_RE = re.compile(r"v(\d+\.\d+\.\d+)")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def probe(
    ip: str,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
) -> Optional[dict]:
    """Probe a single IP for any Shelly device (Gen 1, 2, 3, 4+).

    Tries the modern RPC endpoint first (Gen 2/3/4+), falls back to
    the Gen 1 ``/shelly`` endpoint on failure. Each generation is
    attempted up to ``(retries + 1)`` times to handle transient
    busy-state misses (e.g. a Shelly acting as BT gateway whose HTTP
    server briefly stalls during polling).

    Args:
        ip: Target IPv4 address as string.
        timeout: HTTP timeout per attempt, in seconds.
        retries: Additional attempts per generation after a failure.
            With retries=1, each generation is tried up to 2 times.
            With retries=0, exactly one attempt per generation is made.

    Returns:
        Normalized info dict (see module docstring), or None if the
        host is not a reachable Shelly device.
    """
    # Try modern RPC (Gen 2/3/4+), with retries between attempts.
    for attempt in range(retries + 1):
        info = _probe_modern_rpc(ip, timeout)
        if info is not None:
            return info
        if attempt < retries:
            time.sleep(RETRY_BACKOFF_S)

    # Fall back to Gen 1 REST, also with retries.
    for attempt in range(retries + 1):
        info = _probe_gen1(ip, timeout)
        if info is not None:
            return info
        if attempt < retries:
            time.sleep(RETRY_BACKOFF_S)

    return None


def enrich(
    devices: list[Device],
    max_workers: int = DEFAULT_WORKERS,
    timeout: float = DEFAULT_TIMEOUT_S,
    retries: int = DEFAULT_RETRIES,
) -> None:
    """Probe each Device for Shelly RPC and fill in shelly_* fields in place.

    Devices already marked as Shelly (is_shelly=True) are skipped. This
    makes the function safe to call multiple times without re-probing
    confirmed devices.

    Args:
        devices: List of Device objects to enrich. Mutated in place.
        max_workers: Number of concurrent probes.
        timeout: Per-attempt HTTP timeout in seconds.
        retries: Additional attempts per generation (see probe()).
    """
    candidates = [d for d in devices if not d.is_shelly]
    if not candidates:
        return

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        future_to_device = {
            pool.submit(probe, d.ip, timeout, retries): d for d in candidates
        }
        for future in as_completed(future_to_device):
            device = future_to_device[future]
            info = future.result()
            if info:
                device.is_shelly = True
                device.shelly_gen = info["gen"]
                device.shelly_model = info["model"]
                device.shelly_fw = info["fw"]
                device.shelly_hostname = info["hostname"]
                device.shelly_name = info["name"]


# ---------------------------------------------------------------------------
# Generation-specific probes (private; tested directly for clarity)
# ---------------------------------------------------------------------------

def _probe_modern_rpc(ip: str, timeout: float) -> Optional[dict]:
    """Probe via JSON-RPC (Shelly Plus / Pro / Gen3).

    Sends POST http://<ip>/rpc with method 'Shelly.GetDeviceInfo'.
    """
    url = f"http://{ip}/rpc"
    payload = json.dumps({"id": 1, "method": "Shelly.GetDeviceInfo"}).encode("utf-8")
    req = Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=timeout) as response:
            body = response.read().decode("utf-8")
        data = json.loads(body)
    except (URLError, HTTPError, OSError, TimeoutError, ValueError):
        return None

    result = data.get("result") if isinstance(data, dict) else None
    if not isinstance(result, dict):
        return None

    model = result.get("model") or result.get("app")
    if not model:
        # Random JSON-RPC endpoints without a Shelly model field are
        # filtered out to avoid false positives.
        return None

    return {
        "model": model,
        "fw": result.get("ver"),
        "hostname": result.get("id"),
        "name": result.get("name") or "",
        # Gen field is present on Gen2/Gen3; default to 2 if missing.
        "gen": int(result.get("gen", 2)),
    }


def _probe_gen1(ip: str, timeout: float) -> Optional[dict]:
    """Probe via legacy REST endpoint (Shelly 1, 1PM, 2.5, EM, 3EM, ...).

    Sends GET http://<ip>/shelly. A typical Gen1 response looks like:
        {"type":"SHEM-3","mac":"...","fw":"20230913-114008/v1.14.0-gcb84623",
         "auth":false,"discoverable":true,"num_meters":3,"num_emeters":3}
    """
    url = f"http://{ip}/shelly"
    try:
        with urlopen(url, timeout=timeout) as response:
            body = response.read().decode("utf-8")
        data = json.loads(body)
    except (URLError, HTTPError, OSError, TimeoutError, ValueError):
        return None

    if not isinstance(data, dict):
        return None

    type_ = data.get("type")
    if not type_ or not isinstance(type_, str):
        return None

    return {
        "model": type_,
        "fw": _normalize_gen1_fw(data.get("fw")),
        # Gen1 /shelly endpoint does not expose an id/hostname.
        "hostname": None,
        # Gen1 /shelly endpoint does not expose a user-set name either.
        "name": "",
        "gen": 1,
    }


def _normalize_gen1_fw(fw_string: Optional[str]) -> Optional[str]:
    """Extract the semantic version from a Gen1 firmware string.

    Returns only the major.minor.patch part - any pre-release tag or
    commit hash suffix is dropped to keep displayed versions clean.

    Examples:
        "20230913-114008/v1.14.0-gcb84623"  ->  "1.14.0"
        "20230913-114008/v1.14.0"            ->  "1.14.0"
        "v1.14.0-rc1"                        ->  "1.14.0"

    Returns None if input is None or empty. Returns the original string
    unchanged if no semantic version pattern is found (failsafe).
    """
    if not fw_string:
        return None
    match = _GEN1_FW_RE.search(fw_string)
    if match:
        return match.group(1)
    return fw_string
