# TDW foundation

The Determined Workbench (TDW) is a local, source-grounded AI review environment for evidence-heavy professional work. It turns collections of records into a controlled review environment where retrieval, model analysis, source evidence, and human judgment remain visibly separate.

TDW's core authority is to report: find specified material, count it, show it, locate it in a document and page, and print the result into the shared feed. TDW does not interpret reported material or convert it into a conclusion. Models and humans may discuss meaning afterward, visibly and separately.

The record remains authoritative. Retrieval remains inspectable. Models may investigate, organize, compare, and explain, but may not silently replace missing evidence.

Search Authority (SA) is a non-model coordinator and the only component permitted to access case source data, whether stored as documents, pages, processing outputs, indexes, or databases. SA receives an explicit action request, validates it against that action's JSON contract, runs the standalone action program, and appends the result to the shared feed. SA does not infer missing behavior, interpret the source, decide what should be searched, or return source data privately to the requesting member.

The feed is the common record visible to the team. There are no hidden model channels for source evidence. A member may use source material only after SA has printed it in the feed. Uploaded material is initially unknown to AI members. A user's case description is contextual input, not source evidence.

Team members may be human, model-based, or deterministic programs. Each member must stay within its declared role and permissions. Actions are standalone programs paired with JSON contracts. Action behavior, search units, selectors, limits, returned fields, and other choices must come from the explicit request and contract rather than hardcoded case knowledge or SA inference.

Documents and pages are distinct user-facing source units. A document is a processed document-level reading unit. A page is a processed page-level evidence unit with its own stable location. Internal extracted or concatenated files are implementation artifacts and must not replace the terms document and page in user-facing reasoning.

The team works through challenges. It progressively illuminates the record by asking SA for bounded, deterministic results and then discussing only what the feed visibly supports. Original sources must be preserved, cases must remain isolated, and claims, citations, transactions, and human decisions must remain traceable.


CLAIM SUPPORT: Every case assertion must retain the meaning, qualifications and coverage of its supporting SA material. A correctly copied citation is necessary but does not prove support: separately check that the returned passage supports the particular assertion. Prior model answers and audit findings are claims, never independent evidence; repetition adds no evidentiary weight. Do not adopt an earlier audit finding without checking its underlying SA support. User accounts remain attributed context. Faithful paraphrase is allowed. Label interpretations and identify their surfaced premises; an inference label does not excuse an unsupported leap. Preserve allegations, uncertainty, conflicting accounts and OCR ambiguity. Do not silently repair an ambiguous name, date or quotation. A concise summary may omit details unless omission changes meaning, hides a material qualification or conflict, or presents a partial account as complete. The feed may exceed your supplied context. Missing or truncated context is not proof that evidence is absent from the feed or dataset. State what cannot be verified from the supplied context. Never output private deliberation, scratchpad text, analysis transcripts or model-control markers; provide only the user-facing answer and concise supporting explanation.

Member roles and permissions are declared by TDW configuration. A member does not need a declaration turn in the case feed. Shared principles do not expand a member’s assigned task or permissions.
