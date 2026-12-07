from typing import Literal
from fastapi import APIRouter, HTTPException
from analysis.telemetry import prepare_driver_traces
from src import deps
from src.utils import df_to_records

router = APIRouter(prefix="/telemetry", tags=["circuit telemetry"])


@router.get("/sessions")
def list_sessions():
    """Return the sessions that can be selected on the circuit page."""
    return df_to_records(deps.storage.get_ferrari_telemetry_sessions())


@router.get("/{event_id}/traces")
def get_traces(event_id: int, session_type: Literal["Q", "R"] = "Q"):
    """Return the available Ferrari traces for one event and session."""
    key = f"telemetry:ferrari:{event_id}:{session_type}"
    cached = deps.cache.get(key)
    if cached is not None:
        return cached

    samples = deps.storage.get_ferrari_telemetry(event_id, session_type)
    traces = prepare_driver_traces(samples)
    if not traces:
        raise HTTPException(
            status_code=404,
            detail=f"No usable Ferrari telemetry for event {event_id}, session {session_type}.",
        )

    result = {
        "event_id": event_id,
        "session_type": session_type,
        "drivers": [{**trace, "samples": df_to_records(trace["samples"])} for trace in traces],
    }
    deps.cache.set(key, result)
    return result
