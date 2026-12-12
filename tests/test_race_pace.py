import pandas as pd

from analysis.race_pace import pace_summary


def test_pace_summary():
    laps = pd.DataFrame({
        "driver": ["LEC", "LEC", "SAI", "SAI"],
        "lap_time_s": [90.0, 92.0, 94.0, 96.0]
    })

    result = pace_summary(laps, "LEC", "SAI")

    assert result["faster"] == "LEC"
    assert result["gap_s"] == 4.0