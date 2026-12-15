# Relay R3.16 — Live Assistant Acceptance & Production Hardening

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-15  
Workspace: Northstar Systems Group (`6b01b8ce-4ed0-4831-8199-881be1f1093a`)  
Database: local PostgreSQL on port 5434. No new Alembic revision. Northstar source files were not reseeded. The invoice-to-project relationship stayed pending. The purchase-order vendor relationship used for the stale test was restored to `approved` / `safe_for_execution`.

Independent numerical checks use the existing `ground_truth.py` and `ground_truth_r314.py` modules. Those modules read the original CSV files with `csv` and `Decimal`. They do not import the planner, the relationship resolver, the SQL compiler, the executor, or FX conversion.

The live cases are in `evaluation_reports/r316_live.json`. Final run: **31 passed, 2 failed**, 33 cases, through `POST /api/v1/assistant/query` on the real graph, database, and OpenRouter configuration, except the three injected failure cases noted below.

---

## 1. Live architecture and request lifecycle

A browser question does not carry a workspace id. The Next.js route `POST /api/relay/assistant/query` reads `RELAY_WORKSPACE_ID` and `RELAY_API_BASE` on the server and forwards the body with `X-Workspace-Id`. The FastAPI dependency `require_workspace` is the only reader of that header. The body model is `extra=forbid`, so a client `workspace_id` is rejected with 422.

`POST /assistant/query` loads the workspace routing catalog, drops document and dataset ids that are not ready in that catalog, and cleans structured memory. It then calls `answer_workspace_question`, which runs the compiled LangGraph workflow. The graph has no cycle and no checkpointer. The recursion limit is 12.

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

| Node | What it does |
| --- | --- |
| `load_context` | Re-checks client context against the catalog, expands a follow-up or clarification, cleans memory |
| `route` | `select_route`: deterministic structured or cross-dataset label, otherwise the capability router |
| `documents` | Existing document retrieval |
| `structured` | Existing structured query service |
| `cross_dataset` | The same structured service when the question or carried relationship is cross-dataset |
| `hybrid` | Retrieval and the structured service together, on separate sessions |
| `clarify` | No retrieval and no SQL |
| `validate_evidence` | Packs evidence and records a failed side |
| `synthesize` | `compose_assistant_answer` |
| `validate_answer` | Restores a rewritten structured answer and drops citations that are not in the workspace |

`cross_dataset` is a path label. It is not a second query engine. A dropped connection (`TimeoutError`, `OperationalError`, `InterfaceError`, or `assistant_unavailable`) is retried once inside the capability call. Validation and abstention are not retried. Graph state holds routing, evidence handles, and short trace codes. It does not hold API keys, raw document bodies, or relationship approvals. Workspace identity stays on the request context.

Document-only answers are the retrieved excerpts. Structured answers keep the query service's prepared text. Hybrid answers call the synthesizer, then drop claims and citation markers the evidence does not support. A provider failure on that step falls back to the same grounded excerpt and structured text.

One wiring gap was fixed in this milestone. The route already built the capability router from settings, and it did not pass those settings into the graph, so hybrid synthesis returned the fallback in a few milliseconds and never called the model. The route now passes `get_settings()`. Injected test synthesizers are still used when a test supplies one. The final live run shows hybrid `synthesize` at 4.2s and 16.2s, which is a model call.

Two routing bugs were also fixed, without a new query engine:

- "What are operating expenses…" and "What is transaction expenditure…" were parsed as department filters named `are` and `is`. Those function words are now ignored, as are the other closed-class words added beside them. "Engineering expenditure" still filters to Engineering.
- "Give me an accounting-approved valuation of QAR 100,000 in USD." did not match the existing spot-conversion pattern, so the model router sent it to documents. `valuation of` now uses the existing FX gate. On Northstar that gate refuses accounting because no accounting rate source is configured, and no query runs.
- "Who must approve…" was captured as a structured expense question in about 65ms and never opened the policies. That wording now routes to documents unless the question also asks for a total, sum, or count.

Conversation context remains client-carried. No conversation table was added. A refresh drops it, because it lives in React state.

---

## 2. Northstar acceptance results

