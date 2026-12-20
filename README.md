# The Determined Workbench

The Determined Workbench (TDW) helps people investigate large collections of documents with AI specialists while keeping the retrieved evidence visible. Ask a question in the shared conversation, inspect the exact source passages returned by Search Authority (SA), and work with the specialists to decide what to examine next. The human makes the final judgment.

SA performs deterministic, literal retrieval. It owns document intake, processing, indexing, and retrieval, and posts its results to the conversation without rewriting or interpreting the source text. AI specialists can discuss those results and request more retrieval within their configured roles. Their interpretations appear separately from the source material.

![Illustrative conversation showing a source excerpt beside a specialist's interpretation](docs/images/feed-example.svg)

*Illustrative example using invented material. The SA result stays visible alongside the specialist's interpretation.*

## How an investigation progresses

Start with a question, retrieve a bounded set of candidates, inspect relevant passages, and use what they reveal to choose the next request. A source-backed timeline or summary is built from those visible results. TDW supports multiple specialists in the same conversation, including Detective, Auditor, and Evidence Synthesist.

![Question, Search Authority retrieval, source inspection, and human review](docs/images/workflow.svg)

SA actions can also run directly from the command line. In a local performance experiment, `count-occurrences` searched 138,168 extracted page files for the literal term `pressure` in 0.785 seconds of action time. The files comprised 1,368 original pages plus 100 copies of each page. The matching-page and occurrence counts scaled by the expected factor of 101. This measures search on already extracted text, including duplicate content.

![Measured count-occurrences result for an expanded corpus](docs/images/performance.svg)

## Run with Docker Compose

The current Compose service uses Linux host networking to reach the host's Ollama service at `127.0.0.1:11434`. It binds the configured local address, currently `http://127.0.0.1:3116/`. Stop a prior server using that port before starting Compose.

Copy `.env.example` to `.env` and set `TDW_UID` and `TDW_GID` to the owner of `workspace/`. Then, from this repository:

```sh
docker compose up -d --build
docker compose ps
```

Open [the dashboard](http://127.0.0.1:3116/). View service output with `docker compose logs -f tdw`; stop the service with `docker compose down`. Cases, chat, searches, decisions, and stable source links live in the mounted `workspace/` directory and survive image rebuilds. Do not use `down -v` to manage case data. The image includes the PDF utilities used by SA's existing processing stages.

The container reads `config/tdw.conf.json`. Restart Compose after config edits; rebuild after code or Dockerfile edits. This Compose setup is for a Linux development host. The final Mac install requires checking host networking and Ollama connectivity on that machine.

For direct local development, stop Compose and run `python3 server.py`. The complete global configuration is required; startup fails when it is missing or invalid. `TDW_CONFIG=/path/to/tdw.conf.json` selects an alternate complete configuration for disposable tests.

## A case and its feed

Create a case, write the one best-effort case description, upload documents (optional descriptions are human-provided context), and process them. Upload and processing do not ask an AI member to read the source. The first challenge is a provisional case snapshot built together from the user's account and bounded material explicitly surfaced by SA.

The Detective can propose one structured SA action as part of its reply. The feed shows that proposal linked to the Detective turn; the member JSON sets whether it runs automatically or waits for the user's one-click action. SA's result is posted to the shared feed so every member can discuss the same deterministic output. Every search/read query declares `search_unit` as `document` or `page` whenever the action supports both. A document is processed concatenated text; a page is an extracted page. Returned permanent document and page links open read-only text outside model context.

Click the friendly icon on an SA turn to append a deterministic, human-readable view as a TDW feed turn. This is a platform function, not an AI member. The raw SA turn stays the original result. The rendered turn links back to it and is excluded from member evidence context.

Mention `@evidence_synthesist` to ask the separate constrained synthesis member to work only from supplied SA result turns. Mention `@casebook review` to route the current living Casebook to the Auditor; the audited Casebook is then refreshed in place.

## Component contracts

Every `sa/actions/<name>.json` defines action arguments, required fields, bounds, examples, results, and optional presentation metadata. Its matching standalone executable reads a versioned JSON request from stdin and writes a versioned JSON result to stdout. Errors use the same envelope and a nonzero exit. You can run an action without TDW, for example:

```sh
printf '%s\n' '{"version":1,"case":"Demo","args":{"search_unit":"page","terms":["fall","hip"],"whole_word":true,"before":2,"after":2,"offset":0,"limit":20}}' | sa/actions/find-lines
```

The SA dispatcher discovers, validates, and invokes action programs. The dashboard discovers available public actions, descriptions, and examples from their JSON contracts. Private lifecycle actions handle case creation, deletion, uploads, processing, and bounded document/page streaming. SA's processing action runs the existing five-stage shell pipeline.

Each `ai-staff/*.json` defines one AI chat member's identity, prompt, model,
response schema, events, activation, context policy, and permitted requests.
Add a valid file and restart to register another member. SA remains an
independent system and appears in the feed under its SA identity; it is not an
AI member.

## Verification

Run:

```sh
python3 -B -m unittest discover -s tests -v
docker compose config
```

The fixture tests compare public actions run directly and through the TDW dispatcher; exercise explicit document/page scope, proximity, saved searches, coverage, links, feed presentation, member handoff, living turns, and audit routing. For end-to-end acceptance, build and run Compose on a host with a reachable Ollama service, then test a disposable case through creation, description, upload, processing, search, readable presentation, and case deletion. See [AUDIT.md](AUDIT.md) for migration status and [CHALLENGE_WORKFLOWS.md](CHALLENGE_WORKFLOWS.md) for the three evidence investigation procedures.
