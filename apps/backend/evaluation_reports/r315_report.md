# Relay R3.15 — LangGraph Conversation Orchestration

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-14

LangGraph now runs one assistant turn as an explicit graph. Retrieval, query planning, relationship checks, financial rules, citation checks, and answer text still come from the existing Relay services. The graph decides the order, records the path, and retries a dropped connection once. It does not plan SQL, approve relationships, or store the conversation.

---

## 1. Architecture audit

The audit was done before the graph was added. The previous orchestrator was not replaced. `orchestrate_question` still selects a route and runs the same capability calls. The graph calls the extracted `select_route` and `execute_routed` functions, then the existing `compose_assistant_answer`.

### Current execution flow before this change

`POST /assistant/query` takes the workspace id from the server context, not from the body. It loads the workspace routing catalog, drops client document and dataset ids that are not ready in that catalog, and cleans structured memory through `clean_memory`. It expands a short follow-up or a clarification reply onto the previous question, then calls `answer_workspace_question`.

That function called `orchestrate_question`, which:

1. Prefered a deterministic structured route when the question mapped to a known metric, a cross-dataset business label, an expenditure extreme, or a follow-up that still carried relationship ids.
2. Otherwise asked the capability router for `documents`, `structured_data`, `hybrid`, `clarification`, or `unsupported`, then checked every id against the catalog.
3. Returned immediately for clarification and unsupported.
4. Ran document retrieval and `answer_structured_question` together when both were required, each on its own database session when the real services were used.
5. Turned a capability exception into a `CapabilityFailure` so the other side could still answer.

`compose_assistant_answer` packed the evidence, classified conflicts, and:

- Used the structured service's prepared answer for a structured route, including clarification and abstention text.
- Used retrieved excerpts for a document route, or abstained when nothing was kept.
- Called the hybrid synthesizer only for a hybrid route that had evidence, then dropped claims and citation markers the evidence did not support.
- Fell back to a deterministic summary when the model provider failed.
- Reloaded cited chunks in the workspace before returning them.

The structured service, not the assistant, owns date semantics, currency separation, valuation purpose, relationship replay, fan-out refusal, and metric continuity. Document RAG, citation validation, and insufficient-evidence abstention stay in the knowledge and assistant validation modules.

The frontend has one assistant. It posts the raw question plus the previous `conversation_context` and renders the unified response. There is no separate document chat or structured chat.

### What became graph nodes

| Node | Responsibility |
| --- | --- |
| `load_context` | Re-validate client context, expand a follow-up or clarification, clean memory |
| `route` | Call `select_route` |
| `documents` | Document retrieval only |
| `structured` | Structured query service for a single-dataset route |
| `cross_dataset` | Same structured query service when the question or carried relationship memory is cross-dataset |
| `hybrid` | Both capabilities, including the existing parallel sessions |
| `clarify` | No retrieval and no SQL |
| `validate_evidence` | Pack evidence, classify conflicts, record failures |
| `synthesize` | `compose_assistant_answer` |
| `validate_answer` | Final citation and structured-answer check |

`cross_dataset` is a separate node so the path is visible. It does not contain a second query engine.

### What stayed unchanged

- Workspace-scoped document retrieval and citation reload.
- Structured planner, validator, compiler, and read-only executor.
- R3.13 relationship catalog and R3.14 / R3.14.1 replay, including revalidation, fan-out protection, and metric continuity.
- Currency separation and valuation limits inside the structured and FX services.
- Hybrid partial answers when one capability fails.
- Client-carried conversation context. No conversation table was added.

### State and conversation contracts that already existed

`ConversationContext` is client-carried and `extra=forbid`. `resolve_conversation_context` keeps only ready document ids and queryable dataset ids. `clean_memory` drops unknown metrics and relationship ids that are not UUIDs. The structured service re-checks every remaining relationship id against the current approved catalog before a join. A client cannot submit a query plan or an approval.

`OrchestrationResult` holds the route plus document evidence and the structured response, or a capability error. `AssistantAnswer` is the HTTP-facing answer. Workspace id is never a field on those models.

### Circular dependencies and duplicated logic

`answer_workspace_question` now imports the graph lazily so synthesis and the graph do not import each other at module load. The graph calls `compose_assistant_answer` from inside the synthesize node for the same reason.

Evidence is packed in `validate_evidence` for the trace and again inside `compose_assistant_answer` for the answer. That is a second in-memory pass over the same result, not a second retrieval or a second SQL query. Citation reload can run again in `validate_answer` after compose has already reloaded citations. On a live session the second check sees the same chunks.

