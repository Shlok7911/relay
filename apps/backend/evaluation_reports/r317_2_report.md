# Relay R3.17.2 — Conversational Reliability and Final Polish

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-15  
Workspace: Northstar Systems Group (`6b01b8ce-4ed0-4831-8199-881be1f1093a`)  
Application: `http://localhost:3000/assistant`  
API: `http://127.0.0.1:8000`  
Database: local PostgreSQL. No Alembic revision. Northstar files were not reseeded. Headcount was left **unconfigured**, which is how this run found it and how the benchmark restored it.

The LangGraph workflow is unchanged. Follow-up handling, answer wording, failure reporting, result presentation, and the headcount benchmark fixture were hardened inside the existing services.

---

## 1. Project follow-up continuity

### Root cause

"What about those projects?" was expanded with the earlier spend question. That full text contained "transaction" and "spend", so the cross-dataset gate treated it as a request to join expense transactions to the project register. No such relationship is approved, so the turn stopped on a join refusal and offered no executable chip.

A chip that did get through, such as "2024 expense_transactions as previously filtered, grouped by project_id", was then attached as `User clarification` of the original "How much did we spend?" question. That question is still ambiguous, the chip is not one of the metric choices, and Relay asked again whether the user meant transaction expenditure or reported operating expenses.

### Project grouping decision

Direct grouping by `expense_transactions.project_id` is safe. The column is on the expense row. The existing compiler groups any column of the source table. No join is added.

`project_id` is used when it is on that table. `project_name` is used only when it is on the same table. A project register name is not pulled in without an approved relationship.

When both the expense project key and project-register expenditure exist, Relay asks which one is meant. The chips are only interpretations the query engine can run:

- `Group 2024 transaction expenditure by project`
- `Show project expenditure`

A selected chip is expanded as a follow-up against structured memory, not as a fresh reading of the first spend question. A metric chip such as "Transaction-level expenditure" still resolves the original ambiguous question.

### Before

1. How much did we spend in 2025? → clarification.
2. Transaction-level expenditure → 2025 totals by currency.
3. Which department spent the most? → 2025 winners.
4. Why? → 2025 by department. Chip: "Break that down by department."
5. Compare that with 2024. → 2024 by department.
6. What about those projects? → join refusal, or a clarification whose chip then fell back to the generic expenditure question.

### After (live API, same chat)

6. What about those projects?

> The previous filter was 2024. Those projects can mean the project identifier already stored on expense transactions, grouped without a join, or the project register expenditure totals. There is no approved join between those datasets.

Options: `Group 2024 transaction expenditure by project`, `Show project expenditure`.

7. Group 2024 transaction expenditure by project.

Status `answered`. Metric stayed transaction expenditure. Filter stayed `transaction_date` from 2024-01-01 through 2024-12-31. The plan has no joins. Rows include `project` values such as `P001` together with the department grouping already in memory. Currencies stay separate. The first cells include Engineering P001 CAD 9462.84.

A direct question, "Show 2024 transaction expenditure grouped by project.", is answered on `expense_transactions.project_id` and does not enter the join path. "Show payments grouped by project." is unsupported and offers no project chip, because that table has no project key.

---

## 2. Conversational wording

### Root cause

"What about QAR?" was not a recognized follow-up, so planning left the deterministic answer unset. The assistant then led with "Capabilities executed: structured querying..." even though the QAR total and the 2025 filter were already known.

### After

A short currency follow-up replaces the source-currency filter. It does not start a conversion and does not drop the year.

Live API, fresh chat:

- "What was our transaction expenditure in USD in 2025?"  
  "In 2025, transaction expenditure recorded in USD was USD 281,757.23."  
  Filters: `currency = USD` and the 2025 date range. 281,757.23 matches the CSV total used in R3.17.

- "What about QAR?"  
  "In 2025, transaction expenditure recorded in QAR was QAR 4,022,379.09."  
  Filters: `currency = QAR` and the same 2025 range. 4,022,379.09 matches the CSV total.

EUR is covered by the same follow-up parser in `test_currency_follow_up_keeps_the_period_and_reads_as_a_sentence`. Deterministic fallback uses this sentence when the result is one recorded currency total, and it no longer leads with capability or routing language. Source, filters, and calculation details stay available in the existing evidence sections.

---

## 3. Provider failure matrix

Routing, embeddings, and synthesis share the configured chat or embedding provider. Query planning and structured execution do not, once a question is recognized by the deterministic metric layer. Embedding dimensions and the configured embedding model are not switched.

| Stage | Needs the external model? | If it fails before evidence | If evidence already exists |
| --- | --- | --- | --- |
| Capability routing | Only when the deterministic metric and expenditure routes do not apply | `provider_error`. No retrieval. No document answer. Retry. | Not this stage |
| Query planning | Only when deterministic understanding defers | No fabricated total | Structured execution can still return its own result |
| Embedding generation | Yes, for document retrieval | `provider_error`. Says no passages were retrieved and the embedding model was not changed | Not claimed as a grounded answer |
| Document retrieval | Uses the embedding provider, then the database | `provider_error`. Says the question was not answered from documents | Not claimed as a grounded answer |
| Evidence validation | No | Does not invent evidence | Keeps what was retrieved |
| Answer synthesis | Yes, for document and hybrid prose | Does not run a grounded fallback | Document prose fallback keeps citations. Structured totals use the deterministic sentence and do not call the synthesizer |

