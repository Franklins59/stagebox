#!/usr/bin/env python3
"""
Stagebox OLED Display Service
=============================
Custom OLED management for Argon ONE V5 case.
Replaces the default Argon OLED daemon with configurable screens.

Usage:
    stagebox-oled                  # Start daemon
    stagebox-oled --test           # Test mode (no daemon, exit after one cycle)
    stagebox-oled --off            # Turn display off and exit
    stagebox-oled --screen NAME    # Show specific screen and exit
"""

import os
import sys
import time
import signal
import threading
import subprocess
import socket
import re
import logging
from pathlib import Path
from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import Optional, Dict, Any, List, Callable

import yaml

# Conditional imports for hardware
try:
    from luma.core.interface.serial import i2c
    from luma.oled.device import ssd1306
    from PIL import Image, ImageDraw, ImageFont
    HARDWARE_AVAILABLE = True
except ImportError:
    HARDWARE_AVAILABLE = False
    print("Warning: luma.oled not available. Running in simulation mode.")

try:
    import gpiod
    GPIO_AVAILABLE = True
except ImportError:
    GPIO_AVAILABLE = False
    print("Warning: gpiod not available. Button support disabled.")


# ============================================================================
# Configuration
# ============================================================================

DEFAULT_CONFIG_PATH = "/home/coredev/stagebox/hardware/oled/screens.yaml"
FALLBACK_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "screens.yaml")
LOG_PATH = "/var/log/stagebox-oled.log"
PID_FILE = "/run/stagebox-oled.pid"

# Stagebox-specific paths
STAGEBOX_BASE = "/home/coredev/buildings"
STAGEBOX_API = "http://localhost:5000"


# ============================================================================
# Logging Setup
# ============================================================================

def setup_logging(debug: bool = False) -> logging.Logger:
    """Configure logging."""
    logger = logging.getLogger("stagebox-oled")
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    
    # Console handler
    ch = logging.StreamHandler()
    ch.setLevel(logging.DEBUG if debug else logging.INFO)
    
    # File handler (if writable)
    try:
        fh = logging.FileHandler(LOG_PATH)
        fh.setLevel(logging.INFO)
        fh.setFormatter(logging.Formatter(
            '%(asctime)s [%(levelname)s] %(message)s',
            datefmt='%Y-%m-%d %H:%M:%S'
        ))
        logger.addHandler(fh)
    except PermissionError:
        pass
    
    ch.setFormatter(logging.Formatter('[%(levelname)s] %(message)s'))
    logger.addHandler(ch)
    
    return logger

log = setup_logging()


# ============================================================================
# Font Management
# ============================================================================

@dataclass
class FontSet:
    """Collection of fonts for different sizes."""
    small: ImageFont.FreeTypeFont
    medium: ImageFont.FreeTypeFont
    large: ImageFont.FreeTypeFont
    xlarge: ImageFont.FreeTypeFont

def load_fonts() -> FontSet:
    """Load fonts, falling back to default if needed."""
    # Try common font paths on Raspberry Pi OS
    font_paths = [
        # DejaVu (most common on Raspberry Pi OS)
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        # Liberation (common alternative)
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        # FreeFonts
        "/usr/share/fonts/truetype/freefont/FreeMono.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
        # Noto (sometimes on newer systems)
        "/usr/share/fonts/truetype/noto/NotoSansMono-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoMono-Regular.ttf",
        # Droid
        "/usr/share/fonts/truetype/droid/DroidSansMono.ttf",
        "/usr/share/fonts/truetype/droid/DroidSans.ttf",
        # Ubuntu fonts
        "/usr/share/fonts/truetype/ubuntu/UbuntuMono-R.ttf",
        "/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf",
    ]
    
    font_path = None
    for path in font_paths:
        if os.path.exists(path):
            font_path = path
            log.info(f"Using TrueType font: {path}")
            break
    
    if font_path:
        try:
            return FontSet(
                small=ImageFont.truetype(font_path, 10),
                medium=ImageFont.truetype(font_path, 14),
                large=ImageFont.truetype(font_path, 20),
                xlarge=ImageFont.truetype(font_path, 28),
            )
        except Exception as e:
            log.error(f"Failed to load TrueType font {font_path}: {e}")
    
    # Fallback: Try to find ANY .ttf file
    log.warning("Standard fonts not found, searching for any TTF...")
    try:
        import glob
        ttf_files = glob.glob("/usr/share/fonts/**/*.ttf", recursive=True)
        if ttf_files:
            font_path = ttf_files[0]
            log.info(f"Found fallback font: {font_path}")
            return FontSet(
                small=ImageFont.truetype(font_path, 10),
                medium=ImageFont.truetype(font_path, 14),
                large=ImageFont.truetype(font_path, 20),
                xlarge=ImageFont.truetype(font_path, 28),
            )
    except Exception as e:
        log.error(f"Fallback font search failed: {e}")
    
    # Last resort: Pillow's built-in default font (bitmap, no sizing)
    log.warning("No TrueType fonts found! Using Pillow default bitmap font.")
    log.warning("Install fonts with: sudo apt-get install fonts-dejavu")
    
    # Pillow 10+ has load_default(size=) parameter
    try:
        return FontSet(
            small=ImageFont.load_default(size=10),
            medium=ImageFont.load_default(size=14),
            large=ImageFont.load_default(size=20),
            xlarge=ImageFont.load_default(size=28),
        )
    except TypeError:
        # Older Pillow without size parameter - all fonts same size
        log.warning("Old Pillow version - fonts will all be same size!")
        default = ImageFont.load_default()
        return FontSet(
            small=default,
            medium=default,
            large=default,
            xlarge=default,
        )


