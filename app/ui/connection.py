from __future__ import annotations

import html
import sys

import gradio as gr

from app.storage.security import sanitize
from app.ui.google_controls import PROVIDERS


def connection_status(workbench):
    if workbench.config.demo:
        return "**Demo launch — API access disabled.** Explore the workbench without sending requests."
    summary = []
    for provider, label in PROVIDERS.items():
        credentials = workbench.config.credentials_for(provider)
        state = (
            f"API key configured ({credentials.source})"
            if workbench.config.key_for(provider)
            else "disconnected"
        )
        summary.append(f"**{label}** · {state}")
    return (
        " &nbsp; | &nbsp; ".join(summary) + " &nbsp; Paid requests require a cost preview and confirmation."
    )


def build_connection(workbench):
    status = gr.Markdown(connection_status(workbench))
    configured = any(workbench.config.key_for(name) for name in PROVIDERS)
    with gr.Accordion(
        "Provider connections / API-key settings", open=not configured and not workbench.config.demo
    ):
        with gr.Row():
            for provider in PROVIDERS:
                with gr.Column():
                    provider_connection(workbench, provider, status)
        gr.Markdown(
            "Uncheck Remember for session-only use. Saving a key makes no API request. Test connection only lists models. "
            "Environment and .env keys remain available after restarting unless removed there."
        )
    return status


def provider_connection(workbench, provider, status):
    name = "Google" if provider == "google" else "OpenAI"
    enabled = not workbench.config.demo
    if provider == "openai":
        gr.Markdown(
            "[OpenAI API key](https://platform.openai.com/api-keys) · `OPENAI_API_KEY`\n\n"
            "OpenAI API usage is billed separately from ChatGPT."
        )
    else:
        gr.Markdown(
            "[Google AI Studio key](https://aistudio.google.com/apikey) · `GEMINI_API_KEY`\n\n"
            "Verify project access, billing and credits in Google AI Studio."
        )
    key = gr.Textbox(
        label=f"{name} API key",
        type="password",
        placeholder="Paste your API key",
        value="",
        interactive=enabled,
    )
    remember = gr.Checkbox(
        sys.platform == "win32",
        label="Remember securely in Windows Credential Manager for this library",
        interactive=enabled and sys.platform == "win32",
    )
    with gr.Row():
        save = gr.Button(f"Save {name} key", variant="primary", interactive=enabled)
        test = gr.Button(f"Test {name} connection", interactive=enabled)
        forget = gr.Button(f"Disconnect and forget {name} key", interactive=enabled)
    notice = gr.Markdown(workbench.config.credentials_for(provider).notice if enabled else "")

    def save_key(value, persist):
        try:
            workbench.change_credentials(value, persist, provider=provider)
            message = "Key saved. Preview again before generating. Test the connection to check access."
        except ValueError as exc:
            message = str(exc)
        return "", connection_status(workbench), html.escape(sanitize(message))

    def forget_key():
        try:
            workbench.change_credentials(None, provider=provider)
            message = "Disconnected for this session and removed the saved key."
        except ValueError as exc:
            message = str(exc)
        return "", connection_status(workbench), html.escape(sanitize(message))

    def check_connection():
        try:
            return html.escape(sanitize(workbench.check_connection(provider)))
        except ValueError as exc:
            return html.escape(sanitize(str(exc)))

    save.click(save_key, [key, remember], [key, status, notice], api_visibility="private")
    forget.click(forget_key, outputs=[key, status, notice], api_visibility="private")
    test.click(check_connection, outputs=notice, api_visibility="private")