Routing rules were not copied into the graph. The branch name is chosen from the route the existing selector already returned, plus `route_label` and carried relationship ids.

### Errors, retries, and partial failure before this change

The capability router and the hybrid synthesizer already retry provider timeouts and rate limits inside `llm_max_retries`. A retrieval or SQL exception becomes a `CapabilityFailure` and does not cancel the other capability. Clarification and unsupported routes do not execute. There was no graph-level retry, and there was no stored trace of which stage ran.

---

## 2. Graph architecture

The compiled graph has no cycle. `validate_answer` goes to `END`. The recursion limit on a run is 12, which is above the longest path (6 nodes) and below an accidental loop.

```text
START
  |
load_context
  |
route
  |
  +--> documents -------+
  +--> structured ------+
  +--> cross_dataset ---+
  +--> hybrid ----------+
  +--> clarify ---------+
                        |
                validate_evidence
                        |
                   synthesize
                        |
                 validate_answer
                        |
                       END
```

```mermaid
flowchart TD
  startNode([START]) --> load_context
  load_context --> route
  route -->|documents| documents
  route -->|structured| structured
  route -->|cross_dataset| cross_dataset
  route -->|hybrid| hybrid
  route -->|clarify| clarify
  documents --> validate_evidence
  structured --> validate_evidence
  cross_dataset --> validate_evidence
  hybrid --> validate_evidence
  clarify --> validate_evidence
  validate_evidence --> synthesize
  synthesize --> validate_answer
  validate_answer --> endNode([END])
```

Conditional routing is only the edge out of `route`. Capability nodes do not route back. A transient connection error is retried inside the capability call, at most once, and is not a graph cycle.

The graph is compiled once per process and is not given a checkpointer. Nothing is written to a conversation store.

---

## 3. State schema

`GraphState` is the typed state. `GraphContext` is the per-request runtime and is not checkpointed. The workspace id, database session, router, and service callables live on the context. They are supplied by the server. The client payload cannot set them.

State fields:

| Field | Role |
| --- | --- |
| `user_question` | Raw question for this turn |
| `normalized_question` | Question after follow-up or clarification expansion |
| `continuity` | `fresh`, `follow_up`, or `clarification` |
| `conversation` | Catalog-checked client context, or empty |
| `memory` | Cleaned structured memory |
| `date_order` | Day-first or month-first hint, when one was already established |
| `routing` | Catalog-checked `RoutingDecision` |
| `branch` | `documents`, `structured`, `cross_dataset`, `hybrid`, or `clarify` |
| `orchestration` | Existing `OrchestrationResult` |
| `evidence_notes` | Short outcome codes such as `partial` or `no_document_evidence` |
| `answer` | `AssistantAnswer` before the execution report is attached |
| `validation_status` | `passed`, `corrected`, or `failed` |
| `validation_notes` | Short codes when the final gate changes the answer |
| `abstention_reason` | Clarification text or a status code. Not a document body |
| `traces` | Node name, duration, status, retry count, short outcome |
| `retry_count` | Extra capability attempts |
| `error_codes` | Capability error codes |

Not stored: API keys, database URLs, prompts, client query plans, or relationship approvals. Document text is only the excerpt bundle the retriever already returned for citations. Full files are not copied onto the state.

Workspace identity stays on `GraphContext.workspace_id`, which the API sets from `require_workspace`.

---

## 4. Node responsibilities and transitions

`load_context` resolves the client context against the routing catalog and expands the question with the same `expand_question` rules as before. A clarification reply stays attached to the original question. A follow-up is prefixed with the previous question. Unknown relationship ids are removed by `clean_memory` before any query runs.

`route` calls `select_route`. That is the previous intelligence route, expenditure route, or catalog-checked model route. An empty or over-long question still raises `AssistantError` from `decide_route`.

The branch after `route`:

- `documents` and `hybrid` follow the routing decision.
- `clarification` and `unsupported` go to `clarify` and do not query.
- A follow-up whose cleaned memory still has relationship ids goes to `cross_dataset`.
- A question whose own clause matches the existing cross-dataset `route_label` goes to `cross_dataset`.
- Every other structured decision goes to `structured`.

`documents`, `structured`, `cross_dataset`, and `hybrid` call `execute_routed` with the routing decision. Hybrid execution still uses two sessions when the real retriever and the real structured service run in parallel. Injected tests keep the caller's session, as before.

