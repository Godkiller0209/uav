#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
PX4_DIR_ARG="${1:-${PX4_DIR:-}}"
WORLD_NAME="uav_sar_ho_guom"
WORLD_DIR="${PROJECT_DIR}/simulation/worlds"
WORLD_FILE="${WORLD_DIR}/${WORLD_NAME}.sdf"

if [[ -z "${PX4_DIR_ARG}" ]]; then
    echo "Usage: bash scripts/start_sitl_ho_guom.sh /path/to/PX4-Autopilot" >&2
    echo "Or set PX4_DIR to the PX4-Autopilot checkout." >&2
    exit 2
fi

if ! PX4_DIR_ARG="$(cd -- "${PX4_DIR_ARG}" 2>/dev/null && pwd)"; then
    echo "PX4 source directory does not exist." >&2
    exit 2
fi

PX4_GZ_MODELS="${PX4_DIR_ARG}/Tools/simulation/gz/models"
PX4_GZ_WORLDS="${PX4_DIR_ARG}/Tools/simulation/gz/worlds"
CREATE_SERVICE="/world/${WORLD_NAME}/create"
if [[ ! -d "${PX4_GZ_MODELS}" || ! -d "${PX4_GZ_WORLDS}" ]]; then
    echo "This launcher requires a PX4 checkout with modern Gazebo (Tools/simulation/gz)." >&2
    echo "It does not modify or target Gazebo Classic." >&2
    exit 2
fi

if [[ ! -f "${WORLD_FILE}" ]]; then
    echo "Gazebo world file is missing: ${WORLD_FILE}" >&2
    exit 2
fi

if ! command -v make >/dev/null 2>&1; then
    echo "make is required to start PX4 SITL." >&2
    exit 2
fi

if ! command -v gz >/dev/null 2>&1; then
    echo "The 'gz' command is required to start Gazebo Sim." >&2
    exit 2
fi

# PX4's generated gz_env.sh resets PX4_GZ_WORLDS to its own source directory
# and then launches that exact SDF path. Start this project-owned world in
# standalone mode so the PX4 checkout does not need a copied or linked file.
if gz topic -l 2>/dev/null | grep -Eq '^/world/.*/clock$'; then
    echo "A Gazebo Sim world is already running. Stop the existing PX4/Gazebo session first." >&2
    exit 2
fi

export PX4_GZ_WORLD="${WORLD_NAME}"
export PX4_GZ_STANDALONE=1
export PX4_GZ_MODELS
export PX4_GZ_WORLDS="${WORLD_DIR}"
export GZ_SIM_RESOURCE_PATH="${WORLD_DIR}:${PX4_GZ_MODELS}:${PX4_GZ_WORLDS}${GZ_SIM_RESOURCE_PATH:+:${GZ_SIM_RESOURCE_PATH}}"

GZ_SERVER_PID=""
GZ_GUI_PID=""

cleanup_gazebo() {
    local process_id
    for process_id in "${GZ_GUI_PID}" "${GZ_SERVER_PID}"; do
        if [[ -n "${process_id}" ]] && kill -0 "${process_id}" 2>/dev/null; then
            kill "${process_id}" 2>/dev/null || true
            wait "${process_id}" 2>/dev/null || true
        fi
    done
}
trap cleanup_gazebo EXIT

echo "Starting Gazebo Sim server with ${WORLD_FILE}"
gz sim --verbose 1 -r -s "${WORLD_FILE}" &
GZ_SERVER_PID=$!

WORLD_READY=0
for _ in {1..30}; do
    if ! kill -0 "${GZ_SERVER_PID}" 2>/dev/null; then
        wait "${GZ_SERVER_PID}" || true
        echo "Gazebo Sim server exited before publishing its world clock." >&2
        exit 1
    fi
    if gz topic -l 2>/dev/null | grep -Fqx "/world/${WORLD_NAME}/clock" \
        && gz service -l 2>/dev/null | grep -Fqx "${CREATE_SERVICE}"; then
        WORLD_READY=1
        break
    fi
    sleep 1
done

if [[ "${WORLD_READY}" -ne 1 ]]; then
    echo "Gazebo world clock or create service was not ready within 30 seconds." >&2
    echo "Expected: /world/${WORLD_NAME}/clock and ${CREATE_SERVICE}" >&2
    echo "Check the Gazebo server output and world system plugins." >&2
    exit 1
fi

if [[ "${HEADLESS:-0}" != "1" ]]; then
    echo "Starting Gazebo Sim GUI. If the desktop reports a Wayland/Qt warning, check whether the GUI still opens; the simulation server is already running."
    gz sim -g &
    GZ_GUI_PID=$!
fi

echo "Gazebo world clock and create service are ready."
echo "Starting PX4 SITL in standalone mode and spawning x500 in ${WORLD_NAME}."
echo "Baylands park scenery is visual-only; the physical ground remains flat and GPS stays anchored at Ho Guom."
make -C "${PX4_DIR_ARG}" px4_sitl gz_x500
