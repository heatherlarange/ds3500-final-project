"""Race pace endpoints (Feature 1).

Routes only connect the pieces: SQL lives in src/storage.py,
the math lives in analysis/race_pace.py.
"""

import logging

from fastapi import APIRouter, HTTPException

from analysis import race_pace
from src import deps  # use deps.storage (not "from src.deps import storage") so tests can swap it
from src.utils import df_to_records

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/race-pace", tags=["race pace"])


def check_drivers(driver_1, driver_2):
    if driver_1 == driver_2:
        raise HTTPException(status_code=400, detail="Pick two different drivers.")


def cached(key, build):
    """Return the cached response for key, or build it, cache it, and return it.

    If build() raises an HTTPException it passes straight through, so errors are never cached.
    """
    hit = deps.cache.get(key)
    if hit is not None:
        logger.info("Cache hit: %s", key)
        return hit
    response = build()
    deps.cache.set(key, response)
    return response


@router.get("/{event_id}/laps")
def get_laps(event_id: int, driver_1: str, driver_2: str):
    """Clean lap-by-lap times for two drivers in one race."""
    check_drivers(driver_1, driver_2)

    def build():
        laps = deps.storage.get_laps(event_id, [driver_1, driver_2])
        if laps.empty:
            raise HTTPException(404, f"No laps for {driver_1}/{driver_2} in event {event_id}")
        h2h = race_pace.head_to_head(laps, driver_1, driver_2)
        logger.info("Race pace laps: event=%d, clean_laps=%d", event_id, len(h2h))
        return {
            "event_id": event_id,
            "laps": df_to_records(h2h[["driver", "lap_number", "lap_time_s"]]),
        }

    return cached(f"race_pace:laps:{event_id}:{driver_1}:{driver_2}", build)


@router.get("/{event_id}/summary")
def get_summary(event_id: int, driver_1: str, driver_2: str):
    """Who was faster on clean laps, and by how many seconds per lap."""
    check_drivers(driver_1, driver_2)

    def build():
        laps = deps.storage.get_laps(event_id, [driver_1, driver_2])
        h2h = race_pace.head_to_head(laps, driver_1, driver_2)
        try:
            summary = race_pace.pace_summary(h2h, driver_1, driver_2)
        except ValueError as error:
            raise HTTPException(404, str(error))
        return {"event_id": event_id, **summary}

    return cached(f"race_pace:summary:{event_id}:{driver_1}:{driver_2}", build)


@router.get("/season/{season}")
def get_season_trend(season: int, driver_1: str, driver_2: str):
    """Gap (% of lap time) between two drivers at every race of a season."""
    check_drivers(driver_1, driver_2)

    def build():
        laps = deps.storage.get_season_laps(season, [driver_1, driver_2])
        if laps.empty:
            raise HTTPException(404, f"No {season} laps for {driver_1}/{driver_2}")
        gaps = race_pace.season_gaps(laps, driver_1, driver_2)
        logger.info("Season trend: season=%d, races=%d", season, len(gaps))
        return {"season": season, "races": df_to_records(gaps)}

    return cached(f"race_pace:season:{season}:{driver_1}:{driver_2}", build)
