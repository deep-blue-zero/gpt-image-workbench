from __future__ import annotations

from dataclasses import dataclass

import gradio as gr

from app.models.spec import PRESETS, GenerationSpec, GoogleOptions
from app.service import Workbench
from app.ui.google_controls import (
    PROVIDERS,
    GoogleControls,
    bind_google_controls,
    google_controls,
    google_model,
    google_values,
    restore_google,
)
from app.ui.metadata import PROVIDER_INDEX, image_metadata_controls

MODERATION_HELP = "auto uses standard moderation. low reduces filtering strictness but does not remove content-policy restrictions."
COMPLEXITY_CHOICES = [("Model default (high on 2.6)", "default"), "low", "medium", "high"]
COMPLEXITY_HELP = (
    "GPT Image 2.6 planning effort, separate from rendering quality. "
    "Low suits focused edits; higher levels can help complex layouts. "
    "For older models, choose Model default; no complexity field is sent."
)


def whole(value: float | int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, (float, int)) or value != int(value):
        raise ValueError(f"{label} must be a whole number.")
    return int(value)


@dataclass
class Form:
    model: gr.Dropdown
    prompt: gr.Textbox
    preset: gr.Dropdown
    width: gr.Slider
    height: gr.Slider
    quality: gr.Dropdown
    output_format: gr.Dropdown
    background: gr.Dropdown
    moderation: gr.Dropdown
    n: gr.Number
    compression_enabled: gr.Checkbox
    compression: gr.Slider
    stream: gr.Checkbox
    partial: gr.Slider
    description: gr.Markdown
    resolution_note: gr.Markdown
    complexity: gr.Dropdown
    provider: gr.Radio
    google: GoogleControls
    openai_model: gr.Column
    google_model: gr.Column
    openai_settings: gr.Column
    google_settings: gr.Column
    openai_samples: gr.Number
    google_samples: gr.Number
    editing: bool

    @property
    def inputs(self) -> list:
        return [
            *self.openai_inputs,
            self.provider,
            *self.google.inputs,
            self.openai_samples,
            self.google_samples,
        ]

    @property
    def openai_inputs(self) -> list:
        return [
            self.model,
            self.prompt,
            self.width,
            self.height,
            self.quality,
            self.output_format,
            self.background,
            self.moderation,
            self.n,
            self.compression_enabled,
            self.compression,
            self.stream,
            self.partial,
            self.complexity,
        ]


def make_spec(
    values: list | tuple,
    *,
    operation: str = "generate",
    references: tuple[str, ...] = (),
    provider: str | None = None,
) -> GenerationSpec:
    (
        model,
        prompt,
        width,
        height,
        quality,
        fmt,
        background,
        moderation,
        n,
        use_compression,
        compression,
        stream,
        partial,
        complexity,
        selected,
        google_id,
        ratio,
        size,
        thinking,
        google_background,
        include_text,
        grounding,
        task,
        layers,
        history,
        _openai_samples,
        _google_samples,
    ) = values
    selected = provider or selected
    if selected == "google":
        return GenerationSpec.for_google(
            prompt,
            model=google_id,
            operation=operation,
            reference_ids=references,
            options=GoogleOptions(
                aspect_ratio=ratio,
                image_size=size,
                thinking_level=None if thinking == "default" else thinking,
                background=google_background,
                include_text=include_text,
                grounding=grounding,
                task=task,
                layer_count=whole(layers, "Layer count"),
                conversation=history,
            ),
        )
    if selected != "openai":
        raise ValueError("Choose a provider.")
    return GenerationSpec(
        model=model,
        prompt=prompt,
        width=whole(width, "Width"),
        height=whole(height, "Height"),
        quality=quality,
        output_format=fmt,
        background=background,
        moderation=moderation,
        n=whole(n, "Image count"),
        output_compression=whole(compression, "Compression") if use_compression else None,
        stream=bool(stream),
        partial_images=whole(partial, "Partial images") if stream else 0,
        operation=operation,
        reference_ids=references,
        complexity=None if complexity == "default" else complexity,
    )


def sample_count(values: list | tuple) -> int:
    count = whole(values[-1 if values[PROVIDER_INDEX] == "google" else -2], "Independent samples")
    if not 1 <= count <= 100:
        raise ValueError("Independent samples must be 1–100.")
    return count


