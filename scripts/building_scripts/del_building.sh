#!/bin/bash
# del_building.sh - Delete a Stagebox building
#
# Usage: del_building.sh <building_name>
#
# Removes the building directory and all its data.
# WARNING: This is irreversible!

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Configuration
BUILDINGS_DIR="/home/coredev/buildings"
PROTECTED_DIRS=""

# Check arguments
if [ -z "$1" ]; then
    echo -e "${RED}Error: Building name required${NC}"
    echo "Usage: $0 <building_name>"
    exit 1
fi

BUILDING_NAME="$1"
BUILDING_PATH="${BUILDINGS_DIR}/${BUILDING_NAME}"

# Validate building name (lowercase, alphanumeric, underscore).
# This also keeps path components like ".." out of the rm below.
if [[ ! "$BUILDING_NAME" =~ ^[a-z0-9_]+$ ]]; then
    echo -e "${RED}Error: Invalid building name${NC}"
    exit 1
fi

# Check if trying to delete protected directory
for protected in $PROTECTED_DIRS; do
    if [ "$BUILDING_NAME" = "$protected" ]; then
        echo -e "${RED}Error: Cannot delete protected directory '${BUILDING_NAME}'${NC}"
        exit 1
    fi
done

# Check if building exists
if [ ! -d "$BUILDING_PATH" ]; then
    echo -e "${RED}Error: Building '${BUILDING_NAME}' not found${NC}"
    exit 1
fi

# Check if it's actually a Stagebox building
if [ ! -f "${BUILDING_PATH}/stagebox/data/config.yaml" ]; then
    echo -e "${RED}Error: '${BUILDING_NAME}' is not a valid Stagebox building${NC}"
    echo "Missing: ${BUILDING_PATH}/stagebox/data/config.yaml"
    exit 1
fi

# Confirmation (skip if running non-interactively, e.g., from web UI)
if [ -t 0 ]; then
    echo -e "${YELLOW}WARNING: This will permanently delete all data for '${BUILDING_NAME}'!${NC}"
    echo ""
    echo "Contents to be deleted:"
    du -sh "${BUILDING_PATH}" 2>/dev/null || echo "  ${BUILDING_PATH}"
    echo ""
    read -p "Type '${BUILDING_NAME}' to confirm deletion: " confirm
    
    if [ "$confirm" != "$BUILDING_NAME" ]; then
        echo "Deletion cancelled."
        exit 0
    fi
fi

echo -e "${YELLOW}Deleting building: ${BUILDING_NAME}${NC}"

# Remove the directory
rm -rf "${BUILDING_PATH}"

echo ""
echo -e "${GREEN}✓ Building '${BUILDING_NAME}' deleted successfully!${NC}"
