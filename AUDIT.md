# TDW configuration, SA, and chat-member migration audit

This inventory covers the executable Python, shell, and browser paths in this
PoC. `config/tdw.conf.json` owns global settings; `sa/actions/*.json` owns action
arguments, bounds, examples, results, and readable-presentation metadata;
`ai-staff/*.json` owns AI-member identity, prompts, model settings, activation,
context policy, and permitted requests. The action name, protocol envelope,
SQLite schema, path traversal checks, and input validation remain protocol or
security rules enforced in code.

| Finding in prior implementation | Former location | Current owner and migration | Verification |
| --- | --- | --- | --- |
| Fixed server address, workspace locations, limits, polling, upload sizes, SQLite timeout | `server.py`, browser script | Global JSON config; startup validates required values | Startup config check and isolated API flow |
| Fixed model endpoint and reply instructions | `server.py` | Endpoint/retry settings globally; model, generation options, events, prompts, and context in member JSON | Member discovery and mocked event dispatch |
| Fixed onboarding, first challenge, review labels, extensions, prompt-history limits | `server.py`, browser script | Global JSON config; first challenge enters feed after the human's case description | API/UI review and config validation |
| Processing paths, stages, index chunking, and logs | scripts/server | SA config and SA-owned processing action; existing five scripts remain the processing pipeline | Lifecycle scripts retained; processing flow requires a disposable case |
| Search, context, proximity, saved-search and reading behavior mixed into dispatcher | `sa/engine.py`, prior server | Standalone programs in `sa/actions/` with twin JSON contracts; dispatcher discovers, validates, invokes, and returns | 15 public action fixtures run directly and through TDW |
| Unclear document versus page scope | Public actions | Unit-flexible requests require explicit `search_unit`; document-only and page-only operations declare their unit in their action contract | Document/page distinction, page permalinks, required-unit and proximity tests |
| SA action output shown only as raw JSON | Browser | TDW presentation feature reads labels from action metadata and creates an idempotent readable feed turn from the chosen SA turn | Repeat presentation, source linkage and context exclusion test |
| Human approval work mixed into intake mapping | Intake page/server | Pumbaa submits cited questions and interpretations to a separate review queue; humans approve, reject, or defer; approved decisions enter the feed | Queue submission/decision tests; browser API queue route |
| Human-readable synthesis conflated with evidence retrieval | AI members | Evidence Synthesist is an optional mention-activated member limited to surfaced SA turns; readable SA rendering is a deterministic platform function | Member JSON validation and configured context policies |
| Member-specific code branches | `server.py` | Generic member-file registry and declared activation/event policies | Temporary member and event-dispatch test |
| Fall-only UI and action-specific browser list | Browser code | Generic dashboard action controls use public SA contracts; generic saved searches/reviews | Public action registry test and source inspection |
| Historical action implementation retained for reference | `reference/sa/` | Preserved as archival material; `.dockerignore` excludes it from the running image and the dispatcher only loads `sa/actions/` | Runtime registry and image-build context inspection |
| Raw layout and fixed colors | Browser code | Responsive dashboard with global-config theme palette, keyboard focus and collapsible feed turns | Desktop dashboard inspected in browser; narrow viewport remains unverified |
| Pumbaa reading full incoming files | Previous intake implementation | Pumbaa sees feed context only; uploads stay opaque until an explicit SA result is posted | Context-policy checks; runtime model check still needed |

No unresolved named-member dispatch branch, action default, or action-specific
search algorithm in the dispatcher remains in the tested path. The HTTP API
routes and lifecycle action names are protocol interfaces, not model-directed
interpretation. Keep the user-visible nouns **documents** and **pages**; paths
and extracted-text implementation details stay internal.

Important limits remain: literal retrieval candidates can include negations,
history, and unrelated matches. Complete keyword coverage does not guarantee
semantic recall. Processed-text line coordinates are not verified original
source page numbers. The existing extraction stages can skip unsupported or
image-only source documents; inspect processing logs and coverage before saying
the corpus was completely searched. Automated source-grounding claims have
fixture-level verification. Compose built and runs healthy; browser/API smoke
checks completed on a disposable text case, and the existing Price feed,
document count, queue state, and a prior document permalink were verified after
the rebuild. No model call was made, so live Ollama replies and model grounding
remain unverified. Narrow-screen visual testing and installation on Hannah's
Mac also remain to be done.
