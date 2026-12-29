#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd -- "${SCRIPT_DIR}/.." && pwd)"
CONFIG_FILE="${PROJECT_DIR}/simulation/configs/sitl_swarm_ho_guom.env"
if [[ ! -f "${CONFIG_FILE}" ]]; then
    echo "Missing SITL swarm config: ${CONFIG_FILE}" >&2
    exit 2
fi
# Project-owned file containing configuration assignments.
# shellcheck disable=SC1090
source "${CONFIG_FILE}"

PX4_DIR_ARG="${1:-${PX4_DIR:-}}"
REQUESTED_COUNT="${2:-${UAV_COUNT:-${UAV_COUNT_DEFAULT}}}"
SPAWN_SPACING_M="${SPAWN_SPACING_M:-${SPAWN_SPACING_M_DEFAULT}}"
SPAWN_AXIS="${SPAWN_AXIS:-${SPAWN_AXIS_DEFAULT}}"
SPAWN_HEIGHT_M="${SPAWN_HEIGHT_M:-${SPAWN_HEIGHT_M_DEFAULT}}"
SPAWN_SETTLE_SECONDS="${SPAWN_SETTLE_SECONDS:-${SPAWN_SETTLE_SECONDS_DEFAULT}}"
PX4_MODEL="${PX4_MODEL:-${PX4_MODEL_DEFAULT}}"
WORLD_NAME="uav_sar_ho_guom"
WORLD_DIR="${PROJECT_DIR}/simulation/worlds"
WORLD_FILE="${WORLD_DIR}/${WORLD_NAME}.sdf"

usage() {
    echo "Usage: bash scripts/start_sitl_swarm_ho_guom.sh /path/to/PX4-Autopilot [uav_count]" >&2
    echo "Defaults: ${UAV_COUNT_DEFAULT} UAVs, ${SPAWN_SPACING_M_DEFAULT} m spacing, ${SPAWN_HEIGHT_M_DEFAULT} m spawn height." >&2
    echo "You can also set PX4_DIR, UAV_COUNT, SPAWN_SPACING_M, SPAWN_AXIS, SPAWN_HEIGHT_M, or SPAWN_SETTLE_SECONDS in the environment." >&2
}
if [[ -z "${PX4_DIR_ARG}" ]]; then
    usage
    exit 2
fi
if ! PX4_DIR_ARG="$(cd -- "${PX4_DIR_ARG}" 2>/dev/null && pwd)"; then
    echo "PX4 source directory does not exist." >&2
    exit 2
fi

if [[ ! "${REQUESTED_COUNT}" =~ ^[0-9]+$ ]]; then
    echo "UAV count must be an integer from 1 to 10; got '${REQUESTED_COUNT}'." >&2
    exit 2
