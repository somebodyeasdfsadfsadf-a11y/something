# Caption moderation (offline)

LaVide now has a caption review queue under **Kontrola videí → Captiony**.

## Data flow

1. Local generation uses `tools/captions_bandit.py` with the project's existing lyric hooks, screen/caption templates and hashtag sets. It does not call ChatGPT, an external API or the network.
2. Generated candidates are stored in `strategy/caption-review.sqlite3` with `pending` status. This step does not edit the live `strategy/captions.csv`.
3. CSV imports go to the same pending queue. Required columns are `lyric_ref`, `on_screen_text`, and `caption`; optional columns include `hook_id`, `hashtags`, `niche`, `format`, and `slot`. The selected song is used to validate that `lyric_ref` belongs to one of that song's active hooks in `strategy/hooky.csv`.
4. Approving a candidate appends it to `strategy/captions.csv`. The existing renderer reads that file, so approved candidates are eligible for future renders. Rejected and pending candidates remain outside the renderer's live caption library.

## Moderation controls

- Individual cards: approve or reject one candidate.
- Page selection: select pending candidates on the visible page.
- Filter selection: select up to 1,000 pending candidates across all pages matching the chosen song, niche and search term. Selecting a new filter replaces the previous bulk selection, so old selections cannot accidentally leak across filters.
- Quick review: keyboard-driven moderation (D approve, A reject, S skip, W undo). Decisions remain staged in the browser until **Uložiť rozhodnutia** is clicked. Closing asks whether to save or discard them.
- Mixed batch save is atomic across the pending moderation database and active CSV. Duplicate content (same song, on-screen text and caption) is not appended twice.

## Scale limits and honest expectations

The local generator is deterministic template composition, not a language model. Its unique output is limited by the number and diversity of configured hooks and templates. Asking it for 500 candidates does not guarantee 500 distinct outputs. When more material is available from a different workflow, import it as CSV and moderate it in batches. The UI can import up to 5,000 rows per file and the batch moderation action is capped at 1,000 decisions.

## Recommended process

1. Generate a small local batch or import a CSV.
2. Filter by song/niche, review cards or use Quick review.
3. Save a batch of decisions.
4. Verify the approved counter and active captions count.
5. Render one test video and verify the resulting text/caption before using a larger batch.
