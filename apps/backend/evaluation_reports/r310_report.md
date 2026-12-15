# Relay R3.10 — Financial Currency Intelligence & FX Conversion

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-14  
Workspace: Northstar Systems Group  
Independent FX fixture: `apps/backend/src/relay/structured/evaluation/fixtures/frankfurter_eur_2024_2026.json` (Frankfurter EUR series, frozen)

---

## A. Architecture changes and provider abstraction

Conversion is a backend service. The existing structured query compiler and executor still return **source amounts and source currencies**. After execution, `relay.structured.query.fx_answer.convert_executed_rows` multiplies those amounts by validated reference rates using `Decimal`. The LLM never selects a rate and never performs monetary arithmetic.

```
question
  → intelligence / planner (intent, filters, grain, reporting currency)
  → existing compiler + executor (source amounts, currency, applicable date)
  → FX conversion engine (Decimal × stored/frozen rate)
  → answer synthesis with provenance
```

**Where conversion happens:** after execution, never during CSV ingestion, never inside SQL compilation, never in the model.

**Provider interface** (`relay.fx.provider.FxProvider`):

- `get_supported_currencies()`
- `get_rate(base, quote, rate_date)`
- `get_latest_rate(base, quote)`
- `get_latest_rates(base)` (ingest)

`FrankfurterProvider` is the only implementation. Base URL `https://api.frankfurter.dev`. No API key. HTTP timeout 10s, bounded retries on 408/429/5xx. Invalid JSON, non-positive rates, missing pairs, and HTTP errors raise `FxError`. There is no silent fallback to another provider or pair.

Rates are stored and described as **`rate_type=reference`**. Answers state they are not settlement or accounting rates.

EUR-pivot cross rates (for example GBP→USD) use the **same observation date** from the EUR table. Identity conversion (`USD→USD`) uses rate 1 and does not call the provider.

---

## B. FX storage schema and migration

Alembic revision **`0012_fx_reporting`** (revises `0011_workspace_governance`).

| Table | Role |
| --- | --- |
| `exchange_rates` | Current observation per `(base_currency, quote_currency, rate_date, provider)` |
| `exchange_rate_revisions` | Previous value when the **same** provider later corrects a rate |
| `workspace_reporting_currencies` | Optional workspace default reporting currency |

Constraints:

- Unique `(base_currency, quote_currency, rate_date, provider)`
- `rate > 0` (`NUMERIC(24, 12)`)
- ISO 4217 shape `^[A-Z]{3}$`
- Non-empty provider and rate type
- A different provider cannot overwrite another provider’s row for the same pair/date

Source Northstar tables are unchanged. Dataset currency metadata from R3.9 is unchanged.

---

## C. Daily ingestion and operational scheduling

There is no in-process scheduler (none existed). Operational entry point:

```
python -m relay.fx
```

from `apps/backend` (module `relay.fx.__main__`). Schedule this daily after ECB reference publication (typically 16:00 CET on business days).

Behaviour:

1. Fetch latest Frankfurter observation for EUR plus quotes.
2. Normalize codes, validate positive Decimals.
3. Persist; duplicates are unchanged.
4. Same-provider corrections copy the old row into `exchange_rate_revisions`.
5. Partial quote failures are counted and logged without secrets.

Query-time path prefers **stored** observations. `DatabaseRateBook` may refresh a **missing requested date once**. The assistant does not call Frankfurter on every question when the observation is already stored. Live numerical grading uses a **frozen fixture book**, not live HTTP.

---

## D. Historical and current conversion semantics

Formula: `converted_amount = original_amount * exchange_rate` (`Decimal`).

**Displayed** monetary amounts are rounded **half-up** to the ISO 4217 minor unit (two decimals for USD/EUR/GBP/QAR/SGD/CAD). Intermediate products are kept exact until the reporting group total is quantized, matching independent ground truth.

### Historical

Used for expenditure/opex in a named period.

- Date basis: `transaction_date` for the expense ledger; `fiscal_year` / `fiscal_quarter` (quarter-end calendar date) for operating expenses.
- Rate: Frankfurter observation on that date, else the previous observation within **7 days**.
- Never a future observation.
- Never today’s rate for a historical total.
- If nothing exists in the window, that source currency is **excluded** and disclosed.

SQL groups by source currency and applicable day (or fiscal quarter) so mixed currencies are never summed before conversion. Converted amounts are then aggregated to the user grain.

