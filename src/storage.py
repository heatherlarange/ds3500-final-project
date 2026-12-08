import logging
from contextlib import contextmanager

import pandas as pd

from .database import DEFAULT_DB_PATH, get_connection, initialize_database

logger = logging.getLogger(__name__)


TABLES = {
    "drivers": (["driver_id", "code", "first_name", "last_name", "nationality"],
                ["driver_id"]),
    "teams": (["team_id", "team_name", "team_color"],
              ["team_id"]),
    "results": (["event_id", "driver_id", "team_id", "car_number", "grid_position",
                 "finish_position", "status", "points"],
                ["event_id", "driver_id"]),
    "qualifying": (["event_id", "driver_id", "team_id", "position",
                    "q1_s", "q2_s", "q3_s", "best_s"],
                   ["event_id", "driver_id"]),
    "laps": (["event_id", "driver_id", "lap_number", "lap_time_s", "sector1_s", "sector2_s",
              "sector3_s", "position", "stint", "compound", "tyre_life", "fresh_tyre",
              "track_status", "is_pit_in_lap", "is_pit_out_lap", "is_accurate"],
             ["event_id", "driver_id", "lap_number"]),
    "stints": (["event_id", "driver_id", "stint_number", "compound", "start_lap",
                "end_lap", "lap_count", "avg_lap_time_s"],
               ["event_id", "driver_id", "stint_number"]),
    "pit_stops": (["event_id", "driver_id", "stop_number", "lap", "duration_s",
                   "compound_before", "compound_after"],
                  ["event_id", "driver_id", "stop_number"]),
    "weather": (["event_id", "session_time_s", "air_temp_c", "track_temp_c",
                 "humidity_pct", "rainfall", "wind_speed_ms"],
                ["event_id", "session_time_s"]),
    "telemetry": (["event_id", "driver_id", "session_type", "sample_idx", "distance_m",
                   "x", "y", "speed_kph", "throttle_pct", "brake", "gear", "rpm"],
                  ["event_id", "driver_id", "session_type", "sample_idx"]),
    "degradation_fits": (["event_id", "driver_id", "stint_number", "compound",
                          "deg_rate_s_per_lap", "intercept_s", "r_squared", "n_laps",
                          "fuel_corrected", "fuel_effect_s_per_lap"],
                         ["event_id", "driver_id", "stint_number"]),
    "cleaning_reports": (["event_id", "table_name", "rows_before", "rows_after",
                          "rows_removed", "columns_before", "columns_after",
                          "columns_removed"],
                         ["event_id", "table_name"]),
}


RACE_PACE_LAP_COLUMNS = """
    l.driver_id AS driver, l.lap_number, l.lap_time_s,
    l.is_pit_in_lap AS pit_in, l.is_pit_out_lap AS pit_out, l.track_status
"""

DEGRADATION_LAP_COLUMNS = """
    l.driver_id, l.lap_number, l.lap_time_s, l.stint, l.compound, l.tyre_life,
    l.track_status, l.is_pit_in_lap, l.is_pit_out_lap, l.is_accurate
"""

DEGRADATION_FIT_COLUMNS = """
    f.driver_id, COALESCE(NULLIF(d.code, ''), f.driver_id) AS driver_code,
    r.team_id, t.team_name, t.team_color,
    f.stint_number, f.compound, f.deg_rate_s_per_lap, f.intercept_s,
    f.r_squared, f.n_laps, f.fuel_corrected, f.fuel_effect_s_per_lap
"""


def placeholders(n):
    return ", ".join("?" * n)


