from __future__ import annotations

import argparse
import asyncio
import logging
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy.engine import make_url

from config import config
from database.engine import async_session, engine, _migrate_catalog_columns
from database.models import Base
from services.mechanics_catalog import seed_mechanics_catalog

logger = logging.getLogger(__name__)


def _sqlite_database_path() -> Path:
    url = make_url(config.DATABASE_URL)
    if not url.drivername.startswith("sqlite"):
        raise RuntimeError(
            "Database rebuild is limited to the configured local SQLite database."
        )
    if url.database in {None, "", ":memory:"}:
        raise RuntimeError(
            "Database rebuild requires a file-backed SQLite database."
        )
    path = Path(url.database)
    return path.resolve() if path.is_absolute() else (Path.cwd() / path).resolve()


def _backup_database(path: Path) -> Path | None:
    if not path.is_file() or path.stat().st_size == 0:
        return None
    backup_directory = Path.home() / ".book_bot" / "backups"
    backup_directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_path = backup_directory / f"{path.stem}_before_rebuild_{timestamp}.sqlite3"
    source = sqlite3.connect(path)
    destination = sqlite3.connect(backup_path)
    try:
        source.backup(destination)
    except Exception:
        destination.close()
        source.close()
        backup_path.unlink(missing_ok=True)
        raise
    destination.close()
    source.close()
    return backup_path


async def rebuild_database() -> tuple[int, Path | None]:
    path = _sqlite_database_path()
    backup_path = _backup_database(path)
    await engine.dispose()
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
        await connection.run_sync(_migrate_catalog_columns)
    async with async_session() as session:
        sections = await seed_mechanics_catalog(session)
        await session.commit()
    return len(sections), backup_path


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Back up and recreate the local Book Bot SQLite database."
    )
    parser.add_argument(
        "--confirm-reset",
        action="store_true",
        help="Confirm that all data in the configured local SQLite database will be removed.",
    )
    args = parser.parse_args()
    if not args.confirm_reset:
        parser.error("This operation deletes all current database data. Pass --confirm-reset.")

    logging.basicConfig(level=logging.INFO)
    sections, backup_path = asyncio.run(rebuild_database())
    print(f"Database recreated with {sections} mechanics sections.")
    if backup_path is not None:
        print(f"Previous database backup: {backup_path}")


if __name__ == "__main__":
    main()