# ============================================================================
# System Information Collectors
# ============================================================================

class SystemInfo:
    """Collect system information for display variables."""
    
    def __init__(self):
        self._cache: Dict[str, Any] = {}
        self._cache_time: Dict[str, float] = {}
        self._cache_ttl: Dict[str, float] = {
            'hostname': 3600,
            'mac_suffix': 3600,
            'ip_address': 30,
            'eth_ip': 30,
            'wlan_ip': 30,
            'building': 10,
            'device_count': 10,
            'stage_summary': 10,
            'version': 300,
            'uptime': 1,
            'cpu_temp': 1,
            'nvme_temp': 5,
            'cpu_load': 1,
            'mem_used': 5,
            'disk_used': 60,
        }
    
    def _cached(self, key: str, func: Callable[[], str]) -> str:
        """Get cached value or compute new one."""
        now = time.time()
        ttl = self._cache_ttl.get(key, 10)
        
        if key in self._cache:
            if now - self._cache_time.get(key, 0) < ttl:
                return self._cache[key]
        
        try:
            value = func()
        except Exception as e:
            log.debug(f"Error getting {key}: {e}")
            value = "---"
        
        self._cache[key] = value
        self._cache_time[key] = now
        return value
    
    def get_all(self) -> Dict[str, str]:
        """Get all variables as a dictionary."""
        return {
            'hostname': self._cached('hostname', self._get_hostname),
            'ip_address': self._cached('ip_address', self._get_primary_ip),
            'eth_ip': self._cached('eth_ip', lambda: self._get_interface_ip('eth0')),
            'wlan_ip': self._cached('wlan_ip', lambda: self._get_interface_ip('wlan0')),
            'mac_suffix': self._cached('mac_suffix', self._get_mac_suffix),
            'building': self._cached('building', self._get_building),
            'device_count': self._cached('device_count', self._get_device_count),
            'stage_summary': self._cached('stage_summary', self._get_stage_summary),
            'version': self._cached('version', self._get_version),
            'uptime': self._cached('uptime', self._get_uptime),
            'cpu_temp': self._cached('cpu_temp', self._get_cpu_temp),
            'nvme_temp': self._cached('nvme_temp', self._get_nvme_temp),
            'cpu_load': self._cached('cpu_load', self._get_cpu_load),
            'mem_used': self._cached('mem_used', self._get_mem_used),
            'disk_used': self._cached('disk_used', self._get_disk_used),
            'date': datetime.now().strftime('%d.%m.%Y'),
            'time': datetime.now().strftime('%H:%M'),
            'time_sec': datetime.now().strftime('%H:%M:%S'),
        }
    
    def _get_hostname(self) -> str:
        return socket.gethostname()
    
    def _get_primary_ip(self) -> str:
        """Get primary IP (prefer eth0, fallback wlan0)."""
        for iface in ['eth0', 'wlan0', 'end0', 'wlan1']:
            ip = self._get_interface_ip(iface)
            if ip != "---":
                return ip
        return "---"
    
    def _get_interface_ip(self, interface: str) -> str:
        """Get IP address for a specific interface."""
        try:
            result = subprocess.run(
                ['ip', '-4', 'addr', 'show', interface],
                capture_output=True, text=True, timeout=2
            )
            match = re.search(r'inet (\d+\.\d+\.\d+\.\d+)', result.stdout)
            if match:
                return match.group(1)
        except Exception:
            pass
        return "---"
    
    def _get_mac_suffix(self) -> str:
        """Get last 3 bytes of MAC address."""
        try:
            # Try eth0 first, then others
            for iface in ['eth0', 'end0', 'wlan0']:
                path = f'/sys/class/net/{iface}/address'
                if os.path.exists(path):
                    with open(path) as f:
                        mac = f.read().strip().upper()
                        parts = mac.split(':')
                        return ':'.join(parts[-3:])
        except Exception:
            pass
        return "---"
    
    def _get_building(self) -> str:
        """Get currently selected building from Stagebox API."""
        try:
            import requests
            response = requests.get('http://localhost:5000/api/buildings/active', timeout=2)
            if response.status_code == 200:
                building = response.json().get('active')
                if building and building != 'None':
                    return building
        except Exception:
            pass
        return "---"
    
    def _get_device_count(self) -> str:
        """Get total device count from ip_state.json."""
        try:
            import json
            building = self._get_building()
            if building != "---":
                ip_state = Path(STAGEBOX_BASE) / building / "ip_state.json"
                if ip_state.exists():
                    with open(ip_state) as f:
                        data = json.load(f)
                        return str(len(data.get('devices', {})))
            else:
                # Try to find any ip_state.json in buildings
                buildings_path = Path(STAGEBOX_BASE)
                if buildings_path.exists():
                    for building_dir in buildings_path.iterdir():
                        ip_state = building_dir / "ip_state.json"
                        if ip_state.exists():
                            with open(ip_state) as f:
                                data = json.load(f)
                                return str(len(data.get('devices', {})))
        except Exception:
            pass
        return "0"
    
    def _get_stage_summary(self) -> str:
        """Get device count per stage."""
        try:
            import json
            building = self._get_building()
            ip_state_path = None
            
            if building != "---":
                ip_state_path = Path(STAGEBOX_BASE) / building / "ip_state.json"
            else:
                # Try to find any ip_state.json in buildings
                buildings_path = Path(STAGEBOX_BASE)
                if buildings_path.exists():
                    for building_dir in buildings_path.iterdir():
                        p = building_dir / "ip_state.json"
                        if p.exists():
                            ip_state_path = p
                            break
            
            if ip_state_path and ip_state_path.exists():
                with open(ip_state_path) as f:
                    data = json.load(f)
                    devices = data.get('devices', {})
                    stages = {0: 0, 1: 0, 2: 0, 3: 0, 4: 0}
                    for dev in devices.values():
                        stage = dev.get('stage', 0)
                        if stage in stages:
                            stages[stage] += 1
                    return ' '.join(f"S{s}:{c}" for s, c in stages.items())
        except Exception:
            pass
        return "S0:0 S1:0 S2:0 S3:0 S4:0"
    
    def _get_version(self) -> str:
        """Get Stagebox version."""
        try:
            # Check common locations
            version_paths = [
                "/home/coredev/stagebox/VERSION",
                "/opt/stagebox/VERSION",
            ]
            for path in version_paths:
                if os.path.exists(path):
                    with open(path) as f:
                        return f.read().strip()[:10]
        except Exception:
            pass
        return "---"
    
    def _get_uptime(self) -> str:
        """Get system uptime in readable format."""
        try:
            with open('/proc/uptime') as f:
                uptime_seconds = float(f.read().split()[0])
                
            days = int(uptime_seconds // 86400)
            hours = int((uptime_seconds % 86400) // 3600)
            minutes = int((uptime_seconds % 3600) // 60)
            
            if days > 0:
                return f"{days}d {hours:02d}:{minutes:02d}"
            else:
                return f"{hours:02d}:{minutes:02d}"
        except Exception:
            pass
        return "---"
    
    def _get_cpu_temp(self) -> str:
        """Get CPU temperature."""
        try:
            # Raspberry Pi 5 thermal zone
            with open('/sys/class/thermal/thermal_zone0/temp') as f:
                temp = int(f.read().strip()) / 1000
                return f"{temp:.1f}°C"
        except Exception:
            pass
        return "---"
    
    def _get_nvme_temp(self) -> str:
        """Get NVMe temperature."""
        try:
            # Try hwmon for nvme
            hwmon_path = Path('/sys/class/hwmon')
            for hwmon in hwmon_path.iterdir():
                name_file = hwmon / 'name'
                if name_file.exists():
                    with open(name_file) as f:
                        if 'nvme' in f.read().lower():
                            temp_file = hwmon / 'temp1_input'
                            if temp_file.exists():
                                with open(temp_file) as tf:
                                    temp = int(tf.read().strip()) / 1000
                                    return f"{temp:.0f}°C"
        except Exception:
            pass
        return "---"
    
    def _get_cpu_load(self) -> str:
        """Get CPU load percentage."""
        try:
            with open('/proc/loadavg') as f:
                load = float(f.read().split()[0])
                # Convert to percentage (assuming 4 cores)
                cores = os.cpu_count() or 4
                percent = min(100, int((load / cores) * 100))
                return f"{percent}%"
        except Exception:
            pass
        return "---"
    
    def _get_mem_used(self) -> str:
        """Get memory usage."""
        try:
            with open('/proc/meminfo') as f:
                info = {}
                for line in f:
                    parts = line.split(':')
                    if len(parts) == 2:
                        key = parts[0].strip()
                        value = int(parts[1].strip().split()[0])  # kB
                        info[key] = value
                
                total = info.get('MemTotal', 0) / 1024 / 1024  # GB
                available = info.get('MemAvailable', 0) / 1024 / 1024  # GB
                used = total - available
                return f"{used:.1f}/{total:.1f}G"
        except Exception:
            pass
        return "---"
    
    def _get_disk_used(self) -> str:
        """Get disk usage percentage."""
        try:
            stat = os.statvfs('/')
            total = stat.f_blocks * stat.f_frsize
            free = stat.f_bavail * stat.f_frsize
            used_percent = int(((total - free) / total) * 100)
            return f"{used_percent}%"
        except Exception:
            pass
        return "---"


# ============================================================================
# Display Renderer
# ============================================================================

class OLEDRenderer:
    """Render screens to the OLED display."""
    
    def __init__(self, config: dict, fonts: FontSet):
        self.config = config
        self.fonts = fonts
        self.width = config['display'].get('width', 128)
        self.height = config['display'].get('height', 64)
        
        # Initialize hardware if available
        self.device = None
        if HARDWARE_AVAILABLE:
            try:
                bus = config['display'].get('i2c_bus', 1)
                address = config['display'].get('i2c_address', 0x3C)
                serial = i2c(port=bus, address=address)
                self.device = ssd1306(serial, width=self.width, height=self.height)
                contrast = config['display'].get('contrast', 255)
                self.device.contrast(contrast)
                log.info(f"OLED initialized on I2C bus {bus}, address 0x{address:02X}")
            except Exception as e:
                log.error(f"Failed to initialize OLED: {e}")
    
    def get_font(self, font_name: str) -> ImageFont.FreeTypeFont:
        """Get font by name."""
        return getattr(self.fonts, font_name, self.fonts.small)
    
    def render_screen(self, screen: dict, variables: Dict[str, str]) -> Image.Image:
        """Render a screen definition to an image."""
        image = Image.new('1', (self.width, self.height), 0)
        draw = ImageDraw.Draw(image)
        
        for element in screen.get('elements', []):
            self._render_element(draw, element, variables)
        
        return image
    
    def _render_element(self, draw: ImageDraw.Draw, element: dict, variables: Dict[str, str]):
        """Render a single element."""
        elem_type = element.get('type', 'text')
        
        if elem_type == 'text':
            self._render_text(draw, element, variables)
        elif elem_type == 'line':
            self._render_line(draw, element)
        elif elem_type == 'rect':
            self._render_rect(draw, element)
        elif elem_type == 'progress':
            self._render_progress(draw, element, variables)
    
    def _render_text(self, draw: ImageDraw.Draw, element: dict, variables: Dict[str, str]):
        """Render text element."""
        content = element.get('content', '')
        
        # Replace variables
        for key, value in variables.items():
            content = content.replace(f'{{{key}}}', str(value))
        
        font = self.get_font(element.get('font', 'small'))
        x = element.get('x', 0)
        y = element.get('y', 0)
        
        # Handle centering
        if x == 'center':
            bbox = draw.textbbox((0, 0), content, font=font)
            text_width = bbox[2] - bbox[0]
            x = (self.width - text_width) // 2
        
        draw.text((x, y), content, font=font, fill=1)
    
    def _render_line(self, draw: ImageDraw.Draw, element: dict):
        """Render line element."""
        x1 = element.get('x1', 0)
        y1 = element.get('y1', 0)
        x2 = element.get('x2', self.width)
        y2 = element.get('y2', y1)
        draw.line([(x1, y1), (x2, y2)], fill=1, width=1)
    
    def _render_rect(self, draw: ImageDraw.Draw, element: dict):
        """Render rectangle element."""
        x = element.get('x', 0)
        y = element.get('y', 0)
        w = element.get('width', 10)
        h = element.get('height', 10)
        fill = element.get('fill', False)
        if fill:
            draw.rectangle([(x, y), (x + w, y + h)], fill=1)
        else:
            draw.rectangle([(x, y), (x + w, y + h)], outline=1)
    
    def _render_progress(self, draw: ImageDraw.Draw, element: dict, variables: Dict[str, str]):
        """Render progress bar element."""
        x = element.get('x', 0)
        y = element.get('y', 0)
        w = element.get('width', 100)
        h = element.get('height', 8)
        var = element.get('variable', 'disk_used')
        
        # Get value (strip % if present)
        value_str = variables.get(var, '0').replace('%', '').replace('°C', '')
        try:
            value = float(value_str)
        except ValueError:
            value = 0
        
        max_val = element.get('max', 100)
        fill_width = int((value / max_val) * w)
        
        # Draw border
        draw.rectangle([(x, y), (x + w, y + h)], outline=1)
        # Draw fill
        if fill_width > 0:
            draw.rectangle([(x + 1, y + 1), (x + fill_width - 1, y + h - 1)], fill=1)
    
    def display(self, image: Image.Image):
        """Display image on OLED."""
        if self.device:
            self.device.display(image)
        else:
            # Simulation mode - print ASCII art
            self._print_ascii(image)
    
    def _print_ascii(self, image: Image.Image):
        """Print image as ASCII art (for testing)."""
        pixels = image.load()
        print("\n" + "=" * (self.width // 2 + 2))
        for y in range(0, self.height, 2):
            line = "|"
            for x in range(0, self.width, 2):
                p1 = pixels[x, y] if y < self.height else 0
                p2 = pixels[x, y + 1] if y + 1 < self.height else 0
                if p1 and p2:
                    line += "█"
                elif p1:
                    line += "▀"
                elif p2:
                    line += "▄"
                else:
                    line += " "
            print(line + "|")
        print("=" * (self.width // 2 + 2))
    
    def clear(self):
        """Clear the display."""
        if self.device:
            self.device.clear()
    
    def off(self):
        """Turn off the display."""
        if self.device:
            self.device.hide()


# ============================================================================
# Button Handler
# ============================================================================

class ButtonHandler:
    """Handle GPIO button input for screen switching."""
    
    def __init__(self, pin: int, on_short_press: Callable, on_long_press: Callable):
        self.pin = pin
        self.on_short_press = on_short_press
        self.on_long_press = on_long_press
        self._running = False
        self._thread: Optional[threading.Thread] = None
        self._request = None
        
        if not GPIO_AVAILABLE:
            log.warning("GPIO not available, button handler disabled")
            return
    
    def start(self):
        """Start button monitoring thread."""
        if not GPIO_AVAILABLE:
            return
        
        self._running = True
        self._thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self._thread.start()
        log.info(f"Button handler started on GPIO {self.pin}")
    
    def stop(self):
        """Stop button monitoring."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=2)
        if self._request:
            self._request.release()
            self._request = None
    
    def _monitor_loop(self):
        """Monitor button state using gpiod v2 API."""
        try:
            chip = gpiod.Chip('/dev/gpiochip0')
            
            # gpiod v2 API - use both edges to detect press and release
            line_settings = gpiod.LineSettings(
                edge_detection=gpiod.line.Edge.BOTH,
                bias=gpiod.line.Bias.PULL_UP
            )
            self._request = chip.request_lines(
                consumer='stagebox-oled',
                config={self.pin: line_settings}
            )
            
            log.info(f"Button GPIO {self.pin} configured with gpiod v2 API")
            
            press_start = None
            
            while self._running:
                # Wait for edge event (1 second timeout)
                if self._request.wait_edge_events(timeout=timedelta(seconds=1)):
                    events = self._request.read_edge_events()
                    
                    for event in events:
                        event_type_name = str(event.event_type)
                        log.debug(f"Button event: {event_type_name}")
                        
                        if 'FALLING' in event_type_name:
                            # Button pressed
                            press_start = time.time()
                            log.debug("Button pressed")
                            
                        elif 'RISING' in event_type_name:
                            # Button released
                            if press_start is not None:
                                press_duration = time.time() - press_start
                                press_start = None
                                
                                if press_duration >= 2.0:
                                    log.info(f"Long press detected ({press_duration:.1f}s)")
                                    # Pass duration to long press handler
                                    self.on_long_press(press_duration)
                                else:
                                    log.info(f"Short press detected ({press_duration:.2f}s)")
                                    self.on_short_press()
            
            self._request.release()
            self._request = None
            
        except Exception as e:
            log.error(f"Button handler error: {e}")
            import traceback
            log.error(traceback.format_exc())


# ============================================================================
# Main Display Manager
# ============================================================================

class DisplayManager:
    """Main display management class."""
    
    def __init__(self, config_path: str):
        self.config = self._load_config(config_path)
        self.fonts = load_fonts()
        self.renderer = OLEDRenderer(self.config, self.fonts)
        self.system_info = SystemInfo()
        
        self._running = False
        self._display_on = True
        self._current_screen = 0
        self._screens = [s for s in self.config.get('screens', []) if s.get('enabled', True)]
        self._last_refresh: Dict[int, float] = {}
        
        # Button handler
        button_pin = self.config['display'].get('button_pin', 4)
        self.button = ButtonHandler(
            pin=button_pin,
            on_short_press=self.next_screen,
            on_long_press=self.handle_long_press
        )
    
    def _load_config(self, config_path: str) -> dict:
        """Load configuration from YAML file."""
        paths = [config_path, DEFAULT_CONFIG_PATH, FALLBACK_CONFIG_PATH]
        
        for path in paths:
            if path and os.path.exists(path):
                log.info(f"Loading config from {path}")
                with open(path) as f:
                    return yaml.safe_load(f)
        
        raise FileNotFoundError(f"No config file found. Tried: {paths}")
    
    def next_screen(self):
        """Switch to next screen."""
        if self._screens:
            self._current_screen = (self._current_screen + 1) % len(self._screens)
            log.debug(f"Switched to screen {self._current_screen}: {self._screens[self._current_screen].get('name')}")
            self._update_display(force=True)
    
    def prev_screen(self):
        """Switch to previous screen."""
        if self._screens:
            self._current_screen = (self._current_screen - 1) % len(self._screens)
            self._update_display(force=True)
    
    def show_screen(self, name: str) -> bool:
        """Show specific screen by name."""
        for i, screen in enumerate(self._screens):
            if screen.get('name') == name:
                self._current_screen = i
                self._update_display(force=True)
                return True
        return False
    
    def toggle_display(self):
        """Toggle display on/off."""
        self._display_on = not self._display_on
        if self._display_on:
            log.info("Display turned ON")
            self._update_display(force=True)
        else:
            log.info("Display turned OFF")
            self.renderer.clear()
    
    def handle_long_press(self, duration: float):
        """Handle long press with different actions based on duration.
        
        2-10 seconds: Toggle display on/off
        10+ seconds: Reset admin PIN to 0000
        """
        if duration >= 10.0:
            # Very long press: Reset PIN
            self.reset_admin_pin()
        else:
            # Normal long press: Toggle display
            self.toggle_display()
    
    def reset_admin_pin(self):
        """Reset admin PIN to default (0000)."""
        import hashlib
        
        try:
            admin_config_path = Path('/home/coredev/stagebox/data/admin.yaml')
            
            # Load existing config or create new
            admin_config = {}
            if admin_config_path.exists():
                with open(admin_config_path, 'r') as f:
                    admin_config = yaml.safe_load(f) or {}
            
            # Set PIN hash for '0000'
            admin_config['pin_hash'] = hashlib.sha256('0000'.encode()).hexdigest()
            
            # Ensure directory exists
            admin_config_path.parent.mkdir(parents=True, exist_ok=True)
            
            # Save config
            with open(admin_config_path, 'w') as f:
                yaml.dump(admin_config, f, default_flow_style=False)
            
            log.info(f"Admin PIN reset to 0000 at {admin_config_path}")
            self.show_message("PIN RESET", "PIN = 0000", duration=3)
                
        except Exception as e:
            log.error(f"Failed to reset PIN: {e}")
            self.show_message("PIN RESET", "ERROR!", duration=3)
    
    def show_message(self, line1: str, line2: str = "", duration: float = 2):
        """Show a temporary message on the OLED display."""
        try:
            # Create a simple message screen
            if HARDWARE_AVAILABLE:
                image = Image.new('1', (128, 64), 'black')
                draw = ImageDraw.Draw(image)
                
                # Draw centered text
                draw.text((64, 20), line1, font=self.fonts.large, fill='white', anchor='mm')
                if line2:
                    draw.text((64, 45), line2, font=self.fonts.medium, fill='white', anchor='mm')
                
                self.renderer.display(image)
                time.sleep(duration)
                
                # Restore normal display
                self._display_on = True
                self._update_display(force=True)
        except Exception as e:
            log.error(f"Failed to show message: {e}")
    
    def _update_display(self, force: bool = False):
        """Update the display with current screen."""
        if not self._display_on:
            return
        
        if not self._screens:
            log.warning("No screens configured")
            return
        
        screen = self._screens[self._current_screen]
        now = time.time()
        
        # Check refresh interval
        refresh = screen.get('refresh', 5)
        last = self._last_refresh.get(self._current_screen, 0)
        
        if not force and (now - last) < refresh:
            return
        
        # Get variables and render
        variables = self.system_info.get_all()
        image = self.renderer.render_screen(screen, variables)
        self.renderer.display(image)
        
        self._last_refresh[self._current_screen] = now
    
    def run(self, test_mode: bool = False):
        """Main run loop."""
        self._running = True
        
        # Start button handler
        self.button.start()
        
        # Setup signal handlers
        signal.signal(signal.SIGTERM, self._signal_handler)
        signal.signal(signal.SIGINT, self._signal_handler)
        
        rotation_interval = self.config['display'].get('rotation_interval', 5)
        last_rotation = time.time()
        
        log.info(f"Display manager started. {len(self._screens)} screens loaded.")
        
        try:
            while self._running:
                self._update_display()
                
                # Auto-rotate screens
                now = time.time()
                if (now - last_rotation) >= rotation_interval:
                    self.next_screen()
                    last_rotation = now
                
                if test_mode:
                    # Run through all screens once
                    for i in range(len(self._screens)):
                        self._current_screen = i
                        self._update_display(force=True)
                        time.sleep(1)
                    break
                
                time.sleep(0.1)  # Small sleep to prevent busy loop
                
        except Exception as e:
            log.error(f"Error in main loop: {e}")
        finally:
            self.shutdown()
    
    def _signal_handler(self, signum, frame):
        """Handle shutdown signals."""
        log.info(f"Received signal {signum}, shutting down...")
        self._running = False
    
    def shutdown(self):
        """Clean shutdown."""
        self._running = False
        self.button.stop()
        self.renderer.clear()
        log.info("Display manager stopped")


# ============================================================================
# CLI
# ============================================================================

def main():
    import argparse
    
    parser = argparse.ArgumentParser(description='Stagebox OLED Display Service')
    parser.add_argument('-c', '--config', default=None,
                       help='Path to config YAML file')
    parser.add_argument('--test', action='store_true',
                       help='Test mode - display each screen once and exit')
    parser.add_argument('--off', action='store_true',
                       help='Turn display off and exit')
    parser.add_argument('--screen', type=str,
                       help='Show specific screen by name and exit')
    parser.add_argument('--debug', action='store_true',
                       help='Enable debug logging')
    
    args = parser.parse_args()
    
    if args.debug:
        global log
        log = setup_logging(debug=True)
    
    try:
        manager = DisplayManager(args.config)
        
        if args.off:
            manager.renderer.off()
            print("Display turned off")
            return
        
        if args.screen:
            if not manager.show_screen(args.screen):
                print(f"Screen '{args.screen}' not found")
                sys.exit(1)
            time.sleep(2)  # Keep displayed briefly
            return
        
        manager.run(test_mode=args.test)
        
    except FileNotFoundError as e:
        print(f"Error: {e}")
        sys.exit(1)
    except KeyboardInterrupt:
        print("\nInterrupted")
    except Exception as e:
        log.error(f"Fatal error: {e}")
        sys.exit(1)


if __name__ == '__main__':
    main()