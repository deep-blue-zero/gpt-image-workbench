from __future__ import annotations

import io
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from PIL import Image, ImageDraw

from app.api.errors import WorkbenchError, classify_error
from app.batch import BatchService
from app.config import Config, Settings
from app.costs import CostEngine, Estimate
from app.experiments import Run
from app.grounding import render_display, temporary_failure
from app.models.capabilities import Registry
from app.processing.images import ImageDataError, decode_image, read_reference
from app.providers import PROVIDER_TYPES
from app.references import previous_interaction, resolve_references
from app.results import save_result, save_search_usage
from app.storage.repository import BudgetError, Repository, uid
from app.storage.security import sanitize

logger = logging.getLogger("workbench")


@dataclass(frozen=True)
class Plan:
    id: str
    name: str
    runs: tuple[Run, ...]
    estimates: tuple[Estimate, ...]
    processing_mode: str = "standard"
    temporary_search: bool = False
    prepared_at: float = field(default_factory=time.monotonic, compare=False)

    @property
    def total(self) -> float | None:
        return None if any(x.usd is None for x in self.estimates) else sum(x.usd for x in self.estimates)


@dataclass
class Job:
    id: str
    total: int
    started: float = field(default_factory=time.monotonic)
    finished: float | None = None
    completed: int = 0
    failed: int = 0
    status: str = "queued"
    message: str = "Queued locally."
    images: list[str] = field(default_factory=list)
    preview: str | None = None
    error: dict[str, Any] | None = None
    response: dict[str, Any] | None = None
    cancel: threading.Event = field(default_factory=threading.Event)


