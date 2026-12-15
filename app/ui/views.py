from __future__ import annotations

import html
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote

from app.api.contracts import valid_count
from app.models.spec import GenerationSpec
from app.service import Plan, Workbench
from app.storage.security import sanitize
from app.ui.google_controls import PROVIDERS, TASKS


def moderation_view(error: dict[str, Any] | None) -> str:
    """Render provider data as escaped text, never as trusted HTML/Markdown."""
    if not error or error.get("category") != "moderation":
        return "<p>No moderation refusal recorded for this request.</p>"
    error = sanitize(error, for_export=True)
    details = error.get("moderation_details")
    if "moderation_details" not in error:
        note = "This older record did not retain provider moderation details."
    elif not isinstance(details, dict):
        note = "The provider did not return a moderation_details object."
    else:
        note = "Only diagnostics returned by the provider are shown. These fields vary by model."
    details = details if isinstance(details, dict) else {}
    values = [
        ("Moderation stage", details.get("moderation_stage")),
        ("Categories", details.get("categories")),
        ("Provider error code", error.get("code")),
        ("Provider error type", error.get("provider_type")),
        ("API request ID", error.get("request_id")),
        ("Provider message", error.get("provider_message")),
    ]
    additional = {
        name: value for name, value in details.items() if name not in {"moderation_stage", "categories"}
    }
    if additional:
        values.append(("Additional refusal details", additional))
    rows = []
    for label, value in values:
        if value is None:
            text = "Not returned / not retained"
        else:
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        rows.append(
            f"<dt><strong>{label}</strong></dt>"
            f'<dd style="white-space:pre-wrap;overflow-wrap:anywhere">{html.escape(text)}</dd>'
        )
    return f"<p>{note}</p><dl>{''.join(rows)}</dl>"


def money(value: float | None) -> str:
    return "unknown" if value is None else f"${value:.5f}"


def planned_images(spec: GenerationSpec) -> int:
    return spec.google.layer_count if spec.google and spec.google.task == "layers" else spec.n


def reported_result(response: dict | None) -> str:
    """Render the model's text and image positions in order, never as provider HTML."""
    if not isinstance(response, dict):
        return ""
    response = sanitize(response, for_export=True)
    parts = []
    output = response.get("parts")
    for part in output if isinstance(output, list) else []:
        if not isinstance(part, dict):
            continue
        if part.get("type") == "text":
            parts.append(html.escape(str(part.get("text", ""))))
        elif part.get("type") == "image" and isinstance(part.get("index"), int):
            parts.append(f"<strong>Image {part['index'] + 1}</strong>")
    if not parts and response.get("commentary"):
        parts.append(html.escape(str(response["commentary"])))
    if not parts:
        return ""
    return (
        '<div class="provider-response"><strong>Provider response</strong>'
        + '<div style="white-space:pre-wrap;overflow-wrap:anywhere">'
        + "\n".join(parts)
        + "</div></div>"
    )


def plan_summary(plan: Plan, workbench: Workbench) -> str:
    outputs = sum(planned_images(run.spec) for run in plan.runs)
    output_cost = _total([e.output_usd for e in plan.estimates])
    grouped = defaultdict(list)
    for run, estimate in zip(plan.runs, plan.estimates, strict=True):
        grouped[run.spec.provider].append(estimate.usd)
    mode = (
        "official Batch · asynchronous"
        if plan.processing_mode == "batch"
        else "Standard · sequential execution"
    )
    text = (
        f"**{len(plan.runs)} API request(s) · {outputs} planned image(s) · {mode}**\n\n"
        f"Estimated total **{money(plan.total)} USD** · image output portion **{money(output_cost)}**.\n\n"
        "On confirmation, these providers receive the prepared prompts and selected reference images.\n\n"
        + "\n".join(
            f"- **{PROVIDERS[p]}** · {len(amounts)} request(s) · {money(_total(amounts))}"
            for p, amounts in grouped.items()
        )
        + "\n\nActual use, returned image counts and charges can differ. Local limits do not cap account billing."
    )
    if "google" in grouped:
        text += "\n\nGoogle can return multiple images or text only. Review the full instructions and settings below."
    if any(r.spec.google and r.spec.google.conversation != "off" for r in plan.runs):
        text += "\n\n**Google will store this interaction.** Continuation can also incur charges for earlier context."
    if plan.processing_mode == "batch":
        groups = {(r.spec.provider, r.spec.model, r.spec.operation) for r in plan.runs}
        standard = _total(
            [workbench.costs.estimate(r.spec, workbench.config.settings).usd for r in plan.runs]
        )
        references = {ref for r in plan.runs for ref in r.spec.reference_ids}
        text += (
            f"\n\n**{len(groups)} remote Batch job(s)** · Standard estimate for comparison: **{money(standard)}**. "
            "Allow a 24-hour processing window. No streamed previews. Each job uses one provider and model. "
            "All requests are submitted together, so a refusal will not stop remaining requests. "
            f"{len(references)} distinct reference image(s) will be uploaded for editing. "
            "Check Batch jobs and import results, including after restarting this app."
        )
    if len(plan.runs) > 1 or (plan.total or 0) >= workbench.config.settings.budget_warning_usd:
        text += "\n\n⚠ **Review every configuration and the total before confirming.**"
    for basis in dict.fromkeys(e.basis for e in plan.estimates):
        text += "\n\n" + basis
    text += "\n\nRepeated runs are independent samples."
    return text


