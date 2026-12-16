from __future__ import annotations

import json
import logging
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.costs import Estimate
from app.models.spec import GenerationSpec
from app.processing.images import inspect_bytes, thumbnail
from app.processing.portable import matches_portable_record, portable_png, portable_record
from app.storage.budget import Budget, check_budget
from app.storage.budget import BudgetError as BudgetError
from app.storage.exports import write_experiment
from app.storage.schema import migrate
from app.storage.security import sanitize

logger = logging.getLogger("workbench")


def uid() -> str:
    return uuid4().hex


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def dump(value: Any) -> str:
    return json.dumps(sanitize(value), ensure_ascii=False, separators=(",", ":"))


class Repository:
    def __init__(self, root: Path, tz: ZoneInfo):
        self.root, self.tz = root.resolve(), tz
        self.db_path = self.root / "workbench.sqlite3"
        for folder in ("images", "thumbnails", "experiments", "previews"):
            (self.root / folder).mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            migrate(db)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def create_experiment(self, name: str, plan: list[dict[str, Any]]) -> str:
        identity = uid()
        with self.connect() as db:
            db.execute(
                "INSERT INTO experiments VALUES (?,?,?,?,?)",
                (identity, sanitize(name), now(), "queued", dump(plan)),
            )
        return identity

    def set_experiment_status(self, identity: str, status: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE experiments SET status=? WHERE id=?", (status, identity))

    def check_plan_budget(self, plan, settings: Budget) -> None:
        """Preview the entire Standard plan, then recheck atomically on every reservation."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            check_budget(
                db,
                datetime.now(self.tz).strftime("%Y-%m"),
                settings,
                ((run.spec.provider, est.usd) for run, est in zip(plan.runs, plan.estimates, strict=True)),
            )

    def reserve(
        self,
        spec: GenerationSpec,
        estimate: Estimate,
        pricing: dict,
        experiment_id: str,
        config_index: int,
        sample_index: int,
        budget: Budget,
    ) -> str:
        identity = uid()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            local = datetime.now(self.tz)
            check_budget(db, local.strftime("%Y-%m"), budget, [(spec.provider, estimate.usd)])
            db.execute(
                """INSERT INTO requests
                (id,experiment_id,config_index,sample_index,created_at,local_day,local_month,status,
                 spec_json,estimate_json,pricing_json,estimated_cost,provider) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    identity,
                    experiment_id,
                    config_index,
                    sample_index,
                    now(),
                    local.strftime("%Y-%m-%d"),
                    local.strftime("%Y-%m"),
                    "reserved",
                    dump(spec.to_dict()),
                    dump(estimate.to_dict()),
                    dump(pricing),
                    estimate.usd,
                    spec.provider,
                ),
            )
        return identity

    def update_request(self, identity: str, **values: Any) -> None:
        allowed = {
            "status",
            "estimated_cost",
            "calculated_cost",
            "response_json",
            "error_json",
            "api_request_id",
            "attempts",
            "elapsed_seconds",
            "output_count",
            "batch_result_sha256",
        }
        if not values.keys() <= allowed:
            raise ValueError("Invalid request update.")
        values = {k: dump(v) if k.endswith("_json") else sanitize(v) for k, v in values.items()}
        with self.connect() as db:
            db.execute(
                f"UPDATE requests SET {','.join(k + '=?' for k in values)} WHERE id=?",
                (*values.values(), identity),
            )

    def recover_interrupted(self) -> None:
        """Called only while holding the single-instance lock. Never replay requests."""
        with self.connect() as db:
            db.execute(
                "UPDATE requests SET status='interrupted' WHERE processing_mode='standard' AND status IN ('reserved','submitted')"
            )
            db.execute("UPDATE experiments SET status='interrupted' WHERE status IN ('queued','running')")
            db.execute(
                "UPDATE requests SET status='batch_unknown' WHERE batch_job_id IN (SELECT id FROM batch_jobs WHERE status='submitting')"
            )
            db.execute("UPDATE batch_jobs SET status='submission_unknown' WHERE status='submitting'")
            db.execute("UPDATE batch_jobs SET status='upload_failed' WHERE status='uploading'")

    def request(self, identity: str) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (identity,)).fetchone()
        if not row:
            raise ValueError("Request not found.")
        return self._unpack(dict(row))

    @staticmethod
    def _unpack(row: dict[str, Any]) -> dict[str, Any]:
        for key in list(row):
            if key.endswith("_json"):
                row[key[:-5]] = json.loads(row.pop(key) or "null")
        return row

    def requests(self, experiment_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM requests"
                + (" WHERE experiment_id=?" if experiment_id else "")
                + " ORDER BY created_at DESC",
                (experiment_id,) if experiment_id else (),
            ).fetchall()
        return [self._unpack(dict(row)) for row in rows]

    def experiments(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [
                self._unpack(dict(row))
                for row in db.execute("SELECT * FROM experiments ORDER BY created_at DESC")
            ]

    def save_image(
        self,
        raw: bytes,
        *,
        request_id: str | None = None,
        references: tuple[str, ...] = (),
        kind: str = "generated",
        metadata: dict | None = None,
        identity: str | None = None,
    ) -> str:
        info = inspect_bytes(raw)
        supplied_identity = identity is not None
        identity = identity or uid()
        if not re.fullmatch(r"[0-9a-f]{32}", identity):
            raise ValueError("Invalid image identity.")
        if supplied_identity:
            with self.connect() as db:
                existing = db.execute("SELECT * FROM images WHERE id=?", (identity,)).fetchone()
            if existing:
                if existing["sha256"] != info.sha256 or existing["request_id"] != request_id:
                    raise ValueError("Conflicting content for an already imported batch image.")
                if self.image_path(identity).read_bytes() != raw:
                    raise ValueError("Saved batch image has changed; import stopped.")
                with self.connect() as db:
                    self._sync_output_count(db, request_id)
                self._prepare_portable(identity, request_id)
                return identity
        path = Path("images") / f"{identity}.{info.format}"
        thumb = Path("thumbnails") / f"{identity}.png"
        # Exclusive creation and UUID filenames guarantee source files are never replaced.
        if supplied_identity and (self.root / path).exists():
            if (self.root / path).read_bytes() != raw:
                raise ValueError("Incomplete batch image conflicts with the provider result.")
        else:
            if supplied_identity:
                temporary = (self.root / path).with_suffix(".part")
                temporary.write_bytes(raw)
                temporary.replace(self.root / path)
            else:
                with (self.root / path).open("xb") as target:
                    target.write(raw)
        with self.connect() as db:
            db.execute(
                "INSERT INTO images VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    identity,
                    request_id,
                    references[0] if references else None,
                    dump(references),
                    path.as_posix(),
                    thumb.as_posix(),
                    info.width,
                    info.height,
                    info.format,
                    info.sha256,
                    info.byte_count,
                    now(),
                    kind,
                    dump(metadata or {}),
                ),
            )
            self._sync_output_count(db, request_id)
        # Neither derived file should prevent access to the paid original or its lineage.
        try:
            preview = thumbnail(raw)
            with (self.root / thumb).open("wb" if supplied_identity else "xb") as target:
                target.write(preview)
        except (OSError, ValueError):
            logger.warning("thumbnail_failed", extra={"request_id": request_id})
        self._prepare_portable(identity, request_id)
        return identity

    @staticmethod
    def _sync_output_count(db: sqlite3.Connection, request_id: str | None) -> None:
        if request_id:
            db.execute(
                """UPDATE requests SET output_count=(
                    SELECT COUNT(*) FROM images WHERE request_id=?
                ) WHERE id=?""",
                (request_id, request_id),
            )

    def _prepare_portable(self, identity: str, request_id: str | None) -> None:
        if request_id:
            try:
                self.portable_image_path(identity)
            except (ValueError, OSError, KeyError, TypeError):
                # A secondary export failure must not discard or misclassify a paid result.
                # Gallery can retry the export; the original and its request are already saved.
                logger.warning(
                    "portable_export_failed",
                    extra={"request_id": request_id, "error_type": "portable_export"},
                )

    def portable_image_path(self, identity: str) -> Path:
        record = self.image(identity)
        payload = portable_record(record)
        folder = self.root / "portable"
        folder.mkdir(parents=True, exist_ok=True)
        if not re.fullmatch(r"[0-9a-f]{32}", identity):
            raise ValueError("Invalid image identity.")
        path = folder / f"{identity}-with-settings.png"
        if path.is_file():
            from PIL import Image

            try:
                with Image.open(path) as existing:
                    if matches_portable_record(
                        json.loads(existing.info.get("gpt_image_workbench", "null")), payload
                    ):
                        return path
            except (ValueError, OSError, RecursionError):
                pass
        raw = self.image_path(identity).read_bytes()
        output = portable_png(raw, record)
        temporary = folder / f"{identity}-{uid()}.part"
        try:
            with temporary.open("xb") as target:
                target.write(output)
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)
        return path

    def import_image(self, path: Path, raw: bytes) -> str:
        digest = inspect_bytes(raw).sha256
        with self.connect() as db:
            found = db.execute(
                """SELECT id FROM images WHERE sha256=?
                   ORDER BY (request_id IS NOT NULL) DESC, created_at DESC LIMIT 1""",
                (digest,),
            ).fetchone()
        if found:
            return found[0]
        return self.save_image(raw, kind="source", metadata={"original_filename": path.name})

    def image(self, identity: str) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute(
                """SELECT i.*, r.provider, 'image/' || i.format AS mime_type
                   FROM images i LEFT JOIN requests r ON r.id=i.request_id WHERE i.id=?""",
                (identity,),
            ).fetchone()
        if not row:
            raise ValueError("Image not found. Refresh the gallery.")
        result = self._unpack(dict(row))
        if result["request_id"]:
            result["request"] = self.request(result["request_id"])
        return result

    def generated_image_by_hash(self, digest: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT id FROM images WHERE sha256=? AND request_id IS NOT NULL ORDER BY created_at DESC LIMIT 1",
                (digest,),
            ).fetchone()
        return self.image(row["id"]) if row else None

    def image_path(self, identity: str, *, thumb: bool = False) -> Path:
        record = self.image(identity)
        path = (self.root / record["thumbnail_path" if thumb else "path"]).resolve()
        expected = self.root / ("thumbnails" if thumb else "images")
        if not path.is_relative_to(expected):
            raise ValueError("Stored image is outside the image directory.")
        if thumb and (not path.is_file() or not path.stat().st_size):
            # A crash or disk error generating the preview must not break the gallery.
            return self.image_path(identity)
        if not path.is_file():
            raise ValueError("Stored image is missing or outside the data directory.")
        return path

    def images(
        self,
        *,
        provider: str = "",
        model: str = "",
        quality: str = "",
        experiment: str = "",
        day: str = "",
        dimensions: str = "",
        sort: str = "Newest",
    ) -> list[dict[str, Any]]:
        sql = """SELECT i.*, r.spec_json, r.experiment_id, r.provider, 'image/' || i.format AS mime_type
                 FROM images i LEFT JOIN requests r ON r.id=i.request_id WHERE 1=1"""
        params: list[Any] = []
        for clause, value in (
            ("r.provider=?", provider),
            ("json_extract(r.spec_json,'$.model')=?", model),
            ("json_extract(r.spec_json,'$.quality')=?", quality),
            ("r.experiment_id=?", experiment),
            ("r.local_day=?", day),
            ("CAST(i.width AS TEXT)||'x'||CAST(i.height AS TEXT)=?", dimensions),
        ):
            if value:
                sql += " AND " + clause
                params.append(value)
        sorts = {
            "Newest": "i.created_at DESC",
            "Oldest": "i.created_at ASC",
            "Largest": "i.width*i.height DESC",
        }
        sql += " ORDER BY " + sorts.get(sort, sorts["Newest"])
        with self.connect() as db:
            return [self._unpack(dict(row)) for row in db.execute(sql, params)]

    def save_prompt(self, name: str, text: str, kind: str = "saved") -> str:
        if not text.strip():
            raise ValueError("Enter a prompt first.")
        identity = uid()
        with self.connect() as db:
            db.execute(
                "INSERT INTO prompts VALUES (?,?,?,?,?)",
                (identity, sanitize(name or "Untitled"), sanitize(text), now(), kind),
            )
        return identity

    def prompts(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [
                dict(row) for row in db.execute("SELECT * FROM prompts ORDER BY created_at DESC LIMIT 500")
            ]

    def export(self, experiment_id: str) -> tuple[Path, Path]:
        # A single SQLite snapshot avoids mixing stages of a running experiment.
        with self.connect() as db:
            db.execute("BEGIN")
            experiment = db.execute("SELECT * FROM experiments WHERE id=?", (experiment_id,)).fetchone()
            if not experiment or not re.fullmatch(r"[A-Za-z0-9_-]+", experiment_id):
                raise ValueError("Choose an experiment.")
            data = {"experiment": self._unpack(dict(experiment))}
            for key, query in (
                (
                    "requests",
                    "SELECT * FROM requests WHERE experiment_id=? ORDER BY config_index, sample_index",
                ),
                ("batch_jobs", "SELECT * FROM batch_jobs WHERE experiment_id=? ORDER BY created_at, id"),
                (
                    "images",
                    """SELECT i.*, r.provider, 'image/' || i.format AS mime_type
                       FROM images i JOIN requests r ON r.id=i.request_id
                       WHERE r.experiment_id=? ORDER BY i.created_at, i.rowid""",
                ),
            ):
                data[key] = [self._unpack(dict(row)) for row in db.execute(query, (experiment_id,))]
        return write_experiment(self.root / "experiments" / experiment_id, data)

    def batch_jobs(self, experiment_id: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT * FROM batch_jobs"
                + (" WHERE experiment_id=?" if experiment_id else "")
                + " ORDER BY created_at DESC, id",
                (experiment_id,) if experiment_id else (),
            ).fetchall()
        return [self._unpack(dict(row)) for row in rows]
