# Relay R3.13 — Cross-Dataset Business Intelligence & Governed Relationships

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-14  
Workspace: Northstar Systems Group  
Database: local PostgreSQL on port 5434, Alembic head `0015_governed_relationships`

No relationship was approved. `safe_for_execution` is false for all 68 discovered rows. Joins stay unavailable until a person approves a candidate.

Independent checks in `ground_truth_r313.py` read the original CSV files with `csv` and `Decimal`. That module does not import discovery, the planner, the compiler, the executor, or FX conversion.

---

## 1. Architecture audit

The structured query engine already compiled joins. It did not have a governed catalog.

What was reused:

| Piece | Role in R3.13 |
| --- | --- |
| `WorkspaceCatalog`, `StructuredQueryPlan`, `validate_plan`, `compile_plan`, `execute_validated_plan` | Still the only SQL path. Plans use catalog UUIDs. SQLAlchemy Core binds values. Execution stays read-only with a statement timeout. |
| `discover_safe_relationships` | Still used by in-memory unit tests. Live catalogs no longer treat it as authorization. |
| Column semantic roles and dataset domains | Candidate signals only. They do not approve a join. |
| R3.10–R3.12 FX and valuation | Unchanged. Cross-dataset code does not convert money itself. Mixed currencies still fail in the existing executor. |
| Assistant router, orchestrator, client-carried `StructuredMemory` | Extended. No new user-facing mode, no LangGraph, no stored conversations. |
| Data Explorer and `@xyflow/react` | The graph library was already a dependency of the frozen Imports canvas. The new board is a separate Data Explorer component. |

What was added:

- `governed_relationships` and migration `0015_governed_relationships`.
- Database-side profiling, confidence, approval, rejection, staleness, and an in-memory path finder.
- Grain checks that refuse to sum a parent amount once per child row.
- A small set of cross-dataset question handlers that abstain when no approved path exists.
- Data Explorer review UI.

The legacy Imports mapper was not changed.

## 2. Relationship model and migration

`GovernedRelationship` stores workspace, both dataset/version/table/column ids, relationship type, cardinality, discovery method, confidence, validation status, approval status, fan-out risk, evidence, provenance, and timestamps.

Relationship types allowed by the schema: `primary_to_foreign`, `business_key`, `composite_key`, `derived`.

Cardinality: `one_to_one`, `one_to_many`, `many_to_one`, `many_to_many`.

Validation status: `high_confidence_candidate`, `needs_review`, `rejected`, `approved`, `stale`.

`safe_for_execution` can be true only when approval and validation are both `approved`, cardinality is `one_to_one` or `many_to_one`, and fan-out risk is not `unsafe`.

Migration `0015` is additive. Downgrade drops only `governed_relationships`. Existing datasets, records, embeddings, and FX rows are untouched. The migration inserts no relationships and approves none.

A new dataset version marks relationships that cite the previous version `stale` and clears `safe_for_execution`. The old approval is not copied onto the new version.

## 3. Discovery methodology

Discovery pairs columns only when they share one key family: employee, vendor, project, department id, department name, invoice, purchase order, or cost center. Similar names outside those families are ignored. `vendor_name` is not a key. Decimal and boolean columns are not keys.

For each pair, PostgreSQL counts non-null values, distinct values, and the intersection. JSON array indexes use the same integer extraction as the query compiler. Tables larger than `relationship_discovery_row_cap` (50,000 rows) are skipped. Northstar tables are under that cap. The largest profiled table is `expense_transactions` at 1,200 rows.

The many side is stored as the source and the unique side as the target, so a later join does not fan out by construction. Many-to-many pairs are stored and rejected.

Confidence is a fixed decimal formula: key family, type compatibility, cardinality, and referential coverage. An LLM does not score or approve anything. `relationship_auto_approve` defaults to false. High confidence stays `pending`.

Composite keys are not inferred. Derived relationships are not inferred. Neither type is required by the current Northstar files.

## 4. Confidence and validation evidence

Each row keeps distinct counts, overlap, referential coverage, null rates, type compatibility, uniqueness, warnings, and the explanation.

High confidence requires confidence at least 0.75, coverage at least 80 percent, a `one_to_one` or `many_to_one` shape, compatible types, and the two datasets not both looking like the same entity domain.

Approval still refuses unsafe fan-out, incompatible types, zero overlap, and coverage below `relationship_min_approval_coverage` (0.50). A rejected profiling result cannot be approved. A stale version cannot be approved.

