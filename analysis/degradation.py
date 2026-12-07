"""
Tire degradation model.

For each stint we fit a straight line:  lap_time = intercept + slope * tyre_life
The slope is the degradation rate: seconds lost per lap of tyre age.

Fuel correction: cars get faster as fuel burns off, which hides some tyre wear.
Teams don't publish fuel loads, so we ASSUME each lap makes the car
FUEL_EFFECT_S_PER_LAP faster and add that back. This is an estimate.
Within a stint, tyre age and lap number both go up by 1 each lap, so the
correction raises every slope by exactly FUEL_EFFECT_S_PER_LAP.

Every function takes laps with the database column names:
    driver_id, lap_number, lap_time_s, stint, compound, tyre_life,
    track_status, is_pit_in_lap, is_pit_out_lap, is_accurate
Pure pandas/numpy: no SQL, FastAPI, or Streamlit.
"""

import numpy as np
import pandas as pd

FUEL_EFFECT_S_PER_LAP = 0.035   # common public estimate (~0.03-0.04 s per lap of fuel)
MIN_LAPS_PER_FIT = 5            # fewer clean laps than this = too noisy to fit
NEUTRALIZED_CODES = ("4", "5", "6", "7")   # SC, red flag, VSC
SLOW_LAP_THRESHOLD = 1.07       # > 7% slower than the stint median = traffic, spin, etc.

# Wet/inter laps depend on the rain, not tyre wear, so only dry compounds are fitted
DRY_COMPOUNDS = ("HYPERSOFT", "ULTRASOFT", "SUPERSOFT", "SOFT", "MEDIUM", "HARD", "SUPERHARD")

FIT_COLUMNS = ["driver_id", "stint_number", "compound", "deg_rate_s_per_lap", "intercept_s",
               "r_squared", "n_laps", "fuel_corrected", "fuel_effect_s_per_lap"]


def clean_stint_laps(laps):
    """Keep only laps that reflect tyre wear: green-flag, dry, not pit laps, not outliers."""
    df = laps.dropna(subset=["lap_time_s", "stint", "tyre_life", "compound"]).copy()

    # SQLite stores booleans as 1/0; make them real booleans before using ~
    df["is_pit_in_lap"] = df["is_pit_in_lap"].fillna(0).astype(bool)
    df["is_pit_out_lap"] = df["is_pit_out_lap"].fillna(0).astype(bool)
    df["track_status"] = df["track_status"].fillna("").astype(str)

    df = df[df["lap_number"] > 1]                                  # standing start
    df = df[~df["is_pit_in_lap"] & ~df["is_pit_out_lap"]]          # pit lane time
    df = df[df["compound"].isin(DRY_COMPOUNDS)]
    df = df[df["is_accurate"].fillna(1) != 0]                      # FastF1's own timing flag

    neutralized = df["track_status"].apply(lambda s: any(c in s for c in NEUTRALIZED_CODES))
    df = df[~neutralized]

    # Compare each lap to its own stint (not the whole race), since stints differ in pace
    median = df.groupby(["driver_id", "stint"])["lap_time_s"].transform("median")
    df = df[df["lap_time_s"] <= median * SLOW_LAP_THRESHOLD]

    return df.reset_index(drop=True)


def fuel_correct(laps, fuel_effect=FUEL_EFFECT_S_PER_LAP):
    """Add corrected_lap_time_s: the lap time as if the car still had its lap-1 fuel load."""
    df = laps.copy()
    df["corrected_lap_time_s"] = df["lap_time_s"] + fuel_effect * (df["lap_number"] - 1)
    return df