Grounded fallback is supported only after evidence exists: synthesis failure on a retrieved document, and structured execution when synthesis fails or is not required. Router failure, embedding failure, and retrieval failure before any passage or row exists do not set `used_fallback` and do not say the assistant answered from documents.

Tests: `test_provider_failures_do_not_invent_a_grounded_answer` and the existing synthesis-after-evidence test in `test_assistant_reconciliation.py`. The live server was left on the normal model. A dead-model browser outage was not repeated.

---

## 4. Structured presentation

### Period column

Department winners had a Period column whose cells were empty, so the page showed an em dash. The 2025 constraint was a filter, not a grouped period. Writing "2025" into the result row made the numerical benchmark treat it as a different group, so the row period stays empty. The page fills an empty Period cell from a single year in the applied filters and leaves the dash when the filters span more than one year.

Browser, "Which department had the highest transaction expenditure in 2025?": the Period column shows 2025 on all six winner rows (Operations CAD 103,230.95, Sales GBP 295,653.38, and the other currency winners). "Showing 6 of 42 rows."

### Follow-up chips

"Break that down by department." was offered whenever the question contained "why" and the word department was absent from the filter text. A department breakdown is a grouping, not a filter. Suggestions now skip a dimension already present and offer the next supported one: vendor, then quarter. Project, region, and other unsupported dimensions are not suggested.

Browser, follow-up "Why?" on that department result: Continue shows "Break that down by vendor." It does not show "Break that down by department."

---

## 5. Headcount benchmark

`BQ-A-003`, `BQ-A-008`, and `BQ-C-006` still expect the employee_reference counts (company total, Engineering, and counts by department). Those counts are the CSV ground truth and were not changed.

The live workspace has more than one employee dataset and no authoritative source. Production correctly returns `clarification_needed` in that state. `grade_execution` now reads that workspace setting, the same way a live query does.

The numerical benchmark declares its own setting for the run: it selects the dataset whose name contains `employee_reference`, grades, then restores the previous setting and commits that restore. After this run, `GET /api/v1/datasets/headcount-source` returned `unconfigured`.

`test_live_northstar_r38_still_passes` and `test_live_northstar_numerical_evaluation` both passed after that change: 45 evaluated, 45 passed, including the three headcount cases and `BQ-C-007`.

---

## 6. Tests

Backend regression (R3.17 conversation, LangGraph and assistant routing, reconciliation, R3.14.1 continuity, R3.13 relationships, R3.9 governance and live acceptance, R3.10–R3.12 FX, assistant query tests, R3.8 and R3.14 live acceptance):

- First full run: **219 passed, 2 failed**. Both failures were `BQ-C-007` after the winner row had been given a synthetic period. That write was removed.
- Re-run of the two numerical suites and the period unit test: **3 passed**.
- Re-run after the same-table project guard: conversation, R3.13 relationships, and R3.14.1 follow-ups, **35 passed**.

Frontend, this session:

| Check | Result |
| --- | --- |
| `npx tsc --noEmit` | exit 0 |
| `npx eslint src` | exit 0 |
| `query.test.tsx` | 9 passed |
| `structured.test.tsx` | 4 passed |
| `answer.test.tsx` | 4 passed |
| `expenditure-winners.test.tsx` | 3 passed |

### Browser

The assistant page was used in the running app. The department-winner table shows Period `2025`. The Why follow-up offers a vendor breakdown. Loading copy was "Understanding your question…" and "Working…". The project and QAR transcripts above were the live API on the restarted backend, same workspace header the page sends. Northstar data and the unconfigured headcount setting were preserved.

---

## 7. Remaining limitations

- Project results use `project_id` (for example `P001`). Project names stay on the register until a relationship is approved. Relay does not join them.
- "Those projects" adds project to the grouping already in memory. After a department breakdown, the 2024 result is department, project, and currency, not project alone.
- The project answer text lists the first grouped lines. The full 131-row result is in the table.
- A model or embedding outage before any evidence is a retryable `provider_error`, not a document answer. That path is unit-tested. It was not driven again by pointing the live server at a dead model.
- Single-currency sentences still end with the dataset source. Routing steps and capability names are not in the answer.

---

## 8. Verdict

**PASS WITH LIMITATIONS**

The project chip keeps 2024 transaction expenditure and groups `expense_transactions.project_id` without a join. QAR and USD follow-ups use a short sentence and the CSV totals. Provider failures before evidence stay errors. The department period shows 2025, and the department chip is not repeated. The headcount benchmark configures `employee_reference` for the run, matches the existing counts, and restores the workspace to unconfigured.

The release is limited by project identifiers without register names, and by project grouping being added to the department breakdown already in the conversation.
