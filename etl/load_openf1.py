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

    save_qualifying_samples(storage, event_id, pd.read_csv(csv_path))


def save_qualifying_samples(storage, event_id, samples):
    """Validate and store one complete qualifying comparison."""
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


def qualifying_sessions_by_race_date(season):
    """Match qualifying to the main race in the same OpenF1 meeting."""
    sessions = fetch_data("sessions", year=season)
    if sessions.empty:
        return {}
    if "is_cancelled" in sessions:
        sessions = sessions.loc[~sessions["is_cancelled"].eq(True)]
    races = sessions.loc[sessions["session_name"] == "Race"]
    qualifying = sessions.loc[sessions["session_name"] == "Qualifying"]
    matching = races.merge(qualifying, on="meeting_key", suffixes=("_race", "_qualifying"))
    race_dates = matching["date_start_race"].str[:10]
    return dict(zip(race_dates, matching["session_key_qualifying"]))


def load_qualifying_lap(session_key, driver_number, driver_code):
    """Build CSV-shaped samples from the driver's fastest timed lap."""
    laps = fetch_data("laps", session_key=session_key, driver_number=driver_number)
    if laps.empty:
        raise ValueError(f"No qualifying laps for {driver_code}.")
    durations = pd.to_numeric(laps["lap_duration"], errors="coerce")
    usable = laps.loc[laps["date_start"].notna() & ~laps["is_pit_out_lap"].eq(True)]
    durations = durations.loc[usable.index]
    durations = durations.loc[(durations > 0) & durations.map(isfinite)]
    if durations.empty:
        raise ValueError(f"No timed qualifying lap for {driver_code}.")
    best = usable.loc[durations.idxmin()]
    start = pd.to_datetime(best["date_start"], utc=True)
    duration = float(durations.min())
    end = start + pd.to_timedelta(duration, unit="s")
    params = {
        "session_key": session_key,
        "driver_number": driver_number,
        "date>": start.isoformat(),
        "date<": end.isoformat(),
    }
    car = fetch_data("car_data", **params)
    position = fetch_data("location", **params)
    if car.empty or position.empty:
        raise ValueError(f"Missing speed or position data for {driver_code}'s fastest lap.")

    for frame in (car, position):
        frame["date"] = pd.to_datetime(frame["date"], utc=True, format="ISO8601", errors="coerce")
        frame.dropna(subset=["date"], inplace=True)
        frame.sort_values("date", inplace=True)
    car = car.loc[car["date"].between(start, end), ["date", "speed", "brake"]]
    car = car.loc[car["speed"].ge(0) & car["brake"].isin([0, 100])]
    car = car.drop_duplicates(subset=["date"])
    elapsed = (car["date"] - start).dt.total_seconds()
    intervals = elapsed.diff()
    if (len(car) < 2 or elapsed.iloc[0] > 1.5 or duration - elapsed.iloc[-1] > 1.5
            or intervals.max() > 2):
        raise ValueError(f"Incomplete speed trace for {driver_code}'s fastest lap.")

    # Estimate distance by integrating recorded speed over elapsed time.
    speed_mps = car["speed"] / 3.6
    mean_speed = (speed_mps + speed_mps.shift()) / 2
    car = car.assign(elapsed_s=elapsed, distance_m=(mean_speed * intervals).fillna(0).cumsum())
    points = position[["date", "x", "y"]].dropna(subset=["x", "y"])
    points = points.assign(elapsed_s=(points["date"] - start).dt.total_seconds())
    samples = pd.merge_asof(
        car, points[["elapsed_s", "x", "y"]], on="elapsed_s", direction="nearest", tolerance=0.5,
    ).dropna(subset=["x", "y"])
    if len(samples) < 0.9 * len(car):
        raise ValueError(f"Incomplete position trace for {driver_code}'s fastest lap.")
    return samples.rename(columns={"speed": "speed_kmh"}).assign(
        driver=driver_code, lap_number=best["lap_number"], lap_time_s=duration,
        brake=samples["brake"].eq(100).astype(int),
    )


def load_ferrari_qualifying(storage, event_id, session_key):
    """Fetch both Ferrari traces before writing either one."""
    drivers = fetch_data("drivers", session_key=session_key)
    if drivers.empty:
        raise ValueError("No qualifying drivers found.")
    ferrari = drivers.loc[drivers["team_name"] == "Ferrari"].drop_duplicates("driver_number")
    if len(ferrari) < 2:
        raise ValueError("Fewer than two Ferrari drivers in qualifying.")
    traces = [
        load_qualifying_lap(session_key, int(driver.driver_number), driver.name_acronym)
        for driver in ferrari.itertuples(index=False)
    ]
    save_qualifying_samples(storage, event_id, pd.concat(traces, ignore_index=True))


