# GPT Image Workbench

[![Offline tests](https://github.com/deep-blue-zero/gpt-image-workbench/actions/workflows/tests.yml/badge.svg)](https://github.com/deep-blue-zero/gpt-image-workbench/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A Windows desktop workbench for generating, editing and comparing images with
**OpenAI GPT Image** and **Google Gemini (Nano Banana)**. Use either provider on
its own or move a saved image between them. One local gallery keeps the originals,
prompts, settings, edit history and cost estimates.

This independent MIT-licensed project uses Gradio, SQLite, Pillow and the official
Python SDKs. Each provider bills its own project. You supply your own keys.

**Multi-provider preview** · This branch includes Google support. Older Windows
releases have only OpenAI. See [qualification and limitations](docs/TESTING.md)
before spending credits. No live Gemini or remote Batch job has been qualified.

## Features

- **Generate and edit** with ordered drag-and-drop references. Select exact pixel
  dimensions, quality and moderation for GPT Image, or choose Gemini aspect ratio,
  image tier and supported thinking controls.
- **Refine a result** using **Gallery → Use as source in Edit**. Choose the next
  provider and give a new instruction. Each saved result links back to its parent.
- **Compare** an OpenAI and Google configuration on the same prompt and ordered
  references. Repeat independent samples, inspect originals side by side and
  export JSON or CSV with actual dimensions, timings, outcomes, usage and prices.
- **Try Nano Banana 3** for native alpha, layers, cutouts, segmentation, depth and
  normal maps. A separately confirmed Search option displays results once.
- **Run later** using the providers' official Batch services. Preview the price,
  submit, close the app and check or import the remote jobs after restarting.
  The local Standard queue runs requests sequentially at Standard prices.
- **Inspect** uncropped thumbnails and native pixels. Download the untouched
  original, reveal it in Explorer or share a portable PNG with embedded settings.
- **Track spending** with separate provider limits, an optional combined limit,
  per-request price snapshots and an editable local Google credit allowance.
- **Explore offline** with a free inspection sample. Every paid submission
  requires an explicit cost confirmation. Refused or uncertain requests stop
  the queue without switching models or providers.

## Install on Windows

Download the **Windows x64 installer** from [Releases](https://github.com/deep-blue-zero/gpt-image-workbench/releases/latest).
Python and dependencies are included. Check the release notes for Google support.

1. Run the file ending in `-setup.exe` and open **GPT Image Workbench** from Start.
2. In the browser, expand **Provider connections / API-key settings**.
3. Paste your [Google AI Studio key](https://aistudio.google.com/apikey) in **Google API key**
   and choose **Save Google key**. For OpenAI use **OpenAI API key** and **Save OpenAI key**.
   Configure one or both. Leave **Remember** checked to use Windows Credential
   Manager for the selected library. Uncheck it for this session only.
4. **Test Google connection** or **Test OpenAI connection** lists models without
   generating an image. The Google check distinguishes listed and unlisted models.
5. On **Generate**, select a provider and model, enter a prompt and preview the
   estimated cost. Confirm only when you want to send the request.

A subscription or local allowance does not establish API billing eligibility.
Verify model access and credits in the provider's project.
Keep the launcher open and use **Quit Workbench** when finished. It waits for an
active request to save its result and cancels remaining local requests.

Alternatively, extract the complete **portable ZIP** to a writable folder and
double-click `GPTImageWorkbench.exe`. Keep `_internal` and `portable.flag` with it.

The Windows packages are **unsigned**. Windows may show an unknown-publisher
or SmartScreen warning. Release checksums are provided in `SHA256SUMS.txt`.
See [Windows installation, updates, and releases](docs/WINDOWS_DISTRIBUTION.md).

## Run from source on Windows

Use Windows 10/11, Python 3.12 with the `py` launcher and a browser.
Installation downloads Python dependencies. Paid image requests additionally
require a key with access to the selected provider, model and billing project.

Clone the repository, or use **Code > Download ZIP** and extract it:

```powershell
git clone https://github.com/deep-blue-zero/gpt-image-workbench.git
cd gpt-image-workbench
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\Install.ps1
```

The installer creates `.venv`, installs pinned dependencies, and creates `.env`
from `.env.example` only if `.env` does not already exist. The execution-policy
option applies only to this invocation.

1. For a free first look, double-click **Start Demo.cmd**.
2. For normal use, enter keys in the UI after launch or set `OPENAI_API_KEY` and/or `GEMINI_API_KEY` in `.env`.
3. Double-click **Start Workbench.cmd** and open
   [http://127.0.0.1:7865](http://127.0.0.1:7865).
4. Choose settings, preview the estimated cost, and confirm before generating.

Keep the launcher running while using the app. Before stopping it, let the active
request finish so its output can be saved. Closing the browser does not stop a
request. After editing `.env` or updating the source, use **Settings → Restart
Workbench**. The current tab reconnects to the same address and library.
Session-only keys must be re-entered after a restart.

The tested dependency set is in [requirements-lock.txt](requirements-lock.txt).
See the [usage guide](docs/USAGE.md) for detailed workflows and runtime options.

## Supported workflows and limits

| Control | OpenAI GPT Image | Google Gemini |
| --- | --- | --- |
| Models | 2.6 Sunburst/Flare, 2.5 Sunburst/Flare and September 2026 snapshots, GPT Image 2 | Nano Banana 3, 2.1, Pro, 2 Lite, 2 and Original |
| Size | 16-pixel steps, up to 3840 per side and 8,294,400 pixels total | Aspect ratios and tiers by model, up to 8K on Nano Banana 3 |
| Editing | Up to 16 PNG/JPEG/WebP inputs | Up to 14, or 3 on Original. Encoded size limits apply |
| Output | PNG, JPEG or WebP, optional partial previews for single images | Native bytes, possibly several images and interleaved text |
| Model controls | Quality, moderation and optional 2.6 complexity | Thinking, background and stored interactions where supported |
| Official Batch | 2.5 aliases and pinned snapshots | Ordinary generation and editing with supported models |

OpenAI moderation starts at `auto`. Choosing `low` reduces filtering strictness
and content-policy restrictions still apply. Google uses its own safety controls.
The app rejects incompatible settings and never substitutes another model.
Model access, availability and exact output counts can vary by project.

Editing is generative. Repeating the same prompt can change details and dimensions.
The [usage guide](docs/USAGE.md) explains model limits, cross-provider editing,
experiments and billing. See the [API notes](docs/API_NOTES.md),
[provider design decision](docs/ADR-001-providers.md) and
[registry instructions](config/README.md) for implementation details.

## Storage and sharing

The application binds to `127.0.0.1` and is intended for one local user. Publishing
or cloning this repository does not host the application or share an API key.
Each installation supplies its own local configuration. Public Gradio sharing,
analytics, and remote fonts/themes are disabled.

The installer uses `%LOCALAPPDATA%\GPT Image Workbench\data`. Portable and source
installations use their own `data/` folder by default. **Choose library** in the
desktop launcher can open an existing folder containing `workbench.sqlite3`.
Library contents are the same in each distribution:

| Path | Contents |
| --- | --- |
| `data/images/` | Unchanged API originals and imported references |
| `data/portable/` | PNG copies with embedded prompt/settings |
| `data/thumbnails/` | Derived thumbnails |
| `data/workbench.sqlite3` | Requests, images, experiments, prompts, and usage |
| `data/batches/` | Private input JSONL and cached OpenAI Batch result files |
| `data/experiments/` | JSON/CSV exports |

Before upgrading, stop the app and back up the whole library. The first launch
migrates older OpenAI records to schema v3 in place. Portable PNGs
contain the full prompt and selected settings when shared. Original downloads
retain the provider bytes. Portable copies exclude reference files, keys and
Google conversation identifiers. Search results never enter the gallery or exports.

The repository excludes `.env`, runtime data, caches, local registry overrides,
and private development evidence. Cost estimates and the optional local budget
guard are not account-wide billing controls or a provider invoice.

## Development

After running `Install.ps1`:

```powershell
.\.venv\Scripts\python.exe -m pytest -q -m "not live"
.\.venv\Scripts\python.exe -m ruff check app tests scripts
.\.venv\Scripts\python.exe -m ruff format --check app tests scripts
.\.venv\Scripts\python.exe -m pip check
```

CI runs the offline suite on Windows with Python 3.12. It does not receive an API
key or submit paid requests. See [CONTRIBUTING.md](CONTRIBUTING.md) for the project
layout, verification commands, and contribution guidelines.

## License

[MIT](LICENSE). Copyright 2026 deep-blue-zero and contributors.
