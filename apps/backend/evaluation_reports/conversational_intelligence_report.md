# M7 — Analytical intent, data consistency, and response transparency

Date: 2026-12-16

Workspace: Northstar Systems Group (`6b01b8ce-4ed0-4831-8199-881be1f1093a`)

Live capture: `m7_northstar_live.json`

**M7:** PASS WITH LIMITATIONS

LangGraph order is unchanged. A clarification updates one query dimension, the resolved question goes through the existing validation and SQL compiler, and the answer is built from the evidence of that turn.

## 1. Root causes

**A and B. Dataset clarification reused a headcount plan.** "How many job levels are there?" did not match the employee-count metric, so the planner asked which dataset contained `job_level`. The reply `employee_directory` was then treated as a new headcount question, or as a continuation of a stored `employee_count` memory. The original attribute, `COUNT(DISTINCT job_level)`, was not stored as the thing being clarified.

**C. Company headcount never saw the overview sentence.** "How many people do we employ?" was not on the deterministic employee-count path, and "How many employees are there?" stayed on structured data. The sentence "At the 2026 planning baseline it employs 960 people" sits in `company_overview.md`, but similarity search often kept the organisation table instead. When both figures were present, a later grounding step replaced the discrepancy paragraph with overlapping document sentences, and a second limitation repeated the same gap.

**D. Role labels were readable as people.** "Who's the CEO?" did not match the profile pattern, so CEO Office and "ultimate executive approver" could stand in for a name. "What is the CEO's email?" returned catalog wording. "Who owns procurement?" prefixed "Process owner: Executive Office" onto a list of employees.

**E and F. Empty sections were emitted.** Clarification and person lookups still carried interpreted intent, empty calculation chrome, and `missing_evidence` notes. Synthesis sometimes appended an empty "Document sources" list. Citation excerpts with no text rendered as empty bullets. A clarification that already asked a question also appended "no matching records."

## 2. Files

- `assistant/intent.py` — clarification dimension from the pending question
- `assistant/context.py` — dataset and attribute replies keep the original question and do not reuse structured memory; other clarification chips still continue the previous metric
- `assistant/schemas.py` — `AnalyticalIntent` on conversation context
- `structured/query/attributes.py` — count a named column, and ask which dataset when more than one table has it
- `structured/query/intelligence.py` — `attribute_count`, `COUNT(DISTINCT)` on the identity or attribute column, company-headcount wording including "how many people do we employ"
- `structured/query/service.py` — deterministic plans for those metrics are not replaced by the model planner
- `assistant/consistency.py` — state both workforce figures without a cause
- `assistant/coverage.py` — for a company-headcount question, keep a chunk that says "planning baseline" and "employs" when similarity search drops it
- `assistant/entities.py` — CEO name and CEO email are not inferred from an office or an approval duty; an organisational process-owner label is not prefixed onto a person clarification
- `assistant/evidence.py` — a clarification that already asks a question does not also say that no records matched
- `assistant/presentation.py` — drop empty document, calculation, and relationship sections, and do not repeat the same sentence
- `assistant/synthesis.py` and `assistant/graph/workflow.py` — apply the discrepancy and role answers, and omit empty calculation chrome and a repeated limitation
- `assistant/orchestrator.py` — company-wide headcount is hybrid so documents and the directory are both read
- `frontend/src/lib/assistant/query.ts` — round-trips the optional analytical-intent fields
- `tests/unit/test_m7_analytical_intent.py`
- `evaluation_reports/m7_live.py`

## 3. Clarification state and query plans

Pending context now stores the original question, the clarification dimension, and the analytical intent (attribute, aggregation, metric, dataset, grouping). A dataset or attribute reply is expanded as `original question` plus `User clarification: <choice>`, with structured memory turned off, then planned and validated again. A successful answer clears that pending intent. A metric or project chip that is not a dataset choice still continues the previous structured memory, which is what the project-interpretation follow-up requires.

## 4. Analytical intent on the live API

| Question | Result |
| --- | --- |
| How many job levels are there? | Clarification: both `employee_directory` and `compensation_bands` contain `job_level`. |
| employee_directory | `COUNT(DISTINCT job_level) = 5` on employee directory version 1. |
| compensation_bands | `COUNT(DISTINCT job_level) = 5` on compensation bands version 1. |
| How many employees are there? | Hybrid. `COUNT(DISTINCT employee_id) = 170` in the directory, and `company_overview.md` states a planning baseline of 960. No single company-wide headcount is confirmed. |
| How many employees are in each department? | `COUNT(DISTINCT employee_id)` grouped by department: Engineering 25, Product 25, and 24 in each of the other five departments. Source: employee directory version 1. |
| Show purchase orders by vendor. | 120 records, 35 vendors, `SUM(total_amount)`, led by Workplace One Facilities Ltd at 160404.04 USD. |
| Only for 2025. | Vendor grouping kept. Filter `purchase_orders.po_date` from 2025-01-01 through 2025-12-31. No rows. `SUM(total_amount)` kept. |
| Break that down by quarter. | Same 2025 filter, vendor grouping, and sum. The empty-result sentence does not name a quarter grain. |
| Show the top three. | `SUM(total_amount)` kept, limit 3. No grouped rows, so no top vendor is named. |

