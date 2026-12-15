# Relay R3.17.1 — Live Acceptance, Regression, and Release Validation

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-15  
Workspace: Northstar Systems Group (`6b01b8ce-4ed0-4831-8199-881be1f1093a`)  
Application: `http://localhost:3000/assistant` and `http://localhost:3000/data`  
API: `http://127.0.0.1:8000`  
Database: local PostgreSQL. No new Alembic revision. Northstar files were not reseeded. Headcount was returned to **unconfigured**, which is how this run found it.

Independent numerical checks use `relay.structured.evaluation.ground_truth`, which reads the original CSVs with `csv` and `Decimal`. That module does not import the planner, the SQL compiler, or the assistant graph.

This report separates four kinds of evidence:

- **Browser:** the running Next.js app, clicked and read in the page.
- **Live API:** `POST /api/v1/assistant/query` on the restarted server, real database, real retrieval.
- **Deterministic check:** CSV totals compared with the executed figures.
- **Unit / API suite:** pytest or the frontend test runner, not the Northstar browser session.

---

## 1. Scope and implementation

R3.17 keeps the existing LangGraph workflow. The compiled graph has no cycle and no checkpointer. A browser question still does not carry a workspace id. `POST /api/relay/assistant/query` forwards `X-Workspace-Id` from `RELAY_WORKSPACE_ID`.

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

What this milestone adds, without a new SQL engine:

- Document answers are composed as prose with citation markers. A failed synthesizer falls back to retrieved sentences.
- Multi-part approval and procurement questions are retrieved as separate aspects. Similarity is not treated as coverage. Truncated passages are named.
- Policy excerpts are compared by quoted amounts. Precedence is stated only when an excerpt says a document supersedes another.
- Structured follow-ups stay on the client. `load_context` expands a short follow-up and keeps structured memory.
- Headcount for an unqualified "how many employees" question uses only the dataset saved in Data Explorer.

`cross_dataset` remains a path label. It uses the same structured executor.

Three defects found in live runs were corrected:

1. A supported approval sentence was dropped because it repeated the amount in the question (`USD 40,000`), which is not printed in the threshold table. Question amounts are now allowed when the rest of the sentence is supported by the cited excerpt. An unrelated negation on another line no longer discards a supported table row.
2. "Why did transaction expenditure increase in Q3 2025?" returned quarterly rows in a `period` column such as `2025-Q3`. The explainer only read `period_quarter`, so it said the results had no quarterly amounts. It now reads `period`, states each currency's change, and does not subtract across currencies.
3. "Compare Q3 2025 … with Q2 2025" queried only Q3. Two compared quarters in one year now keep the span from the earlier quarter through the later quarter and group by quarter.

The provider-failure API test patched `orchestrator.retrieve_document_evidence`. Retrieval now goes through `retrieve_covered_documents`. The test patch target was updated to that function. The expected status is still `provider_error`.

---

## 2. Environment and method

The process listening on port 8000 was PID 30808:

`python -m uvicorn relay.main:app --host 127.0.0.1 --port 8000`

It was started at 12:14 UTC, without `--reload`. `synthesis.py` was written at 15:23 local time, after that process started. Only that uvicorn process was stopped. The frontend on port 3000 was left running.

The backend was started again the same way after each code fix, from `apps/backend` with `PYTHONPATH=src`. The final process is the normal configuration (real model and base URL). Confirmed by `Application startup complete` and by later live answers that cite stored chunks and match CSV totals.

Browser checks used the assistant and Data Explorer pages. Live API checks used the same workspace header the Next.js route sends. No chat was reset during the five-turn spend conversation. Later currency, headcount, theme, and failure checks used a fresh page.

---

## 3. Document synthesis

### Browser, before the grounding fix

Question: "What is the standard Priority 1 SLA in the sample contract?"

Route: documents. Path: `load_context → route → documents → validate_evidence → synthesize → validate_answer`.

Answer: "The Priority 1 SLA is acknowledgement within 30 minutes, with a workaround/recovery target within 4 hours." Markers [4] and [5]. This is a sentence, not a raw excerpt dump.

"How this was routed" and "Document sources" were closed (`details.open === false`). Opening [4] showed the stored excerpt. The database chunk `063355ea-9fd6-4c53-b6ec-5970f6092ed3` (`contract_CTR-2026-011.md`) has the same text, including "Priority 1 acknowledgement is within 30 minutes, with workaround/recovery target within 4 hours." Chunk `13035071-c766-431d-9172-1f9132a1280c` matches [5]. The "Open source" link points at `/knowledge/{document_id}#chunk-{chunk_id}`.

Loading copy observed: "Understanding your question…" and a disabled "Working…" button.

### Provider failure

