"""Scout Routes

ShellyScout integration: network discovery for existing Shelly
installations. Lets installers scan a subnet,
identify all Shelly devices (Gen1/2/3/4+), and document the findings
as a PDF report.

V1 design choices:
    - In-memory state only. A scan result lives until the next scan
      or until the process restarts. No persistence on disk.
    - Synchronous scan endpoint. The frontend shows a spinner while
      the request is in flight; a /24 typically completes in 30-90 s,
      well within reasonable HTTP timeouts.
    - Single concurrent scan per box. A second scan request while one
      is running gets a 409 Conflict.
    - No building integration: Scout is consciously building-agnostic
      so installers can scan brownfield sites before (or without ever)
      creating a Stagebox building for them.

Pool-suggest feature (V1.1):
    - Computes contiguous free IP ranges in the scanned subnet,
      excluding the DHCP range (user-supplied, not persisted) and
      all currently-scanned IPs.
    - Stagebox Stage 2 will move the actual Shellys into the chosen
      pool later, so the goal here is simply to find a block big
      enough; the rest of address-plan work (printers, servers, etc)
      stays the user's responsibility.
"""

import base64
import io
import ipaddress
import json
import socket
import subprocess
import threading
from datetime import datetime
from pathlib import Path

from flask import (
    Blueprint, jsonify, redirect, render_template, request, send_file
)

from web.services.scout import __version__ as scout_version
from web.services.scout import classify, network, oui, shelly

bp = Blueprint('scout', __name__)


# Paths used for the PDF report header. These match the locations used
# by the installation report in snapshots.py so the same logo and
# profile data appear in both documents.
INSTALLER_PROFILE_FILE = Path('/home/coredev/stagebox/data/installer_profile.json')
INSTALLER_LOGO_FILE = Path('/home/coredev/stagebox/data/installer_logo.png')


# ===========================================================================
# In-memory scan state
# ===========================================================================

# Single, process-wide state. The Stagebox Flask app is single-user, so a
# single state slot is sufficient. The lock guards against the (very
# unlikely but possible) case of two HTTP threads racing on /scan.
_state_lock = threading.Lock()
_scan_state = {
    'cidr': None,
    'started_at': None,
    'completed_at': None,
    'in_progress': False,
    'devices': [],   # list[dict]: serialized Device objects
    'error': None,
}


def _reset_state(cidr: str | None = None, in_progress: bool = False) -> None:
    """Reset the scan state, optionally marking a new scan as starting."""
    _scan_state['cidr'] = cidr
    _scan_state['started_at'] = (
        datetime.utcnow().isoformat(timespec='seconds') + 'Z'
        if in_progress else None
    )
    _scan_state['completed_at'] = None
    _scan_state['in_progress'] = in_progress
    _scan_state['devices'] = []
    _scan_state['error'] = None


def _summarize(devices: list[dict]) -> dict:
    """Compute counts shown in the UI summary line.

    The gen breakdown is built dynamically: any Shelly generation
    actually seen ends up in the result. This keeps Scout future-proof
    for Gen5/6+ without requiring code changes here.
    """
    total = len(devices)
    shelly_total = sum(1 for d in devices if d.get('is_shelly'))

    # int -> count, sorted ascending in the JSON dict insertion order
    # so consumers can iterate without re-sorting.
    raw_gens: dict[int, int] = {}
    for d in devices:
        if d.get('is_shelly'):
            gen = d.get('shelly_gen')
            if isinstance(gen, int):
                raw_gens[gen] = raw_gens.get(gen, 0) + 1
    shelly_gens = {g: raw_gens[g] for g in sorted(raw_gens)}

    privacy = sum(1 for d in devices if d.get('is_privacy_mac'))
    return {
        'total': total,
        'shelly_total': shelly_total,
        'shelly_gens': shelly_gens,
        'privacy_mac': privacy,
        'unknown_vendor': sum(
            1 for d in devices
            if not d.get('vendor') and not d.get('is_privacy_mac')
        ),
    }


# ===========================================================================
# Subnet auto-detection
# ===========================================================================