Northstar already binds employee headcount to `employee_directory`, so "How many employees are there?" does not ask for a dataset. The unit test covers the case where two rosters exist and the reply `employee_directory` must keep `COUNT(DISTINCT employee_id)` and, for a department question, the department grouping. A bare `employee_directory` after an answer that did not ask for a dataset is a new turn: "What would you like to know from the employee_directory dataset?"

## 5. Data discrepancy

Both "How many employees are there?" and "How many people do we employ?" returned:

"The employee directory contains 170 distinct employee records. company_overview.md states a planning baseline of 960. The available sources do not establish why these figures differ, so I cannot confirm a single current company-wide headcount."

Aggregation label: `COUNT(DISTINCT employee_id)`, value 170. Citations are `company_overview.md` with non-empty excerpts. `conflicts`, `limitations`, and `missing_evidence` are empty, so the gap is stated once. The department figures in the overview (Engineering 310 and the other planning rows) are not added to 170. If a retrieved excerpt has a headcount table and no explicit workforce total, the answer lists those department figures and says the sources do not establish whether they are the same population.

## 6. Citations and formatting

- "Who's the CEO?": "Neither the available documents nor the structured records establish the name of the current CEO. A document owner or an approval responsibility is not that person's name." No citations, no calculation section, no conflict.
- "What is the CEO's email?": the address is not established. No catalog dump and no invented address.
- "Who owns procurement?": "Several people match that question: Daniel Walker, Isabella Lee, Liam Okafor, Priya Chen, Zara Shah. Which person do you mean?" Executive Office is not presented as one of those people.
- Leave policy: status answered, four citations, all `leave_and_time_off_policy.md`, zero empty excerpts. The answer covers entitlement, carry-forward, parental leave, and probation.
- Empty "Document sources", "How this was calculated", and "How the sources relate" headings are removed when they have no content. A person lookup does not keep calculation chrome. `missing_evidence` on the live capture is empty.

## 7. Unit tests

`python -m pytest tests/unit -q` — **651 passed**. That run was after the intent, discrepancy, role, and citation changes. A later one-line change initialises the discrepancy flag and clears a repeated headcount limitation; `tests/unit/test_m7_analytical_intent.py` and `tests/unit/test_m6_answer_quality.py` were run again after that change — **13 passed**. The M5, M6, reconciliation, and relationship-governance files were included in the 651.

## 8. Integration tests

Disposable schema, not the Northstar workspace:

| Suite | Passed |
| --- | --- |
| `tests/api/test_assistant_query.py` | 14 |
| `tests/api/test_assistant_orchestration.py` | 7 |
| **Total** | **21** |

## 9. Live Northstar API

`evaluation_reports/m7_live.py` posts to `POST /api/v1/assistant/query` with `X-Workspace-Id` and writes `m7_northstar_live.json`. Every turn in the final capture returned HTTP 200.

The M6 six-turn sequence still holds: leave policy, eligibility follow-up, department-head approval, a clarification of seven department heads, "People & Culture" to "Priya Nair is the department head for People & Culture.", and the wifi question as unsupported on a fresh turn.

## 10. Before and after

**Job levels, then `employee_directory`.** Before: `COUNT(DISTINCT employee_id) = 170`. After: `COUNT(DISTINCT job_level) = 5` on employee directory version 1. The same question with `compensation_bands` is `COUNT(DISTINCT job_level) = 5` on compensation bands version 1.

**How many people do we employ?** Before: the directory count of 170, with the overview's department table mentioned and the internal label `unresolved_ambiguity`. After: 170 distinct directory records and a planning baseline of 960 in `company_overview.md`, with no stated cause and no conflict section.

**Who's the CEO?** Before: a document-control owner of CEO Office, a repeated missing-evidence note, and an empty relationship section. After: the name is not established, and a document owner is not that person.

**Leave policy.** Before: the policy text followed by empty document-source bullets. After: the same policy sections with four non-empty citations from `leave_and_time_off_policy.md`.

## 11. Remaining limitations

