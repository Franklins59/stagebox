#!/bin/bash
# =============================================================================
# Stagebox installer
#
# Installs Stagebox on a Raspberry Pi 4 or 5 running Raspberry Pi OS Lite
# (64-bit). Works from an SD card or any other boot medium.
#
# Usage:
#   sudo deploy/install.sh [options]
#
# Options:
#   --yes         Do not ask for confirmation
#   --hostname    Set the hostname to stagebox-<last 6 MAC digits>
#   --no-start    Install everything but do not start the service
#   --with-oled   Also set up the OLED status display (SSD1306 on I2C, for
#                 example the OLED module of the Argon ONE V5 case).
#                 Later runs and updates keep it up to date on their own.
#   --update      Refresh packages and system files of an existing
#                 installation (used by deploy/update.sh)
#   --dry-run     Show what would be done without changing anything
#   -h, --help    Show this help
#
# The script can be run again at any time. It never touches your buildings
# or the files in data/ that hold your settings.
# =============================================================================

set -euo pipefail

# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------
STAGEBOX_USER="coredev"
USER_HOME="/home/${STAGEBOX_USER}"
TARGET_DIR="${USER_HOME}/stagebox"
BUILDINGS_DIR="${USER_HOME}/buildings"
USB_MOUNT="/mnt/backup_usb"
WEB_PORT=5000

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

OPT_YES=false
OPT_HOSTNAME=false
OPT_START=true
OPT_UPDATE=false
OPT_OLED=false
DRY_RUN=false

OLED_UNIT="/etc/systemd/system/stagebox-oled.service"
OLED_I2C_BUS=1
OLED_I2C_ADDR="3c"

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

WARNINGS=()
FRESH_ADMIN_CONFIG=false

# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------
log_step()    { echo -e "\n${GREEN}==> $1${NC}"; }
log_info()    { echo -e "${BLUE}    $1${NC}"; }
log_ok()      { echo -e "${GREEN}    ok: $1${NC}"; }
log_warn()    { echo -e "${YELLOW}    warning: $1${NC}"; WARNINGS+=("$1"); }
log_error()   { echo -e "${RED}    error: $1${NC}" >&2; }

die() {
    log_error "$1"
    exit 1
}

# Run a command, or only print it in dry-run mode.
run() {
    if $DRY_RUN; then
        echo "    [dry-run] $*"
    else
        "$@"
    fi
}

# Run a command as the Stagebox user.
run_as_user() {
    run runuser -u "$STAGEBOX_USER" -- "$@"
}

confirm() {
    if $OPT_YES || $DRY_RUN; then
        return 0
    fi
    local answer
    read -r -p "    $1 [y/N] " answer
    [[ "$answer" =~ ^[yY]([eE][sS])?$ ]]
}

# Copy a file to a system location with owner root and the given mode.
install_file() {
    local src="$1" dst="$2" mode="$3"
    [[ -f "$src" ]] || die "Missing file in repository: $src"
    run install -D -o root -g root -m "$mode" "$src" "$dst"
}

# Print the entries of one list in dependencies.yaml ("apt" or "pip").
# The file uses a plain "  - name" list, so no YAML parser is needed.
read_dep_list() {
    local section="$1"
    awk -v sec="${section}:" '
        $0 == sec                 { inside = 1; next }
        /^[A-Za-z_]+:/            { inside = 0 }
        inside && /^[ \t]*-[ \t]/ {
            sub(/^[ \t]*-[ \t]*/, "")
            sub(/[ \t]*#.*$/, "")
            sub(/[ \t]+$/, "")
            if (length($0)) print
        }
    ' "${SOURCE_DIR}/dependencies.yaml"
}

usage() {
    sed -n '3,25p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
}

# -----------------------------------------------------------------------------
# Step 0: Arguments
# -----------------------------------------------------------------------------
parse_args() {
    while [[ $# -gt 0 ]]; do
        case "$1" in
            --yes)       OPT_YES=true ;;
            --hostname)  OPT_HOSTNAME=true ;;
            --no-start)  OPT_START=false ;;
            --update)    OPT_UPDATE=true ;;
            --with-oled) OPT_OLED=true ;;
            --dry-run)   DRY_RUN=true ;;
            -h|--help)   usage; exit 0 ;;
            *)           die "Unknown option: $1 (see --help)" ;;
        esac
        shift
    done

    # An OLED service that was set up earlier stays part of the installation.
    if [[ -f "$OLED_UNIT" ]]; then
        OPT_OLED=true
    fi
}