class F1Storage:
    def __init__(self, db_path=DEFAULT_DB_PATH):
        self.db_path = db_path
        initialize_database(self.db_path)

    @contextmanager
    def connect(self):
        """Open a connection; commit if the block succeeds, roll back if it fails."""
        connection = get_connection(self.db_path)
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            logger.error("Database operation failed, rolled back", exc_info=True)
            raise
        finally:
            connection.close()

    def query_df(self, sql, params=()):
        """Run a SELECT and return the result as a DataFrame."""
        with self.connect() as connection:
            return pd.read_sql_query(sql, connection, params=list(params))

    @staticmethod
    def table_spec(table):
        if table not in TABLES:
            raise ValueError(f"Unknown table: {table}")
        return TABLES[table]

    @staticmethod
    def to_rows(df, columns):
        """DataFrame -> list of rows for executemany. Missing columns and NaN become NULL."""
        subset = df.reindex(columns=columns)  
        clean = subset.astype(object).where(subset.notna(), None)
        return clean.values.tolist()


    def upsert_event(self, season, round_number, event_name, circuit_name=None,
                     country=None, event_date=None, total_laps=None):
        """Insert or update one race weekend and return its event_id."""
        if event_date is not None and not pd.isna(event_date):
            event_date = pd.Timestamp(event_date).date().isoformat()
        else:
            event_date = None
        total_laps = int(total_laps) if total_laps is not None and not pd.isna(total_laps) else None

        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO events (season, round, event_name, circuit_name, country,
                                    event_date, total_laps)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (season, round) DO UPDATE SET
                    event_name   = excluded.event_name,
                    circuit_name = excluded.circuit_name,
                    country      = excluded.country,
                    event_date   = excluded.event_date,
                    total_laps   = excluded.total_laps
                """,
                (int(season), int(round_number), event_name, circuit_name, country,
                 event_date, total_laps),
            )
            event_id = connection.execute(
                "SELECT event_id FROM events WHERE season = ? AND round = ?",
                (int(season), int(round_number)),
            ).fetchone()[0]

        logger.debug("Upserted event: %s %s round %s -> event_id=%d",
                     season, event_name, round_number, event_id)
        return event_id

    def upsert_rows(self, table, df):
        """Insert rows; if a primary key already exists, update that row instead.
        Use for tables shared across races: drivers, teams, cleaning_reports."""
        columns, keys = self.table_spec(table)
        updates = ", ".join(f"{c} = excluded.{c}" for c in columns if c not in keys)
        sql = (f"INSERT INTO {table} ({', '.join(columns)}) "
               f"VALUES ({placeholders(len(columns))}) "
               f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET {updates}")
        rows = self.to_rows(df, columns)
        with self.connect() as connection:
            connection.executemany(sql, rows)
        logger.debug("Upserted %s: rows=%d", table, len(rows))
        return len(rows)

    def replace_event_rows(self, table, event_id, df):
        """Replace everything one race has in a table, in one transaction
        (same idea as MovieStorage.save). Re-running the ETL for a race is safe."""
        columns, _ = self.table_spec(table)
        if "event_id" not in columns:
            raise ValueError(f"{table} has no event_id; use upsert_rows instead")

        rows = self.to_rows(df.assign(event_id=event_id), columns)
        sql = (f"INSERT INTO {table} ({', '.join(columns)}) "
               f"VALUES ({placeholders(len(columns))})")
        with self.connect() as connection:
            connection.execute(f"DELETE FROM {table} WHERE event_id = ?", (event_id,))
            connection.executemany(sql, rows)
        logger.debug("Replaced %s for event_id=%d: rows=%d", table, event_id, len(rows))
        return len(rows)

    def save_cleaning_report(self, event_id, table_name, report):
        """Store the dict returned by create_cleaning_report / clean_table."""
        row = pd.DataFrame([{"event_id": event_id, "table_name": table_name, **report}])
        self.upsert_rows("cleaning_reports", row)


    def count_rows(self, table):
        if table != "events":
            self.table_spec(table)   
        with self.connect() as connection:
            return connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def get_seasons(self):
        df = self.query_df("SELECT DISTINCT season FROM events ORDER BY season DESC")
        return df["season"].tolist()

    def get_events(self, season):
        return self.query_df(
            """
            SELECT event_id, season, round, event_name, circuit_name, country, event_date
            FROM events WHERE season = ? ORDER BY round
            """,
            (season,),
        )

    def get_drivers(self, event_id):
        """Drivers in one race with their team that weekend, in finishing order."""
        return self.query_df(
            """
            SELECT d.driver_id, d.code, d.first_name || ' ' || d.last_name AS name,
                   r.team_id, t.team_name, t.team_color
            FROM results r
            JOIN drivers d ON d.driver_id = r.driver_id
            JOIN teams   t ON t.team_id   = r.team_id
            WHERE r.event_id = ?
            ORDER BY r.finish_position IS NULL, r.finish_position, d.code
            """,
            (event_id,),
        )

    def get_cleaning_reports(self, event_id):
        return self.query_df(
            "SELECT * FROM cleaning_reports WHERE event_id = ? ORDER BY table_name",
            (event_id,),
        )

    def get_event_rows(self, table, event_id):
        """Every row one race has in a table, with the schema's column names."""
        columns, _ = self.table_spec(table)
        if "event_id" not in columns:
            raise ValueError(f"{table} has no event_id")
        return self.query_df(
            f"SELECT {', '.join(columns)} FROM {table} WHERE event_id = ?", (event_id,)
        )


    def get_laps(self, event_id, drivers):
        if not drivers:
            raise ValueError("Select at least one driver")
        return self.query_df(
            f"""
            SELECT {RACE_PACE_LAP_COLUMNS}
            FROM laps l
            WHERE l.event_id = ? AND l.driver_id IN ({placeholders(len(drivers))})
            ORDER BY l.driver_id, l.lap_number
            """,
            (event_id, *drivers),
        )

    def get_season_laps(self, season, drivers):
        if not drivers:
            raise ValueError("Select at least one driver")
        return self.query_df(
            f"""
            SELECT e.round, e.event_name, {RACE_PACE_LAP_COLUMNS}
            FROM laps l
            JOIN events e ON e.event_id = l.event_id
            WHERE e.season = ? AND l.driver_id IN ({placeholders(len(drivers))})
            ORDER BY e.round, l.driver_id, l.lap_number
            """,
            (season, *drivers),
        )


    def get_ferrari_telemetry(self, event_id, session_type):
        """Return ordered samples for drivers who represented Ferrari in this session."""
        session_tables = {"Q": "qualifying", "R": "results"}
        if session_type not in session_tables:
            raise ValueError("Session type must be Q or R.")
        entries = session_tables[session_type]
        lap_time = "e.best_s" if session_type == "Q" else "NULL"

        # Use the team recorded for this weekend, since drivers can switch teams.
        return self.query_df(
            f"""
            SELECT t.driver_id, COALESCE(NULLIF(d.code, ''), t.driver_id) AS driver_code,
                   t.sample_idx, t.distance_m, t.x, t.y, t.speed_kph, t.brake,
                   {lap_time} AS qualifying_best_s
            FROM telemetry t
            JOIN drivers d ON d.driver_id = t.driver_id
            JOIN {entries} e ON e.event_id = t.event_id AND e.driver_id = t.driver_id
            WHERE t.event_id = ? AND t.session_type = ? AND e.team_id = ?
            ORDER BY t.driver_id, t.sample_idx
            """,
            (event_id, session_type, "ferrari"),
        )

    
    def save_ferrari_qualifying_telemetry(self, event_id, samples, lap_times):
        columns, _ = self.table_spec("telemetry")
        rows = self.to_rows(samples.assign(event_id=event_id, session_type="Q"), columns)
        with self.connect() as connection:
            connection.executemany(
                """
                INSERT INTO qualifying (event_id, driver_id, team_id, best_s)
                VALUES (?, ?, 'ferrari', ?)
                ON CONFLICT (event_id, driver_id) DO UPDATE SET
                    best_s = COALESCE(qualifying.best_s, excluded.best_s)
                """,
                [(event_id, driver_id, seconds) for driver_id, seconds in lap_times.items()],
            )
            connection.executemany(
                "DELETE FROM telemetry WHERE event_id = ? AND session_type = 'Q' AND driver_id = ?",
                [(event_id, driver_id) for driver_id in lap_times],
            )
            connection.executemany(
                f"INSERT INTO telemetry ({', '.join(columns)}) VALUES ({placeholders(len(columns))})",
                rows,
            )
        return len(rows)

    def save_ferrari_race_telemetry(self, event_id, samples):
        """Replace both drivers' race traces together."""
        columns, _ = self.table_spec("telemetry")
        rows = self.to_rows(samples.assign(event_id=event_id, session_type="R"), columns)
        with self.connect() as connection:
            connection.execute("DELETE FROM telemetry WHERE event_id = ? AND session_type = 'R'", (event_id,))
            connection.executemany(
                f"INSERT INTO telemetry ({', '.join(columns)}) VALUES ({placeholders(len(columns))})",
                rows,
            )

    def get_ferrari_telemetry_sessions(self):
        """List event and session choices with at least two stored Ferrari traces."""
        return self.query_df(
            """
            WITH ferrari_entries AS (
                SELECT event_id, driver_id, 'Q' AS session_type FROM qualifying
                WHERE team_id = 'ferrari'
                UNION ALL
                SELECT event_id, driver_id, 'R' FROM results WHERE team_id = 'ferrari'
            )
            SELECT e.event_id, e.season, e.event_name, e.circuit_name, t.session_type
            FROM telemetry t
            JOIN events e ON e.event_id = t.event_id
            JOIN ferrari_entries f ON f.event_id = t.event_id
                AND f.driver_id = t.driver_id AND f.session_type = t.session_type
            GROUP BY e.event_id, t.session_type
            HAVING COUNT(DISTINCT t.driver_id) >= 2
            ORDER BY e.season DESC, e.round, t.session_type
            """
        )


    def get_degradation_laps(self, event_id, driver_id):
        """One driver's laps with the tyre columns the degradation model needs."""
        return self.query_df(
            f"""
            SELECT {DEGRADATION_LAP_COLUMNS}
            FROM laps l
            WHERE l.event_id = ? AND l.driver_id = ?
            ORDER BY l.lap_number
            """,
            (event_id, driver_id),
        )

    def get_degradation_fits(self, event_id):
        """Every stint fit for one race, with the driver's team that weekend."""
        return self.query_df(
            f"""
            SELECT {DEGRADATION_FIT_COLUMNS}
            FROM degradation_fits f
            JOIN drivers d ON d.driver_id = f.driver_id
            LEFT JOIN results r ON r.event_id = f.event_id AND r.driver_id = f.driver_id
            LEFT JOIN teams   t ON t.team_id  = r.team_id
            WHERE f.event_id = ?
            ORDER BY r.team_id, f.driver_id, f.stint_number
            """,
            (event_id,),
        )

    def get_season_degradation_fits(self, season):
        """Every stint fit for every loaded race in a season."""
        return self.query_df(
            f"""
            SELECT e.round, e.event_name, e.circuit_name, {DEGRADATION_FIT_COLUMNS}
            FROM degradation_fits f
            JOIN events  e ON e.event_id  = f.event_id
            JOIN drivers d ON d.driver_id = f.driver_id
            LEFT JOIN results r ON r.event_id = f.event_id AND r.driver_id = f.driver_id
            LEFT JOIN teams   t ON t.team_id  = r.team_id
            WHERE e.season = ?
            ORDER BY e.round, f.driver_id, f.stint_number
            """,
            (season,),
        )
