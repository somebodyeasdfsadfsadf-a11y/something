# Publishing Engine – Buffer

The Publishing Engine is the application-facing layer for the existing Buffer adapter. It does not call a generative AI API. It uses the existing `BUFFER_API_KEY` and Buffer configuration already used by LaVide.

## Responsibilities

- Provide a local, read-only snapshot of known posts and account queues.
- Preview the current schedule plan without uploading assets or creating posts.
- Reconcile local post states with Buffer's remote state, with a freshness guard to avoid needless API calls.
- Run the existing queue-filling flow (safety checks, one bounded recovery attempt, account routing, upload and scheduling).
- Record each action in Pipeline Runs and keep a compact local audit trail when Buffer status changes or a status check fails.

## GUI

Open **Buffer / Publishing**:

- **Náhľad plánu**: read-only preflight. It queries Buffer for the connected organization/channels and runs the existing queue planner with `dry=True`. It does not upload media, create posts or write the Buffer manifest.
- **Obnoviť stavy**: requests the remote state for known Buffer post IDs and refreshes the local manifest. By default, a post is not checked more than once per 15 minutes; recently sent posts are not refreshed more than once per day. Use CLI `--force` only when a deliberate refresh is needed.
- **Doplniť frontu teraz**: runs the established publishing flow. This can upload media and create scheduled posts in Buffer. It is the only one of these three actions that creates or changes remote Buffer posts.
- The status table displays local/remote state, retry count, and last check time. If a status check failed, the shortened error is shown under the state; full details are in Pipeline.

Every action launched from the GUI gets a Pipeline run ID. Open **Pipeline** to see stages, duration, logs, warnings/errors and manifest/audit artifacts.

## CLI

Run commands from the project root:

```powershell
python publishing_engine.py snapshot
python publishing_engine.py preview
python publishing_engine.py sync-status
python publishing_engine.py sync-status --force
python publishing_engine.py run
```

`snapshot` is local-only and does not need a Buffer key. The other three commands require `BUFFER_API_KEY`. `preview` reads from Buffer but does not mutate remote or local publishing state. `sync-status` reads Buffer status and updates only local status metadata. `run` may upload video assets and create scheduled posts.

## Local files

- `<publish-folder>/.buffer.json`: existing canonical local manifest, retained for compatibility with the rest of LaVide.
- `<publish-folder>/publishing-events.jsonl`: append-only audit events for Buffer status changes and status-query errors.
- `stav-beh/pipeline-runs/`: detailed run/stage logs, produced by the shared Pipeline recorder.

These are runtime data and should stay on the user's machine. They are not included in source update ZIPs.

## Safety boundaries

- No ChatGPT/OpenAI/generative AI API is used by this module.
- No action is triggered just by opening the GUI or refreshing the local snapshot.
- The preview is read-only and uses the existing `dry=True` planner path.
- Status sync only queries known post IDs and updates local metadata; it does not delete or re-create posts.
- Queue filling is explicit and can upload/schedule content. Keep **Doplniť frontu teraz** as a deliberate user action.
- A single status API failure is recorded and does not stop reconciliation of the remaining posts.
