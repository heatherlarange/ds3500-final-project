import requests
import pandas as pd
import argparse
from math import isfinite
from pathlib import Path

from analysis.telemetry import prepare_driver_traces
from analysis import degradation
from src.storage import F1Storage

from data_pipeline import load_data
from src.database import PROJECT_ROOT

import time
from etl.load_data import save_clean
JOLPICA_URL = "https://api.jolpi.ca/ergast/f1"
BASE_URL = "https://api.openf1.org/v1"

CONFIG_PATH = PROJECT_ROOT / "config" / "pipeline.yaml"


def fetch_data(endpoint, **params):
    """Retrieve data from an OpenF1 endpoint."""

    for attempt in range(5):

        time.sleep(2)

        response = requests.get(
            f"{BASE_URL}/{endpoint}",
            params=params,
            timeout=30
        )

        if response.status_code == 429:
            print("Rate limit reached. Waiting 60 seconds...")
            time.sleep(60)
            continue

        response.raise_for_status()

        return pd.DataFrame(response.json())

    raise RuntimeError("OpenF1 rate limit exceeded")

def fetch_jolpica_race(season, round_number):
    """Retrieve race information and official results."""

    response = requests.get(
        f"{JOLPICA_URL}/{season}/{round_number}/results/",
        params={"limit": 100},
        timeout=30
    )

    response.raise_for_status()

    races = response.json()["MRData"]["RaceTable"]["Races"]

    if not races:
        raise ValueError("Race not found")

    return races[0]

def load_race_data(session_key):
    """Retrieve the datasets needed for race analysis."""

    drivers = fetch_data("drivers", session_key=session_key)
    laps = fetch_data("laps", session_key=session_key)
    stints = fetch_data("stints", session_key=session_key)
    pit_stops = fetch_data("pit", session_key=session_key)
   

    return {
        "drivers": drivers,
        "laps": laps,
        "stints": stints,
        "pit_stops": pit_stops,
    }

def transform_drivers(drivers, driver_map):
    """Convert OpenF1 drivers into the database format."""

    result = pd.DataFrame()

    result["driver_id"] = drivers["driver_number"].map(driver_map)  
    result["code"] = drivers["name_acronym"]
    result["first_name"] = drivers["first_name"]
    result["last_name"] = drivers["last_name"]
    result["nationality"] = None

    return result

def transform_teams(drivers, team_map):
    """Convert OpenF1 teams into the database format."""

    result = pd.DataFrame()

    result["team_id"] = drivers["driver_number"].map(team_map)

    result["team_name"] = drivers["team_name"]
    result["team_color"] = "#" + drivers["team_colour"]

    return result.drop_duplicates(subset=["team_id"])

def build_driver_map(race):
    """Map car numbers to official driver IDs."""

    driver_map = {}

    for result in race["Results"]:
        number = int(result["number"])
        driver_map[number] = result["Driver"]["driverId"]

    return driver_map
    
def build_team_map(race):
    """Map car numbers to official team IDs."""

    team_map = {}

    for result in race["Results"]:
        number = int(result["number"])
        team_map[number] = result["Constructor"]["constructorId"]

    return team_map
    
def transform_results(race):
    """Convert race results into the database format."""

    rows = []

    for result in race["Results"]:

        rows.append({
            "driver_id": result["Driver"]["driverId"],
            "team_id": result["Constructor"]["constructorId"],
            "car_number": int(result["number"]),
            "grid_position": int(result["grid"]),
            "finish_position": (
                int(result["position"])
                if result["positionText"].isdigit()
                else None
            ),
            "status": result["status"],
            "points": float(result["points"])
        })

    return pd.DataFrame(rows)

