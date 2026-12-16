"""One response ledger entry, zero or more original artifacts, for either processing mode."""

from __future__ import annotations

from uuid import NAMESPACE_URL, uuid5

from app.api.contracts import APIResult
from app.api.errors import WorkbenchError
from app.models.spec import GenerationSpec
from app.processing.images import ImageDataError, decode_image, inspect_bytes


def save_result(
    wb,
    request_id: str,
    spec: GenerationSpec,
    result: APIResult,
    *,
    elapsed=None,
    batch_job_id=None,
    on_image=None,
) -> tuple[list[str], WorkbenchError | None]:
    """Save usage before decoding. Importing a Batch line again reuses deterministic IDs."""
    record = wb.repo.request(request_id)
    mode = record["processing_mode"]
    provider = wb.providers[spec.provider]
    result = provider.normalize(result)
    usage = result.usage
    calculated = wb.costs.calculate(spec.model, usage, mode, pricing=record["pricing"])
    expected = spec.google.layer_count if spec.google and spec.google.task == "layers" else spec.n
    count = len(result.artifacts)
    if spec.google and count and calculated is not None:
        # Text-only accounting for an image-bearing response is incomplete.
        if not (usage.get("output_tokens_details") or {}).get("image_tokens"):
            calculated = None
    values = dict(
        response_json=result.body,
        api_request_id=result.request_id,
        attempts=result.attempts,
        calculated_cost=calculated,
    )
    if elapsed is not None:
        values["elapsed_seconds"] = elapsed
    if batch_job_id:
        values["status"] = "batch_importing"
    if calculated is None and count > expected:
        # Scale only the image component of the frozen plan, never the input or the commentary.
        estimate = record["estimate"]
        if estimate.get("usd") is not None and estimate.get("output_usd") is not None:
            values["estimated_cost"] = (
                estimate["usd"] + (count - expected) * estimate["output_usd"] / expected
            )
    wb.repo.update_request(request_id, **values)
    saved = []
    problems = []
    for index, artifact in enumerate(result.artifacts):
        try:
            if isinstance(artifact.data, bytes):
                raw = artifact.data
                info = inspect_bytes(raw)
            else:
                raw, info = decode_image(artifact.data)
        except ImageDataError as exc:
            problems.append(f"Image {index + 1}: {exc}")
            continue
        metadata = {
            "response_image": artifact.metadata,
            "snapshot": wb.registry.get(spec.model).get("snapshot"),
            "requested_size": spec.size,
            "actual_size": f"{info.width}x{info.height}",
            "mime_type": f"image/{info.format}",
            "reported_mime_type": artifact.mime_type,
            "processing_mode": mode,
            "output_index": index,
        }
        if spec.output_format:
            metadata["format_matches_request"] = info.format == spec.output_format
        if spec.google:
            metadata["task"] = spec.google.task
            if spec.google.task == "layers":
                metadata["layer_index"] = index
        identity = None
        if batch_job_id:
            metadata["batch_job_id"] = batch_job_id
            identity = uuid5(NAMESPACE_URL, f"gpt-image-workbench:{request_id}:{index}").hex
        try:
            image_id = wb.repo.save_image(
                raw,
                request_id=request_id,
                references=spec.reference_ids,
                identity=identity,
                metadata=metadata,
            )
        except OSError:
            if batch_job_id:
                # Leave the line retryable from its saved file. No new model call.
                raise
            problems.append(f"Image {index + 1}: check available disk space and permissions.")
            continue
        saved.append(image_id)
        if on_image:
            on_image(image_id)
    if result.error:
        return saved, result.error
    if problems:
        category = "partial_response" if saved else "image_data"
        return saved, WorkbenchError(
            category,
            f"Saved {len(saved)} of {count} outputs. {problems[0]} Review usage before rerunning.",
            uncertain=True,
        )
    fixed_count = not spec.google or spec.google.task == "layers"
    if fixed_count and len(saved) != expected:
        return saved, WorkbenchError(
            "partial_response",
            f"{provider.name} returned {len(saved)} images for {expected} requested. "
            "Available originals and usage were saved.",
            uncertain=True,
        )
    return saved, None


def save_search_usage(wb, request_id, spec, result, elapsed):
    """No grounded content goes into the library. Query counts can be incomplete."""
    record = wb.repo.request(request_id)
    pricing = record["pricing"]["google"]
    plan = record["estimate"]
    usage = result.usage or {}
    count = len(result.temporary.images) if result.temporary else 0
    queries = usage.get("search_queries", 0)
    planned_queries = pricing["planning"]["search_queries"]
    extra_queries = max(0, queries - planned_queries)
    query_price = pricing["search_per_thousand"] / 1000
    estimate = plan["usd"] + extra_queries * query_price + max(0, count - 1) * plan["output_usd"]
    calculated = wb.costs.calculate(spec.model, usage, pricing=record["pricing"])
    if calculated is not None:
        estimate = max(estimate, calculated + max(0, planned_queries - queries) * query_price)
    # A usage-derived token subtotal can coexist with an uncertain Search charge.
    wb.repo.update_request(
        request_id,
        response_json={
            "usage": usage,
            "temporary_search": True,
            "temporary_image_count": count,
            "token_cost_usd": (
                max(0, calculated - queries * query_price) if calculated is not None else None
            ),
            "note": "Search results are displayed once. The query charge is estimated.",
        },
        elapsed_seconds=elapsed,
        attempts=result.attempts,
        output_count=0,
        estimated_cost=estimate,
    )