def load_ferrari_race_telemetry(storage, event_id, session_key):
    """Store each Ferrari driver's fastest recorded race lap."""
    drivers = fetch_data("drivers", session_key=session_key)
    ferrari = drivers.loc[drivers["team_name"] == "Ferrari"].drop_duplicates("driver_number")
    if len(ferrari) < 2:
        raise ValueError("Fewer than two Ferrari drivers in the race.")
    stored = storage.get_drivers(event_id)
    driver_ids = dict(zip(stored.loc[stored["team_id"] == "ferrari", "code"],
                          stored.loc[stored["team_id"] == "ferrari", "driver_id"]))
    rows = []
    for driver in ferrari.itertuples(index=False):
        if driver.name_acronym not in driver_ids:
            raise ValueError(f"Missing Ferrari race result for {driver.name_acronym}.")
        samples = load_qualifying_lap(session_key, int(driver.driver_number), driver.name_acronym)
        samples = samples.rename(columns={"speed_kmh": "speed_kph"}).assign(
            driver_id=driver_ids[driver.name_acronym],
            driver_code=driver.name_acronym,
            sample_idx=range(len(samples)),
            qualifying_best_s=None,
        )
        trace = prepare_driver_traces(samples)
        if len(trace) != 1:
            raise ValueError(f"Incomplete race telemetry for {driver.name_acronym}.")
        clean = trace[0]["samples"].reset_index(drop=True)
        rows.append(clean.assign(driver_id=driver_ids[driver.name_acronym], sample_idx=clean.index))
    storage.save_ferrari_race_telemetry(event_id, pd.concat(rows, ignore_index=True))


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
    telemetry = parser.add_mutually_exclusive_group()
    telemetry.add_argument(
        "--telemetry-csv", type=Path,
        help="Import a Ferrari qualifying export into one previously loaded round.",
    )
    telemetry.add_argument(
        "--qualifying-telemetry-only", action="store_true",
        help="Add Ferrari qualifying traces to loaded rounds without reloading race data.",
    )
    telemetry.add_argument(
        "--race-only", action="store_true",
        help="Load race data without fetching Ferrari qualifying traces.",
    )
    telemetry.add_argument(
        "--race-telemetry-only", action="store_true",
        help="Add Ferrari race-lap telemetry to already loaded weekends.",
    )

    args = parser.parse_args()
    if args.telemetry_csv and len(args.round or []) != 1:
        parser.error("--telemetry-csv requires exactly one --round.")
    if args.season == 2024 and any(round_number not in range(1, 11) for round_number in args.round or []):
        parser.error("The 2024 dataset is restricted to rounds 1–10.")
    return args

def main():
    args = parse_arguments()

    storage = F1Storage()
    if args.telemetry_csv:
        import_qualifying_telemetry(storage, args.season, args.round[0], args.telemetry_csv)
        return

    events = {row.round: row for row in storage.get_events(args.season).itertuples(index=False)}
    rounds = args.round or (
        list(events) if args.qualifying_telemetry_only or args.race_telemetry_only else finished_rounds(args.season)
    )
    if args.season == 2024:
        rounds = [round_number for round_number in rounds if 1 <= round_number <= 10]
    config = None if args.qualifying_telemetry_only or args.race_telemetry_only else load_data(CONFIG_PATH)
    loaded = storage.get_ferrari_telemetry_sessions()
    qualifying_done = set(loaded.loc[loaded["session_type"] == "Q", "event_id"])
    race_done = set(loaded.loc[loaded["session_type"] == "R", "event_id"])
    sessions = None
    failed = False
    for round_number in rounds:
        if not args.qualifying_telemetry_only and not args.race_telemetry_only:
            try:
                load_race(storage, config, args.season, round_number)
                events = {
                    row.round: row
                    for row in storage.get_events(args.season).itertuples(index=False)
                }
            except Exception as error:
                failed = True
                print(f"Failed to load race round {round_number}: {error}")
                continue

        if args.race_only:
            continue
        if not args.qualifying_telemetry_only:
            try:
                event = events.get(round_number)
                if event is None:
                    raise ValueError("Load the race weekend first.")
                if event.event_id in race_done:
                    print(f"Ferrari race telemetry already loaded: {event.event_name}")
                    continue
                race = fetch_jolpica_race(args.season, round_number)
                load_ferrari_race_telemetry(storage, event.event_id, find_session_key(race))
                print(f"Successfully loaded Ferrari race telemetry: {event.event_name}")
            except Exception as error:
                failed = True
                print(f"Failed to load race telemetry for round {round_number}: {error}")
            continue
        try:
            event = events.get(round_number)
            if event is None:
                raise ValueError("Load the race weekend first.")
            if event.event_id in qualifying_done:
                print(f"Ferrari qualifying telemetry already loaded: {event.event_name}")
                continue
            if sessions is None:
                sessions = qualifying_sessions_by_race_date(args.season)
            session_key = sessions.get(event.event_date)
            if session_key is None:
                raise ValueError("No matching main qualifying session in OpenF1.")
            load_ferrari_qualifying(storage, event.event_id, int(session_key))
            qualifying_done.add(event.event_id)
            print(f"Successfully loaded Ferrari qualifying telemetry: {event.event_name}")
        except Exception as error:
            failed = True
            print(f"Failed to load qualifying telemetry for round {round_number}: {error}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