def transform_laps(laps, driver_map):
    """Convert OpenF1 lap data into the database format."""

    result = pd.DataFrame()

    result["driver_id"] = laps["driver_number"].map(driver_map)
    result["lap_number"] = laps["lap_number"]
    result["lap_time_s"] = laps["lap_duration"]

    result["sector1_s"] = laps["duration_sector_1"]
    result["sector2_s"] = laps["duration_sector_2"]
    result["sector3_s"] = laps["duration_sector_3"]

    result["position"] = None
    result["stint"] = None
    result["compound"] = None
    result["tyre_life"] = None
    result["fresh_tyre"] = None
    result["track_status"] = None

    result["is_pit_in_lap"] = None
    result["is_pit_out_lap"] = laps["is_pit_out_lap"].astype(int)
    result["is_accurate"] = None

    return result

def transform_stints(stints, driver_map):
    """Convert OpenF1 tire stints into the database format."""

    result = pd.DataFrame()

    result["driver_id"] = stints["driver_number"].map(driver_map)
    result["stint_number"] = stints["stint_number"]
    result["compound"] = stints["compound"]
    result["start_lap"] = stints["lap_start"]
    result["end_lap"] = stints["lap_end"]

    result["lap_count"] = (
        result["end_lap"] - result["start_lap"] + 1
    )

    result["avg_lap_time_s"] = None

    return result

def transform_pit_stops(pit_stops, driver_map):
    """Convert OpenF1 pit stops into the database format."""

    pit_stops = pit_stops.sort_values(
        ["driver_number", "lap_number", "date"]
    )

    result = pd.DataFrame()

    result["driver_id"] = pit_stops["driver_number"].map(driver_map)

    result["stop_number"] = (
        pit_stops.groupby("driver_number").cumcount() + 1
    )

    result["lap"] = pit_stops["lap_number"]
    result["duration_s"] = pit_stops["lane_duration"]
    result["compound_before"] = None
    result["compound_after"] = None

    return result

def enrich_laps(laps, stints, pit_stops, driver_map):
    """Add tire and pit-stop information to lap records."""

    laps = laps.copy()

    for _, stint in stints.iterrows():

        driver_id = driver_map[stint["driver_number"]]

        mask = (
            (laps["driver_id"] == driver_id)
            & (laps["lap_number"] >= stint["lap_start"])
            & (laps["lap_number"] <= stint["lap_end"])
        )

        laps.loc[mask, "stint"] = stint["stint_number"]
        laps.loc[mask, "compound"] = stint["compound"]

        laps.loc[mask, "tyre_life"] = (
            stint["tyre_age_at_start"]
            + laps.loc[mask, "lap_number"]
            - stint["lap_start"]
            + 1
        )

        laps.loc[mask, "fresh_tyre"] = int(
            stint["tyre_age_at_start"] == 0
        )

    laps["is_pit_in_lap"] = 0

    for _, pit in pit_stops.iterrows():

        mask = (
            (laps["driver_id"] == pit["driver_id"])
            & (laps["lap_number"] == pit["lap"])
        )

        laps.loc[mask, "is_pit_in_lap"] = 1

    return laps

def enrich_pit_stops(pit_stops, laps):
    """Add tire compounds before and after each pit stop."""

    pit_stops = pit_stops.copy()

    for index, pit in pit_stops.iterrows():

        driver_laps = laps[
            laps["driver_id"] == pit["driver_id"]
        ]

        before = driver_laps[
            driver_laps["lap_number"] == pit["lap"]
        ]

        after = driver_laps[
            driver_laps["lap_number"] == pit["lap"] + 1
        ]

        if not before.empty:
            pit_stops.loc[index, "compound_before"] = (
                before["compound"].iloc[0]
            )

        if not after.empty:
            pit_stops.loc[index, "compound_after"] = (
                after["compound"].iloc[0]
            )

    return pit_stops
def enrich_stints(stints, laps):
    """Calculate average lap times for each tire stint."""

    stints = stints.copy()

    clean = laps.dropna(subset=["lap_time_s"])

    clean = clean[
        (clean["lap_number"] > 1)
        & (clean["is_pit_in_lap"] == 0)
        & (clean["is_pit_out_lap"] == 0)
    ]

    for index, stint in stints.iterrows():

        group = clean[
            (clean["driver_id"] == stint["driver_id"])
            & (clean["stint"] == stint["stint_number"])
        ]

        stints.loc[index, "avg_lap_time_s"] = (
            group["lap_time_s"].mean()
        )

    return stints

