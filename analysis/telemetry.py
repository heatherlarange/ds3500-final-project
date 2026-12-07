from math import inf
import pandas as pd

TRACE_COLUMNS = ["distance_m", "x", "y", "speed_kph", "brake"]

def prepare_driver_traces(samples):
    """Keep usable speed, position and brake measurements in distance order."""
    samples = samples.copy()
    for column in TRACE_COLUMNS:
        samples[column] = pd.to_numeric(samples[column], errors="coerce")
    samples = samples.dropna(subset=TRACE_COLUMNS)
    samples = samples[~samples[TRACE_COLUMNS].isin([inf, -inf]).any(axis=1)]
    samples = samples[
        (samples["distance_m"] >= 0)
        & (samples["speed_kph"] >= 0)
        & samples["brake"].isin([0, 1])
    ]
    samples = samples.sort_values("sample_idx")
    samples = samples.drop_duplicates(subset=["driver_id", "distance_m"])

    traces = []
    for driver_id, driver_samples in samples.groupby("driver_id"):
        if len(driver_samples) < 2:
            continue

        ordered = driver_samples.sort_values("distance_m")
        qualifying_best = ordered["qualifying_best_s"].iloc[0]
        traces.append({
            "driver_id": driver_id,
            "driver_code": ordered["driver_code"].iloc[0],
            "peak_speed_kph": float(ordered["speed_kph"].max()),
            "qualifying_best_s": float(qualifying_best) if pd.notna(qualifying_best) else None,
            "samples": ordered[TRACE_COLUMNS],
        })
    return traces
