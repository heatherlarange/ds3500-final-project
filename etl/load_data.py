"""ETL: download races from FastF1, clean them with the MP1 pipeline, save to SQLite.

Run from the project folder (the -m form lets Python find src/ and data_pipeline/):
    python -m etl.load_data --season 2024 --round 1          # one race
    python -m etl.load_data --season 2024 --round 1 2 3      # several races
    python -m etl.load_data --season 2024                    # every finished race that season
Add --verbose for DEBUG logs (every cleaning step, like MP1).
"""

import argparse
import logging
import sys

import fastf1
import pandas as pd

from data_pipeline import clean_table, load_data
from src.database import PROJECT_ROOT
from src.storage import F1Storage
from src.utils import setup_logging
from analysis import degradation
from analysis import strategy

logger = logging.getLogger(__name__)

FASTF1_CACHE_DIR = PROJECT_ROOT / "data" / "fastf1_cache"
CONFIG_PATH = PROJECT_ROOT / "config" / "pipeline.yaml"
FIRST_DETAILED_SEASON = 2018   # first season with laps, tyres, and telemetry in FastF1


# ---------------------------------------------------------------
# Extract: FastF1 -> session objects
# ---------------------------------------------------------------

def enable_fastf1_cache():
    """FastF1 saves every download here, so loading the same race again is fast."""
    FASTF1_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    fastf1.Cache.enable_cache(str(FASTF1_CACHE_DIR))
    fastf1.set_log_level("WARNING")   # FastF1 is very chatty at INFO


def load_session(season, round_number, session_type):
    """Download one session ('R' = race, 'Q' = qualifying)."""
    session = fastf1.get_session(season, round_number, session_type)
    # messages=True loads race control messages, which FastF1 uses for track status
    # and deleted laps. Weather and telemetry are skipped until features 3/4 need them.
    session.load(laps=True, telemetry=False, weather=False, messages=True)
    return session


def finished_rounds(season):
    """Round numbers of every race in a season that has already happened."""
    schedule = fastf1.get_event_schedule(season, include_testing=False)
    past = schedule[schedule["EventDate"] < pd.Timestamp.now()]
    return past["RoundNumber"].astype(int).tolist()


# ---------------------------------------------------------------
# Transform: FastF1 tables -> DataFrames with etl/schema.sql column names
# ---------------------------------------------------------------

def seconds(series):
    """FastF1 timedelta column -> float seconds (missing times become NaN)."""
    return series.dt.total_seconds()


def with_ids(results):
    """Add driver_id / team_id columns using Jolpica ids ('leclerc', 'ferrari').

    FastF1 fills DriverId/TeamId from Jolpica. If Jolpica was unreachable they
    can be blank, so fall back to the 3-letter code / team name instead of crashing.
    """
    df = results.copy()
    driver_id = df["DriverId"].replace("", pd.NA)
    team_id = df["TeamId"].replace("", pd.NA)
    if driver_id.isna().any() or team_id.isna().any():
        logger.warning("Some Jolpica ids are missing; using codes / team names instead")
    df["driver_id"] = driver_id.fillna(df["Abbreviation"].str.lower())
    df["team_id"] = team_id.fillna(df["TeamName"].str.lower().str.replace(" ", "_"))
    return df


def drivers_from_results(res):
    return pd.DataFrame({
        "driver_id": res["driver_id"],
        "code": res["Abbreviation"],
        "first_name": res["FirstName"],
        "last_name": res["LastName"],
        "nationality": res["CountryCode"],   # FastF1 gives a 3-letter country code
    }).drop_duplicates("driver_id")


def teams_from_results(res):
    color = res["TeamColor"].fillna("").astype(str)          # FastF1 gives 'E8002D', no '#'
    return pd.DataFrame({
        "team_id": res["team_id"],
        "team_name": res["TeamName"],
        "team_color": ("#" + color).where(color != "", None),
    }).drop_duplicates("team_id")


def results_from_session(res, event_id):
    return pd.DataFrame({
        "event_id": event_id,
        "driver_id": res["driver_id"],
        "team_id": res["team_id"],
        "car_number": pd.to_numeric(res["DriverNumber"], errors="coerce"),
        "grid_position": res["GridPosition"],                 # 0 = pit lane start
        # ClassifiedPosition is 'R' (retired), 'D' (disqualified), ... when not classified
        "finish_position": pd.to_numeric(res["ClassifiedPosition"], errors="coerce"),
        "status": res["Status"],
        "points": res["Points"],
    })


def qualifying_from_session(res, event_id):
    q1, q2, q3 = seconds(res["Q1"]), seconds(res["Q2"]), seconds(res["Q3"])
    return pd.DataFrame({
        "event_id": event_id,
        "driver_id": res["driver_id"],
        "team_id": res["team_id"],
        "position": res["Position"],
        "q1_s": q1,
        "q2_s": q2,
        "q3_s": q3,
        "best_s": pd.concat([q1, q2, q3], axis=1).min(axis=1),   # fastest of the three
    })