def save_event(storage, race):
    """Save race information and return the event ID."""

    event_id = storage.upsert_event(
        season=int(race["season"]),
        round_number=int(race["round"]),
        event_name=race["raceName"],
        circuit_name=race["Circuit"]["circuitName"],
        country=race["Circuit"]["Location"]["country"],
        event_date=race["date"],
        total_laps=max(
            int(result["laps"])
            for result in race["Results"]
        )
    )

    return event_id

def save_race_results(storage, race, drivers, event_id):
    """Save drivers, teams and race results."""

    driver_map = build_driver_map(race)
    team_map = build_team_map(race)

    driver_df = transform_drivers(drivers, driver_map)
    team_df = transform_teams(drivers, team_map)
    results_df = transform_results(race)

    storage.upsert_rows("drivers", driver_df)
    storage.upsert_rows("teams", team_df)

    storage.replace_event_rows(
        "results", event_id, results_df
    )
    
    
def save_laps(storage, config, event_id, data, driver_map):
    """Transform, clean and save race laps."""

    laps = transform_laps(data["laps"], driver_map)

    pits = transform_pit_stops(
        data["pit_stops"], driver_map
    )

    laps = enrich_laps(
        laps, data["stints"], pits, driver_map
    )

    laps["event_id"] = event_id

    report = save_clean(
        storage, config, event_id, "laps", laps
    )

    print("Cleaning report:", report)

    return storage.get_event_rows("laps", event_id)

def save_strategy(storage, event_id, data, driver_map):
    """Transform and save tire stints and pit stops."""

    laps = storage.get_event_rows("laps", event_id)

    stints = transform_stints(
        data["stints"], driver_map
    )

    pits = transform_pit_stops(
        data["pit_stops"], driver_map
    )

    stints = enrich_stints(stints, laps)
    pits = enrich_pit_stops(pits, laps)

    storage.replace_event_rows(
        "stints", event_id, stints
    )

    storage.replace_event_rows(
        "pit_stops", event_id, pits
    )
   
def find_session_key(race):
    """Find the OpenF1 session key for a race."""

    sessions = fetch_data(
        "sessions",
        year=int(race["season"]),
        session_name="Race"
    )

    for _, session in sessions.iterrows():
        if session["date_start"][:10] == race["date"]:
            return int(session["session_key"])

    raise ValueError("Matching race session not found")
    
def load_race(storage, config, season, round_number):
    """Load a complete core race dataset into SQLite."""

    race = fetch_jolpica_race(season, round_number)
    session_key = find_session_key(race)
    data = load_race_data(session_key)

    driver_map = build_driver_map(race)

    event_id = save_event(storage, race)

    save_race_results(
        storage, race, data["drivers"], event_id
    )

    save_laps(
        storage, config, event_id, data, driver_map
    )

    save_strategy(
        storage, event_id, data, driver_map
    )

    fits = degradation.fit_degradation(storage.get_event_rows("laps", event_id))
    storage.replace_event_rows("degradation_fits", event_id, fits)

    print("Successfully loaded:", race["raceName"])

    return event_id

def finished_rounds(season):
    """Retrieve all completed race rounds from Jolpica."""

    rounds = []
    offset = 0

    while True:
        response = requests.get(
            f"{JOLPICA_URL}/{season}/results/",
            params={"limit": 100, "offset": offset},
            timeout=30
        )

        response.raise_for_status()

        data = response.json()["MRData"]
        races = data["RaceTable"]["Races"]

        for race in races:
            round_number = int(race["round"])

            if round_number not in rounds:
                rounds.append(round_number)

        offset += int(data["limit"])

        if offset >= int(data["total"]):
            break

    return sorted(rounds)


