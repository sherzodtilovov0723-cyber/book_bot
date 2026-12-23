from sqlalchemy import inspect
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

from config import config
from database.models import Base

engine = create_async_engine(config.DATABASE_URL, echo=False)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)


async def init_db() -> None:
    """Jadvallarni yaratish (dastlabki ishga tushirishda chaqiriladi)."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_migrate_catalog_columns)


def _migrate_catalog_columns(connection) -> None:
    """Apply nullable additions to legacy databases after creating new tables."""
    dialect = connection.dialect.name
    if dialect not in {"sqlite", "postgresql"}:
        raise RuntimeError(f"Unsupported database dialect for catalog migration: {dialect}")
    tables = {
        "programs": ((
            "subject_id",
            "INTEGER REFERENCES subjects(id) ON DELETE SET NULL",
        ),),
        "channels": ((
            "has_protected_content",
            "BOOLEAN NOT NULL DEFAULT FALSE",
        ),),
        "raw_contents": (
            ("title", "VARCHAR(500)"),
            ("description", "TEXT"),
            ("extracted_text", "TEXT"),
            ("link_contexts", "JSON NOT NULL DEFAULT '[]'"),
            ("language_code", "VARCHAR(10) NOT NULL DEFAULT 'unknown'"),
            ("subject_category", "VARCHAR(100) NOT NULL DEFAULT 'Uncategorized'"),
            ("is_classified", "BOOLEAN NOT NULL DEFAULT FALSE"),
        ),
        "book_translations": (
            ("source_raw_content_id", "INTEGER REFERENCES raw_contents(id) ON DELETE SET NULL"),
        ),
        "library_book_metadata": (
            ("search_text", "TEXT NOT NULL DEFAULT ''"),
        ),
        "categorized_contents": ((
            "language_code",
            "VARCHAR(10) NOT NULL DEFAULT 'uz_latn'",
        ),),
    }
    inspector = inspect(connection)
    existing_tables = set(inspector.get_table_names())
    for table_name, additions in tables.items():
        if table_name not in existing_tables:
            continue
        columns = {
            column["name"] for column in inspector.get_columns(table_name)
        }
        for column_name, definition in additions:
            if column_name in columns:
                continue
            if dialect == "postgresql":
                connection.exec_driver_sql(
                    f"ALTER TABLE {table_name} ADD COLUMN IF NOT EXISTS "
                    f"{column_name} {definition}"
                )
            else:
                connection.exec_driver_sql(
                    f"ALTER TABLE {table_name} ADD COLUMN {column_name} {definition}"
                )
    if "channels" in inspect(connection).get_table_names():
        channel_columns = {
            column["name"] for column in inspect(connection).get_columns("channels")
        }
        if "history_cursor" in channel_columns:
            connection.exec_driver_sql(
                "ALTER TABLE channels DROP COLUMN history_cursor"
            )
    if "book_translations" in inspector.get_table_names():
        if dialect == "postgresql":
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uq_book_translations_source_raw_content "
                "ON book_translations (source_raw_content_id)"
            )
    if "categorized_contents" in inspector.get_table_names():
        program_column = next(
            column
            for column in inspect(connection).get_columns("categorized_contents")
            if column["name"] == "program_id"
        )
        if not program_column["nullable"]:
            if dialect == "postgresql":
                connection.exec_driver_sql(
                    "ALTER TABLE categorized_contents "
                    "ALTER COLUMN program_id DROP NOT NULL"
                )
            else:
                connection.exec_driver_sql(
                    "CREATE TABLE categorized_contents_new ("
                    "id INTEGER NOT NULL PRIMARY KEY, "
                    "raw_content_id INTEGER NOT NULL, "
                    "direction_id INTEGER NOT NULL, "
                    "subject_id INTEGER NOT NULL, "
                    "program_id INTEGER NULL, "
                    "language_code VARCHAR(10) NOT NULL DEFAULT 'uz_latn', "
                    "categorized_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP, "
                    "FOREIGN KEY(raw_content_id) REFERENCES raw_contents(id) "
                    "ON DELETE CASCADE, "
                    "FOREIGN KEY(direction_id) REFERENCES directions(id) "
                    "ON DELETE RESTRICT, "
                    "FOREIGN KEY(subject_id) REFERENCES subjects(id) "
                    "ON DELETE RESTRICT, "
                    "FOREIGN KEY(program_id) REFERENCES programs(id) "
                    "ON DELETE RESTRICT)"
                )
                connection.exec_driver_sql(
                    "INSERT INTO categorized_contents_new "
                    "(id, raw_content_id, direction_id, subject_id, program_id, "
                    "language_code, categorized_at) "
                    "SELECT id, raw_content_id, direction_id, subject_id, program_id, "
                    "language_code, categorized_at FROM categorized_contents"
                )
                connection.exec_driver_sql("DROP TABLE categorized_contents")
                connection.exec_driver_sql(
                    "ALTER TABLE categorized_contents_new "
                    "RENAME TO categorized_contents"
                )
                connection.exec_driver_sql(
                    "CREATE INDEX ix_categorized_contents_direction_id "
                    "ON categorized_contents (direction_id)"
                )
                connection.exec_driver_sql(
                    "CREATE INDEX ix_categorized_contents_program_id "
                    "ON categorized_contents (program_id)"
                )
                connection.exec_driver_sql(
                    "CREATE UNIQUE INDEX ix_categorized_contents_raw_content_id "
                    "ON categorized_contents (raw_content_id)"
                )
                connection.exec_driver_sql(
                    "CREATE INDEX ix_categorized_contents_subject_id "
                    "ON categorized_contents (subject_id)"
                )
        else:
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS "
                "uq_book_translations_source_raw_content "
                "ON book_translations (source_raw_content_id)"
            )
