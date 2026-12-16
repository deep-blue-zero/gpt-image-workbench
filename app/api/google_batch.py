"""Official Gemini Batch and Files adapters. No fallback to synchronous generation."""

from __future__ import annotations

import io
import re
from contextlib import contextmanager
from itertools import islice
from pathlib import Path

from google.genai.errors import APIError

from app.api.contracts import APIResult
from app.api.errors import WorkbenchError
from app.api.google import content_request, developer_client
from app.api.google_response import (
    _mapping,
    _redacted_details,
    _refusal,
    _safety,
    google_error,
    parse_content,
)
from app.config import Settings
from app.models.spec import GenerationSpec
from app.storage.security import sanitize


def build_batch_line(spec: GenerationSpec, reference_paths: list[Path], identity: str) -> dict:
    if spec.google and spec.google.grounding:
        raise ValueError("Google Search is unavailable for Batch.")
    return {"key": identity, "request": content_request(spec, reference_paths, jsonl=True)}


def parse_batch_line(value: dict) -> APIResult:
    """The caller verifies the key against its persisted job before importing any bytes."""
    result = parse_content(_mapping(value.get("response")))
    if result.error and result.error.category == "grounding":
        # Even a row-level diagnostic can quote the grounded content.
        return result
    failure = value.get("error") or value.get("status")
    if failure:
        details = _redacted_details(failure if isinstance(failure, dict) else {"message": str(failure)})
        code = str(details.get("status") or details.get("code") or "")
        message = str(details.get("message") or "")
        result.body["error"] = details
        if _safety(code, message):
            result.error = _refusal(details, code=code or None, provider_message=message or None)
        else:
            result.error = WorkbenchError(
                "batch",
                "Google returned an error for this batch item. Inspect the remote details.",
                code=code or None,
                provider_message=message or None,
            )
    return result


_STATES = {
    "UNSPECIFIED": "pending",
    "PENDING": "pending",
    "QUEUED": "pending",
    "RUNNING": "in_progress",
    "UPDATING": "in_progress",
    "SUCCEEDED": "completed",
    "PARTIALLY_SUCCEEDED": "completed",
    "CANCELLING": "cancelling",
    "CANCELLED": "cancelled",
    "EXPIRED": "expired",
    "FAILED": "failed",
}


def _resource(value: str, kind: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(rf"{kind}/[A-Za-z0-9_-]+", value):
        raise WorkbenchError("batch", f"Invalid Google {kind} resource name.")
    return value


@contextmanager
def _request(*, paid: bool = False):
    try:
        yield
    except WorkbenchError:
        raise
    except Exception as exc:
        raise google_error(exc, paid=paid) from None


def _capture(details: dict):
    """3.9.0's BatchJob converter drops Developer API error and input fields.

    Only observe operation envelopes via the SDK's public HTTP hook. No extra
    requests, response downloads, credentials or file contents are retained.
    """

    def observe(response):
        path = response.request.url.path
        if not response.is_success or path.endswith(":cancel"):
            return
        if "/batches" not in path and not path.endswith(":batchGenerateContent"):
            return
        if not response.read():
            return
        envelope = _mapping(response.json())
        for item in envelope.get("operations") or [envelope]:
            name = _mapping(item).get("name")
            if not isinstance(name, str):
                continue
            meta = _mapping(item.get("metadata"))
            diagnostic = _mapping(item.get("error") or meta.get("error"))
            source = _mapping(meta.get("inputConfig") or meta.get("input"))
            extra = {}
            if source.get("fileName"):
                extra["input_file_id"] = source["fileName"]
            if diagnostic:
                extra["error"] = _redacted_details(diagnostic)
            details[name] = extra

    return observe


class GoogleBatchAPI:
    def __init__(self, api_key: str, settings: Settings, *, model: str, client=None):
        self.model = model
        self.owns_client = client is None
        self.details: dict[str, dict] = {}
        self.client = (
            client
            if client is not None
            else developer_client(api_key, settings, response_hook=_capture(self.details))
        )

    def close(self):
        if self.owns_client:
            self.client.close()

    def _job(self, batch) -> dict:
        value = batch.model_dump(mode="json", exclude_none=True)
        raw_state = value.get("state", "JOB_STATE_UNSPECIFIED")
        state = raw_state.removeprefix("JOB_STATE_").removeprefix("BATCH_STATE_")
        identity = _resource(value.get("name"), "batches")
        # Do not infer ownership from the expected model or a local input ID.
        # Only remote fields are returned to the workbench for verification.
        result = {
            "id": identity,
            "state": raw_state,
            "status": _STATES.get(state, "in_progress"),
            "model": value.get("model", "").removeprefix("models/"),
            "display_name": value.get("display_name"),
            "output_file_id": _mapping(value.get("dest")).get("file_name"),
            **self.details.pop(identity, {}),
        }
        source = _mapping(value.get("src")).get("file_name")
        if source:
            result["input_file_id"] = source
        if value.get("error"):
            result["error"] = _redacted_details(_mapping(value["error"]))
        for key in ("create_time", "update_time", "end_time", "completion_stats"):
            if key in value:
                result[key] = value[key]
        return sanitize(result)

    def upload(self, path: Path, purpose: str) -> str:
        if purpose != "batch":
            raise ValueError("Google Batch accepts a JSONL input file with inline references.")
        with _request():
            result = self.client.files.upload(file=path, config={"mime_type": "jsonl"})
            return _resource(result.name, "files")

    def create(self, input_file_id: str, endpoint: str, identity: str, experiment_id: str) -> dict:
        if endpoint != f"models/{self.model}:batchGenerateContent":
            raise ValueError("Google Batch endpoint must match the selected model.")
        source = _resource(input_file_id, "files")
        with _request(paid=True):
            job = self.client.batches.create(
                model=self.model, src=source, config={"display_name": f"workbench-{identity}"}
            )
            try:
                return self._job(job)
            except WorkbenchError:
                raise WorkbenchError(
                    "batch",
                    "Google returned no usable batch ID. Check remote jobs before resubmitting.",
                    uncertain=True,
                ) from None

    def retrieve(self, remote_id: str) -> dict:
        with _request():
            return self._job(self.client.batches.get(name=_resource(remote_id, "batches")))

    def cancel(self, remote_id: str) -> dict:
        with _request():
            try:
                self.client.batches.cancel(name=_resource(remote_id, "batches"))
            except APIError as exc:
                # 3.9.0 treats every non-200 status as exceptional, including
                # Accepted and No Content. Confirm either with a read-only GET.
                if exc.code not in (202, 204):
                    raise
        # A successful cancellation request is not a terminal state.
        return self.retrieve(remote_id)

    def find(self, identity: str) -> list[dict]:
        with _request():
            jobs = self.client.batches.list(config={"page_size": 100})
            return [
                self._job(job) for job in islice(jobs, 1000) if job.display_name == f"workbench-{identity}"
            ]

    def download(self, file_id: str, destination: Path | io.IOBase) -> None:
        resource = _resource(file_id, "files")
        if isinstance(destination, io.IOBase):
            with _request():
                self.client.files.download(file=resource, destination=destination)
            return
        temporary = destination.with_suffix(".part")
        try:
            with _request():
                self.client.files.download(file=resource, destination=temporary)
            temporary.replace(destination)
        finally:
            temporary.unlink(missing_ok=True)
