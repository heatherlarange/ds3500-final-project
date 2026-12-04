"""F1-specific cleaning that runs around the MP1 pipeline.

MP1's validate_dataframe, process_data, and create_cleaning_report are reused
unchanged. This module adds the checks MP1 can't know about: primary keys,
tyre compound names, and impossible lap times.
"""

import logging

import pandas as pd

from .data_processor import create_cleaning_report, process_data
from .data_validator import validate_dataframe

logger = logging.getLogger(__name__)

# 2018 used extra compound names before Pirelli switched to SOFT/MEDIUM/HARD in 2019
VALID_COMPOUNDS = {
    "HYPERSOFT", "ULTRASOFT", "SUPERSOFT", "SOFT", "MEDIUM", "HARD", "SUPERHARD",
    "INTERMEDIATE", "WET",
}


def drop_missing_keys(df, key_columns):
    """Drop rows missing any primary-key value (SQLite would reject them)."""
    before = len(df)
    result = df.dropna(subset=key_columns)
    logger.debug("drop_missing_keys: %d -> %d rows", before, len(result))
    return result


def drop_duplicate_keys(df, key_columns):
    """Keep one row per primary key. MP1's remove_duplicates only catches exact copies."""
    before = len(df)
    result = df.drop_duplicates(subset=key_columns, keep="last")
    logger.debug("drop_duplicate_keys: %d -> %d rows", before, len(result))
    return result


def normalize_compounds(laps):
    """Uppercase compound names and set unknown ones (e.g. 'UNKNOWN', 'TEST_UNKNOWN') to NULL."""
    if "compound" not in laps.columns:
        return laps
    laps = laps.copy()
    compound = laps["compound"].astype("string").str.strip().str.upper()
    unknown = compound.notna() & ~compound.isin(VALID_COMPOUNDS)
    if unknown.any():
        logger.warning("Unknown compounds set to NULL: %s", sorted(compound[unknown].unique()))
    laps["compound"] = compound.where(~unknown)
    return laps


def blank_impossible_lap_times(laps, min_s, max_s):
    """Lap times outside [min_s, max_s] are timing errors: set them to NaN but keep the lap,
    because strategy still needs the lap's tyre and pit information."""
    laps = laps.copy()
    bad = laps["lap_time_s"].notna() & ~laps["lap_time_s"].between(min_s, max_s)
    laps.loc[bad, "lap_time_s"] = float("nan")
    logger.debug("blank_impossible_lap_times: %d lap times blanked", int(bad.sum()))
    return laps


def clean_table(df, table_name, config):
    """Run MP1 validation + processing plus the F1 checks on one table.

    config is the whole pipeline.yaml dict; table_name picks the section.
    Returns (cleaned_df, cleaning_report).
    """
    table_config = config[table_name]
    keys = table_config["key_columns"]
    validation = table_config["validation"]

    df_before = df.copy()

    # MP1, unchanged
    validated = validate_dataframe(df, validation["required_columns"], validation["numeric_columns"])
    processed = process_data(validated, table_config)

    # F1 additions
    processed = drop_missing_keys(processed, keys)
    processed = drop_duplicate_keys(processed, keys)
    if table_name == "laps":
        processed = normalize_compounds(processed)
        limits = table_config.get("lap_time_limits_s")
        if limits:
            processed = blank_impossible_lap_times(processed, *limits)

    report = create_cleaning_report(df_before, processed)
    logger.info("Cleaned %s: %d -> %d rows", table_name, report["rows_before"], report["rows_after"])
    return processed.reset_index(drop=True), report