def _total(costs: list[float | None]) -> float | None:
    return None if None in costs else sum(costs)


def plan_rows(plan: Plan) -> list[list[Any]]:
    return [
        [
            i,
            run.config_index,
            run.sample_index,
            f"{PROVIDERS[run.spec.provider]} · {run.spec.model}",
            run.spec.size,
            run.spec.quality or "—",
            "—" if run.spec.google else run.spec.complexity or "model default",
            run.spec.moderation or "—",
            (run.spec.google.thinking_level or "model default") if run.spec.google else "—",
            TASKS[run.spec.google.task]
            if run.spec.google and run.spec.google.task != "image"
            else run.spec.operation,
            planned_images(run.spec),
            money(estimate.usd),
            run.spec.prompt[:100],
        ]
        for i, (run, estimate) in enumerate(zip(plan.runs, plan.estimates, strict=True), 1)
    ]


def file_url(path: Path) -> str:
    return "/gradio_api/file=" + quote(path.as_posix(), safe="/")


def native_view(workbench: Workbench, identity: str | None, zoom: str = "100%") -> str:
    if not identity:
        return '<div class="empty-view">Select an image to inspect its original pixels.</div>'
    record = workbench.repo.image(identity)
    request = record.get("request") or {}
    model = (request.get("spec") or {}).get("model", record["kind"])
    parent = record.get("parent_image_id")
    lineage = f" · parent {html.escape(parent[:10])}" if parent else ""
    path = workbench.repo.image_path(identity)
    if zoom == "Fit":
        style = "width:auto;max-width:100%;height:auto;max-height:650px;object-fit:contain"
    else:
        factor = float(zoom.rstrip("%")) / 100
        style = f"width:{record['width'] * factor}px;height:{record['height'] * factor}px;max-width:none;max-height:none"
    return (
        f'<div class="pixel-caption">Original {record["width"]} × {record["height"]} · {html.escape(zoom)} · '
        f"{html.escape(record['format'].upper())} · {record['byte_count']:,} bytes · {html.escape(model)}{lineage}</div>"
        f'<div class="pixel-viewport"><img src="{file_url(path)}" style="{style}" '
        f'alt="Original image {html.escape(identity)}" loading="lazy"></div>'
        + reported_result(request.get("response"))
    )


TOKEN_COLUMNS = ("input", "input images", "output", "output images", "reasoning", "tools", "total")


def reported_counts(record) -> dict[str, int]:
    """Read persisted provider metadata defensively without rewriting the original."""

    def mapping(value):
        return value if isinstance(value, dict) else {}

    response = mapping(record.get("response"))
    usage = mapping(response.get("usage"))
    inputs = mapping(usage.get("input_tokens_details"))
    outputs = mapping(usage.get("output_tokens_details"))
    fields = {
        "temporary": response.get("temporary_image_count"),
        "queries": usage.get("search_queries"),
        "input": usage.get("input_tokens"),
        "input images": inputs.get("image_tokens"),
        "output": usage.get("output_tokens"),
        "output images": outputs.get("image_tokens"),
        "reasoning": usage.get("reasoning_tokens", outputs.get("reasoning_tokens")),
        "tools": usage.get("tool_tokens"),
        "total": usage.get("total_tokens"),
    }
    return {name: value for name, value in fields.items() if valid_count(value)}


