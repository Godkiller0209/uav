"""PX4 flight modes accepted when launching the fleet tracker."""

TRACKING_HOLD_MODES = frozenset({"HOLD", "POSCTL", "POSITION"})
TRACKING_GROUND_MODES = TRACKING_HOLD_MODES | {
    "MISSION", "RETURN_TO_LAUNCH", "RTL", "AUTO_RTL", "LAND",
}