def _detect_local_subnet() -> str | None:
    """Best-effort detection of the Stagebox's primary IPv4 subnet.

    Strategy:
        1. Open a UDP socket to a public IP (no traffic sent) to learn
           which local IP the kernel would route through.
        2. Look up that IP's interface mask via 'ip -o -f inet addr show'
           and convert IP/prefix to a CIDR network address.

    Returns the CIDR string (e.g. '192.168.1.0/24'), or None if anything
    along the way fails. The caller is responsible for falling back to
    manual user input.
    """
    # Step 1: which local IP would be used to reach the outside world?
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1.0)
            # 1.1.1.1 is a stable public anycast; we never actually send.
            s.connect(("1.1.1.1", 80))
            local_ip = s.getsockname()[0]
    except OSError:
        return None

    # Step 2: find the interface that owns this IP, get its prefix length.
    try:
        result = subprocess.run(
            ['ip', '-o', '-f', 'inet', 'addr', 'show'],
            capture_output=True, text=True, timeout=3,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None

    if result.returncode != 0:
        return None

    # Lines look like:
    #   2: eth0    inet 192.168.1.42/24 brd ...
    for line in result.stdout.splitlines():
        # Quick filter to find the line that contains our local IP.
        if f' {local_ip}/' not in line:
            continue
        # Extract the "ip/prefix" token.
        for token in line.split():
            if token.startswith(f'{local_ip}/'):
                try:
                    net = ipaddress.IPv4Network(token, strict=False)
                    return str(net)
                except (ValueError, ipaddress.AddressValueError):
                    return None
    return None


# ===========================================================================
# Installer profile / logo helpers (mirror of snapshots.py)
# ===========================================================================

def _load_installer_profile() -> dict:
    """Load the installer profile JSON. Returns {} on any error."""
    if not INSTALLER_PROFILE_FILE.exists():
        return {}
    try:
        with INSTALLER_PROFILE_FILE.open('r', encoding='utf-8') as f:
            return json.load(f) or {}
    except (OSError, json.JSONDecodeError) as e:
        print(f"[scout] Installer profile load failed: {e}")
        return {}


def _get_logo_base64() -> str:
    """Return the installer logo as a base64 data URI, or '' if missing."""
    if not INSTALLER_LOGO_FILE.exists():
        return ""
    try:
        with INSTALLER_LOGO_FILE.open('rb') as f:
            b64 = base64.b64encode(f.read()).decode('utf-8')
        return f"data:image/png;base64,{b64}"
    except OSError as e:
        print(f"[scout] Logo loading failed: {e}")
        return ""


# ===========================================================================
# Pool suggestion: find contiguous free ranges
# ===========================================================================

def _ip_to_int(ip: str) -> int:
    """Helper: parse an IPv4 string to int. Raises on invalid input."""
    return int(ipaddress.IPv4Address(ip.strip()))


def _compute_free_ranges(
    cidr: str,
    used_ips: list[str],
    dhcp_start: str | None,
    dhcp_end: str | None,
) -> list[dict]:
    """Compute contiguous unallocated IP ranges within the given subnet.

    Excluded from the "free" set:
      - the network address and broadcast address (standard IPv4 reserve)
      - all IPs in `used_ips` (typically the scan result)
      - if dhcp_start/dhcp_end are given, every IP in that closed range

    Returns a list of {start, end, size, start_int} dicts, ordered by
    starting IP. The start_int field is included so the frontend and
    PDF can re-sort or compare without re-parsing.

    Raises ValueError on malformed CIDR or DHCP inputs.
    """
    network = ipaddress.IPv4Network(cidr, strict=False)
    net_int = int(network.network_address)
    bcast_int = int(network.broadcast_address)

    used: set[int] = set()
    used.add(net_int)
    used.add(bcast_int)

    for ip in used_ips:
        try:
            used.add(_ip_to_int(ip))
        except (ValueError, ipaddress.AddressValueError):
            # Skip malformed entries silently; the scan should never
            # produce them, but defending here keeps the endpoint robust.
            continue

    # Add the user-supplied DHCP range if both ends are given.
    if dhcp_start and dhcp_end:
        try:
            s = _ip_to_int(dhcp_start)
            e = _ip_to_int(dhcp_end)
        except (ValueError, ipaddress.AddressValueError) as exc:
            raise ValueError(f'Invalid DHCP range: {exc}')
        if e < s:
            raise ValueError('DHCP end is before DHCP start')
        # Clamp to the subnet so an out-of-subnet DHCP range doesn't break.
        s = max(s, net_int)
        e = min(e, bcast_int)
        for i in range(s, e + 1):
            used.add(i)

    # Walk the subnet and collect contiguous free runs.
    ranges: list[tuple[int, int]] = []
    current_start: int | None = None

    # Iterate only host addresses (skip network address and broadcast,
    # both already in `used`).
    for ip_int in range(net_int + 1, bcast_int):
        if ip_int not in used:
            if current_start is None:
                current_start = ip_int
        else:
            if current_start is not None:
                ranges.append((current_start, ip_int - 1))
                current_start = None
    if current_start is not None:
        # Subnet ended while still inside a free run.
        ranges.append((current_start, bcast_int - 1))

    return [
        {
            'start': str(ipaddress.IPv4Address(s)),
            'end': str(ipaddress.IPv4Address(e)),
            'size': e - s + 1,
            'start_int': s,
        }
        for s, e in ranges
    ]


def _annotate_ranges(ranges: list[dict], required: int) -> list[dict]:
    """Tag each range with status flags consumed by frontend and PDF.

    Status semantics:
        - too_small:  size < required, cannot host the Shelly pool.
        - fits:       size >= required, qualifies as a candidate.
        - recommended: among the fitting ranges, the smallest one.
                      Picking the smallest leaves the largest remaining
                      block free for non-Shelly devices the installer
                      may need to place later.

    Returns the same list with two extra fields per entry: 'fits' and
    'recommended'. The 'recommended' flag is only true on exactly one
    entry (or none, if no range fits).
    """
    fitting = [r for r in ranges if r['size'] >= required]
    # Smallest fitting range; ties broken by start order (already sorted).
    smallest = min(fitting, key=lambda r: r['size']) if fitting else None

    out = []
    for r in ranges:
        annotated = dict(r)
        annotated['fits'] = r['size'] >= required
        annotated['recommended'] = (smallest is not None and r is smallest)
        out.append(annotated)
    return out


# ===========================================================================
# Pool state cache
# ===========================================================================

# Last pool computation result, kept so the PDF endpoint can include it
# without recomputing or requiring the frontend to round-trip the data.
# Cleared when scan results are cleared.
_pool_state: dict = {
    'computed_at': None,
    'dhcp_start': None,
    'dhcp_end': None,
    'no_dhcp': False,
    'reserve': 0,
    'shelly_count': 0,
    'required': 0,
    'ranges': [],   # list of annotated free-range dicts
}


def _reset_pool_state() -> None:
    _pool_state.update({
        'computed_at': None,
        'dhcp_start': None,
        'dhcp_end': None,
        'no_dhcp': False,
        'reserve': 0,
        'shelly_count': 0,
        'required': 0,
        'ranges': [],
    })


# ===========================================================================
# Page route
# ===========================================================================

@bp.route('/scout', methods=['GET'])
def scout_page():
    """Render the Scout page."""
    return render_template(
        'scout.html',
        scout_version=scout_version,
    )


# ===========================================================================
# JSON API
# ===========================================================================

@bp.route('/api/scout/health', methods=['GET'])
def scout_health():
    """Health check: confirms the module is wired up and OUI db is loaded."""
    try:
        db_size = oui.db_size()
        oui_loaded = True
        oui_error = None
    except FileNotFoundError as e:
        db_size = 0
        oui_loaded = False
        oui_error = str(e)

    return jsonify({
        'success': True,
        'scout_version': scout_version,
        'oui_loaded': oui_loaded,
        'oui_db_size': db_size,
        'oui_error': oui_error,
    })


@bp.route('/api/scout/detect-subnet', methods=['GET'])
def detect_subnet():
    """Suggest a CIDR for the scan input, based on the Stagebox's own IP."""
    cidr = _detect_local_subnet()
    if cidr:
        return jsonify({'success': True, 'cidr': cidr})
    return jsonify({
        'success': False,
        'error': 'Could not auto-detect subnet',
    }), 404


@bp.route('/api/scout/scan', methods=['POST'])
def start_scan():
    """Run a synchronous 4-stage scan of the given CIDR.

    Body:
        {"cidr": "192.168.1.0/24"}

    Returns the full result set on success. The caller renders a
    spinner while waiting; on a typical /24 home network, the four
    pipeline stages combined finish in ~30-60 s.
    """
    data = request.get_json(silent=True) or {}
    cidr = (data.get('cidr') or '').strip()

    if not cidr:
        return jsonify({'success': False, 'error': 'Missing CIDR'}), 400

    try:
        net = ipaddress.IPv4Network(cidr, strict=False)
    except (ValueError, ipaddress.AddressValueError) as e:
        return jsonify({
            'success': False, 'error': f'Invalid CIDR: {e}'
        }), 400

    # Hard upper bound to protect against accidental /8 etc.
    if net.num_addresses > 4096:
        return jsonify({
            'success': False,
            'error': (
                f'Subnet too large ({net.num_addresses} addresses). '
                f'Maximum supported is /20 (4096 addresses).'
            ),
        }), 400

    # Reject second concurrent scan attempt.
    with _state_lock:
        if _scan_state['in_progress']:
            return jsonify({
                'success': False, 'error': 'Scan already in progress'
            }), 409
        _reset_state(cidr=str(net), in_progress=True)
        # A new scan invalidates any previously-computed pool result.
        _reset_pool_state()

    try:
        # Stage 1: ping sweep + ARP table read.
        devices = network.scan_subnet(str(net))
        # Stage 2: vendor lookup (CPU-only, fast).
        for d in devices:
            d.vendor = oui.lookup(d.mac)
        # Stage 3: Shelly probe (concurrent HTTP).
        shelly.enrich(devices)
        # Stage 4: classification flags.
        classify.enrich(devices)

        result = [d.to_dict() for d in devices]

        with _state_lock:
            _scan_state['devices'] = result
            _scan_state['in_progress'] = False
            _scan_state['completed_at'] = (
                datetime.utcnow().isoformat(timespec='seconds') + 'Z'
            )

        return jsonify({
            'success': True,
            'cidr': str(net),
            'started_at': _scan_state['started_at'],
            'completed_at': _scan_state['completed_at'],
            'devices': result,
            'summary': _summarize(result),
        })

    except Exception as e:
        with _state_lock:
            _scan_state['in_progress'] = False
            _scan_state['error'] = str(e)
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/scout/results', methods=['GET'])
def get_results():
    """Return the most recent scan state (also used to restore the UI)."""
    with _state_lock:
        snapshot = dict(_scan_state)
    snapshot['summary'] = _summarize(snapshot.get('devices') or [])
    snapshot['pool'] = dict(_pool_state)
    return jsonify({'success': True, 'state': snapshot})


@bp.route('/api/scout/clear', methods=['POST'])
def clear_results():
    """Discard the in-memory scan state (and the pool calculation)."""
    with _state_lock:
        if _scan_state['in_progress']:
            return jsonify({
                'success': False, 'error': 'Cannot clear during scan'
            }), 409
        _reset_state()
        _reset_pool_state()
    return jsonify({'success': True})


@bp.route('/api/scout/pool-suggest', methods=['POST'])
def pool_suggest():
    """Suggest contiguous free IP ranges that could host the Shelly pool.

    Body:
        {
          "dhcp_start": "192.168.1.50" or "",   # optional
          "dhcp_end":   "192.168.1.149" or "",  # optional
          "no_dhcp":    false,                   # if true, ignore DHCP fields
          "reserve":    10                       # extra IPs added to the
                                                 # required block size
        }

    If both dhcp_start and dhcp_end are present and no_dhcp is false,
    that range is excluded from the result. Otherwise the only constraint
    is the scan result.

    Required block size = number of Shellys found + reserve.
    """
    with _state_lock:
        snapshot = dict(_scan_state)

    devices = snapshot.get('devices') or []
    if not devices:
        return jsonify({
            'success': False,
            'error': 'No scan results - run a scan first',
        }), 404

    cidr = snapshot.get('cidr')
    if not cidr:
        return jsonify({
            'success': False,
            'error': 'Scan state missing CIDR',
        }), 500

    data = request.get_json(silent=True) or {}
    no_dhcp = bool(data.get('no_dhcp', False))
    dhcp_start = (data.get('dhcp_start') or '').strip() if not no_dhcp else ''
    dhcp_end = (data.get('dhcp_end') or '').strip() if not no_dhcp else ''

    # Reserve: positive integer, default 10. Negative values would silently
    # under-count the Shelly pool, so we clamp at zero.
    try:
        reserve = max(0, int(data.get('reserve', 10)))
    except (TypeError, ValueError):
        return jsonify({
            'success': False, 'error': 'Reserve must be an integer'
        }), 400

    shelly_count = sum(1 for d in devices if d.get('is_shelly'))
    required = shelly_count + reserve

    # DHCP input is mandatory: either both fields are filled OR no_dhcp
    # is explicitly set. Empty DHCP without no_dhcp would silently fall
    # back to "no DHCP filter" which has bitten users in the past.
    if not no_dhcp:
        if not dhcp_start or not dhcp_end:
            return jsonify({
                'success': False,
                'error': (
                    'DHCP range is required. Provide both DHCP start and '
                    'end, or set no_dhcp=true to confirm there is none.'
                ),
            }), 400

    used_ips = [d['ip'] for d in devices if d.get('ip')]

    try:
        ranges = _compute_free_ranges(
            cidr,
            used_ips,
            dhcp_start or None,
            dhcp_end or None,
        )
    except (ValueError, ipaddress.AddressValueError) as e:
        return jsonify({
            'success': False, 'error': str(e)
        }), 400

    annotated = _annotate_ranges(ranges, required)

    # Cache the result so the PDF endpoint can pick it up later.
    with _state_lock:
        _pool_state.update({
            'computed_at': datetime.utcnow().isoformat(timespec='seconds') + 'Z',
            'dhcp_start': dhcp_start,
            'dhcp_end': dhcp_end,
            'no_dhcp': no_dhcp,
            'reserve': reserve,
            'shelly_count': shelly_count,
            'required': required,
            'ranges': annotated,
        })

    return jsonify({
        'success': True,
        'cidr': cidr,
        'shelly_count': shelly_count,
        'reserve': reserve,
        'required': required,
        'dhcp_start': dhcp_start,
        'dhcp_end': dhcp_end,
        'no_dhcp': no_dhcp,
        'ranges': annotated,
    })


@bp.route('/api/scout/report', methods=['GET'])
def generate_report():
    """Render the current scan results as a PDF.

    Query params:
        only_shelly=1  → include only confirmed Shelly devices
    """
    with _state_lock:
        snapshot = dict(_scan_state)
        pool_snapshot = dict(_pool_state)

    devices = snapshot.get('devices') or []
    if not devices:
        return jsonify({
            'success': False, 'error': 'No scan results to report on'
        }), 404

    only_shelly = request.args.get('only_shelly') == '1'
    if only_shelly:
        devices = [d for d in devices if d.get('is_shelly')]

    summary = _summarize(snapshot.get('devices') or [])

    try:
        from weasyprint import HTML
    except ImportError as e:
        return jsonify({
            'success': False,
            'error': f'PDF dependency missing: {e}. Install: pip install weasyprint',
        }), 500

    # Pull installer branding for the header (same source as the
    # installation report in snapshots.py).
    installer_profile = _load_installer_profile()
    installer_logo = _get_logo_base64()

    html_content = render_template(
        'scout_report_template.html',
        cidr=snapshot.get('cidr') or '',
        started_at=snapshot.get('started_at') or '',
        completed_at=snapshot.get('completed_at') or '',
        devices=devices,
        summary=summary,
        only_shelly=only_shelly,
        report_date=datetime.now().strftime('%Y-%m-%d %H:%M'),
        scout_version=scout_version,
        installer_profile=installer_profile,
        installer_logo=installer_logo,
        pool=pool_snapshot if pool_snapshot.get('computed_at') else None,
    )

    pdf_buffer = io.BytesIO()
    web_dir = Path(__file__).resolve().parent.parent.parent
    HTML(string=html_content, base_url=str(web_dir)).write_pdf(pdf_buffer)
    pdf_buffer.seek(0)

    cidr_safe = (snapshot.get('cidr') or 'subnet').replace('/', '_')
    filename = f"Scout_{cidr_safe}_{datetime.now().strftime('%Y%m%d-%H%M')}.pdf"

    return send_file(
        pdf_buffer,
        mimetype='application/pdf',
        as_attachment=True,
        download_name=filename,
    )