def _month_summary(workbench, records) -> str:
    month = datetime.now(workbench.config.timezone).strftime("%Y-%m")
    settings = workbench.config.settings
    rows = [f"### Local spending · {month}"]
    all_amounts = []
    for provider, label in PROVIDERS.items():
        amounts = [
            record["calculated_cost"] if record["calculated_cost"] is not None else record["estimated_cost"]
            for record in records
            if record["provider"] == provider and record["local_month"] == month
        ]
        spent = _total(amounts)
        all_amounts.extend(amounts)
        limit = getattr(settings, f"{provider}_monthly_limit_usd", None)
        row = f"- **{label}** · {money(spent)} spent or reserved · "
        row += "limit off" if limit is None else f"{money(limit)} limit"
        if provider == "google":
            credit = settings.google_credit_allowance_usd
            balance = max(0.0, credit - spent) if spent is not None else None
            row += f" · {money(balance)} of {money(credit)} local allowance remaining"
        rows.append(row)
    combined = money(settings.monthly_budget_usd) + " limit" if settings.spending_guard else "limit off"
    rows.append(f"- **Combined** · {money(_total(all_amounts))} spent or reserved · {combined}")
    rows.append(
        "\nThe allowance is a local estimate. Check Google Cloud billing for actual charges and promotional credits."
    )
    return "\n".join(rows)


def usage_dashboard(workbench: Workbench) -> tuple[str, list[list[Any]], list[list[Any]], list[list[Any]]]:
    records = workbench.repo.requests()
    calculated = sum(r["calculated_cost"] or 0 for r in records)
    estimated = sum(r["estimated_cost"] or 0 for r in records if r["calculated_cost"] is None)
    unknown = sum(r["estimated_cost"] is None and r["calculated_cost"] is None for r in records)
    uncertain = sum(
        r["status"] in ("unknown", "interrupted", "submitted", "batch_unknown", "batch_unresolved")
        for r in records
    )
    tokens = defaultdict(int)
    counts = [reported_counts(record) for record in records]
    for values in counts:
        for key in TOKEN_COLUMNS:
            if key in values:
                tokens[key] += values[key]
    reported = " · ".join(f"{key} {value:,}" for key, value in tokens.items()) or "none reported"
    temporary = sum(values.get("temporary", 0) for values in counts)
    queries = sum(values.get("queries", 0) for values in counts)
    search_summary = (
        f" · temporary images returned {temporary} · reported Search queries {queries} (billing count may differ)"
        if temporary or queries
        else ""
    )
    text = (
        _month_summary(workbench, records) + "\n\n### Library totals\n\n"
        f"**{sum(r['attempts'] for r in records)} API submission attempts · {len(records)} local request records · "
        f"{sum(r['output_count'] for r in records)} saved outputs{search_summary}**\n\n"
        f"Usage-derived: **{money(calculated)}** · estimated/reserved remainder: **{money(estimated)}** · "
        f"combined planning total: **{money(calculated + estimated)} USD**\n\n"
        f"Unknown prices: {unknown} · uncertain/interrupted requests: {uncertain}. "
        "All amounts are local calculations. Unknown prices are excluded from the totals above.\n\n"
        f"**Provider-reported tokens** · {reported}. Image details may be partial."
    )
    groups: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0, 0, 0.0, 0.0])
    for r in records:
        spec = GenerationSpec.from_dict(r["spec"])
        for axis, value in (
            ("Day", r["local_day"]),
            ("Month", r["local_month"]),
            ("Experiment", r["experiment_id"]),
            ("Provider", PROVIDERS.get(r["provider"], r["provider"])),
            ("Model", spec.model),
            ("Resolution", spec.size),
            ("Quality", spec.quality),
            ("Moderation", spec.moderation),
            ("Visual thinking", (spec.google.thinking_level or "model default") if spec.google else None),
            ("Processing mode", r.get("processing_mode", "standard")),
        ):
            if value is None:
                continue
            row = groups[(axis, value)]
            row[0] += r["attempts"]
            row[1] += r["output_count"]
            row[2] += r["calculated_cost"] or 0
            row[3] += (r["estimated_cost"] or 0) if r["calculated_cost"] is None else 0
    by_time = [
        [axis, value, int(row[0]), int(row[1]), money(row[2]), money(row[3])]
        for (axis, value), row in sorted(groups.items(), reverse=True)
        if axis in ("Day", "Month", "Experiment")
    ]
    by_setting = [
        [axis, value, int(row[0]), int(row[1]), money(row[2]), money(row[3])]
        for (axis, value), row in sorted(groups.items())
        if axis not in ("Day", "Month", "Experiment")
    ]
    requests = [
        [
            r["id"],
            r["status"],
            PROVIDERS.get(r["provider"], r["provider"]),
            r["spec"]["model"],
            r["attempts"],
            r["output_count"],
            money(r["estimated_cost"]),
            money(r["calculated_cost"]),
            r["api_request_id"],
            values.get("temporary", 0),
            values.get("queries", "—"),
            *(values.get(key, "—") for key in TOKEN_COLUMNS),
        ]
        for r, values in zip(records, counts, strict=True)
    ]
    return text, by_time, by_setting, requests
