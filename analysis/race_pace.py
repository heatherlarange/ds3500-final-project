"""
Race pace + driver comparison logic.

Every function takes a laps table with these columns:
    driver, lap_number, lap_time_s, pit_in, pit_out, track_status
season_gaps() also needs: round, event_name
src/storage.py renames the database columns to these names.
"""

import pandas as pd

# Track status codes for laps where nobody was really racing:
# 4 = safety car, 5 = red flag, 6 and 7 = virtual safety car
NEUTRALIZED_CODES = ("4", "5", "6", "7")

# If a lap is more than 7% slower than that driver's usual lap,
# something probably went wrong (spin, traffic, damage), so we skip it
SLOW_LAP_THRESHOLD = 1.07


def clean_laps(laps):
    """Throw out laps that would make the comparison unfair, so only real pace is left."""
    # Some laps have no time at all (e.g. a crash), so drop those first
    df = laps.dropna(subset=["lap_time_s"]).copy()

    # SQLite stores True/False as 1/0, and ~ on integers doesn't mean "not",
    # so turn these into real booleans before filtering
    df["pit_in"] = df["pit_in"].fillna(0).astype(bool)
    df["pit_out"] = df["pit_out"].fillna(0).astype(bool)
    df["track_status"] = df["track_status"].fillna("").astype(str)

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
    return clean[clean["driver"].isin([driver_1, driver_2])].reset_index(drop=True)


def pace_summary(h2h, driver_1, driver_2):
    """Work out who was faster and by how much (in seconds per lap).

    Raises ValueError if either driver has no clean laps.
    """
    stats = h2h.groupby("driver")["lap_time_s"].agg(["mean", "median", "count"])

    missing = [d for d in (driver_1, driver_2) if d not in stats.index]
    if missing:
        raise ValueError(f"No clean laps for: {', '.join(missing)}")

    # Using the median instead of the mean so one weird lap can't throw it off
    gap = stats.loc[driver_2, "median"] - stats.loc[driver_1, "median"]

    return {
        "faster": driver_1 if gap > 0 else driver_2,
        "gap_s": round(float(abs(gap)), 3),
        "stats": stats.round(3).reset_index().to_dict(orient="records"),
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


def season_gaps(season_laps, driver_1, driver_2):
    """Run race_gap_pct for every race in a season. One row per race both drivers finished."""
    rows = []
    for (round_number, event_name), laps in season_laps.groupby(["round", "event_name"]):
        gap = race_gap_pct(laps, driver_1, driver_2)
        if gap is not None:
            rows.append({
                "round": int(round_number),
                "race": event_name,
                "gap_pct": round(gap, 3),
                "faster": driver_1 if gap > 0 else driver_2,
            })
    return pd.DataFrame(rows, columns=["round", "race", "gap_pct", "faster"])