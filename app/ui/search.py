"""One-time Search preview for a single Google generation."""

from dataclasses import dataclass, replace
from html import escape

import gradio as gr

from app.experiments import Run
from app.ui.components import make_spec, sample_count


def confirmation(plan):
    spec = plan.runs[0].spec
    options = spec.google
    return (
        '<form action="/workbench/search" method="post" target="_blank" rel="noopener" class="search-confirm">'
        f'<input type="hidden" name="plan" value="{plan.id}">'
        f"<strong>{escape(spec.model)} · {escape(spec.size)} · estimated ${plan.total:.5f}</strong>"
        f"<p>{escape(plan.estimates[0].basis)}</p>"
        f"<p>Thinking {escape(options.thinking_level or 'model default')} · background {escape(options.background)} · "
        f"{'text and image' if options.include_text else 'image only'}</p>"
        f"<details><summary>Review prompt</summary><pre>{escape(spec.prompt)}</pre></details>"
        '<label><input type="checkbox" name="confirm" value="yes" required> '
        "I authorize one paid request with Google Search and understand the result is temporary.</label>"
        '<button type="submit">Generate with Search in a new tab</button></form>'
    )


@dataclass
class SearchPanel:
    group: gr.Accordion
    authorization: gr.HTML

    @staticmethod
    def visibility(registry, selected, model, mode):
        return gr.update(
            visible=selected == "google" and mode == "standard" and registry.get(model)["grounding"]
        )


def build_search_preview(wb, generate, processing_mode):
    with gr.Accordion("Google Search · one-time view", open=False, visible=False) as group:
        gr.Markdown(
            "Use the current prompt and Google model for one Standard request. "
            "Google may send queries to Search, charge separately and retain the prompt, context and output "
            "for 30 days. The workbench records the request and usage. "
            "The result and sources appear once in a separate tab and stay out of Gallery and exports. "
            "Leave that tab open until the response arrives. "
            "[Google Search terms](https://ai.google.dev/gemini-api/terms#grounding-with-google-search)"
        )
        review = gr.Button("Preview with Google Search")
        authorization = gr.HTML()

    def preview_search(mode, *values):
        try:
            spec = make_spec(values)
            if not spec.google or sample_count(values) != 1 or mode != "standard":
                raise ValueError("Select a Google model, Standard processing and one independent sample.")
            requested = replace(spec, google=replace(spec.google, grounding=True))
            plan = wb.prepare("Temporary Google Search", [Run(requested, 1, 1)], temporary_search=True)
            return confirmation(plan)
        except ValueError as exc:
            raise gr.Error(str(exc), print_exception=False) from None

    review.click(preview_search, [processing_mode, *generate.inputs], authorization, api_visibility="private")
    return SearchPanel(group, authorization)
