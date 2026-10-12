# Three evidence challenges: actions, steps, and audit gates

These are investigation procedures, not automatic findings. SA returns deterministic
source text and coordinates. The human and conversational model decide what a
passage means. A search hit is not an event, and a missing hit is not proof of
absence. Source text enters model context only after a bounded SA result is
surfaced in the feed.

The current source coordinates are processed-text **line numbers**. They are
not verified original PDF page numbers. A document is concatenated processed
text; a page is one extracted page. Every unit-flexible action query declares
`search_unit` as `document` or `page`; actions do not select it implicitly.

## 1. Locate fall-related entries

Question: “Show the fall-related entries found by these searches, with the date,
document, page when available, and exact passage.”

1. Run `list-documents` and, when page attribution is needed, `list-pages`.
   Record searchable totals and processing warnings. An upload that produced
   no searchable document/page is outside that search.
2. Run `start-search` with explicit unit and vocabulary, for example:

   ```json
   {"search_unit":"page","terms":["fall","falls","fell","found on floor","slid to floor","lowered to floor"],"whole_word":true,"before":3,"after":3,"limit":10}
   ```

   Terms are literal OR matches. SA saves the full result set and returns a
   numbered batch. Continue with `search-batch` and `search-coverage`, repeating
   the same `search_unit`, until results and coverage are complete. Record the
   exact request and which documents or pages were searched or skipped.
3. Classify hits as possible event, history, precaution, denial, duplicate, or
   irrelevant. Use `read-range` with an explicit unit and one matching document
   or page target to inspect enough surrounding text.
4. List exact passages with returned source links and citations. Put dates
   stated in passages in separate fields; do not infer a date from adjacent text.

**Audit gate 1:** Pagination and coverage are complete, the explicit search
unit and vocabulary are recorded, and each included entry opens to its source.
Check included and excluded examples. Describe the result as “entries found by
these searches,” not “all falls in the case.”

## 2. Reconstruct a fall timeline

Question: “Put documented falls and related assessments, notifications,
interventions, and transfers in chronological order.”

1. Start with the reviewed entry inventory. Use bounded `read-range` calls on
the explicit document or page unit to confirm that each candidate event and
date belong together.
2. Search with `find-lines` using explicit `search_unit` for related terms such
as `assessment`, `physician notified`, `family notified`, `neuro checks`,
`transfer`, and `hospital`. Constrain to a document or page when useful; retain
a case-wide pass for coverage and paginate all results.
3. Use `read-ranges` to compare bounded passages. Keep each source's wording,
date, time, and location separate. Do not merge events because they share a
date or similar wording.
4. Create one row per supported event or documented action. Separate event
time from note-entry time. Leave conflicting times, identity, and follow-up
unresolved where the surfaced evidence does not settle them.

**Audit gate 2:** Every row cites a source passage. Every claimed link between
a fall and later care has its own support. Conflicts and unknown dates stay
visible. Compare the finished timeline against the entry inventory.

## 3. Compare the care plan with documented care

Question: “For each fall-risk intervention in the care plan, what evidence
shows whether it was carried out?”

1. Locate plan passages with `find-lines` and explicit `search_unit` (for
example `care plan`, `fall risk`, `intervention`, and discovered wording).
Read the relevant document/page range for instruction, effective date,
revisions, and subject. Do not treat a proposed or expired plan as operative.
2. Search explicitly for each intervention's operational wording and plausible
variants across relevant records. Preserve the terms, chosen unit, source
coverage, and pagination.
3. Use `read-ranges` to compare plan text with candidate performance,
nonperformance, or contradictory passages, keeping dates and circumstances
visible.
4. Classify each intervention as **documented performed**, **documented not
performed**, **conflicting**, or **not established in the records reviewed**.
Quote and cite both sides when available. Missing documentation alone does not
prove care was not delivered.

**Audit gate 3:** A reviewer can open each plan and care passage. The plan was
applicable at the time; each classification matches the surfaced text; search
limits and contradictory sources remain visible. Human approval records a
human decision, not an expansion of what the source said.

## Current audit point

`start-search`, `search-batch`, `find-lines`, and `read-ranges` provide bounded
evidence operations. `list-documents`, `list-pages`, `read-range`, and
permanent document/page links supply inventory and verification. The model and
human still investigate together; TDW does not automatically deduplicate
events, verify a timeline, or decide whether care was delivered. Original-page
verification, retrieval recall for unexpected wording, processing coverage, and
the evolving Pumbaa map remain audit concerns. Do not call a challenge complete
for a case until its gate has been checked against surfaced sources.