def import_qualifying_telemetry(storage, season, round_number, csv_path):
    events = storage.get_events(season)
    matching = events[events["round"] == round_number]
    if matching.empty:
        raise ValueError("Load the race weekend with the OpenF1 ETL before importing telemetry.")
    event_id = int(matching.iloc[0]["event_id"])

    samples = pd.read_csv(csv_path)
    required = {"driver", "lap_number", "lap_time_s", "distance_m", "speed_kmh", "brake", "x", "y"}
    missing = required.difference(samples.columns)
    if missing:
        raise ValueError(f"Missing telemetry columns: {', '.join(sorted(missing))}")
    samples["driver_code"] = samples["driver"].str.strip().str.upper()
    if samples["driver_code"].isna().any():
        raise ValueError("Every sample must have a driver code.")

    drivers = storage.get_drivers(event_id)
    ferrari = drivers[drivers["team_id"] == "ferrari"]
    driver_ids = dict(zip(ferrari["code"], ferrari["driver_id"]))
    if len(set(samples["driver_code"])) < 2 or not samples["driver_code"].isin(driver_ids).all():
        raise ValueError("Provide traces for at least two Ferrari drivers from the selected weekend.")

    samples["driver_id"] = samples["driver_code"].map(driver_ids)
    samples["lap_time_s"] = pd.to_numeric(samples["lap_time_s"], errors="coerce")
    samples["lap_number"] = pd.to_numeric(samples["lap_number"], errors="coerce")
    if not samples["lap_time_s"].map(isfinite).all() or (samples["lap_time_s"] <= 0).any():
        raise ValueError("Lap times must be finite and positive.")
    if (not samples["lap_number"].map(isfinite).all()
            or (samples["lap_number"] <= 0).any()
            or (samples["lap_number"] % 1 != 0).any()):
        raise ValueError("Lap numbers must be positive integers.")
    by_driver = samples.groupby("driver_id")
    if (by_driver[["lap_number", "lap_time_s"]].nunique() != 1).any().any():
        raise ValueError("The CSV must contain one timed lap per driver.")
    lap_times = by_driver["lap_time_s"].first().to_dict()

    qualifying = storage.get_event_rows("qualifying", event_id)
    conflicts = qualifying[qualifying["driver_id"].isin(lap_times) & (qualifying["team_id"] != "ferrari")]
    if not conflicts.empty:
        raise ValueError("A driver in the CSV has a different team in the saved qualifying results.")

    samples = samples.rename(columns={"speed_kmh": "speed_kph"})
    samples["sample_idx"] = samples.index
    samples["qualifying_best_s"] = samples["lap_time_s"]
    traces = prepare_driver_traces(samples)
    if len(traces) != len(lap_times):
        raise ValueError("Each Ferrari driver must have at least two usable samples.")

    rows = []
    for trace in traces:
        clean = trace["samples"].reset_index(drop=True)
        rows.append(clean.assign(driver_id=trace["driver_id"], sample_idx=clean.index))
    total = storage.save_ferrari_qualifying_telemetry(event_id, pd.concat(rows), lap_times)
    print(f"Saved {total} qualifying telemetry samples for event {event_id}.")


def parse_arguments():
    """Read command-line arguments."""

    parser = argparse.ArgumentParser(
        description="Load F1 data using OpenF1 and Jolpica."
    )

    parser.add_argument(
        "--season", type=int, required=True
    )

    parser.add_argument(
        "--round", type=int, nargs="+"
    )
    parser.add_argument(
        "--telemetry-csv", type=Path,
        help="Import a Ferrari qualifying export into one previously loaded round.",
    )

    args = parser.parse_args()
    if args.telemetry_csv and len(args.round or []) != 1:
        parser.error("--telemetry-csv requires exactly one --round.")
    return args

def main():
    args = parse_arguments()

    storage = F1Storage()
    if args.telemetry_csv:
        import_qualifying_telemetry(storage, args.season, args.round[0], args.telemetry_csv)
        return

    config = load_data(CONFIG_PATH)

    rounds = args.round or finished_rounds(args.season)
    
    for round_number in rounds:
        try:
            load_race(
                storage,
                config,
                args.season,
                round_number
            )

        except Exception as error:
            print("Failed to load round:", round_number)
            print(error)


if __name__ == "__main__":
    main()
