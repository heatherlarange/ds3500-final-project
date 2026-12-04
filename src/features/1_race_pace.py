"""
Race pace + driver comparison logic.

Everything in here works on a table of laps with these columns:
    driver, team, lap_number, lap_time_s, pit_in, pit_out, track_status

Right now the data comes straight from FastF1. Once our SQLite database
is ready, I just need to swap out load_laps_from_fastf1() for a query
that gives back the same columns, and the rest should keep working.
"""

import os

import pandas as pd

# Track status codes for laps where nobody was really racing:
# 4 = safety car, 5 = red flag, 6 and 7 = virtual safety car
NEUTRALIZED_CODES = ("4", "5", "6", "7")

# If a lap is more than 7% slower than that driver's usual lap,
# something probably went wrong (spin, traffic, damage), so we skip it
SLOW_LAP_THRESHOLD = 1.07


def load_laps_from_fastf1(year, race, cache_dir="data/cache"):
    """Grab every lap of a race from FastF1 and tidy up the column names."""
    import fastf1

    # FastF1 needs the cache folder to exist before it can save anything there.
    # The cache is why the first load is slow and every load after is fast.
    os.makedirs(cache_dir, exist_ok=True)
    fastf1.Cache.enable_cache(cache_dir)

    # "R" = the race itself (not qualifying or practice).
    # We skip telemetry/weather/messages since we only need lap times here.
    session = fastf1.get_session(year, race, "R")
    session.load(telemetry=False, weather=False, messages=False)
    raw = session.laps

    # Rename everything to simpler names so the rest of the code is easier to read.
    # Lap times come in as timedeltas, so turn them into plain seconds.
    return pd.DataFrame({
        "driver": raw["Driver"],
        "team": raw["Team"],
        "lap_number": raw["LapNumber"].astype(int),
        "lap_time_s": raw["LapTime"].dt.total_seconds(),
        "pit_in": raw["PitInTime"].notna(),    # True if they pitted at the end of this lap
        "pit_out": raw["PitOutTime"].notna(),  # True if they just came out of the pits
        "track_status": raw["TrackStatus"].fillna("").astype(str),
    })


def clean_laps(laps):
    """Throw out laps that would make the comparison unfair, so we're only left with real pace."""
    # Some laps have no time at all (e.g. a crash), so drop those first
    df = laps.dropna(subset=["lap_time_s"])

    # Lap 1 is always slow because everyone starts from a standstill
    df = df[df["lap_number"] > 1]

    # Pit laps include driving slowly through the pit lane, so they don't count
    df = df[~df["pit_in"] & ~df["pit_out"]]

    # Get rid of safety car / VSC / red flag laps
    neutralized = df["track_status"].apply(
        lambda s: any(code in s for code in NEUTRALIZED_CODES)
    )
    df = df[~neutralized]

    # Last check: compare each lap to that driver's median and drop the really slow ones
    median = df.groupby("driver")["lap_time_s"].transform("median")
    df = df[df["lap_time_s"] <= median * SLOW_LAP_THRESHOLD]

    return df.reset_index(drop=True)


def head_to_head(laps, driver_1, driver_2):
    """Clean the laps, then keep only the two drivers we're comparing."""
    clean = clean_laps(laps)
    return clean[clean["driver"].isin([driver_1, driver_2])]


def pace_summary(h2h, driver_1, driver_2):
    """Work out who was faster and by how much (in seconds per lap)."""
    stats = h2h.groupby("driver")["lap_time_s"].agg(["mean", "median", "count"])

    # Using the median instead of the mean so one weird lap can't throw it off
    gap = stats.loc[driver_2, "median"] - stats.loc[driver_1, "median"]
    faster = driver_1 if gap > 0 else driver_2

    return {
        "stats": stats,
        "gap_s": float(abs(gap)),
        "faster": faster,
    }


def race_gap_pct(laps, driver_1, driver_2):
    """
    Gap between the two drivers in one race, as a % of lap time.

    Positive means driver_1 was faster, negative means driver_2 was.
    Doing it as a % lets us compare short tracks (like Monaco) and long
    ones (like Spa) on the same chart for the season trend.
    Returns None if one of them has no clean laps (e.g. they didn't race).
    """
    h2h = head_to_head(laps, driver_1, driver_2)
    medians = h2h.groupby("driver")["lap_time_s"].median()

    if driver_1 not in medians or driver_2 not in medians:
        return None

    return float((medians[driver_2] - medians[driver_1]) / medians[driver_1] * 100)