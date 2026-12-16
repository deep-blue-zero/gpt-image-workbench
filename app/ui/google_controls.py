"""Capability-driven controls for the shared Generate and Edit forms."""

from __future__ import annotations

from dataclasses import dataclass

import gradio as gr

from app.models.spec import DEFAULT_GOOGLE_MODEL, GoogleOptions

PROVIDERS = {"openai": "OpenAI", "google": "Google Gemini"}
TASKS = {
    "image": "Edit image",
    "layers": "Separate full-canvas PNG layers",
    "segment": "Isolate objects as transparent PNGs",
    "segmentation_map": "Instance segmentation map",
    "depth": "Depth map",
    "normals": "Surface normal map",
}
CONVERSATIONS = {
    "off": "Use just this request",
    "start": "Start a conversation stored at Google",
    "continue": "Continue the gallery source’s Google conversation",
}
SEARCH_NOTE = (
    "Normal submissions never use Search. For a supported model, use the one-time Google Search view in Generate. "
    "[Google restricts storage of grounded results](https://ai.google.dev/gemini-api/terms#grounding-with-google-search)."
)
CONVERSATION_NOTE = (
    "Starting or continuing a conversation stores the interaction at Google. "
    "Continue requires a saved gallery source from the same Google model."
)


@dataclass
class GoogleControls:
    model: gr.Dropdown
    description: gr.Markdown
    ratio: gr.Dropdown
    size: gr.Dropdown
    thinking: gr.Dropdown
    background: gr.Dropdown
    include_text: gr.Checkbox
    grounding: gr.Checkbox
    task: gr.Dropdown
    layers: gr.Slider
    conversation: gr.Dropdown

    @property
    def dynamic_inputs(self):
        return [
            self.model,
            self.ratio,
            self.size,
            self.thinking,
            self.background,
            self.task,
            self.conversation,
        ]

    @property
    def dynamic_outputs(self):
        return self.dynamic_inputs[1:]

    @property
    def inputs(self):
        return [
            self.model,
            self.ratio,
            self.size,
            self.thinking,
            self.background,
            self.include_text,
            self.grounding,
            self.task,
            self.layers,
            self.conversation,
        ]


def google_values(model: str, options: GoogleOptions) -> list:
    return [
        model,
        options.aspect_ratio,
        options.image_size,
        options.thinking_level or "default",
        options.background,
        options.include_text,
        options.grounding,
        options.task,
        options.layer_count,
        options.conversation,
    ]


def _description(cap: dict) -> str:
    return (
        f"{cap['description']} Up to {cap['max_references']} reference image(s). "
        "Test the Google connection to check which models your project lists."
    )


def google_model(registry, prefix):
    models = registry.models_for("google")
    initial = DEFAULT_GOOGLE_MODEL if DEFAULT_GOOGLE_MODEL in models else models[0]
    choices = [(f"{registry.get(model)['label']} · {model}", model) for model in models]
    model = gr.Dropdown(choices, value=initial, label="Google model", elem_id=f"{prefix}-google-model")
    return model, gr.Markdown(_description(registry.get(initial)))


def _conversation_choices(editing):
    return [(label, name) for name, label in CONVERSATIONS.items() if editing or name != "continue"]


def _ratio_choices(cap):
    return [("Match input or default square", "auto"), *(r for r in cap["aspect_ratios"] if r != "auto")]


def _thinking_choices(cap):
    return [("Model default", "default"), *((value.capitalize(), value) for value in cap["thinking_levels"])]


def google_controls(registry, model, description, editing):
    cap = registry.get(model.value)
    with gr.Row():
        ratio = gr.Dropdown(_ratio_choices(cap), value="auto" if editing else "1:1", label="Aspect ratio")
        size = gr.Dropdown(cap["image_sizes"], value="1K", label="Image size")
    thinking = gr.Dropdown(
        _thinking_choices(cap), value="default", label="Visual thinking", visible=bool(cap["thinking_levels"])
    )
    task = gr.Dropdown(
        [(TASKS[name], name) for name in cap["tasks"]],
        value="image",
        label="Google edit task",
        visible=editing and len(cap["tasks"]) > 1,
        info="Use auto background for special tasks. Preview shows the full instruction sent to Google.",
    )
    layers = gr.Slider(3, 6, 3, step=1, precision=0, label="Layers including background", visible=False)
    background = gr.Dropdown(
        cap["backgrounds"],
        value="auto",
        label="Google background",
        visible=len(cap["backgrounds"]) > 1,
        info="Transparent output requests a native RGBA PNG.",
    )
    include_text = gr.Checkbox(True, label="Allow text alongside generated images")
    grounding = gr.Checkbox(False, label="Google Search grounding", interactive=False, visible=False)
    conversation = gr.Dropdown(
        _conversation_choices(editing),
        value="off",
        label="Google interaction history",
        visible=cap["conversation"],
        info=CONVERSATION_NOTE,
    )
    gr.Markdown(SEARCH_NOTE)
    return GoogleControls(
        model,
        description,
        ratio,
        size,
        thinking,
        background,
        include_text,
        grounding,
        task,
        layers,
        conversation,
    )


