"""Fleet archives in the same SQLite database as individual flight logs."""

import json

from .flight_database import utc_now_iso


class FleetDatabase:
    def __init__(self, database):
        self.database = database

    def initialize(self):
        with self.database._connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS fleet_runs (
                    run_id TEXT PRIMARY KEY,
                    experiment_id TEXT NOT NULL,
                    mission_id TEXT NOT NULL,
                    method TEXT NOT NULL,
                    scenario_id TEXT NOT NULL,
                    fleet_size INTEGER NOT NULL,
                    started_at_utc TEXT NOT NULL,
                    ended_at_utc TEXT,
                    duration_s REAL,
                    status TEXT NOT NULL,
                    metadata_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS fleet_records (
                    record_id INTEGER PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES fleet_runs(run_id) ON DELETE CASCADE,
                    elapsed_s REAL NOT NULL,
                    timestamp_utc TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    vehicle_id TEXT,
                    task_id TEXT,
                    plan_version TEXT,
                    execution_id TEXT,
                    payload_json TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_fleet_records_run
                    ON fleet_records(run_id, record_id);
            """)
            db.execute("""
                UPDATE fleet_runs SET status = 'INTERRUPTED', ended_at_utc = ?,
                    duration_s = (SELECT MAX(elapsed_s) FROM fleet_records
                                  WHERE fleet_records.run_id = fleet_runs.run_id)
                WHERE status = 'RUNNING'
            """, (utc_now_iso(),))

    def write(self, records):
        with self.database._connection() as db:
            for run_id, elapsed, stamp, kind, vehicle, task, version, execution, payload in records:
                if kind == "run":
                    db.execute("""
                        INSERT INTO fleet_runs VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, 'RUNNING', ?)
                    """, (run_id, payload["experiment_id"], payload["mission_id"], payload["method"],
                          payload["scenario_id"], payload["fleet_size"], stamp,
                          json.dumps(payload, ensure_ascii=False, allow_nan=False)))
                db.execute("""
                    INSERT INTO fleet_records (run_id, elapsed_s, timestamp_utc, kind, vehicle_id,
                                               task_id, plan_version, execution_id, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (run_id, elapsed, stamp, kind, vehicle, task, version, execution,
                      json.dumps(payload, ensure_ascii=False, allow_nan=False)))
                if kind == "finish":
                    db.execute("""
                        UPDATE fleet_runs SET status = ?, ended_at_utc = ?, duration_s = ?
                        WHERE run_id = ?
                    """, (payload["status"], stamp, elapsed, run_id))
                elif kind == "recovery" and payload["stage"] == "HOLDING":
                    db.execute("UPDATE fleet_runs SET scenario_id = 'recovery' WHERE run_id = ?", (run_id,))

    def list_runs(self):
        with self.database._connection() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM fleet_runs ORDER BY rowid DESC"
            )]

    def read_run(self, run_id):
        with self.database._connection() as db:
            db.execute("BEGIN")
            summary = db.execute("SELECT * FROM fleet_runs WHERE run_id = ?", (run_id,)).fetchone()
            if summary is None:
                raise ValueError("Không tìm thấy lượt bay đội.")
            records = [dict(row) for row in db.execute("""
                SELECT * FROM fleet_records WHERE run_id = ? ORDER BY elapsed_s, record_id
            """, (run_id,))]
        return {
            "summary": dict(summary),
            "metadata": json.loads(summary["metadata_json"]),
            "records": [dict(row, data=json.loads(row["payload_json"])) for row in records],
        }