# -----------------------------------------------------------------------------
# Step 1: Pre-flight checks
# -----------------------------------------------------------------------------
preflight() {
    log_step "Checking the system"

    if [[ $EUID -ne 0 ]] && ! $DRY_RUN; then
        die "Please run as root: sudo $0"
    fi

    [[ -f "${SOURCE_DIR}/dependencies.yaml" && -d "${SOURCE_DIR}/web" ]] \
        || die "This does not look like a Stagebox repository: ${SOURCE_DIR}"

    # Operating system
    local os_id="unknown" os_name="unknown"
    if [[ -r /etc/os-release ]]; then
        os_id="$(. /etc/os-release && echo "${ID:-unknown}")"
        os_name="$(. /etc/os-release && echo "${PRETTY_NAME:-unknown}")"
    fi
    log_info "System: ${os_name}"
    case "$os_id" in
        debian|raspbian) ;;
        *) log_warn "Untested operating system (${os_id}). Stagebox is developed on Raspberry Pi OS." ;;
    esac

    # Architecture
    local arch
    arch="$(uname -m)"
    case "$arch" in
        aarch64) log_ok "64-bit ARM" ;;
        armv6l|armv7l|armv8l)
            die "32-bit system detected (${arch}). Please install Raspberry Pi OS Lite (64-bit)." ;;
        *) log_warn "Untested architecture (${arch}). Stagebox is developed on Raspberry Pi 4 and 5." ;;
    esac

    # NetworkManager is required: Stage 1 controls wlan0 through nmcli.
    if systemctl is-active --quiet NetworkManager 2>/dev/null; then
        log_ok "NetworkManager is running"
    else
        die "NetworkManager is not running. Stagebox needs it to reach Shellys in access-point mode. Current Raspberry Pi OS uses it by default."
    fi

    # Wi-Fi interface for Stage 1
    if [[ -d /sys/class/net/wlan0 ]]; then
        log_ok "Wi-Fi interface wlan0 found"
    else
        log_warn "No wlan0 interface. Stage 1 (onboarding from access-point mode) will not work."
    fi

    # The LAN connection must not run over wlan0
    local default_dev=""
    default_dev="$(ip route show default 2>/dev/null | awk '/^default/ {for (i = 1; i < NF; i++) if ($i == "dev") {print $(i + 1); exit}}')" || true
    if [[ "$default_dev" == wlan* ]]; then
        log_warn "This system reaches your network over Wi-Fi (${default_dev}). Stage 1 takes over wlan0 and will cut that connection. Use Ethernet."
        confirm "Continue anyway?" || exit 1
    elif [[ -n "$default_dev" ]]; then
        log_ok "Network connection over ${default_dev}"
    else
        log_warn "No default route found. Package installation needs internet access."
    fi

    # Wi-Fi country: without it the radio stays blocked
    if command -v iw >/dev/null 2>&1 && [[ -d /sys/class/net/wlan0 ]]; then
        if iw reg get 2>/dev/null | grep -q "country 00"; then
            log_warn "No Wi-Fi country set. Set it with: sudo raspi-config nonint do_wifi_country <CC>   (CC = your country code, e.g. CH)"
        fi
    fi
}

show_plan() {
    echo ""
    if $OPT_UPDATE; then
        echo "    This will refresh packages and system files for ${TARGET_DIR}."
        $OPT_OLED && echo "    The OLED display service is refreshed as well."
    else
        echo "    This will:"
        echo "      - install the packages listed in dependencies.yaml"
        echo "      - create the user '${STAGEBOX_USER}' if it does not exist"
        if [[ "$SOURCE_DIR" != "$TARGET_DIR" ]]; then
            echo "      - copy this repository to ${TARGET_DIR}"
        fi
        echo "      - install the services stagebox and wlan0-up"
        echo "      - allow '${STAGEBOX_USER}' to run commands as root without a password"
        $OPT_OLED && echo "      - set up the OLED display (packages, I2C, service stagebox-oled)"
        $OPT_HOSTNAME && echo "      - change the hostname"
    fi
    echo ""
    confirm "Continue?" || { echo "    Aborted."; exit 0; }
}

