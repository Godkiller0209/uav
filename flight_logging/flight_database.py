"""SQLite storage for flight summaries, telemetry samples, and events."""

from datetime import datetime, timezone
from contextlib import contextmanager
from pathlib import Path
import sqlite3


DEFAULT_FLIGHT_DB_PATH = (
    Path(__file__).resolve().parents[1] / "data" / "flight_logs.db"
)
ACTIVE_FLIGHT_STATUSES = frozenset({
    "RUNNING", "PAUSED", "RETURNING", "LANDING",
})
FINAL_FLIGHT_STATUSES = frozenset({
    "COMPLETED", "RTH_COMPLETED", "STOPPED", "FAILED", "INTERRUPTED",
})


def utc_now_iso():
    return (datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"))


class FlightDatabase:
    """Short-lived SQLite connections keep readers independent of the writer."""

    def __init__(self, path=DEFAULT_FLIGHT_DB_PATH):
        self.path = Path(path).expanduser().resolve()

    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(str(self.path), timeout=5.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 5000")
        connection.execute("PRAGMA synchronous = FULL")
        return connection

    @contextmanager
    def _connection(self):
        """Commit or roll back one operation, then always close the handle."""
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def initialize(self):
        with self._connection() as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS flights (
                    flight_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at_utc TEXT NOT NULL,
                    ended_at_utc TEXT,
                    duration_s REAL,
                    total_path_length_m REAL NOT NULL,
                    segment_count INTEGER NOT NULL,
                    status TEXT NOT NULL,
                    end_reason TEXT,
                    tolerance_m REAL NOT NULL DEFAULT 1.5,
                    algorithm TEXT NOT NULL DEFAULT 'trajectory_tracking'
                );

                CREATE TABLE IF NOT EXISTS flight_samples (
                    sample_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    flight_id INTEGER NOT NULL REFERENCES flights(flight_id)
                        ON DELETE CASCADE,
                    timestamp_utc TEXT NOT NULL,
                    elapsed_time_s REAL NOT NULL,
                    position_n_m REAL,
                    position_e_m REAL,
                    position_d_m REAL,
                    desired_vn_m_s REAL,
                    desired_ve_m_s REAL,
                    desired_vd_m_s REAL,
                    actual_vn_m_s REAL,
                    actual_ve_m_s REAL,
                    actual_vd_m_s REAL,
                    desired_speed_m_s REAL,
                    actual_speed_m_s REAL,
                    cross_track_error_m REAL,
                    segment_index INTEGER,
                    trajectory_progress REAL,
                    controller_state TEXT,
                    mission_state TEXT
                );

                CREATE TABLE IF NOT EXISTS flight_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    flight_id INTEGER NOT NULL REFERENCES flights(flight_id)
                        ON DELETE CASCADE,
                    timestamp_utc TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_flight_samples_flight_time
                    ON flight_samples(flight_id, elapsed_time_s);
                CREATE INDEX IF NOT EXISTS idx_flight_events_flight_time
                    ON flight_events(flight_id, event_id);
            """)
            flight_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(flights)")
            }
            if "algorithm" not in flight_columns:
                connection.execute(
                    "ALTER TABLE flights ADD COLUMN algorithm TEXT NOT NULL "
                    "DEFAULT 'trajectory_tracking'"
                )

    def recover_unfinished(self):
        """Mark records left open by a previous process as interrupted."""
        placeholders = ",".join("?" for _ in ACTIVE_FLIGHT_STATUSES)
        with self._connection() as connection:
            connection.execute(
                f"""UPDATE flights
                    SET status = 'INTERRUPTED', ended_at_utc = ?,
                        duration_s = COALESCE(
                            (SELECT MAX(s.elapsed_time_s)
                             FROM flight_samples AS s
                             WHERE s.flight_id = flights.flight_id), 0.0
                        ),
                        end_reason = 'Ứng dụng được mở lại trước khi có xác nhận kết thúc.'
                    WHERE status IN ({placeholders})""",
                (utc_now_iso(), *sorted(ACTIVE_FLIGHT_STATUSES)),
            )

    def create_flight(self, total_path_length_m, segment_count, tolerance_m=1.5,
                      algorithm="trajectory_tracking"):
        with self._connection() as connection:
            cursor = connection.execute(
                """INSERT INTO flights (
                       started_at_utc, total_path_length_m, segment_count,
                       status, tolerance_m, algorithm
                   ) VALUES (?, ?, ?, 'RUNNING', ?, ?)""",
                (utc_now_iso(), float(total_path_length_m), int(segment_count),
                 float(tolerance_m), str(algorithm)),
            )
            flight_id = int(cursor.lastrowid)
            connection.execute(
                "INSERT INTO flight_events (flight_id, timestamp_utc, event_type, details) "
                "VALUES (?, ?, 'FLIGHT_STARTED', ?)",
                (
                    flight_id,
                    utc_now_iso(),
                    "Bắt đầu Mission Waypoints."
                    if algorithm == "waypoints"
                    else "Bắt đầu bám quỹ đạo Polygonal Spiral.",
                ),
            )
            return flight_id

    def insert_samples(self, flight_id, samples):
        if not samples:
            return
        columns = (
            "flight_id", "timestamp_utc", "elapsed_time_s",
            "position_n_m", "position_e_m", "position_d_m",
            "desired_vn_m_s", "desired_ve_m_s", "desired_vd_m_s",
            "actual_vn_m_s", "actual_ve_m_s", "actual_vd_m_s",
            "desired_speed_m_s", "actual_speed_m_s", "cross_track_error_m",
            "segment_index", "trajectory_progress", "controller_state",
            "mission_state",
        )
        sql = (
            f"INSERT INTO flight_samples ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})"
        )
        with self._connection() as connection:
            connection.executemany(sql, [
                (flight_id,) + tuple(sample.get(name) for name in columns[1:])
                for sample in samples
            ])

    def record_event(self, flight_id, event_type, details=""):
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO flight_events "
                "(flight_id, timestamp_utc, event_type, details) VALUES (?, ?, ?, ?)",
                (int(flight_id), utc_now_iso(), str(event_type), str(details)),
            )

    def set_status(self, flight_id, status, reason=""):
        if status not in ACTIVE_FLIGHT_STATUSES:
            raise ValueError(f"Trạng thái đang chạy không hợp lệ: {status}")
        with self._connection() as connection:
            connection.execute(
                "UPDATE flights SET status = ?, end_reason = ? WHERE flight_id = ?",
                (status, reason or None, int(flight_id)),
            )

    def finish_flight(self, flight_id, status, duration_s, reason=""):
        if status not in FINAL_FLIGHT_STATUSES:
            raise ValueError(f"Trạng thái kết thúc không hợp lệ: {status}")
        with self._connection() as connection:
            connection.execute(
                """UPDATE flights SET status = ?, ended_at_utc = ?,
                       duration_s = ?, end_reason = ?
                   WHERE flight_id = ?""",
                (status, utc_now_iso(), max(0.0, float(duration_s)),
                 reason or None, int(flight_id)),
            )
            connection.execute(
                "INSERT INTO flight_events "
                "(flight_id, timestamp_utc, event_type, details) VALUES (?, ?, ?, ?)",
                (int(flight_id), utc_now_iso(), status, str(reason or "")),
            )

    def list_flights(self):
        with self._connection() as connection:
            rows = connection.execute("""
                SELECT f.*,
                    (SELECT MAX(s.elapsed_time_s) FROM flight_samples AS s
                     WHERE s.flight_id = f.flight_id) AS latest_elapsed_s
                FROM flights AS f
                ORDER BY f.flight_id DESC
            """).fetchall()
        return [dict(row) for row in rows]

    def get_samples(self, flight_id, after_sample_id=0):
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM flight_samples "
                "WHERE flight_id = ? AND sample_id > ? ORDER BY sample_id",
                (int(flight_id), int(after_sample_id)),
            ).fetchall()
        return [dict(row) for row in rows]

    def get_events(self, flight_id):
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT * FROM flight_events WHERE flight_id = ? ORDER BY event_id",
                (int(flight_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_flight(self, flight_id):
        with self._connection() as connection:
            row = connection.execute(
                "SELECT status FROM flights WHERE flight_id = ?", (int(flight_id),)
            ).fetchone()
            if row is None:
                return False
            if row["status"] in ACTIVE_FLIGHT_STATUSES:
                raise ValueError("Không thể xóa chuyến bay đang chạy hoặc đang RTH.")
            connection.execute(
                "DELETE FROM flights WHERE flight_id = ?", (int(flight_id),)
            )
            return True
