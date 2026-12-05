"""Pit-stop strategy analysis
Build the tire stints and identify pit stops from race lap data.
"""

import pandas as pd


def build_stints(laps):
    """Build a summary of each driver's tire stints."""

    rows = []

    # Remove laps without a recorded stint
    valid_laps = laps.dropna(subset=["stint"])

    # Group laps by driver and stint number
    for (driver, stint), group in valid_laps.groupby(
        ["driver_id", "stint"]
    ):
        group = group.sort_values("lap_number")

        # Exclude pit laps and laps without recorded times
        clean = group.dropna(subset=["lap_time_s"])

        clean = clean[
            (clean["is_pit_in_lap"] == 0)
            & (clean["is_pit_out_lap"] == 0)
            & (clean["lap_number"] > 1)
        ]

        # Exclude safety car, red flag and VSC laps
        clean = clean[
            ~clean["track_status"]
            .fillna("")
            .astype(str)
            .str.contains("[4567]")
        ]

        rows.append({
            "driver_id": driver,
            "stint_number": int(stint),
            "compound": group["compound"].iloc[0],
            "start_lap": int(group["lap_number"].min()),
            "end_lap": int(group["lap_number"].max()),
            "lap_count": len(group),
            "avg_lap_time_s": clean["lap_time_s"].mean(),
        })

    return pd.DataFrame(rows, columns=[
        "driver_id",
        "stint_number",
        "compound",
        "start_lap",
        "end_lap",
        "lap_count",
        "avg_lap_time_s",
    ])


def detect_pit_stops(laps):
    """Identify recorded pit stops for each driver."""

    rows = []

    for driver, group in laps.groupby("driver_id"):
        group = group.sort_values("lap_number")

        pit_laps = group[group["is_pit_in_lap"] == 1]

        for stop_number, (_, lap) in enumerate(
            pit_laps.iterrows(), start=1
        ):
            # Find the next recorded lap after the pit stop
            next_laps = group[
                group["lap_number"] > lap["lap_number"]
            ]

            compound_after = None

            if not next_laps.empty:
                compound_after = next_laps.iloc[0]["compound"]

            rows.append({
                "driver_id": driver,
                "stop_number": stop_number,
                "lap": int(lap["lap_number"]),
                "duration_s": None,
                "compound_before": lap["compound"],
                "compound_after": compound_after,
            })

    return pd.DataFrame(rows, columns=[
        "driver_id",
        "stop_number",
        "lap",
        "duration_s",
        "compound_before",
        "compound_after",
    ])