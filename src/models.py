from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    version: str
    events_loaded: int


class EventInfo(BaseModel):
    event_id: int
    season: int
    round: int
    event_name: str
    circuit_name: str | None = None
    country: str | None = None
    event_date: str | None = None


class DriverInfo(BaseModel):
    driver_id: str
    code: str | None = None
    name: str | None = None
    team_id: str
    team_name: str | None = None
    team_color: str | None = None


class CleaningReport(BaseModel):
    event_id: int
    table_name: str
    rows_before: int
    rows_after: int
    rows_removed: int
    columns_before: int
    columns_after: int
    columns_removed: int
    created_at: str | None = None


# ---- MP2/MP3 processing config, unchanged ----

class ValidationSettings(BaseModel):
    required_columns: list[str] = Field(default_factory=list)
    numeric_columns: list[str] = Field(default_factory=list)


class MissingSettings(BaseModel):
    enabled: bool = True
    axis: str = "rows"


class OutlierSettings(BaseModel):
    enabled: bool = False
    columns: list[str] = Field(default_factory=list)
    method: str = "iqr"
    threshold: float = 1.5


class ProcessingSettings(BaseModel):
    remove_duplicates: bool = True
    missing: MissingSettings = Field(default_factory=MissingSettings)
    outliers: OutlierSettings = Field(default_factory=OutlierSettings)


class ProcessConfig(BaseModel):
    validation: ValidationSettings = Field(default_factory=ValidationSettings)
    processing: ProcessingSettings = Field(default_factory=ProcessingSettings)


class ProcessReport(BaseModel):
    event_id: int
    saved: bool
    validation_rows_removed: int
    cleaning_report: dict