"""F1 Race Analysis API: shared endpoints + one router per feature (MP2/MP3 pattern).

Run:   python -m uvicorn main:app --reload
Docs:  http://127.0.0.1:8000/docs
"""

import logging

from fastapi import FastAPI, HTTPException

from data_pipeline import create_cleaning_report, process_data, validate_dataframe
from src import (
    CleaningReport,
    DriverInfo,
    EventInfo,
    HealthResponse,
    ProcessConfig,
    ProcessReport,
    df_to_records,
    log_requests,
    setup_logging,
)
from src import deps
from src.routes import degradation, race_pace, telemetry, strategy


setup_logging(verbose=True)
logger = logging.getLogger(__name__)

app = FastAPI(title="F1 Race Analysis API", version="1.0.0")
app.middleware("http")(log_requests)

# One router per feature. Uncomment each line once that file defines `router`.
app.include_router(race_pace.router)
# app.include_router(strategy.router)
app.include_router(degradation.router)
app.include_router(telemetry.router)
app.include_router(strategy.router)


@app.get("/health", response_model=HealthResponse)
def health_check():
    """Return the API status and how many races are in the database."""
    return HealthResponse(
        status="ok",
        version=app.version,
        events_loaded=deps.storage.count_rows("events"),
    )


@app.get("/seasons", response_model=list[int])
def list_seasons():
    """Seasons that have at least one race loaded."""
    return deps.storage.get_seasons()


@app.get("/seasons/{season}/events", response_model=list[EventInfo])
def list_events(season: int):
    """Races loaded for a season, in round order (for the race dropdown)."""
    return df_to_records(deps.storage.get_events(season))


@app.get("/events/{event_id}/drivers", response_model=list[DriverInfo])
def list_drivers(event_id: int):
    """Drivers in one race with their team, in finishing order (for driver dropdowns)."""
    drivers = deps.storage.get_drivers(event_id)
    if drivers.empty:
        raise HTTPException(status_code=404, detail=f"No results for event {event_id}")
    return df_to_records(drivers)


@app.get("/events/{event_id}/cleaning-report", response_model=list[CleaningReport])
def get_cleaning_report(event_id: int):
    """The MP1 cleaning report for each table the ETL loaded for this race."""
    reports = deps.storage.get_cleaning_reports(event_id)
    if reports.empty:
        raise HTTPException(status_code=404, detail=f"No cleaning report for event {event_id}")
    return df_to_records(reports)


@app.post("/events/{event_id}/process", response_model=ProcessReport)
def process_event_laps(event_id: int, config: ProcessConfig, save: bool = False):
    """Run the MP1 pipeline on one race's laps with a custom config (MP2/MP3 reuse).

    By default this is a preview: it returns the cleaning report and leaves the
    database alone. Pass ?save=true to replace the stored laps with the result.
    (Careful: saving with outliers enabled permanently removes safety car laps.)
    """
    laps = deps.storage.get_event_rows("laps", event_id)
    if laps.empty:
        logger.warning("No laps stored for event %d", event_id)
        raise HTTPException(status_code=404, detail=f"No laps for event {event_id}. Run the ETL first.")

    config_dict = config.model_dump()
    required_columns = config_dict["validation"]["required_columns"]
    numeric_columns = config_dict["validation"]["numeric_columns"]

    missing_numeric = [col for col in numeric_columns if col not in laps.columns]
    if missing_numeric:
        raise HTTPException(status_code=400,
                            detail=f"Numeric columns not found in laps: {missing_numeric}")

    try:
        validated = validate_dataframe(laps, required_columns, numeric_columns)
        processed = process_data(validated.copy(), config_dict)
        report = create_cleaning_report(validated, processed)
    except ValueError as error:
        logger.warning("Processing failed: %s", error)
        raise HTTPException(status_code=400, detail=str(error))

    if save:
        deps.storage.replace_event_rows("laps", event_id, processed)
        deps.storage.save_cleaning_report(event_id, "laps", report)
        deps.cache.invalidate()   # cached responses now describe old data

    logger.info("Processed laps: event=%d, %d -> %d rows, saved=%s",
                event_id, report["rows_before"], report["rows_after"], save)
    return {
        "event_id": event_id,
        "saved": save,
        "validation_rows_removed": len(laps) - len(validated),
        "cleaning_report": report,
    }