| Case | Result |
| --- | --- |
| Priority 1 SLA, one contract family | Answered from documents. Opened citation excerpts say acknowledgement is within 30 minutes, with a workaround. Chunk text matched the stored workspace chunk. |
| USD 40,000 commitment, financial policy and procurement policy | **Failed this run.** Retrieved the procurement policy and two SOPs. The financial-policy threshold table was not in the citation set. The procurement excerpt is cut before the three-bid sentence. An earlier run of the same question did cite `financial_management_policy.md` and showed "Department head and Finance Controller" for 10,001–50,000. Retrieval is not stable across those two files. |
| Who must approve a USD 1,000 employee expense | Answered from documents. Citations include `employee_expense_reimbursement_policy.md` (line manager at or below USD 500; department head for USD 501–2,500) and `financial_management_policy.md` (line manager through USD 2,500). The answer lists both. It does not collapse them into one rule. |
| Exact customer-level revenue by country | Unsupported. The answer says the catalog has no customer-country revenue source. No country revenue figure was invented. |
| Operating expenses by quarter for FY2026 | Answered. FY2026 quarters match the CSV (below). The same answer also lists FY2024 and FY2025. The year was not applied as a filter. |
| Transaction expenditure by department in 2025 | Answered. Every independent department and currency total from `expense_transactions.csv` is present. |
| Invoice totals | Answered. USD 3,017,946.00. Currencies were not combined. |
| How many employees do we have? | Clarification: more than one employee dataset can answer, and `workspace_headcount_configs` is empty. No count was guessed, and 960 was not used. |
| Break that down by department, after that clarification | Stayed a clarification. No dataset was selected. |
| How many projects do we have? | Answered. 22. Project register version 1. |
| QAR 100,000 in USD today | Answered. Indicative USD 27,472.53 at the QCB official buy rate 0.274725274725 on 2026-12-14. Completeness, informational purpose, and the refusal of settlement and accounting use are in the answer. |
| Accounting-approved valuation of QAR 100,000 | Unsupported. No rows. |
| Supplier settlement amount for QAR 100,000 | Clarification. No rows. |
| Purchase-order value by vendor | Answered. 35 USD groups. Top is V015 at 160,404.04. Relationship `0502a397-906d-4ae6-bf0a-e3e2a3aa16e9`. |
| Invoice totals by vendor | Answered from the invoice file and relationship `e9df811f-6371-48b4-a836-1f7c159d7f58`. Not added to the purchase-order file. |
| Purchase-order value by project | Answered. Blank project group 1,363,516.27 USD. Null rate 44.17% disclosed. |
| Employee headcount by department | Answered. 170 employees. Engineering 25, Product 25, five departments at 24. |
| Project counts by department | Answered. 22 projects. Engineering 5, Operations 4, Finance & Legal 3, Product 3, Sales 3, Marketing 2, People & Culture 2. |
| Show the top three, after purchase orders by vendor | Answered. 160,404.04, 140,762.09, 138,305.73. Same relationship and `purchase_orders.total_amount` grain. |
| Invoice totals by project | Clarification. The direct relationship is pending. |
| Annual contract value per purchase order | Clarification. Fan-out was not executed. |
| Add USD and QAR purchase-order totals | Unsupported. |
| Planning baseline of 960 and the employee directory | Partial. The synthesizer quoted the company overview: 960 people. It did not state 170, because the structured side has no configured headcount source and returned no rows. |
| Closing cash at 31 December 2026, policy and quarterly figures | Partial. The answer says that balance is not in the evidence. |

---

## 3. Independent numerical verification

CSV totals, quantized with `Decimal`:

| Check | Independent total | Live answer |
| --- | --- | --- |
| Invoice totals | USD 3,017,946.00 | USD 3,017,946.00 |
| FY2026 operating expenses by quarter | 2026 Q1 7,443,295.00; Q2 7,750,235.00; Q3 7,826,970.00; Q4 7,673,500.00 | Those four amounts. FY2024 and FY2025 quarters were also listed. |
| 2025 transaction expenditure by department and currency | Every group from `transaction_facts(year=2025, by_department=True)` | Every amount present. No missing group. |
| Purchase orders by vendor, top three USD | V015 160,404.04; V013 140,762.09; V010 138,305.73 | Same three amounts. 35 vendor groups. USD only. |
| Invoices by vendor, top three USD | Same three amounts, from the invoice file | Same three amounts. Not added to purchase orders. |
| Purchase orders by project, blank key, USD | 1,363,516.27 | 1,363,516.27, kept as its own group. |
| Employee headcount by department | 170. Engineering 25, Product 25, and 24 in each of the other five departments | Same counts. |
| Project counts by department | 22. Engineering 5, Operations 4, Finance & Legal 3, Product 3, Sales 3, Marketing 2, People & Culture 2 | Same counts. |
| QAR 100,000 today | Live QCB rate, not the synthetic planning rate | 100,000 × 0.274725274725 = 27,472.527…, rounded half up to USD 27,472.53. Completeness says the stated amount was converted. |

`r316_live.json` records no amount mismatches on the cases marked passed. Purchase-order and invoice top-three vendors happen to match in this extract. They were calculated from different files and different fact tables.