**Unit (existing):** `test_provider_failure_falls_back_without_discarding_evidence` keeps the citation and sets `used_fallback` when the synthesizer raises `assistant_unavailable` after evidence exists. Re-run in this session as part of `test_assistant_reconciliation.py` (included in the 202 passing tests).

**Live API, executed:** with `RAG_LLM_BASE_URL=http://127.0.0.1:9`, and again with `RAG_LLM_MODEL=relay-acceptance-missing-model`, the same SLA question returned HTTP 503 `assistant_unavailable`. Embeddings and the capability router share that provider, so the request stops before synthesis fallback. The page does not invent an SLA in that case. This is not a passed fallback demonstration.

The normal backend was restored after those two probes.

---

## 4. Multi-part policy question

Question: "Who can approve a USD 40,000 commitment, and what procurement requirements apply?"

### Browser, before the grounding fix

Status partial, documents route. Retrieved excerpts included:

- `financial_management_policy.md`, financial approval thresholds, including `10,001–50,000 | Department head and Finance Controller`
- `procurement_and_purchasing_policy.md`, including "above USD 25,000: three written bids and scoring matrix"
- the procurement SOP procedure
- `employee_expense_reimbursement_policy.md`, "Above USD 10,000 … CFO"

The visible answer stated the three-bid rule and the aggregation rule. It did **not** name Department head and Finance Controller. A limitation also mentioned a Priority 1 SLA, which was the previous turn and was not in this question. That run is a failure of the pre-fix validator.

A direct capture of the model draft showed the missing sentences were written and then dropped:

"A USD 40,000 commitment falls in the USD 10,001–50,000 band, which … requires Department head and Finance Controller approval [1]."

`USD 40,000` is the asked amount. It is not a figure in the table, so the whole sentence was rejected. The employee-policy conflict sentence was rejected because "No employee may approve their own claim." shares the word "employee" and the negation check discarded the table row.

### Live API, after the fix

Status `partial`, `used_fallback` false, `dropped_claims` true (an unsupported extra sentence was still removed).

Answer, abbreviated:

- A USD 40,000 commitment requires Department head and Finance Controller approval for the USD 10,001–50,000 band [1].
- Above USD 25,000, procurement requires three written bids and a scoring matrix [2].
- `employee_expense_reimbursement_policy.md`: above USD 10,000 or an unbudgeted commitment requires CFO; CEO where delegation requires [5].

Limitation: the two approval rules appear inconsistent, and precedence is not established. No compliance conclusion is drawn. The procurement rule is quoted from the procurement policy. It is not used as the approval rule.

Coverage gaps and truncated markers were empty on this run. Citations: financial policy, procurement policy, `ops-sop-003_procurement_approvals.md`, employee expense policy.

This post-fix check was the live API, not a second browser click.

---

## 5. Policy conflict

### Live API

Question: "Who must approve a USD 1,000 employee expense?"

Status partial, documents route.

- `employee_expense_reimbursement_policy.md`: Department head for USD 501–2,500 [2].
- `financial_management_policy.md`: Line manager and cost-centre delegate for 0–2,500 [3].

Limitation: precedence between those two files is not established. The answer does not pick a winner. Both statements match the stored policy text.

---

## 6. Structured numerical verification

CSV ground truth for reported operating expenses (`operating_expenses_usd` by fiscal quarter):

| Quarter | CSV |
| --- | --- |
| 2026 Q1 | 7443295.00 |
| 2026 Q2 | 7750235.00 |
| 2026 Q3 | 7826970.00 |
| 2026 Q4 | 7673500.00 |

### Live API: "What are operating expenses by quarter for FY2026?"

Answer listed only FY2026, in USD, as recorded, not converted:

2026 Q1 USD 7443295.00; Q2 7750235.00; Q3 7826970.00; Q4 7673500.00.

Those four figures match the CSV. Source: financial quarterly summary version 1. Status answered. This was not re-clicked in the browser. The browser did render result tables for the spend conversation below.

### Transaction expenditure, Q2 and Q3 2025, by source currency

CSV sums of `amount` by `transaction_date` quarter, no conversion:

| Currency | 2025 Q2 | 2025 Q3 | Change |
| --- | --- | --- | --- |
| CAD | 103067.25 | 206118.09 | higher by 103050.84 |
| EUR | 60905.39 | 3224.19 | lower by 57681.20 |
| GBP | 430857.52 | 519896.90 | higher by 89039.38 |
| QAR | 1014223.69 | 1349797.32 | higher by 335573.63 |
| SGD | 378676.79 | 342157.98 | lower by 36518.81 |
| USD | 59208.87 | 51510.49 | lower by 7698.38 |

### Live API, after the explainer fix

