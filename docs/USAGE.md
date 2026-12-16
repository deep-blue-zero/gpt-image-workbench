# Workbench usage guide

See the [README](../README.md) for installation and [testing notes](TESTING.md)
for current qualification. Generation and editing require a funded API project
with access to the selected model. You can use one or both providers.

## Keys and offline mode

1. Start normally and expand **Provider connections / API-key settings** above
   the tabs. Choose the [Google AI Studio](https://aistudio.google.com/apikey)
   key for the project you want billed or an [OpenAI project key](https://platform.openai.com/api-keys).
2. Paste into **Google API key** or **OpenAI API key**. On Windows, **Remember**
   saves the key in Credential Manager for this library and provider. Uncheck it
   for a session-only override. Click **Save Google key** or **Save OpenAI key**.
   The password field clears. Saving does not contact a provider.
3. **Test Google connection** or **Test OpenAI connection** reads the models
   endpoint. Google reports which supported identifiers were listed. If Nano
   Banana 3 is missing, explicitly select an available model. A restricted key
   may lack permission to list models. Listing alone does not establish billing,
   credit eligibility or successful generation.

The credential entered in the UI takes precedence during this session. At startup,
the process environment takes precedence over `.env`, then a library-specific
Windows vault entry. Set `GEMINI_API_KEY` for the **Gemini Developer API** and
`OPENAI_API_KEY` for OpenAI. The app does not use `GOOGLE_API_KEY`, service-account
discovery or a Vertex AI project. **Disconnect and forget** removes the selected
vault entry and disconnects it for this session. Remove any environment or
`.env` value at its source to keep it disconnected after a restart.

Changing keys clears pending approvals. Wait for an active local submission to
finish first. Reconnect the same project to check older remote Batch jobs.
Keep keys out of prompts, shared images, exports and support requests.

You can explore both sets of controls, inspect images and preview costs without
keys. **Start Demo.cmd** disables API access even when keys exist. The free
inspection sample is a labeled pixel grid created locally.

Optional `.env` settings are `WORKBENCH_PORT` (default 7865),
`WORKBENCH_DATA_DIR` (source/portable default `data`; installed default
`%LOCALAPPDATA%\GPT Image Workbench\data`), and
`WORKBENCH_TIMEZONE` (default `America/New_York`). Command-line options include
`--demo`, `--no-browser`, `--port 7866`, and `--data-dir PATH`.

## Models and supported controls

Choose the provider on Generate or Edit. Each retains its own controls when
you switch. Both use the same prompt box. A setting unsupported on the new model
stays visible for correction or is rejected at preview. Switching providers never
sends a request.

### Google Gemini

The recommended choice is **Nano Banana 3** when available to your project.
This table describes the controls implemented in this branch. Service acceptance
is unqualified. See the [Google image guide](https://ai.google.dev/gemini-api/docs/image-generation)
and [model cards](https://ai.google.dev/gemini-api/docs/models).

| Model and ID | Image size | Explicit thinking levels | Stored turns | Search view |
| --- | --- | --- | --- | --- |
| Nano Banana 3 · `gemini-nano-banana-3` | 1K, 2K, 4K, 8K | minimal, medium, high | Yes | Yes |
| Nano Banana 2.1 · `gemini-nano-banana-2.1` | 1K, 2K, 4K | minimal, medium, high | No | Yes |
| Nano Banana Pro · `gemini-3-pro-image` | 1K, 2K, 4K | Model default | Yes | Yes |
| Nano Banana 2 Lite · `gemini-3.1-flash-lite-image` | 1K | minimal, high | No | No |
| Nano Banana 2 · `gemini-3.1-flash-image` | 512, 1K, 2K, 4K | minimal, high | Yes | Yes |
| Original Nano Banana · `gemini-2.5-flash-image` | 1K | Model default | No | No |

Choose **Aspect ratio** and **Image size**. Auto ratio leaves the ratio to Google.
Tiers describe target size. Inspect actual dimensions in Gallery. **Independent
samples** schedules separate requests. Allowing text can produce commentary
between images. A request can return multiple images, partial output, a refusal
or only text. Inspect it in Experiments. A failed Standard request stops the queue.

Nano Banana 3 can request **transparent** for a native RGBA PNG, **opaque** or
**auto**. Under Edit, choose **Google edit task** to request 3–6 aligned layers
including a background, transparent object isolation, a segmentation map, depth
or surface normals. Describe the elements to separate. Preview shows both your
instruction and the task instructions the app adds. Use auto background for
these tasks. Six 8K layers exceed the model output budget. The model produces
these artifacts. The app does not cut out pixels, compute real-world depth or
guarantee an exact layer count, alignment or opacity. Each returned image keeps
the parent and request IDs. Maps need visual verification before downstream use.

### Google Search and stored conversations

- **Google Search · one-time view** is a separate opt-in under Generate for
  supported models. Use Standard, one sample and conversation history off.
  Preview the estimate, then explicitly authorize the Search request. A new
  tab displays one response and its associated suggestions. Leave it open
  until the response arrives. Previews expire after ten minutes. The app
  saves your prompt, selected options, usage, counts and outcome. It excludes
  result images, text, source links, queries and provider error text from the
  library and exports. If suggestions are missing or unsafe to display, the
  result can be withheld after a billable request. Search can disclose queries
  to Google and incur extra charges. Google describes 30-day retention for
  Search prompts, context and outputs in its [grounding terms](https://ai.google.dev/gemini-api/terms#grounding-with-google-search).
- **Google interaction history** defaults to **Use just this request**. To use a
  stored turn, choose **Start a conversation stored at Google** before the first
  submission. From Gallery send one of that request's results to Edit. Select the
  same Google model, choose **Continue** and enter the next instruction. The
  app sends Google's turn identifier and any additional references. The first
  source is already in the stored turn. A turn can include multiple images.
  To work on one particular image in isolation, use **Use just this request**.
- Stored history can cost more because prior context may be billed again.
  [Google's retention settings](https://ai.google.dev/gemini-api/docs/interactions#data-storage-retention)
  depend on project and tier. Paid projects can retain turns for up to 55 days.
  After expiry or when changing providers, continue with the saved image and an
  explicit instruction. Google turn IDs stay in the local library. Portable settings
  and exports omit them. Restoring a file cannot opt into Search or stored turns.

### OpenAI models

Choose one of the following identifiers.

- `gpt-image-2.6-sunburst`
- `gpt-image-2.6-flare`
- `gpt-image-2.5-sunburst`
- `gpt-image-2.5-flare`
- `gpt-image-2`
- `gpt-image-2.5-sunburst-2026-09-08`
- `gpt-image-2.5-flare-2026-09-08`

The dated identifiers pin a model snapshot. Undated aliases can change on the
provider side. **The application never substitutes a model.** Selecting a model
does not establish your account's access to it. Model choices come from the local registry;
the optional connection test does not change that registry.
Generation is nondeterministic, including with a pinned snapshot; there is no
documented seed control for these models.

Both 2.6 and 2.5 models accept `auto`, `low`, `medium`, `high`, `xhigh`, and `max` quality.
GPT Image 2 accepts settings through `high`; choosing a higher setting produces
an actionable validation error. All requested resolution presets are included,
and width/height can be entered manually. Validation requires:

- Width and height divisible by 16.
- Neither edge greater than 3840.
- Long/short edge ratio at most 3.
- Between 655,360 and 8,294,400 total pixels, inclusive.

The app labels resolutions above 3,686,400 pixels (the area of 2560×1440) as
experimental. This is its interpretation of the documentation's experimental
threshold. Requested dimensions and decoded output dimensions are stored
separately; the image viewer always uses the decoded dimensions.

PNG, JPEG, and WebP are supported. Transparent output requires PNG or WebP.
Compression is optional and only valid for JPEG/WebP. Up to ten outputs may be
requested per non-streamed call. Streamed previews support one final image per
request in this application, with zero to three requested partial images.

### GPT Image 2.6

Sunburst and Flare are available in Generate, Edit, Compare, and Gallery filters.
The existing 2.5 startup default and pinned snapshots are preserved. The new
**Complexity / planning effort** control accepts `low`, `medium`, or `high`.
**Model default** omits the field; OpenAI documents `high` as the 2.6 default.
Complexity is separate from quality and is saved with requests, portable PNG
metadata, exports, and reruns. Explicit complexity is rejected for older models.
Compare can vary complexity as an axis, or use appended Generate/Edit settings.

2.6 uses Standard processing only in this workbench: Batch support/rates are
not yet verified. PNG/JPEG/WebP workflows are supported; SVG, animated GIF, and
markup-overlay controls are not implemented here. The published 2.6 calculator
uses quality-dependent token multipliers, so estimates do not reuse 2.5's output
token counts at low and medium quality. Prices and capabilities were checked
against the [image guide](https://developers.openai.com/api/docs/guides/image-generation),
[model catalog](https://developers.openai.com/api/docs/models/gpt-image-2.6-sunburst),
and [pricing](https://developers.openai.com/api/docs/pricing) on November 5, 2026.
Account access and paid 2.6 generation have not been tested; no paid request is
needed to preview settings or estimates.

## Moderation

OpenAI Generate and Edit have an explicit moderation dropdown. `auto` is the
initial default. `low` reduces filtering strictness while content-policy
restrictions still apply. Compare can vary this setting in the OpenAI matrix.
Google uses its own safety controls. The app never sends OpenAI moderation
parameters to Google or switches providers after a refusal.

Settings lets you save either value as the default for new sessions. Saving the
default does not change current forms. A separate button applies it to both
current forms if desired. The selected value is validated for the exact model
and endpoint, sent as `moderation`, retained in request metadata and exports,
and never silently changed. Policy refusals are identified separately from
authentication, credit, network, parameter, or server errors.

OpenAI refusals retain the available message, error type and optional
`moderation_details` object, including `moderation_stage` and `categories`.
Open **Latest request: provider moderation details** below the status bar, or
select a saved request in **Experiments → Recorded request / configuration**.
The readable display distinguishes absent details from an explicit `unknown`
stage; the complete object remains in request JSON. JSON/CSV exports include
these diagnostics. Credentials are redacted, and provider text is displayed as
escaped text. Older records cannot recover fields that were never retained.
Google responses may instead provide a prompt block reason, finish reason or
safety rating. The app keeps the returned public fields where available, except
for temporary Search. It does not infer an internal score.

## Generate an illustration

1. Choose a provider and model and enter a prompt of up to 32,000 characters.
   Japanese, emoji and other Unicode text are supported.
2. Choose the model-specific controls and number of independent samples.
3. Click **Preview request & estimated cost**. Review the table and expand
   **Complete prepared settings** to inspect the entire prompt and request.
4. Check the authorization checkbox, then click **Generate**. Each preview may
   be submitted only once. Changing controls invalidates it.
5. Watch status, elapsed time, and optional partial previews. Final files and
   metadata are saved automatically. Use Gallery for full-size inspection.

Save, duplicate, load, and clear prompts in **Prompt library & history**. Saved
prompts and successful-generation history persist across restarts. Duplicate
creates a separate saved prompt, leaving the previous version intact.

For OpenAI in Generate and Edit/Image to Image, **Width** and **Height** have a slider beneath
an editable number field. Drag or use the arrow keys to adjust in 16-pixel steps,
or type a dimension directly. The preset follows the current dimensions and
shows **Custom** when they do not match a preset. The pixel count and validation
message update as you adjust the controls; normal model limits still apply.

## Edit/Image to Image with references

Upload still PNG/JPEG/WebP files or use a Gallery image. OpenAI allows up to
16 inputs under 50 MB each. Google uses up to 14 inputs, or 3 on Original Nano
Banana. Start with one for Lite. Google inline references must be under 75 MB
each, with the full encoded request within 100 MB including base64 and JSON.
The local decoder rejects animation, files over 300 MB and images over 72 million
pixels. Provider limits can be lower.
Drop additional images onto the **Source and references** box at any time to
append them, including after it already contains files. Successive drops are
processed in drop order. Drag the file rows to reorder them, remove individual
files with their × button, or clear the list to start again. A selected Gallery
parent always precedes uploaded files. Remove it to change the parent. Every
reference ID is retained in submission order.

Enter an edit instruction, choose the model and controls, preview, and explicitly
confirm. The Workbench uploads the original bytes and identifies each reference
as PNG, JPEG, or WebP from its detected format. If an older Windows build reports
`unsupported_file_mimetype` for a still WebP, update to 0.2.1 or later, reopen
the Workbench, and use the same reference. Source files are copied into local
storage without replacing originals.
Edited outputs are new files linked to their parent. Compare references and
outputs in Edit's overviews or Gallery's side-by-side viewer. Generative editing
is not guaranteed deterministic upscaling.

### Transfer an image between providers

1. Generate with OpenAI. Open **Gallery**, refresh and select the original.
2. Click **Use as source in Edit**. Check the displayed Gallery source before
   adding more files. This replaces the previous Edit references.
3. Select **Google Gemini**, choose a model and keep conversation history off.
   State the change and the details to preserve. Preview and confirm. The
   selected original and edit instruction are sent to Google.
4. Select the new result in Gallery, then use **Use as source in Edit** again.
   Choose OpenAI for the next edit and confirm its separate estimate.
5. Inspect parent and child in Gallery. The local parent chain remains intact.
   Neither provider receives the other's conversation state or API key.
## Recover a prompt and settings from an image

Drag one PNG, JPEG, or WebP file directly onto the **Generate prompt box** or
the **Edit/Image to Image instruction box**. The prompt box highlights during
the drag. You can also expand **Recover prompt & settings from an image** and
choose a file there. This inspection runs locally without contacting either
provider, generating a new image or permanently importing a Gallery image.

The review panel shows the recovered prompt, settings, source, missing fields,
and any unsupported or conflicting values. Choose **Apply recovered prompt &
settings** or **Use recovered prompt only**. Applying values invalidates the
old cost preview; normal preview and confirmation are still required to generate.
Missing fields keep their current form values. Unsupported or conflicting
settings block the full-settings apply button, with prompt-only recovery still
available when the prompt itself is usable. Review the model and moderation
selection explicitly before preparing a new request.

Recovery uses an exact SHA-256 match against this workbench's saved generated
images first, including renamed copies. Otherwise it reads explicit PNG text
fields, JSON generation settings, common generation-parameter text, and explicit
EXIF UserComment/ImageDescription or XMP fields. It does not interpret arbitrary
workflow graphs, reconstruct reference-image collections, or guess prompts from
the artwork. The file's observed dimensions and format are shown separately from
recorded generation parameters.

An OpenAI-generated image does **not** necessarily contain its prompt or settings.
The API PNG outputs and clipboard images inspected in this workspace contained
neither. Saved workbench outputs can still recover their request by exact-byte
matching. A resized, recompressed, or otherwise changed copy may lose that match.
OpenAI's Content Credentials/provenance signals describe origin and do not
provide a way to infer the original prompt. See the
[official provenance guidance](https://developers.openai.com/api/docs/guides/content-provenance).
If neither embedded settings nor a saved matching request exists, the interface
reports that recovery is unavailable.

### Portable images with embedded settings

Each saved generated or edited output, including imported Batch outputs, normally
gets a **portable PNG copy** under `data/portable/`. Generate and Edit result
downloads use these copies. In Gallery, select **Download PNG with prompt & settings**;
older saved outputs get a portable copy when selected. Source/demo images without
a saved request cannot gain a generation prompt this way.

On Windows, **Show in Explorer** beneath the Generate and Edit output panes opens
the saved output's folder with that file selected. Click an output to choose it;
without a selection, the button uses the newest result. It reveals the portable
PNG with embedded settings, or the original if a portable copy is unavailable.
The button is disabled until an output is available. It opens the saved file's
location, not a temporary browser upload/download cache.

The version 2 portable record contains the prompt, provider, exact model and
provider-specific settings. OpenAI uses dimensions, quality, moderation, output
and streaming controls. Google uses ratio, tier, thinking, task and other
Google options. Version 1 files still load as OpenAI. The copy includes a
`gpt_image_workbench` JSON field and a common
`parameters` text field. UTF-8 preserves Japanese and other Unicode. The versioned
record takes priority when importing, including literal `Negative prompt:` or
`Size:` lines inside the prompt. Drop the portable file into another workbench to
restore its settings without the original database. Reference images are not embedded;
edits still require selecting the references separately. Settings do not make image
generation deterministic.

The unchanged API file remains in `data/images/`, with its original hash and metadata.
For PNG output, the portable copy retains the original compressed pixel data and other
chunks while adding text. JPEG/WebP output gets a PNG copy of its decoded pixels,
avoiding another lossy encode; the original requested format remains in the metadata.
Portable files can be larger. Added metadata changes file bytes and can invalidate
embedded Content Credentials, so use **Download original bytes** for provider provenance
verification. The new settings are explicitly workbench-authored, not provider-signed.

The portable file contains your full prompt and generation settings when shared.
Only allowlisted settings and basic image context are exported; credentials, local
paths, provider headers and full response bodies are excluded.

Third-party support varies. Civitai's published
[`@civitai/generation-metadata` parser](https://github.com/civitai/media-metadata)
recognizes an A1111 `parameters` block only when it contains a diffusion `Steps` field.
GPT Image does not expose that value. The workbench omits steps, sampler, seed and CFG
rather than inventing them. Do not assume Civitai will automatically populate its UI
from these files; workbench recovery uses the complete embedded JSON independently.
A local test with version 0.4.0, both with and without its Civitai plugin, read the
complete embedded text but returned no parsed generation fields. No image was
uploaded to Civitai for this validation.

## Controlled comparisons

### Compare the same prompt across providers

1. In Generate or Edit, set up OpenAI, switch to Google and set up Gemini.
   Both forms retain their settings. For a square study try 1024×1024 and
   1:1 at 1K. For a portrait try 1440×2560 and 9:16 at 2K. Image tiers are
   approximate. Check actual dimensions before drawing conclusions.
2. Enter one prompt. For edits, prepare one ordered reference set and choose
   **Edit image** without continuing a stored conversation. Set OpenAI to
   one output if you want one planned image per request.
3. In Compare choose **Independent repetitions per configuration**, then
   **Preview Generate pair** or **Preview Edit pair**. Review both providers,
   references, number of calls, estimates and complete settings. Confirm only
   if both providers may receive that prompt and those images.
4. Inspect the results side by side at 100% in Gallery. The Experiments table
   reports model, actual dimensions, outcome, elapsed time when available and
   cost. Inspect request details for tokens or refusal information. Quality,
   complexity and visual thinking are specific to each model and use different
   scales. A pair controls inputs without making those settings equivalent.

### Custom studies

The OpenAI matrix builds the Cartesian product of models, resolutions, qualities,
prompts, and moderation values. Enter resolutions one per line and separate
prompts with a line containing `---`. Set independent repetitions and outputs
per request. The default matrix output is PNG with automatic background and no
streaming.

For a non-Cartesian study, configure Generate or Edit and click **Append current
Generate configuration** or **Append current Edit configuration** under Compare's
**Selected configurations**. Append each desired
combination, such as 864×1536/high, 1440×2560/high, 1440×2560/max, and
2160×3840/max. These configurations retain the form's output controls, prompts,
and ordered edit references. Independent repetitions also apply to selected edits.

Preview the exact matrix, request count, output count, and cost before confirming.
In Standard mode, calls run sequentially, with a limit of 500 requests per plan
and one active local experiment. Any failed or incomplete response stops further submissions.
**Cancel remaining requests** stops local queued calls and future retries;
an already submitted call continues, can be billed, and is saved when it finishes.

Experiments stores the plan, settings, results, failures and request IDs. Select a
recorded request to inspect its usage/error metadata or preview a new independent
sample with the same settings. A rerun creates a separately named experiment.
Export JSON and CSV from this tab. Exports include file paths and metadata;
they do not embed image bytes. CSV formula-like cells are prefixed for safe
spreadsheet opening, while JSON retains the original prompt text.

## Official Batch processing

1. Choose **Official Batch — provider-hosted, asynchronous** in the processing
   selector above the tabs. Standard remains the initial mode.
2. Configure Generate, Edit, or a Compare experiment, then preview it. The preview
   shows the discounted total, the corresponding Standard estimate, number of
   remote jobs, and reference uploads. Streaming and partial previews are
   incompatible with Batch; disable them explicitly before previewing.
3. Confirm the displayed cost and submit. The workbench reserves the entire
   plan's estimate before uploading. It splits mixed plans into one remote job
   per provider, exact model and operation, preserving configuration and sample IDs.
4. Open **Batch jobs → Refresh saved jobs**, select the job, and use **Check remote
   status**. Once terminal, **Import available results** saves original image
   bytes, thumbnails, reference/parent links, usage, and provider moderation details
   into the normal Gallery, Experiments, and Usage & Costs views. Refresh those
   views after import. Repeat for each job in a mixed experiment.

Submitted jobs can run for up to a day or longer while the app is closed.
The providers target 24 hours. Completion and prices are subject to their
service terms. Status checks and imports are manual. Import promptly because
remote files and completed jobs have limited retention. Remote IDs survive
restarts. The workbench matches each line using OpenAI `custom_id` or Google
`key`, independent of line order. Reimporting reuses previously saved results
and does not submit another generation.

- **OpenAI** enables GPT Image 2.5 aliases and snapshots. GPT Image 2 and 2.6
  have no enabled Batch contract here. The input file limit is 200 MB.
  Ordered references use uploaded file IDs with `purpose=vision`. The app
  sets 30-day expiry on input files. Downloaded output and error files are
  retained in the local library.
- **Google** uses the Developer API Files and Batch services for ordinary
  generation and editing. Choose auto background, history off and no Search.
  The JSONL file contains a copy of the ordered images in each edit request.
  The 100 MB per-request and 2 GB file ceilings include encoding overhead.
  Result lines stream directly into the importer. It saves original image
  bytes and per-request metadata without caching raw Google result files.
- **Both** support up to 500 requests per local plan. Remote jobs can contain
  successes, refusals, missing results and errors. A refusal does not stop a
  provider-hosted job. One request can return multiple images. Its usage counts
  once. Neither service has a live-qualified Batch run in this version.

**Cancel selected Batch** requests cancellation at the provider. Poll again
to check the outcome. Already completed work can still be billed and imported.
The cancel button above the tabs only stops remaining local work. An unsubmitted
job can be cancelled locally.

If the create response is lost, the job stays `submission_unknown`. **Check
remote status** searches up to 1,000 recent jobs using saved ownership details.
You can also supply a remote job ID for verification. If no match is confirmed,
review the provider dashboard before deciding what to do. The app does not
replay an uncertain submission.

Resume only a job known to be unsubmitted. Check its saved estimate and
authorize it again. The app rechecks active limits before resuming and before
remote creation. Changed price settings or an older monthly reservation under
an active guard require a fresh preview. Missing outcomes and refusals with
incomplete usage keep their estimates.

## Gallery and native pixels

Refresh to include new outputs. Filter by provider, model, local creation date, experiment
ID, actual dimensions, or quality; sort newest, oldest, or largest. The grid
shows up to 500 matching thumbnails; filters narrow larger collections.

Thumbnails show the full image with padding and captions below the artwork.
The browser uses 75% of the window height by default. **Browsing area** offers
Compact, Large, and Tall heights; **Thumbnails per row** adjusts thumbnail size.
Use **Fullscreen gallery** for the largest browsing area; press Esc to return.

Click a thumbnail or select an individual image to open its original. At **100%**,
one source pixel maps to one CSS pixel in a scrollable viewport. Browser zoom and
operating-system display scaling still affect physical display pixels. Fit and
25–400% zoom are provided. Side-by-side comparison uses each original independently.
**Download original bytes** does not re-encode the file. You can also open it in
the default desktop viewer, copy the prompt, or reuse settings in Generate.
**Download PNG with prompt & settings** provides a portable copy for reuse without
the database; both downloads appear beneath the original pixel viewer.

## Usage, prices, and local budgets

**Usage & Costs** groups attempts, saved images and costs by provider, model,
experiment, date, resolution, OpenAI quality/moderation, Google thinking and
processing mode. The request table includes model, status and any returned
input, output, image, reasoning or tool token counts. Temporary Search images
are counted separately. Timestamps use UTC. Day and month grouping uses the
configured local timezone at reservation.

The displayed amounts have different meanings.

- **Estimated / reserved** uses the planned request, including inputs, and the
  appropriate Standard or Batch rate. Google uses a model-specific tier table,
  plus planning allowances for text and reasoning. OpenAI uses a grid calculator.
  Prompt byte length and the editable allowance of 4,096 tokens per reference
  are planning assumptions. Pro uses a fixed image input allowance. A Google
  continuation reserves up to its model's documented input ceiling. Search
  plans for three queries without assuming any free quota.
- **Usage-derived** applies the saved rate snapshot once to the provider's
  reported usage. Missing or inconsistent token splits keep the estimate.
  Unexpected extra images can increase the estimate. For Search the token
  subtotal may be available while the overall charge remains estimated,
  because the [reported query list can be incomplete](https://ai.google.dev/gemini-api/docs/google-search#counting-billed-search-queries).
- **Google monthly credit allowance** starts at **$100**. Change it in Settings
  to the amount you want to track. The app subtracts this library's recorded
  and reserved Google spend for the local month. It does not verify Google AI
  Ultra eligibility, promotional credits, balance, renewal date or Cloud billing.
  This is a planning display. To block spending, enable a monthly limit.
- **Actual charges and available credits** come from each provider. Check your
  Google Cloud billing project or OpenAI usage dashboard, particularly after an
  uncertain outcome or when using a key in multiple installations.

Enable **Use Google limit**, **Use OpenAI limit** or the combined monthly limit
independently. An enabled provider limit of zero blocks all new paid work for
that provider. The combined limit must be positive. Save, then preview again.
The warning threshold is advisory. SQLite serializes reservations. An active
limit blocks unresolved prices or an over-budget plan. Interrupted requests
and ambiguous outcomes keep reservations. Actual cost can still exceed a local
estimate and calls made elsewhere fall outside this guard.

See [API notes](API_NOTES.md) for dated rates and assumptions.

## Reliability and local storage

The SDK's automatic retries are disabled. Bounded exponential backoff with jitter
is used only for explicit rate-limit rejection or a connection failure known to
precede transmission. Credits/authentication/validation/refusal failures are not
blindly retried. Timeouts, broken streams, and server errors can have ambiguous
outcomes and are not automatically replayed. Request IDs, error categories,
status codes, safe metadata and attempts remain available for diagnosis.

Original response bytes are decoded and validated, saved under UUID filenames,
and never re-encoded. Thumbnails are separate derived files. A response's usage
is recorded before image decoding/saving, so a corrupt image does not erase its
cost. If saving fails midway, earlier saved images remain available. Files written
before a database failure can remain as orphans; preserve them when investigating.
The application does not auto-delete originals or replay interrupted work.

SQLite uses transactions, foreign keys, WAL mode, and per-operation connections.
An OS-held instance lock permits one process per data directory. On restart,
unfinished Standard requests become `interrupted` and are not resumed automatically.
Submitted Batch jobs keep their remote IDs and remain available for status checks
and imports. Batch creation interrupted before its response is retained as an
unknown submission requiring recovery, not automatic replay.
Back up the entire `data` folder while the application is stopped.

Use **Settings → Restart Workbench** to reload the server and reopen the current
tab on the same port and library. Save draft prompts and settings first.
Restart clears session-only API keys and pending cost previews. If a local queue,
Batch submission, status check, or result import is active, let it finish and
press Restart again. Jobs already running at either provider continue.

```text
app/api/          SDK adapter, payload construction, error classification
app/models/       immutable generation settings and capability validation
app/storage/      SQLite repository, exports, secret redaction
app/processing/   original-byte validation, decoding and thumbnails
app/ui/           Gradio tabs, controls, inspection and cost views
app/defaults/     shipped capability and pricing registries
app/config.py     environment, persistent nonsecret settings, JSON logging
app/costs.py      output estimates and usage-derived accounting
app/experiments.py  experiment matrices and independent sample records
app/service.py    sequential jobs, confirmation, cancellation and persistence
app/providers.py  provider factories and shared adapter boundaries
app/batch.py      durable remote Batch submission, recovery and result import
config/           optional independently updated registry overrides
tests/            offline tests and deliberately gated live smoke test
data/images/      originals, references and labeled demo samples
data/thumbnails/  separate thumbnails
data/experiments/ JSON and CSV exports
data/portable/    PNG copies with embedded prompts/settings; original pixels preserved
data/batches/     private inputs and downloaded OpenAI Batch results
data/previews/    temporary streamed image files (retained until manually cleared)
data/gradio-cache/ local Gradio upload/download cache
data/workbench.sqlite3  persistent records
data/workbench.jsonl    structured diagnostic log, excluding prompts and secrets
```

The server binds only to `127.0.0.1`; public sharing, monitoring, Hub telemetry,
Gradio analytics, and remote fonts/themes are disabled. Confirmed requests send
your prompt, relevant references and settings to the selected providers.
Search is an explicit additional disclosure. Connection tests, status, recovery
and cancellation contact the relevant provider. Metadata and logs exclude
credentials. Git ignores `.env`, runtime data and private local overrides. The local database and
image directory are not encrypted, so use appropriate operating-system access
controls and backups. This is a single-user local tool, not a hosted service.

## Tests and maintenance

```powershell
.\.venv\Scripts\python.exe -m pytest -q -m "not live"
.\.venv\Scripts\python.exe -m ruff check app tests scripts
.\.venv\Scripts\python.exe -m ruff format --check app tests scripts
.\.venv\Scripts\python.exe -m pip check
```

Ordinary tests use temporary storage and mocked transports. Live tests are
**billable**, outside normal development and explicitly opt-in. Choose a single
test file after obtaining approval for that exact provider and request.

### Optional OpenAI live check

This runs one low-quality 1024×1024 OpenAI request under `.validation/live`
with default settings. Clear earlier live overrides before running.

```powershell
$env:WORKBENCH_RUN_LIVE = 'I_ACCEPT_API_CHARGES'
.\.venv\Scripts\python.exe -m pytest -q -m live --run-live tests/test_live.py
Remove-Item Env:\WORKBENCH_RUN_LIVE
```

It defaults to `gpt-image-2.5-flare`; `WORKBENCH_LIVE_MODEL` can explicitly select
another documented model. Retries are disabled for this test. It verifies original
API bytes, image decoding, thumbnail, settings, metadata, reported usage, calculated
cost and exports after reopening storage. `WORKBENCH_LIVE_DATA_DIR` can explicitly
select another data directory, such as `data` to retain results in the normal
gallery; stop the app first because the test takes its single-instance lock.
The default operation is generation. To run exactly one edit instead, explicitly
set `WORKBENCH_LIVE_OPERATION=edit` and `WORKBENCH_LIVE_REFERENCE_ID` to an existing
image ID in the selected data directory. The edit asks for a gold rim on the blue
teacup and additionally verifies that the source is unchanged and the output is
linked to it. Clear those overrides when finished. Streaming, multiple-reference
edits, a controlled model/quality matrix, live delivery of optional provider
moderation details, all snapshots and billing accuracy still need separately
authorized validation.

For explicitly authorized larger probes, the same single-request test accepts
`WORKBENCH_LIVE_WIDTH`, `WORKBENCH_LIVE_HEIGHT`, `WORKBENCH_LIVE_QUALITY`,
`WORKBENCH_LIVE_MODERATION`, `WORKBENCH_LIVE_PROMPT_FILE` (UTF-8) and
`WORKBENCH_LIVE_NAME`. Defaults remain 1024×1024, low quality and `auto`
moderation; no larger request is enabled automatically. Clear
overrides before later smoke tests to avoid reusing expensive settings.

### Optional Google live check

Use a test project with `GEMINI_API_KEY` set. This is a separate authorization
for one paid 1K Google generation. The default model is Nano Banana 3. Set
`WORKBENCH_GOOGLE_LIVE_MODEL` to a supported model if deliberately testing
another model. It saves to `.validation/live-google` unless the live directory
was explicitly overridden. It disables retries. It never submits a Batch job.

```powershell
$env:WORKBENCH_RUN_LIVE = 'I_ACCEPT_API_CHARGES'
$env:WORKBENCH_RUN_GOOGLE_LIVE = 'I_ACCEPT_API_CHARGES'
try {
    .\.venv\Scripts\python.exe -m pytest -q -m live --run-live tests/test_google_live.py
} finally {
    Remove-Item Env:\WORKBENCH_RUN_LIVE, Env:\WORKBENCH_RUN_GOOGLE_LIVE
}
```

To update models or prices, follow [config/README.md](../config/README.md). Never
reuse a different model's output-token formula without official evidence.

## Troubleshooting and limitations

- **Missing key** — Start normally and expand the provider settings at the top.
  **Start Demo.cmd** deliberately disables API access. Check that you saved the
  correct key for this library. If changing `.env`, restart the app.
- **Google model unavailable** — Test the Google connection, verify project
  access and explicitly select an available model. A stored continuation
  also needs a matching project, model and active turn.
- **Google returned text only** — Inspect commentary and any safety information
  in Experiments before considering a new, independently billed request.
- **Authentication/access:** verify the key, API project, model access and any
  organization-verification requirement. The application never substitutes models.
- **Credits/rate limit:** check API billing/limits. Rate-limit retries are bounded.
- **Invalid settings:** read the validation message. PNG compression, transparent
  JPEG, unsupported quality, and incompatible dimensions are rejected locally.
- **Policy refusal:** revise the instruction or references. Changing moderation
  does not remove policy restrictions; there is no automatic moderation fallback.
- **Port in use / instance already running:** open the existing browser, stop that
  instance, or use a separate data directory and `--port`. Do not delete a live
  database or lock file to bypass the instance check.
- **Slow request / timeout:** the default read timeout is 600 seconds. Review the
  saved request and account usage before retrying an ambiguous outcome.
- **Storage error:** check disk space, permissions, and the data directory. Preserve
  saved originals and the database while investigating; no auto-resubmission occurs.
- **Batch result missing or import failed:** inspect Batch details and the saved
  provider errors. Retry import after resolving local storage problems. Do not
  regenerate to repair an import. Unresolved outcomes remain visibly estimated.
- **UI looks stale after a source update:** use **Settings → Restart Workbench**.
  If your running version predates the button, relaunch it once and refresh the tab.
- **4K/streaming:** experimental or model/account-dependent behavior must be checked
  live. Current model pages disagree with the detailed guide about streaming;
  this implementation follows the explicit Images API guide and event schemas.
- **Scope:** no mask-painting editor, Responses API conversations, deterministic
  upscaler, seed emulation, background cloud service, or account-wide billing sync.
  The edit interface supports actual multi-image reference editing.

## Official API sources

For model and pricing review dates, see the registries and [API notes](API_NOTES.md).

- [Google image generation](https://ai.google.dev/gemini-api/docs/image-generation)
- [Gemini Developer API pricing](https://ai.google.dev/gemini-api/docs/pricing)
- [Google Batch guide](https://ai.google.dev/gemini-api/docs/batch-api)
- [Google key setup](https://ai.google.dev/gemini-api/docs/api-key)

- [Image generation guide](https://developers.openai.com/api/docs/guides/image-generation)
- [Image prompting guide](https://developers.openai.com/api/docs/guides/image-prompting)
- [Generate endpoint](https://developers.openai.com/api/reference/resources/images/methods/generate)
- [Edit endpoint](https://developers.openai.com/api/reference/resources/images/methods/edit)
- [Pricing](https://developers.openai.com/api/docs/pricing)
- [Sunburst model](https://developers.openai.com/api/docs/models/gpt-image-2.5-sunburst)
- [Flare model](https://developers.openai.com/api/docs/models/gpt-image-2.5-flare)

Batch support and pricing additionally reviewed October 31, 2026:

- [Batch guide](https://developers.openai.com/api/docs/guides/batch)
- [Create Batch](https://developers.openai.com/api/reference/resources/batches/methods/create)
- [File uploads](https://developers.openai.com/api/reference/resources/files/methods/create)

SDK 2.54 accepts arbitrary size strings but its quality annotations predate `xhigh`
and `max`. The adapter sends those documented strings without modifying SDK types.
Its edit signature lacks `moderation`; the documented SDK `extra_body` extension
adds that API field to the multipart request. HTTP-transport tests verify the
serialized contract. No fallback model, fabricated parameter or custom API host
is used. See [API compatibility notes](API_NOTES.md).