- "Break that down by quarter" after the empty 2025 purchase-order result keeps the vendor grouping, the 2025 date filter, and `SUM(total_amount)`. The sentence does not say that the result is grouped by quarter. The captured rows are empty, so the quarter grain is not visible in the result.
- A dataset name sent when no clarification is pending is a new question. Northstar then asks what to look up in that dataset.
- "How many employees are in each department?" uses the directory only. It does not compare those counts with the overview's department planning figures. Those figures are a different population and are not merged.
- "Who owns procurement?" asks which of the matching employees is meant. It does not also quote the document's process-owner label.
- The planning-baseline sentence is included for a company-headcount question by a workspace content lookup when similarity search does not keep that chunk. The lookup matches chunks that contain both "planning baseline" and "employs". It does not invent a number that is absent from the workspace.
- The deterministic employee count uses the alias `record_count`. The displayed label is `COUNT(DISTINCT employee_id)`.

## 12. Verdict

**M7: PASS WITH LIMITATIONS**

Selecting either dataset after "How many job levels are there?" executes `COUNT(DISTINCT job_level)`. Employee headcount stays `COUNT(DISTINCT employee_id)`. The 170 directory records and the overview's planning baseline of 960 are both stated, without a cause and without adding the figures. CEO Office is not the CEO. Missing information is one sentence. Leave-policy citations are non-empty. The M6 department-head clarification and the wifi isolation still pass. The open limits are the quarter grain on an empty 2025 purchase-order follow-up, a dataset name with no pending clarification, and the procurement clarification listing employees without the document's process-owner label.

---

# M6 — Clarification resolution and answer quality

Date: 2026-12-15

Workspace: Northstar Systems Group (`6b01b8ce-4ed0-4831-8199-881be1f1093a`)

Live capture: `m6_northstar_live.json`

**Phase 1:** PASS

**Phase 2:** PASS WITH LIMITATIONS

**M6:** PASS WITH LIMITATIONS

Phase 1 was reproduced on the live API and fixed before Phase 2 started. Phase 2 builds on that path. It does not add an agent or a new retrieval stack. LangGraph order is unchanged: load context, route, one branch, validate evidence, synthesize, validate the answer.

## 1. Phase 1 — Clarification-to-entity resolution

### Root cause

The six-turn conversation was:

1. What does our leave policy say?
2. What are the eligibility requirements for taking time off?
3. Who approves more than 10 consecutive working days of annual leave?
4. Who is the department head?
5. People & Culture
6. What is the office wifi password?

Before the fix, turn 4 listed the department heads and also stored the structured planner's question, "Which named person (department head) should I look up?". Because that answer needed clarification, the conversation kept the leave-policy question as the original question. Turn 5 was then expanded as a clarification of the leave policy and routed to documents. The reply was the leave policy again, with the planner's missing-constraint note repeated in limitations and `missing_evidence`. No `department_master` row was read.

Three code paths caused that:

- A clarification on a new question still kept the previous original question.
- A short reply such as "People & Culture" was prefixed onto that old question and sent down the structured/document path, because any text containing `User clarification:` skipped the hybrid entity route.
- Entity grounding did not run on clarification turns, so a department row could not replace the contaminated answer.

### What changed

- A new question owns its clarification. Only a real follow-up keeps the earlier question.
- A department or person choice becomes a lookup: "Who is the department head for People & Culture?" Metric choices such as "Filter to QAR" still use the structured clarification path.
- A department-head question is planned against the department table. A named department, including People & Culture for "Who is our HR lead?", is an equality filter on `department` with `department` and `department_head` selected. No aggregation.
- One matching row becomes the sentence `Priya Nair is the department head for People & Culture.` Several rows ask which department and list the heads from the rows.
- That answer drops the generic missing-constraint note and keeps document citations only when the excerpt names the person. If synthesis dropped those citations, excerpts that name the person are restored.

### Live result

`POST /api/v1/assistant/query` with `conversation_context` carried between turns.

| # | Question | Result |
| --- | --- | --- |
| 1 | What does our leave policy say? | Leave policy. Route `documents`, continuity `fresh`. |
| 2 | Eligibility for taking time off | Same policy, continuity `follow_up`. |
| 3 | Who approves more than 10 consecutive working days? | "The department head approves more than 10 consecutive working days of annual leave." |
| 4 | Who is the department head? | Clarification listing seven heads, including Priya Nair for People & Culture. Rows from `department_master` (7). Citations: `employee_handbook.md`, `company_overview.md`. No missing-evidence note. |
| 5 | People & Culture | **Priya Nair is the department head for People & Culture.** Route `hybrid`, continuity `clarification`. Filter `department_master.department = People & Culture`. One row: department People & Culture, department head Priya Nair. Citations: handbook and company overview, excerpts non-empty. No leave text, no missing-evidence note, no aggregations. |
| 6 | Office wifi password | Unsupported. Continuity `fresh`. The leave and HR context was not reused. |

### Before and after, turn 5

Before: the leave-policy entitlement summary, route `documents`, interpreted intent "What does our leave policy say?", no `department_master` row.

