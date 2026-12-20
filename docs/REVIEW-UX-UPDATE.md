# LaVide – Review & Footage Voting UX update

## Purpose

Make video review and footage voting reliable enough that autocut quality can be evaluated consistently. This update changes the review UI only; it does not change the autocut scoring algorithm, render strategy, publishing logic, or add an AI API dependency.

## Video review

- Main review and export cards use `preload="metadata"` and start muted.
- Hover no longer starts videos automatically.
- Source aspect ratio is preserved with `object-fit: contain`; the complete frame remains visible rather than being cropped to a portrait card.
- Quick Review starts muted and resets to muted for every new clip.
- Sound can only be enabled deliberately with the explicit mute toggle or native video controls.
- The mute button follows changes made with native controls.
- The quick-review overlay supports fullscreen and contains the full frame without zoom/cropping.
- Closing the review pauses, mutes and unloads the active video.
- Background videos/audio are paused and muted when the page loses focus or becomes hidden.

## Footage voting

- Clearer separation between overall usability (Yes/No) and descriptive theme tags.
- Searchable tag list grouped into everyday life, mood and music.
- All ten existing tag categories remain available; number keys 1–9 and 0 toggle them.
- Skip records a skipped item without assigning Yes/No and does not immediately show that same item again.
- Skipped items remain unvoted and can be loaded again with the reload-skipped action.
- Video frame uses `object-fit: contain`, explicit audio toggle and fullscreen.
- The player pauses and mutes when the tab/window loses focus.

## Keyboard shortcuts

### Quick Review

- `D` / `→`: Yes
- `A` / `←`: No
- `S`: Skip
- `W`: Undo
- `Q`: Restart
- `E` / `Space`: Play/pause
- `M`: Mute toggle
- `F`: Fullscreen
- `1`–`9`, `0`: toggle theme tags
- `Esc`: close

### Footage voting

- `D` / `→`: Yes
- `A` / `←`: No
- `S`: Skip without vote
- `W` / `U`: Undo
- `Q`: Restart
- `E` / `Space`: Play/pause
- `M`: Mute toggle
- `F`: Fullscreen
- `1`–`9`, `0`: toggle theme tags

## Files changed

- `gui.py`
- `zabery.py`
- `tests/test_review_experience.py` (new regression tests)

## Installation

Use `APPLY-REVIEW-UPDATE.bat` from the root of the update ZIP. It asks for the existing `something-main` project folder and copies only the files above. Existing versions of overwritten files are backed up under `.lavide-backups/review-ux-<timestamp>`.

The installer does not overwrite `.env`, `config.yaml`, `.venv`, `songs`, `strategy`, `footage`, `output`, or databases.