class Workbench:
    def __init__(
        self,
        config: Config,
        api_factory: Callable | None = None,
        batch_api_factory: Callable | None = None,
        *,
        google_api_factory: Callable | None = None,
        google_batch_api_factory: Callable | None = None,
    ):
        self.config = config
        self.registry = Registry(
            config.registry_path("capabilities"), config.registry_path("google_capabilities")
        )
        self.costs = CostEngine(
            config.registry_path("pricing"), self.registry, config.registry_path("google_pricing")
        )
        self.repo = Repository(config.data_dir, config.timezone)
        factories = {
            "openai": (api_factory, batch_api_factory),
            "google": (google_api_factory, google_batch_api_factory),
        }
        self.providers = {name: adapter(*factories.get(name, ())) for name, adapter in PROVIDER_TYPES.items()}
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="image-workbench")
        self.lock = threading.RLock()
        self.plans: dict[str, Plan] = {}
        self.job: Job | None = None
        self.closing = False
        self.batches = BatchService(self)

    def prepare(
        self, name: str, runs: list[Run], processing_mode: str = "standard", *, temporary_search: bool = False
    ) -> Plan:
        if processing_mode not in ("standard", "batch"):
            raise ValueError("Processing mode must be standard or batch.")
        if not runs or len(runs) > 500:
            raise ValueError("Prepare between 1 and 500 requests.")
        if temporary_search and (processing_mode != "standard" or len(runs) != 1):
            raise ValueError("Temporary Google Search supports one Standard request at a time.")
        self.validate_runs(runs, processing_mode, temporary_search=temporary_search)
        estimates = tuple(self.costs.estimate(r.spec, self.config.settings, processing_mode) for r in runs)
        plan = Plan(
            uid(),
            name.strip() or "Untitled experiment",
            tuple(runs),
            estimates,
            processing_mode,
            temporary_search,
        )
        with self.lock:
            if len(self.plans) > 200:
                self.plans.clear()
            self.plans[plan.id] = plan
        return plan

    def validate_runs(self, runs, mode, *, temporary_search=False):
        verified = {}
        groups = {}
        for run in runs:
            spec = run.spec
            if mode == "batch":
                self.registry.validate_batch(spec)
            else:
                self.registry.validate(spec, temporary_search=temporary_search)
            if sanitize(spec.prompt) != spec.prompt:
                raise ValueError(
                    "Remove possible credentials or embedded image data from the prompt before submitting."
                )
            cap = self.registry.get(spec.model)
            provider = self.providers[spec.provider]
            refs = resolve_references(self.repo, spec, cap, cache=verified)
            if previous_interaction(self.repo, spec):
                refs = refs[1:]
            size = provider.batch_size_bound(spec, refs)
            if cap.get("max_payload_bytes") and size > cap["max_payload_bytes"]:
                raise ValueError(
                    f"{provider.name} inline requests are limited to {cap['max_payload_bytes']:,} encoded bytes. "
                    "Remove references or use smaller files. The workbench never resizes your originals."
                )
            if mode == "batch":
                group = (spec.provider, spec.model, spec.operation)
                groups[group] = groups.get(group, 0) + size
                if groups[group] > provider.max_batch_bytes:
                    raise ValueError(
                        f"Estimated {provider.name} Batch file exceeds {provider.max_batch_bytes:,} bytes. Split this experiment."
                    )

    def import_references(
        self, paths: list[str] | None, model: str, *, source_id: str | None = None
    ) -> tuple[str, ...]:
        cap = self.registry.get(model)
        ordered = [source_id] if source_id else []
        if not 1 <= len(paths or []) + len(ordered) <= cap["max_references"]:
            raise ValueError(f"Upload 1–{cap['max_references']} source/reference images.")
        if source_id:
            self.repo.image_path(source_id)
        for path in paths or []:
            raw = read_reference(Path(path), cap["max_reference_bytes"])
            ordered.append(self.repo.import_image(Path(path), raw))
        return tuple(ordered)

    def require_key(self, provider: str) -> str:
        key = self.config.key_for(provider)
        if not key:
            if not self.config.demo and (notice := self.config.credentials_for(provider).notice):
                raise ValueError(f"Demo mode: {notice}")
            raise ValueError(
                f"Demo mode: no API request was sent. Connect a {self.providers[provider].name} API key first. "
                "If launched with --demo, restart in normal mode first."
            )
        return key

    def check_connection(self, provider: str = "openai") -> str:
        key = self.require_key(provider)
        return self.providers[provider].check_connection(key, self.registry)

    def submit(self, plan_id: str | None, confirmed: bool) -> str:
        job, _ = self._start(plan_id, confirmed, temporary_search=False)
        return job.id

    def submit_search(self, plan_id: str, confirmed: bool) -> str:
        job, response = self._start(plan_id, confirmed, temporary_search=True)
        document = response.result()
        if not document:
            raise ValueError(job.message)
        return document

    def _start(self, plan_id, confirmed, *, temporary_search: bool):
        if confirmed is not True:
            raise ValueError("Review the request preview and explicitly confirm the estimated API cost.")
        with self.lock:
            if self.closing:
                raise ValueError("Workbench is shutting down. No new requests can be submitted.")
            if self.job and self.job.finished is None:
                raise ValueError(
                    "An experiment is already running. Wait or cancel its remaining queued requests."
                )
            if not plan_id or plan_id not in self.plans:
                raise ValueError(
                    "Preview the current settings before submitting. Each preview can be submitted only once."
                )
            plan = self.plans[plan_id]
            if temporary_search != plan.temporary_search:
                raise ValueError("Use the matching confirmation for this request.")
            if temporary_search and time.monotonic() - plan.prepared_at > 600:
                self.plans.pop(plan_id)
                raise ValueError("This Search preview expired. Review a fresh preview before submitting.")
            for provider in dict.fromkeys(run.spec.provider for run in plan.runs):
                self.require_key(provider)
            self.validate_runs(plan.runs, plan.processing_mode, temporary_search=temporary_search)
            # A settings change requires a fresh cost preview, rather than silent cost changes.
            current = tuple(
                self.costs.estimate(r.spec, self.config.settings, plan.processing_mode) for r in plan.runs
            )
            if current != plan.estimates:
                raise ValueError("Cost settings changed. Preview again before submitting.")
            identity = (
                self.batches.reserve(plan)
                if plan.processing_mode == "batch"
                else self.repo.create_experiment(plan.name, [r.to_dict() for r in plan.runs])
            )
            self.plans.pop(plan_id)
            self.job = Job(identity, len(plan.runs))
            response = self.executor.submit(
                self._execute_batch if plan.processing_mode == "batch" else self._execute, plan, self.job
            )
            return self.job, response

    def _execute_batch(self, plan: Plan, job: Job) -> None:
        try:
            self._set(
                job, status="running", message="Uploading the confirmed experiment to the official Batch API."
            )
            for batch in self.repo.batch_jobs(job.id):
                if job.cancel.is_set():
                    self.batches.cancel(batch["id"], local_only=True)
                    continue
                self.batches.submit_one(batch["id"], confirmed=True, cancel_event=job.cancel)
            jobs = self.repo.batch_jobs(job.id)
            submitted = sum(bool(item["remote_id"]) for item in jobs)
            stopped = job.cancel.is_set() and submitted < len(jobs)
            notice = "Stopped remaining local submissions. " if stopped else ""
            self._set(
                job,
                status="cancelled" if stopped else "batch_submitted",
                message=notice + f"Submitted {submitted} of {len(jobs)} remote jobs. "
                "Remote jobs continue until the provider finishes or confirms cancellation. "
                "Open Batch jobs to check status and import results.",
            )
        except Exception as exc:
            self._set(
                job,
                status="failed",
                message=str(exc)
                if isinstance(exc, ValueError)
                else "Batch submission stopped. Review Batch jobs before taking further action.",
            )
        finally:
            self._set(job, finished=time.monotonic())

    def cancel(self) -> str:
        with self.lock:
            if not self.job or self.job.finished is not None:
                return "No active experiment."
            self.job.cancel.set()
            return "Cancellation requested for remaining local requests. An already submitted call continues and may be billed. Use Batch jobs to request remote cancellation."

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            if self.job is None:
                return {
                    "status": "idle",
                    "message": "Ready. Preview settings and costs before generating.",
                    "images": [],
                    "elapsed": 0,
                }
            job = self.job
            return {
                "id": job.id,
                "status": job.status,
                "message": job.message,
                "completed": job.completed,
                "failed": job.failed,
                "total": job.total,
                "elapsed": (job.finished or time.monotonic()) - job.started,
                "images": list(job.images),
                "preview": job.preview,
                "error": job.error,
                "response": job.response,
            }

    def _set(self, job: Job, **values: Any) -> None:
        with self.lock:
            for key, value in values.items():
                setattr(job, key, value)

    def _execute(self, plan: Plan, job: Job) -> str | None:
        try:
            self.repo.set_experiment_status(job.id, "running")
            self._set(job, status="running")
            self.repo.check_plan_budget(plan, self.config.settings)
            for index, (run, estimate) in enumerate(zip(plan.runs, plan.estimates, strict=True), 1):
                if job.cancel.is_set():
                    break
                settings = self.config.settings
                spec = run.spec
                if self.costs.estimate(spec, settings) != estimate:
                    raise BudgetError(
                        "Input cost allowances changed during this experiment. Preview a new plan before submitting remaining requests."
                    )
                request_id = self.repo.reserve(
                    spec,
                    estimate,
                    self.costs.data,
                    job.id,
                    run.config_index,
                    run.sample_index,
                    settings,
                )
                start = time.monotonic()
                attempted = False
                result_received = False
                api = None
                try:
                    provider = self.providers[spec.provider]
                    inputs = resolve_references(self.repo, spec, self.registry.get(spec.model))
                    references = [r.path for r in inputs]
                    api = provider.client(
                        self.require_key(spec.provider),
                        self.registry,
                        settings,
                        previous_interaction(self.repo, spec),
                    )

                    def on_attempt(attempt: int) -> None:
                        nonlocal attempted
                        self.repo.update_request(request_id, status="submitted", attempts=attempt)
                        attempted = True
                        self._set(
                            job,
                            error=None,
                            response=None,
                            preview=None,
                            message=f"Request {index}/{job.total} · configuration {run.config_index} · "
                            f"independent sample {run.sample_index} · attempt {attempt}. Waiting for {provider.name}.",
                        )

                    def on_preview(encoded: str) -> None:
                        try:
                            raw, info = decode_image(encoded)
                            path = self.config.data_dir / "previews" / f"{uid()}.{info.format}"
                            path.write_bytes(raw)
                            self._set(job, preview=str(path))
                        except (ImageDataError, OSError):
                            logger.warning("partial_preview_unavailable", extra={"request_id": request_id})

                    if plan.temporary_search:
                        result = api.run_search(spec, job.cancel, on_attempt)
                        result_received = True
                        save_search_usage(self, request_id, spec, result, time.monotonic() - start)
                        if result.error:
                            raise result.error
                        if result.temporary is None:
                            raise WorkbenchError("no_image", "There is no temporary response to display.")
                        document = render_display(result.temporary)
                        self.repo.update_request(request_id, status="succeeded")
                        self._set(
                            job,
                            status="completed",
                            completed=1,
                            message=(
                                "Google Search request finished. See the temporary result in the new tab. "
                                "Usage is recorded. Results are not kept in the library."
                            ),
                        )
                        return document
                    result = api.run(spec, references, job.cancel, on_attempt, on_preview)
                    result_received = True

                    def on_image(image_id):
                        with self.lock:
                            job.images.append(image_id)

                    if spec.google:
                        self._set(job, response=sanitize(result.body, for_export=True))
                    saved, failure = save_result(
                        self,
                        request_id,
                        spec,
                        result,
                        elapsed=time.monotonic() - start,
                        on_image=on_image,
                    )
                    if failure:
                        raise failure
                    self.repo.update_request(request_id, status="succeeded")
                    self.repo.save_prompt(f"{spec.model} · {spec.size}", spec.prompt, "history")
                    self._set(
                        job,
                        completed=job.completed + 1,
                        preview=None,
                        message=f"Saved {len(saved)} native image(s) from request {index}/{job.total}.",
                    )
                    logger.info("request_saved", extra={"request_id": request_id})
                except Exception as exc:
                    if isinstance(exc, ImageDataError):
                        error = WorkbenchError("image_data", str(exc), uncertain=True)
                    elif attempted and not result_received and isinstance(exc, (ValueError, OSError)):
                        error = WorkbenchError(
                            "unknown",
                            "The provider request started but no usable response arrived. "
                            "Review usage before resubmitting. No automatic retry was made.",
                            uncertain=True,
                        )
                    elif isinstance(exc, ValueError) and not result_received:
                        error = WorkbenchError("parameters", sanitize(str(exc)))
                    elif isinstance(exc, OSError):
                        error = WorkbenchError(
                            "filesystem",
                            "Could not save or read an image. Check available disk space and permissions. "
                            "Do not rerun a submitted request without reviewing its recorded usage.",
                            uncertain=result_received,
                        )
                    else:
                        error = classify_error(exc)
                    if plan.temporary_search:
                        error = temporary_failure(error)
                    update: dict[str, Any] = {
                        "status": "unknown" if error.uncertain else "failed",
                        "error_json": error.to_dict(),
                        "elapsed_seconds": time.monotonic() - start,
                    }
                    if error.request_id:
                        update["api_request_id"] = error.request_id
                    if error.category == "moderation":
                        update["status"] = "refused"
                    elif error.category == "cancelled":
                        update["status"] = "cancelled"
                    elif error.category == "partial_response":
                        update["status"] = "partial"
                    if not error.uncertain and not result_received and error.category != "moderation":
                        update["calculated_cost"] = 0.0
                    self.repo.update_request(request_id, **update)
                    if error.category == "cancelled":
                        self._set(job, message=error.message, status="cancelled")
                        break
                    self._set(
                        job,
                        failed=job.failed + 1,
                        message=f"{error.category}: {error.message}",
                        error=error.to_dict(),
                    )
                    # Stop the matrix on every failure: never continue spending silently.
                    self._set(job, status="failed")
                    break
                finally:
                    if api:
                        try:
                            api.close()
                        except Exception:
                            logger.warning("provider_close_failed", extra={"request_id": request_id})
            if job.status != "failed":
                self._set(job, status="cancelled" if job.cancel.is_set() else "completed")
        except (BudgetError, OSError) as exc:
            self._set(
                job,
                status="blocked",
                message=str(exc)
                if isinstance(exc, BudgetError)
                else "Storage error. Check the data directory and disk space before resubmitting.",
            )
        except Exception as exc:
            logger.error("experiment_failed", extra={"error_type": type(exc).__name__})
            self._set(
                job,
                status="failed",
                message="Experiment stopped after an unexpected local error. Review recorded requests before rerunning.",
            )
        finally:
            self._set(job, finished=time.monotonic())
            try:
                self.repo.set_experiment_status(job.id, job.status)
            except Exception as exc:
                logger.error("experiment_status_save_failed", extra={"error_type": type(exc).__name__})
                self._set(
                    job,
                    status="failed",
                    message="Could not persist the experiment status. Check storage and review saved requests before rerunning.",
                )

    def demo_image(self) -> str:
        """Local pixel inspection fixture; deliberately not presented as AI output."""
        image = Image.new("RGB", (1536, 1024), "#101827")
        draw = ImageDraw.Draw(image)
        for x in range(0, 1536, 32):
            draw.line((x, 0, x, 1024), fill="#28415a")
        for y in range(0, 1024, 32):
            draw.line((0, y, 1536, y), fill="#28415a")
        for x in range(1536):
            draw.line((x, 640, x, 960), fill=(int(255 * x / 1535), 128, int(255 * (1 - x / 1535))))
        draw.text((64, 64), "OFFLINE DEMO / PIXEL INSPECTION FIXTURE", fill="white", font_size=42)
        draw.text(
            (64, 132),
            "1536 x 1024 pixels - created locally, no API call or cost",
            fill="#9dc8d6",
            font_size=28,
        )
        out = io.BytesIO()
        image.save(out, format="PNG")
        return self.repo.save_image(
            out.getvalue(), kind="demo", metadata={"demo": True, "note": "Local test pattern; not AI output."}
        )

    def begin_restart(self) -> None:
        with self.lock:
            if self.closing:
                raise ValueError("Workbench is already shutting down. Wait for it to reopen.")
            if self.job and self.job.finished is None:
                raise ValueError(
                    "An image request or queue is active. Let it finish, then try Restart again."
                )
            if not self.batches.lock.acquire(blocking=False):
                raise ValueError("A Batch operation is in progress. Let it finish, then try Restart again.")
            try:
                # Both submission paths must see closing before either lock is released.
                self.closing = True
            finally:
                self.batches.lock.release()

    def close(self) -> None:
        with self.lock:
            self.closing = True
        self.cancel()
        self.executor.shutdown(wait=True, cancel_futures=False)
        # Batch downloads/imports run in Gradio callback workers, outside this executor.
        # Let an already active import finish persisting before the desktop process exits.
        with self.batches.lock:
            pass

    def change_settings(self, settings: Settings) -> None:
        with self.lock:
            self.config.save_settings(settings)
            self.plans.clear()

    def change_credentials(
        self, key: str | None, remember: bool = False, *, provider: str = "openai"
    ) -> None:
        with self.lock, self.batches.lock:
            if self.closing or (self.job and self.job.finished is None):
                raise ValueError("Wait for the active request to finish before changing API keys.")
            if self.config.demo:
                raise ValueError("This launch has API access disabled. Restart without --demo to connect.")
            if key is None:
                self.config.credentials_for(provider).disconnect()
            else:
                other = "openai" if provider == "google" else "google"
                if key.strip() and key.strip() == self.config.credentials_for(other).key:
                    raise ValueError("Use a separate API key for each provider.")
                self.config.credentials_for(provider).set(key, remember)
            self.plans.clear()
