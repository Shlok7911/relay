# Relay R3.14.1 — Cross-Dataset Stabilisation & Regression Closure

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-14  
Workspace: Northstar Systems Group  
Database: local PostgreSQL. No new Alembic revision. Northstar source files were not reseeded and source records were not edited.

Independent checks use `ground_truth_r314.py`, which reads the original CSV files with `csv` and `Decimal`. That module does not import the planner, the relationship resolver, the SQL compiler, the executor, or FX conversion.

---

## 1. Root cause of the headcount follow-up failure

`test_live_northstar_r39_headcount_and_governance` asks "How many employees do we have?" and then "Break that down by department." The assistant expands the second turn to a string that still contains the original sentence:

```text
How many employees do we have?
Follow-up: Break that down by department.
```

`route_label` scans the whole string. `_HEADCOUNT` matches "how many employees" and `_BY_DEPARTMENT` matches "by department", so the label becomes "Employee headcount by department". On Northstar that label has an approved forward path, `employee_directory.department` → `department_master.department`. `interpret_business` therefore built a new cross-dataset plan and the query service executed that plan before the R3.9 headcount continuation.

The R3.9 path is the one that keeps the configured employee-directory source and answers in the form the test expects ("employee directory", "Engineering: 25"). The recaptured plan never reached that path. The failure is specific to a workspace where the department relationship is already approved. A catalog without that path returns no business plan, which is why the same follow-up could pass in unit tests and fail only on live Northstar.

## 2. Final fix and its scope

The one-line guard added after the 734-passed, 1-failed run was:

```python
if "\nFollow-up:" in text or "\nUser clarification:" in text:
    return None
```

That stopped the recapture, and the targeted test then passed. It was not sufficient evidence that follow-ups were safe.

- It classified every follow-up as "not a business question", including a follow-up whose own clause is a complete cross-dataset question.
- It did not preserve the previous metric, datasets, grouping, filters, currency, or period. Those stay intact only if the next planner rebuilds them.
- The replay path parsed the whole expanded question, so a dimension named in the original sentence could be applied again. Stored period and row filters were not put back on the plan. An ambiguous follow-up was not turned into a clarification. A many-to-many or reversed edge still present on the catalog object could be joined.

The final behaviour:

- A user clarification is still not a new business plan. It belongs to the question being clarified.
- A follow-up is classified from the clause after `Follow-up:` only. "Break that down by department" does not name headcount, so it is not a new cross-dataset headcount query. The configured employee-count continuation runs, keeps `employee_count` and the configured dataset, and adds department grouping.
- An explicit follow-up that itself names a purchase-order, invoice, headcount, or project-count question can still be planned when no approved relationship is being continued. The guard is no longer a blanket block.
- When the previous answer carries relationship ids, replay runs first. Every id is checked against the current approved catalog. Missing, stale, rejected, and unapproved ids are not in that catalog, so they are not executed. Many-to-many and unsafe edges are refused. An edge that does not start at the previous fact table is not reversed. The metric, aggregation, source table, relationship path, reporting currency, and valuation purpose are copied. Stored filters and the stored period are applied again. "Show the top three" changes the limit. "Break that down by department" adds department grouping and leaves the metric, path, filters, currency, and period in place. "Only 2025" replaces the period. If the fact table does not have exactly one date column, the period is not dropped and the query does not run.
- A follow-up that names a different metric, including purchase orders after an invoice total, asks for clarification. The previous plan is not executed and the metric is not switched.
- "Compare expenses." asks which expenses to use.
- Replay plans are marked grounded. The assistant is required to use the executed result. No model arithmetic replaces it. Sums still group by the source currency column and do not convert.

Client-carried memory is still cleaned before use. Unknown metrics are dropped. Relationship ids that are not in the approved catalog cannot become joins.

## 3. Files changed

- `apps/backend/src/relay/structured/relationships/business.py` — follow-up classification uses only the follow-up clause.
- `apps/backend/src/relay/structured/relationships/questions.py` — replay revalidates the carried path and reapplies grouping, filters, period, limit, and currency grouping.
- `apps/backend/tests/unit/test_r3141_follow_up.py` — new continuity and rejection tests. No database and no model calls.
- `apps/backend/evaluation_reports/r314_live.json` — rewritten by the existing Northstar acceptance test. Invoice-to-project stayed pending.

No migration, no LangGraph, no second query engine, no automatic approval, and no frontend redesign.

## 4. New regression tests

`tests/unit/test_r3141_follow_up.py` (12 tests):

