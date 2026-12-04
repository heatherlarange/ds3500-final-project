-- =============================================================
-- F1 Race Analysis - SQLite schema
-- Location in repo: etl/schema.sql
-- Load with: sqlite3 data/f1.db < etl/schema.sql
--
-- Conventions:
--   * All times are stored as REAL seconds (e.g. 92.345), not strings.
--   * driver_id / team_id use Jolpica (Ergast) ids, e.g. 'leclerc', 'ferrari'.
--     These are stable across seasons, unlike 3-letter codes or team names.
--   * Scope: race sessions only (plus qualifying telemetry), 2018 onward
--     for lap/tire/telemetry data.
-- =============================================================

PRAGMA foreign_keys = ON;

-- -------------------------------------------------------------
-- Reference tables
-- -------------------------------------------------------------

CREATE TABLE IF NOT EXISTS events (
    event_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    season          INTEGER NOT NULL,
    round           INTEGER NOT NULL,
    event_name      TEXT    NOT NULL,          -- e.g. 'Bahrain Grand Prix'
    circuit_name    TEXT,                      -- e.g. 'Bahrain International Circuit'
    country         TEXT,
    event_date      TEXT,                      -- ISO date 'YYYY-MM-DD'
    total_laps      INTEGER,                   -- scheduled race distance, used for fuel correction
    UNIQUE (season, round)
);

CREATE TABLE IF NOT EXISTS drivers (
    driver_id       TEXT PRIMARY KEY,          -- Jolpica id, e.g. 'leclerc'
    code            TEXT,                      -- 3-letter code, e.g. 'LEC'
    first_name      TEXT,
    last_name       TEXT,
    nationality     TEXT
);

CREATE TABLE IF NOT EXISTS teams (
    team_id         TEXT PRIMARY KEY,          -- Jolpica id, e.g. 'ferrari'
    team_name       TEXT NOT NULL,             -- latest display name
    team_color      TEXT                       -- hex color for charts, e.g. '#E8002D'
);

-- -------------------------------------------------------------
-- Race results (Features 1 & 2: grid vs finish, ten-year trends)
-- -------------------------------------------------------------

CREATE TABLE IF NOT EXISTS results (
    event_id        INTEGER NOT NULL REFERENCES events(event_id),
    driver_id       TEXT    NOT NULL REFERENCES drivers(driver_id),
    team_id         TEXT    NOT NULL REFERENCES teams(team_id),  -- team for THIS race
    car_number      INTEGER,
    grid_position   INTEGER,                   -- 0 or NULL = pit lane start
    finish_position INTEGER,                   -- NULL if not classified
    status          TEXT,                      -- 'Finished', '+1 Lap', 'Engine', ...
    points          REAL,
    PRIMARY KEY (event_id, driver_id)
);

CREATE TABLE IF NOT EXISTS qualifying (
    event_id    INTEGER NOT NULL REFERENCES events(event_id),
    driver_id   TEXT    NOT NULL REFERENCES drivers(driver_id),
    team_id     TEXT    NOT NULL REFERENCES teams(team_id),
    position    INTEGER,
    q1_s        REAL,
    q2_s        REAL,
    q3_s        REAL,
    best_s      REAL,      -- fastest of q1/q2/q3, used for the gap to the leading team
    PRIMARY KEY (event_id, driver_id)
);

-- -------------------------------------------------------------
-- Lap-by-lap data (Features 1, 2, 3)
-- -------------------------------------------------------------

CREATE TABLE IF NOT EXISTS laps (
    event_id        INTEGER NOT NULL REFERENCES events(event_id),
    driver_id       TEXT    NOT NULL REFERENCES drivers(driver_id),
    lap_number      INTEGER NOT NULL,
    lap_time_s      REAL,                      -- NULL if no valid time recorded
    sector1_s       REAL,
    sector2_s       REAL,
    sector3_s       REAL,
    position        INTEGER,                   -- race position at end of lap
    stint           INTEGER,
    compound        TEXT,                      -- SOFT/MEDIUM/HARD/INTERMEDIATE/WET
                                               -- (2018 also uses HYPERSOFT, ULTRASOFT, etc.)
    tyre_life       INTEGER,                   -- laps driven on this set
    fresh_tyre      INTEGER,                   -- 1 = new set, 0 = used
    track_status    TEXT,                      -- FastF1 code: '1' green, '4' SC, '6'/'7' VSC
    is_pit_in_lap   INTEGER NOT NULL DEFAULT 0,
    is_pit_out_lap  INTEGER NOT NULL DEFAULT 0,
    is_accurate     INTEGER,                   -- FastF1 IsAccurate flag
    PRIMARY KEY (event_id, driver_id, lap_number)
);