def form_values(spec: GenerationSpec, *, registry=None, mode="standard") -> list:
    """Restore the selected provider without overwriting the other provider's controls."""
    if spec.google:
        settings = (
            restore_google(registry, spec.model, spec.google, mode=mode)
            if registry is not None
            else google_values(spec.model, spec.google)
        )
        return [
            gr.skip(),
            spec.prompt,
            *([gr.skip()] * 12),
            "google",
            *settings,
            gr.skip(),
            1,
        ]
    return [
        spec.model,
        spec.prompt,
        spec.width,
        spec.height,
        spec.quality,
        spec.output_format,
        spec.background,
        spec.moderation,
        spec.n,
        spec.output_compression is not None,
        spec.output_compression if spec.output_compression is not None else 100,
        spec.stream,
        spec.partial_images,
        spec.complexity or "default",
        "openai",
        *([gr.skip()] * 10),
        1,
        gr.skip(),
    ]


def _samples_control():
    return gr.Number(
        1,
        minimum=1,
        maximum=100,
        precision=0,
        label="Independent samples",
        info="Each sample makes a separate request. Compare uses its own repetition count.",
    )


def generation_form(workbench: Workbench, mode: gr.Radio, *, editing: bool = False) -> Form:
    prefix = "edit" if editing else "generate"
    provider = gr.Radio(
        [(label, name) for name, label in PROVIDERS.items()],
        value="openai",
        label="Provider",
        elem_id=f"{prefix}-provider",
        info="Switch providers to set up each model. Both keep their settings and share this prompt.",
    )
    models = workbench.registry.models_for("openai")
    with gr.Column() as openai_model:
        model = gr.Dropdown(models, value=models[0], label="Model / pinned snapshot")
        description = gr.Markdown(workbench.registry.get(models[0])["description"])
    with gr.Column(visible=False) as gemini_model:
        google_id, google_description = google_model(workbench.registry, prefix)
    prompt = gr.Textbox(
        label="Edit instruction" if editing else "Prompt",
        lines=8,
        max_lines=24,
        placeholder="Describe the subject, composition, linework, palette, lighting, and details to preserve.",
        buttons=["copy"],
        elem_id="edit-prompt" if editing else "generate-prompt",
        elem_classes=["prompt-image-drop"],
        info="Drop an image here to recover its saved prompt and settings, or type normally.",
    )
    bind_metadata = image_metadata_controls(workbench, prefix, mode)
    with gr.Column() as openai_settings:
        controls = openai_controls(workbench, editing)
        openai_samples = _samples_control()
    with gr.Column(visible=False) as google_settings:
        google = google_controls(workbench.registry, google_id, google_description, editing)
        google_samples = _samples_control()
    form = Form(
        model=model,
        prompt=prompt,
        description=description,
        provider=provider,
        google=google,
        openai_model=openai_model,
        google_model=gemini_model,
        openai_settings=openai_settings,
        google_settings=google_settings,
        openai_samples=openai_samples,
        google_samples=google_samples,
        editing=editing,
        **controls,
    )
    bind_metadata(form)
    return form


def openai_controls(workbench: Workbench, editing: bool) -> dict:
    preset = gr.Dropdown(PRESETS + ["Custom"], value="1024x1024", label="Resolution preset")
    with gr.Row():
        width = gr.Slider(
            16,
            3840,
            value=1024,
            step=16,
            precision=0,
            label="Width",
            interactive=True,
            elem_id="edit-width" if editing else "generate-width",
        )
        height = gr.Slider(
            16,
            3840,
            value=1024,
            step=16,
            precision=0,
            label="Height",
            interactive=True,
            elem_id="edit-height" if editing else "generate-height",
        )
    gr.Markdown("Drag the sliders in 16-pixel steps, or type dimensions in the number fields.")
    resolution_note = gr.Markdown("1,048,576 requested pixels · standard range")
    with gr.Row():
        # All values remain visible; unsupported selections receive an actionable error, never substitution.
        quality = gr.Dropdown(
            ["auto", "low", "medium", "high", "xhigh", "max"], value="high", label="Quality"
        )
        n = gr.Number(value=1, minimum=1, maximum=10, precision=0, label="Images per request")
    complexity = gr.Dropdown(
        COMPLEXITY_CHOICES, value="default", label="Complexity / planning effort", info=COMPLEXITY_HELP
    )
    moderation = gr.Dropdown(
        ["auto", "low"],
        value=workbench.config.settings.default_moderation,
        label="Moderation",
        info=MODERATION_HELP,
    )
    with gr.Accordion("Output and streamed previews", open=False):
        with gr.Row():
            output_format = gr.Dropdown(["png", "jpeg", "webp"], value="png", label="Output format")
            background = gr.Dropdown(["auto", "opaque", "transparent"], value="auto", label="Background")
        compression_enabled = gr.Checkbox(False, label="Set JPEG/WebP compression (invalid for PNG)")
        compression = gr.Slider(0, 100, value=100, step=1, label="Compression / quality value sent to API")
        stream = gr.Checkbox(False, label="Stream partial previews (one output per request)")
        partial = gr.Slider(0, 3, value=2, step=1, label="Requested partial previews; adds output tokens")

    preset.input(
        lambda value: tuple(map(int, value.split("x"))) if value != "Custom" else (gr.skip(), gr.skip()),
        preset,
        [width, height],
        queue=False,
        trigger_mode="always_last",
        show_progress="hidden",
        api_visibility="private",
    )
    return dict(
        preset=preset,
        width=width,
        height=height,
        quality=quality,
        output_format=output_format,
        background=background,
        moderation=moderation,
        n=n,
        compression_enabled=compression_enabled,
        compression=compression,
        stream=stream,
        partial=partial,
        resolution_note=resolution_note,
        complexity=complexity,
    )


