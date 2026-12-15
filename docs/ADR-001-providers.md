# ADR 001 · Integrate image providers behind one local workflow

**Decision date** 2026-12-15 · **Status** Proposed for review on the feature branch

## Context

The v0.2.2 baseline assumed an OpenAI Images request throughout the application.
The form required dimensions and quality, the client returned a list of base64
images, the cost calculator used one grid formula and the remote queue expected
OpenAI file IDs and `custom_id`. Library records omitted a provider and Windows
used one vault target. The existing gallery, immutable originals, experiment
runner and SQLite library already worked well for both workflows.

We need provider-specific controls and model access checks without duplicating
the gallery or silently mapping settings to unrelated options. A second standalone
application would also split request history and the monthly spending guard.

## Decision

Use a provider identifier on the existing request and job records. Keep model
choices explicit. Register one adapter per provider with the same Workbench.

| Responsibility | Implementation |
| --- | --- |
| User intent | `GenerationSpec` plus `GoogleOptions`. Old requests default to OpenAI. Foreign controls fail validation. |
| Capabilities | `Registry` merges disjoint families and models from dated provider files. Each entry owns its allowed operations, sizes and controls. |
| References | `ReferenceImage` resolves a library ID to verified bytes, MIME type, byte count and hash. An ordered tuple records lineage. |
| Provider boundary | `app/providers.py` selects clients, correlation fields, payload builders and remote identity checks. SDK details live in `app/api/`. |
| Result | `APIResult` separates normalized usage, safe response metadata, diagnostics and ordered `OutputArtifact` data. Text and images can be interleaved. |
| Storage | `app/results.py` records an API response and charge once, saves each valid original independently and records partial failures. |
| Standard | One bounded worker runs one approved plan sequentially. On a refusal, error or unknown outcome the worker stops further expenditure. |
| Remote | `BatchService` persists provider jobs, request IDs, states and price snapshots. It can recover and import after restart. |
| Cost | The cost engine dispatches to separate OpenAI grid and Google tier calculations. The same SQLite transactions enforce budgets for both. |

A new integration can implement the same adapter and add its settings, credential
target, model registry, estimator and UI controls. It should require no parallel
image library or new set of job tables. This is an internal extension point.
The app does not load arbitrary provider plugins or user-specified HTTP endpoints.

## Endpoint decisions

- **OpenAI** retains the Images generation and editing endpoints, ordered
  multipart edits, optional streaming, snapshot IDs, explicit moderation and
  documented complexity. Existing capability gates still apply to Batch.
- **Google Standard** uses the [Interactions model list](https://ai.google.dev/gemini-api/docs/interactions#supported-models-agents)
  to select Interactions for Nano Banana 3, Pro and 2. This supports ordered
  output steps, explicit opt-in stored context and the image response settings
  used by Nano Banana 3. The SDK sends `store=false` for ordinary requests.
  Starting or continuing stored context is explicit. A continuation requires a
  local Google parent from the same model and a saved interaction handle.
- **Google Standard on 2.1, 2 Lite and Original** uses the official SDK's
  `models.generate_content` with ordered inline image parts followed by the prompt.
  Each edit can reuse a saved image. The app does not simulate saved conversation
  history or transfer internal reasoning between providers.
- **Google remote work** uses [Batch generateContent](https://ai.google.dev/gemini-api/docs/batch-api)
  through `files.upload` and `batches.create` with keyed JSONL, including for
  models that use Interactions in Standard mode. Stored turns, Search, explicit
  background and special tasks have no enabled Batch contract. Submission stops
  at validation if the selected workflow cannot honor a setting.
- **Grounding** uses a separate user-initiated, same-origin browser navigation.
  It displays Search suggestions alongside the transient result subject to
  [Google's grounding terms](https://ai.google.dev/gemini-api/terms#grounding-with-google-search).
  A sandboxed, no-store response cannot run scripts or load remote subresources.
  Missing or unsafe suggestion markup fails closed. Query counts, usage and
  trusted local outcomes survive. Provider output and diagnostics from Search
  stay out of local storage and exports. Google Batch downloads stream through
  the parser to avoid caching unexpectedly grounded material.

One generic endpoint for all six Google models would overstate documented
Interactions support. Silently switching endpoints after rejection could change
storage, behavior and cost. The selected endpoint is fixed before submission.
Both SDKs have automatic paid retries disabled. A limited retry is allowed only
for definite pre-send failures or explicit rate rejection. An uncertain remote
creation requires identity-based recovery.

## Migration and consequences

SQLite v3 adds provider attribution to requests and Batch jobs while leaving
existing file names, UUIDs, image bytes, reference ordering, price snapshots
and Windows data paths intact. Migration runs in a writer transaction with
rollback and future-version checks. Portable PNG v2 adds a provider and its
allowlisted settings. Readers accept v1 as OpenAI and cannot restore credentials,
remote handles, Search opt-ins or reference collections from a file.

The app keeps the provider's actual image sizes, MIME types and returned usage.
A Google tier is an approximate match for a pixel size. Visual thinking and
OpenAI quality have different meanings. A multi-image request may cost more
than estimated. Budgets cover this library's planned spend, including ambiguous
reservations. They cannot enforce provider-wide caps.

## Evidence

The original offline suite passed before refactoring. The expanded suite uses
real SDK encoders against intercepted HTTP, simulated provider jobs, temporary
SQLite libraries and the integrated Gradio callbacks. See the [test matrix](TESTING.md)
and [independent review](INDEPENDENT_REVIEW.md) for limits. Account acceptance,
output quality and billing reconciliation require separate live authorization.
