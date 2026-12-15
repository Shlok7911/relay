# Relay R3.11 — FX Coverage, Financial Completeness & Provider Governance

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-14  
Workspace: Northstar Systems Group  
Independent fixtures:

- `apps/backend/src/relay/structured/evaluation/fixtures/frankfurter_eur_2024_2026.json` (unchanged Frankfurter EUR series)
- `apps/backend/src/relay/structured/evaluation/fixtures/qcb_usd_qar_publications.json` (Qatar Central Bank publication calendar, captured 2026-12-14)

Expected totals were calculated from the Northstar CSVs with `Decimal`. They do not call `relay.fx.convert`.

---

## A. Provider research and selection

Frankfurter remains the default. It republishes ECB reference rates and does not publish QAR. That is why R3.10 excluded QAR 4,022,379.09 from 2025 USD totals.

Candidates checked against the live sources on 2026-12-14:

| Candidate | QAR | Historical daily | Access | Why it was not the primary source |
| --- | --- | --- | --- | --- |
| Frankfurter / ECB | No | Yes, for ECB currencies | Free, no key | Kept as the default for every pair it publishes |
| fawazahmed0 exchange-api | Yes | From 2024-03-06, with missing days | Free, no key, CC0 | Source of the rates is not disclosed. Past files are not corrected. Not suitable for a financial total |
| AllRatesToday QCB API | Yes | From 2024, paid | Free tier is latest only | Historical calls require a paid plan |
| Qatar Central Bank Exchange Rates list | Yes | 2024-01-24 through the capture date | Public list, no key | Selected |

**Selected provider: Qatar Central Bank (`qcb`).**

The bank's Exchange Rates page (`https://www.qcb.gov.qa/en/Pages/exchangeRates.aspx`) loads `https://www.qcb.gov.qa/_api/web/lists/getbytitle('ExchangeRates')/items`. No API key is required. The column the page labels Buy is `RATE_AMOUT`: Qatari riyal per 1 unit of the foreign currency.

Verified on the full list (7,927 rows, 16 pages):

- Every USD row is **3.64**. There is no other USD amount in the list.
- Publication dates run from **2024-01-24** through **2026-12-14** (797 dates). The USD row's own timestamp stays on the peg (`1980-06-14`). The observation date used by Relay is the Asia/Qatar date of the other currencies in the same list batch.
- JPY and CNH are stale (2021 and 2022). The bank's own page hides them. Relay does not store them.
- Every calendar day in 2025 is within the existing seven-day previous-observation window of a real publication. No 2025 day required an invented rate.
- The statutory peg is QAR 3.64 per USD (QCB monetary policy; Amiri Decree No. 34 of 2001). The list still publishes that figure.

These are the bank's published **buy** rates, not mid-market or settlement rates. Relay stores `rate_type=official_buy` and says so in answers.

Frankfurter is unchanged and is still the default for every pair it can publish. QCB is not a silent substitute for EUR, GBP, CAD, or SGD.

---

## B. Architecture and provider integration

The R3.10 path is unchanged in shape: SQL still returns source amounts and source currencies. Conversion still happens after execution in `convert_executed_rows`, with `Decimal`.

```
question
  → planner (reporting currency, grain, filters)
  → compiler + executor (source amount, currency, date, source row count)
  → provider order (frankfurter, then qcb only when that pair needs it)
  → Decimal conversion
  → answer with completeness and provider identity
```

`QcbProvider` implements the existing `FxProvider` methods. Frankfurter stays `FrankfurterProvider`. Each stored row keeps its own `provider` value. The unique key `(base, quote, rate_date, provider)` still prevents one provider from overwriting the other.

QCB observations are stored in the published direction (foreign currency → QAR, rate = the buy figure, so USD→QAR is exactly `3.64`). The inverse is calculated at read time with `Decimal`. A rounded inverse is not stored, so a large QAR total is not converted with a 12-decimal approximation of `1/3.64`.

Same-provider crosses still use one pivot: EUR for Frankfurter, QAR for QCB. A Frankfurter leg is never divided by a QCB leg.

---

## C. Database and migration changes

