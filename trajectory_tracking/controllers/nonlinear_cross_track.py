"""Nonlinear cross-track error feedback (NCTEF) controller."""

import math

from ..geometry.line_geometry import build_line_geometry
from ..models.tracking_data import NEDPoint, TrackingInput, TrackingOutput


class NonlinearCrossTrackController:
    """Compute a desired horizontal NED velocity for one infinite reference line."""

    def compute(self, tracking_input):
        if not isinstance(tracking_input, TrackingInput):
            raise ValueError("tracking_input must be a TrackingInput instance.")

        line = build_line_geometry(
            tracking_input.segment_start,
            tracking_input.segment_end,
        )
        projection = line.project(tracking_input.uav_position)
        correction = -math.atan(
            tracking_input.cross_track_gain_per_m
            * projection.cross_track_error_m
        )
        desired_heading = _wrap_pi(line.heading_rad + correction)
        reference_speed = tracking_input.reference_speed_m_s

        velocity_north = reference_speed * math.cos(desired_heading)
        velocity_east = reference_speed * math.sin(desired_heading)
        velocity_tangent = reference_speed * math.cos(correction)
        velocity_normal = reference_speed * math.sin(correction)

        tangent_component = NEDPoint(
            north_m=velocity_tangent * line.tangent.north_m,
            east_m=velocity_tangent * line.tangent.east_m,
        )
        normal_component = NEDPoint(
            north_m=velocity_normal * line.normal.north_m,
            east_m=velocity_normal * line.normal.east_m,
        )

        # Guard the documented decomposition invariant against convention drift.
        decomposition_error = math.hypot(
            tangent_component.north_m + normal_component.north_m
            - velocity_north,
            tangent_component.east_m + normal_component.east_m
            - velocity_east,
        )
        if decomposition_error > 1e-9 * max(1.0, reference_speed):
            raise ArithmeticError("Velocity decomposition does not match V_d.")

        return TrackingOutput(
            is_valid=True,
            line_equation=line.equation,
            segment_length_m=line.length_m,
            projection_point_g=projection.point_g,
            projection_parameter_s=projection.parameter_s,
            distance_uav_to_line_m=projection.distance_m,
            cross_track_error_m=projection.cross_track_error_m,
            path_tangent=line.tangent,
            path_normal=line.normal,
            path_heading_rad=line.heading_rad,
            correction_angle_rad=correction,
            desired_heading_rad=desired_heading,
            velocity_tangent_m_s=velocity_tangent,
            velocity_normal_m_s=velocity_normal,
            velocity_tangent_vector=tangent_component,
            velocity_normal_vector=normal_component,
            velocity_north_m_s=velocity_north,
            velocity_east_m_s=velocity_east,
            velocity_down_m_s=0.0,
            velocity_magnitude_m_s=math.hypot(
                velocity_north, velocity_east
            ),
        )


def _wrap_pi(angle):
    return (angle + math.pi) % (2.0 * math.pi) - math.pi
