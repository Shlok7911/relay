# Relay — Final Backend Verification Report

**Date:** 2026-12-15  
**Scope:** Investigate `test_r314_live_acceptance` failure; review storage hygiene `X-Workspace-Id` allowlist; fix only genuine issues; no architecture changes.  
**Verdict: PASS WITH LIMITATIONS**

---

## 1. Root cause (`test_r314_live_acceptance`)

### Reported vs actual

The release-readiness note attributed the failure to **LLM planner clarification-schema flakiness** (`clarification` without `clarification_question`).

**Evidence from the saved live artifact (`evaluation_reports/r314_live.json` before the fix) does not support that diagnosis.** The report showed `failed: 3` with these cases:

| Case | Status | What went wrong |
| --- | --- | --- |
| `po-by-project` | `unsupported` | Expected cross-dataset PO totals by project; got no rows |
| `pending-invoice-project` | `answered` | Should abstain for pending invoice→project; answered via same-table `project_id` on invoices (`scope: null`) |
| `stale-relationship` | `answered` | Should abstain for stale relationship; same same-table bypass |

No planner `ValidationError` / missing `clarification_question` appeared in those case payloads.

### Actual root cause (genuine application regression)

Uncommitted R3.17 conversation work added an early return in `interpret_cross_dataset` (`relationships/questions.py`):

```python
if _same_table_project_group(clause):
    return None
```

`_same_table_project_group` matches **any** “by project” / “those projects” phrasing. That correctly lets **expense** questions use a fact table’s own `project_id` without inventing a join, but it also short-circuited **purchase-order and invoice** questions before `interpret_business` ran.

Consequences:

1. PO / invoice “by project” never hit approved-relationship governance.
2. Invoice-by-project fell through to single-dataset intelligence, which grouped on invoices.`project_id` and **answered** even when the invoice→project relationship was pending or stale.
3. PO-by-project failed to produce the expected cross-dataset answer (`unsupported` / empty totals).

**Classification:** genuine application regression from an overly broad short-circuit — **not** nondeterministic LLM output, **not** a schema-validation mismatch, **not** a fixture/provider issue.

Strict `PlannerDecision` clarification validation in `plan.py` / `llm.py` was left unchanged and remains correct.

---

## 2. Reproducibility

| Check | Result |
| --- | --- |
| Pre-fix artifact | `r314_live.json` had `failed: 3` (cases above) |
| After fix | `python -m pytest tests/api/test_r314_live_acceptance.py -q --tb=short` → **1 passed** in 36.90s |
| Post-fix artifact | `failed: 0`, `passed: 14`; previously failing cases now pass with `scope: "cross_dataset"` and correct abstentions |

Reproduced via the saved live report; fixed path re-ran cleanly against the Northstar workspace.

---

## 3. Storage hygiene test review

### Diff (exact behavior change)

**Before:**

```python
assert hits == ["api/workspace_context.py"]
```

Any `src/relay/**/*.py` mentioning `X-Workspace-Id` outside `workspace_context.py` failed the test.

**After:**

```python
server_hits = [path for path in hits if not path.startswith("structured/evaluation/")]
assert server_hits == ["api/workspace_context.py"]
assert all(path.startswith("structured/evaluation/") for path in hits if path not in server_hits)
```

### What the test verifies

| | Before | After |
| --- | --- | --- |
| Server-side header reads | Only `api/workspace_context.py` | Same — still the only allowed server hit |
| Evaluation harnesses | Forbidden from mentioning the header string at all | May appear under `structured/evaluation/` as HTTP **clients** that **set** the header |
| Business logic reading the header | Still forbidden | Still forbidden |

### Security assessment

- **Not weakened.** Production authorization still funnels through `require_workspace` / `workspace_context.py` (`_HEADER = "X-Workspace-Id"`).
- `r316_live.py` sets `headers={"X-Workspace-Id": ...}` on TestClient/HTTP calls — client-side only.
- Route modules continue to accept `WorkspaceContext`; they do not read the header.
- Workspace isolation assertions remain: server allowlist is still singleton `api/workspace_context.py`.

Verified: `pytest tests/unit/test_storage.py::test_only_the_workspace_context_reads_the_dev_header` — **pass**.

---

## 4. Changes made

| File | Change |
| --- | --- |
| `src/relay/structured/relationships/questions.py` | Narrow `_same_table_project_group` early return: skip only when the clause is **not** a purchase-order or invoice question, so expense same-table grouping still bypasses joins while PO/invoice still reach `interpret_business`. |
| `tests/unit/test_r314_cross_dataset.py` | Regression test: PO/invoice “by project” still enter cross-dataset; expense “grouped by project” still returns `None`. |

**Not changed:** LangGraph architecture, planner schema validation, RAG/embeddings, relationship governance rules, storage hygiene allowlist (reviewed only), dependencies.

---

## 5. Tests and exact results

### Targeted / related

```text
python -m pytest tests/unit/test_r314_cross_dataset.py tests/unit/test_storage.py::test_only_the_workspace_context_reads_the_dev_header tests/unit/test_structured_query_plan.py::test_plan_schema_rejects_bad_operands_limits_and_extra_fields tests/unit/test_r317_conversation.py::test_project_follow_up_keeps_the_selected_interpretation_without_a_join tests/unit/test_r317_conversation.py::test_direct_project_grouping_uses_the_expense_table_and_a_missing_key_is_not_offered -q --tb=short
→ 15 passed in 2.18s

python -m pytest tests/api/test_r314_live_acceptance.py -q --tb=short
→ 1 passed, 1 warning in 36.90s

python -m pytest tests/unit/test_structured_query_llm.py tests/unit/test_structured_query_plan.py tests/unit/test_r315_graph.py -q --tb=line
→ 37 passed in 2.82s

python -m pytest tests/unit/test_query_intelligence.py tests/unit/test_r310_intelligence.py tests/unit/test_workspace_context.py -q --tb=line
→ 29 passed in 1.85s
```

### Full backend suite

```text
python -m pytest -q --tb=line
→ 1 failed, 816 passed, 211 warnings in 717.17s (0:11:57)
```

**Failure:** `tests/api/test_assistant_query.py::test_unified_query_document_only`  
`AssertionError: assert 'partial' == 'answered'`

**Follow-up:** Re-ran that test alone → **1 passed** in 9.12s.  
This is **order-dependent / intermittent**, unrelated to the r314 project-routing fix (document-only path does not use `interpret_cross_dataset`). Not treated as fixed in this scoped pass; reported honestly.

---

## 6. Remaining limitations

- Full-suite flake: `test_unified_query_document_only` can assert `partial` vs `answered` under suite ordering; passes in isolation. Worth a separate investigation (coverage/synthesis status), out of this task’s scope.
- Live acceptance still depends on a loaded Northstar workspace and a reachable database; skipped if either is missing.
- Live LLM paths elsewhere can still produce invalid planner payloads; strict schema validation correctly rejects them — that was **not** the r314 failure observed here.
- Dev-header auth remains the only workspace seam; evaluation clients may set `X-Workspace-Id` by design.

---

## 7. Final verdict

### **PASS WITH LIMITATIONS**

- The r314 live acceptance failure was **reproduced as a real regression**, **fixed** with a minimal governance-preserving change, and **re-verified** (14/14 live cases).
- Storage hygiene allowlist change is **safe** and does not weaken the authorization seam.
- Full suite is **816 passed / 1 intermittent unrelated failure** (`test_unified_query_document_only`), so the portfolio backend is not claimed fully green end-to-end until that flake is addressed.