Alembic revision **`0013_fx_provider_gov`** (revises `0012_fx_reporting`). Applied locally. Additive only.

| Table | Role |
| --- | --- |
| `fx_ingestion_runs` | One row per provider ingestion attempt: status, requested and fetched pairs, missing pairs, failed requests, observation dates, error text |
| `workspace_fx_policies` | Optional workspace provider preference and whether fallback is allowed |

`exchange_rates`, `exchange_rate_revisions`, and `workspace_reporting_currencies` are unchanged. Source Northstar tables are unchanged. The 2025 QAR ledger amount is still **QAR 4,022,379.09**.

---

## D. Historical QAR conversion

For “2025 transaction expenditure in USD”:

- Original rows stay in their source currency.
- Non-QAR currencies use the Frankfurter observation on `transaction_date`, or the previous observation within seven days. No future rate.
- QAR uses the QCB USD buy rate on that publication date, or the previous QCB publication within seven days.
- The rate is `1 / 3.64` USD per QAR, from the published `3.64`, not from an annual average and not from today’s rate.
- Example: a transaction on 2025-05-18, which has no QCB publication, uses the 2025-05-14 publication. 2025-05-21 is not used.
- A date with no publication inside the seven-day window is excluded and disclosed. None of the 2025 ledger dates fell in that case.
- Group totals are summed in `Decimal` and then rounded half-up to the cent.

---

## E. Provider governance and fallback policy

`RatePolicy` chooses an ordered list. The default is Frankfurter, with fallback off.

| Pair | What is used | Selection label |
| --- | --- | --- |
| EUR/USD, GBP/USD, and any other pair Frankfurter publishes | Frankfurter only | `preferred` |
| QAR/USD | QCB, because Frankfurter has no QAR | `coverage` |
| EUR/USD when the workspace sets preferred provider `qcb` | QCB only | `preferred` |
| Preferred provider has no rate, and the workspace has turned fallback on | The next provider that actually publishes the pair | `fallback` |

Fallback is off unless `FX_ALLOW_FALLBACK=true` or the workspace policy says so. A fallback is named in the answer. It does not replace the other provider’s stored row.

If one answer uses both Frankfurter and QCB, the answer says more than one provider contributed and that each source currency used one provider.

Workspace preference: `PUT /api/v1/datasets/fx-policy` with `preferred_provider` of `frankfurter` or `qcb`, and `allow_fallback`. System defaults remain Frankfurter and no fallback. Credentials are not part of this API. QCB does not use an API key.

---

## F. Financial completeness reporting

Every converted aggregate now carries:

- source row count, converted row count, excluded row count
- original amount still excluded, by currency
- providers, rate type, observation span, reporting currency, mode
- `complete` when every source row was converted

A partial total is introduced as a partial converted total, not as the company’s complete expenditure. Missing rates are not treated as zero. Grouped and follow-up answers keep the same completeness block; exclusions are not dropped when the result is split by department or quarter.

2025 USD is complete: **400 source rows, 400 converted, 0 excluded**.

2025 EUR, on the frozen book, is partial: **400 source rows, 299 converted, 101 excluded**. The excluded amount is QAR 4,022,379.09. The frozen book does not carry daily QCB euro buy rates, so it does not invent a QAR→EUR rate from Frankfurter. The live QCB provider can convert QAR into a currency on that day’s QCB table (EUR, GBP, CHF, CAD, AUD, HKD) from the published buy figure. It will not triangulate QAR through Frankfurter into a currency QCB does not publish (for example SGD).

---

## G. Ingestion operations and monitoring

Still no in-process scheduler, and no Celery, Redis, or Kafka.

Daily, after the ECB reference rates and the QCB table are out (ECB is typically about 16:00 CET; the QCB list is usually current by about 09:00 Asia/Qatar):

```
python -m relay.fx
```

That ingests the latest Frankfurter observation and the latest QCB batch. Re-runs are idempotent. A later figure from the same provider for the same pair and date is copied to `exchange_rate_revisions` first. A different provider does not overwrite it.

Historical QCB backfill, once:

```
python -m relay.fx --backfill --from 2024-01-24 --to 2026-12-14
```

The command prints provider, status, observation date, inserted, unchanged, corrected, failed, and missing pairs. The same facts are stored in `fx_ingestion_runs`. HTTP retries use the existing bounded backoff. Logs do not include secrets.

Schedule the daily command with cron or Task Scheduler. The API process does not run it.

---

## H. Frontend coverage visibility

The Data Explorer, next to the reporting-currency control, shows an FX coverage panel:

- configured providers (Frankfurter and Qatar Central Bank)
- workspace or system provider preference, and whether fallback is on
- latest observation date, last run status, currencies stored
- missing or unpublished pairs, and the last error text when there is one

Provider credentials are not sent to the browser. The panel uses the existing card, border, and text styles.

Answers show a completeness line and name every provider that contributed. Excluded currencies stay visible on the conversion breakdown.

---

## I. Independent numerical evaluation

`ground_truth_r311.py` reads the Northstar CSV and the two frozen fixtures. QAR→USD uses `Decimal(1) / Decimal("3.64")` on the QCB publication date, with the seven-day lookback. Other currencies use the existing Frankfurter fixture. R3.10 expectations were not edited: that benchmark still uses the Frankfurter-only book and still requires QAR to be excluded there.

R3.11 grade against live Northstar SQL and the frozen books: **7 of 7 passed**.

| Case | Expected | Pipeline | Match |
| --- | --- | --- | --- |
| 2025 expenditure in USD | USD 5,082,401.17; 400/400 rows; providers frankfurter and qcb | Same total; complete | yes |
| 2025 by quarter in USD | Q1 1,028,993.63; Q2 1,351,262.83; Q3 1,543,402.15; Q4 1,158,742.56 | Same | yes |
| 2025 by department in USD | See section J | Same, and still complete | yes |
| 2025 Engineering in USD | USD 811,600.52 | Same | yes |
| 2025 in EUR | USD-equivalent not used. EUR 3,514,161.39 converted; QAR 4,022,379.09 excluded; 299/400 | Partial, QAR named | yes |
| QAR 100,000 in USD today | USD 27,472.53 at 3.64; indicative; qcb official buy | Same | yes |
| Follow-up “by department” | Keeps USD and the complete 2025 department totals | Same | yes |

The quarter figures sum to the annual total. Engineering matches the Engineering department row.

R3.10’s Frankfurter-only 2025 USD total remains **USD 3,977,351.96** with QAR excluded. The R3.11 total is not that figure plus a separately rounded QAR conversion. It is one half-up rounding of the full `Decimal` sum, which now includes QAR.

---

## J. Live Northstar acceptance

Ledger source amounts are unchanged:

| Currency | 2025 original amount |
| --- | --- |
| CAD | 562,959.67 |
| EUR | 132,603.47 |
| GBP | 1,592,537.01 |
| QAR | 4,022,379.09 |
| SGD | 1,353,555.97 |
| USD | 281,757.23 |

2025 transaction expenditure converted to USD:

| Metric | Value |
| --- | --- |
| Source records | 400 |
| Converted records | 400 |
| Excluded records | 0 |
| Excluded QAR amount | 0.00 |
| Converted reporting-currency total | USD 5,082,401.17 |

By quarter (USD):

| Quarter | USD |
| --- | --- |
| 2025-Q1 | 1,028,993.63 |
| 2025-Q2 | 1,351,262.83 |
| 2025-Q3 | 1,543,402.15 |
| 2025-Q4 | 1,158,742.56 |

By department (USD):

| Department | USD |
| --- | --- |
| Engineering | 811,600.52 |
| Finance & Legal | 621,698.75 |
| Marketing | 760,318.66 |
| Operations | 788,589.69 |
| People & Culture | 585,534.58 |
| Product | 734,671.85 |
| Sales | 779,987.11 |

Other checks that passed on this workspace:

