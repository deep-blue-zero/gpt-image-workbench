from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.models.spec import GenerationSpec, GoogleOptions


class ValidationError(ValueError):
    pass


class Registry:
    def __init__(self, path: Path, google_path: Path | None = None):
        self.data = json.loads(path.read_text("utf-8"))
        google_path = google_path or Path(__file__).parents[1] / "defaults" / "google_capabilities.json"
        google = json.loads(google_path.read_text("utf-8"))
        self.sources = {"openai": self.data.get("sources", []), "google": google["sources"]}
        self._owners = {model: "openai" for model in self.data["models"]}
        for section in ("families", "models"):
            if self.data[section].keys() & google[section].keys():
                raise ValidationError(f"Conflicting {section} in provider capability registries.")
            self.data[section].update(google[section])
        self._owners.update(dict.fromkeys(google["models"], "google"))
        self.models = self.data["models"]

    def models_for(self, provider: str) -> list[str]:
        return [model for model, owner in self._owners.items() if owner == provider]

    def _family(self, name: str) -> dict[str, Any]:
        values = self.data["families"][name]
        return {**(self._family(values["extends"]) if "extends" in values else {}), **values}

    def get(self, model: str) -> dict[str, Any]:
        if not isinstance(model, str) or model not in self.models:
            raise ValidationError(
                f"Unsupported model: {model}. Update config/capabilities.json after verifying documentation."
            )
        info = self.models[model]
        owner = self._owners[model]
        cap = {"provider": owner, **self._family(info["family"]), **info}
        if cap["provider"] != owner:
            raise ValidationError("Conflicting model provider in capability registry.")
        return cap

    def validate_resolution(self, model: str, width: int, height: int) -> bool:
        limits = self.get(model).get("resolution")
        if not limits:
            raise ValidationError("This model requires an aspect ratio and an image size tier.")
        if any(type(v) is not int or v <= 0 for v in (width, height)):
            raise ValidationError("Width and height must be positive whole numbers.")
        if width % limits["multiple"] or height % limits["multiple"]:
            raise ValidationError(f"Both dimensions must be divisible by {limits['multiple']}.")
        if max(width, height) > limits["max_edge"]:
            raise ValidationError(f"Neither edge may exceed {limits['max_edge']} pixels.")
        if max(width, height) > limits["max_ratio"] * min(width, height):
            raise ValidationError("Aspect ratio must remain between 1:3 and 3:1.")
        if not limits["min_pixels"] <= width * height <= limits["max_pixels"]:
            raise ValidationError(f"Total pixels must be {limits['min_pixels']:,}–{limits['max_pixels']:,}.")
        return width * height > limits["experimental_pixels"]

    def validate(self, spec: GenerationSpec, *, temporary_search: bool = False) -> bool:
        cap = self.get(spec.model)
        if spec.operation not in cap["endpoints"]:
            raise ValidationError(f"{spec.model} does not support {spec.operation}.")
        if spec.complexity is not None and spec.complexity not in cap.get("complexities", []):
            raise ValidationError(
                f"{spec.model}: unsupported complexity '{spec.complexity}'. "
                "Choose model default, or select GPT Image 2.6 with low, medium, or high complexity."
            )
        if spec.provider != cap["provider"]:
            raise ValidationError(f"{spec.model} belongs to {cap['provider']}. Check the selected provider.")
        if not isinstance(spec.reference_ids, tuple) or not all(
            isinstance(x, str) and x for x in spec.reference_ids
        ):
            raise ValidationError("Use an ordered list of saved image IDs for references.")
        if (
            not isinstance(spec.prompt, str)
            or not spec.prompt.strip()
            or len(spec.prompt) > cap["max_prompt_chars"]
        ):
            raise ValidationError(f"Enter a prompt of 1–{cap['max_prompt_chars']:,} characters.")
        if spec.operation == "edit" and not 1 <= len(spec.reference_ids) <= cap["max_references"]:
            raise ValidationError(f"Edits require 1–{cap['max_references']} reference images.")
        if spec.operation == "generate" and spec.reference_ids:
            raise ValidationError("Use Edit to submit reference images.")
        if temporary_search and spec.provider != "google":
            raise ValidationError("Temporary Google Search requires a Google image model.")
        if spec.provider == "google":
            self._validate_google(spec, cap, temporary_search)
            return False
        if spec.google is not None:
            raise ValidationError("Remove Google options from this OpenAI request.")
        experimental = self.validate_resolution(spec.model, spec.width, spec.height)
        for value, choices, label in (
            (spec.quality, cap["qualities"], "quality"),
            (spec.output_format, cap["formats"], "output format"),
            (spec.background, cap["backgrounds"], "background"),
            (spec.moderation, cap["moderation"].get(spec.operation, []), "moderation"),
        ):
            if value not in choices:
                raise ValidationError(
                    f"{spec.model} / {spec.operation}: unsupported {label} '{value}'. Choose {', '.join(choices)}."
                )
        if type(spec.n) is not int or not 1 <= spec.n <= cap["max_images"]:
            raise ValidationError(f"Images per request must be 1–{cap['max_images']}.")
        if spec.background == "transparent" and spec.output_format not in ("png", "webp"):
            raise ValidationError("Transparent output requires PNG or WebP.")
        if spec.output_compression is not None:
            if spec.output_format not in cap["compression_formats"]:
                raise ValidationError(
                    "Compression applies only to JPEG or WebP. Disable compression for PNG."
                )
            if type(spec.output_compression) is not int or not 0 <= spec.output_compression <= 100:
                raise ValidationError("Compression must be a whole number from 0 to 100.")
        if spec.stream and spec.operation not in cap["streaming"]:
            raise ValidationError("Streaming is not documented for this model and endpoint.")
        if type(spec.partial_images) is not int or not 0 <= spec.partial_images <= 3:
            raise ValidationError("Partial previews must be 0–3.")
        if spec.partial_images and not spec.stream:
            raise ValidationError("Enable streaming to request partial previews.")
        if spec.stream and spec.n != 1:
            raise ValidationError(
                "The workbench supports streaming one image per request. Use repetitions for several samples."
            )
        return experimental

    @staticmethod
    def _validate_google(spec: GenerationSpec, cap: dict, temporary_search: bool) -> None:
        options = spec.google
        if not isinstance(options, GoogleOptions):
            raise ValidationError("Choose the Google model settings before submitting.")
        for name in (
            "width",
            "height",
            "quality",
            "moderation",
            "output_format",
            "output_compression",
            "background",
            "complexity",
        ):
            if getattr(spec, name) is not None:
                raise ValidationError(f"OpenAI parameter {name} cannot be sent to Google.")
        if (
            type(spec.n) is not int
            or spec.n != 1
            or spec.stream is not False
            or type(spec.partial_images) is not int
            or spec.partial_images
        ):
            raise ValidationError(
                "Use independent Google samples. Streaming and an image count per request are unsupported."
            )
        for value, choices, label in (
            (options.aspect_ratio, cap["aspect_ratios"], "aspect ratio"),
            (options.image_size, cap["image_sizes"], "image size"),
            (options.background, cap["backgrounds"], "background"),
            (options.task, cap["tasks"], "task"),
            (options.thinking_level, [None, *cap["thinking_levels"]], "thinking level"),
            (
                options.conversation,
                ["off", "start", "continue"] if cap["conversation"] else ["off"],
                "conversation mode",
            ),
        ):
            if value not in choices:
                raise ValidationError(f"{spec.model} does not support {label} '{value}'.")
        if type(options.include_text) is not bool or type(options.grounding) is not bool:
            raise ValidationError("Choose an explicit on/off value for text output and grounding.")
        if options.grounding != temporary_search:
            raise ValidationError(
                "Google Search grounding is disabled for autosaved results. Use the separate temporary view."
            )
        if temporary_search:
            if not cap["grounding"]:
                raise ValidationError(f"{spec.model} does not support Google Search grounding.")
            if spec.operation != "generate" or options.conversation != "off" or options.task != "image":
                raise ValidationError(
                    "Search requires one text-to-image generation with conversation history off."
                )
        if options.conversation == "continue" and spec.operation != "edit":
            raise ValidationError("Continue requires an image from a saved Google conversation.")
        if type(options.layer_count) is not int or not 3 <= options.layer_count <= 6:
            raise ValidationError("Layer count must be a whole number from 3 to 6.")
        if options.task != "image":
            if spec.operation != "edit":
                raise ValidationError("This task needs a source image on the Edit tab.")
            if options.background != "auto":
                raise ValidationError(
                    "Select auto background for this task. Object isolation requests transparent PNGs."
                )
            if options.task == "layers" and options.image_size == "8K" and options.layer_count == 6:
                raise ValidationError(
                    "Six 8K layers exceed the output token limit. Reduce layer count or image size."
                )

    def validate_batch(self, spec: GenerationSpec) -> None:
        self.validate(spec)
        if spec.operation not in self.get(spec.model).get("batch_endpoints", []):
            raise ValidationError(
                f"Official Batch support is not configured for {spec.model} / {spec.operation}."
            )
        if spec.stream or spec.partial_images:
            raise ValidationError(
                "Batch mode does not support streaming or partial previews. Disable them explicitly."
            )
        if options := spec.google:
            if (
                options.conversation != "off"
                or options.grounding
                or options.task != "image"
                or options.background != "auto"
            ):
                raise ValidationError(
                    "Google Batch requires an ordinary image request, auto background, Search off and conversation off."
                )