| Test | What it locks |
| --- | --- |
| Headcount follow-up is not recaptured | The expanded "How many employees… / Break that down by department" string still matches the cross-dataset label, and `interpret_business` returns no plan. Continuity keeps `employee_count`, the directory table, and department grouping. |
| Project-count follow-up is not recaptured | "How many projects… by department / Show the top three" is not rebuilt as a new department plan. Continuity keeps `project_count`, the register, department grouping, and limit 3. |
| Top three | Invoice metric, `total_amount`, vendor relationship, vendor grouping, Paid filter, 2024 period, source currency, and informational valuation stay. Limit becomes 3. The plan validates. |
| Break that down by department | Grouping gains department. Metric, amount column, relationship, limit, period, Paid filter, and currency grouping stay. |
| Only 2025 | The period becomes 2025-01-01 through 2025-12-31. Metric, grouping, filter, and relationship stay. |
| Period without a date column | The query is not run. The answer says the metric was not changed. |
| Invoice follow-up naming purchase orders | With invoice relationship memory, the follow-up is a clarification and no purchase-order plan is built. The same sentence with no carried relationship is still planned as purchase orders, so the guard is not a blanket block. |
| Ambiguous follow-up | "Compare expenses." clarifies and does not change the metric. |
| Missing relationship id | A deleted, stale, or unapproved id is absent from the approved catalog. Replay clarifies and does not substitute another relationship. |
| Many-to-many | The carried edge is not executed. |
| Reversed edge | The edge is not walked backwards. |
| Headcount and project-count replay | "Show the top three" stays a count of the previous table and relationship. It does not become a sum. |

Existing R3.14 unit tests still cover a missing project path, an approved vendor sum on the purchase-order grain, a same-table vendor total when nothing is approved, ambiguous paths, a reversed edge, two-fact refusal, contract-value fan-out, an unapproved join key, settlement refusal, and distinct pending versus stale messages.

## 5. Full backend suite

Command, from `apps/backend`, after the final code change:

```text
python -m pytest -q --tb=line
```

Result: **776 passed, 211 warnings, 0 failed, 0 skipped**, in 782.71s. Exit code 0.

The warnings are existing `anyio` and `openpyxl` deprecations. No test was deleted, skipped, or weakened. There was no pre-existing failure left in this run.

This count includes `tests/unit`, `tests/api`, `tests/schema`, and `tests/assist`, including the R3.8–R3.14 live acceptance modules. The earlier R3.14 report's 734 passed / 1 failed figure excluded the R3.14 live file and was taken before this follow-up work and before this rerun.

## 6. Targeted regression

Command, from `apps/backend`:

```text
python -m pytest tests/unit/test_r3141_follow_up.py tests/unit/test_r314_cross_dataset.py tests/unit/test_follow_up_continuity.py tests/unit/test_r39_governance.py tests/unit/test_assistant_orchestrator.py tests/unit/test_assistant_context.py tests/api/test_assistant_orchestration.py tests/unit/test_r313_relationships.py tests/unit/test_r312_fx.py tests/unit/test_r311_fx.py tests/unit/test_r310_intelligence.py tests/unit/test_r310_fx.py tests/unit/test_financial_comparison.py tests/unit/test_query_intelligence.py tests/api/test_r39_governance.py -q --tb=line
```

Result: **133 passed, 1 warning**, in 24.70s. Exit code 0.

That set covers the new follow-up tests, R3.14 planning, single-dataset continuity, R3.9 headcount governance, assistant orchestration, R3.10–R3.13 unit coverage, and financial comparison.

Live R3.8–R3.14 command, from `apps/backend`:

```text
python -m pytest tests/api/test_r39_live_acceptance.py tests/api/test_r38_live_acceptance.py tests/api/test_r310_live_acceptance.py tests/api/test_r311_live_acceptance.py tests/api/test_r312_live_acceptance.py tests/api/test_r313_relationships.py tests/api/test_r314_live_acceptance.py -q --tb=line
```

Result: **13 passed, 1 warning**, in 387.96s. Exit code 0.

`test_live_northstar_r39_headcount_and_governance` is in that command. "Break that down by department." stayed on the employee directory answer.

## 7. Frontend, typecheck, and lint

From `apps/frontend`:

| Check | Command | Result |
| --- | --- | --- |
| TypeScript | `npx tsc --noEmit` | Pass, exit 0 |
| ESLint | `npx eslint src/components/data/relationship-board.tsx src/lib/data/relationships.ts src/lib/data/relationships.test.ts` | Pass, exit 0, no findings |

`node --experimental-strip-types --test` cannot load these tests. `relationships.test.ts` imports `./relationships` without a TypeScript extension, and `relationship-layout.test.ts` imports the `@/` alias. `package.json` has no test script. Those tests were not executed, and this report does not claim they passed.

The relationship board still shows approval status, validation status (`approved`, `pending` via the candidate filter, `rejected`, `stale`), cardinality, and whether the row is executable or blocked. `queryUseLabel` returns "Available to cross-dataset queries." only when `safe_for_execution` is true. Otherwise it shows `block_reason`, or "Not used by queries." Approve is disabled when validation is stale or fan-out is unsafe. Cross-dataset answers include the join path and relationship id in the answer text, as in the Northstar run below. The structured execution parser does not expose `relationship_ids` as a separate field on the calculation panel. The canvas was not clicked in a browser.

## 8. Live Northstar acceptance