- QAR 100,000 current equivalent is USD 27,472.53, labelled indicative, provider `qcb`, rate type official buy, observation from the QCB peg rather than a Frankfurter rate.
- Weekend and holiday gaps use the previous QCB publication inside seven days (2025-05-18 uses 2025-05-14) and never a later date.
- A date before the QCB list starts (2020-01-01) produces no rate.
- EUR/USD stays on Frankfurter unless the workspace prefers QCB or turns fallback on. Fallback is labelled and is off by default.
- QAR/USD does not call Frankfurter.
- Budget versus actual still does not invent a budget currency and does not calculate a variance.
- An explicit reporting currency overrides the workspace default. The frozen EUR case above is that override: QAR stays excluded on the frozen book, and the answer says the total is partial.
- Follow-up “by department” keeps USD and the completeness statement.

---

## K. Test results

Recorded on this machine after implementation:

| Suite | Result |
| --- | --- |
| R3.11 unit (`test_r311_fx.py`) | pass |
| R3.10 FX unit and intelligence unit | pass |
| R3.10 / R3.9 governance API | pass |
| Schema contract, including revision `0013_fx_provider_gov` | pass |
| Live R3.8, R3.9, R3.10, and R3.11 Northstar | pass |
| Frontend `tsc --noEmit` | pass (exit 0) |
| Frontend `npm run lint` | pass (exit 0) |
| `tests/unit`, `tests/api`, `tests/schema`, `tests/assist` | **727 passed**, 211 warnings, 0 failed (665.44s) |

No existing numerical assertion was relaxed. R3.10 still requires QAR to be excluded when only the Frankfurter book is installed.

The local database was upgraded with `alembic upgrade head` (`0012_fx_reporting` → `0013_fx_provider_gov`). No Northstar rows were rewritten.

---

## L. Remaining limitations

1. QAR is converted only with Qatar Central Bank. If the reporting currency is not on the QCB table (SGD is the Northstar example), QAR stays excluded. Relay does not multiply a QCB USD peg by a Frankfurter SGD rate inside one conversion.
2. The frozen R3.11 book used for grading carries the USD peg and the publication calendar. It does not replay every daily EUR, GBP, CHF, CAD, AUD, and HKD buy rate. The live `QcbProvider` does read those from the list. A 2025 EUR total in the benchmark is therefore partial even though a backfilled live database can convert QAR to EUR from the published euro buy rate.
3. QCB figures are published buy rates. They are not settlement rates and not the rate a commercial bank charges the public (QCB describes a spread around the peg for customer dealing).
4. JPY and CNH on the QCB list are stale and are ignored. Frankfurter still covers JPY.
5. Ingestion is a cron or Task Scheduler command. The API process does not schedule it.
6. Department budget currency is still unknown. Variance is still refused until a currency is established.
7. The QCB list is a public SharePoint feed, not a versioned bulk file. A later correction of the same pair and date is kept in `exchange_rate_revisions`. A gap longer than seven days would exclude those source rows rather than invent a rate.

---

## M. Final verdict

**PASS WITH LIMITATIONS**

Definition of done:

| Requirement | Result |
| --- | --- |
| Second provider with verified historical QAR | Yes. Qatar Central Bank, USD 3.64 on every row, full 2025 coverage inside the seven-day rule |
| Frankfurter still works | Yes. Default for every pair it publishes. R3.10 still passes |
| Provider identity and observation date kept | Yes. Separate rows per provider. QCB observation date is the Doha publication date |
| Historical QAR independently checked | Yes. USD 5,082,401.17 for 2025, including QAR, matched the CSV calculation |
| Missing currencies stay excluded | Yes. QAR→SGD is not invented. The frozen EUR book excludes QAR and says so |
| Completeness is visible | Yes. 400/400 for 2025 USD. Partials are labelled partial |
| Provider choice is deterministic | Yes. Coverage routing for QAR. Fallback only when configured, and then disclosed |
| Ingestion failures are visible | Yes. `fx_ingestion_runs` and the Data Explorer panel |
| Original Northstar amounts unchanged | Yes. QAR 4,022,379.09 is still the source amount |
| Budget currency still unknown | Yes |
| R3.8–R3.10 regressions | Yes. 727 backend tests passed |
| Live Northstar numbers | Yes. Section J |
