"""Durable asynchronous image experiments, separate from the local request queue."""

from __future__ import annotations

import hashlib
import io
import json
import re
import threading

from app.api.contracts import RemoteBatch
from app.api.errors import WorkbenchError, classify_error
from app.experiments import Run
from app.models.spec import GenerationSpec
from app.references import resolve_references
from app.results import save_result
from app.storage.batches import REMOTE_TERMINAL, BatchStore
from app.storage.security import sanitize

MAX_RESULT_LINE_BYTES = 512 * 1024 * 1024
SAFE_TO_SUBMIT = {"prepared", "upload_failed", "create_failed"}


class _ResultStream(io.RawIOBase):
    """Process SDK chunks one JSONL record at a time without a raw Google cache."""

    def __init__(self, import_line):
        super().__init__()
        self.pending = bytearray()
        self.import_line = import_line

    def writable(self):
        return True

    def write(self, chunk):
        start = 0
        while start < len(chunk):
            pos = chunk.find(b"\n", start)
            end = pos + 1 if pos >= 0 else len(chunk)
            if len(self.pending) + end - start > MAX_RESULT_LINE_BYTES:
                raise WorkbenchError("batch_import", "A Batch result line exceeds the 512 MiB import limit.")
            self.pending.extend(chunk[start:end])
            start = end
            if pos >= 0:
                self.finish_record()
        return len(chunk)

    def finish_record(self):
        if self.pending:
            raw, self.pending = self.pending, bytearray()
            self.import_line(raw)


