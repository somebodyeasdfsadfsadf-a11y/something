# GUI Review Workbench – update notes

## Purpose

This update is strictly a GUI/review-experience iteration. It does not change
caption generation, Thompson sampling/bandit logic, caption quality scoring,
footage ranking, autocut, FFmpeg rendering, Buffer publishing, or analytics.

## Review surfaces

- **Caption Review** keeps its existing moderation queue and batch actions.
- **Footage Review** keeps the existing tag/vote model and local audio preference.
- **Video Review** keeps the existing approve/reject flow, review player, and
  fullscreen player.

All three now follow the same shared visual language already introduced in the
previous review-workbench update.

## Playback behavior

The audio preference is stored under `lavide.review.audio-enabled.v1` and
shared between the parent GUI and the Footage Review iframe. The preference
applies to the next clip, not just the current player.

When the user changes the main LaVide section:

1. all video/audio elements in the parent document are paused;
2. the embedded Footage Review player is told to pause;
3. an open Video Review modal is closed if the user leaves the Video Review
   section.

When the user switches from Video Review to Caption Review, video cards are
paused and an open quick-review modal is closed.

The embedded Footage Review uses a `parentPaused` state. This prevents a late
`loadedmetadata` event from starting playback after its panel has been hidden.
When the user returns to the voting tab, the parent can resume the current item
or reload the queue after the previous queue was exhausted.

Changing sections does not overwrite the user's saved sound preference. A
browser focus/visibility change may temporarily pause and mute media for safety;
the saved setting is re-applied when the app regains focus.

## Tests

Run from `something-main`:

```powershell
python -m pytest -q tests/test_gui.py tests/test_review_experience.py tests/test_caption_review_moderation.py tests/test_pipeline_runs.py tests/test_zabery_model.py tests/test_fronta.py tests/test_zostrih.py tests/test_weights.py --tb=short
```

The test suite checks the shared audio preference, iframe pause/resume contract,
main-section navigation behavior, modal closure, error-message handling,
and embedded JavaScript syntax.