"Why did transaction expenditure increase in Q3 2025?"

Filter: `transaction_date` from 2025-01-01 through 2025-12-31. All four quarters were listed and match the CSV quarter totals, including Q1 and Q4. The explainer then stated the six Q3-versus-Q2 changes above, said amounts in different currencies were not subtracted, and said the change does not prove a cause. USD and EUR and SGD fell, so the answer does not treat "increase" as a single combined fact.

"Compare Q3 2025 transaction expenditure with Q2 2025."

Filter: 2025-04-01 through 2025-09-30. Rows are Q2 and Q3 only, same six currencies and the same deltas. Before the fix this question returned only Q3.

2025 USD total used later: 281757.23. 2025 QAR total: 4022379.09. Both match the four-quarter CSV sums.

---

## 7. Conversation continuity

Browser, one chat, not reset. The first question is the ambiguous-spend case as well.

1. **How much did we spend in 2025?**  
   Clarification: "Do you mean transaction-level expenditure or reported operating expenses?" No total was invented.

2. **Transaction-level expenditure** (chip).  
   Transaction expenditure 2025, currencies not combined: CAD 562959.67; EUR 132603.47; GBP 1592537.01; QAR 4022379.09; SGD 1353555.97; USD 281757.23.  
   Table rendered with those six rows. Filter: 2025-01-01 to 2025-12-31. USD and QAR match the CSV. Routing details were collapsed. "How this was calculated" was collapsed and contained the dataset, intent, and filter.

3. **Which department spent the most?**  
   Kept transaction expenditure and the 2025 filter (400 records). Did not combine currencies. Per currency, the highest groups were Operations (CAD 103230.95, SGD 319153.49, USD 85897.49), Engineering (EUR 47415.91, QAR 810422.61), and Sales (GBP 295653.38). A six-row winner table rendered ("Showing 6 of 42 rows"). The period column in that table displayed an em dash. The applied filter still said 2025.

4. **Why?**  
   Kept transaction expenditure and 2025. Broke the same metric out by department and currency, including Operations USD 85897.49, which matches the previous winner. The answer says these records do not establish a cause. A "Continue" chip still offered "Break that down by department" after the breakdown was already shown.

5. **Compare that with 2024.**  
   Changed only the year. Intent: transaction expenditure for 2024. Filter: 2024-01-01 to 2024-12-31. Still grouped by department and currency. Engineering USD 43499.37 was the first USD cell shown. Currencies were not combined.

6. **What about those projects?**  
   Clarification, not a join. The assistant said the previous filter was 2024, that "those projects" could mean `expense_transactions.project_id` or `project_register.actual_expenditure`, and that there is no approved join. Options included the 2024 expense grouping, the 2025 expense grouping, 2025 project-register expenditure, and 2025 total spend without a project breakdown.

7. Chip: **2024 expense_transactions as previously filtered, grouped by project_id.**  
   This did not run that grouping. The next turn asked again whether the user meant transaction-level expenditure or reported operating expenses. Project grouping is not one of the structured group dimensions (`department`, `vendor`, `period`). This follow-up is unresolved.

### Currency switch, browser, fresh chat

"What was our transaction expenditure in USD in 2025?"  
Answer: 281757.23. Filters: `currency = USD` and the 2025 date range. 25 records. Matches the CSV.

"What about QAR?"  
Filters switched to `currency = QAR` and kept 2025. 101 records. Aggregation: QAR 4022379.09. Matches the CSV.  
The answer body was the mechanical fallback ("Capabilities executed: structured querying…") rather than the shorter sentence used for USD. The figure and filters are right. The wording is a limitation.

### Ambiguous expenditure

Covered by turn 1 above. The assistant asked which metric. It did not pick one.

### Partial answer, then a follow-up

The policy answer is partial and carries the precedence limitation. A later projects chip after a clarification did not preserve the chosen project definition (turn 7). Structured memory did survive the partial-style clarification in turns 1–5: metric and year stayed until a later turn changed them.

### Follow-up after evidence limitations

Not re-run as its own browser thread after the policy answer. The policy API result already puts the missing precedence in limitations and suggested questions, separate from the answer. The projects clarification is the executed follow-up that had to carry an unresolved choice, and the chip did not complete it.

---

## 8. Headcount

Data Explorer showed **Authoritative headcount source** with the select on "Not configured". The copy says neither the directory nor a planning baseline is selected until one is saved.

