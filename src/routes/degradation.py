"""Tire degradation endpoints.

SQL lives in src/storage.py, the model lives in analysis/degradation.py.
The fits themselves are computed once by the ETL and stored in degradation_fits.
"""

import logging

from fastapi import APIRouter, HTTPException

from analysis import degradation
from src import deps  # use deps.storage so tests can swap it
from src.utils import df_to_records

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/degradation", tags=["tire degradation"])


def cached(key, build):
    """Return the cached response for key, or build and cache it (errors are never cached)."""
    hit = deps.cache.get(key)
    if hit is not None:
        logger.info("Cache hit: %s", key)
        return hit
    response = build()
    deps.cache.set(key, response)
    return response


def event_fits(event_id):
    fits = deps.storage.get_degradation_fits(event_id)
    if fits.empty:
        raise HTTPException(404, f"No degradation fits for event {event_id}. Re-run the ETL for this race.")
    return fits


@router.get("/{event_id}/fits")
def get_fits(event_id: int):
    """Every stint's regression: slope (s/lap), intercept, R², laps used."""
    def build():
        return {"event_id": event_id, "fits": df_to_records(event_fits(event_id))}

    return cached(f"degradation:fits:{event_id}", build)


@router.get("/{event_id}/summary")
def get_summary(event_id: int, team: str = "ferrari"):
    """Which compound degraded fastest, and how each team compared to the field."""
    def build():
        fits = event_fits(event_id)
        return {
            "event_id": event_id,
            "team": team,
            "compounds": df_to_records(degradation.compound_summary(fits)),
            "teams": df_to_records(degradation.team_comparison(fits, team)),
        }

    return cached(f"degradation:summary:{event_id}:{team}", build)


@router.get("/{event_id}/laps")
def get_laps(event_id: int, driver_id: str):
    """One driver's clean, fuel-corrected laps plus their stint fits (for the scatter plot)."""
    def build():
        laps = deps.storage.get_degradation_laps(event_id, driver_id)
        if laps.empty:
            raise HTTPException(404, f"No laps for {driver_id} in event {event_id}")
        clean = degradation.fuel_correct(degradation.clean_stint_laps(laps))
        fits = deps.storage.get_degradation_fits(event_id)
        fits = fits[fits["driver_id"] == driver_id]
        columns = ["lap_number", "stint", "compound", "tyre_life", "lap_time_s", "corrected_lap_time_s"]
        return {
            "event_id": event_id,
            "driver_id": driver_id,
            "fuel_effect_s_per_lap": degradation.FUEL_EFFECT_S_PER_LAP,
            "laps": df_to_records(clean[columns]),
            "fits": df_to_records(fits),
        }

    return cached(f"degradation:laps:{event_id}:{driver_id}", build)


@router.get("/season/{season}")
def get_season(season: int, team: str = "ferrari"):
    """Team vs rivals degradation at every loaded race in a season."""
    def build():
        fits = deps.storage.get_season_degradation_fits(season)
        if fits.empty:
            raise HTTPException(404, f"No degradation fits for {season}")
        trend = degradation.season_vs_rivals(fits, team)
        logger.info("Degradation season: season=%d, rows=%d", season, len(trend))
        return {"season": season, "team": team, "races": df_to_records(trend)}

    return cached(f"degradation:season:{season}:{team}", build)