## 5. Northstar discovery results

Discovery on Northstar Systems Group wrote 68 candidates. All are `approval_status=pending`. None are executable.

| Outcome | Cardinality | Count |
| --- | --- | --- |
| `high_confidence_candidate` | many-to-one | 17 |
| `high_confidence_candidate` | one-to-one | 11 |
| `needs_review` | one-to-one | 1 |
| `rejected` | many-to-many | 37 |
| `rejected` | one-to-one | 2 |

High-confidence many-to-one examples, all coverage 100 percent of non-null keys, still pending:

- `purchase_orders.vendor_id`, `invoices.vendor_id`, and `expense_transactions.vendor_id` to `vendor_master.vendor_id` (35, 35, and 33 distinct keys).
- `purchase_orders.project_id`, `invoices.project_id`, and `expense_transactions.project_id` to `project_register.project_id`. Non-null coverage is 100 percent. About 43–44 percent of source rows have a blank project id. Those blanks are disclosed and are not joined.
- Department name and cost center from expenses, invoices, purchase orders, employees, and budgets to `department_master`.

High-confidence one-to-one examples, still pending:

- `purchase_orders.po_number` to `invoices.po_number`, 120 keys, coverage 100 percent.
- `purchase_orders.invoice_reference` to `invoices.invoice_reference`, 120 keys, coverage 100 percent.
- `employee_directory.employee_id` to `employee_reference.employee_ref`, and the same employee id across performance reviews and training records.

Needs review:

- `purchase_orders.requesting_employee_ref` to `training_development_records.employee_id`, coverage 57.5 percent (69 of the purchase-order employee refs).

## 6. Approved, rejected, and review-required relationships

**Approved:** none. That is intentional. Sharing a key is not authorization to join.

**Review required:** the training-record employee overlap above.

**Rejected, and why:**

- 37 many-to-many pairs. Expenses, invoices, and purchase orders all repeat `vendor_id`, `project_id`, `department`, and `cost_center`. Joining those fact tables to each other would multiply rows. The safe direction is fact to `vendor_master`, `project_register`, or `department_master`.
- `purchase_orders.invoice_reference` and `invoices.invoice_reference` against `expense_transactions.invoice_reference`: overlap 0. Expense references such as `EXPINV-2024-00001` are not invoice numbers such as `NSG-INV-2026-0001`. Identical column names do not mean the same business key.

Fact-to-fact vendor, project, and department pairs were not repaired and the source files were not edited.

## 7. Relationship graph

PostgreSQL is the source of truth. `load_workspace_catalog` loads only current, approved, non-stale, executable rows into `WorkspaceCatalog.relationships`. The path finder walks that set in memory.

Paths prefer the shortest route, stop at `relationship_max_edges` (default 3, hard cap 3, matching `MAX_JOINS`), and return `ambiguous` when two shortest paths exist. Many-to-many edges are not traversable. Missing paths produce an explanation and do not invent an intermediate table.

If both purchase-order keys (`po_number` and `invoice_reference`) were approved, invoice-to-purchase-order questions would be ambiguous until a person picks one key.

## 8. Query planner and compiler

Cross-dataset plans are ordinary `StructuredQueryPlan` values. The compiler and executor are the existing ones. The model cannot supply table names or SQL fragments.

Limits, from the existing plan caps and Northstar sizes:

- 4 datasets, 3 joins, 20 selected fields, 25 filters.
- Statement timeout remains the executor timeout (bounded at 30 seconds).
- Result limit remains at most 200 rows, or the FX scan limit when a single-dataset conversion already uses it.
- Estimated join output above 100,000 rows is refused before execution.

A cross-dataset plan that fails validation does not fall through to an unrelated single-dataset query.

## 9. Join cardinality and fan-out protection

A unique right-hand key stops the left table from duplicating. It does not make a parent amount safe to sum.

`validate_plan` now rejects:

- `financial_grain_fanout` — `SUM` or `AVG` of a monetary column on the “one” side of a many-to-one join. Invoice totals are not summed once per payment row. `DISTINCT` is not applied to money.
- `entity_count_fanout` — a non-distinct `COUNT` of the parent after the child is joined. Employee counts are not multiplied by expense rows. `COUNT(DISTINCT …)` of the parent key remains allowed.
- `unsafe_many_to_many` — a many-to-many edge in a plan.

