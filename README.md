# TDW — raw group chat PoC

Start with `PORT=3116 python3 server.py`, then open http://localhost:3116. Restart this command after a laptop reboot. If port 3116 is already in use, choose another `PORT` and open that port instead.
Python standard library only. Processing requires bash, qpdf and pdftotext.
Ollama must be running at localhost:11434 with gpt-oss:120b-cloud available.
Override OLLAMA_BASE_URL, TDW_MODEL, TDW_INTAKE_MODEL, HOST or PORT through environment variables.
The separate intake participant uses TDW_INTAKE_MODEL (defaults to TDW_MODEL).
Set TDW_EXISTING_CASE to an existing case folder to connect it read-only. It
appears by folder name and cannot be uploaded to or reprocessed by this app.

1. Create a case; the model starts onboarding with foundational questions.
2. Upload documents and click Process documents.
3. The Mapping participant reviews processed documents automatically in the
   background and records a short map. Open “Document intake and questions” to
   see only unresolved questions that need user judgment. Long documents are
   limited to the first 24,000 characters for this PoC.
4. Answer a question or approve the model proposal to remove it from the queue,
   add it to the main chat, and include it in user-approved case context.
   Deferred questions remain in the queue. Use “Ask Mapping to reconsider” after
   other documents are mapped.
5. Use the main group chat and SA actions for the investigation as before.

The model can request one action per turn. It cannot run shell commands or access
files independently. The model discusses the action's result and returns control
to the user. SA messages persist in workspace/chat.sqlite; a model failure cannot
erase them. Model prose is a working interpretation, not a verified finding.

Standalone SA: `python3 sa/engine.py CASE '{"action":"find","args":{"text":"CPR"}}'`

Multi-term actions accept `terms` as an ordered list of literal strings:
`find-any` returns documents with at least one term (OR); `find-sequence`
returns documents where at least two terms appear in the supplied order, with
any amount of text between them; `find-all` returns documents with every term
in any order (AND). All are case-insensitive and return matching terms with
line locations. For example, `[Mario, Luis, Rodriguez, Cobos, Silo]` in
`find-sequence` matches a document with `Mario ... Rodriguez` or
`Mario ... Silo`.

`read-file` prints one indexed processed text file verbatim (up to 1 MiB) in a
single SA chat result. This output is not sent to the cloud model. Chat messages
are individually collapsible; the latest message starts expanded.
Each processed document gets a persistent case-scoped permalink such as
`/cases/CASE/documents/ID`. The case keeps the URL-to-document registry outside
the generated search index, so rebuilding the index preserves document links.
The web app resolves the permalink to the actual processed file and serves a
read-only plain-text view in a new browser tab. SA results and the case document
inventory both display these links. The old filename-based `/file` URL redirects
to the permanent link.

The intake page is a separate exception queue. It does not expose the document
mapping workflow. Model-created answers remain proposals until a user approves
them. Only approved answers appear in the group chat and are included as user
context in later model requests. Intake summaries and interpretations are model
work products, not verified findings.

The model-message and direct-SA forms each have collapsible prompt history,
seeded from the existing transcript and limited to the latest ten submissions
for that case and form. Saved prompts are
stored separately in `workspace/chat.sqlite`, shared across cases, and are not
pruned with prompt history. The processed-document list is its own collapsible
section and uses a responsive one- or two-column layout.

Six scripts in scripts/ are unchanged copies from the supplied June 30 backup.
reference/sa preserves that backup's SA directory, including its empty API/engine
and word-context specification. sa/actions/match-word-files is the original sample.
The new dispatcher implements list-files, find, find-any, find-sequence, find-all,
word-context, read-range and invokes the original match-word-files sample. No claim is made that eight complete actions
were present: the inspected standalone backup contains one implementation and one
placeholder. Legacy room/cycle orchestration was not copied.

The inherited scripts skip DOC/DOCX extraction and do not OCR image-only PDFs.
Processing warnings remain visible. Concatenated text coordinates are line numbers,
not verified PDF page numbers. The wrapper archives generated processing/index
directories before a rebuild to avoid the legacy normalizer duplicating PDF pages.
Uploads and old generated data remain intact. Rebuilds consume additional disk.

The full conversation is stored locally; model context is bounded to recent messages
and per-message limits, explicitly marked when truncated. gpt-oss:120b-cloud sends
that context to Ollama cloud. No model key is stored here. This is a local single-user
PoC bound to loopback. The raw UI intentionally shows SA's structured output.

Run tests: `python3 -m unittest discover -s tests -v`.
