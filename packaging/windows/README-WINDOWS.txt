GPT IMAGE WORKBENCH

Open GPTImageWorkbench.exe. The launcher opens the workbench in your browser.
Keep the launcher running while you use the workbench. Use Quit Workbench to stop.

Under Provider connections, paste your own OpenAI API key or Google Gemini
Developer API key. Choose Save for each provider you plan to use. Remember
stores each key separately in Windows Credential Manager for this library.
Uncheck Remember for session-only access. Saving a key sends no request.

Choose OpenAI or Google in Generate or Edit/Image to Image. Preview the cost,
then confirm to send your prompt and selected images to the chosen provider.
Google interaction history is optional and stores content at Google. Remote
Batch jobs may continue after you quit. Return to Batch jobs for results.

You can explore and preview costs without any key. Local spending estimates,
limits and Google allowance are independent of invoices and actual credits.
Check API access and billing directly with each provider.

Installed libraries default to %LOCALAPPDATA%\GPT Image Workbench\data.
For portable use, extract the entire ZIP into a writable folder, then open the EXE.
Keep portable.flag and _internal together with the EXE. Its library is in data.
Portable keys remain in Windows Credential Manager on this computer. They do
not travel inside the ZIP or library. Reconnect your key after moving a library.

Choose library in the launcher to open an existing data folder containing
workbench.sqlite3. Close any other Workbench window using that library first. Existing OpenAI
libraries upgrade automatically when opened. Back up before upgrading.
Make backups only while the app is stopped. Images can use substantial space.

The installer preserves your library and settings. For portable updates,
quit, extract the new ZIP to a fresh folder, and choose the existing library.
Uninstalling the program preserves user libraries and saved credentials.
Disconnect and forget the key in the interface before uninstalling if desired.

This distribution is unsigned. Windows may identify it as an unknown
publisher. Download only from the project's Releases page and review SHA256SUMS.

Downloads: https://github.com/deep-blue-zero/gpt-image-workbench/releases/latest
Help: https://github.com/deep-blue-zero/gpt-image-workbench/issues

MIT licensed. Third-party software retains its respective licenses. See
_internal package metadata and Python-LICENSE.txt distributed with the program.
