# LaVide – first rework slice

This is an incremental refactor of the uploaded source archive, not a complete rewrite of LaVide.

## Goal of this slice

Make the local curated footage library a first-class, explicit source and remove footage acquisition from the rendering path. Rendering must operate on already indexed clips; downloading/importing assets must be a separate user-triggered action.

## What changed

- `lavide.py render` no longer invokes the automatic `footage/vstup/` import.
- `zabery.apply_to_variants()` only selects from the existing catalog. Its insufficient-footage fallback no longer starts Internet Archive, Pexels, or Pixabay acquisition.
- Added `python zabery.py library-import [--dir PATH] [--min-duration SEC]`.
  - Default folder: `footage/library/`.
  - Each video file is registered as one independent asset; it is not cut, moved, renamed, or transcoded.
  - Import reads technical metadata via `ffprobe`; it does not decode video frames or run CLIP.
  - IDs are stable for a relative file path. Unchanged files are skipped; changed files are updated without changing their ID or votes.
  - Folder/file names become searchable tags, and recognized folder terms are mapped to existing niches.
- Added source type `library`, independent from `vlastne`, `archive`, and stock.
- The default configuration enables the curated library and gives it priority. A montage stays within one source type; it won't mix a curated local library clip with an archive/stock clip.
- Curated library clips are not sent through the expensive scene/CLIP quality scans by default; the assumption is that the user has already curated them.
- The GUI has explicit actions to import/refresh and open `footage/library/`. Old acquisition stays available as an optional action, not an implicit dependency.
- The old upload prompts for long personal footage are hidden while `zabery.vlastne: false`.
- The old downloader is no longer restarted automatically by the watchdog unless `zabery.auto_restart_acquisition: true` is explicitly configured.
- Running `python zabery.py` without a subcommand only prints help. It does not acquire or import media.
- `footage/library/` is ignored by Git except for `.gitkeep`, so a large personal media library is not pushed with source code.

## How to use the local library

1. Copy finished clips into `footage/library/`.
2. Use meaningful subfolders as tags, for example:

   ```text
   footage/library/
     city/rain/001.mp4
     introvert/night/002.mp4
     music/rehearsal/003.mp4
   ```

3. In the GUI, click **Importovať / obnoviť knižnicu**, or run:

   ```bash
   python zabery.py library-import
   ```

4. The autocut/render pipeline will use the indexed library. The library import itself does not fetch clips from the Internet.

## Verification

Passed in the provided environment:

- `python -m py_compile *.py`
- `pytest -q tests/test_zabery.py tests/test_montaz16.py tests/test_vzorka.py` – 55 passed
- `pytest -q tests/test_vstup.py -k auto_vstup` – 1 passed, 9 deselected
- `pytest -q tests/test_gui.py` – 24 passed, 2 subtests passed
- `python zabery.py --help`
- `python zabery.py library-import --help`

A full test-suite run was attempted but exceeded the available 120-second command window; it is not claimed as fully passing. GUI behavior has compile coverage but has not been manually exercised in a desktop browser here.

## Deliberately not done yet

This slice does not yet redesign the whole UI into the final four work areas, nor does it complete the separate content-generation, Buffer publishing, or analytics modules. Those should be extracted behind stable interfaces in later, independently testable steps. Automatic downloading and automated classification also remain optional legacy features for now.

## Source note

The supplied archive was named `something-main.zip`. The changes are based on that uploaded archive; the archive itself does not prove that it contained the GitHub `rework` branch.


# LaVide – observability slice

## Goal

Make the pipeline debuggable from the GUI. A run must show what started, which phase is active, how long each phase took, what failed, and which outputs were produced. This is additive to the local footage library work; it does not change content strategy, publishing rules, or analytics calculations.

## What changed

- Added `pipeline_runs.py`, an append-only JSONL run recorder stored in `stav-beh/pipeline-runs/` (local and ignored by Git).
- Every GUI-launched job receives a run ID. Its subprocess gets `LAVIDE_PIPELINE_RUN_ID` and can append detailed events to the same run without overwriting the parent process state.
- Command steps record start/end status, duration, and redacted stdout/stderr lines. Raw command arguments and environment variables are never logged. Common API-key, token, bearer, GitHub-token and secret patterns are redacted.
- `lavide.py render` records preparation, local footage selection, each individual output video, skipped clips, and the saved variants manifest. Direct CLI renders create their own report; GUI renders attach to the GUI job report.
- Added GUI **Pipeline** tab and read-only endpoints `/api/pipeline/runs` and `/api/pipeline/run`. The page shows recent runs, running/success/error status, per-step duration, warnings/errors, logs, output sizes, and links to generated MP4 files. It refreshes while open.
- Run files are append-only event streams so the GUI parent process and its worker subprocess can safely add events to the same report.

