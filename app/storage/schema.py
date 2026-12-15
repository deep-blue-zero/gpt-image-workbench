"""Incremental library migrations. Existing request and image payloads are never rewritten."""

from __future__ import annotations

import sqlite3

SCHEMA_VERSION = 3


def _create_library(db: sqlite3.Connection) -> None:
    db.execute("""CREATE TABLE IF NOT EXISTS experiments (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, created_at TEXT NOT NULL,
        status TEXT NOT NULL, plan_json TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS requests (
        id TEXT PRIMARY KEY, experiment_id TEXT REFERENCES experiments(id),
        config_index INTEGER, sample_index INTEGER, created_at TEXT NOT NULL,
        local_day TEXT NOT NULL, local_month TEXT NOT NULL, status TEXT NOT NULL,
        spec_json TEXT NOT NULL, estimate_json TEXT NOT NULL, pricing_json TEXT NOT NULL,
        estimated_cost REAL, calculated_cost REAL, response_json TEXT, error_json TEXT,
        api_request_id TEXT, attempts INTEGER NOT NULL DEFAULT 0,
        elapsed_seconds REAL, output_count INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS images (
        id TEXT PRIMARY KEY, request_id TEXT REFERENCES requests(id),
        parent_image_id TEXT REFERENCES images(id), reference_ids_json TEXT NOT NULL,
        path TEXT NOT NULL UNIQUE, thumbnail_path TEXT NOT NULL,
        width INTEGER NOT NULL, height INTEGER NOT NULL, format TEXT NOT NULL,
        sha256 TEXT NOT NULL, byte_count INTEGER NOT NULL,
        created_at TEXT NOT NULL, kind TEXT NOT NULL, metadata_json TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS images_request ON images(request_id)")
    db.execute("CREATE INDEX IF NOT EXISTS requests_experiment ON requests(experiment_id)")
    db.execute("""CREATE TABLE IF NOT EXISTS prompts (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, text TEXT NOT NULL,
        created_at TEXT NOT NULL, kind TEXT NOT NULL)""")


def _add_batches(db: sqlite3.Connection) -> None:
    # A v1 client could stop after its ALTERs but before setting user_version to 2.
    columns = {row[1] for row in db.execute("PRAGMA table_info(requests)")}
    for name, declaration in {
        "processing_mode": "TEXT NOT NULL DEFAULT 'standard'",
        "batch_job_id": "TEXT",
        "batch_result_sha256": "TEXT",
    }.items():
        if name not in columns:
            db.execute(f"ALTER TABLE requests ADD COLUMN {name} {declaration}")
    db.execute("""CREATE TABLE IF NOT EXISTS batch_jobs (
        id TEXT PRIMARY KEY, experiment_id TEXT NOT NULL REFERENCES experiments(id),
        model TEXT NOT NULL, endpoint TEXT NOT NULL, status TEXT NOT NULL,
        remote_id TEXT UNIQUE, input_file_id TEXT,
        reference_files_json TEXT NOT NULL DEFAULT '{}', provider_json TEXT,
        last_error_json TEXT, import_state TEXT NOT NULL DEFAULT 'pending',
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS requests_batch ON requests(batch_job_id)")


def _add_providers(db: sqlite3.Connection) -> None:
    # Older launchers reset user_version to 2 on every open, even after migration.
    if "provider" not in {row[1] for row in db.execute("PRAGMA table_info(requests)")}:
        db.execute("ALTER TABLE requests ADD COLUMN provider TEXT NOT NULL DEFAULT 'openai'")
    # Batch rows already expose the saved remote response under the name 'provider'.
    if "provider_id" not in {row[1] for row in db.execute("PRAGMA table_info(batch_jobs)")}:
        db.execute("ALTER TABLE batch_jobs ADD COLUMN provider_id TEXT NOT NULL DEFAULT 'openai'")
    db.execute("CREATE INDEX IF NOT EXISTS requests_month_provider ON requests(local_month, provider)")
    db.execute("CREATE INDEX IF NOT EXISTS images_content ON images(sha256, created_at)")


def migrate(db: sqlite3.Connection) -> None:
    """Run within the caller's transaction context, including every schema change."""
    if db.execute("PRAGMA user_version").fetchone()[0] > SCHEMA_VERSION:
        raise ValueError("This library requires a newer version of GPT Image Workbench.")
    db.execute("PRAGMA journal_mode=WAL")
    # Re-read after taking the writer lock in case another opener just migrated.
    db.execute("BEGIN IMMEDIATE")
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= SCHEMA_VERSION:
        raise ValueError("Unsupported library version. Open this library with a compatible Workbench.")
    if version < 1:
        _create_library(db)
    if version < 2:
        _add_batches(db)
    if version < 3:
        _add_providers(db)
    if version < SCHEMA_VERSION:
        db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")
