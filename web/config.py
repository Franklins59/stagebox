"""
Stagebox Configuration

Shared configuration, paths, and constants used across the application.
"""

import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

# ===========================================================================
# Paths
# ===========================================================================

STAGEBOX_CODE_ROOT = Path('/home/coredev/stagebox')
if str(STAGEBOX_CODE_ROOT) not in sys.path:
    sys.path.insert(0, str(STAGEBOX_CODE_ROOT))

BUILDINGS_DIR = Path('/home/coredev/buildings')
STAGEBOX_ROOT = Path('/home/coredev/stagebox')
WEB_DIR = Path(__file__).resolve().parent

# Admin config file location
ADMIN_CONFIG_FILE = Path('/home/coredev/stagebox/data/admin.yaml')

# Internal secrets (NAS backup credentials - per Raspi, not per building)
INTERNAL_SECRETS_FILE = Path('/home/coredev/stagebox/data/internal_secrets.yaml')

# Installer profile (global - company branding for reports)
INSTALLER_PROFILE_FILE = Path('/home/coredev/stagebox/data/installer_profile.json')
INSTALLER_LOGO_FILE = Path('/home/coredev/stagebox/data/installer_logo.png')
INSTALLER_LOGO_MAX_SIZE = 2 * 1024 * 1024  # 2 MB max
INSTALLER_LOGO_MAX_WIDTH = 800
INSTALLER_LOGO_MAX_HEIGHT = 400

# Stage 1 configuration
STAGE1_STATUS_FILE = Path('/tmp/stage1_status.json')
STAGE1_HEARTBEAT_TIMEOUT = 15  # seconds without heartbeat before auto-stop
STAGE1_CORE_PATH = Path('/home/coredev/stagebox/core/provision/stage1_ap_core.py')

# Dependencies
DEPENDENCIES_FILE = STAGEBOX_ROOT / 'dependencies.yaml'
DEPS_PENDING_FILE = Path('/tmp/stagebox_deps_pending')

# ===========================================================================
# Timeouts and Limits
# ===========================================================================

ADMIN_SESSION_TIMEOUT = 1800  # 30 minutes
MAX_WORKERS = 50  # For parallel ping

# ===========================================================================
# Active Building State
# ===========================================================================

active_building: Optional[str] = None
PROJECT_ROOT: Optional[Path] = None
DATA_DIR: Optional[Path] = None
STATE_FILE: Optional[Path] = None
CONFIG_FILE: Optional[Path] = None
SECRETS_FILE: Optional[Path] = None


# ===========================================================================
# Version
# ===========================================================================

def get_version() -> str:
    """Read version from VERSION file."""
    version_file = STAGEBOX_ROOT / 'VERSION'
    if version_file.exists():
        try:
            return version_file.read_text().strip()
        except:
            pass
    return '0.0.0'

VERSION = get_version()


# ===========================================================================
# Config Loading Functions
# ===========================================================================

def load_config() -> Dict[str, Any]:
    """Load config.yaml for active building."""
    if CONFIG_FILE is None:
        return {}
    try:
        if CONFIG_FILE.exists():
            with CONFIG_FILE.open('r', encoding='utf-8') as f:
                return yaml.safe_load(f) or {}
    except Exception as e:
        print(f"Error loading config: {e}")
    return {}


def load_secrets() -> Dict[str, Any]:
    """Load secrets.yaml for active building."""
    if SECRETS_FILE is None:
        return {}
    try:
        if SECRETS_FILE.exists():
            with SECRETS_FILE.open('r', encoding='utf-8') as f:
                return yaml.safe_load(f) or {}
    except Exception as e:
        print(f"Error loading secrets: {e}")
    return {}


def load_model_mapping() -> Dict[str, str]:
    """Load model mapping from shelly_model_map.yaml."""
    if DATA_DIR is None:
        return {}
    try:
        model_map_file = DATA_DIR / 'shelly_model_map.yaml'
        if model_map_file.exists():
            with model_map_file.open('r', encoding='utf-8') as f:
                data = yaml.safe_load(f) or {}
                if 'models' in data:
                    return data.get('models', {})
                else:
                    return data
    except Exception as e:
        print(f"Error loading model map: {e}")
    return {}
