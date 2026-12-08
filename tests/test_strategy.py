"""Tests for pit-stop strategy analysis."""

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from main import app
from src import deps
from src.cache import F1Cache

from analysis.strategy import (
    build_stints,
    detect_pit_stops,
    pit_stop_summary
)
def test_pit_stop_summary():
    pit_stops = pd.DataFrame({
        "driver_id": ["leclerc", "leclerc", "sainz"],
        "duration_s": [24.0, 26.0, 23.0]
    })

    summary = pit_stop_summary(pit_stops)

    leclerc = summary[
        summary["driver_id"] == "leclerc"
    ].iloc[0]

    assert leclerc["total_stops"] == 2
    assert leclerc["timed_stops"] == 2
    assert leclerc["total_pit_time_s"] == 50.0
    assert leclerc["avg_pit_time_s"] == 25.0

def test_zero_pit_stops():
    pit_stops = pd.DataFrame({
        "driver_id": ["leclerc"],
        "duration_s": [24.0]
    })

    summary = pit_stop_summary(
        pit_stops, ["leclerc", "sainz"]
    )

    sainz = summary[
        summary["driver_id"] == "sainz"
    ].iloc[0]

    assert sainz["total_stops"] == 0
    assert sainz["timed_stops"] == 0
    assert pd.isna(sainz["total_pit_time_s"])
    assert pd.isna(sainz["avg_pit_time_s"])

def test_missing_pit_duration():
    pit_stops = pd.DataFrame({
        "driver_id": ["leclerc", "leclerc"],
        "duration_s": [24.0, None]
    })

    summary = pit_stop_summary(pit_stops)

    row = summary.iloc[0]

    assert row["total_stops"] == 2
    assert row["timed_stops"] == 1
    assert row["total_pit_time_s"] == 24.0
    assert row["avg_pit_time_s"] == 24.0

def test_build_stints():
    laps = pd.DataFrame({
        "driver_id": ["leclerc"] * 5,
        "stint": [1, 1, 1, 1, 1],
        "lap_number": [1, 2, 3, 4, 5],
        "compound": ["SOFT"] * 5,
        "lap_time_s": [110.0, 90.0, 92.0, 120.0, 105.0],
        "is_pit_in_lap": [0, 0, 0, 0, 1],
        "is_pit_out_lap": [0, 0, 0, 0, 0],
        "track_status": ["1", "1", "1", "4", "1"]
    })

    stints = build_stints(laps)

    row = stints.iloc[0]

    assert len(stints) == 1
    assert row["compound"] == "SOFT"
    assert row["start_lap"] == 1
    assert row["end_lap"] == 5
    assert row["lap_count"] == 5
    assert row["avg_lap_time_s"] == 91.0
    
def test_detect_pit_stops():
    laps = pd.DataFrame({
        "driver_id": ["leclerc", "leclerc", "leclerc"],
        "lap_number": [10, 11, 12],
        "compound": ["SOFT", "SOFT", "HARD"],
        "is_pit_in_lap": [0, 1, 0],
        "pit_in_time_s": [None, 1000.0, None],
        "pit_out_time_s": [None, None, 1024.0]
    })

    pit_stops = detect_pit_stops(laps)

    row = pit_stops.iloc[0]

    assert len(pit_stops) == 1
    assert row["stop_number"] == 1
    assert row["lap"] == 11
    assert row["duration_s"] == 24.0
    assert row["compound_before"] == "SOFT"
    assert row["compound_after"] == "HARD"
    
def test_same_driver():
    client = TestClient(app)

    response = client.get(
        "/strategy/1",
        params={
            "driver_1": "leclerc",
            "driver_2": "leclerc"
        }
    )

    assert response.status_code == 400

    assert response.json()["detail"] == (
        "Select two different drivers"
    )

def test_strategy_api(monkeypatch):

    monkeypatch.setattr(deps, "cache", F1Cache())

    stints = pd.DataFrame({
        "driver_id": ["leclerc", "sainz"],
        "stint_number": [1, 1],
        "compound": ["SOFT", "MEDIUM"]
    })

    pit_stops = pd.DataFrame({
        "driver_id": ["leclerc", "sainz"],
        "duration_s": [24.0, 26.0]
    })

    drivers = pd.DataFrame({
        "driver_id": ["leclerc", "sainz"]
    })

    calls = []

    def get_event_rows(table, event_id):
        calls.append(table)

        if table == "stints":
            return stints

        return pit_stops

    monkeypatch.setattr(
        deps.storage, "get_event_rows", get_event_rows
    )

    monkeypatch.setattr(
        deps.storage, "get_drivers",
        lambda event_id: drivers
    )

    client = TestClient(app)

    params = {
        "driver_1": "leclerc",
        "driver_2": "sainz"
    }

    response = client.get("/strategy/1", params=params)

    assert response.status_code == 200

    data = response.json()

    assert len(data["stints"]) == 2
    assert len(data["pit_stops"]) == 2
    assert len(data["summary"]) == 2

    assert len(calls) == 2

    second_response = client.get(
        "/strategy/1", params=params
    )

    assert second_response.status_code == 200
    assert second_response.json() == data

    assert len(calls) == 2

