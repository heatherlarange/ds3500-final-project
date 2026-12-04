import sqlite3
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = PROJECT_ROOT / "etl" / "schema.sql"
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "f1.db"


def get_connection(db_path=DEFAULT_DB_PATH):
    """Return a fresh connection with rows accessible by column name."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    # SQLite ignores REFERENCES rules unless this is turned on for each connection
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_database(db_path=DEFAULT_DB_PATH, schema_path=SCHEMA_PATH):
    """Create every table in etl/schema.sql (safe to run again: IF NOT EXISTS)."""
    connection = get_connection(db_path)
    try:
        connection.executescript(Path(schema_path).read_text(encoding="utf-8"))
        connection.commit()
    finally:
        connection.close()