"""Lifecycle management for one MAVSDK Offboard position/velocity stream."""

import asyncio
import math
import time


MAX_HORIZONTAL_SPEED_M_S = 5.0
SETPOINT_PRESTREAM_RATE_HZ = 10.0
SETPOINT_PRESTREAM_DURATION_S = 1.1
WATCHDOG_INTERVAL_S = 0.2
OFFBOARD_MODE_TIMEOUT_S = 3.0
SDK_STOP_TIMEOUT_S = 2.0
SDK_STOP_ATTEMPTS = 2


class OffboardService:
    """Control horizontal NED velocity while holding a Down position target.

    The combined setpoint leaves horizontal position uncontrolled (NaN), fixes
    local NED Down at the target passed to ``start``, and sets horizontal N/E
    velocity. Callers may pass the current Down position or convert an AGL
    target into the active local frame. MAVSDK retransmits at 20 Hz; this
    service prestreams before entering Offboard and supervises safety.
    """

    def __init__(
        self,
        offboard,
        velocity_ned_yaw_type,
        position_ned_yaw_type,
        safety_check,
        state_changed,
    ):
        self._offboard = offboard
        self._velocity_ned_yaw_type = velocity_ned_yaw_type
        self._position_ned_yaw_type = position_ned_yaw_type
        self._safety_check = safety_check
        self._state_changed = state_changed
        self._lock = asyncio.Lock()
        self._watchdog_task = None
        self._active = False
        self._faulted = False
        self._started_at = None
        self._position_setpoint = None
        self._yaw_deg = None
        self.setpoint_updates = 0

    @property
    def active(self):
        return self._active

    @property
    def faulted(self):
        return self._faulted

    async def start(
        self,
        north_m_s,
        east_m_s,
        yaw_deg,
        hold_down_m,
        hold_relative_altitude_m=None,
    ):
        (
            north_m_s,
            east_m_s,
            yaw_deg,
            hold_down_m,
            hold_relative_altitude_m,
        ) = self._validate_command(
            north_m_s,
            east_m_s,
            yaw_deg,
            hold_down_m,
            hold_relative_altitude_m,
        )
        async with self._lock:
            if self._faulted:
                raise RuntimeError(
                    "Offboard đang ở trạng thái lỗi; ngắt kết nối/reconnect SITL "
                    "sau khi xác nhận PX4 đang ở Hold trước khi thử lại."
                )
            if self._active or self._watchdog_task is not None:
                raise RuntimeError("Offboard đã hoạt động; chỉ cho phép một sender.")

            # Keep only the vertical position fixed. NaN horizontal positions
            # leave N/E controlled by velocity; N/E must be NaN as a pair for
            # PX4's multicopter position controller.
            position_setpoint = self._position_ned_yaw_type(
                math.nan, math.nan, hold_down_m, yaw_deg
            )
            velocity_setpoint = self._velocity_ned_yaw_type(
                north_m_s, east_m_s, 0.0, yaw_deg
            )
            self._state_changed(
                "STARTING",
                "Đang gửi setpoint kết hợp ngang/độ cao trước khi vào Offboard.",
            )
            self._position_setpoint = position_setpoint
            self._yaw_deg = yaw_deg
            start_requested = False
            try:
                deadline = time.monotonic() + SETPOINT_PRESTREAM_DURATION_S
                interval = 1.0 / SETPOINT_PRESTREAM_RATE_HZ
                while time.monotonic() < deadline:
                    await self._safety_check()
                    await self._send_setpoint(
                        position_setpoint, velocity_setpoint
                    )
                    remaining = deadline - time.monotonic()
                    if remaining > 0:
                        await asyncio.sleep(min(interval, remaining))

                await self._safety_check()
                start_requested = True
                await self._offboard.start()
                # Recheck after MAVSDK acknowledges start: authorization,
                # telemetry, or flight state may change while its RPC is pending.
                await self._safety_check()
            except (Exception, asyncio.CancelledError) as error:
                self._position_setpoint = None
                self._yaw_deg = None
                if start_requested:
                    try:
                        await self._stop_sdk_with_retry()
                    except Exception as stop_error:
                        self._faulted = True
                        # The start RPC may have reached PX4 even when its
                        # response failed. Keep the session stoppable, but never
                        # permit another Start until the connection is reset.
                        self._active = True
                        error = RuntimeError(
                            f"Start lỗi ({error}); lệnh Stop/Hold cũng lỗi ({stop_error})."
                        )
                self._state_changed(
                    "FAULT" if self._faulted else "FAILED",
                    f"Không khởi động được Offboard: {error}",
                )
                raise

            self._started_at = time.monotonic()
            self._active = True
            self._watchdog_task = asyncio.create_task(self._watchdog())
            self._state_changed(
                "ACTIVE",
                "PX4 đã vào Offboard; "
                f"vận tốc ngang N/E=({north_m_s:.2f}, {east_m_s:.2f}) m/s; "
                f"khóa Local NED Down={hold_down_m:.2f} m"
                + (
                    f" (mục tiêu độ cao tương đối {hold_relative_altitude_m:.2f} m)"
                    if hold_relative_altitude_m is not None
                    else ""
                )
                + f"; yaw={yaw_deg:.1f}°.",
            )

    async def update_horizontal_velocity(self, north_m_s, east_m_s):
        """Update N/E velocity without changing the active Down position target."""
        async with self._lock:
            if not self._active or self._position_setpoint is None:
                raise RuntimeError("Offboard chưa hoạt động để cập nhật vận tốc.")
            (
                north_m_s,
                east_m_s,
                _yaw_deg,
                _hold_down_m,
                _hold_relative_altitude_m,
            ) = self._validate_command(
                north_m_s, east_m_s, self._yaw_deg, 0.0, None
            )
            velocity_setpoint = self._velocity_ned_yaw_type(
                north_m_s, east_m_s, 0.0, self._yaw_deg
            )
            await self._safety_check()
            await self._send_setpoint(
                self._position_setpoint, velocity_setpoint
            )

    async def _send_setpoint(self, position, velocity):
        await self._offboard.set_position_velocity_ned(position, velocity)
        self.setpoint_updates += 1

    async def stop(self, reason="Dừng Offboard theo yêu cầu."):
        async with self._lock:
            if not self._active and not self._faulted:
                task = self._watchdog_task
                self._watchdog_task = None
                if task is not None and task is not asyncio.current_task():
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                return "Offboard không hoạt động."

            self._state_changed("STOPPING", reason)
            task = self._watchdog_task
            self._watchdog_task = None
            if task is not None and task is not asyncio.current_task():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

            try:
                await self._stop_sdk_with_retry()
            except Exception as error:
                self._faulted = True
                self._state_changed(
                    "FAULT",
                    f"PX4 chưa xác nhận Hold: {error}. Offboard có thể còn hoạt động; "
                    "thử Stop lại hoặc ngắt kết nối và kiểm tra failsafe PX4.",
                )
                raise RuntimeError(
                    "Không xác nhận được Offboard stop/Hold từ PX4: "
                    f"{error}"
                ) from error

            self._active = False
            self._started_at = None
            self._position_setpoint = None
            self._yaw_deg = None
            state = "RECOVERY_REQUIRED" if self._faulted else "STOPPED"
            detail = "Offboard đã dừng; MAVSDK yêu cầu PX4 Hold."
            if self._faulted:
                detail += " Ngắt kết nối/reconnect trước khi thử Offboard lại."
            self._state_changed(state, detail)
            return "Offboard đã dừng; PX4 chuyển sang Hold."

    async def relinquish_to_px4(self, reason):
        """Stop local setpoint supervision after PX4 takes over a return mode."""
        async with self._lock:
            task = self._watchdog_task
            self._watchdog_task = None
            if task is not None and task is not asyncio.current_task():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            self._active = False
            self._faulted = False
            self._started_at = None
            self._position_setpoint = None
            self._yaw_deg = None
            self._state_changed("EXTERNAL_CONTROL", str(reason))

    async def _stop_sdk_with_retry(self):
        last_error = None
        for attempt in range(SDK_STOP_ATTEMPTS):
            try:
                await asyncio.wait_for(
                    self._offboard.stop(), timeout=SDK_STOP_TIMEOUT_S
                )
                return
            except Exception as error:
                last_error = error
                if attempt + 1 < SDK_STOP_ATTEMPTS:
                    await asyncio.sleep(0.2)
        raise last_error

    async def _watchdog(self):
        try:
            while self._active:
                await asyncio.sleep(WATCHDOG_INTERVAL_S)
                mode = await self._safety_check()
                if _is_return_flight_mode(mode):
                    await self.relinquish_to_px4(
                        f"PX4 is controlling navigation in {mode}; Offboard yielded."
                    )
                    return
                if (time.monotonic() - self._started_at
                        >= OFFBOARD_MODE_TIMEOUT_S):
                    if mode != "OFFBOARD":
                        raise RuntimeError(
                            f"PX4 chuyển khỏi Offboard (Flight Mode={mode or 'UNKNOWN'})."
                        )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            detail = f"Điều kiện an toàn Offboard không còn đạt: {error}"
            self._faulted = True
            try:
                await self.stop(
                    "Watchdog dừng Offboard do telemetry/trạng thái không an toàn."
                )
            except Exception as stop_error:
                detail += f" Dừng/Hold thất bại: {stop_error}"
            state = "FAULT" if self._active else "RECOVERY_REQUIRED"
            self._state_changed(state, detail)

    @staticmethod
    def _validate_command(
        north_m_s,
        east_m_s,
        yaw_deg,
        hold_down_m,
        hold_relative_altitude_m,
    ):
        values = (north_m_s, east_m_s, yaw_deg, hold_down_m)
        if any(isinstance(value, bool) for value in values):
            raise ValueError("Setpoint Offboard phải là số hữu hạn.")
        try:
            numeric = tuple(float(value) for value in values)
        except (TypeError, ValueError) as error:
            raise ValueError("Setpoint Offboard phải là số hữu hạn.") from error
        if any(not math.isfinite(value) for value in numeric):
            raise ValueError("Setpoint Offboard phải là số hữu hạn.")
        north_m_s, east_m_s, yaw_deg, hold_down_m = numeric
        if hold_relative_altitude_m is not None:
            try:
                hold_relative_altitude_m = float(hold_relative_altitude_m)
            except (TypeError, ValueError) as error:
                raise ValueError("Độ cao tương đối phải là số hữu hạn.") from error
            if not math.isfinite(hold_relative_altitude_m):
                hold_relative_altitude_m = None
        if math.hypot(north_m_s, east_m_s) > MAX_HORIZONTAL_SPEED_M_S:
            raise ValueError(
                "Tốc độ ngang tổng hợp bị giới hạn ở "
                f"{MAX_HORIZONTAL_SPEED_M_S:.1f} m/s cho Offboard."
            )
        if not 0.0 <= yaw_deg < 360.0:
            raise ValueError("Yaw phải nằm trong khoảng [0, 360) độ.")
        return (
            north_m_s,
            east_m_s,
            yaw_deg,
            hold_down_m,
            hold_relative_altitude_m,
        )


def _is_return_flight_mode(mode):
    if mode is None:
        return False
    normalized = str(mode).strip().upper().replace("-", "_").replace(" ", "_")
    return normalized in {
        "RTL", "AUTO_RTL", "RETURN_TO_LAUNCH", "AUTO_RETURN_TO_LAUNCH",
        "RETURN", "AUTO_RETURN",
    }
