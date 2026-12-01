#!/bin/bash
# mk_new_building.sh - Create a new Stagebox building
#
# Usage: mk_new_building.sh <building_name>
#
# Creates a building directory with config from stagebox/data/*.example
# No sudo needed - everything under /home/coredev/buildings/

set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# Configuration - single source of truth
STAGEBOX_DATA="/home/coredev/stagebox/data"
BUILDINGS_DIR="/home/coredev/buildings"

# Check arguments
if [ -z "$1" ]; then
    echo -e "${RED}Error: Building name required${NC}"
    echo "Usage: $0 <building_name>"
    exit 1
fi

BUILDING_NAME="$1"
BUILDING_PATH="${BUILDINGS_DIR}/${BUILDING_NAME}"
DATA_PATH="${BUILDING_PATH}/stagebox/data"

# Validate building name (lowercase, alphanumeric, underscore)
if [[ ! "$BUILDING_NAME" =~ ^[a-z0-9_]+$ ]]; then
    echo -e "${RED}Error: Invalid building name${NC}"
    echo "Use only lowercase letters, numbers, and underscores"
    exit 1
fi

# Check if building already exists
if [ -d "$BUILDING_PATH" ]; then
    echo -e "${RED}Error: Building '${BUILDING_NAME}' already exists${NC}"
    exit 1
fi

# Ensure buildings directory exists
mkdir -p "$BUILDINGS_DIR"

echo -e "${GREEN}Creating building: ${BUILDING_NAME}${NC}"

# Create directory structure
echo "  Creating directories..."
mkdir -p "${DATA_PATH}"
mkdir -p "${DATA_PATH}/profiles"
mkdir -p "${DATA_PATH}/scripts"

# Copy config.yaml from example
echo "  Creating config.yaml..."
if [ -f "${STAGEBOX_DATA}/config.yaml.example" ]; then
    cp "${STAGEBOX_DATA}/config.yaml.example" "${DATA_PATH}/config.yaml"
else
    echo -e "${RED}Error: config.yaml.example not found in ${STAGEBOX_DATA}${NC}"
    exit 1
fi

# Copy secrets.yaml from example
echo "  Creating secrets.yaml..."
if [ -f "${STAGEBOX_DATA}/secrets.yaml.example" ]; then
    cp "${STAGEBOX_DATA}/secrets.yaml.example" "${DATA_PATH}/secrets.yaml"
else
    echo -e "${RED}Error: secrets.yaml.example not found in ${STAGEBOX_DATA}${NC}"
    exit 1
fi

# Copy ip_state.json from example
echo "  Creating ip_state.json..."
if [ -f "${STAGEBOX_DATA}/ip_state.json.example" ]; then
    cp "${STAGEBOX_DATA}/ip_state.json.example" "${DATA_PATH}/ip_state.json"
else
    echo -e "${YELLOW}  Warning: ip_state.json.example not found, creating default${NC}"
    echo '{"version": 2, "devices": {}}' > "${DATA_PATH}/ip_state.json"
fi

# Copy shelly_model_map.yaml
echo "  Copying shelly_model_map.yaml..."
if [ -f "${STAGEBOX_DATA}/shelly_model_map.yaml" ]; then
    cp "${STAGEBOX_DATA}/shelly_model_map.yaml" "${DATA_PATH}/shelly_model_map.yaml"
else
    echo -e "${YELLOW}  Warning: shelly_model_map.yaml not found${NC}"
fi

# Copy profiles
echo "  Copying profiles..."
if [ -d "${STAGEBOX_DATA}/profiles" ]; then
    for profile in "${STAGEBOX_DATA}/profiles"/*.yaml; do
        if [ -f "$profile" ]; then
            filename=$(basename "$profile")
            # Skip schema file
            if [[ "$filename" != "_schema.yaml" ]]; then
                cp "$profile" "${DATA_PATH}/profiles/"
                echo "    - ${filename}"
            fi
        fi
    done
else
    echo -e "${YELLOW}  Warning: No profiles found in ${STAGEBOX_DATA}/profiles${NC}"
fi

# Copy scripts
echo "  Copying scripts..."
if [ -d "${STAGEBOX_DATA}/scripts" ]; then
    for script in "${STAGEBOX_DATA}/scripts"/*.js; do
        if [ -f "$script" ]; then
            filename=$(basename "$script")
            cp "$script" "${DATA_PATH}/scripts/"
            echo "    - ${filename}"
        fi
    done
else
    echo -e "${YELLOW}  Warning: No scripts found in ${STAGEBOX_DATA}/scripts${NC}"
fi

echo ""
echo -e "${GREEN}✓ Building '${BUILDING_NAME}' created successfully!${NC}"
echo ""
echo "  Location: ${BUILDING_PATH}"
echo ""
echo "  Next steps:"
echo "  1. Open Web-UI and configure:"
echo "     - WiFi credentials"
echo "     - IP pool range for your network"
echo "  2. Or edit manually:"
echo "     - ${DATA_PATH}/config.yaml"
echo "     - ${DATA_PATH}/secrets.yaml"
echo ""