### Current (indicative)

Used for questions such as “What is GBP 100,000 in USD today?”.

- Latest stored/provider observation.
- Labelled indicative current reference-rate equivalent.
- Not historical expenditure.

Mixing a historical period with “today” / “current equivalent” asks for clarification. Historical and current modes are never combined in one total.

---

## E. Reporting currency selection and workspace defaults

- Explicit “in USD” / “convert to QAR” is a **reporting** target, not a source filter.
- Source filters remain phrases such as “only QAR” or “QAR 100,000”.
- Requested codes are validated as ISO 4217.
- USD is not assumed from company documentation.
- Optional workspace default: `PUT /api/v1/datasets/reporting-currency` (Data Explorer control). It does not overwrite dataset currency metadata. An explicit user currency wins. Answers disclose when the default was used.
- Without a target and without a default, mixed-currency totals still require clarification (R3.8/R3.9 behaviour).

---

## F. Headcount governance parity across assistant paths

R3.9 limitation: the LLM planner catalog did not receive the workspace headcount default.

R3.10:

- `resolve_headcount_source` is applied on the intelligence path.
- `WorkspaceCatalog.render_for_llm()` includes `workspace_headcount` so the planner sees configured / unconfigured / unavailable.
- Planner instruction 11 requires using that `dataset_id` for unqualified headcount; an explicit dataset name may override.
- Intelligence still answers `employee_count` before the planner when possible (including when a test injects a planner that would pick the wrong roster).
- Reporting-currency lookup failures no longer wipe headcount resolution (separate try/except). Live Northstar was missing migration `0012`; that exception previously disabled headcount on the assistant path. `alembic upgrade head` was applied; R3.9 live acceptance passes again.
- Invalid or deleted configured rosters still do not silently fall back.

---

## G. Independent numerical evaluation results

Ground truth does **not** import `relay.fx.convert`. It reads Northstar CSVs, the frozen Frankfurter EUR fixture, and Decimal arithmetic with a 7-day lookback. QAR is absent from Frankfurter and is excluded independently.

| Case | Independent GT | Intelligence result | Match |
| --- | --- | --- | --- |
| FX-2025-USD | USD 3,977,351.96 | USD 3,977,351.96 | yes |
| FX-2025-Q1 | USD 840,980.36 | USD 840,980.36 | yes |
| FX-2025-Q2 | USD 1,072,629.95 | USD 1,072,629.95 | yes |
| FX-2025-Q3 | USD 1,172,578.71 | USD 1,172,578.71 | yes |
| FX-2025-Q4 | USD 891,162.95 | USD 891,162.95 | yes |
| Engineering | USD 588,956.95 | USD 588,956.95 | yes |
| Finance & Legal | USD 468,435.12 | USD 468,435.12 | yes |
| Marketing | USD 574,445.07 | USD 574,445.07 | yes |
| Operations | USD 644,583.06 | USD 644,583.06 | yes |
| People & Culture | USD 454,709.96 | USD 454,709.96 | yes |
| Product | USD 585,924.65 | USD 585,924.65 | yes |
| Sales | USD 660,297.16 | USD 660,297.16 | yes |
| 2025 opex → EUR | EUR 22,933,694.83 | EUR 22,933,694.83 | yes |

Excluded QAR original 2025 ledger amount (not converted): **QAR 4,022,379.09**.

R3.10 live numerical suite: **7/7 cases passed** (`evaluation_reports/r310_report.json`).

R3.8 numerical execution (re-run): **45/45 turns passed**, plan failures 0 (`r38_report.json`).

---

## H. Live Northstar acceptance

| Question | Expected | Actual | Status |
| --- | --- | --- | --- |
| Show 2025 transaction expenditure in USD. | USD 3,977,351.96; disclose QAR exclusion, Frankfurter, historical, reference | Same total; QAR excluded; methodology present | match |
| Break 2025 expenditure into quarters in USD. | Q1–Q4 figures above | Same | match |
| Show 2025 transaction expenditure by department in USD. | Seven department totals above | Same | match |
| Show 2025 Engineering transaction expenditure in USD. | USD 588,956.95 (57 Engineering rows) | Same | match |
| Show 2025 operating expenses in EUR. | EUR 22,933,694.83 | Same | match |
| What is the Engineering quarterly budget in QAR? | clarification; currency not recorded | “does not record a currency… I won't assume one.” | match |
| What is QAR 100000 in USD today? | unsupported; no substitution | “No current QAR/USD reference rate is stored, and none was substituted.” | match |
| Compare Engineering's budget against actual expenditure in USD. | no variance; unknown budget currency | clarification naming currency; no variance | match |
| How many employees do we have? (directory configured) | 170 from employee_directory | answered from employee directory | match |
| Break that down by department / Only show Engineering | continuity on configured source | Engineering: 25 | match |
| How many employees are in employee_reference? | explicit override | employee reference | match |