---

## 4. Browser-level results

Frontend: `http://localhost:3000/assistant`. Backend: `http://127.0.0.1:8000`. The page was exercised in the browser, not only rendered by the test runner.

`http://127.0.0.1:3000` did not hydrate. Next.js blocked the dev scripts as a cross-origin host. `http://localhost:3000` hydrated, and that is the origin used below.

| Check | Observed |
| --- | --- |
| Open the workspace assistant | Empty prompt: "Ask a question about this workspace." One composer. Send disabled until there is text. |
| Submit "How many projects do we have?" | Button changed to "Working…". Answer: project count 22, source project register version 1, matched 22, excluded 0. |
| Execution path | `Path: load_context → route → structured → validate_evidence → synthesize → validate_answer` |
| Follow-up "Break that down by department." | Loading text "Understanding your question…" while the first answer stayed on screen. Second answer: Engineering 5, Finance & Legal 3, Marketing 2, Operations 4, People & Culture 2, Product 3, Sales 3. The first answer was still the total of 22. |
| Document question | Documents path. Five contract citations. Opening citation 2 showed the stored excerpt: Priority 1 acknowledgement within 30 minutes, with a workaround. "Open source" links are present. |
| Themes | System, Dark, and Light all switched. The answers stayed. Light remained selected after refresh, because theme is stored in the browser. The conversation is not. |
| Refresh | The transcript returned to the empty prompt. No previous answer was shown as the current result. |
| Backend stopped, then the same project question | Loading, then "The workspace service could not be reached." with Retry. No project count was shown as a successful new answer. |

A Next.js dev overlay reported a hydration notice pointing at the assistant page heading. The composer, answers, citations, and theme control still worked. That overlay was not treated as a passed or failed product assertion.

---

## 5. Workspace-isolation results

| Check | Result |
| --- | --- |
| Body field `workspace_id` | 422. The body does not accept it. |
| Missing `X-Workspace-Id` | 401. |
| Unknown workspace id | 404. |
| Client document id, dataset id, unknown metric, and unknown relationship id on a Northstar request | 200. Those ids were not kept on the next context and were not cited. |
| Northstar purchase-order memory replayed against a new empty workspace | Clarification. The vendor total 160,404.04 was not returned. The empty workspace row was deleted afterward. |
| Purchase-order vendor relationship marked stale, then the vendor question | Clarification: the relationship is stale and must be revalidated. No vendor rows. The row was restored to approved and executable. A later read confirmed `approved` / `safe_for_execution` true. |
| Follow-up after an unconfigured headcount clarification | Clarification again. No dataset was chosen. |

Workspace identity for these calls came from the header checked by the server. Client-carried relationship ids are still UUIDs until the structured service checks them against the approved catalog. A stale or missing id does not become a join.

---

## 6. Provider and graph failure tests

Injected on the real Northstar session, with the real graph:

| Case | Result |
| --- | --- |
| Document retrieval raises `TimeoutError` | Two document calls, zero structured calls, `retry_count` 1, status `insufficient_evidence`. The answer says retrieval failed and that a missing file is not proof a policy does not exist. |
| Hybrid, documents time out, structured query is real | Two document calls, one structured call. The structured side asked which employee dataset to use. It did not invent 170. |
| Hybrid, structured side times out, document retrieval is real | Two structured calls, one document call. Status unsupported for the failed side. The document side was not cancelled. |

`tests/unit/test_r315_graph.py` and `tests/unit/test_assistant_reconciliation.py` cover malformed provider output, empty retrieval, citation rejection, validation that is not retried, and an execution report with no excerpt or secret. Those modules were included in the unit run below.

Retry stays at one extra attempt. A validation error is not retried. The structured side of a hybrid call is not repeated when only documents fail. Fallback text stays on the retrieved evidence or the prepared structured answer.

---

## 7. Performance measurements

Final live run, 27 HTTP questions. Times are from the execution report except HTTP time, which is the test client.

| Stage | Calls | Average | Max |
| --- | --- | --- | --- |
| End-to-end HTTP | 27 | 4.06 s | 25.67 s |
| `route` | 27 | 1.67 s | 12.85 s |
| `documents` | 4 | 0.24 s | 0.78 s |
| `structured` | 8 | 0.58 s | 3.53 s |
| `cross_dataset` | 11 | 2.56 s | 8.53 s |
| `hybrid` (retrieval and SQL together) | 2 | 4.70 s | 5.94 s |
| `synthesize` | 27 | 0.76 s | 16.17 s |
| `load_context` | 27 | under 1 ms | 0.1 ms |
| `validate_evidence` | 27 | 0.5 ms | 4.4 ms |
| `validate_answer` | 27 | 0.4 ms | 2.3 ms |

