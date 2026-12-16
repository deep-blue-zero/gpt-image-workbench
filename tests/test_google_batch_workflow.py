"""The provider transport is simulated. JSONL, SQLite and gallery import are real."""

import base64
import json
import time
from dataclasses import replace
from uuid import uuid4

import pytest

from app.api.errors import WorkbenchError
from app.experiments import Run
from app.models.spec import DEFAULT_GOOGLE_MODEL, GenerationSpec, GoogleOptions
from app.service import Workbench
from app.storage.repository import BudgetError


class Transport:
    def __init__(self):
        self.calls = []
        self.key = uuid4().hex
        self.job = {}
        self.lines = []
        self.results = []
        self.lose_response = False
        self.on_upload = None

    def factory(self, key, settings, *, model):
        assert key == self.key and model == DEFAULT_GOOGLE_MODEL
        return self

    def upload(self, path, purpose):
        assert purpose == "batch"
        self.calls.append("upload")
        self.lines = [json.loads(line) for line in path.read_text("utf-8").splitlines()]
        if self.on_upload:
            self.on_upload()
        return "files/input-1"

    def create(self, source, endpoint, identity, experiment_id):
        self.calls.append("create")
        assert source == "files/input-1" and endpoint == f"models/{DEFAULT_GOOGLE_MODEL}:batchGenerateContent"
        self.job = dict(
            id="batches/job-1",
            model=DEFAULT_GOOGLE_MODEL,
            input_file_id=source,
            display_name=f"workbench-{identity}",
            status="pending",
        )
        if self.lose_response:
            raise WorkbenchError("timeout", "Outcome unknown", uncertain=True)
        return self.job

    def retrieve(self, remote):
        self.calls.append("get")
        assert remote == self.job["id"]
        return self.job

    def find(self, identity):
        self.calls.append("find")
        return [self.job]

    def cancel(self, remote):
        self.calls.append("cancel")
        self.job["status"] = "cancelling"
        return self.job

    def download(self, resource, path):
        self.calls.append("download")
        assert resource == "files/result-1"
        data = b"\n".join(json.dumps(r).encode() for r in self.results)
        for offset in range(0, len(data), 127):
            path.write(data[offset : offset + 127])

    def close(self):
        pass


@pytest.fixture
def remote(monkeypatch):
    service = Transport()
    monkeypatch.setenv("GEMINI_API_KEY", service.key)
    return service


def open_workbench(config, remote):
    return Workbench(config, google_batch_api_factory=remote.factory)


def submit(wb, count=1, refs=()):
    spec = GenerationSpec.for_google("Update the light", reference_ids=refs)
    plan = wb.prepare("Google Batch", [Run(spec, 1, i + 1) for i in range(count)], "batch")
    exp = wb.submit(plan.id, True)
    deadline = time.monotonic() + 10
    while wb.job.finished is None:
        assert time.monotonic() < deadline, wb.snapshot()
        time.sleep(0.01)
    return wb.repo.batch_jobs(exp)[0]


def line(key, raw):
    image = {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(raw).decode()}}
    return {
        "key": key,
        "response": {
            "candidates": [
                {"content": {"parts": [image, {"text": "Extra view"}, image]}, "finishReason": "STOP"}
            ],
            "usageMetadata": {
                "promptTokenCount": 15,
                "candidatesTokenCount": 2243,
                "thoughtsTokenCount": 10,
                "totalTokenCount": 2268,
                "candidatesTokensDetails": [
                    {"modality": "IMAGE", "tokenCount": 2240},
                    {"modality": "TEXT", "tokenCount": 3},
                ],
            },
        },
    }


