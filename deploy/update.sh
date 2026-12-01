#!/bin/bash
# =============================================================================
# Stagebox update
#
# Pulls the latest version from the git repository and refreshes packages
# and system files. Your buildings and settings are not touched.
#
# Usage:
#   sudo /home/coredev/stagebox/deploy/update.sh
#
# The web interface starts this script for its "Update" button. Progress is
# written to var/update_status.json, the output goes to the journal:
#   journalctl -u stagebox-update
# =============================================================================

set -euo pipefail

STAGEBOX_USER="coredev"
TARGET_DIR="/home/${STAGEBOX_USER}/stagebox"
STATUS_FILE="${TARGET_DIR}/var/update_status.json"

OLD_VERSION="unknown"
NEW_VERSION="unknown"

# Write the status file read by the web interface.
# Arguments: state (running|success|failed), message
write_status() {
    local state="$1" message="$2"
    # Keep the message JSON-safe
    message="${message//\\/ }"
    message="${message//\"/\'}"
    mkdir -p "$(dirname "$STATUS_FILE")" 2>/dev/null || return 0
    printf '{"state": "%s", "message": "%s", "from_version": "%s", "to_version": "%s", "updated_at": "%s"}\n' \
        "$state" "$message" "$OLD_VERSION" "$NEW_VERSION" "$(date -Iseconds)" \
        > "${STATUS_FILE}.tmp" 2>/dev/null || return 0
    mv -f "${STATUS_FILE}.tmp" "$STATUS_FILE" 2>/dev/null || return 0
    chown "${STAGEBOX_USER}:${STAGEBOX_USER}" "$STATUS_FILE" 2>/dev/null || true
}

fail() {
    echo "error: $1" >&2
    write_status failed "$1"
    exit 1
}

# Kept in a function so the whole file is parsed before git replaces it.
main() {
    [[ $EUID -eq 0 ]] || { echo "error: Please run as root: sudo $0" >&2; exit 1; }
    [[ -d "${TARGET_DIR}/.git" ]] \
        || fail "${TARGET_DIR} is not a git checkout. Install Stagebox with 'git clone' to use this script."

    OLD_VERSION="$(cat "${TARGET_DIR}/VERSION" 2>/dev/null || echo unknown)"
    NEW_VERSION="$OLD_VERSION"

    echo "==> Fetching the latest version"
    write_status running "Fetching the latest version"
    # HOME is set explicitly: under sudo it would point to root's home
    if ! runuser -u "$STAGEBOX_USER" -- env HOME="/home/${STAGEBOX_USER}" git -C "$TARGET_DIR" pull --ff-only; then
        fail "git pull failed. Local changes in ${TARGET_DIR}? Check with: git -C ${TARGET_DIR} status"
    fi

    NEW_VERSION="$(cat "${TARGET_DIR}/VERSION" 2>/dev/null || echo unknown)"
    echo "==> Version: ${OLD_VERSION} -> ${NEW_VERSION}"

    write_status running "Installing packages and system files"
    if ! "${TARGET_DIR}/deploy/install.sh" --update --yes; then
        fail "The installer reported an error. Details: journalctl -u stagebox-update"
    fi

    write_status success "Updated to ${NEW_VERSION}"
}

main "$@"
exit 0
