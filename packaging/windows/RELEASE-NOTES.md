## GPT Image and Google Gemini in one workbench

- Connect OpenAI and Google separately under **Provider connections / API-key settings**. Save a Gemini Developer API key for this session or remember it in Windows Credential Manager.
- Generate or edit with one of six Nano Banana models. The available image sizes, aspect ratios, reasoning and native editing controls follow the selected model.
- Use **Gallery → Use as source in Edit** to refine an original with the other provider. Compare both providers with identical prompts and references, inspect results at original resolution, and export JSON or CSV.
- Track estimated costs and reported usage with per-provider and combined monthly limits. The Google credit allowance is a local planning figure. Check actual credits with your provider.
- Submit supported experiments through the providers' official Batch APIs. Check status, request cancellation or import available results from **Batch jobs** after restarting.
- Google Search is optional and separately confirmed. Search results have a temporary view and stay out of the gallery.

**Qualification** · The Google integration and both hosted Batch workflows have offline coverage. Live provider acceptance, account access, remote delivery and billing remain unqualified. Each paid submission requires confirmation.

### Upgrading on Windows

Quit Workbench and back up the complete library before opening it with this version. Existing OpenAI libraries upgrade automatically. Stored originals and previous portable PNGs remain usable.

- For installed copies, run the new `-setup.exe` and open **GPT Image Workbench** from Start.
- For portable copies, extract the entire `-portable.zip` to a new folder. Open `GPTImageWorkbench.exe` and use **Choose library** to open the existing `data` folder.

Both x64 downloads include Python and are **unsigned**. Windows may show a SmartScreen or unknown-publisher warning. Verify the downloads against `SHA256SUMS.txt`.