def test_restart_unordered_mixed_google_batch_preserves_every_image_and_price(config, remote, png_bytes):
    wb = open_workbench(config, remote)
    try:
        source = wb.repo.save_image(png_bytes, kind="source")
        extra = wb.demo_image()
        job = submit(wb, 4, (source, extra))
        assert remote.calls == ["upload", "create"] and job["remote_id"] == "batches/job-1"
        assert job["provider_id"] == "google"
        keys = [item["key"] for item in remote.lines]
        for item in remote.lines:
            parts = item["request"]["contents"][0]["parts"]
            assert parts[-1]["text"] == "Update the light"
            assert [base64.b64decode(p["inlineData"]["data"]) for p in parts[:-1]] == [
                png_bytes,
                wb.repo.image_path(extra).read_bytes(),
            ]
    finally:
        wb.close()

    remote.job.update(
        status="completed", state="JOB_STATE_PARTIALLY_SUCCEEDED", output_file_id="files/result-1"
    )
    remote.results = [
        {"key": keys[3], "error": {"code": 400, "message": "Invalid source file"}},
        {
            "key": keys[2],
            "response": {"promptFeedback": {"blockReason": "SAFETY", "blockReasonMessage": "Blocked"}},
        },
        line(keys[0], png_bytes),
        {
            "key": keys[1],
            "response": {
                "candidates": [{"content": {"parts": [{"text": "Sorry"}]}, "finishReason": "NO_IMAGE"}]
            },
        },
    ]
    wb = open_workbench(config, remote)
    try:
        wb.costs.data["google"]["batch_rates_per_million"][DEFAULT_GOOGLE_MODEL]["image_output"] = 99
        state = wb.batches.import_results(job["id"])
        assert state["import_state"] == "complete"
        assert [wb.repo.request(k)["status"] for k in keys] == ["succeeded", "failed", "refused", "failed"]
        first = wb.repo.request(keys[0])
        assert first["calculated_cost"] == pytest.approx((15 * 0.75 + 2240 * 15 + 13 * 3.75) / 1e6)
        assert first["output_count"] == 2 and first["response"]["commentary"] == "Extra view"
        assert wb.repo.request(keys[2])["error"]["moderation_details"]["blockReason"] == "SAFETY"
        assert wb.repo.request(keys[3])["error"]["provider_message"] == "Invalid source file"
        images = wb.repo.images(experiment=job["experiment_id"])
        assert len(images) == 2
        for image in images:
            detail = wb.repo.image(image["id"])
            assert detail["parent_image_id"] == source and detail["reference_ids"] == [source, extra]
            assert detail["metadata"]["batch_job_id"] == job["id"]
        wb.batches.import_results(job["id"])
        assert {i["id"] for i in images} == {i["id"] for i in wb.repo.images(experiment=job["experiment_id"])}
        assert remote.calls.count("download") == 1 and remote.calls.count("create") == 1
    finally:
        wb.close()


def test_ambiguous_create_requires_reconciliation_never_replays(config, remote):
    remote.lose_response = True
    wb = open_workbench(config, remote)
    try:
        job = submit(wb)
        assert job["status"] == "submission_unknown"
        with pytest.raises(ValueError, match="cannot be resubmitted"):
            wb.batches.submit_one(job["id"], confirmed=True)
        with pytest.raises(ValueError, match="Invalid provider Batch ID"):
            wb.batches.check(job["id"], "batches/../foreign")
        remote.job["model"] = "wrong"
        with pytest.raises(ValueError, match="ownership"):
            wb.batches.check(job["id"])
        remote.job["model"] = DEFAULT_GOOGLE_MODEL
        remote.job.pop("input_file_id")
        assert wb.batches.check(job["id"])["remote_id"] == "batches/job-1"
        assert remote.calls.count("create") == 1
    finally:
        wb.close()


def test_remote_cancel_missing_items_remain_reserved_and_valid_lines_still_import(config, remote, png_bytes):
    wb = open_workbench(config, remote)
    try:
        job = submit(wb, 2)
        assert wb.batches.cancel(job["id"])["status"] == "cancelling"
        remote.job.update(status="cancelled", output_file_id="files/result-1", error={"code": "CANCELLED"})
        remote.results = [line(remote.lines[1]["key"], png_bytes)]
        state = wb.batches.import_results(job["id"])
        assert state["import_state"] == "partial" and state["provider"]["error"]["code"] == "CANCELLED"
        missing = wb.repo.request(remote.lines[0]["key"])
        assert missing["status"] == "batch_unresolved" and missing["calculated_cost"] is None
        assert len(wb.repo.images(experiment=job["experiment_id"])) == 2
    finally:
        wb.close()


def test_invalid_correlation_or_file_cannot_spoil_later_valid_items(config, remote, png_bytes):
    wb = open_workbench(config, remote)
    try:
        job = submit(wb)
        remote.job.update(status="completed", output_file_id="files/../../other")
        with pytest.raises(ValueError, match="file identifier"):
            wb.batches.import_results(job["id"])
        assert "download" not in remote.calls
        remote.job.update(output_file_id="files/result-1")
        remote.results = [line("foreign", png_bytes), line(remote.lines[0]["key"], png_bytes)]
        with pytest.raises(ValueError, match="unknown request ID"):
            wb.batches.import_results(job["id"])
        assert len(wb.repo.images(experiment=job["experiment_id"])) == 2
    finally:
        wb.close()


