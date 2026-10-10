# Three evidence challenges: actions, steps, and audit gates

These are investigation procedures, not automatic findings. SA returns deterministic
source text and coordinates. The human and conversational model decide what a
passage means. A search hit is not an event, and a missing hit is not proof that
an event did not occur. Record text is sent to the conversational model only
when that model is asked to discuss the returned SA result.

The current source coordinates are **processed filenames and line numbers**.
The pipeline has not verified original PDF page numbers. Do not relabel line
numbers as pages in an answer or report.

## 1. Locate fall-related entries

Question: “Show every fall-related entry, with its date, source, and passage.”

1. Run `list-files` through all pages of the file inventory. Note the total
   searchable files and processing warnings. An uploaded file that did not
   produce searchable text is outside this search.
2. Run `start-search` across the case using an explicit vocabulary, for example
   `{"terms":["fall","falls","fell","found on floor","slid to floor","lowered to floor"],"whole_word":true,"before":3,"after":3,"limit":10}`.
   The terms are literal OR matches. SA saves the complete hit list once and
   returns a numbered first batch. Use `search-batch` with the run ID and
   `next_offset` until `complete=true`; use `search-coverage` if the document
   list exceeds 100. Record the search request, files searched or skipped, and
   total matching lines. Broaden the vocabulary as records reveal other wording;
   each additional query is a separate saved run with its own coverage boundary.
3. Classify each matching passage as a possible event, background/history,
   precaution, denial, duplicate, or irrelevant text. Read more with
   `read-range` when the small context window does not establish meaning.
4. Produce an entry inventory with exact quoted text and SA's document link and
   line citation. Put any date stated in the passage in a separate field; do
   not infer a date from a nearby entry without checking its context.

**Audit gate 1:** The search is fully paginated, the count of processed files
searched is recorded, the vocabulary is explicit, and every listed entry opens
to its source passage. Review at least one rejected hit and one included hit
against the processed file. Label the result “entries found by these searches,”
not “all falls in the case.”

## 2. Reconstruct a fall timeline

Question: “When did the falls and related assessments, notifications,
interventions, and transfers occur?”

1. Start from the audited entry inventory. For each candidate event, use
   `read-range` to inspect enough surrounding text to determine whether the
   event actually happened and whether the date belongs to that event.
2. Search again with `find-lines` for linked activities and synonyms such as
   `assessment`, `physician notified`, `family notified`, `neuro checks`,
   `transfer`, and `hospital`. Constrain to a file when useful, but retain the
   case-wide search pass for coverage. Paginate all results.
3. Use `read-ranges` to display up to eight bounded passages together when
   comparing accounts of the same proposed event. Keep each source's wording,
   date, time, and line location separate. Do not collapse different events
   because they share a date or similar language.
4. Build the timeline with one row per supported event or documented action.
   Record event time separately from note-entry time. Mark conflicting times,
   unclear identity, and missing follow-up as unresolved rather than choosing
   an unsupported account.

**Audit gate 2:** Every timeline row has a source passage. Each claimed link
between a fall and later care identifies the supporting record. Conflicts and
unknown dates remain visible. A second pass checks the timeline against the
entry inventory so no included event disappears during synthesis.

## 3. Compare the care plan with documented care

Question: “For each fall-risk intervention in the plan, what does the record
show was done?”

1. Locate plan passages with `find-lines` (for example `care plan`, `fall risk`,
   `intervention`, and the specific intervention wording discovered). Open the
   plan with `read-range` to capture the instruction, effective date, revisions,
   and applicable patient or facility. Treat a proposed or expired plan
   separately from an operative plan.
2. Search `find-lines` for each intervention's operational wording and plausible
   variants across nursing notes and other relevant records. The search terms
   and file coverage are part of the result. Paginate fully.
3. Use `read-ranges` to view the exact plan passage beside the candidate
   performance, nonperformance, or contradictory passage. Compare the dates
   and circumstances before drawing a relationship.
4. For each intervention, classify the evidence as **documented performed**,
   **documented not performed**, **conflicting**, or **not established in the
   searched records**. Quote and cite both sides. Do not turn lack of a note
   into proof that care was not delivered.

**Audit gate 3:** A reviewer can open every plan and care passage; each
classification is consistent with its quoted evidence; the plan was applicable
at the time; contradictory sources and search limits are shown. Only then is
an interpretation ready for human review. Approval records a human decision,
not a claim that the source said more than it did.

## Current audit point

`start-search`, `search-batch`, `find-lines`, and `read-ranges` supply bounded
evidence for these procedures. The saved search avoids rescanning on each page.
Existing `list-files`, `read-range`, and permanent document links complete the
minimal SA toolkit. The procedures still require a human/model investigation;
the app does not automatically deduplicate events, construct a verified timeline,
or decide whether care was delivered. Source-page verification, search recall
for unexpected wording, full-corpus processing coverage, and the separate
Pumbaa thread map remain open. Do not present these three challenges as solved
for a case until their audit gates have been run on that case.

A read-only smoke search on the legacy Knowledge corpus searched 576 indexed
files and found 616 lines matching the six sample fall terms in about 6.4
seconds. Those lines have **not** been classified as events. The new saved
search and review ledger must still be exercised on a real case before this
inventory, timeline, or care comparison can be called complete.
