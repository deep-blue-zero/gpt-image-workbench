"""Previously installed libraries and provider-scoped cost reservations, entirely offline."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from threading import Barrier
from uuid import uuid4

import pytest

from app.config import Settings
from app.costs import Estimate
from app.experiments import Run
from app.models.spec import GenerationSpec
from app.service import Plan
from app.storage import schema
from app.storage.batches import BatchStore
from app.storage.repository import BudgetError, Repository

OPENAI = GenerationSpec(prompt="A cup")
GOOGLE = GenerationSpec.for_google("A cup")
ESTIMATE = Estimate(0.1, 0.09, 1, 0, 10, "offline", "test")


def _plan(*specs):
    return Plan(
        uuid4().hex,
        "mixed comparison",
        tuple(Run(spec, index, 1) for index, spec in enumerate(specs, 1)),
        tuple(replace(ESTIMATE, processing_mode="batch") for _ in specs),
        "batch",
    )


def _reserve(repo, spec, budget, estimate=ESTIMATE):
    experiment = repo.create_experiment("standard", [])
    return repo.reserve(spec, estimate, {"version": "old"}, experiment, 1, 1, budget)


def _legacy_library(config, raw, version):
    """A pre-provider fixture, independent of current schema creation helpers."""
    folder = config.data_dir
    (folder / "images").mkdir(parents=True, exist_ok=True)
    image_id = uuid4().hex
    name = f"images/{image_id}.png"
    (folder / name).write_bytes(raw)
    path = folder / "workbench.sqlite3"
    db = sqlite3.connect(path)
    spec = {"model": OPENAI.model, "prompt": "日本語", "quality": "high", "moderation": "low"}
    try:
        db.executescript("""
            CREATE TABLE experiments(id TEXT PRIMARY KEY, name TEXT, created_at TEXT,
                status TEXT, plan_json TEXT);
            CREATE TABLE requests(id TEXT PRIMARY KEY, experiment_id TEXT REFERENCES experiments(id),
                config_index INTEGER, sample_index INTEGER, created_at TEXT, local_day TEXT,
                local_month TEXT, status TEXT, spec_json TEXT, estimate_json TEXT, pricing_json TEXT,
                estimated_cost REAL, calculated_cost REAL, response_json TEXT, error_json TEXT,
                api_request_id TEXT, attempts INTEGER DEFAULT 0, elapsed_seconds REAL, output_count INTEGER);
            CREATE TABLE images(id TEXT PRIMARY KEY, request_id TEXT REFERENCES requests(id),
                parent_image_id TEXT REFERENCES images(id), reference_ids_json TEXT, path TEXT UNIQUE,
                thumbnail_path TEXT, width INTEGER, height INTEGER, format TEXT, sha256 TEXT,
                byte_count INTEGER, created_at TEXT, kind TEXT, metadata_json TEXT);
            CREATE TABLE prompts(id TEXT PRIMARY KEY, name TEXT, text TEXT, created_at TEXT, kind TEXT);
            INSERT INTO prompts VALUES('p','saved','手紙','old','saved');
            INSERT INTO experiments VALUES('e','old','old','completed','[]');
        """)
        db.execute(
            """INSERT INTO requests VALUES('r','e',1,1,'old','2025-01-01','2025-01','succeeded',
            ?, '{}', '{"version":"old"}', 0.3, 0.2, '{"usage":{"input_tokens":3}}',
            NULL, 'old-id', 1, 0.3, 1)""",
            (json.dumps(spec),),
        )
        db.execute(
            """INSERT INTO images VALUES(?, 'r', NULL, '[]', ?, 'thumbnails/test.png', 48, 32,
                'png', ?, ?, 'old', 'generated', '{"saved":true}')""",
            (image_id, name, hashlib.sha256(raw).hexdigest(), len(raw)),
        )
        if version == 1:  # Also exercise the intermediate state of a partially updated v1 client.
            db.execute("ALTER TABLE requests ADD COLUMN processing_mode TEXT DEFAULT 'standard'")
        if version == 2:
            db.executescript("""
                ALTER TABLE requests ADD COLUMN processing_mode TEXT DEFAULT 'standard';
                ALTER TABLE requests ADD COLUMN batch_job_id TEXT;
                ALTER TABLE requests ADD COLUMN batch_result_sha256 TEXT;
                CREATE TABLE batch_jobs(id TEXT PRIMARY KEY, experiment_id TEXT REFERENCES experiments(id),
                    model TEXT, endpoint TEXT, status TEXT, remote_id TEXT UNIQUE, input_file_id TEXT,
                    reference_files_json TEXT, provider_json TEXT, last_error_json TEXT,
                    import_state TEXT, created_at TEXT, updated_at TEXT);
                INSERT INTO batch_jobs VALUES('j','e','gpt-image-2.5-sunburst','/v1/images/generations',
                    'completed','batch_old','file_old','{}','{"status":"completed"}',NULL,
                    'complete','old','old');
                UPDATE requests SET processing_mode='batch', batch_job_id='j', batch_result_sha256='digest';
            """)
        db.execute(f"PRAGMA user_version={version}")
        db.commit()
    finally:
        db.close()
    return path, image_id, spec


@pytest.mark.parametrize("version", [0, 1, 2])
def test_upgrade_installed_library_and_reopen(config, png_bytes, version):
    _, identity, spec = _legacy_library(config, png_bytes, version)
    repo = Repository(config.data_dir, config.timezone)
    assert repo.image_path(identity).read_bytes() == png_bytes
    image = repo.image(identity)
    assert image["mime_type"] == "image/png" and image["metadata"]["saved"]
    assert image["provider"] == image["request"]["provider"] == "openai"
    assert image["request"]["spec"] == spec
    assert image["request"]["pricing"] == {"version": "old"}
    assert image["request"]["response"]["usage"] == {"input_tokens": 3}
    assert repo.prompts()[0]["text"] == "手紙"
    if version == 2:
        job = BatchStore(repo).job("j")
        assert job["provider_id"] == "openai" and job["remote_id"] == "batch_old"
        assert job["provider"] == {"status": "completed"}
        assert repo.request("r")["batch_result_sha256"] == "digest"
    else:
        assert repo.request("r")["processing_mode"] == "standard"
    new_id = _reserve(repo, GOOGLE, None)
    with repo.connect() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == schema.SCHEMA_VERSION
        assert not list(db.execute("PRAGMA foreign_key_check"))
        db.execute("PRAGMA user_version=2")  # The previous launcher stamped v2 on every opening.
    restarted = Repository(config.data_dir, config.timezone)
    assert restarted.request(new_id)["provider"] == "google"
    assert restarted.request("r")["calculated_cost"] == 0.2
    assert restarted.images(provider="openai")[0]["id"] == identity


def test_migration_rolls_back_all_ddl_and_rejects_a_future_library(config, png_bytes, monkeypatch):
    path, _, _ = _legacy_library(config, png_bytes, 2)
    migrate = schema._add_providers

    def interrupted(db):
        migrate(db)
        raise sqlite3.OperationalError("interrupted migration")

    monkeypatch.setattr(schema, "_add_providers", interrupted)
    with pytest.raises(sqlite3.OperationalError, match="interrupted"):
        Repository(config.data_dir, config.timezone)
    db = sqlite3.connect(path)
    try:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2
        assert "provider" not in {col[1] for col in db.execute("PRAGMA table_info(requests)")}
        assert "provider_id" not in {col[1] for col in db.execute("PRAGMA table_info(batch_jobs)")}
        db.execute("PRAGMA user_version=999")
        db.commit()
        with pytest.raises(ValueError, match="newer version"):
            Repository(config.data_dir, config.timezone)
        assert db.execute("PRAGMA user_version").fetchone()[0] == 999
        assert db.execute("SELECT remote_id FROM batch_jobs").fetchone()[0] == "batch_old"
    finally:
        db.close()


def test_standard_and_batch_reservations_compete_across_connections(config, repo):
    budget = Settings(spending_guard=True, monthly_budget_usd=0.3, google_monthly_limit_usd=0.2)
    ready = Barrier(8)

    def reserve(index):
        other = Repository(config.data_dir, config.timezone)
        spec = GOOGLE if index % 2 else OPENAI
        ready.wait(timeout=20)
        try:
            if index < 4:
                BatchStore(other).create(_plan(spec), {}, budget)
            else:
                _reserve(other, spec, budget)
        except BudgetError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=8) as executor:
        assert sum(executor.map(reserve, range(8))) == 3
    assert len(repo.requests()) == 3
    assert sum(row["provider"] == "google" for row in repo.requests()) <= 2
    repo.recover_interrupted()
    with pytest.raises(BudgetError, match="combined"):
        _reserve(repo, OPENAI, budget)


def test_scoped_limits_unknown_costs_and_overruns(config, repo):
    limits = Settings(
        openai_monthly_limit_usd=0.1, google_monthly_limit_usd=0.2, google_credit_allowance_usd=0
    )
    google = _reserve(repo, GOOGLE, limits)
    repo.update_request(google, status="partial", estimated_cost=0.2)
    with pytest.raises(BudgetError, match="Google"):
        _reserve(repo, GOOGLE, limits)
    openai = _reserve(repo, OPENAI, limits)
    repo.update_request(openai, status="unknown")
    with pytest.raises(BudgetError, match="OpenAI"):
        repo.check_plan_budget(_plan(OPENAI), limits)
    repo.update_request(google, status="succeeded", calculated_cost=0.02)
    _reserve(repo, GOOGLE, limits)
    with pytest.raises(BudgetError, match="unresolved Google"):
        _reserve(repo, GOOGLE, limits, replace(ESTIMATE, usd=None))
    repo.update_request(openai, estimated_cost=None)
    repo.check_plan_budget(_plan(GOOGLE), replace(limits, google_monthly_limit_usd=0.3))
    with pytest.raises(BudgetError, match="unresolved combined"):
        repo.check_plan_budget(_plan(GOOGLE), Settings(spending_guard=True))


def test_mixed_batch_is_atomic_grouped_and_restart_safe(config, repo):
    plan = _plan(GOOGLE, OPENAI, GenerationSpec.for_google("Refine", reference_ids=("source",)), GOOGLE)
    store = BatchStore(repo)
    limits = Settings(google_monthly_limit_usd=0.2)
    with pytest.raises(BudgetError, match="Google"):
        store.create(plan, {}, limits)
    assert repo.batch_jobs() == repo.requests() == repo.experiments() == []
    exp = store.create(plan, {}, replace(limits, google_monthly_limit_usd=0.3))
    jobs = repo.batch_jobs(exp)
    assert len(jobs) == 3
    google_jobs = [job for job in jobs if job["provider_id"] == "google"]
    assert len(google_jobs) == 2
    assert all(j["endpoint"] == f"models/{GOOGLE.model}:batchGenerateContent" for j in google_jobs)
    job = next(j["id"] for j in google_jobs if len(store.requests(j["id"])) == 2)
    store.check_budget(job, 0.4)
    with pytest.raises(BudgetError, match="Google"):
        store.check_budget(job, limits)
    store.update(job, status="submitting")
    reopened = Repository(config.data_dir, config.timezone)
    reopened.recover_interrupted()
    assert store.job(job)["status"] == "submission_unknown"
    assert {row["status"] for row in store.requests(job)} == {"batch_unknown"}
    with pytest.raises(BudgetError):
        _reserve(repo, GOOGLE, 0.4)
    first = store.requests(job)[0]["id"]
    repo.update_request(first, status="succeeded", batch_result_sha256="digest", calculated_cost=0.07)
    store.request_states(job, "cancelled", cost=0.0)
    assert repo.request(first)["calculated_cost"] == 0.07
    assert repo.request(first)["status"] == "succeeded"
    assert store.requests(job)[1]["calculated_cost"] == 0.0


def test_prior_month_reservation_cannot_skip_an_active_guard(repo):
    store = BatchStore(repo)
    exp = store.create(_plan(GOOGLE), {}, None)
    job = repo.batch_jobs(exp)[0]["id"]
    with repo.connect() as db:
        db.execute("UPDATE requests SET local_month='2000-01'")
    store.check_budget(job, Settings(openai_monthly_limit_usd=0))
    with pytest.raises(BudgetError, match="another month"):
        store.check_budget(job, Settings(google_monthly_limit_usd=0.3))


def test_settings_save_serializes_replace_and_active_limits(config, monkeypatch):
    from pathlib import Path
    from threading import Event

    replaced = Event()
    resume = Event()
    second_writer = Event()
    replace_file = Path.replace

    def pause_after_first(path, target):
        result = replace_file(path, target)
        if target == config.settings_path and not replaced.is_set():
            replaced.set()
            assert resume.wait(10)
        return result

    monkeypatch.setattr(Path, "replace", pause_after_first)
    restricted = replace(config.settings, google_monthly_limit_usd=0)
    other = replace(config.settings, google_monthly_limit_usd=20)

    def save_other():
        second_writer.set()
        config.save_settings(other)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(config.save_settings, restricted)
        try:
            assert replaced.wait(10)
            second = pool.submit(save_other)
            assert second_writer.wait(10)
            with pytest.raises(TimeoutError):
                second.result(timeout=0.2)
        finally:
            resume.set()
        first.result(timeout=10)
        second.result(timeout=10)
    assert config.load_settings() == config.settings == other
