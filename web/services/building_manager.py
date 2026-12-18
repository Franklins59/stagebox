"""
Stagebox Building Manager

Manages building discovery, activation, and state.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from web import config
from web.services.device_manager import device_manager, init_core_modules
from web.services.core_modules import reload_core_modules


def create_building(name: str) -> Dict[str, Any]:
    """
    Create a new building using the mk_new_building.sh script.
    
    Returns dict with 'success', 'message', and optionally 'name'.
    """
    # Normalize name: lowercase, spaces to underscores, remove special chars
    name = name.lower().replace(' ', '_').replace('-', '_')
    name = re.sub(r'[^a-z0-9_]', '', name)
    name = re.sub(r'_+', '_', name)
    name = name.strip('_')
    
    if not name:
        return {'success': False, 'error': 'Invalid name'}
    
    # Check if building already exists
    building_path = config.BUILDINGS_DIR / name
    if building_path.exists():
        return {'success': False, 'error': 'Building already exists', 'name': name}
    
    try:
        script_path = Path('/home/coredev/stagebox/scripts/building_scripts/mk_new_building.sh')
        if not script_path.exists():
            return {'success': False, 'error': 'Build script not found'}
        
        result = subprocess.run(
            [str(script_path), name],
            capture_output=True,
            text=True,
            timeout=60
        )
        
        if result.returncode == 0:
            return {'success': True, 'message': f'Building {name} created', 'name': name}
        else:
            return {'success': False, 'error': result.stderr or 'Script failed'}
            
    except subprocess.TimeoutExpired:
        return {'success': False, 'error': 'Timeout creating building'}
    except Exception as e:
        return {'success': False, 'error': str(e)}


def discover_buildings() -> List[Dict[str, Any]]:
    """Discover all buildings by scanning BUILDINGS_DIR/*/stagebox/data/config.yaml."""
    buildings = []
    
    if not config.BUILDINGS_DIR.exists():
        return buildings
    
    for building_dir in config.BUILDINGS_DIR.iterdir():
        if not building_dir.is_dir():
            continue
        
        config_path = building_dir / 'stagebox' / 'data' / 'config.yaml'
        if not config_path.exists():
            continue
        
        # Found a building!
        building_info = {
            'name': building_dir.name,
            'path': str(building_dir / 'stagebox'),
            'config_path': str(config_path),
            'device_count': 0,
        }
        
        # Try to read network config
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                cfg = yaml.safe_load(f) or {}
            
            network = cfg.get('stage2', {}).get('network', {})
            building_info['pool_start'] = network.get('pool_start', '')
            building_info['pool_end'] = network.get('pool_end', '')
            building_info['gateway'] = network.get('gateway', '')
            building_info['dhcp_start'] = network.get('dhcp_scan_start', '')
            building_info['dhcp_end'] = network.get('dhcp_scan_end', '')
        except Exception as e:
            print(f"Error reading config for {building_dir.name}: {e}")
        
        # Try to count devices from ip_state.json
        try:
            state_path = building_dir / 'stagebox' / 'data' / 'ip_state.json'
            if state_path.exists():
                with open(state_path, 'r', encoding='utf-8') as f:
                    state = json.load(f)
                    devices = state.get('devices', {})
                    building_info['device_count'] = len(devices)
        except Exception as e:
            print(f"Error reading ip_state for {building_dir.name}: {e}")
        
        buildings.append(building_info)
    
    return sorted(buildings, key=lambda b: b['name'])


def _seed_missing_profiles(building_data_dir: Path) -> List[str]:
    """Copy profiles from the global template directory into a building.

    Only profiles missing in the building are copied; existing ones are
    never overwritten, so per-building customizations are kept. This lets
    profiles added by an update reach buildings created earlier.

    Returns the list of copied file names. Errors are logged and never
    block building activation.
    """
    copied: List[str] = []
    template_dir = config.STAGEBOX_ROOT / 'data' / 'profiles'
    target_dir = building_data_dir / 'profiles'

    if not template_dir.is_dir():
        return copied

    try:
        target_dir.mkdir(parents=True, exist_ok=True)
        for src in sorted(template_dir.glob('*.yaml')):
            # The schema file is documentation only (same rule as mk_new_building.sh)
            if src.name == '_schema.yaml':
                continue
            dst = target_dir / src.name
            if dst.exists():
                continue
            shutil.copy2(src, dst)
            copied.append(src.name)
    except Exception as e:
        print(f"Error seeding profiles into {target_dir}: {e}")

    if copied:
        print(f"Seeded missing profiles into {target_dir}: {', '.join(copied)}")
    return copied


def activate_building(building_name: str) -> bool:
    """Activate a building by setting up paths and reloading config."""
    building_path = config.BUILDINGS_DIR / building_name / 'stagebox'
    config_path = building_path / 'data' / 'config.yaml'
    
    if not config_path.exists():
        return False
    
    config.active_building = building_name
    config.PROJECT_ROOT = building_path
    config.DATA_DIR = building_path / 'data'
    config.STATE_FILE = config.DATA_DIR / 'ip_state.json'
    config.CONFIG_FILE = config.DATA_DIR / 'config.yaml'
    config.SECRETS_FILE = config.DATA_DIR / 'secrets.yaml'
    
    # Bring in profiles added by updates since the building was created
    _seed_missing_profiles(config.DATA_DIR)
    
    # Initialize device manager core modules
    init_core_modules()
    
    # Initialize provisioning core modules (Stage 2, 3, 4)
    reload_core_modules()
    
    # Reload device manager with new path
    device_manager.set_state_file(config.STATE_FILE)
    device_manager.load_devices()
    
    print(f"Activated building: {building_name} at {building_path}")
    return True


def deactivate_building():
    """Deactivate current building."""
    config.active_building = None
    config.PROJECT_ROOT = None
    config.DATA_DIR = None
    config.STATE_FILE = None
    config.CONFIG_FILE = None
    config.SECRETS_FILE = None
    
    device_manager.devices = []
    device_manager.state = None


def get_active_building() -> Optional[str]:
    """Get currently active building name."""
    return config.active_building


def is_building_active() -> bool:
    """Check if any building is currently active."""
    return config.active_building is not None