## Where reports live

```text
stav-beh/
  pipeline-runs/
    <run-id>.jsonl
    <run-id>.lock
```

These files are intentionally local and excluded from Git. The GUI is the normal way to inspect them; raw JSONL is available for deeper debugging.

## Verification

Passed: `python -m py_compile gui.py lavide.py pipeline_runs.py tests/test_pipeline_runs.py tests/test_gui.py`; focused tests for pipeline recorder, GUI job tracking, API endpoints and JavaScript parsing, render sampling, render, and montage: **52 tests passed**.

A complete `python -m unittest discover -s tests -q` was attempted twice but exceeded the available 300-second execution window while running the broader legacy suite. Therefore the full repository suite is **not claimed as passing**. No real FFmpeg export or Buffer upload was executed as part of this source-level verification.

## How to use

1. Start the GUI with `gui.bat` as usual.
2. Start a render, weekly batch, Buffer sync, or another task from the GUI.
3. Open **Pipeline**. The latest run appears at the top; select it to inspect steps, logs, and outputs.
4. Open generated MP4s directly from the output list.

## Content Generation milestone

- Added `content_engine.py` as a standalone draft/validation/approval module.
- Added a Content Studio panel inside the existing **Týždenná dávka** tab; no new top-level tab is added.
- Generation runs in a background thread and writes a persistent Pipeline run with stages, logs and draft artifact.
- Drafts are stored under `content/drafts/` (Git-ignored). Live `strategy/captions.csv` is unchanged until explicit per-item approval.
- Approval exports to `strategy/captions.csv` and `strategy/content-briefs.csv`; the three files are committed together with rollback on write failure.
- Pixabay/Pexels remain optional: local footage library, autocut and rendering do not require stock API keys.
- External API calls were not made during tests. Tests use a fake provider. Real model/provider configuration must be supplied locally in `.env`.

# Publishing Engine milestone

## Goal

Put Buffer queue operations behind a small application-facing module and make publishing state visible in the existing GUI and Pipeline tab, without introducing any generative AI API dependency.

## What changed

- Added `publishing_engine.py` as the application-facing facade over the existing Buffer adapter.
- Added a local-only publishing snapshot endpoint and a Buffer status table in the existing Buffer / Publishing section.
- Added explicit **Náhľad plánu** and **Obnoviť stavy** actions alongside the existing queue-fill action.
- The preview uses the existing planner in dry mode; it does not upload or create posts.
- Status sync checks known remote post IDs, skips recently checked posts by default, continues after individual API errors, and records status changes/errors in `publishing-events.jsonl`.
- Buffer queue fill now records explicit Pipeline stages for validation, safety checks, recovery, account routing, uploads, post creation and plan/manifest export.
- Buffer manifest writes are atomic to reduce the chance of corruption if the process is interrupted.
- The GUI shows current state, retry count, last check time and a shortened status-check error. Full details remain in Pipeline.
- The changes use the existing Buffer API configuration only. No ChatGPT/OpenAI API calls were added.

## Verification

- `python -m py_compile gui.py publishing_engine.py tools/buffer_fronta.py publikovanie.py` passed.
- Focused Buffer, publishing, Pipeline, GUI, Content Studio regression, and footage-selection suites: **91 tests passed** before the final two publishing GUI endpoint tests were added.
- After the added publishing API/UI tests and status-state fixes: the focused Publishing Engine + GUI checks passed (**8 tests** in the latest focused run).
- A wider legacy suite run exceeded the command time limit in an existing slow footage-import test. The complete repository suite is therefore not claimed as passing.
- Tests use mocked Buffer responses. No live Buffer upload, deletion, or scheduled post was created during verification.

## Deliberately not changed

- Content Studio / `content_engine.py` is preserved as the existing installed feature, but this Publishing Engine milestone does not call it and does not need a ChatGPT/OpenAI API key.
- No major navigation redesign was attempted; the overall GUI tab cleanup remains a later milestone.
- Automated footage acquisition remains postponed; the local curated footage library and autocut stay as they are.