def matching_preset(w, h):
    try:
        size = f"{whole(w, 'Width')}x{whole(h, 'Height')}"
    except (ValueError, TypeError, OverflowError):
        return "Custom"
    return size if size in PRESETS else "Custom"


def bind_form_changes(
    workbench: Workbench,
    form: Form,
    plan: gr.State,
    confirmation: gr.Checkbox,
    mode,
    compare_plan,
    compare_confirm,
    search=None,
):
    """One backend dependency per form change, including cost-approval invalidation.

    Gradio 6.31 replays the entire original event when an always_last callback
    finishes with a deferred invocation. Separate callbacks on the same slider
    change can therefore keep requeuing each other after the user stops dragging.
    Keep these updates together, and retain change (not just input/release) so
    keyboard edits, resets, presets and recovered metadata also revoke approval.
    """

    clear_search = {search.authorization: ""} if search else {}

    def form_changed(model, width, height, current_preset):
        preset = matching_preset(width, height)
        try:
            experimental = workbench.registry.validate_resolution(
                model, whole(width, "Width"), whole(height, "Height")
            )
            note = f"{int(width * height):,} requested pixels · " + (
                "⚠ experimental resolution" if experimental else "standard range"
            )
        except (ValueError, TypeError, OverflowError) as exc:
            note = f"⚠ {exc}"
        cap = workbench.registry.get(model)
        description = cap["description"] + " Supported quality: " + ", ".join(cap["qualities"]) + "."
        return (
            None,
            False,
            gr.skip() if preset == current_preset else preset,
            note,
            description,
            None,
            False,
            *clear_search.values(),
        )

    gr.on(
        triggers=[component.change for component in form.openai_inputs],
        fn=form_changed,
        inputs=[form.model, form.width, form.height, form.preset],
        outputs=[
            plan,
            confirmation,
            form.preset,
            form.resolution_note,
            form.description,
            compare_plan,
            compare_confirm,
            *clear_search,
        ],
        queue=False,
        trigger_mode="always_last",
        show_progress="hidden",
        api_visibility="private",
    )
    revoke = {plan: None, confirmation: False, compare_plan: None, compare_confirm: False}

    revoke.update(clear_search)

    def provider_changed(provider, model=None, current_mode=None):
        return (
            *revoke.values(),
            *(gr.update(visible=provider == name) for name in ("openai", "google", "openai", "google")),
            *([search.visibility(workbench.registry, provider, model, current_mode)] if search else []),
        )

    form.provider.change(
        provider_changed,
        [form.provider, form.google.model, mode] if search else [form.provider],
        [
            *revoke,
            form.openai_model,
            form.google_model,
            form.openai_settings,
            form.google_settings,
            *([search.group] if search else []),
        ],
        queue=False,
        trigger_mode="always_last",
        show_progress="hidden",
        api_visibility="private",
    )
    gr.on(
        triggers=[form.openai_samples.change, form.google_samples.change],
        fn=lambda: (None, False, *clear_search.values()),
        outputs=[plan, confirmation, *clear_search],
        queue=False,
        show_progress="hidden",
        api_visibility="private",
    )
    bind_google_controls(workbench, form.google, form.editing, mode, revoke, form.provider, search)