def test_budget_change_before_create_and_before_resume(config, remote):
    wb = open_workbench(config, remote)
    remote.on_upload = lambda: config.save_settings(replace(config.settings, google_monthly_limit_usd=0))
    try:
        job = submit(wb)
        assert remote.calls == ["upload"] and job["status"] == "upload_failed"
        with pytest.raises(BudgetError, match="Google"):
            wb.batches.submit_one(job["id"], confirmed=True)
        config.save_settings(replace(config.settings, google_monthly_limit_usd=None))
        with pytest.raises(ValueError, match="Confirm"):
            wb.batches.submit_one(job["id"])
        assert remote.calls == ["upload"]
        wb.batches.cancel(job["id"])
        assert wb.repo.request(remote.lines[0]["key"])["calculated_cost"] == 0
    finally:
        wb.close()


def test_preflight_blocked_before_upload(config, remote):
    wb = open_workbench(config, remote)
    try:
        with pytest.raises(ValueError, match="Batch"):
            spec = GenerationSpec.for_google("flower", options=GoogleOptions(conversation="start"))
            wb.prepare("unsupported", [Run(spec, 1, 1)], "batch")
        wb.providers["google"].max_batch_bytes = 5000
        with pytest.raises(ValueError, match="Split"):
            submit(wb, 2)
        assert not remote.calls and not wb.repo.requests()
    finally:
        wb.close()


def test_google_stream_hides_unexpected_grounding_and_preserves_other_items(config, remote, png_bytes):
    wb = open_workbench(config, remote)
    try:
        job = submit(wb, 2)
        keys = [item["key"] for item in remote.lines]
        grounded = line(keys[0], png_bytes)
        grounded["error"] = {"message": "restricted-query"}
        grounded["response"]["responseId"] = "private-suggestion"
        candidate = grounded["response"]["candidates"][0]
        candidate["groundingMetadata"] = {
            "webSearchQueries": ["restricted-query"],
            "searchEntryPoint": {"renderedContent": "private-suggestion"},
        }
        candidate["content"]["parts"][1]["text"] = "private-grounded-caption " + remote.key
        remote.results = [grounded, line(keys[1], png_bytes)]
        remote.job.update(status="completed", output_file_id="files/result-1")
        state = wb.batches.import_results(job["id"])
        assert state["import_state"] == "complete"
        assert wb.repo.request(keys[0])["error"]["category"] == "grounding"
        assert wb.repo.request(keys[1])["output_count"] == 2
        assert len(wb.repo.images(experiment=job["experiment_id"])) == 2
        assert not list(config.data_dir.rglob("output*.jsonl"))
        stored = b"".join(path.read_bytes() for path in config.data_dir.rglob("*") if path.is_file())
        for sensitive in (
            b"restricted-query",
            b"private-suggestion",
            b"private-grounded-caption",
            remote.key.encode(),
        ):
            assert sensitive not in stored
    finally:
        wb.close()


class OpenAITransport(Transport):
    def factory(self, key, settings):
        assert key == self.key
        return self

    def upload(self, path, purpose):
        super().upload(path, purpose)
        return "file-input"

    def create(self, source, endpoint, identity, experiment_id):
        self.calls.append("create")
        assert source == "file-input" and endpoint == "/v1/images/generations"
        self.job = {
            "id": "batch_mock",
            "endpoint": endpoint,
            "input_file_id": source,
            "metadata": {"workbench_batch_id": identity},
            "status": "validating",
        }
        return self.job

    def download(self, resource, path):
        self.calls.append("download")
        assert resource == "file-results"
        path.write_text("\n".join(json.dumps(r) for r in self.results), encoding="utf-8")