The existing runtime check still refuses a right-hand key that is duplicated after trimming. The R3.2 vendor join test still expects Helix 1,500 and Acme 750, and it still expects the trimmed duplicate key to raise `unsafe_join_fanout`. The test now approves the profiled relationship before execution. The numeric expectation is unchanged.

Summing the child grain (invoice amounts by vendor, expense amounts by project) remains allowed when the dimension key is unique.

## 10. Financial integrity

There is no second conversion engine. Single-dataset FX, completeness, provider choice, and valuation purpose still go through R3.10–R3.12.

Cross-dataset monetary plans use the existing currency audit. Multiple currencies in one sum are refused with `mixed_currencies` instead of being added together. Accounting and settlement refusals are unchanged because those plans still pass through the same FX policy.

Department expenditure per employee, when an approved department relationship exists, sums expenses on the expense grain and counts employees on the employee grain, then divides those department totals with `Decimal`. The rows are not joined first.

Project-register `actual_expenditure` is not added to expense-transaction amounts. A linked-expense question says so in the plan intent.

## 11. Assistant routing and follow-ups

The router still returns the same route enum. Its catalog now includes `approved_relationships` (names, keys, cardinality only). Row values are not sent.

The structured service tries cross-dataset interpretation before the single-dataset planner. Handled cases:

- Invoices with payments, without payments, or with multiple payments.
- Purchase orders with or without invoices, and multiple invoices per purchase order.
- Expense activity by employee.
- Department expenditure per employee.
- Expense transactions linked to projects.

Other questions, including ordinary vendor expenditure and FX, stay on the existing single-dataset path.

`StructuredMemory` can carry relationship ids, source table, grain, join summary, and a result limit. “Top three” sets that limit and does not change metric, currency, or valuation purpose. “Break that down by department” adds the grouping only when the column exists on the same grain. A follow-up whose relationship is no longer approved asks for revalidation instead of switching datasets.

## 12. Data Explorer visualization

`/data` shows a relationship board above the dataset library. It uses the existing React Flow dependency, Raleway, and the current light/dark tokens.

The canvas shows dataset/table nodes and edges colored by validation state. With 68 Northstar edges the canvas is dense. A side list, capped at 40 rows for the current filter, selects a relationship and shows coverage, overlap, null rate, fan-out, warnings, and Approve / Reject. Approve is disabled for stale and unsafe rows. Discovery and revalidation call the backend. Nothing is approved by opening the page.

Checked in the browser on the running Northstar workspace: the board rendered, filters and zoom controls were present, and opening `purchase_orders.vendor_id → vendor_master.vendor_id` showed many-to-one, confidence 0.9000, coverage 100 percent, and the sentence that discovery does not approve the relationship. Approve was not clicked.

## 13. API

Workspace id comes from the existing server-side context, not the browser body.

| Method | Path | Behavior |
| --- | --- | --- |
| GET | `/api/v1/relationships` | List candidates and decisions for this workspace. |
| POST | `/api/v1/relationships/discover` | Profile and upsert. Does not approve. |
| POST | `/api/v1/relationships/revalidate` | Profile again. A previous approval survives only when the new evidence is still safe. |
| GET | `/api/v1/relationships/graph` | Current tables and approved edges only. |
| GET | `/api/v1/relationships/{id}` | One row, including evidence. |
| POST | `/api/v1/relationships/{id}/approve` | Human approval after the safety checks. |
| POST | `/api/v1/relationships/{id}/reject` | Marks the row rejected and not executable. |

The Next.js proxy allows these paths and still injects `X-Workspace-Id`. Responses do not include SQL.

## 14. Independent benchmark methodology

`ground_truth_r313.py` reads:

- `apps/data/Business_Operations_Intelligence_RAG_Knowledge_Base/08_Datasets`
- `apps/data/People_Culture_Workplace_RAG_Knowledge_Base/People_Culture_Workplace/11_Datasets`

It sums money with `Decimal` and counts keys with the `csv` module. It does not call production discovery or query code.

`r313_execute.py` prints live discovery. It does not approve rows.

## 15. Numerical and semantic evaluation

From the original files, not from Relay:

| Check | Result |
| --- | --- |
| Payment ledger | Absent. Invoices have `payment_status`, `amount_paid`, and `balance_due`. There is no one-row-per-payment table. |
| Purchase orders with more than one invoice | 0 |
| Purchase orders with no invoice `po_number` | 0 |
| Employee departments in the directory | 7 |

