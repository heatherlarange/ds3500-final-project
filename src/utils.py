import logging

logger = logging.getLogger(__name__)


def setup_logging(verbose=False):
    """Configure logging for the pipeline and the API."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)-8s %(name)s - %(message)s",
        datefmt="%H:%M:%S",
        force=True,
    )


def df_to_records(df):
    """DataFrame -> list of dicts that FastAPI can send as JSON (NaN becomes None)."""
    return df.astype(object).where(df.notna(), None).to_dict(orient="records")