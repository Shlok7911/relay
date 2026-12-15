# Relay R3.14 — Cross-Dataset Query Execution & Financial Integrity

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-14  
Workspace: Northstar Systems Group  
Database: local PostgreSQL on port 5434. No new Alembic revision. Approval audit is stored in the existing `governed_relationships.provenance` JSON.

Independent checks in `ground_truth_r314.py` read the original CSV files with `csv` and `Decimal`. That module does not import the planner, the relationship resolver, the SQL compiler, the executor, or FX conversion.

---

## 1. Architecture audit

The R3.13 catalog was already the source of truth. The R3.2 compiler and executor were already the only SQL path. What was missing was a planner that turns ordinary business questions into plans that use only approved relationships, and a way to put two fact totals next to each other without joining the fact rows.

What was reused:

| Piece | Role in R3.14 |
| --- | --- |
| `GovernedRelationship`, discovery, approval, rejection, staleness | Unchanged as the catalog. Approval and rejection now append an actor and timestamp to `provenance.decisions`. |
| `approved_catalog_relationships` | Still the only relationships loaded into `WorkspaceCatalog`. Pending, rejected, and stale rows stay out. |
| `find_paths` | Still the path finder. Maximum three edges. Ambiguous shortest paths are not chosen. |
| `validate_plan`, `compile_plan`, `execute_validated_plan` | Still the only SQL path. Read-only transaction, statement timeout, parameterized SQLAlchemy Core. |
| `validate_plan` grain guards | Still reject summing a parent amount after a child join, and counting the parent after that join. `DISTINCT` is still not applied to money. |
| R3.9–R3.12 headcount, FX, valuation | Not reimplemented. Cross-dataset sums group by the source currency column and do not convert. Accounting and settlement wording is refused before execution. |
| Unified assistant | Same orchestrator. No LangGraph. Cross-dataset questions get a deterministic route label so the capability router is not required. |
| Data Explorer relationship board | Extended in place. Same React Flow canvas and tokens. |

What was added:

- `relay/structured/relationships/business.py` plans purchase-order, invoice, headcount, and project-count questions, and side-by-side fact totals.
- Follow-up replay keeps the approved relationship and the measure named in the previous grain.
- Execution metadata can carry relationship ids, the join path, and the aggregation grain.
- The assistant evidence bundle carries `query_scope`. Grounded cross-dataset answers are the text the assistant returns.

A relationship that is only discoverable is still not executable.

## 2. Implementation changes

- Purchase-order totals, invoice totals, employee headcount, and project counts can be grouped through a forward approved path of at most three edges.
- Each fact amount is aggregated on its own table. Two fact tables are pre-aggregated separately and aligned by vendor id and currency. They are not joined and their amounts are not added.
- If the only path would walk an edge backwards, that path is not used. A direct pending or stale relationship is explained instead.
- If purchase orders have a vendor name and no approved vendor relationship, the total stays on the purchase-order grain and the answer says the vendor master was not joined.
- Approval and rejection record `actor` and `at` on the relationship. The API returns `block_reason`, `decision_actor`, and `decision_at`.
- The Data Explorer detail pane says whether a relationship is executable and why a blocked one cannot be used.
- `parse_follow_up` no longer evaluates `int("three")` while looking up the word "three".

No second SQL engine, no graph database, no automatic approval, no LangGraph, and no change to Northstar source files.

## 3. Relationship approval decisions

Approvals were applied by `approve_evidenced` in `r314_execute.py` with actor `r314_acceptance`, and only after the existing approval checks (cardinality, fan-out, type compatibility, overlap, coverage). High confidence was not treated as approval. The live run found them already approved and left them in place.

