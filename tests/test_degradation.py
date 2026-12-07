"""Tests for tire degradation.

Run from the project folder:  python -m pytest tests/test_degradation.py -v

Uses made-up laps with a KNOWN degradation rate, so we can check the
model recovers it. No FastF1 download or real database needed.
"""

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from analysis import degradation
from src import deps
from src.cache import F1Cache
from src.storage import F1Storage

TRUE_DEG = 0.08      # seconds lost per lap of tyre age (what the model should find)
FUEL = degradation.FUEL_EFFECT_S_PER_LAP


def make_laps(driver="leclerc", deg=TRUE_DEG, base=90.0):
    """Two stints: laps 1-20 on MEDIUM, pit on lap 20, laps 21-40 on HARD.
    Lap time = base + deg * tyre_age - fuel burned (car gets faster each lap)."""
    rows = []
    for lap in range(1, 41):
        stint = 1 if lap <= 20 else 2
        tyre_life = lap if stint == 1 else lap - 20
        rows.append({
            "driver_id": driver,
            "lap_number": lap,
            "lap_time_s": base + deg * tyre_life - FUEL * (lap - 1),
            "stint": stint,
            "compound": "MEDIUM" if stint == 1 else "HARD",
            "tyre_life": tyre_life,
            "track_status": "1",
            "is_pit_in_lap": int(lap == 20),
            "is_pit_out_lap": int(lap == 21),
            "is_accurate": 1,
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------
# analysis/degradation.py
# ---------------------------------------------------------------

def test_fuel_correction_recovers_true_rate():
    fits = degradation.fit_degradation(make_laps())
    assert len(fits) == 2                                   # one fit per stint
    assert fits["deg_rate_s_per_lap"].tolist() == pytest.approx([TRUE_DEG] * 2, abs=1e-3)
    assert (fits["r_squared"] > 0.99).all()


def test_without_fuel_correction_wear_is_hidden():
    """Raw slope = true wear minus fuel effect. This is why the correction matters."""
    fits = degradation.fit_degradation(make_laps(), fuel_effect=0)
    assert fits["deg_rate_s_per_lap"].iloc[0] == pytest.approx(TRUE_DEG - FUEL, abs=1e-3)
    assert (fits["fuel_corrected"] == 0).all()


def test_clean_drops_pit_lap1_safety_car_and_wet():
    laps = make_laps()
    laps.loc[laps["lap_number"] == 10, "track_status"] = "4"       # safety car
    laps.loc[laps["lap_number"] == 30, "compound"] = "INTERMEDIATE"
    clean = degradation.clean_stint_laps(laps)
    dropped = {1, 10, 20, 21, 30}
    assert dropped.isdisjoint(clean["lap_number"])
    assert len(clean) == 40 - len(dropped)


def test_slow_outlier_lap_is_removed():
    laps = make_laps()
    laps.loc[laps["lap_number"] == 15, "lap_time_s"] += 20         # a spin
    clean = degradation.clean_stint_laps(laps)
    assert 15 not in clean["lap_number"].tolist()


def test_short_stint_is_skipped():
    laps = make_laps()
    laps = laps[laps["lap_number"] <= 4]                            # only 3 usable laps
    assert degradation.fit_degradation(laps).empty


def test_fit_columns_match_schema():
    fits = degradation.fit_degradation(make_laps())
    assert list(fits.columns) == degradation.FIT_COLUMNS


def fits_with_teams():
    fast = degradation.fit_degradation(make_laps("leclerc", deg=0.05))
    slow = degradation.fit_degradation(make_laps("verstappen", deg=0.12))
    fast[["team_id", "team_name", "team_color"]] = ["ferrari", "Ferrari", "#E8002D"]
    slow[["team_id", "team_name", "team_color"]] = ["red_bull", "Red Bull", "#3671C6"]
    return pd.concat([fast, slow], ignore_index=True)


def test_team_comparison_flags_ferrari_as_better():
    teams = degradation.team_comparison(fits_with_teams(), "ferrari")
    ferrari = teams[teams["is_focus_team"]]
    assert len(ferrari) == 2                                        # MEDIUM and HARD
    assert (ferrari["vs_field_s_per_lap"] < 0).all()                # wore slower = better


def test_season_vs_rivals_gap():
    fits = fits_with_teams()
    fits["round"], fits["event_name"] = 1, "Test GP"
    season = degradation.season_vs_rivals(fits, "ferrari")
    assert season["gap_s_per_lap"].tolist() == pytest.approx([0.05 - 0.12] * 2, abs=1e-3)


# ---------------------------------------------------------------
# ETL -> storage -> API, with a temporary database
# ---------------------------------------------------------------

@pytest.fixture
def client(tmp_path, monkeypatch):
    storage = F1Storage(tmp_path / "test.db")
    event_id = storage.upsert_event(2024, 1, "Test GP", circuit_name="Testville")
    storage.upsert_rows("teams", pd.DataFrame([
        {"team_id": "ferrari", "team_name": "Ferrari", "team_color": "#E8002D"},
        {"team_id": "red_bull", "team_name": "Red Bull", "team_color": "#3671C6"},
    ]))
    storage.upsert_rows("drivers", pd.DataFrame([
        {"driver_id": "leclerc", "code": "LEC"},
        {"driver_id": "verstappen", "code": "VER"},
    ]))
    storage.replace_event_rows("results", event_id, pd.DataFrame([
        {"driver_id": "leclerc", "team_id": "ferrari", "finish_position": 1},
        {"driver_id": "verstappen", "team_id": "red_bull", "finish_position": 2},
    ]))
    laps = pd.concat([make_laps("leclerc", 0.05), make_laps("verstappen", 0.12)])
    storage.replace_event_rows("laps", event_id, laps)

    # Same two lines the ETL runs in load_race
    fits = degradation.fit_degradation(storage.get_event_rows("laps", event_id))
    storage.replace_event_rows("degradation_fits", event_id, fits)

    monkeypatch.setattr(deps, "storage", storage)
    monkeypatch.setattr(deps, "cache", F1Cache())
    from main import app
    return TestClient(app), event_id


def test_api_fits(client):
    api, event_id = client
    response = api.get(f"/degradation/{event_id}/fits")
    assert response.status_code == 200
    assert len(response.json()["fits"]) == 4                        # 2 drivers x 2 stints


def test_api_summary(client):
    api, event_id = client
    body = api.get(f"/degradation/{event_id}/summary").json()
    assert {c["compound"] for c in body["compounds"]} == {"MEDIUM", "HARD"}
    ferrari = [t for t in body["teams"] if t["is_focus_team"]]
    assert all(t["vs_field_s_per_lap"] < 0 for t in ferrari)


def test_api_driver_laps(client):
    api, event_id = client
    body = api.get(f"/degradation/{event_id}/laps", params={"driver_id": "leclerc"}).json()
    assert len(body["laps"]) > 0 and len(body["fits"]) == 2


def test_api_season(client):
    api, _ = client
    body = api.get("/degradation/season/2024").json()
    assert all(r["gap_s_per_lap"] < 0 for r in body["races"])


def test_api_missing_event_is_404(client):
    api, _ = client
    assert api.get("/degradation/999/fits").status_code == 404
