# The Determined Workbench

TDW is a local group conversation for a human investigator, configurable AI chat
members, and Search Authority (SA). TDW keeps the shared feed, dispatches member
events, and hands source-data work to SA. SA alone creates case storage, processes
and indexes uploads, searches and reads processed text, and issues permanent
document links. SA returns deterministic data; it does not interpret the case.

## Run with Docker Compose

The current Compose deployment uses Linux host networking so the container can
reach the host's Ollama gateway at `127.0.0.1:11434`. It serves TDW only on the
configured local address, currently `http://127.0.0.1:3116/`. The previous
non-container server must be stopped before starting Compose on the same port.

Create an ignored `.env` from [.env.example](.env.example). Set
`TDW_EXISTING_CASE_DIR` to the absolute path of the processed Price case and
`TDW_UID`/`TDW_GID` to the owner of `workspace/`. On Pablo's current machine,
this `.env` has already been created. From this repository directory:

```sh
docker compose up -d --build
docker compose ps
```

Open [the dashboard](http://127.0.0.1:3116/?case=price). Use
`docker compose logs -f tdw` to inspect startup or processing errors, and
`docker compose down` to stop the service. Do not use `down -v` to manage case
data; the Compose service bind-mounts the existing `workspace/` directory so
chat, searches, reviews, cases, and document IDs survive image rebuilds. The
external Price case is mounted read-only. The image includes `qpdf` and
`pdftotext` for SA processing; the host Ollama service must be running with the
model selected by `ai-staff/detective.json` (`gpt-oss:120b-cloud`).

The container reads [config/tdw.conf.json](config/tdw.conf.json) as its global
configuration. At startup its entrypoint writes one temporary runtime copy
with the existing-case path changed to the container mount. Other settings,
including the model service URL, remain as configured. Edit the global file
and restart Compose to apply configuration changes; rebuild when code or the
Dockerfile changes. This Compose file targets Pablo's Linux development host;
Mac deployment will need its host-networking and Ollama access checked before
installation.

For a direct Python run, use `python3 server.py` with Compose stopped. The
configuration is required; startup fails if it is missing or malformed.
`TDW_CONFIG=/absolute/path/to/tdw.conf.json` selects an alternate *complete*
configuration for disposable tests.

Create a case, supply the one best-effort case description, upload files with
optional human descriptions, then process. Upload and processing do not ask an
AI member to read whole files. A human or member can request a bounded SA action
in the shared feed. Actions return cited processed-text line ranges. A literal
match is a search lead, not a verified event or conclusion. Full processed
documents open read-only in separate tabs and do not enter model context.

## Component contracts

Every `sa/actions/<name>.json` describes one action's arguments, defaults,
bounds, result shape, and UI example. Its matching executable
`sa/actions/<name>` reads a versioned JSON request from stdin and writes a
versioned JSON result to stdout. An error uses the same envelope and exits
nonzero. For example:

```sh
printf '%s\n' '{"version":1,"case":"Demo_3","args":{"terms":["fall","hip"],"max_gap_lines":1}}' | sa/actions/find-near
```

The generic SA dispatcher validates and invokes these executable contracts.
The dashboard discovers chat-visible actions from the same contracts. Lifecycle
actions for case creation, upload, processing, inventory, and document streaming
are private to TDW's orchestration; an AI member cannot request them. SA's
processing action runs the five existing stage scripts and preserves the prior
generation if a stage fails.

Each `ai-staff/*.json` defines a member's identity, prompt, model, subscribed
events, thread context policy, and permitted public SA requests. Add a valid
file and restart to enable another member. The Detective is the initial member.
SA is an independent system, displayed under its SA identity rather than
configured as an AI member.

The dashboard has case and documents at left, one collapsible group feed in
the center, and message and SA controls at right. On narrow screens these stack.
Saved prompts, search snapshots, review labels, source links, and progress remain
available. Search coverage reports which indexed processed files were searched
and which could not be searched. The permalink registry retains each processed
file's ID across reprocessing; the legacy `/file?case=...&file=...` URL redirects
to the permanent URL. Source coordinates are processed-text lines; original page
numbers require separate verification.

Existing chat, prompts, search snapshots, reviews, and legacy intake tables
remain in their SQLite databases. The retired intake page redirects to the
group feed; old intake turns remain visible but are excluded from new member
context. The former whole-document SA chat action is unavailable. Read-only
document tabs still expose the full processed text to the human.

## Checks

Run `python3 -m unittest discover -s tests -v`. The tests use disposable cases,
compare standalone and TDW-invoked action results, regress whole-word
`fall`/`hip` proximity, exercise the five-stage lifecycle and permalink
stability, and verify temporary action and member discovery. See
[AUDIT.md](AUDIT.md) for the migration inventory and
[CHALLENGE_WORKFLOWS.md](CHALLENGE_WORKFLOWS.md) for the evidence challenges.
The inherited extractor may skip DOC/DOCX or image-only PDFs; processing logs
and coverage must be reviewed before claiming corpus completeness.