Unconverted 2025 ledger (R3.8, no FX): CAD 562,959.67; EUR 132,603.47; GBP 1,592,537.01; QAR 4,022,379.09; SGD 1,353,555.97; USD 281,757.23. Those source amounts remain on the dataset; conversion does not rewrite them.

---

## I. Provider limitations and missing-rate handling

- Frankfurter publishes ECB **reference** rates, not Northstar settlement or accounting rates.
- **QAR is not a Frankfurter currency.** QAR rows are excluded from converted totals. The original QAR amount and the missing-rate message (including the transaction date and 7-day lookback) appear in the answer. No substitute pair is used.
- Weekends/holidays: provider `observation_date` may precede `requested_date`; lookback is capped at 7 days; later dates are never used.
- Unavailable pairs raise `missing_rate` rather than inventing a quote.
- Same-currency reporting does not call the provider.

---

## J. Backend, frontend, TypeScript and ESLint test results

Recorded on this machine after implementation:

| Suite | Result |
| --- | --- |
| R3.10 FX unit (`test_r310_fx.py`) | pass |
| R3.10 intelligence unit | pass |
| R3.10 / R3.9 governance API | pass |
| Schema / metadata (`0012` included) | pass |
| R3.8 numerical evaluation + follow-up continuity | pass |
| Live R3.8 / R3.9 / R3.10 Northstar | pass |
| Frontend `tsc --noEmit` | pass (exit 0) |
| Frontend `npm run lint` (ESLint) | pass (exit 0) |
| `tests/unit`, `tests/api`, `tests/schema`, `tests/assist` | **716 passed**, 211 warnings, 0 failed (567.59s) |

Public `StructuredQueryPlan.limit` remains `le=200` so LLM plans keep the existing contract. Intelligence FX plans raise the executor cap to 10,000 after construction so daily currency groups are not truncated.

---

## K. Remaining limitations

1. **QAR (and any other unpublished ISO code)** cannot be converted through Frankfurter. Totals that include QAR in the source ledger are **incomplete in the reporting currency** until a provider that publishes that pair is added. Exclusions are visible, not silent.
2. **Department budgets have no source currency.** FX cannot create one. Variance versus actuals in a reporting currency is refused.
3. Ingestion is a **documented cron/command**, not an in-app scheduler.
4. Workspace default reporting currency is optional and must be set by an administrator.
5. Historical conversion uses **reference** rates on transaction/quarter-end dates, not each organisation’s accounting book rate.
6. Conversion group cardinality is bounded (10,000). A pathological number of date×currency groups would refuse rather than emit a partial total.
7. Current-rate spot answers for unpublished pairs (QAR) stay unsupported; published pairs require a stored or one-shot refreshed observation.

R3.8 mixed-currency-without-target behaviour, unknown budget currency, and temporal date-column rules are unchanged.

---

## L. Final verdict

**PASS WITH LIMITATIONS**

Definition of done:

1. Frankfurter behind `FxProvider` — yes  
2. Historical rates in PostgreSQL — yes (`0012_fx_reporting`)  
3. Daily ingest executable and documented — yes (`python -m relay.fx`)  
4. Historical vs current modes distinct — yes  
5. Historical expenditure uses applicable dates — yes  
6. Source amounts/currencies unchanged — yes  
7. Explicit reporting currency — yes  
8. Workspace default explicit and overridable — yes  
9. Decimal conversion — yes  
10. Answers disclose FX provenance — yes  
11. Unknown budget currency remains unknown — yes  
12. Missing rates cannot silently complete totals — yes (QAR excluded)  
13. Headcount governance on intelligence and planner catalog — yes  
14. R3.8 numerical and R3.9 governance intact on live Northstar — yes  
15. Live Northstar vs independent ground truth — yes  

The limitations are provider coverage (QAR), missing budget currency provenance, and operational scheduling — not numerical disagreement on convertible Northstar rows.
