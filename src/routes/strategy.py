"""API endpoints for pit-stop strategy analysis."""

import logging

from fastapi import APIRouter, HTTPException
from src import deps
from src.utils import df_to_records
from analysis.strategy import pit_stop_summary

router = APIRouter(
    prefix="/strategy",
    tags=["pit-stop strategy"]
)

logger = logging.getLogger(__name__)


def cached(key, build):
    """Retrieve a cached response or build a new one."""

    result = deps.cache.get(key)

    if result is not None:
        logger.info("Cache hit: %s", key)
        return result

    result = build()

    deps.cache.set(key, result)

    return result


@router.get("/{event_id}")
def get_strategy(event_id: int, driver_1: str, driver_2: str):
    """Compare pit-stop strategies between two drivers."""

    if driver_1 == driver_2:
        raise HTTPException(
            status_code=400,
            detail="Select two different drivers"
        )

    key = f"strategy:comparison:{event_id}:{driver_1}:{driver_2}"

    def build():

        # Retrieve race data from SQLite
        stints = deps.storage.get_event_rows(
            "stints", event_id
        )

        pit_stops = deps.storage.get_event_rows(
            "pit_stops", event_id
        )

        # Validate selected drivers
        drivers = deps.storage.get_drivers(event_id)

        available = drivers["driver_id"].tolist()

        if driver_1 not in available or driver_2 not in available:
            raise HTTPException(
                status_code=404,
                detail="Drivers not found for this race"
            )

        # Filter data for selected drivers
        selected = [driver_1, driver_2]

        stints = stints[
            stints["driver_id"].isin(selected)
        ]

        pit_stops = pit_stops[
            pit_stops["driver_id"].isin(selected)
        ]

        # Check that tire stint data exists for both drivers
        if not all(
            driver in stints["driver_id"].values
            for driver in selected
        ):
            raise HTTPException(
                status_code=404,
                detail="Tire stint data unavailable for selected drivers"
            )

        # Calculate pit-stop statistics
        summary = pit_stop_summary(pit_stops, selected)

        # Return JSON-compatible records
        return {
            "event_id": event_id,
            "stints": df_to_records(stints),
            "pit_stops": df_to_records(pit_stops),
            "summary": df_to_records(summary)
        }

    return cached(key, build)