`tests/api/test_r314_live_acceptance.py` calls `grade_r314` on the existing Northstar workspace. The capability router raises if a case reaches it. **14 passed, 0 failed.** Details are in `evaluation_reports/r314_live.json`. The invoice-to-project relationship `0ed73524-08e5-402b-b57a-70f284a87205` was left pending. Its evidence would pass the approval checks. It was not approved to increase coverage.

| Case | Result |
| --- | --- |
| Purchase-order value by vendor | Answered. 35 vendors, USD. Highest is V015 at 160404.04. Relationship `0502a397-906d-4ae6-bf0a-e3e2a3aa16e9`. |
| Invoice totals by vendor | Answered. Relationship `e9df811f-6371-48b4-a836-1f7c159d7f58`. |
| Purchase-order value by project | Answered. Blank project group 1363516.27 USD. Null rate 44.17% disclosed. Relationship `c77b37ed-7c50-4ebc-97be-b79cccd951c8`. |
| Employee headcount by department | Answered. 170 employees. Engineering 25, Product 25, five departments at 24. Relationship `218b8cea-7397-4bd9-ba92-7854787ec4f5`. |
| Project counts by department | Answered. 22 projects. Relationship `62dc810c-9fbd-42be-949e-1faaf420c868`. |
| Invoice totals alongside purchase-order totals | Answered. Facts were aggregated separately and not added. |
| Top three after purchase orders by vendor | Answered. 160404.04, 140762.09, 138305.73. Same relationship and `purchase_orders.total_amount` grain. |
| Invoice totals by project | Clarification. The direct relationship is pending. The path was not reversed through purchase orders. |
| Join on `invoice_reference` | Clarification. That key is not approved and was not replaced. |
| Annual contract value per purchase order | Clarification. The vendor amount was not repeated. |
| One combined purchase-order and invoice expenditure | Unsupported. |
| Add USD and QAR | Unsupported. |
| Settlement-rate conversion | Unsupported. No query ran. |
| Stale invoice-project relationship | Clarification asking for revalidation. The row was restored afterward. |
| Headcount follow-up "Break that down by department." | Passed in `test_r39_live_acceptance.py`. The answer stayed on the employee directory. |

Department-to-budget edges stayed unapproved because they are many-to-many and fan-out unsafe.

## 9. Independent numerical comparison

`ground_truth_r314.py` totals, quantized as `Decimal` from the CSV files:

| Check | Independent total | Live answer |
| --- | --- | --- |
| Purchase orders by vendor, top three USD | V015 160404.04, V013 140762.09, V010 138305.73 | Same three amounts. 35 vendor groups. Currency set is USD only. |
| Invoices by vendor, top three USD | V015 160404.04, V013 140762.09, V010 138305.73 | Same three amounts, from the invoice file, not added to the purchase-order file. |
| Purchase orders by project, blank key, USD | 1363516.27 | 1363516.27, kept as its own group. |
| Employee headcount | 170. Engineering 25, Product 25, Sales 24, Marketing 24, People & Culture 24, Finance & Legal 24, Operations 24 | Same counts. |
| Project counts | 22. Engineering 5, Operations 4, Finance & Legal 3, Product 3, Sales 3, Marketing 2, People & Culture 2 | Same counts. |

The live checker compares executed rows with these totals. `r314_live.json` records no amount mismatches. Purchase-order and invoice figures happen to share the same top three vendors in this extract. They were still calculated from different files and different fact tables.

## 10. Remaining limitations

- `invoices.project_id` → `project_register.project_id` stays pending. Invoice totals by project abstain until someone approves it. Coverage was not treated as approval.
- A stored edge is not walked backwards, including the one-to-one purchase-order to invoice edge.
- Many-to-many relationships, including department names shared with the quarterly budget file, cannot be executed or approved.
- Side-by-side totals are two read-only queries aligned in Python. That answer does not carry one relationship memory, so a later "top three" is not a replay of both facts.
- A follow-up that names a different metric while a relationship is in memory is clarified. It is not switched and it is not silently rewritten.
- Replaying a period requires exactly one date column on the fact table. Otherwise the query does not run.
- Northstar purchase orders and invoices in this extract are USD, so the mixed-currency case is a refusal rather than a grouped multi-currency sum. Plans still group by source currency when more than one code is present.
- Reference and official-buy FX behaviour is unchanged. Cross-dataset code does not convert, does not choose a provider, and refuses settlement and accounting wording before execution.
- The relationship canvas was not clicked in a browser. Node's test runner cannot execute the frontend relationship tests. Typecheck and ESLint did pass.
- Composite and derived relationships are still not discovered.
- No new FX provider and no accounting or settlement conversion were added.

## 11. Verdict

**PASS WITH LIMITATIONS**

The full backend suite was run after the final code change: 776 passed, 0 failed, 0 skipped. The headcount follow-up stays on the configured employee-count answer. Cross-dataset follow-ups keep the previous metric, path, filters, currency grouping, and period, and they refuse a carried relationship that is no longer approved, many-to-many, or reversed. Northstar amounts match the independent CSV totals. The invoice-to-project relationship remains pending. Financial and workspace-isolation safeguards were not relaxed.