The R3.15 baseline measured about **2.2 ms** of graph overhead before any retrieval, SQL, or model call. The bookkeeping nodes are still in that range. The live time is elsewhere.

The slow stages are the capability-router model on questions the deterministic label does not catch, cross-dataset execution (the vendor and project purchase-order questions were 6–9 seconds), and hybrid synthesis once it is actually invoked (4.2 seconds on the headcount question, 16.2 seconds on the closing-cash question). Document retrieval itself stayed under a second. A bounded retry of a forced timeout added one extra capability call and finished in under 100 ms, because the injected failure did not wait on the network.

No change was made to chunking, SQL, or the model for speed. The measured bottleneck is the model call on the router and on hybrid synthesis, then cross-dataset execution.

---

## 8. Frontend test results

From `apps/frontend`, after the null-narrowing edit in `query.test.tsx`:

| Check | Command | Result |
| --- | --- | --- |
| Unit tests | `npx tsx --test` on all `src/**/*.test.ts` and `src/**/*.test.tsx` | **87 passed, 0 failed, 22 suites** |
| TypeScript | `npx tsc --noEmit` | Pass, exit 0. Before the edit, `query.test.tsx` failed because `parseUnifiedResponse` can be null. The assertions are unchanged. |
| ESLint | `npx eslint src`, then `npx eslint src/lib/assistant/query.test.tsx` after the edit | Pass, exit 0 |

From `apps/backend`:

```text
python -m pytest tests/unit/test_r315_graph.py tests/unit/test_assistant_reconciliation.py tests/unit/test_assistant_orchestrator.py tests/unit/test_assistant_context.py tests/api/test_assistant_query.py tests/api/test_assistant_orchestration.py -q --tb=line
```

**76 passed, 1 skipped, 0 failed**, in 421.93s. The skip happened while Postgres on port 5434 was not up yet. The live acceptance run after that used the database. No test was deleted or weakened.

Also passed, after the department and valuation fixes:

- `test_function_words_are_not_read_as_departments`
- `test_accounting_valuation_wording_uses_the_existing_gate`
- `test_spot_conversion_is_current_and_indicative`

---

## 9. Known limitations

- A USD 40,000 approval question does not reliably retrieve both the financial policy and the three-bid procurement sentence. One run did. The recorded run retrieved the procurement policy and cut the excerpt before "three written bids", and it did not cite the financial policy. Document answers are still the retrieved excerpts, not a separate prose pass.
- "What are operating expenses by quarter for FY2026?" returns every year in the quarterly file. The FY2026 amounts match the CSV. The other years are extra.
- `workspace_headcount_configs` is empty, and more than one employee dataset is loaded. "How many employees do we have?" asks which dataset. It does not guess, and it does not use the 960-person planning baseline. Headcount by department still answers 170, because that question uses the approved relationship. A follow-up cannot continue a clarification that never chose a dataset.
- The hybrid question states the 960 baseline and correctly says the directory count is not in the structured result. It does not produce 170 until a headcount source is configured.
- The employee-expense and financial-policy thresholds are both cited for a USD 1,000 claim. The answer lists them. It does not add a sentence that they disagree. That disagreement is visible in the two excerpts: line manager through USD 2,500 in the financial policy, and department head from USD 501 in the reimbursement policy.
- Invoice totals by project stay pending. Coverage was not treated as approval.
- Settlement of QAR 100,000 asks which supplier and date. It does not run a query. Accounting valuation is unsupported and does not run a query.
- Conversation context is lost on refresh. That is the client-carried design. Theme preference is stored separately and survives refresh.
- The Next.js dev overlay reported a hydration notice on the assistant page. It did not block submission, answers, citations, or the theme control.
- Graph bookkeeping is not the latency problem. Router model calls, hybrid synthesis, and cross-dataset execution are.
- No conversation database, no new SQL generator, no new relationship approval, and no financial rule change were added.

---

## 10. Final verdict

**PASS WITH LIMITATIONS**

A user can open the Northstar assistant in the browser, ask a project-count question, see the loading state, read a grounded total of 22, follow up by department and get the CSV counts, open a contract citation whose excerpt contains the Priority 1 acknowledgement rule, switch light and dark themes, lose the conversation on refresh, and see a failed request as an error with Retry rather than as a successful answer.

Structured, cross-dataset, currency, accounting, settlement, stale-relationship, and workspace-isolation checks behaved as the existing rules require. The two failed live cases are the unstable USD 40,000 document retrieval and the hybrid directory count, which abstains because no headcount source is configured. Financial figures that were checked against the CSV matched. The purchase-order vendor relationship was restored after the stale test.