| Relationship | Id | Evidence | Decision |
| --- | --- | --- | --- |
| `purchase_orders.vendor_id` → `vendor_master.vendor_id` | `0502a397-906d-4ae6-bf0a-e3e2a3aa16e9` | many-to-one, coverage 1.0, overlap 35, null rate 0, fan-out controlled | Approved. Safe for purchase-order totals by vendor. |
| `invoices.vendor_id` → `vendor_master.vendor_id` | `e9df811f-6371-48b4-a836-1f7c159d7f58` | many-to-one, coverage 1.0, overlap 35, null rate 0 | Approved. Safe for invoice totals by vendor. |
| `purchase_orders.project_id` → `project_register.project_id` | `c77b37ed-7c50-4ebc-97be-b79cccd951c8` | many-to-one, coverage 1.0 of non-null keys, overlap 21, source null rate 0.4417 | Approved. Blank project ids stay a separate group and are disclosed. |
| `employee_directory.department` → `department_master.department` | `218b8cea-7397-4bd9-ba92-7854787ec4f5` | many-to-one, coverage 1.0, overlap 7, null rate 0 | Approved. Headcount is a count of directory rows. |
| `project_register.department` → `department_master.department` | `62dc810c-9fbd-42be-949e-1faaf420c868` | many-to-one, coverage 1.0, overlap 7 | Approved. Project counts use the register grain. |
| `employee_reference.department` → `department_master.department` | `635f4bbb-0b13-40c9-a56e-6dc305a393e0` | many-to-one, coverage 1.0, overlap 7 | Approved. Not used as the headcount source. |
| `purchase_orders.po_number` → `invoices.po_number` | `20b3aeb0-6177-4fbd-aa22-99836776174f` | one-to-one, coverage 1.0, overlap 120, fan-out none | Approved. Not used to sum both fact amounts. A reverse walk of this edge is refused. |
| `invoices.project_id` → `project_register.project_id` | `0ed73524-08e5-402b-b57a-70f284a87205` | many-to-one, coverage 1.0, overlap 21, null rate 0.4417 | Left pending on purpose. The evidence would pass the approval checks. It stays pending so an unapproved path cannot be executed. |
| `project_register.department` → `department_budgets_quarterly.department` | `624341cf-ff38-4cb0-a37f-489507c1ed68` | many-to-many, fan-out unsafe | Not approved. |
| `employee_directory.department` → `department_budgets_quarterly.department` | `80a7102a-ad32-4fe4-9359-061e18d92537` | many-to-many, fan-out unsafe | Not approved. |
| `employee_reference.department` → `department_budgets_quarterly.department` | `c7297c04-56a3-4114-853e-1888ee7b4550` | many-to-many, fan-out unsafe | Not approved. |

`invoice_reference` was not approved, so the purchase-order match does not have two competing keys. Fact-to-fact vendor, project, and department pairs stay rejected.

## 4. Northstar relationships used

Live answers used:

- Purchase-order totals by vendor: `0502a397-906d-4ae6-bf0a-e3e2a3aa16e9`
- Invoice totals by vendor: `e9df811f-6371-48b4-a836-1f7c159d7f58`
- Purchase-order totals by project: `c77b37ed-7c50-4ebc-97be-b79cccd951c8`
- Employee headcount by department: `218b8cea-7397-4bd9-ba92-7854787ec4f5`
- Project counts by department: `62dc810c-9fbd-42be-949e-1faaf420c868`

Side-by-side vendor totals were aggregated on each fact table and named with the approved vendor relationship. The purchase-order and invoice tables were not joined.

## 5. Query planning and execution

The planner is deterministic. The model does not choose joins or repair totals.

A plan is a normal `StructuredQueryPlan`. The source is the fact table. Joins are the approved edges in the forward direction. Financial sums include the source currency column in the group. Counts count the fact table, not the dimension table.

The compiler and executor are the R3.2 read-only path. The two fact totals in a side-by-side answer are two sequential read-only executions on separate connections, then a Python alignment by vendor id and currency. That alignment does not add the two amounts.

## 6. Fan-out protection

- Summing `annual_contract_value` once per purchase order is refused. The amount stays on the vendor grain.
- Adding purchase-order totals and invoice totals into one expenditure is refused.
- A many-to-many edge cannot be approved and cannot be planned.
- A path that would walk from the unique side back onto the many side is refused, including a one-to-one edge stored in the other direction.
- The existing `financial_grain_fanout` and `entity_count_fanout` checks still run on every compiled plan.
- `DISTINCT` is not applied to money.

## 7. Financial governance preservation

Cross-dataset code does not call FX conversion, does not choose a provider, and does not change valuation purpose. Source currency is grouped. A request to add USD and QAR into one number is refused. A request for a settlement rate is refused before execution. Workspace headcount configuration is unchanged: a follow-up such as "Break that down by department" stays on the existing headcount answer instead of being recaptured as a new cross-dataset query. Decimal values from execution are compared with `Decimal` quantized to cents against the CSV ground truth.

## 8. Live acceptance results

`grade_r314` called `answer_workspace_question` on the Northstar workspace. The capability router raises if a case reaches it. All 14 cases passed. Details are in `evaluation_reports/r314_live.json`.