def laps_from_session(raw, code_to_id, event_id):
    """Every lap of the race. Nothing is dropped here: each feature filters later."""
    return pd.DataFrame({
        "event_id": event_id,
        "driver_id": raw["Driver"].map(code_to_id),           # 'LEC' -> 'leclerc'
        "lap_number": raw["LapNumber"],
        "lap_time_s": seconds(raw["LapTime"]),
        "sector1_s": seconds(raw["Sector1Time"]),
        "sector2_s": seconds(raw["Sector2Time"]),
        "sector3_s": seconds(raw["Sector3Time"]),
        "position": raw["Position"],
        "stint": raw["Stint"],
        "compound": raw["Compound"],
        "tyre_life": raw["TyreLife"],
        "fresh_tyre": raw["FreshTyre"].map({True: 1, False: 0}),
        "track_status": raw["TrackStatus"].fillna("").astype(str),
        "is_pit_in_lap": raw["PitInTime"].notna().astype(int),     # SQLite has no bool
        "is_pit_out_lap": raw["PitOutTime"].notna().astype(int),
        "is_accurate": raw["IsAccurate"].map({True: 1, False: 0}),
    })


# ---------------------------------------------------------------
# Load: clean with MP1 + save to SQLite
# ---------------------------------------------------------------

def save_clean(storage, config, event_id, table, df):
    """Clean one table with the MP1 pipeline, replace this race's rows, store the report."""
    cleaned, report = clean_table(df, table, config)
    storage.replace_event_rows(table, event_id, cleaned)
    storage.save_cleaning_report(event_id, table, report)
    return report


def load_race(storage, config, season, round_number):
    """Load one race weekend. Order matters: foreign keys need events, teams,
    and drivers to exist before results, qualifying, and laps."""
    race = load_session(season, round_number, "R")
    event = race.event

    event_id = storage.upsert_event(
        season=season,
        round_number=round_number,
        event_name=event["EventName"],
        circuit_name=event["Location"],
        country=event["Country"],
        event_date=event["EventDate"],
        total_laps=getattr(race, "total_laps", None),
    )
    logger.info("Loading %d round %d: %s (event_id=%d)",
                season, round_number, event["EventName"], event_id)

    res = with_ids(race.results)
    storage.upsert_rows("teams", teams_from_results(res))
    storage.upsert_rows("drivers", drivers_from_results(res))

    save_clean(storage, config, event_id, "results", results_from_session(res, event_id))

    code_to_id = dict(zip(res["Abbreviation"], res["driver_id"]))

    laps = laps_from_session(race.laps, code_to_id, event_id)

    report = save_clean(storage, config, event_id, "laps", laps)
    
    logger.info("Laps: %d -> %d rows", report["rows_before"], report["rows_after"])

    # Qualifying is a separate download. If it fails (e.g. missing data for an
    # old race), keep the race data and just warn.
    try:
        quali = with_ids(load_session(season, round_number, "Q").results)
        storage.upsert_rows("teams", teams_from_results(quali))
        storage.upsert_rows("drivers", drivers_from_results(quali))
        save_clean(storage, config, event_id, "qualifying",
                   qualifying_from_session(quali, event_id))
    except Exception:
        logger.warning("No qualifying data for %d round %d", season, round_number, exc_info=True)

    # Feature 2: Pit-stop strategy
    stints = strategy.build_stints(laps)

    strategy_laps = laps.copy()

    strategy_laps["pit_in_time_s"] = seconds(race.laps["PitInTime"])
    strategy_laps["pit_out_time_s"] = seconds(race.laps["PitOutTime"])

    pit_stops = strategy.detect_pit_stops(strategy_laps)

    stints["event_id"] = event_id
    pit_stops["event_id"] = event_id

    storage.replace_event_rows("stints", event_id, stints)
    storage.replace_event_rows("pit_stops", event_id, pit_stops)

    # One regression per stint, computed from the cleaned laps just saved
    fits = degradation.fit_degradation(storage.get_event_rows("laps", event_id))
    storage.replace_event_rows("degradation_fits", event_id, fits)
    logger.info("Degradation fits: %d stints", len(fits))
    return event_id


# ---------------------------------------------------------------
# Command line (same shape as MP1's pipeline.py)
# ---------------------------------------------------------------

def parse_arguments():
    parser = argparse.ArgumentParser(
        description="Load F1 races from FastF1, clean them, and save them to SQLite."
    )
    parser.add_argument("--season", "-s", type=int, required=True, help="e.g. 2024")
    parser.add_argument("--round", "-r", type=int, nargs="*",
                        help="Round number(s). Leave out to load every finished race.")
    parser.add_argument("--verbose", "-v", action="store_true", help="DEBUG logging")
    args = parser.parse_args()
    if args.season == 2024 and any(round_number not in range(1, 11) for round_number in args.round or []):
        parser.error("The 2024 dataset is restricted to rounds 1–10.")
    return args


def main():
    args = parse_arguments()
    setup_logging(args.verbose)

    if args.season < FIRST_DETAILED_SEASON:
        logger.error("Lap data starts in %d; got %d", FIRST_DETAILED_SEASON, args.season)
        sys.exit(1)

    enable_fastf1_cache()
    config = load_data(CONFIG_PATH)          # MP1's loader reads the YAML
    storage = F1Storage()

    rounds = args.round or finished_rounds(args.season)
    if args.season == 2024:
        rounds = [round_number for round_number in rounds if 1 <= round_number <= 10]
    failed = []
    for round_number in rounds:
        # One bad race shouldn't stop a whole season from loading
        try:
            load_race(storage, config, args.season, round_number)
        except Exception:
            logger.error("Failed to load %d round %d", args.season, round_number, exc_info=True)
            failed.append(round_number)

    logger.info("Done: %d loaded, %d failed %s",
                len(rounds) - len(failed), len(failed), failed or "")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