class BatchService:
    def __init__(self, workbench):
        self.wb = workbench
        self.store = BatchStore(workbench.repo)
        self.lock = threading.RLock()

    def _api(self, job=None):
        if self.wb.closing:
            raise ValueError("Workbench is shutting down. No new Batch API operations can start.")
        if not job:
            raise ValueError("Select a saved Batch job before connecting to its provider.")
        owner = job["provider_id"]
        key = self.wb.require_key(owner)
        return self.wb.providers[owner].batch_client(key, self.wb.config.settings, job["model"])

    def validate(self, runs):
        self.wb.validate_runs(runs, "batch")

    def reserve(self, plan):
        self.validate(plan.runs)
        return self.store.create(plan, self.wb.costs.data, self.wb.config.settings)

    def _folder(self, identity):
        self.store.job(identity)  # Must be a local record, not an arbitrary path.
        if not re.fullmatch("[a-f0-9]{32}", identity):
            raise ValueError("Invalid local Batch identifier.")
        folder = self.wb.config.data_dir / "batches" / identity
        if not folder.resolve().is_relative_to(self.wb.config.data_dir):
            raise ValueError("The Batch folder must be inside the library.")
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _accept(self, identity, remote: RemoteBatch):
        local = self.store.job(identity)
        provider = self.wb.providers[local["provider_id"]]
        provider.check_remote(local, remote)
        if not isinstance(remote.get("id"), str) or not re.fullmatch(provider.batch_id_pattern, remote["id"]):
            raise ValueError("Invalid provider Batch ID.")
        if not isinstance(remote.get("status"), str) or not remote["status"]:
            raise ValueError("Missing provider Batch status. Recover this job before taking further action.")
        if local["remote_id"] and remote["id"] != local["remote_id"]:
            raise ValueError("The remote Batch ID changed unexpectedly.")
        self.store.update(
            identity,
            remote_id=remote["id"],
            status=remote["status"],
            provider_json=remote,
            last_error_json=None,
        )
        self.store.request_states(identity, "batch_pending", attempts=1)
        self.store.reconcile_experiment(identity)
        return self.store.job(identity)

    def submit_one(self, identity, confirmed=False, cancel_event=None):
        with self.lock:
            job = self.store.job(identity)
            if job["remote_id"] or job["status"] not in SAFE_TO_SUBMIT:
                raise ValueError(
                    "This Batch cannot be resubmitted. Check status or recover its remote ID first."
                )
            self.store.check_budget(identity, self.wb.config.settings)
            if confirmed is not True:
                raise ValueError("Confirm the saved Batch cost before submitting or resuming uploads.")
            rows = self.store.requests(identity)
            provider = self.wb.providers[job["provider_id"]]
            runs = [
                Run(GenerationSpec.from_dict(r["spec"]), r["config_index"], r["sample_index"]) for r in rows
            ]
            self.validate(runs)
            for row, run in zip(rows, runs, strict=True):
                spec = run.spec
                if (
                    spec.provider != job["provider_id"]
                    or spec.model != job["model"]
                    or row["provider"] != spec.provider
                    or provider.batch_endpoint(spec.model, spec.operation) != job["endpoint"]
                ):
                    raise ValueError("Batch request does not match the saved provider, model and endpoint.")
                current = self.wb.costs.estimate(spec, self.wb.config.settings, "batch").to_dict()
                if current != row["estimate"]:
                    raise ValueError(
                        "Cost settings changed. Cancel this unsubmitted job and prepare a fresh preview."
                    )
            api = self._api(job)
            try:
                self.store.update(identity, status="uploading", last_error_json=None)
                references = dict(job["reference_files"])
                checked = {}
                path = self._folder(identity) / "input.jsonl"
                size = 0
                with path.open("wb") as target:
                    for row, run in zip(rows, runs, strict=True):
                        if cancel_event and cancel_event.is_set():
                            break
                        spec = run.spec
                        cap = self.wb.registry.get(spec.model)
                        inputs = resolve_references(self.wb.repo, spec, cap, cache=checked)
                        if provider.upload_references:
                            for ref in inputs:
                                if ref.identity not in references:
                                    references[ref.identity] = api.upload(ref.path, "vision")
                                    self.store.update(identity, reference_files_json=references)
                        payload = provider.batch_line(
                            spec,
                            [ref.path for ref in inputs],
                            references,
                            row["id"],
                            job["endpoint"],
                            self.wb.registry,
                        )
                        line = (
                            json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                            + b"\n"
                        )
                        if cap.get("max_payload_bytes") and len(line) > cap["max_payload_bytes"]:
                            raise ValueError(
                                "A request exceeds the encoded input limit. Use smaller references."
                            )
                        size += len(line)
                        if size > provider.max_batch_bytes:
                            raise ValueError("Batch JSONL exceeds the provider limit. Split this experiment.")
                        target.write(line)
                if cancel_event and cancel_event.is_set():
                    return self._cancel_local(identity)
                if not job["input_file_id"]:
                    input_id = api.upload(path, "batch")
                    self.store.update(identity, input_file_id=input_id)
                else:
                    input_id = job["input_file_id"]
                if cancel_event and cancel_event.is_set():
                    return self._cancel_local(identity)
                self.store.check_budget(identity, self.wb.config.settings)
                self.store.update(identity, status="submitting")
                # The budget check and durable state change can both wait on SQLite.
                if cancel_event and cancel_event.is_set():
                    return self._cancel_local(identity)
                remote = api.create(input_id, job["endpoint"], identity, job["experiment_id"])
                return self._accept(identity, remote)
            except Exception as exc:
                error = classify_error(exc)
                latest = self.store.job(identity)
                if latest["status"] == "submitting":
                    known_rejection = (
                        error.status_code is not None
                        and 400 <= error.status_code < 500
                        and error.status_code != 408
                    )
                    status = "create_failed" if known_rejection else "submission_unknown"
                    if not known_rejection:
                        self.store.request_states(identity, "batch_unknown", attempts=1)
                else:
                    status = "upload_failed"
                if isinstance(exc, ValueError):
                    error = WorkbenchError("validation", sanitize(str(exc)))
                self.store.update(identity, status=status, last_error_json=error.to_dict())
                self.store.reconcile_experiment(identity)
                raise ValueError(
                    f"Batch {status}: {error.message} Open Batch jobs to review; no automatic resubmission."
                ) from exc
            finally:
                api.close()

    def check(self, identity, remote_id=None):
        with self.lock:
            local = self.store.job(identity)
            provider = self.wb.providers[local["provider_id"]]
            api = self._api(local)
            try:
                remote_id = (remote_id or local["remote_id"] or "").strip()
                if remote_id:
                    if not re.fullmatch(provider.batch_id_pattern, remote_id):
                        raise ValueError("Invalid provider Batch ID.")
                    remote = api.retrieve(remote_id)
                elif local["status"] in {"submission_unknown", "submitting"}:
                    matches = api.find(identity)
                    if len(matches) != 1:
                        raise ValueError(
                            "No unique matching Batch found in the latest 1,000 jobs. Paste the remote ID from your provider. Do not resubmit an unknown job."
                        )
                    remote = matches[0]
                else:
                    raise ValueError(
                        "This job has not been submitted. Use Resume submission or cancel it locally."
                    )
                return self._accept(identity, remote)
            finally:
                api.close()

    def _cancel_local(self, identity):
        self.store.update(identity, status="cancelled", import_state="complete")
        self.store.request_states(identity, "cancelled", attempts=0, cost=0.0)
        self.store.reconcile_experiment(identity)
        return self.store.job(identity)

    def cancel(self, identity, *, local_only=False):
        with self.lock:
            job = self.store.job(identity)
            if local_only and (job["remote_id"] or job["status"] not in SAFE_TO_SUBMIT):
                return job
            if not job["remote_id"]:
                if job["status"] not in SAFE_TO_SUBMIT:
                    raise ValueError(
                        "Recover this job's remote ID before cancelling; its server outcome is unknown."
                    )
                return self._cancel_local(identity)
            if job["status"] in REMOTE_TERMINAL:
                return job
            api = self._api(job)
            try:
                provider = self.wb.providers[job["provider_id"]]
                if not re.fullmatch(provider.batch_id_pattern, job["remote_id"]):
                    raise ValueError("Invalid provider Batch ID.")
                return self._accept(identity, api.cancel(job["remote_id"]))
            finally:
                api.close()

    def _import_line(self, job, raw, expected):
        value = json.loads(raw)
        provider = self.wb.providers[job["provider_id"]]
        custom = value.get(provider.correlation_key) if isinstance(value, dict) else None
        if not isinstance(custom, str) or custom not in expected:
            raise ValueError(
                "Batch result contains an unknown request ID. No result was assigned by line order."
            )
        row = self.wb.repo.request(custom)
        digest = hashlib.sha256(raw.rstrip(b"\r\n")).hexdigest()
        if row["batch_result_sha256"]:
            if row["batch_result_sha256"] != digest:
                raise ValueError("Conflicting duplicate Batch response. Existing result preserved.")
            return
        spec = GenerationSpec.from_dict(row["spec"])
        if spec.provider != job["provider_id"] or spec.model != job["model"]:
            raise ValueError("Batch request and saved job refer to different providers or models.")
        result = provider.parse_batch(value)
        saved, error = save_result(self.wb, custom, spec, result, batch_job_id=job["id"])
        status = "succeeded"
        values = {}
        if error:
            status = "partial" if saved else "failed"
            if error.category == "moderation":
                status = "refused"
            if (
                error.code in {"batch_expired", "batch_cancelled"}
                and not saved
                and not result.body.get("usage")
            ):
                status = "expired" if error.code == "batch_expired" else "cancelled"
                values["calculated_cost"] = 0.0
        self.wb.repo.update_request(
            custom,
            status=status,
            error_json=error.to_dict() if error else None,
            batch_result_sha256=digest,
            **values,
        )

    def import_results(self, identity):
        with self.lock:
            local = self.store.job(identity)
            if local["import_state"] == "complete":
                return local
            job = self.check(identity)
            if job["status"] not in REMOTE_TERMINAL:
                raise ValueError(
                    "This Batch is still processing. Check again when it reaches a terminal status."
                )
            api = self._api(job)
            try:
                expected = {r["id"] for r in self.store.requests(identity)}
                provider = self.wb.providers[job["provider_id"]]
                first_error = None

                def process_record(raw):
                    nonlocal first_error
                    if raw.isspace():
                        return
                    try:
                        self._import_line(job, raw, expected)
                    except (ValueError, RecursionError) as problem:
                        # Never lose later valid items to one malformed line.
                        if first_error is None:
                            first_error = problem

                for kind in ("output", "error"):
                    file_id = (job["provider"] or {}).get(f"{kind}_file_id")
                    if not file_id:
                        continue
                    if not isinstance(file_id, str) or not re.fullmatch(provider.file_id_pattern, file_id):
                        raise ValueError("Invalid provider result-file identifier.")
                    if not provider.cache_batch_downloads:
                        with _ResultStream(process_record) as stream:
                            api.download(file_id, stream)
                            stream.finish_record()
                        continue
                    path = self._folder(identity) / f"{kind}-{file_id.rsplit('/', 1)[-1]}.jsonl"
                    if not path.exists():
                        api.download(file_id, path)
                    with path.open("rb") as source:
                        while raw := source.readline(MAX_RESULT_LINE_BYTES + 1):
                            if len(raw) > MAX_RESULT_LINE_BYTES:
                                raise ValueError(
                                    "A Batch result line exceeds the workbench's 512 MiB import limit."
                                )
                            process_record(raw)
                if first_error is not None:
                    raise first_error
                missing = [r for r in self.store.requests(identity) if not r["batch_result_sha256"]]
                if (
                    missing
                    and job["provider_id"] == "openai"
                    and job["status"] == "failed"
                    and not (job["provider"] or {}).get("output_file_id")
                    and not (job["provider"] or {}).get("error_file_id")
                ):
                    for row in missing:
                        error = WorkbenchError(
                            "batch_validation",
                            "OpenAI rejected the Batch input file before execution. See the saved Batch validation errors.",
                        )
                        self.wb.repo.update_request(
                            row["id"],
                            status="failed",
                            attempts=0,
                            calculated_cost=0.0,
                            error_json=error.to_dict(),
                            batch_result_sha256="not-executed",
                        )
                    missing = []
                if missing:
                    for row in missing:
                        self.wb.repo.update_request(row["id"], status="batch_unresolved")
                self.store.update(
                    identity, import_state="partial" if missing else "complete", last_error_json=None
                )
                self.store.reconcile_experiment(identity)
                self.wb.repo.export(job["experiment_id"])
                return self.store.job(identity)
            except Exception as exc:
                error = WorkbenchError(
                    "batch_import",
                    sanitize(str(exc))
                    if isinstance(exc, (ValueError, OSError, WorkbenchError))
                    else "Could not import Batch results. Existing originals and usage were preserved; retry import, not generation.",
                    uncertain=True,
                )
                self.store.update(identity, import_state="error", last_error_json=error.to_dict())
                raise ValueError(error.message) from exc
            finally:
                api.close()