| Step | Where | Result |
| --- | --- | --- |
| Unconfigured, "How many employees do we have?" | Live API | `clarification_needed`. Names employee directory and employee reference. Says a planning baseline is not chosen. Answer text contains neither 170 nor 960. |
| UI save `employee_directory` | Browser | Notice: "employee_directory is now the authoritative headcount source." |
| Same question | Live API | "Employee count: total: 170." Source: employee directory version 1. Dataset id `4ec76882-7228-43c6-98bc-74922fcdb82a`. The directory file has 170 rows. |
| UI save `employee_reference` | Browser | Notice names employee_reference. |
| Same question | Live API | "Employee count: total: 170." Source: employee reference version 1. The source name changed with the setting. |
| UI save `invoices` | Browser | Rejected: "The selected dataset is not an employee roster with a usable employee identifier." GET still returned employee_reference. |
| UI clear to Not configured | Browser | "No authoritative headcount source is set." |
| Same question | Live API | Clarification again. No 170 and no 960. |

The workspace was left unconfigured.

---

## 9. Frontend

Observed in the browser:

- The answer text is above sources, limitations, inferences, and the result table.
- "How this was routed" loads closed. The path is available inside it.
- Citations and "How this was calculated" open on click. Citation [4] matched the stored chunk.
- Spend and department results rendered as tables, including "Showing 6 rows" and "Showing 6 of 42 rows".
- Limitations use their own heading. Suggested questions use "Continue". They are not inside the answer paragraph.
- Light theme: page background `rgb(248, 250, 250)`, theme button "Theme: Light", no `dark` class.
- Dark theme: `dark` class, background `rgb(12, 27, 25)`, article `rgb(23, 40, 37)`, text `rgb(240, 244, 243)`. Restored to light afterward.
- Loading: "Understanding your question…" and "Working…".
- Backend stopped: alert "The workspace service could not be reached." with Retry. No invented total.

Frontend commands, this session:

| Check | Result |
| --- | --- |
| `npx tsc --noEmit` | exit 0 |
| `npx eslint src` | exit 0 |
| `query.test.tsx` | 9 passed |
| `answer.test.tsx` and `structured.test.tsx` | 8 passed |

---

## 10. Backend regression

Command: pytest on the R3.17 conversation tests, LangGraph and assistant routing/orchestration/reconciliation/query tests, R3.14.1 follow-ups, R3.13 relationship tests, R3.9 governance and live acceptance, R3.10–R3.12 FX tests, and answer-reliability tests.

First run: **202 passed, 2 failed**, about 228 seconds.

- `test_unified_query_provider_failure` failed because it patched a retrieval name the orchestrator no longer has. The patch now targets `retrieve_covered_documents`. Re-run: **passed**. Expected status remains `provider_error`.
- `test_live_northstar_r38_still_passes` failed in `grade_execution`: 45 evaluated, 42 passed, 3 failed. All three are headcount questions (`BQ-A-003`, `BQ-A-008`, `BQ-C-006`) while no authoritative source is configured. Actual status is `clarification_needed`. That matches the headcount rule exercised above. The expected benchmark status is still `answered`. Those expectations were not changed. The other 42 numerical cases passed, including the quarter behavior after the explainer fix (the three failures are only the headcount cases).

`test_r317_conversation.py` and `test_answer_reliability.py` passed, including the new regression tests for the asked amount, the unrelated negation, per-currency quarter changes, and a Q2–Q3 comparison span.

There is no `test_r316*.py` suite. R3.16 graph and assistant tests are the R3.15/assistant files in the command above.

---

## 11. Known limitations

- A dead model URL or an unknown model name returns HTTP 503 `assistant_unavailable` from the live route. Synthesis fallback runs only after evidence has already been retrieved. That path is covered by the unit test, not by those two live probes.
- The QAR follow-up answer states the correct total and filters, and its body is the capability dump rather than the short USD sentence.
- "What about those projects?" correctly refuses an unapproved join, then the 2024 project chip falls back to the generic expenditure clarification. Project is not a grouped dimension.
- The department-winner table shows a dash in the period column while the filter is 2025.
- "Break that down by department" was offered after a why answer that was already by department.
- With headcount unconfigured, three older numerical benchmark cases expect an employee count and get a clarification. That is the current governance behavior. The benchmark expectations were left as they are.
- The first browser pass of the USD 40,000 question, before the grounding fix, omitted the approver sentence. The corrected behavior was confirmed on the live API.

---

## 12. Verdict

**PASS WITH LIMITATIONS**

Document prose, citations, the USD 40,000 approval and procurement split, the USD 1,000 policy conflict, FY2026 operating expenses, Q3-versus-Q2 transaction changes, the spend follow-up chain through 2024, currency switching, headcount configuration, and the assistant chrome all ran against the restarted application. Figures that were checked against the CSVs match.

The release is limited by the project-chip follow-up, the mechanical QAR wording, live provider failure surfacing as 503 rather than a grounded fallback, and three headcount benchmark rows that still expect an answer when no source is configured.
