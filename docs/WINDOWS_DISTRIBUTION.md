# Windows distribution

Windows x64 is the packaged target. The installer and ZIP include Python, Gradio,
Pillow, SQLite, the OpenAI and Google Gen AI SDKs, Tk, registries and UI assets. Source
installation remains supported. Other OS/CPU packages are deferred.

## Installation and library storage

- **Installer:** run the `-setup.exe` release asset. It installs per user, creates
  a Start menu shortcut, and does not require a Python installation.
- **Portable:** extract the whole `-portable.zip` into a writable directory, then
  open `GPTImageWorkbench.exe`. Running directly inside a ZIP is unsupported.
- The installer defaults to `%LOCALAPPDATA%\Programs\GPT Image Workbench` for code
  and `%LOCALAPPDATA%\GPT Image Workbench\data` for the library.
- A `portable.flag` beside the executable selects `data` beside the executable.
  Portable mode never stores API keys in files; saved keys stay in the Windows vault.
- **Choose library** selects an existing data directory (the folder containing
  `workbench.sqlite3`), or a new empty folder. This preserves existing source-checkout
  libraries without copying or rewriting their images. Credentials are scoped to
  the selected library path. Each provider has its own vault target. Moving a library requires
  reconnecting its keys. The original OpenAI target and library path are unchanged.
- A missing selected library produces an error instead of silently making a new one.
- Launching the desktop app again opens the existing browser instance for that library.
  If the owner is a source checkout older than 0.2.2, close it before opening the desktop app.
- **Settings → Restart Workbench** reopens the current tab on the same port and
  library. Images, saved settings, and remembered API keys survive a restart.
- Closing the browser leaves the application running. Quit using the launcher;
  an in-flight call finishes and saves its result before exit. Remote Batch jobs
  continue at the selected provider after the desktop app closes.

Before opening an older library, close all Workbench instances using that folder
and make a complete backup. Opening it applies schema v3 locally. Existing OpenAI
images, request history, estimates and Batch identifiers stay in place.
If you need to roll back, restore the backup with the previous application version.

## Updates and uninstall

Use **Downloads and updates** in the launcher to open the current GitHub Release.
Automatic background updating is not implemented.

Quit Workbench, then run the new installer. Program files are updated separately
from the library. The installer refuses to replace a running packaged application.
The uninstaller removes installed program files and preserves libraries and vault
credentials. Use each provider's **Disconnect and forget** button before uninstalling
to remove its saved key. Back up libraries with the application stopped.

For a portable update, extract the new ZIP to a fresh folder and use **Choose
library** to open the old `data` directory. Do not replace a folder while it is running.

## Building locally

From a Windows source checkout with Python 3.12:

```powershell
python -m pip install -r requirements-lock.txt -r requirements-build.txt
python -m pip install --no-deps -e .
$compiler = ./scripts/install_inno.ps1 -ToolsDir "$env:TEMP/workbench-build-tools"
python scripts/build_windows.py --iscc "$compiler"
python scripts/smoke_windows.py
```

Inno Setup 7.1.1 is downloaded from its official GitHub release and verified with
a pinned SHA-256 before installation. PyInstaller and build hooks are pinned.
Build outputs are restricted to `build/` and `dist/`. Only explicit application
resources and dependencies enter the bundle; local `.env`, libraries, and private
development receipts are excluded. Third-party license files accompany the runtime.

The package smoke test compares the setup file and ZIP against `SHA256SUMS.txt`
before either runs. The validation report records both digests and, on GitHub
Actions, the commit used by the workflow. A local report leaves the workflow
commit empty. The hashes identify the tested files and do not establish a
publisher's identity.

The package smoke test launches both distributions with Python removed from the
child process PATH. It checks the embedded interpreter, Tk, Credential Manager,
HTTP UI, restart into a fresh process on the same port, local image storage,
upgrade preservation, and uninstall preservation.
All sample images are generated locally; no API key or paid request is used.

The frozen smoke test also loads both provider registries and SDKs, uses disposable
credential namespaces, opens an OpenAI-only v2 fixture and validates migration to
v3. It makes no provider requests. Both distribution formats keep their existing
data-directory rules and require the full bundled `_internal` directory.

## Automated GitHub Releases

**Actions → Windows release → Run workflow** builds both packages. Leave Publish
unchecked for validation/downloadable workflow artifacts only. Check Publish on
`main` to create the versioned GitHub Release after all checks pass.

Alternatively, pushing a `vX.Y.Z` tag triggers automatic publication. The tag must
match `project.version` in `pyproject.toml`. Before each release, update that version,
the changelog, and `packaging/windows/RELEASE-NOTES.md`. Existing releases are never
overwritten automatically; use a new version when changing distributed files.

The workflow tests offline, builds on Windows, tests the actual installer and ZIP,
and uploads them with `SHA256SUMS.txt`. Test reports are retained as workflow artifacts.
It uses GitHub's repository token for publishing and does not need either provider key.

## Signing

These initial packages are **unsigned**. The release notes clearly disclose this;
Windows may display SmartScreen or an unknown-publisher warning. A signing identity
has not been configured. Signing can be added to the workflow once the maintainer
has a certificate or signing-service account; checksums are not a publisher signature.
