"""Write a single redacted experiment snapshot to both shareable formats."""

from __future__ import annotations

import csv
import json
from collections import defaultdict
from pathlib import Path
from uuid import uuid4

from app.storage.security import sanitize


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _csv_row(request, item, index):
    spec = request.get("spec") or {}
    response = request.get("response") or {}
    error = request.get("error") or {}
    details = error.get("moderation_details")
    details = details if isinstance(details, dict) else {}
    metadata = item.get("metadata") or {}
    options = spec.get("google")
    size = (
        f"{options['aspect_ratio']} · {options['image_size']}"
        if options
        else f"{spec['width']}x{spec['height']}"
        if spec.get("width") and spec.get("height")
        else ""
    )
    # One row per output, or one for an empty result. Request totals appear once
    # even if a provider unexpectedly returns additional images.
    return {
        "request_id": request.get("id"),
        "image_id": item.get("id"),
        "status": request.get("status"),
        "model": spec.get("model"),
        "prompt": spec.get("prompt"),
        "moderation": spec.get("moderation"),
        "quality": spec.get("quality"),
        "requested_size": size,
        "actual_size": f"{item['width']}x{item['height']}" if item else "",
        "format": item.get("format"),
        "created_at": request.get("created_at"),
        "api_request_id": request.get("api_request_id"),
        "parent_image_id": item.get("parent_image_id"),
        "estimated_usd": request.get("estimated_cost") if not index else None,
        "calculated_usd": request.get("calculated_cost") if not index else None,
        "usage": _json(response.get("usage")) if not index else None,
        "path": item.get("path"),
        "error_code": error.get("code"),
        "provider_error_type": error.get("provider_type"),
        "provider_error_message": error.get("provider_message"),
        "moderation_stage": details.get("moderation_stage"),
        "moderation_categories": _json(details.get("categories")),
        "moderation_details": _json(error.get("moderation_details")),
        "processing_mode": request.get("processing_mode"),
        "batch_job_id": request.get("batch_job_id"),
        "complexity": spec.get("complexity"),
        "provider": request.get("provider"),
        "operation": spec.get("operation", "generate"),
        "config_index": request.get("config_index"),
        "sample_index": request.get("sample_index"),
        "elapsed_seconds": request.get("elapsed_seconds"),
        "attempts": request.get("attempts"),
        "output_count": request.get("output_count"),
        "temporary_image_count": response.get("temporary_image_count"),
        "output_index": metadata.get("output_index", index) if item else None,
        "reference_ids": _json(item.get("reference_ids", spec.get("reference_ids", []))),
        "mime_type": item.get("mime_type"),
        "byte_count": item.get("byte_count"),
        "sha256": item.get("sha256"),
        "spec": _json(spec),
        "estimate": _json(request.get("estimate")),
        "pricing": _json(request.get("pricing")),
        "metadata": _json(metadata),
        "commentary": _json(response.get("commentary")),
        "response": _json(request.get("response")) if not index else None,
        "error": _json(request.get("error")),
    }


def _cell(value):
    # User prompts and provider diagnostics may be interpreted as formulas.
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_experiment(folder: Path, snapshot: dict) -> tuple[Path, Path]:
    data = sanitize(snapshot, for_export=True)
    requests = {row["id"]: row for row in data["requests"]}
    outputs = defaultdict(list)
    for image in data["images"]:
        image["request"] = requests[image["request_id"]]
        outputs[image["request_id"]].append(image)

    folder.mkdir(exist_ok=True)
    json_path, csv_path = folder / "experiment.json", folder / "experiment.csv"
    token = uuid4().hex
    json_tmp, csv_tmp = folder / f"{token}.json.part", folder / f"{token}.csv.part"
    try:
        with json_tmp.open("x", encoding="utf-8") as target:
            json.dump(data, target, ensure_ascii=False, indent=2)
        with csv_tmp.open("x", encoding="utf-8-sig", newline="") as target:
            # Keep the full column header even if a plan was blocked before its first request.
            writer = csv.DictWriter(target, fieldnames=list(_csv_row({}, {}, 0)))
            writer.writeheader()
            for request in requests.values():
                for index, item in enumerate(outputs[request["id"]] or [{}]):
                    row = _csv_row(request, item, index)
                    writer.writerow({key: _cell(value) for key, value in row.items()})
        json_tmp.replace(json_path)
        csv_tmp.replace(csv_path)
    finally:
        json_tmp.unlink(missing_ok=True)
        csv_tmp.unlink(missing_ok=True)
    return json_path, csv_path
