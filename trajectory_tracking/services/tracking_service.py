"""Stable mapping interface for offline tests and future live input adapters."""

from ..controllers.nonlinear_cross_track import NonlinearCrossTrackController
from ..models.tracking_data import TrackingInput, TrackingOutput


class TrackingService:
    """Validate mapping input and return one consistent NCTEF output object."""

    def __init__(self, controller=None):
        self._controller = controller or NonlinearCrossTrackController()

    def execute(self, input_data):
        try:
            request = (
                input_data
                if isinstance(input_data, TrackingInput)
                else TrackingInput.from_mapping(input_data)
            )
            return self._controller.compute(request)
        except (ArithmeticError, TypeError, ValueError) as error:
            return TrackingOutput.invalid(error)
