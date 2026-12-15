from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from app.api.contracts import valid_count
from app.config import Settings
from app.models.capabilities import Registry
from app.models.spec import GenerationSpec


@dataclass(frozen=True)
class Estimate:
    usd: float | None
    output_usd: float | None
    text_tokens: int
    image_input_tokens: int
    output_tokens: int | None
    basis: str
    pricing_version: str
    processing_mode: str = "standard"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class CostEngine:
    def __init__(self, path: Path, registry: Registry, google_path: Path | None = None):
        self.data = json.loads(path.read_text("utf-8"))
        google_path = google_path or Path(__file__).parent / "defaults" / "google_pricing.json"
        self.data["google"] = json.loads(google_path.read_text("utf-8"))
        self.registry = registry

    def output_tokens(self, spec: GenerationSpec) -> int | None:
        """Official calculator formula; round short grid edge with ties to even."""
        family = self.registry.get(spec.model)["family"]
        if spec.google:
            return self.data["google"]["image_output_tokens"].get(family, {}).get(spec.google.image_size)
        table = self.data.get("output_grid", {}).get(family, {})
        qualities = list(table) if spec.quality == "auto" else [spec.quality]
        if not qualities or any(not table.get(quality) for quality in qualities):
            return None
        multipliers = self.data.get("output_token_multipliers", {}).get(family, {})
        tokens = []
        for quality in qualities:
            grid = table[quality]
            short = round(Fraction(grid * min(spec.width, spec.height), max(spec.width, spec.height)))
            base = math.ceil(Fraction(grid * short * (2000000 + spec.width * spec.height), 4000000))
            # The 2.6 calculator scales the rounded base (low 4.2, medium 3.3),
            # then uses JS Math.round: positive half-ties round up, not to even.
            multiplier = Fraction(str(multipliers.get(quality, 1)))
            tokens.append(math.floor(base * multiplier + Fraction(1, 2)))
        return max(tokens)

    def rates(self, model: str, processing_mode: str = "standard", pricing: dict | None = None):
        if processing_mode not in ("standard", "batch"):
            raise ValueError("Processing mode must be standard or batch.")
        data = self.data if pricing is None else pricing
        if self.registry.get(model)["provider"] == "google":
            data = data.get("google", {})
        table = "batch_rates_per_million" if processing_mode == "batch" else "rates_per_million"
        return data.get(table, {}).get(self.registry.get(model)["family"])

    def estimate(
        self, spec: GenerationSpec, settings: Settings, processing_mode: str = "standard"
    ) -> Estimate:
        rates = self.rates(spec.model, processing_mode)
        output = self.output_tokens(spec)
        if spec.provider == "google":
            return self._google_estimate(spec, settings, processing_mode, rates, output)
        # This is a disclosed allowance, NOT a tokenizer claim or account-level cap.
        text_tokens = len(spec.prompt.encode("utf-8"))
        image_input = len(spec.reference_ids) * settings.reference_token_allowance
        basis = "Official output calculator; text allowance = UTF-8 byte count."
        if processing_mode == "batch":
            if rates is None:
                raise ValueError(
                    "Batch pricing is unavailable. Update the pricing registry before submitting."
                )
            basis += " Official Batch token rates; 24-hour completion window."
        if spec.quality == "auto":
            basis += " Auto uses the highest explicit quality as a planning allowance."
        if spec.reference_ids:
            basis += f" Input image allowance = {settings.reference_token_allowance:,} tokens/reference (user configurable, not official)."
        if rates is None or output is None:
            return Estimate(
                None,
                None,
                text_tokens,
                image_input,
                None,
                "Pricing unavailable.",
                self.data["version"],
                processing_mode,
            )
        output = output * spec.n + spec.partial_images * self.data["partial_image_output_tokens"]
        out_cost = output * rates["image_output"] / 1000000
        total = out_cost + (text_tokens * rates["text_input"] + image_input * rates["image_input"]) / 1000000
        return Estimate(
            total, out_cost, text_tokens, image_input, output, basis, self.data["version"], processing_mode
        )

    def _google_estimate(self, spec, settings, mode, rates, output) -> Estimate:
        from app.api.google import effective_prompt

        data = self.data["google"]
        opt = spec.google
        cap = self.registry.get(spec.model)
        if not rates or not output:
            raise ValueError(
                "Google pricing unavailable for this tier and mode. Review the pricing registry."
            )
        text = len(effective_prompt(spec).encode("utf-8"))
        per_reference = data["fixed_image_input_tokens"].get(
            cap["family"], settings.reference_token_allowance
        )
        images = len(spec.reference_ids) * per_reference
        basis = "Google image tier. Planning allowances use UTF-8 prompt bytes"
        if opt.conversation == "continue":
            # Previous turns are billed again. We cannot see the retained context,
            # so reserve up to the documented input ceiling.
            images = max(images, cap["input_token_limit"] - text)
            basis += " and the model's full input limit for stored history"
        elif spec.reference_ids:
            basis += f" and {per_reference:,} tokens per reference"
        planning = data["planning"]
        extra = planning["commentary_tokens"] if opt.include_text else 0
        if cap["thinking_levels"] or cap["conversation"]:
            extra += planning["thinking_tokens"]
        count = opt.layer_count if opt.task == "layers" else 1
        output *= count
        basis += f". Plans for {count} image(s) and {extra:,} text/thinking tokens. Actual counts may vary."
        if mode == "batch":
            basis += " Google Batch token rates, target completion within 24 hours."
        image_cost = output * rates["image_output"] / 1_000_000
        other = (
            text * rates["text_input"] + images * rates["image_input"] + extra * rates["text_output"]
        ) / 1_000_000
        if opt.grounding:
            count = planning["search_queries"]
            other += count * data["search_per_thousand"] / 1000
            basis += f" Includes {count} estimated Search queries. Actual queries and charges can be higher."
        return Estimate(image_cost + other, image_cost, text, images, output, basis, data["version"], mode)

    @staticmethod
    def _google_usage(usage: dict, rates: dict, data: dict) -> float | None:
        """Combine only disjoint token counts. Never price a missing split as all text."""
        if not rates:
            return None

        total_in = usage.get("input_tokens")
        total_out = usage.get("output_tokens")
        reasoning = usage.get("reasoning_tokens", 0)
        queries = usage.get("search_queries", 0)
        tools = usage.get("tool_tokens", 0)
        if not all(valid_count(x) for x in (total_in, total_out, reasoning, queries, tools)):
            return None
        inp = usage.get("input_tokens_details") or {}
        out = usage.get("output_tokens_details") or {}
        if not isinstance(inp, dict) or not isinstance(out, dict):
            return None
        # Unsplit input can be priced without fabricating modality counts
        # when both modalities have the same price.
        if not inp and rates["text_input"] != rates["image_input"]:
            return None
        text_in = inp.get("text_tokens", total_in if not inp else 0)
        image_in = inp.get("image_tokens", 0)
        text_out = out.get("text_tokens", 0)
        image_out = out.get("image_tokens", 0)
        if not all(valid_count(x) for x in (text_in, image_in, text_out, image_out)):
            return None
        if text_in + image_in != total_in or text_out + image_out != total_out:
            return None
        if "total_tokens" in usage:
            total = total_in + total_out + reasoning
            if not valid_count(usage["total_tokens"]) or usage["total_tokens"] not in (total, total + tools):
                return None
        return (
            text_in * rates["text_input"]
            + image_in * rates["image_input"]
            + image_out * rates["image_output"]
            + (text_out + reasoning) * rates["text_output"]
        ) / 1_000_000 + queries * data["search_per_thousand"] / 1000

    def calculate(
        self,
        model: str,
        usage: dict[str, Any] | None,
        processing_mode: str = "standard",
        *,
        pricing: dict | None = None,
    ) -> float | None:
        """Charge once per response. Missing or inconsistent usage remains estimated."""
        if not isinstance(usage, dict):
            return None
        if self.registry.get(model)["provider"] == "google":
            rates = self.rates(model, processing_mode, pricing)
            return self._google_usage(
                usage, rates, (self.data if pricing is None else pricing).get("google", {})
            )
        details = usage.get("input_tokens_details")
        if not isinstance(details, dict):
            return None
        text_tokens, image_tokens = details.get("text_tokens"), details.get("image_tokens")
        output = usage.get("output_tokens")
        values = (text_tokens, image_tokens, output)
        if not all(valid_count(value) for value in values):
            return None
        total = usage.get("input_tokens", text_tokens + image_tokens)
        if not valid_count(total) or total != text_tokens + image_tokens:
            return None
        out_details = usage.get("output_tokens_details")
        if out_details is not None:
            if not isinstance(out_details, dict):
                return None
            text = out_details.get("text_tokens", 0)
            images = out_details.get("image_tokens", output)
            if not valid_count(text) or not valid_count(images) or text != 0 or images != output:
                return None
        rates = self.rates(model, processing_mode, pricing)
        if not rates:
            return None
        return (
            text_tokens * rates["text_input"]
            + image_tokens * rates["image_input"]
            + output * rates["image_output"]
        ) / 1000000