After: "Priya Nair is the department head for People & Culture." from `department_master`.

## 2. Phase 2 — Answer quality and evidence precision

### What changed

- A citation is kept only when a surviving sentence uses it. A marker listed by the model and not used by a sentence is not attached. An unsupported sentence is dropped with that citation.
- For a department-head question that names a department, excerpts that do not name that department are not kept when another excerpt does.
- A cross-dataset answer no longer appends `Join path:` or `Aggregation grain:`. Those stay on the execution record. A long row dump is not appended when the sentence already contains the figures.
- An empty structured result that already says nothing was found does not also show "no matching records" in limitations or `missing_evidence`.
- Conflicting contact values are still reported as a conflict. That M5 test still passes. The assistant does not pick one email.
- "Who is our HR lead?" uses the same one-sentence department-head answer, filtered to People & Culture on `department_master`.

### Live checks after Phase 2

- The six-turn conversation was run again. Turn 5 was unchanged: the Priya Nair sentence, `department_master`, two document citations, no leave text.
- "Who is our HR lead?" returned the same sentence, filter `department_master.department = People & Culture`. In that run the document citation list was empty. The row is the evidence. The clarification turn, which retrieved the handbook and company overview, did cite those files.
- "Show purchase orders by vendor." returned 120 records across 35 vendors in USD, led by Workplace One Facilities Ltd at 160404.04. The answer does not contain `Join path`.
- "Only for 2025." kept the vendor grouping and applied `po_date` from 2025-01-01 through 2025-12-31. The answer was "No purchase orders were found for 2025. The vendor grouping and date filter were applied successfully." A later live call confirmed `limitations` and `missing_evidence` were both empty.

## 3. Files

- `assistant/context.py` — clarification scope and original-question ownership
- `assistant/entities.py` — department-head sentence, disambiguation, excerpt focus
- `assistant/evidence.py` — applies that focus when the bundle is built
- `assistant/graph/workflow.py` — grounding on clarification turns, citation restore
- `assistant/validate.py` — sentence-level citation use
- `assistant/presentation.py` and `assistant/synthesis.py` — do not repeat an empty-result note
- `structured/query/llm.py` and `structured/query/service.py` — department-head plan, no join path in the sentence
- `tests/unit/test_m6_clarification_entity.py`
- `tests/unit/test_m6_answer_quality.py`
- `tests/unit/test_m5_conversational.py` and `tests/unit/test_conversational_intelligence.py` — expectations updated only where the new sentence and entity lookup are the intended behaviour

## 4. Tests

Unit regression set: the M5 conversational, routing, reconciliation, follow-up, graph, relationship, and structured-plan files, plus the two M6 files. **205** tests collected.

Integration, disposable schema, not the live workspace:

| Suite | Passed |
| --- | --- |
| `test_assistant_query.py` | 14 |
| `test_assistant_orchestration.py` | 7 |
| **Integration total** | **21** |

The integration files were run again after the final missing-evidence change. The answer-quality and conversational answer unit files were run again on that same code. The earlier combined run of this unit set plus the two integration files passed 226 tests; that was before the last missing-evidence assignment. The live 2025 call above is the check for that assignment.

## 5. Remaining limitations

- Northstar has no email or phone for Priya Nair. The gap is stated on an attribute question. It is not filled in.
- "Who is our HR lead?" can come back with an empty document-citation list when the retrieved excerpts do not contain the name. The `department_master` row is still the source. The clarified "People & Culture" turn did cite the handbook and company overview.
- A structured answer can still expose filters and the matched-record count in the existing "How this was calculated" disclosure. The sentence itself no longer includes the join path.
- A discovery warning about an unapproved vendor relationship can still appear on `warnings` for purchase orders. It is not written into the answer sentence.
- Topic continuity is still a fixed set of business topics.

## 6. Verdicts

**Phase 1: PASS**

The six-turn Northstar conversation returns "Priya Nair is the department head for People & Culture." from `department_master`, with handbook and company-overview citations, and without the leave policy, a repeated missing-evidence note, empty excerpts, or an aggregation section.

**Phase 2: PASS WITH LIMITATIONS**

Sentences that are not supported are dropped, unused citation markers are not attached, irrelevant department excerpts are set aside when a matching excerpt exists, cross-dataset sentences omit the join path, and an empty 2025 result is stated once. The limitation is the standalone HR-lead answer, which is the right row and the right sentence with no document citation in that run, and the existing calculation disclosure on structured results.

**M6: PASS WITH LIMITATIONS**

Phase 1 meets its exit criteria on the live API. Phase 2 meets the grounding and wording checks, with the citation and disclosure limitations above. M5 behaviour that was re-checked — leave follow-up, wifi as unsupported, purchase orders by vendor, the 2025 filter, and conflicting contacts — still holds.
