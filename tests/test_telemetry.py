import pandas as pd

from analysis.telemetry import prepare_driver_traces


def test_trace_filters_invalid_samples_and_calculates_peak_speed():
    samples = pd.DataFrame({
        "driver_id": [1] * 7,
        "driver_code": ["LEC"] * 7,
        "qualifying_best_s": [None] * 7,
        "sample_idx": [0, 1, 2, 3, 4, 5, 6],
        "distance_m": [100, 0, 50, 200, 250, 300, 100],
        "x": [1, 0, 0.5, 2, 2.5, 3, 9],
        "y": [1, 0, 0.5, 2, 2.5, 3, 9],
        "speed_kph": [300, 200, 250, -1, 500, float("inf"), 999],
        "brake": [0, 1, 0, 0, 2, 0, 0],
    })

    traces = prepare_driver_traces(samples)

    assert len(traces) == 1
    assert traces[0]["driver_code"] == "LEC"
    assert traces[0]["peak_speed_kph"] == 300
    assert traces[0]["samples"]["distance_m"].tolist() == [0, 50, 100]
    assert traces[0]["samples"]["brake"].tolist() == [1, 0, 0]
    assert len(samples) == 7


def test_driver_with_fewer_than_two_valid_samples_has_no_trace():
    samples = pd.DataFrame({
        "driver_id": [1, 1], "driver_code": ["SAI", "SAI"],
        "qualifying_best_s": [None, None], "sample_idx": [0, 1],
        "distance_m": [0, 100], "x": [0, 1], "y": [0, 1],
        "speed_kph": [200, -1], "brake": [0, 0],
    })

    assert prepare_driver_traces(samples) == []