# -----------------------------------------------------------------------------
# Step 2: Packages
# -----------------------------------------------------------------------------
install_packages() {
    log_step "Installing packages"

    local apt_pkgs=() pip_specs=() missing=() pkg spec name
    mapfile -t apt_pkgs < <(read_dep_list apt)
    mapfile -t pip_specs < <(read_dep_list pip)
    [[ ${#apt_pkgs[@]} -gt 0 ]] || die "No apt packages found in dependencies.yaml"
    if $OPT_OLED; then
        local oled_pkgs=()
        mapfile -t oled_pkgs < <(read_dep_list apt_oled)
        apt_pkgs+=("${oled_pkgs[@]}")
    fi

    for pkg in "${apt_pkgs[@]}"; do
        dpkg -s "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
    done

    if [[ ${#missing[@]} -eq 0 ]]; then
        log_ok "All ${#apt_pkgs[@]} system packages are installed"
    else
        log_info "Missing system packages: ${missing[*]}"
        export DEBIAN_FRONTEND=noninteractive
        run apt-get update
        # First try all at once. If that fails (for example because one
        # package name is unknown on this release), install one by one so
        # a single name cannot block the rest.
        if ! run apt-get install -y "${missing[@]}"; then
            log_info "Installing packages one by one"
            for pkg in "${missing[@]}"; do
                run apt-get install -y "$pkg" || log_warn "Could not install system package: ${pkg}"
            done
        fi
        log_ok "System packages installed"
    fi

    # Python packages that the distribution does not provide in a suitable version.
    # In a dry run pip itself may not be installed yet, so nothing can be checked.
    if $DRY_RUN && ! command -v pip3 >/dev/null 2>&1; then
        log_info "[dry-run] Python packages are checked once python3-pip is installed: ${pip_specs[*]}"
        return 0
    fi
    for spec in "${pip_specs[@]}"; do
        name="${spec%%[<>=!~ ]*}"
        if pip3 show "$name" >/dev/null 2>&1; then
            continue
        fi
        log_info "Installing Python package: ${spec}"
        run pip3 install --break-system-packages "$spec" || log_warn "Could not install Python package: ${spec}"
    done
    log_ok "Python packages checked"
}

# -----------------------------------------------------------------------------
# Step 3: User
# -----------------------------------------------------------------------------
create_user() {
    log_step "Preparing user ${STAGEBOX_USER}"

    if id "$STAGEBOX_USER" >/dev/null 2>&1; then
        log_ok "User exists"
    else
        run useradd -m -s /bin/bash "$STAGEBOX_USER"
        log_ok "User created (no password: log in with your own user)"
    fi

    local group
    for group in netdev gpio i2c; do
        if getent group "$group" >/dev/null 2>&1; then
            run usermod -aG "$group" "$STAGEBOX_USER"
        fi
    done
}

# -----------------------------------------------------------------------------
# Step 4: Code
# -----------------------------------------------------------------------------
place_code() {
    log_step "Installing Stagebox to ${TARGET_DIR}"

    if [[ "$SOURCE_DIR" == "$TARGET_DIR" ]]; then
        log_ok "Repository is already in place"
    else
        run mkdir -p "$TARGET_DIR"
        # Copy everything including .git, but never overwrite local settings.
        run rsync -a \
            --exclude '__pycache__/' \
            --exclude '/var/' \
            --exclude '/data/admin.yaml' \
            --exclude '/data/internal_secrets.yaml' \
            --exclude '/data/installer_profile.json' \
            --exclude '/data/installer_logo.png' \
            --exclude '/data/language.txt' \
            "${SOURCE_DIR}/" "${TARGET_DIR}/"
        log_ok "Copied from ${SOURCE_DIR}"
    fi
}

prepare_runtime() {
    log_step "Preparing data directories"

    run mkdir -p "$BUILDINGS_DIR" "${TARGET_DIR}/var/log" "$USB_MOUNT"

    local name
    for name in admin.yaml internal_secrets.yaml; do
        if [[ ! -f "${TARGET_DIR}/data/${name}" && -f "${TARGET_DIR}/data/${name}.example" ]]; then
            run cp "${TARGET_DIR}/data/${name}.example" "${TARGET_DIR}/data/${name}"
            log_info "Created data/${name} from the example"
            [[ "$name" == "admin.yaml" ]] && FRESH_ADMIN_CONFIG=true
        fi
    done

    run chmod +x "${TARGET_DIR}/scripts/building_scripts/mk_new_building.sh" \
                 "${TARGET_DIR}/scripts/building_scripts/del_building.sh" \
                 "${TARGET_DIR}/deploy/install.sh" "${TARGET_DIR}/deploy/update.sh"

    run chown -R "${STAGEBOX_USER}:${STAGEBOX_USER}" "$TARGET_DIR" "$BUILDINGS_DIR"
    run chown "${STAGEBOX_USER}:${STAGEBOX_USER}" "$USB_MOUNT"
    log_ok "Directories ready"
}

# -----------------------------------------------------------------------------
# Step 5: System integration
# -----------------------------------------------------------------------------
install_system_files() {
    log_step "Installing services and permissions"

    local deploy="${TARGET_DIR}/deploy"
    $DRY_RUN && [[ ! -d "$deploy" ]] && deploy="${SOURCE_DIR}/deploy"

    install_file "${deploy}/systemd/stagebox.service" /etc/systemd/system/stagebox.service 644
    install_file "${deploy}/systemd/wlan0-up.service" /etc/systemd/system/wlan0-up.service 644

    # polkit: file names starting with 10-/11- so they are evaluated before
    # the distribution's own rules.
    install_file "${deploy}/polkit/10-stagebox.rules" /etc/polkit-1/rules.d/10-stagebox.rules 644
    install_file "${deploy}/polkit/11-networkmanager.rules" /etc/polkit-1/rules.d/11-networkmanager.rules 644

    # sudoers: validate before installing, a broken file locks sudo
    if command -v visudo >/dev/null 2>&1; then
        visudo -cf "${deploy}/sudoers.d/stagebox" >/dev/null \
            || die "deploy/sudoers.d/stagebox failed the syntax check"
    fi
    install_file "${deploy}/sudoers.d/stagebox" /etc/sudoers.d/stagebox 440

    # NetworkManager must manage the interfaces
    local nm_conf=/etc/NetworkManager/NetworkManager.conf
    if [[ -f "$nm_conf" ]] && grep -q '^managed=false' "$nm_conf"; then
        run sed -i 's/^managed=false/managed=true/' "$nm_conf"
        log_info "NetworkManager: set managed=true"
    fi

    run systemctl daemon-reload
    run systemctl enable stagebox.service wlan0-up.service
    run systemctl restart polkit.service || log_warn "Could not restart polkit. A reboot will apply the new rules."
    log_ok "Services installed"
}

# -----------------------------------------------------------------------------
# Optional: OLED status display (--with-oled)
# -----------------------------------------------------------------------------
setup_oled() {
    $OPT_OLED || return 0
    log_step "Setting up the OLED display"

    local oled="${TARGET_DIR}/hardware/oled"
    local i2c_dev="/dev/i2c-${OLED_I2C_BUS}"
    $DRY_RUN && [[ ! -d "$oled" ]] && oled="${SOURCE_DIR}/hardware/oled"

    # The display is driven over I2C. raspi-config switches the bus on
    # without a reboot and makes the setting permanent.
    if [[ -e "$i2c_dev" ]]; then
        log_ok "I2C bus ${OLED_I2C_BUS} is available"
    elif command -v raspi-config >/dev/null 2>&1; then
        log_info "Enabling I2C"
        run raspi-config nonint do_i2c 0 || log_warn "raspi-config could not enable I2C"
        run modprobe i2c-dev || true
    else
        log_warn "raspi-config not found. Enable I2C yourself: dtparam=i2c_arm=on in /boot/firmware/config.txt and the module i2c-dev."
    fi

    if ! $DRY_RUN; then
        # udev creates the device node a moment after the bus is switched on
        local tries
        for tries in $(seq 1 20); do
            [[ -e "$i2c_dev" ]] && break
            sleep 0.5
        done
        if [[ ! -e "$i2c_dev" ]]; then
            log_warn "I2C bus ${OLED_I2C_BUS} is not available yet. Reboot the Pi, the display starts afterwards."
        elif command -v i2cdetect >/dev/null 2>&1; then
            # Probe only the display address. "UU" means a driver holds it.
            if i2cdetect -y "$OLED_I2C_BUS" "0x${OLED_I2C_ADDR}" "0x${OLED_I2C_ADDR}" 2>/dev/null \
                    | grep -qwiE "${OLED_I2C_ADDR}|UU"; then
                log_ok "Display found at address 0x${OLED_I2C_ADDR}"
            else
                log_warn "No display answered at address 0x${OLED_I2C_ADDR} on I2C bus ${OLED_I2C_BUS}. The service is installed anyway; check the cable."
            fi
        fi
    fi

    getent group gpio >/dev/null 2>&1 \
        || log_warn "Group 'gpio' does not exist. stagebox-oled.service expects it (Raspberry Pi OS has it)."

    # The script of the case vendor brings its own display daemon.
    if systemctl is-active --quiet argononed.service 2>/dev/null; then
        log_info "argononed.service is running. If the display flickers, see hardware/README.md."
    fi

    install_file "${oled}/stagebox-oled.service" "$OLED_UNIT" 644
    run systemctl daemon-reload
    run systemctl enable stagebox-oled.service
    if $OPT_START; then
        run systemctl restart stagebox-oled.service \
            || log_warn "stagebox-oled.service did not start. Check: journalctl -u stagebox-oled -n 30"
    fi
    log_ok "OLED service installed"
}

set_hostname() {
    $OPT_HOSTNAME || return 0
    log_step "Setting the hostname"

    local suffix="" iface new_name
    for iface in eth0 end0 wlan0; do
        if [[ -r "/sys/class/net/${iface}/address" ]]; then
            suffix="$(tr -d ':' < "/sys/class/net/${iface}/address" | tail -c 7 | tr '[:upper:]' '[:lower:]')"
            break
        fi
    done
    if [[ -z "$suffix" ]]; then
        log_warn "No network interface found for the hostname. Hostname unchanged."
        return 0
    fi
    new_name="stagebox-${suffix}"
    run hostnamectl set-hostname "$new_name"
    if grep -q '^127\.0\.1\.1' /etc/hosts 2>/dev/null; then
        run sed -i "s/^127\.0\.1\.1.*/127.0.1.1       ${new_name}/" /etc/hosts
    else
        $DRY_RUN || echo "127.0.1.1       ${new_name}" >> /etc/hosts
    fi
    log_ok "Hostname: ${new_name} (reachable as ${new_name}.local after a reboot)"
}

# -----------------------------------------------------------------------------
# Step 6: Start
# -----------------------------------------------------------------------------
start_service() {
    if ! $OPT_START; then
        log_step "Service not started (--no-start)"
        return 0
    fi
    log_step "Starting Stagebox"

    run systemctl restart wlan0-up.service || log_warn "wlan0-up.service reported an error"
    run systemctl restart stagebox.service
    $DRY_RUN && return 0

    local tries
    for tries in $(seq 1 30); do
        if curl -fsS -o /dev/null "http://127.0.0.1:${WEB_PORT}/api/system/ping" 2>/dev/null; then
            log_ok "Web interface is up"
            return 0
        fi
        sleep 1
    done
    log_warn "The web interface did not answer within 30 seconds. Check: journalctl -u stagebox -n 50"
}

summary() {
    local ip_addr=""
    ip_addr="$(hostname -I 2>/dev/null | awk '{print $1}')" || true

    echo ""
    echo -e "${GREEN}============================================${NC}"
    if $DRY_RUN; then
        echo -e "${GREEN}  Dry run finished, nothing was changed${NC}"
    elif $OPT_UPDATE; then
        echo -e "${GREEN}  Stagebox updated to $(cat "${TARGET_DIR}/VERSION" 2>/dev/null || echo '?')${NC}"
    else
        echo -e "${GREEN}  Stagebox $(cat "${TARGET_DIR}/VERSION" 2>/dev/null || echo '') installed${NC}"
    fi
    echo -e "${GREEN}============================================${NC}"
    if ! $DRY_RUN && ! $OPT_UPDATE; then
        echo ""
        echo "  Open:        http://${ip_addr:-<ip-of-this-pi>}:${WEB_PORT}"
        $FRESH_ADMIN_CONFIG && echo "  Admin PIN:   0000  (change it right away)"
        echo "  Logs:        journalctl -u stagebox -f"
        $OPT_OLED && echo "  OLED logs:   journalctl -u stagebox-oled -f"
    fi
    if [[ ${#WARNINGS[@]} -gt 0 ]]; then
        echo ""
        echo -e "${YELLOW}  Warnings:${NC}"
        local w
        for w in "${WARNINGS[@]}"; do
            echo "   - ${w}"
        done
    fi
    echo ""
}

# -----------------------------------------------------------------------------
# Main (kept in a function so the whole file is parsed before anything runs;
# the script may be replaced on disk while an update is in progress)
# -----------------------------------------------------------------------------
main() {
    parse_args "$@"

    echo ""
    echo "============================================"
    if $OPT_UPDATE; then echo "  Stagebox update"; else echo "  Stagebox installation"; fi
    echo "============================================"

    preflight
    show_plan
    install_packages
    if $OPT_UPDATE; then
        [[ "$SOURCE_DIR" == "$TARGET_DIR" ]] || die "--update must be run from ${TARGET_DIR}/deploy"
    else
        create_user
        place_code
    fi
    prepare_runtime
    install_system_files
    setup_oled
    set_hostname
    start_service
    summary
}

main "$@"
exit 0