def _choices_update(choices, value, *, visible=True, info=None):
    """Keep incompatible selections visible until the user explicitly resolves them."""
    available = [item[1] if isinstance(item, tuple) else item for item in choices]
    if value not in available:
        choices = [*choices, (f"{value} (unsupported here)", value)]
        visible = True
        info = (
            "Choose a supported value before previewing. Values marked unsupported are retained for review."
        )
    return gr.update(choices=choices, value=value, visible=visible, info=info or "")


def _settings_updates(cap, editing, mode, ratio, size, thinking, background, task, history):
    conversation = cap["conversation"] and mode == "standard"
    choices = _conversation_choices(editing) if conversation else [(CONVERSATIONS["off"], "off")]
    tasks = cap["tasks"] if editing and mode == "standard" else ["image"]
    backgrounds = cap["backgrounds"] if mode == "standard" and task == "image" else ["auto"]
    return (
        _choices_update(_ratio_choices(cap), ratio),
        _choices_update(cap["image_sizes"], size),
        _choices_update(_thinking_choices(cap), thinking, visible=bool(cap["thinking_levels"])),
        _choices_update(
            backgrounds,
            background,
            visible=len(backgrounds) > 1,
            info="Transparent output requests a native RGBA PNG.",
        ),
        _choices_update(
            [(TASKS[name], name) for name in tasks],
            task,
            visible=len(tasks) > 1,
            info="Use auto background for special tasks. Preview shows the full instruction sent to Google.",
        ),
        _choices_update(choices, history, visible=conversation, info=CONVERSATION_NOTE),
    )


def restore_google(registry, model, options, *, editing=False, mode="standard"):
    """Set choices and values together. Gradio validates updates against the prior model otherwise."""
    ratio, size, thinking, background, task, history = _settings_updates(
        registry.get(model),
        editing,
        mode,
        options.aspect_ratio,
        options.image_size,
        options.thinking_level or "default",
        options.background,
        options.task,
        options.conversation,
    )
    return [
        model,
        ratio,
        size,
        thinking,
        background,
        options.include_text,
        options.grounding,
        task,
        gr.update(value=options.layer_count, visible=options.task == "layers"),
        history,
    ]


def google_mode_updates(registry, editing, mode, model, *values):
    return _settings_updates(registry.get(model), editing, mode, *values)


def bind_google_controls(workbench, controls, editing, mode, revoke, provider, search):
    """Only the model or processing mode changes can update the available choices."""

    def google_model_changed(provider_mode, model, ratio, size, thinking, background, task, history):
        cap = workbench.registry.get(model)
        return (
            *revoke.values(),
            _description(cap),
            *_settings_updates(
                cap,
                editing,
                provider_mode,
                ratio,
                size,
                thinking,
                background,
                task,
                history,
            ),
        )

    # A metadata import restores all choices in one response. A model.change
    # handler that writes values would replay earlier inputs over that response.
    # Only deliberate model input or a mode switch may rewrite choices.
    controls.model.input(
        fn=google_model_changed,
        inputs=[mode, *controls.dynamic_inputs],
        outputs=[*revoke, controls.description, *controls.dynamic_outputs],
        queue=False,
        trigger_mode="always_last",
        show_progress="hidden",
        api_visibility="private",
    )

    def google_task_changed(provider_mode, model, task, background):
        cap = workbench.registry.get(model)
        backgrounds = cap["backgrounds"] if provider_mode == "standard" and task == "image" else ["auto"]
        return (
            *revoke.values(),
            gr.update(visible=task == "layers"),
            _choices_update(
                backgrounds,
                background,
                visible=len(backgrounds) > 1,
                info="Transparent output requests a native RGBA PNG.",
            ),
        )

    controls.task.input(
        google_task_changed,
        [mode, controls.model, controls.task, controls.background],
        [*revoke, controls.layers, controls.background],
        queue=False,
        trigger_mode="always_last",
        show_progress="hidden",
        api_visibility="private",
    )

    def describe_google(model, selected, current_mode):
        values = (*revoke.values(), _description(workbench.registry.get(model)))
        if search:
            return (*values, search.visibility(workbench.registry, selected, model, current_mode))
        return values

    controls.model.change(
        describe_google,
        [controls.model, provider, mode],
        [*revoke, controls.description, *([search.group] if search else [])],
        queue=False,
        show_progress="hidden",
        api_visibility="private",
    )
    gr.on(
        triggers=[control.change for control in controls.inputs if control is not controls.model],
        fn=lambda: tuple(revoke.values()),
        outputs=list(revoke),
        queue=False,
        show_progress="hidden",
        api_visibility="private",
    )
