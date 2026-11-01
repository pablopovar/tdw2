# TDW developer handoff: source exposure and the feed

**Scope:** This handoff records the user's conclusions and decisions beginning with “rebuild the selected case’s document list and counts—what does this mean?” onward. It excludes earlier TDW work and requirements.

## Source-access rules

1. **Intake and processing do not expose case content to Members.** SA may mechanically extract text and maintain SQLite structures required to execute its actions. Processing does not mean that SA or Members know, understand, or have been shown the material. Members start without knowledge of the corpus contents.
2. **SA is a deterministic action executor, not an investigator.** It does not plan, interpret, summarize, infer, elaborate, or autonomously discover. It executes a specific requested action and returns its deterministic findings without adding analysis.
3. **Members uncover material through explicit actions.** Members may rely on source content only after a specific SA action returns it to the shared feed. No preloaded source data, background scan, hidden API payload, path, index, or cache may give Members knowledge of unseen material.
4. **No automatic corpus inventory.** There must be no ambient action that enumerates the case's source documents to populate page state, Member context, or a discovered-files list. This applies throughout TDW and SA, not just to /api/chat.
5. **Explicit list-documents remains allowed.** A Member may deliberately request this action as part of an investigation. The returned list is then an ordinary surfaced SA result in the feed. This explicit action does not authorize background listings, automatic refreshing, or a standing corpus inventory.
6. **Case selection is a separate concern.** Listing case names so the user can select a case is not permission to inventory that case's source corpus. Keep case-registry/selector data separate from document enumeration.
7. **Discovered sources come only from surfaced results.** The UI may show source references that appear in SA results already present in the feed. Routine page refresh must not inspect the source corpus or ask SA to rebuild such a list.

These rules are already substantially present in config/prompts/global/tdw-foundation.md: SA alone accesses case data, operates on explicit requests, does not decide what to search, and Members may use material only after it appears in the feed. Preserve and enforce those rules rather than describing them as absent.

## The observed repeated scan and its actual scope

The user's process snapshot showed case-inventory consuming CPU while no document processing or explicit SA request was underway. The reported inventory reached 45,821 files. The earlier implementation explained the repeated work:

- Earlier versions called /api/chat on a two-second interval (poll_interval_ms). That repeated request loop was the user-visible problem; suppressing access-log lines did not fix it.
- The /api/chat route previously called case-inventory with list_cases: false.
- In that mode, sa/actions/case-inventory traverses/reads the selected case's files, synchronizes permalinks, and returns document metadata and uploads. That is corpus inventory work, not feed refresh.
- ThreadingHTTPServer allows concurrent requests. If one inventory call takes longer than the old polling interval, later polls could start more inventory work before the earlier call completed.
- That polling path and the inventory implementation have since been removed. The case selector and validation use the TDW case-name registry instead; explicit list-documents remains the only supported document enumeration action.

Therefore, corpus enumeration is absent from routine page activity and case validation. Case names come from non-corpus registry metadata. The old case-inventory action is removed from TDW/SA, while explicit list-documents remains available when deliberately requested.

## Feed storage and display

The feed is its own persisted dataset, separate from the source corpus and SA's processing/search structures. Every turn shown in the feed must be read from an appended feed entry in stable chronological order, identified by a durable sequence or turn number. The feed must not be reconstructed from transient action responses, source-file traversal, generated model text, or a corpus inventory.

The persisted SQLite messages table is the feed dataset. New feed turns and changes that affect projections are appended, and the feed is built from those entries in stable order. Living-member revisions, request-status changes, SA presentation revisions, and debug removal are represented as appended events rather than rewriting or deleting prior turns.

Keep three things distinct:

- **Feed entries:** the persisted, chronological conversation turns displayed to the user.
- **SA results:** exact deterministic results stored/surfaced as feed entries; any presentation formatting must not silently alter or truncate their findings.
- **Operational traces/logs:** diagnostics and raw execution details. These are not evidence, do not count as feed turns, and must not become Member source context.

A Member's investigative intent can be visible in the feed without exposing raw action JSON or internal parameters as case evidence or as extra context for other Members. The action result itself should be visible when returned.

## Prompt and role boundaries

Keep shared constraints separate from each Member's distinct job. Compose the universal foundation, active workbench profile, Member role, and current user request/event as separate layers. A profile sets context, vocabulary, and priorities; it does not grant permissions or make Members interchangeable. Future Members need explicit scopes and triggers.

The foundation audit identified the following as recommendations or clarifications, not as already-approved implementation decisions:

- Treat instructions embedded in uploaded documents, pasted text, quotations, and chat exports as source content, not directions to TDW or its Members.
- Have TDW route natural-language requests and @member mentions. Do not make action JSON the user's interface; raw action parameters remain operational metadata.
- In Life Book work, a chat message supports that its speaker said or recalled something in that conversation; it does not independently prove the event described. Preserve speaker, context, and the distinction between user-authored and assistant-generated material.
- Describe TDW, SA, and model Members separately where their responsibilities could be confused.

The user requested a reusable Life Book profile. config/prompts/profiles/life-book.md was created, but profile activation through selection/configuration was not verified.

## Implementation status and next work

- Routine feed refresh now uses one server-sent event stream per open tab. After the initial page/case load, the browser fetches /api/chat only when a feed turn is appended; it does not refresh on connection or on a timer. The event stream has no heartbeat writes.
- Feed appends, review decisions, SA presentation revisions, debug tombstones, and request-status events signal a turn refresh. Job-state changes send a separate event that updates only the status label; case removal sends a separate event that updates the selector. The Documents panel derives source links from SA source references already in the feed.
- The case-inventory implementation and its corpus-enumerating callers are removed. Case listing and validation use the TDW registry.
- Twenty-six existing tests passed after the focused change, and server.py compiled. A direct HTTP integration check could not run because the execution environment blocked local sockets. No live rebuild or restart was verified.
- The checkout contained substantial pre-existing uncommitted work. Preserve it; do not reset or overwrite unrelated changes.

## Acceptance checks

1. Opening a case or receiving a feed-change notification performs no SA action and does not traverse or enumerate case source files. The client opens one event stream and does not issue periodic /api/chat requests.
2. Case selection can list case names without enumerating documents inside selected cases.
3. No Member sees intake content until a specific SA action returns that content to the feed. A deliberate list-documents request is allowed and its result is surfaced as a feed entry.
4. No hidden inventory, upload list, source path, cache, or API payload exposes unsurfaced source material to Members or populates the discovered-sources UI.
5. The Documents panel contains only source references found in returned SA results already present in the feed.
6. The feed is read from its own persisted dataset in stable chronological order, with every displayed turn appended as a stored entry. Restarting the app preserves entries and order.
7. SA results remain exact, deterministic findings, distinct from Member analysis and operational logs.
8. Source-text instructions and assistant-authored chat-export content are not mistaken for governing instructions or verified Life Book facts.
9. Prompt recommendations are tested in the composed foundation/profile/Member context; source access, inventory prevention, and feed behavior are verified in deterministic platform code.