def fit_line(x, y):
    """Least-squares line. Returns (slope, intercept, r_squared)."""
    slope, intercept = np.polyfit(x, y, 1)
    predicted = intercept + slope * x
    ss_res = float(((y - predicted) ** 2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum())
    r_squared = 1 - ss_res / ss_tot if ss_tot > 0 else 0.0
    return float(slope), float(intercept), float(r_squared)


def fit_degradation(laps, fuel_effect=FUEL_EFFECT_S_PER_LAP):
    """One regression per (driver, stint). Columns match the degradation_fits table."""
    clean = fuel_correct(clean_stint_laps(laps), fuel_effect)

    rows = []
    for (driver, stint), group in clean.groupby(["driver_id", "stint"]):
        if len(group) < MIN_LAPS_PER_FIT or group["tyre_life"].nunique() < 2:
            continue
        slope, intercept, r_squared = fit_line(
            group["tyre_life"].to_numpy(dtype=float),
            group["corrected_lap_time_s"].to_numpy(dtype=float),
        )
        rows.append({
            "driver_id": driver,
            "stint_number": int(stint),
            "compound": group["compound"].mode().iloc[0],
            "deg_rate_s_per_lap": round(slope, 4),
            "intercept_s": round(intercept, 3),
            "r_squared": round(r_squared, 3),
            "n_laps": len(group),
            "fuel_corrected": int(fuel_effect > 0),
            "fuel_effect_s_per_lap": fuel_effect,
        })
    return pd.DataFrame(rows, columns=FIT_COLUMNS)


def compound_summary(fits):
    """Which compound wore fastest at this race: median slope across every stint on it."""
    columns = ["compound", "median_deg_s_per_lap", "stints", "laps"]
    if fits.empty:
        return pd.DataFrame(columns=columns)
    summary = (
        fits.groupby("compound")
        .agg(median_deg_s_per_lap=("deg_rate_s_per_lap", "median"),
             stints=("deg_rate_s_per_lap", "size"),
             laps=("n_laps", "sum"))
        .reset_index()
        .sort_values("median_deg_s_per_lap", ascending=False)
    )
    return summary.round(4)[columns]


def team_comparison(fits, focus_team="ferrari"):
    """Median degradation per team and compound, and the gap to the whole field.
    Negative vs_field = that team's tyres wore slower than average (better)."""
    fits = fits.dropna(subset=["team_id"])
    per_team = (
        fits.groupby(["compound", "team_id"])
        .agg(team_name=("team_name", "first"),
             team_color=("team_color", "first"),
             median_deg_s_per_lap=("deg_rate_s_per_lap", "median"),
             stints=("deg_rate_s_per_lap", "size"))
        .reset_index()
    )
    field = fits.groupby("compound")["deg_rate_s_per_lap"].median().rename("field_median_s_per_lap")
    per_team = per_team.join(field, on="compound")
    per_team["vs_field_s_per_lap"] = per_team["median_deg_s_per_lap"] - per_team["field_median_s_per_lap"]
    per_team["is_focus_team"] = per_team["team_id"] == focus_team
    return per_team.sort_values(["compound", "median_deg_s_per_lap"]).round(4).reset_index(drop=True)


def season_vs_rivals(season_fits, team="ferrari"):
    """For every race and compound: the team's median degradation vs everyone else's.
    Negative gap = the team's tyres lasted better than its rivals'."""
    columns = ["round", "race", "compound", "team_deg_s_per_lap", "rivals_deg_s_per_lap", "gap_s_per_lap"]
    rows = []
    for (round_number, race, compound), group in season_fits.groupby(["round", "event_name", "compound"]):
        ours = group.loc[group["team_id"] == team, "deg_rate_s_per_lap"]
        rivals = group.loc[group["team_id"] != team, "deg_rate_s_per_lap"]
        if ours.empty or rivals.empty:
            continue
        rows.append({
            "round": int(round_number),
            "race": race,
            "compound": compound,
            "team_deg_s_per_lap": round(float(ours.median()), 4),
            "rivals_deg_s_per_lap": round(float(rivals.median()), 4),
            "gap_s_per_lap": round(float(ours.median() - rivals.median()), 4),
        })
    return pd.DataFrame(rows, columns=columns)