"""Network scanning primitives for Scout (Stage 1).

Provides:
    - ping_sweep(cidr): parallel ICMP ping over a subnet, with optional
                        re-sweep for hosts that missed the first round
    - read_arp_cache(): parse the local ARP table
    - scan_subnet(cidr): convenience wrapper combining both,
                         returning a list[Device]

Linux-only (Raspberry Pi OS / Debian). The Stagebox runs exclusively on
Linux, so the cross-platform layer from the original ShellyScout has
been removed for clarity.

Stage 1 of the Scout pipeline:
    network.scan_subnet()  -> ip, mac, responded_to_ping
    oui.lookup()           -> vendor                          (Stage 2)
    shelly.enrich()        -> is_shelly, shelly_gen, ...      (Stage 3)
    classify.enrich()      -> is_privacy_mac, ...             (Stage 4)

Why a re-sweep?
---------------
Real-world Shellys with heavy BT load (e.g. acting as gateway for a
BT weather station) answer ICMP unreliably: response times jitter
between 50 ms and 1.4 s, and a noticeable fraction of pings just
gets dropped. A single ping miss means the host never enters the
Linux ARP cache via this scan, and the device fails to appear in the
Scout result list.

The fix is straightforward: after the first sweep, repeat just for
the hosts that missed. The hosts that answered the first round are
not re-pinged, so the cost is bounded by the *miss count*, not by
the subnet size.

For typical home subnets with mostly empty IPs and a few flaky
Shellys, the second sweep is dominated by pinging non-existent hosts
(which fail fast at the timeout). With workers=50, a /24 with
~200 misses costs only a few extra seconds.
"""

import ipaddress
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from web.services.scout.models import Device


# Maximum number of concurrent ping workers. Higher values speed up
# large subnets but can overwhelm older home routers.
DEFAULT_WORKERS = 50

# Per-ping timeout in milliseconds. Real-world measurement on a
# BT-loaded Gen3 Shelly showed reply times up to ~1400 ms. 2 s
# leaves enough margin to catch those without making non-existent
# hosts unreasonably slow to filter out.
PING_TIMEOUT_MS = 2000

# Number of additional ping sweeps performed for hosts that missed
# previous rounds. With PING_RETRIES=2 the network is swept up to 3
# times in total, but only the *misses* are re-pinged in rounds 2
# and 3, so the cost stays bounded by the miss count.
#
# Empirical: with retries=1, the very first scan after a cold ARP
# cache occasionally missed flaky Shellys (BT-loaded gateways,
# weak-WiFi devices). With retries=2, the third sweep catches those
# stragglers. From round 2 onward, hits stay stable.
PING_RETRIES = 2

# Pause between sweeps, in seconds. Short enough to keep the total
# scan time acceptable, long enough to give a Shelly time to finish
# whatever it was busy with (BT polling cycle, internal timer tick).
PING_RETRY_BACKOFF_S = 0.5

# Regex for parsing 'ip neigh' output on Linux. Example line:
#   192.168.1.1 dev eth0 lladdr b8:27:eb:aa:bb:cc REACHABLE
# We also tolerate STALE/DELAY/PROBE states - all of those carry a
# valid MAC address from a recent successful ARP exchange.
_NEIGH_LINE_RE = re.compile(
    r"^(?P<ip>\d+\.\d+\.\d+\.\d+)\s+"
    r"dev\s+\S+\s+"
    r"lladdr\s+(?P<mac>[0-9a-fA-F:]+)\s+"
    r"(REACHABLE|STALE|DELAY|PROBE|PERMANENT)"
)


def _normalize_mac(mac: str) -> str:
    """Canonicalize a MAC address to AA:BB:CC:DD:EE:FF."""
    parts = mac.split(":")
    return ":".join(p.zfill(2).upper() for p in parts)


