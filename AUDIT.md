# TDW migration audit

This inventory covers the executable Python, shell, and browser paths in this
PoC. Component contracts are `sa/actions/*.json` and `ai-staff/*.json`;
`config/tdw.conf.json` is the only global settings file. The action names,
protocol version, database schema, request-envelope fields, path traversal
checks, and input validation remain enforced as protocol or security rules.

| Finding in prior implementation | Former location | Owner and migration | Verification |
| --- | --- | --- | --- |
| Fixed server address, workspace locations, limits, polling, upload sizes, SQLite timeout | `server.py`, browser script | Global config; `tdw_config.py` rejects missing or invalid required keys | Startup validation, isolated server and browser flow |
| Fixed Ollama endpoint, model choice, request timeout, response instructions | `server.py` | Endpoint and timeout in global config; model, temperature, prompts, events, context policy in `ai-staff/*.json` | Temporary member discovery and dispatch test; live Detective reply |
| Fixed onboarding text, review names, upload extensions, prompt-history limits | `server.py`, browser script | Global config, sent to dashboard where relevant | Browser case creation, upload, prompt and review API checks |
| Fixed processing paths, stage order, index chunking, log markers | `scripts/*.sh`, prior server flow | SA processing action and global path/stage settings; five existing stage programs remain SA's pipeline | Disposable upload, processing, reprocessing and permalink test |
| Search, context, proximity, saved-search and read logic mixed into dispatcher | `sa/engine.py`, prior server | Standalone SA executables with same-name JSON contracts; `sa/dispatcher.py` only discovers, validates and invokes | Direct-versus-TDW parity for every public action, errors, pagination, coverage, `fall`/`hip` regression |
| Case creation, upload, source inventory, document reading and permalink handling in TDW | `server.py` | Private SA lifecycle/read actions; TDW only moves upload bytes to a bounded transfer and streams SA document chunks to a read-only tab | Isolated lifecycle and browser action flow; stable ID across reprocessing |
| Member-specific branches and direct model handling | `server.py` | Generic `chat_members.py` event dispatcher; member definitions in `ai-staff/` | Temporary member JSON participates on declared SA result, no loop |
| Fall-only UI panel and fixed action menu/examples | browser script | Generic saved-search panel and action choices/help/examples from SA contracts | Browser search result and temporary-action discovery test |
| Raw layout and fixed colors | browser script | Three-panel responsive dashboard; palette from global config | Desktop and 390px layout inspection, keyboard focus CSS check |
| Legacy intake worker read entire files and wrote unsupported interpretations | `web/intake.html`, prior server routes | Retired; historical tables and turns retained, page redirects to feed; member context excludes those turns | Existing schema remains; test checks new member context from surfaced feed only |

No unresolved hardcoded prompt, tunable setting, action implementation in the
runner, or named-member dispatch branch remains in the current executable path.
The HTTP route names and internal SA lifecycle action names are protocol
handoffs, not configurable UI actions. Per-action default values and bounds
live in each contract; direct executables and TDW receive identical requests.

Scope limits: a deterministic text search returns candidates, including
negative statements or unrelated uses of a word. It does not certify that all
fall events were found, or that an answer is legally or clinically correct.
Processed-text line citations are not verified original page numbers. The
inherited extraction stages can leave some uploads unsearchable; review SA's
processing log and search coverage before making completeness claims.