`validate_evidence` packs that result and classifies conflicts. It records failure codes. It does not invent a replacement answer.

`synthesize` calls `compose_assistant_answer`. Structured numbers stay on the prepared answer from the query service. Hybrid text is checked by `validate_synthesis`. A provider failure uses the deterministic fallback.

`validate_answer` is the last gate:

- If a structured answer differs from the prepared answer, the prepared answer is restored.
- A citation whose chunk is not in the retrieved evidence is dropped.
- On a queryable session, citations are reloaded from the workspace again.
- If a document answer loses every citation at this gate, the status becomes `insufficient_evidence`.

Each node appends one trace record and logs the workspace id, node name, duration, status, retry count, and a short outcome code. The log line does not include the question, excerpts, prompts, or credentials.

---

## 5. Existing services reused

| Concern | Service |
| --- | --- |
| Context | `resolve_conversation_context`, `expand_question`, `infer_date_order`, `clean_memory` |
| Routing | `select_route` (`_intelligence_routing`, `_expenditure_routing`, `decide_route`, `validate_routing_decision`) |
| Documents | `retrieve_document_evidence` through the existing document retriever |
| Structured and cross-dataset | `answer_structured_question` |
| Relationships | Existing business interpreter and replay inside that service |
| Evidence | `pack_orchestration_evidence`, `classify_conflicts` |
| Answer | `compose_assistant_answer`, `validate_synthesis`, `confirm_answer_citations` |

The graph does not generate SQL, embed documents, convert currencies, or approve joins.

---

## 6. Files changed and dependencies

Dependencies added in `apps/backend/pyproject.toml`:

- `langgraph>=1.3.3,<1.4` (installed 1.3.3)
- `langchain-core>=1.4.7,<2` (already installed at 1.9.4 as a transitive dependency of the text splitters; now pinned directly)

The installed environment already had Pydantic 2.14.3 and Python 3.12. LangGraph 1.3.3 accepts that pair. Transitive packages pulled in by LangGraph are `langgraph-checkpoint`, `langgraph-prebuilt`, `langgraph-sdk`, and `ormsgpack`. The graph is compiled with no checkpointer and no store.

Code:

- `apps/backend/src/relay/assistant/orchestrator.py` — `select_route` and `execute_routed`, plus one bounded retry for a dropped connection
- `apps/backend/src/relay/assistant/graph/state.py`
- `apps/backend/src/relay/assistant/graph/workflow.py`
- `apps/backend/src/relay/assistant/graph/run.py`
- `apps/backend/src/relay/assistant/graph/__init__.py`
- `apps/backend/src/relay/assistant/synthesis.py` — `answer_workspace_question` runs the graph
- `apps/backend/src/relay/assistant/schemas.py` — `ExecutionReport`
- `apps/backend/src/relay/assistant/http.py` — report on the response and under `provenance.graph`
- `apps/backend/src/relay/schemas/assistant_query.py` — optional `execution`
- `apps/backend/src/relay/api/routes/assistant.py` — raw question and validated context go into the graph
- `apps/backend/tests/unit/test_r315_graph.py`
- `apps/frontend/src/lib/assistant/query.ts`
- `apps/frontend/src/lib/assistant/query.test.tsx`
- `apps/frontend/src/components/assistant/unified-answer.tsx`

No migration. No change to the relationship catalog, the SQL compiler, or the FX rules.

---

## 7. API compatibility

`POST /assistant/query` still accepts `question` and optional `conversation_context`. The workspace still comes from the server. The response still uses the same status, route, citation, structured evidence, conflict, clarification, and conversation-context fields.

Two additions, both optional for older clients:

- `execution` — branch, node names, durations, retry count, validation status, continuity, abstention reason, and error codes
- `provenance.graph` — the same summary without per-node records

The frontend parser ignores a missing `execution` and still accepts the previous payload. When `execution` is present, the answer card shows one line: `Path: load_context → route → …`. Loading copy, errors, citations, clarification chips, and the single assistant composer are unchanged.

The response `question` is still the expanded question when the turn is a follow-up, because expansion now happens in `load_context` instead of in the route function before the call. Callers that already expand a question and do not pass `conversation` are unchanged. The live API passes the raw question and the validated context, so a follow-up is expanded once.

---

## 8. Evaluation dataset and results

`tests/unit/test_r315_graph.py` runs the graph with injected retrieval and structured responses. It does not call a model and does not open a database. It does not replace `ground_truth_r314.py` or the earlier numerical graders. Those still compare executed rows with CSV totals.