| Case | Result |
| --- | --- |
| Purchase-order value by vendor | Answered. 35 vendors, USD, matched the CSV `total_amount` sums. Highest is V015 at 160404.04. |
| Invoice totals by vendor | Answered through the approved vendor relationship. Matched the CSV invoice `total_amount` sums. |
| Purchase-order value by project | Answered. Includes the blank project group of 1363516.27 USD and discloses the 44.17% null rate. |
| Employee headcount by department | Answered. 170 employees. Engineering 25, Product 25, and five departments at 24. |
| Project counts by department | Answered. 22 projects across 7 departments. |
| Invoice totals alongside purchase-order totals | Answered. Both amount columns matched the CSV. The answer says the facts were not joined. |
| Invoice totals by project | Clarification. The direct relationship is pending. The indirect path through purchase orders was not used. |
| Join on `invoice_reference` | Clarification. That key is not approved and was not replaced with `po_number`. |
| Annual contract value per purchase order | Clarification. Vendor-level amount was not repeated. |
| One combined purchase-order and invoice expenditure | Unsupported. |
| Add USD and QAR purchase-order totals | Unsupported. Northstar purchase orders in this extract are USD; the refusal is of the request to combine currencies. |
| Settlement-rate conversion | Unsupported. |
| Stale invoice-project relationship | Clarification asking for revalidation. The row was restored to pending afterward. |
| Follow-up "Show the top three." | Answered. The three amounts are 160404.04, 140762.09, and 138305.73. |

## 9. Independent numerical benchmark

Ground truth is `ground_truth_r314.py`. The live checker compares assistant structured rows with those totals. There were no amount mismatches in the passing run.

Unit tests in `tests/unit/test_r314_cross_dataset.py` cover a missing project path, an approved vendor sum on the purchase-order grain, a same-table vendor total when nothing is approved, ambiguous paths, a reversed edge, two-fact refusal, the contract-value fan-out, an unapproved join key, settlement refusal, and distinct pending versus stale messages. Those tests do not use the database.

Ambiguous paths were not created in the live catalog. Only `po_number` was approved between purchase orders and invoices. The ambiguous case is unit-tested.

## 10. Full regression results

| Suite | Result |
| --- | --- |
| `tests/unit`, `tests/api`, `tests/schema`, excluding the R3.14 live file | 734 passed, 1 failed |
| The one failure | `test_live_northstar_r39_headcount_and_governance` expected "Break that down by department" to stay on the employee directory answer. A follow-up guard was added. That test, the R3.14 unit tests, and the R3.14 live acceptance were re-run: 12 passed. |
| The entire 735-test command after that one-line guard | Not repeated. |
| Frontend `tsc --noEmit` | Pass |
| ESLint on the relationship board, parser, and its test | Pass |
| New Alembic revision | None. Upgrade, downgrade, and re-upgrade were not run against the live database. Downgrading `0015` would drop `governed_relationships` and the approvals above. |

The R3.8 through R3.13 tests are inside the 734 passed run, including structured query execution, FX live acceptance, valuation, relationship discovery, and schema contracts.

## 11. Known limitations

- `invoices.project_id` → `project_register.project_id` has the same shape as the approved purchase-order project relationship and was left pending. Invoice totals by project abstain until someone approves it.
- A path that reverses a stored edge is not executed, even when the edge is one-to-one. Invoice totals are not routed through purchase orders to projects.
- Many-to-many relationships, including department names shared with the quarterly budget file, cannot be executed.
- Side-by-side totals are aligned in Python after two read-only queries. They are not one SQL statement.
- Questions with extra filters such as "paid" or a year stay on the single-dataset planner when that planner already understands them. Purchase-order questions with those filters ask for clarification instead of dropping the filter.
- Northstar purchase orders and invoices in this extract are USD, so a live mixed-currency total was a refusal rather than a grouped multi-currency sum. Grouping by currency is what the plans do when more than one code is present.
- The relationship canvas was not clicked in a browser in this session. The executable and blocked copy is covered by the frontend test, typecheck, and lint.
- Composite and derived relationships are still not discovered.
- No new FX provider and no accounting or settlement conversion were added.

## 12. Verdict

**PASS WITH LIMITATIONS**

Relay answers the Northstar cross-dataset questions that have an approved forward path, checks those amounts against independent CSV totals, and abstains when the path is pending, stale, reversed, many-to-many, or would add two fact amounts or two currencies together. The invoice-to-project relationship was left pending even though its evidence would pass approval. The full backend suite was not repeated after the follow-up guard; the test that failed was re-run and passed.