def _ping_one(ip: str, timeout_ms: int = PING_TIMEOUT_MS) -> bool:
    """Send a single ICMP ping. Returns True on reply.

    Uses Linux ping syntax: -c 1 (one packet), -W <seconds> (timeout
    for the reply, integer seconds). Linux ping rounds sub-second
    timeouts up to 1 s anyway, so we convert ms to whole seconds with
    a ceiling rounding.
    """
    timeout_s = max(1, (timeout_ms + 999) // 1000)
    try:
        result = subprocess.run(
            ["ping", "-c", "1", "-W", str(timeout_s), ip],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # Process-level timeout: ping's own -W plus a small margin
            # in case the binary itself stalls (rare, but defensive).
            timeout=timeout_s + 0.5,
        )
        return result.returncode == 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def ping_sweep(
    cidr: str,
    workers: int = DEFAULT_WORKERS,
    timeout_ms: int = PING_TIMEOUT_MS,
    retries: int = PING_RETRIES,
) -> set[str]:
    """Ping every host in a CIDR subnet in parallel, with retry sweep.

    First sweep pings all hosts in the subnet. Any host that did not
    respond is collected and re-pinged in subsequent sweeps. Each
    additional sweep adds a `PING_RETRY_BACKOFF_S` pause beforehand
    to give devices time to recover from whatever made them miss.

    Args:
        cidr: Subnet in CIDR notation, e.g. '192.168.1.0/24'.
        workers: Number of concurrent pings.
        timeout_ms: Per-ping timeout in milliseconds.
        retries: Number of additional sweeps for missed hosts.
            With retries=0, only one sweep is performed (legacy
            behaviour). With retries=1 (the default), missed hosts
            get one more chance.

    Returns:
        Set of IP addresses (as strings) that responded to ping in
        any sweep.
    """
    network = ipaddress.IPv4Network(cidr, strict=False)
    targets: list[str] = [str(h) for h in network.hosts()]
    responded: set[str] = set()

    for attempt in range(retries + 1):
        if not targets:
            # Everyone has answered; no need for further sweeps.
            break

        with ThreadPoolExecutor(max_workers=workers) as pool:
            future_to_ip = {
                pool.submit(_ping_one, ip, timeout_ms): ip for ip in targets
            }
            for future in as_completed(future_to_ip):
                ip = future_to_ip[future]
                if future.result():
                    responded.add(ip)

        # Build the next round's target list from the misses of this
        # round. If we still have retries left and there are misses,
        # take a small breather before hammering them again.
        targets = [ip for ip in targets if ip not in responded]
        if attempt < retries and targets:
            time.sleep(PING_RETRY_BACKOFF_S)

    return responded


def read_arp_cache() -> dict[str, str]:
    """Read the system ARP cache and return an IP -> MAC mapping.

    Uses 'ip neigh' (iproute2) which is the modern Linux replacement
    for 'arp -an'. Skips entries without a valid MAC (e.g. FAILED or
    INCOMPLETE states have no lladdr field at all). All MACs are
    normalised to upper-case AA:BB:CC:DD:EE:FF format.
    """
    try:
        result = subprocess.run(
            ["ip", "neigh"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return {}

    cache: dict[str, str] = {}
    for line in result.stdout.splitlines():
        match = _NEIGH_LINE_RE.match(line)
        if match:
            ip = match.group("ip")
            mac = match.group("mac")
            cache[ip] = _normalize_mac(mac)
    return cache


def scan_subnet(
    cidr: str,
    workers: int = DEFAULT_WORKERS,
    timeout_ms: int = PING_TIMEOUT_MS,
    retries: int = PING_RETRIES,
) -> list[Device]:
    """High-level scan: ping sweep (with retries) + ARP lookup.

    The ping sweep populates the local ARP cache as a side effect; the
    subsequent ARP read then yields IP/MAC pairs even for hosts that
    block ICMP but answered ARP-level requests during the sweep.

    Returned Device objects only have Stage-1 fields populated
    (ip, mac, responded_to_ping). To enrich them with vendor data,
    call oui.lookup() per device. To detect Shellys, run
    shelly.enrich(devices). To classify (privacy MACs etc),
    run classify.enrich(devices).

    Args:
        cidr: Subnet in CIDR notation, e.g. '192.168.1.0/24'.
        workers: Number of concurrent pings.
        timeout_ms: Per-ping timeout in milliseconds.
        retries: Additional ping sweeps for missed hosts (see
            ping_sweep()).

    Returns:
        List of Device objects, sorted by numeric IP order.
    """
    network = ipaddress.IPv4Network(cidr, strict=False)
    pinged = ping_sweep(
        cidr, workers=workers, timeout_ms=timeout_ms, retries=retries
    )
    arp = read_arp_cache()

    # Restrict ARP entries to those that fall inside the requested subnet.
    in_subnet = {
        ip: mac for ip, mac in arp.items()
        if ipaddress.IPv4Address(ip) in network
    }

    devices = [
        Device(
            ip=ip,
            mac=mac,
            responded_to_ping=ip in pinged,
        )
        for ip, mac in in_subnet.items()
    ]

    # Numeric sort so that .2 comes before .10.
    devices.sort(key=lambda d: ipaddress.IPv4Address(d.ip))
    return devices
