"""Dedicated queued SQLite writer, kept outside the MAVSDK control loop."""

from concurrent.futures import Future
from queue import Empty, Queue
from threading import Thread
import time

from .flight_database import FlightDatabase


SAMPLE_BATCH_SIZE = 50
SAMPLE_FLUSH_INTERVAL_S = 0.1
SAMPLE_WRITE_ATTEMPTS = 3


class FlightLogger:
    """Serialize flight writes on a background thread and expose read storage."""

    def __init__(self, database=None):
        self.database = database or FlightDatabase()
        self.database.initialize()
        self.database.recover_unfinished()
        self._queue = Queue()
        self._error_handler = None
        self._closed = False
        self._thread = Thread(
            target=self._writer_loop,
            name="uav-flight-log-writer",
            daemon=True,
        )
        self._thread.start()

    def set_error_handler(self, callback):
        self._error_handler = callback

    def start_flight(self, total_path_length_m, segment_count, tolerance_m=1.5,
                     algorithm="trajectory_tracking"):
        future = Future()
        if self._closed:
            future.set_exception(RuntimeError("FlightLogger đã đóng."))
            return future
        self._queue.put((
            "start", float(total_path_length_m), int(segment_count),
            float(tolerance_m), str(algorithm), future,
        ))
        return future

    def record_sample(self, flight_id, sample):
        if not self._closed:
            self._queue.put(("sample", int(flight_id), dict(sample)))

    def record_event(self, flight_id, event_type, details=""):
        if not self._closed:
            self._queue.put((
                "event", int(flight_id), str(event_type), str(details)
            ))

    def set_status(self, flight_id, status, reason=""):
        if not self._closed:
            self._queue.put((
                "status", int(flight_id), str(status), str(reason)
            ))

    def finish_flight(self, flight_id, status, duration_s, reason=""):
        if not self._closed:
            self._queue.put((
                "finish", int(flight_id), str(status), float(duration_s),
                str(reason),
            ))

    def flush(self, timeout_s=3.0):
        future = Future()
        if self._closed:
            return False
        self._queue.put(("barrier", future))
        try:
            future.result(timeout=timeout_s)
            return True
        except Exception:
            return False

    def close(self, timeout_s=3.0):
        if self._closed:
            return
        self._closed = True
        self._queue.put(("close",))
        self._thread.join(timeout=max(0.1, float(timeout_s)))

    def _report_error(self, error):
        callback = self._error_handler
        if callback is not None:
            try:
                callback(str(error))
            except Exception:
                pass

    def _writer_loop(self):
        pending = []
        while True:
            try:
                item = self._queue.get(timeout=SAMPLE_FLUSH_INTERVAL_S)
            except Empty:
                self._flush_samples(pending)
                pending.clear()
                continue

            command = item[0]
            if command == "sample":
                pending.append((item[1], item[2]))
                if len(pending) >= SAMPLE_BATCH_SIZE:
                    self._flush_samples(pending)
                    pending.clear()
                continue

            self._flush_samples(pending)
            pending.clear()
            if command == "close":
                return
            if command == "barrier":
                item[1].set_result(True)
                continue

            try:
                if command == "start":
                    flight_id = self.database.create_flight(
                        item[1], item[2], item[3], item[4]
                    )
                    item[5].set_result(flight_id)
                elif command == "event":
                    self.database.record_event(item[1], item[2], item[3])
                elif command == "status":
                    self.database.set_status(item[1], item[2], item[3])
                elif command == "finish":
                    self.database.finish_flight(
                        item[1], item[2], item[3], item[4]
                    )
            except Exception as error:
                self._report_error(error)
                if command == "start" and not item[5].done():
                    item[5].set_exception(error)

    def _flush_samples(self, pending):
        if not pending:
            return
        grouped = {}
        for flight_id, sample in pending:
            grouped.setdefault(flight_id, []).append(sample)
        for flight_id, samples in grouped.items():
            for attempt in range(SAMPLE_WRITE_ATTEMPTS):
                try:
                    self.database.insert_samples(flight_id, samples)
                    break
                except Exception as error:
                    if attempt + 1 == SAMPLE_WRITE_ATTEMPTS:
                        self._report_error(
                            f"Không ghi được batch {len(samples)} mẫu Flight "
                            f"{flight_id} sau {SAMPLE_WRITE_ATTEMPTS} lần: {error}"
                        )
                    else:
                        time.sleep(0.05 * (2 ** attempt))