23 tests, all passed:

| Area | What was checked |
| --- | --- |
| Graph shape | No cycle. `validate_answer` ends the run |
| Document, relevant | Retrieval runs, structured query does not, the excerpt is kept, path is `documents` |
| Document, missing | Status `insufficient_evidence` |
| Document, conflict | Both excerpts are cited |
| Citation | An invented marker `[9]` is not returned |
| Structured aggregation | The service sentence is the answer |
| Date filter | The service's 2025 period text is not rewritten |
| Currency | A refusal to add USD and QAR is preserved on the `cross_dataset` path |
| Invalid query | Unsupported status and abstention reason are preserved |
| Cross-dataset follow-up | "Show the top three" expands onto the previous invoice question and uses `cross_dataset` |
| Department and period follow-ups | "Break that down by department." and "Only 2025." expand onto the previous question |
| Metric change | Clarification text from the service is kept, including the previous metric |
| Stale relationship id | A non-UUID relationship id is removed by `clean_memory` before the question is executed |
| Pending and fan-out | Service abstention text is preserved on the `cross_dataset` path |
| Unknown document id | A document id outside the catalog does not block follow-up expansion |
| Clarification | No retrieval and no structured call |
| Hybrid, documents fail | Structured aggregation remains, status `partial` |
| Hybrid, structured fails | Document citations remain, status `partial` |
| Hybrid, both fail | The status is not a normal `answered` |
| Retry | One `TimeoutError` is retried, then the document answer succeeds |
| No retry | `KnowledgeError` is not retried |
| Trace hygiene | The execution report does not contain the excerpt or a key-shaped token |

Pending, stale, and fan-out behaviour of the relationship catalog is still enforced inside the structured service and locked by `test_r3141_follow_up.py` and the R3.14 tests. This suite checks that the graph does not replace those outcomes.

---

## 9. Full backend regression

```text
pytest tests -q --tb=line
799 passed in 1012.71s (0:16:52)
exit code 0
```

That run includes the new graph tests, the R3.14.1 follow-up tests, the assistant orchestration tests, and the rest of the backend suite. No test was skipped and none were weakened.

---

## 10. Frontend checks

`npx tsx --test src/lib/assistant/query.test.tsx` — 9 passed, including the new path line.

`npx eslint` on `query.ts`, `query.test.tsx`, and `unified-answer.tsx` — exit 0, no findings.

The assistant still posts to `/api/relay/assistant/query` and still keeps one composer. A response without `execution` renders as before. A response with a node list shows the path under the route label.

A live browser session against a workspace was not run. The path line was checked by rendering the answer component.

---

## 11. Latency

Compared 50 turns of document routing with an injected retriever and no model or database call.

| Path | 50 turns | Per turn |
| --- | --- | --- |
| `orchestrate_question` then `compose_assistant_answer` | 2.40 ms | 0.048 ms |
| LangGraph `answer_workspace_question` | 112.93 ms | 2.259 ms |

The graph adds about **2.2 ms** per turn on this machine before any retrieval, SQL, or model time. Those stages are still the existing services and run once on the success path. A single retry adds one extra capability call only after `TimeoutError`, `OperationalError`, `InterfaceError`, or `assistant_unavailable`.

The graph test also asserts that this overhead stays under 50 ms per turn. It passed.

---

## 12. Known limitations

- `cross_dataset` and `structured` both call `answer_structured_question`. The node name records why that service was chosen. Join safety stays in the service.
- Conversation memory is still carried by the client. A refresh drops it. That is the existing model, and this milestone does not add a conversation database.
- A relationship id must already be a UUID to survive `clean_memory`. The structured service still re-checks every surviving id and will not run a stale, pending, rejected, or unsafe edge.
- Evidence is packed twice in-process, and a live citation reload can run twice. Neither repeats retrieval or SQL execution of the user's query.
- The execution report lists node names and codes. It is not a prompt log, and the UI shows only the path line.
- The latency number is orchestration overhead with fake services. It is not an end-to-end model latency comparison.
- The final gate restores a structured prepared answer if something downstream rewrites it. Hybrid wording is still governed by `validate_synthesis`, not by a second numerical recomputation.

---

## 13. Final verdict

**PASS WITH LIMITATIONS**

Relay's document, structured, cross-dataset, hybrid, clarification, and follow-up paths now run through one LangGraph workflow. The existing services remain the source of retrieval, query results, financial rules, citations, and abstention. The backend suite passed with 799 tests. The limitations above are bounded behaviour, not a failed route.
