#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PX4_DIR_ARG="${1:-${PX4_DIR:-}}"

if [[ -z "${PX4_DIR_ARG}" ]]; then
    echo "Usage: bash scripts/start_sitl_ho_guom.sh /path/to/PX4-Autopilot" >&2
    echo "Or set PX4_DIR to the PX4-Autopilot checkout." >&2
    exit 2
fi

if ! PX4_DIR_ARG="$(cd -- "${PX4_DIR_ARG}" 2>/dev/null && pwd)"; then
    echo "PX4 source directory does not exist." >&2
    exit 2
fi

if [[ ! -d "${PX4_DIR_ARG}/Tools/simulation/gz/worlds" ]]; then
    echo "This launcher requires a PX4 checkout with modern Gazebo (Tools/simulation/gz)." >&2
    echo "It does not modify or target Gazebo Classic." >&2
    exit 2
fi

if ! command -v make >/dev/null 2>&1; then
    echo "make is required to start PX4 SITL." >&2
    exit 2
fi

WORLD_DIR="${PROJECT_DIR}/simulation/worlds"
export PX4_GZ_WORLD="uav_sar_ho_guom"
export GZ_SIM_RESOURCE_PATH="${WORLD_DIR}${GZ_SIM_RESOURCE_PATH:+:${GZ_SIM_RESOURCE_PATH}}"

echo "Starting PX4 SITL with the project-owned Ho Guom georeferenced world."
echo "Gazebo renders a simple simulation ground plane; it does not render Hanoi."
exec make -C "${PX4_DIR_ARG}" px4_sitl gz_x500
