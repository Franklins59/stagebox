"""
Stagebox Updater

Stagebox is updated from its git repository: the installation directory is
a git checkout, and an update is a fast-forward `git pull` followed by
`deploy/install.sh --update` (packages, system files, service restart).

An update is offered when the VERSION file on the tracked remote branch is
newer than the local one. Installations that are not a git checkout (for
example unpacked from an archive) get the manual update hint instead.
"""

import json
import os
import subprocess
import time
from datetime import datetime
from typing import Any, Dict, Optional, Tuple

from web import config

REPO_DIR = config.STAGEBOX_ROOT
UPDATE_SCRIPT = REPO_DIR / 'deploy' / 'update.sh'
STATUS_FILE = REPO_DIR / 'var' / 'update_status.json'

# systemd unit name of a running update (see start_install)
UPDATE_UNIT = 'stagebox-update'

# Background checks talk to the remote at most this often
CHECK_INTERVAL_SECONDS = 24 * 3600

_cached_result: Optional[Dict[str, Any]] = None
_cached_at: float = 0.0


class UpdateError(Exception):
    """An update check or installation could not be carried out."""


def _git(*args: str, timeout: int = 20) -> subprocess.CompletedProcess:
    """Run a git command in the installation directory."""
    env = dict(os.environ)
    env['GIT_TERMINAL_PROMPT'] = '0'   # never wait for credentials
    env['LC_ALL'] = 'C'
    return subprocess.run(
        ['git', '-C', str(REPO_DIR), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        stdin=subprocess.DEVNULL,
    )


def parse_version(version: str) -> Tuple[int, ...]:
    """Turn '2.0.1' into (2, 0, 1). Unparsable input sorts lowest."""
    try:
        return tuple(int(part) for part in version.strip().split('.'))
    except (ValueError, AttributeError):
        return (0,)


def get_upstream() -> Optional[str]:
    """Return the tracked remote branch (e.g. 'origin/main'), or None.

    None means updates from the web UI are not possible: the installation
    is not a git checkout, git is missing, or no remote branch is tracked.
    """
    if not (REPO_DIR / '.git').exists():
        return None
    try:
        result = _git('rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{u}', timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    upstream = result.stdout.strip()
    if result.returncode != 0 or '/' not in upstream:
        return None
    return upstream


def has_local_changes() -> bool:
    """True if tracked files were modified locally (a pull would fail)."""
    result = _git('status', '--porcelain', '--untracked-files=no', timeout=15)
    return bool(result.stdout.strip())


def check(fetch: bool = True) -> Dict[str, Any]:
    """Compare the installed version with the tracked remote branch.

    Raises UpdateError if the remote cannot be reached.
    """
    current = config.get_version()
    upstream = get_upstream()

    if upstream is None:
        return {
            'manual': True,
            'update_available': False,
            'current_version': current,
        }

    if fetch:
        remote = upstream.split('/', 1)[0]
        try:
            result = _git('fetch', '--quiet', remote, timeout=45)
        except subprocess.TimeoutExpired:
            raise UpdateError('The repository did not answer in time')
        if result.returncode != 0:
            detail = (result.stderr.strip().splitlines() or ['unknown error'])[-1]
            raise UpdateError(f'Could not reach the repository: {detail}')

    shown = _git('show', f'{upstream}:VERSION', timeout=10)
    remote_version = shown.stdout.strip() if shown.returncode == 0 else current

    counted = _git('rev-list', '--count', f'HEAD..{upstream}', timeout=10)
    behind = int(counted.stdout.strip() or 0) if counted.returncode == 0 else 0

    update_available = behind > 0 and parse_version(remote_version) > parse_version(current)

    notes = ''
    release_date = None
    if update_available:
        log = _git('log', '--no-merges', '--format=- %s', '-n', '20', f'HEAD..{upstream}', timeout=10)
        notes = log.stdout.strip()
        dated = _git('log', '-1', '--format=%cs', upstream, timeout=10)
        release_date = dated.stdout.strip() or None

    return {
        'manual': False,
        'update_available': update_available,
        'current_version': current,
        'latest_version': remote_version,
        'remote_version': remote_version,   # name used by the frontend
        'release_notes': notes,
        'release_date': release_date,
        'local_changes': has_local_changes(),
    }


def check_cached() -> Dict[str, Any]:
    """Like check(), but contacts the remote at most once per interval."""
    global _cached_result, _cached_at

    now = time.time()
    if _cached_result is not None and now - _cached_at < CHECK_INTERVAL_SECONDS:
        # The installed version may have changed since (manual update)
        if _cached_result.get('current_version') == config.get_version():
            return {**_cached_result, 'cached': True}

    result = check(fetch=True)
    _cached_result = result
    _cached_at = now
    return {**result, 'cached': False}


def read_status() -> Dict[str, Any]:
    """Return the state of the last update run ('idle' if there was none)."""
    try:
        with open(STATUS_FILE, 'r', encoding='utf-8') as f:
            status = json.load(f)
        if isinstance(status, dict) and 'state' in status:
            return status
    except (OSError, ValueError):
        pass
    return {'state': 'idle'}


def _write_status(status: Dict[str, Any]) -> None:
    """Write the status file atomically."""
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATUS_FILE.with_suffix('.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(status, f)
    os.replace(tmp, STATUS_FILE)


def start_install() -> Dict[str, Any]:
    """Start the update in the background and return immediately.

    The update runs as its own systemd unit, outside the web service, so it
    survives the restart of the web service at its end. Progress is
    reported through the status file (see read_status).
    """
    global _cached_result

    upstream = get_upstream()
    if upstream is None:
        raise UpdateError('This installation is not a git checkout. Update it manually (see README).')
    if not UPDATE_SCRIPT.exists():
        raise UpdateError(f'Update script not found: {UPDATE_SCRIPT}')
    if has_local_changes():
        raise UpdateError('Files in the installation directory were changed locally. '
                          'Run "git status" there and undo or commit the changes first.')

    info = check(fetch=False)
    target = info.get('remote_version')

    _write_status({
        'state': 'running',
        'message': 'Starting update',
        'from_version': config.get_version(),
        'to_version': target,
        'started_at': datetime.now().isoformat(timespec='seconds'),
    })

    try:
        result = subprocess.run(
            ['sudo', '-n', 'systemd-run', f'--unit={UPDATE_UNIT}', '--collect', '--quiet',
             '/bin/bash', str(UPDATE_SCRIPT)],
            capture_output=True,
            text=True,
            timeout=20,
            stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as e:
        _write_status({'state': 'failed', 'message': f'Could not start the update: {e}'})
        raise UpdateError(f'Could not start the update: {e}')

    if result.returncode != 0:
        detail = (result.stderr.strip().splitlines() or ['unknown error'])[-1]
        if 'already' in detail.lower():
            raise UpdateError('An update is already running')
        _write_status({'state': 'failed', 'message': f'Could not start the update: {detail}'})
        raise UpdateError(f'Could not start the update: {detail}')

    _cached_result = None
    return {'started': True, 'target_version': target}