def test_mixed_provider_experiment_survives_restart_and_repeated_import(
    config, remote, monkeypatch, png_bytes, api_body
):
    openai = OpenAITransport()
    monkeypatch.setenv("OPENAI_API_KEY", openai.key)
    factories = dict(batch_api_factory=openai.factory, google_batch_api_factory=remote.factory)
    wb = Workbench(config, **factories)
    prompt = "Snow on a stone bridge"
    try:
        runs = [
            Run(GenerationSpec(prompt=prompt), 1, 1),
            Run(GenerationSpec.for_google(prompt), 2, 1),
        ]
        plan = wb.prepare("Two providers", runs, "batch")
        exp = wb.submit(plan.id, True)
        wb.executor.submit(lambda: None).result(timeout=30)
        assert wb.snapshot()["status"] == "batch_submitted", wb.snapshot()
        assert openai.lines[0]["body"]["prompt"] == prompt
        assert remote.lines[0]["request"]["contents"][0]["parts"][-1]["text"] == prompt
        for job in wb.repo.batch_jobs(exp):
            wb.batches.cancel(job["id"], local_only=True)
        assert openai.calls == remote.calls == ["upload", "create"]
    finally:
        wb.close()

    remote.job.update(status="completed", output_file_id="files/result-1")
    remote.results = [line(remote.lines[0]["key"], png_bytes)]
    openai.job.update(status="completed", output_file_id="file-results")
    openai.results = [
        {
            "custom_id": openai.lines[0]["custom_id"],
            "response": {"request_id": "req_mock", "status_code": 200, "body": api_body},
        }
    ]
    wb = Workbench(config, **factories)
    try:
        wb.repo.recover_interrupted()
        jobs = {item["provider_id"]: item for item in wb.repo.batch_jobs(exp)}
        assert {p: j["remote_id"] for p, j in jobs.items()} == {
            "openai": "batch_mock",
            "google": "batches/job-1",
        }
        for provider in ("google", "openai", "google", "openai"):
            assert wb.batches.import_results(jobs[provider]["id"])["import_state"] == "complete"
        exported, csv_path = wb.repo.export(exp)
        data = json.loads(exported.read_text("utf-8"))
        assert data["experiment"]["status"] == "completed"
        assert len(data["images"]) == 3 and len(data["batch_jobs"]) == 2
        assert len(data["requests"]) == 2
        assert {r["provider"]: r["output_count"] for r in data["requests"]} == {"openai": 1, "google": 2}
        for row in data["requests"]:
            assert row["calculated_cost"] > 0 and row["status"] == "succeeded"
            assert row["provider"] in csv_path.read_text("utf-8")
        for api in (openai, remote):
            assert api.calls.count("create") == api.calls.count("download") == 1
            assert api.key not in exported.read_text("utf-8")
    finally:
        wb.close()


def test_local_cancel_during_batch_upload_never_creates_or_cancels_remote_job(config, remote):
    wb = open_workbench(config, remote)
    try:
        remote.on_upload = wb.cancel
        job = submit(wb)
        assert remote.calls == ["upload"]
        assert job["status"] == wb.snapshot()["status"] == "cancelled"
        assert wb.repo.experiments()[0]["status"] == "cancelled"
        assert wb.repo.request(remote.lines[0]["key"])["calculated_cost"] == 0
    finally:
        wb.close()


def test_saved_batch_endpoint_must_match_provider_before_upload(config, remote):
    wb = open_workbench(config, remote)
    try:
        spec = GenerationSpec.for_google("Sky")
        plan = wb.prepare("Check stored route", [Run(spec, 1, 1)], "batch")
        exp = wb.batches.reserve(plan)
        job = wb.repo.batch_jobs(exp)[0]
        with wb.repo.connect() as db:
            db.execute("UPDATE batch_jobs SET endpoint=? WHERE id=?", ("/v1/images/generations", job["id"]))
        with pytest.raises(ValueError, match="endpoint"):
            wb.batches.submit_one(job["id"], confirmed=True)
        assert remote.calls == []
    finally:
        wb.close()


@pytest.mark.parametrize("provider", ["openai", "google"])
def test_local_stop_during_last_batch_write_prevents_billed_dispatch(config, remote, monkeypatch, provider):
    openai = OpenAITransport()
    monkeypatch.setenv("OPENAI_API_KEY", openai.key)
    wb = Workbench(config, batch_api_factory=openai.factory, google_batch_api_factory=remote.factory)
    try:
        save = wb.batches.store.update

        def stop_at_dispatch(identity, **values):
            save(identity, **values)
            if values.get("status") == "submitting":
                wb.cancel()

        monkeypatch.setattr(wb.batches.store, "update", stop_at_dispatch)
        spec = GenerationSpec(prompt="Sky") if provider == "openai" else GenerationSpec.for_google("Sky")
        plan = wb.prepare("Stop before dispatch", [Run(spec, 1, 1)], "batch")
        exp = wb.submit(plan.id, True)
        wb.executor.submit(lambda: None).result(timeout=30)
        assert (openai if provider == "openai" else remote).calls == ["upload"]
        job = wb.repo.batch_jobs(exp)[0]
        assert job["remote_id"] is None and job["status"] == "cancelled"
        assert wb.snapshot()["status"] == "cancelled"
        assert wb.repo.requests(exp)[0]["calculated_cost"] == 0.0
    finally:
        wb.close()
