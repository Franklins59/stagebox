"""
Stagebox Updates Routes

Stagebox application updates from the git repository.
The logic lives in web/services/updater.py.
"""

from flask import Blueprint, jsonify

from web import config
from web.routes.pro.admin import require_admin
from web.services import updater

bp = Blueprint('stagebox_updates', __name__)


@bp.route('/api/system/updates/check', methods=['GET'])
@require_admin
def check_updates():
    """Check the repository for a newer version."""
    try:
        return jsonify({'success': True, **updater.check(fetch=True)})
    except updater.UpdateError as e:
        return jsonify({'success': False, 'error': str(e)}), 502
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/system/updates/check-background', methods=['GET'])
def check_updates_background():
    """Background update check for the start page (cached, no login needed)."""
    try:
        result = updater.check_cached()
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)})

    # The start page only needs to know whether to show the update badge
    return jsonify({
        'success': True,
        'cached': result.get('cached', False),
        'manual': result.get('manual', False),
        'update_available': result.get('update_available', False),
        'current_version': result.get('current_version'),
        'remote_version': result.get('remote_version'),
    })


@bp.route('/api/system/updates/install', methods=['POST'])
@require_admin
def install_update():
    """Start the update. It runs in the background; poll the status endpoint."""
    try:
        return jsonify({'success': True, **updater.start_install()})
    except updater.UpdateError as e:
        return jsonify({'success': False, 'error': str(e)}), 409
    except Exception as e:
        return jsonify({'success': False, 'error': str(e)}), 500


@bp.route('/api/system/updates/status', methods=['GET'])
def update_status():
    """State of the last update run.

    No login needed: the web service restarts during an update, which ends
    the admin session of the browser that is waiting for the result.
    """
    return jsonify({
        'success': True,
        'current_version': config.get_version(),
        **updater.read_status(),
    })