fi
UAV_COUNT_NUM=$((10#${REQUESTED_COUNT}))
if (( UAV_COUNT_NUM < 1 || UAV_COUNT_NUM > 10 )); then
    echo "This PX4 checkout supports unique MAVSDK endpoints for 1 to 10 instances." >&2
    exit 2
fi
if [[ ! "${SPAWN_SPACING_M}" =~ ^[0-9]+$ ]]; then
    echo "SPAWN_SPACING_M must be an integer of at least 4 m." >&2
    exit 2
fi
SPAWN_SPACING_NUM=$((10#${SPAWN_SPACING_M}))
if (( SPAWN_SPACING_NUM < 4 )); then
    echo "Spawn spacing must be at least 4 m." >&2
    exit 2
fi
if [[ "${SPAWN_AXIS}" != "x" && "${SPAWN_AXIS}" != "y" ]]; then
    echo "SPAWN_AXIS must be x or y." >&2
    exit 2
fi
if [[ ! "${SPAWN_HEIGHT_M}" =~ ^[0-9]+([.][0-9]+)?$ ]] \
    || ! awk -v height="${SPAWN_HEIGHT_M}" 'BEGIN { exit !(height > 0) }'; then
    echo "SPAWN_HEIGHT_M must be a positive number of metres." >&2
    exit 2
fi
if [[ ! "${SPAWN_SETTLE_SECONDS}" =~ ^[0-9]+$ ]]; then
    echo "SPAWN_SETTLE_SECONDS must be an integer from 1 to 30." >&2
    exit 2
fi
SPAWN_SETTLE_SECONDS_NUM=$((10#${SPAWN_SETTLE_SECONDS}))
if (( SPAWN_SETTLE_SECONDS_NUM < 1 || SPAWN_SETTLE_SECONDS_NUM > 30 )); then
    echo "SPAWN_SETTLE_SECONDS must be an integer from 1 to 30." >&2
    exit 2
fi

PX4_BUILD_DIR="${PX4_DIR_ARG}/build/px4_sitl_default"
PX4_BIN="${PX4_BUILD_DIR}/bin/px4"
PX4_ETC="${PX4_BUILD_DIR}/etc"
PX4_GZ_MODELS="${PX4_DIR_ARG}/Tools/simulation/gz/models"
PX4_GZ_WORLDS="${PX4_DIR_ARG}/Tools/simulation/gz/worlds"
PX4_RC_S="${PX4_DIR_ARG}/ROMFS/px4fmu_common/init.d-posix/rcS"
PX4_RC_MAVLINK="${PX4_DIR_ARG}/ROMFS/px4fmu_common/init.d-posix/px4-rc.mavlink"
PX4_RC_SIMULATOR="${PX4_DIR_ARG}/ROMFS/px4fmu_common/init.d-posix/px4-rc.simulator"
if [[ ! -x "${PX4_BIN}" || ! -d "${PX4_ETC}" ]]; then
    echo "PX4 SITL build not found at ${PX4_BUILD_DIR}; build gz_x500 first." >&2
    exit 2
fi
if [[ ! -d "${PX4_GZ_MODELS}" || ! -d "${PX4_GZ_WORLDS}" || ! -f "${WORLD_FILE}" ]]; then
    echo "PX4 Gazebo assets or project world are missing." >&2
    exit 2
fi
if [[ "${PX4_MODEL}" != "gz_x500" || ! -f "${PX4_ETC}/init.d-posix/airframes/4001_gz_x500" ]]; then
    echo "This M1 launcher supports the built PX4 gz_x500 airframe." >&2
    exit 2
fi

# Confirm the actual PX4 source mapping before launching.
if ! grep -Fq 'param set MAV_SYS_ID $((px4_instance+1))' "${PX4_RC_S}" \
    || ! grep -Fq 'udp_offboard_port_remote=$((14540+px4_instance))' "${PX4_RC_MAVLINK}" \
    || ! grep -Fq 'udp_offboard_port_local=$((14580+px4_instance))' "${PX4_RC_MAVLINK}" \
    || ! grep -Fq 'udp_gcs_port_local=$((18570+px4_instance))' "${PX4_RC_MAVLINK}" \
    || ! grep -Fq 'gz_bridge start' "${PX4_RC_SIMULATOR}"; then
    echo "PX4 source mapping differs from this launcher. Review rcS and PX4 MAVLink/Gazebo init scripts." >&2
    exit 2
fi
for required_command in gz pgrep ss; do
    if ! command -v "${required_command}" >/dev/null 2>&1; then
        echo "Required command is missing: ${required_command}" >&2
        exit 2
    fi
done
if gz topic -l 2>/dev/null | grep -Eq '^/world/.*/clock$'; then
    echo "A Gazebo world is already running. Stop the current PX4/Gazebo session first." >&2
    exit 2
fi
if pgrep -x px4 >/dev/null 2>&1; then
    echo "A PX4 process is already running. Stop the current SITL session first." >&2
    pgrep -a -x px4 || true
    exit 2
fi

PORT_SNAPSHOT="$(ss -H -lun 2>/dev/null)" || {
    echo "Cannot inspect UDP endpoints with ss; run this launcher in a normal user terminal." >&2
    exit 2
}
for ((instance = 0; instance < UAV_COUNT_NUM; instance++)); do
    for port in $((14540 + instance)) $((14580 + instance)) $((18570 + instance)); do
        if awk -v suffix=":${port}" '$5 ~ (suffix "$") { found = 1 } END { exit found ? 0 : 1 }' <<<"${PORT_SNAPSHOT}"; then
            echo "UDP port ${port} is already bound. Stop its owner before starting the swarm." >&2
            exit 2
        fi
    done
done

export PX4_GZ_WORLD="${WORLD_NAME}"
export PX4_GZ_STANDALONE=1
export PX4_GZ_MODELS
export PX4_GZ_WORLDS="${WORLD_DIR}"
export GZ_SIM_RESOURCE_PATH="${WORLD_DIR}:${PX4_GZ_MODELS}:${PX4_GZ_WORLDS}${GZ_SIM_RESOURCE_PATH:+:${GZ_SIM_RESOURCE_PATH}}"

GZ_SERVER_PID=""
GZ_GUI_PID=""
PX4_PIDS=()
PX4_LOGS=()
stop_process() {
    local process_id="${1:-}"
    [[ -n "${process_id}" ]] || return 0
    if kill -0 "${process_id}" 2>/dev/null; then
        kill -TERM "${process_id}" 2>/dev/null || true
    fi
}
cleanup() {
    local exit_status=$?
    local process_id
    trap - EXIT INT TERM
    for process_id in "${PX4_PIDS[@]:-}"; do stop_process "${process_id}"; done
    for process_id in "${GZ_GUI_PID}" "${GZ_SERVER_PID}"; do stop_process "${process_id}"; done

    for _ in {1..50}; do
        local still_running=0
        for process_id in "${PX4_PIDS[@]:-}" "${GZ_GUI_PID}" "${GZ_SERVER_PID}"; do
            if [[ -n "${process_id}" ]] && kill -0 "${process_id}" 2>/dev/null; then still_running=1; fi
        done
        (( still_running == 0 )) && break
        sleep 0.1
    done
    for process_id in "${PX4_PIDS[@]:-}" "${GZ_GUI_PID}" "${GZ_SERVER_PID}"; do
        if [[ -n "${process_id}" ]] && kill -0 "${process_id}" 2>/dev/null; then
            kill -KILL "${process_id}" 2>/dev/null || true
        fi
        [[ -n "${process_id}" ]] && wait "${process_id}" 2>/dev/null || true
    done
    return "${exit_status}"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "Starting Gazebo Sim world ${WORLD_NAME}"
gz sim --verbose 1 -r -s "${WORLD_FILE}" &
GZ_SERVER_PID=$!
CREATE_SERVICE="/world/${WORLD_NAME}/create"
WORLD_READY=0
for _ in {1..30}; do
    if ! kill -0 "${GZ_SERVER_PID}" 2>/dev/null; then
        echo "Gazebo Sim server exited before publishing the world clock." >&2
        exit 1
    fi
    if gz topic -l 2>/dev/null | grep -Fqx "/world/${WORLD_NAME}/clock" \
        && gz service -l 2>/dev/null | grep -Fqx "${CREATE_SERVICE}"; then
        WORLD_READY=1
        break
    fi
    sleep 1
done
if (( WORLD_READY != 1 )); then
    echo "Gazebo world clock/create service did not become ready within 30 seconds." >&2
    exit 1
fi
if [[ "${HEADLESS:-0}" != "1" ]]; then
    gz sim -g &
    GZ_GUI_PID=$!
fi

LOG_DIR="${PX4_BUILD_DIR}/swarm_logs_$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p "${LOG_DIR}"
echo "PX4 logs: ${LOG_DIR}"
echo "Starting ${UAV_COUNT_NUM} x500 SITL instances."
for ((instance = 0; instance < UAV_COUNT_NUM; instance++)); do
    instance_id=$((instance + 1))
    model_name="x500_${instance}"
    spawn_offset=$((instance * SPAWN_SPACING_NUM - ((UAV_COUNT_NUM - 1) * SPAWN_SPACING_NUM / 2)))
    spawn_x=0
    spawn_y=0
    if [[ "${SPAWN_AXIS}" == "x" ]]; then
        spawn_x="${spawn_offset}"
    else
        spawn_y="${spawn_offset}"
    fi
    spawn_pose="${spawn_x},${spawn_y},${SPAWN_HEIGHT_M},0,0,0"
    instance_log="${LOG_DIR}/uav_${instance_id}_instance_${instance}.log"
    echo "UAV-${instance_id}: PX4 instance ${instance}, model ${model_name}, pose ${spawn_pose}, MAVSDK udpin://0.0.0.0:$((14540 + instance))"

    instance_dir="${PX4_BUILD_DIR}/instance_${instance}"
    mkdir -p "${instance_dir}"
    (
        cd "${instance_dir}"
        export PX4_SIM_MODEL="${PX4_MODEL}"
        export PX4_GZ_WORLD="${WORLD_NAME}"
        export PX4_GZ_MODEL_POSE="${spawn_pose}"
        export PX4_GZ_STANDALONE=1
        export PX4_GZ_MODELS PX4_GZ_WORLDS
        export GZ_SIM_RESOURCE_PATH
        exec "${PX4_BIN}" -i "${instance}" -d "${PX4_ETC}"
    ) >"${instance_log}" 2>&1 &
    instance_pid=$!
    PX4_PIDS+=("${instance_pid}")
    PX4_LOGS+=("${instance_log}")

    model_ready=0
    for _ in {1..45}; do
        if ! kill -0 "${instance_pid}" 2>/dev/null; then
            set +e
            wait "${instance_pid}"
            instance_status=$?
            set -e
            echo "PX4 instance ${instance} exited during model startup (status ${instance_status})." >&2
            tail -n 35 "${instance_log}" >&2 || true
            exit 1
        fi
        if gz model --list 2>/dev/null | grep -Fq "${model_name}"; then
            model_ready=1
            break
        fi
        sleep 1
    done
    if (( model_ready != 1 )); then
        echo "Timed out waiting for Gazebo model ${model_name}." >&2
        tail -n 35 "${instance_log}" >&2 || true
        exit 1
    fi
    echo "Gazebo model ${model_name} is present."
    echo "Waiting ${SPAWN_SETTLE_SECONDS_NUM}s for ${model_name} to settle on the ground."
    sleep "${SPAWN_SETTLE_SECONDS_NUM}"
done

echo
echo "All requested PX4/Gazebo instances are running."
echo "Connect separately to these endpoints (M1 has no Fleet Manager):"
for ((instance = 0; instance < UAV_COUNT_NUM; instance++)); do
    printf '  UAV-%d | System ID %d | udpin://0.0.0.0:%d | Gazebo model x500_%d\n' \
        "$((instance + 1))" "$((instance + 1))" "$((14540 + instance))" "${instance}"
done
echo "Press Ctrl+C to stop the launched PX4 instances and Gazebo world."

while true; do
    for instance in "${!PX4_PIDS[@]}"; do
        instance_pid="${PX4_PIDS[instance]}"
        if ! kill -0 "${instance_pid}" 2>/dev/null; then
            set +e
            wait "${instance_pid}"
            instance_status=$?
            set -e
            echo "PX4 instance ${instance} stopped unexpectedly (status ${instance_status})." >&2
            tail -n 35 "${PX4_LOGS[instance]}" >&2 || true
            exit 1
        fi
    done
    sleep 1
done