-- -------------------------------------------------------------
-- Stints (Feature 2: strategy timeline). Computed in the ETL from laps.
-- -------------------------------------------------------------

CREATE TABLE IF NOT EXISTS stints (
    event_id        INTEGER NOT NULL REFERENCES events(event_id),
    driver_id       TEXT    NOT NULL REFERENCES drivers(driver_id),
    stint_number    INTEGER NOT NULL,
    compound        TEXT,
    start_lap       INTEGER NOT NULL,
    end_lap         INTEGER NOT NULL,
    lap_count       INTEGER NOT NULL,
    avg_lap_time_s  REAL,                      -- clean laps only (no pit/SC laps)
    PRIMARY KEY (event_id, driver_id, stint_number)
);

-- -------------------------------------------------------------
-- Pit stops (Feature 2)
-- -------------------------------------------------------------

CREATE TABLE IF NOT EXISTS pit_stops (
    event_id        INTEGER NOT NULL REFERENCES events(event_id),
    driver_id       TEXT    NOT NULL REFERENCES drivers(driver_id),
    stop_number     INTEGER NOT NULL,
    lap             INTEGER NOT NULL,
    duration_s      REAL,                      -- pit lane time from Jolpica
    compound_before TEXT,
    compound_after  TEXT,
    PRIMARY KEY (event_id, driver_id, stop_number)
);

-- -------------------------------------------------------------
-- Weather (Feature 3: extra model features like track temp)
-- -------------------------------------------------------------

CREATE TABLE IF NOT EXISTS weather (
    event_id        INTEGER NOT NULL REFERENCES events(event_id),
    session_time_s  REAL    NOT NULL,          -- seconds since session start
    air_temp_c      REAL,
    track_temp_c    REAL,
    humidity_pct    REAL,
    rainfall        INTEGER,                   -- 1 = raining
    wind_speed_ms   REAL,
    PRIMARY KEY (event_id, session_time_s)
);

-- -------------------------------------------------------------
-- Telemetry (Feature 4). Fastest lap per driver only, downsampled
-- (e.g. every ~10 m) to keep the database small.
-- -------------------------------------------------------------

CREATE TABLE IF NOT EXISTS telemetry (
    event_id        INTEGER NOT NULL REFERENCES events(event_id),
    driver_id       TEXT    NOT NULL REFERENCES drivers(driver_id),
    session_type    TEXT    NOT NULL CHECK (session_type IN ('Q', 'R')),
    sample_idx      INTEGER NOT NULL,          -- order along the lap
    distance_m      REAL,
    x               REAL,                      -- track map coordinates
    y               REAL,
    speed_kph       REAL,
    throttle_pct    REAL,
    brake           INTEGER,                   -- 1 = braking
    gear            INTEGER,
    rpm             REAL,
    PRIMARY KEY (event_id, driver_id, session_type, sample_idx)
);

-- -------------------------------------------------------------
-- Model output (Feature 3). One regression fit per stint.
-- -------------------------------------------------------------

CREATE TABLE IF NOT EXISTS degradation_fits (
    event_id        INTEGER NOT NULL REFERENCES events(event_id),
    driver_id       TEXT    NOT NULL REFERENCES drivers(driver_id),
    stint_number    INTEGER NOT NULL,
    compound        TEXT,
    deg_rate_s_per_lap REAL,                   -- regression slope
    intercept_s     REAL,
    r_squared       REAL,
    n_laps          INTEGER,                   -- laps used in the fit
    fuel_corrected  INTEGER NOT NULL DEFAULT 1,
    fuel_effect_s_per_lap REAL,                -- assumed value, e.g. 0.035
    PRIMARY KEY (event_id, driver_id, stint_number)
);

CREATE TABLE IF NOT EXISTS cleaning_reports (
    event_id        INTEGER NOT NULL REFERENCES events(event_id),
    table_name      TEXT    NOT NULL,          -- 'laps', 'results', ...
    rows_before     INTEGER,
    rows_after      INTEGER,
    rows_removed    INTEGER,
    columns_before  INTEGER,
    columns_after   INTEGER,
    columns_removed INTEGER,
    created_at      TEXT DEFAULT (datetime('now')),
    PRIMARY KEY (event_id, table_name)
);

-- -------------------------------------------------------------
-- Indexes for common Streamlit filters
-- -------------------------------------------------------------

CREATE INDEX IF NOT EXISTS idx_events_season     ON events (season);
CREATE INDEX IF NOT EXISTS idx_results_team      ON results (team_id, event_id);
CREATE INDEX IF NOT EXISTS idx_laps_driver       ON laps (driver_id, event_id);
CREATE INDEX IF NOT EXISTS idx_laps_compound     ON laps (event_id, compound);
CREATE INDEX IF NOT EXISTS idx_degfits_compound  ON degradation_fits (compound);