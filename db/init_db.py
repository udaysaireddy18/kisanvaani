"""Database initialization script for KisanVaani.

Creates SQLite tables defined in db.models.
Run as: python -m db.init_db  (from the kisanvaani/ directory)
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from sqlalchemy import create_engine, inspect

# Allow running as `python -m db.init_db` from the kisanvaani/ directory.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import DATABASE_URL  # noqa: E402
from db.models import Base  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger(__name__)


def get_engine(database_url: str = DATABASE_URL):
    """Create a SQLAlchemy engine for the configured database."""
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    return create_engine(database_url, echo=False, future=True, connect_args=connect_args)


def ensure_sqlite_dir(database_url: str) -> None:
    """Ensure the parent directory exists for a SQLite database URL."""
    if not database_url.startswith("sqlite:///"):
        return
    db_path = Path(database_url.replace("sqlite:///", "", 1))
    if not db_path.is_absolute():
        db_path = (PROJECT_ROOT / db_path).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True)
    logger.info("SQLite directory ready: %s", db_path.parent)


def init_db(database_url: str = DATABASE_URL) -> None:
    """Create all database tables if they do not exist."""
    try:
        ensure_sqlite_dir(database_url)
        engine = get_engine(database_url)
        Base.metadata.create_all(engine)
        _ensure_claim_columns(engine)
        table_names = inspect(engine).get_table_names()
        logger.info("Database initialized at %s", database_url)
        logger.info("Tables present: %s", ", ".join(sorted(table_names)) or "<none>")
    except Exception:
        logger.exception("Database initialization failed")
        raise


def _ensure_claim_columns(engine) -> None:
    """Lightweight SQLite migration for new Claim/Media columns."""
    from sqlalchemy import text
    inspector = inspect(engine)
    table_names = set(inspector.get_table_names())
    with engine.begin() as conn:
        if "claims" in table_names:
            existing = {col["name"] for col in inspector.get_columns("claims")}
            migrations = {
        "area_affected": "ALTER TABLE claims ADD COLUMN area_affected VARCHAR(32)",
        "weather_json": "ALTER TABLE claims ADD COLUMN weather_json JSON",
        "verification_json": "ALTER TABLE claims ADD COLUMN verification_json JSON",
        "duplicate_claim_ids": "ALTER TABLE claims ADD COLUMN duplicate_claim_ids JSON",
    }
            for name, sql in migrations.items():
                if name not in existing:
                    conn.execute(text(sql))
                    logger.info("Migrated claims table: added column %s", name)
        if "media" in table_names:
            existing = {col["name"] for col in inspector.get_columns("media")}
            migrations = {
                "sha256": "ALTER TABLE media ADD COLUMN sha256 VARCHAR(64)",
                "ahash": "ALTER TABLE media ADD COLUMN ahash VARCHAR(16)",
                "exif_captured_at": "ALTER TABLE media ADD COLUMN exif_captured_at VARCHAR(64)",
                "gps_lat": "ALTER TABLE media ADD COLUMN gps_lat FLOAT",
                "gps_lon": "ALTER TABLE media ADD COLUMN gps_lon FLOAT",
                "damage_label": "ALTER TABLE media ADD COLUMN damage_label VARCHAR(32)",
                "damage_confidence": "ALTER TABLE media ADD COLUMN damage_confidence FLOAT",
                "damage_reason": "ALTER TABLE media ADD COLUMN damage_reason VARCHAR(256)",
                "is_duplicate": "ALTER TABLE media ADD COLUMN is_duplicate INTEGER DEFAULT 0",
                "duplicate_of_media_id": "ALTER TABLE media ADD COLUMN duplicate_of_media_id INTEGER",
            }
            for name, sql in migrations.items():
                if name not in existing:
                    conn.execute(text(sql))
                    logger.info("Migrated media table: added column %s", name)


if __name__ == "__main__":
    init_db()