Those facts match discovery: purchase-order to invoice on `po_number` is one-to-one with 120 overlapping keys, not a fan-out. Expense `invoice_reference` does not overlap invoice numbers.

Live questions against Northstar, with every relationship still pending:

| Question | Status | Why |
| --- | --- | --- |
| Which invoices have corresponding payments? | unsupported | No payment grain. Invoice totals were not joined to a ledger that does not exist. |
| Which purchase orders have no matching invoices? | clarification | A one-to-one candidate exists and is not approved. The join was not invented. |
| Show expense activity by employee. | unsupported | Expenses have no employee key, and no approved relationship links them to the directory. |
| What is department expenditure per employee? | clarification | The department candidate is not approved. The two metrics were not divided. |

Single-dataset vendor expenditure, FX conversion, and valuation refusal were not reimplemented and were not weakened. R3.10, R3.11, and R3.12 live acceptance tests passed after this change.

## 16. Regression test results

| Suite | Result |
| --- | --- |
| `tests/unit`, schema contract, R3.13 API tests, structured query execution, structured datasets | 563 passed |
| R3.10, R3.11, and R3.12 live acceptance, plus Alembic upgrade/downgrade on a disposable database | 7 passed |
| Frontend `tsc --noEmit` | pass |
| Frontend ESLint on the relationship board, loader, and Data Explorer page | pass |

R3.13 unit tests cover confidence, many-to-many rejection, zero overlap, ambiguous paths, parent-amount fan-out, and employee-count fan-out. API tests cover discovery without approval, workspace isolation, rejection that survives rediscovery, and staleness after a new dataset version.

The full historical backend suite was not re-run as one command in this session. The suites above include the structured query engine, FX live checks, governance-related unit tests, and the migration round trip.

## 17. Live Northstar acceptance

Discovery was committed to the Northstar workspace as pending candidates only. Source CSV rows were not modified. No candidate was approved during acceptance, including the purchase-order vendor key whose evidence was opened in Data Explorer.

Until someone approves a relationship, Relay will not answer a join question with a number.

## 18. Performance and security

Profiling runs in PostgreSQL per candidate pair. It does not load full tables into Python. Northstar’s 68 pairs finished in a few seconds. The scan is bounded by the row cap. There is no Redis, Celery, or Kafka.

Workspace id is taken from the server context. Discovery, approval, and catalog loading filter on that workspace. Another workspace’s discovery returns no rows. SQL identifiers come from catalog ordinals, not from model text. Execution remains a read-only transaction with a statement timeout.

## 19. Remaining limitations

- Nothing on Northstar is executable until a person approves it. High confidence is not approval.
- There is no payment table. Outstanding balance is only defined if the question is about the invoice `balance_due` column. Multiple payments per invoice cannot be counted.
- In this extract, every purchase order has exactly one invoice. The fan-out the prompt describes for purchase orders does not occur here. The guard still blocks that shape when the data has it.
- Expense invoice references are a different id space from invoices. They were rejected.
- Department names match `department_master` with full coverage. That is a candidate, not proof that the text means the same department in every file.
- Employee id overlap between purchase orders and performance reviews is a shared person key. It was not approved, because a review is not a purchase-order grain.
- Approving both `po_number` and `invoice_reference` would make the invoice path ambiguous.
- Composite and derived relationships are representable and are not discovered.
- Cross-dataset sums of mixed currencies are refused by the existing currency audit. They are not converted by a new FX path. Single-dataset conversion is unchanged.
- Anti-joins (purchase orders without invoices) are key-set differences capped at the existing 200-row plan limit. A larger key set abstains instead of returning a partial match.
- The relationship canvas is crowded at 68 edges. The side list is the practical way to review them.
- Follow-up “top three” applies to grouped single-dataset answers and to stored cross-dataset memory. It does not rewrite an unrelated metric.

## 20. Verdict

**PASS WITH LIMITATIONS**

Relay now has a workspace-scoped relationship catalog, explainable discovery, human approval, stale-version invalidation, path finding, and fan-out checks on the existing read-only query engine. Unapproved and many-to-many relationships cannot be executed. Northstar’s real keys were profiled and left pending. The questions that cannot be answered safely — payments, unapproved purchase-order matches, expenses by employee — abstain or ask for approval instead of returning a joined total.
