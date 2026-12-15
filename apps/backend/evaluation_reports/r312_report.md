# Relay R3.12 — FX Rate Semantics & Financial Valuation Governance

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-14  
Workspace: Northstar Systems Group  
Database: local PostgreSQL on port 5434, Alembic head `0014_fx_valuation`

Independent amount: QAR 100,000 / 3.64 = **USD 27,472.53**, calculated with `Decimal` in `ground_truth_r312.py`. That module does not import `relay.fx.convert`.

---

## 1. Architecture audit

R3.10 and R3.11 already convert after SQL. The compiler still returns source amounts. `convert_executed_rows` multiplies by a stored rate. That pipeline was kept.

What existed before this milestone:

| Piece | What it actually meant |
| --- | --- |
| Frankfurter `rate_type=reference` | ECB reference rate. Not a settlement or accounting rate. |
| QCB `rate_type=official_buy` | Published buy figure, QAR per 1 unit of foreign currency. The inverse used for QAR→USD is calculated at read time and keeps `official_buy`. |
| `official_buy_cross` | Same-provider QCB cross inside one publication batch. It was defined on `QcbProvider` and was not a separate stored family in the Northstar rows. |
| `identity` | Same-currency conversion. Not a published market rate. |
| `exchange_rates.rate_type` | Free text with only a non-empty check. Meaning was not enforced. |
| Provider choice | `RatePolicy.preferred_provider` and `allow_fallback`. One provider per leg. Rows are unique on `(pair, date, provider)`. |
| Suitability | Not decided. Answers always added “not a settlement or accounting rate” as a blanket phrase. |
| Answer wording | `render_conversion_answer` and `render_spot_answer`. Completeness is a separate sentence. |
| Where meaning was dropped | Several rate types in one total were joined into one string. Same-provider crosses kept the leg’s rate type and were not marked derived. No valuation purpose was stored, so a follow-up could not repeat it. |

Current conversions were already described as indicative in the spot sentence. A reference rate was never stored as accounting-approved. Nothing in the schema stopped a later write from relabelling a buy rate as settlement.

## 2. Implemented rate semantics

`relay.fx.valuation` is the typed list. Stored tokens:

- `reference` — Frankfurter. Unchanged.
- `official_buy` — QCB published buy, including the calculated inverse. Unchanged.
- `official_sell` — distinct meaning. No provider emits it.
- `indicative` — a stored indicative quote. No provider emits it. A *current conversion* is still flagged indicative in the result without relabelling the stored row.
- `settlement` — only if a settlement source is stored. None is.
- `accounting_approved` — only if an accounting-approved source is stored. None is.
- `official_buy_cross` — kept so an existing same-provider QCB cross is not forced into another type.
- `identity` — same currency only.

`persist_quote` rejects an unknown token and refuses to change the stored type of an existing row. A numeric correction from the same provider can still update the rate. An official buy row cannot be rewritten as settlement, reference, or accounting-approved.

The check constraints are `ck_exchange_rates_rate_type_known` and `ck_exchange_rate_revisions_rate_type_known`. After migration the local rows are still `frankfurter/reference` and `qcb/official_buy`.

## 3. Valuation-purpose model

Purposes: `informational`, `management_reporting`, `financial_reporting`, `accounting`, `settlement`.

The question text sets a purpose only when it states one (`accounting value`, `settlement`, `financial reporting`, and the related phrases). The planner does not invent a rate type. The backend then checks that purpose against the workspace policy before a conversion is accepted.

| Purpose | What Relay does with the default policy |
| --- | --- |
| Informational | Converts with reference or official buy rates and says the result is indicative and not a settlement quote. |
| Management reporting | Default for spend questions that do not name another purpose. Converts and says it is not an accounting-approved valuation. |
| Financial reporting | Converts with the same rates and says it is not an accounting-approved valuation. |
| Accounting | Refuses unless the workspace has configured accounting valuation **and** an `accounting_approved` rate is the rate actually used. |
| Settlement | Refuses unless settlement is configured **and** a `settlement` rate is the rate actually used. |

A reporting currency does not turn a question into an accounting question. A reference rate or an official buy rate is never treated as settlement.

Northstar results on 2026-12-14, using the frozen R3.11 book:

- “What is QAR 100000 in USD today?” → **USD 27,472.53**, QCB official buy, observation 2026-12-14, indicative, informational.
- “Show 2025 transaction expenditure in USD.” → **USD 5,082,401.17**, all 400 source rows, Frankfurter reference and QCB official buy, management reporting.
- The same total for financial reporting, with an explicit statement that it is not an accounting-approved valuation.
- Accounting and settlement questions return `unsupported` and no converted rows.

## 4. Workspace policy changes

`workspace_fx_policies` gained, all with defaults that keep R3.11 behaviour:

| Column | Default |
| --- | --- |
| `default_valuation_purpose` | `management_reporting` |
| `allowed_rate_types` | `reference,official_buy,official_buy_cross` |
| `allow_triangulation` | `false` |
| `allow_indicative` | `true` |
| `accounting_configured` | `false` |
| `settlement_configured` | `false` |

Missing policy uses those defaults and `accounting_configured=false`. It does not imply approval.

Turning accounting or settlement on adds the matching rate type to the allowed list. The conversion still refuses if no row of that type exists. An invalid purpose, an empty rate-type list, or a request to enable triangulation is rejected and the previous policy is left in place.

The API rejects `allow_triangulation=true` with HTTP 400. A live check against Northstar left the effective policy at system default, management reporting, triangulation prohibited, accounting off.

## 5. Cross-provider triangulation

**Not implemented. It stays prohibited.**

QCB can publish USD/QAR and Frankfurter can publish USD/SGD. Relay does not multiply those into a QAR/SGD rate. `DatabaseRateBook` still returns no quote for QAR/SGD when both legs are present and even when `allow_triangulation=True` is set on the in-memory policy. Stored rows are not overwritten.

Same-provider crosses are unchanged: Frankfurter through EUR, QCB through QAR, and only when both legs share an observation date inside the seven-day window. Those results are now `derived=true` with `derivation=same_provider_pivot` and the pivot currency. They are not stored as a new published pair and they are not a Frankfurter-plus-QCB rate.

A later implementation would need all of the following before it could be turned on:

1. An explicit workspace policy. The default stays off.
2. A compatibility rule for the two rate types. Reference and official buy are not the same kind of rate.
3. Matching observation dates, or a documented maximum gap. No gap is assumed now.
4. Provenance for both providers, both rate types, both dates, and the pivot.
5. A derived label that is never shown or stored as a direct published rate.
6. No accounting or settlement use unless that policy explicitly allows a derived rate.
7. No overwrite of either provider’s stored rows.

## 6. Rate suitability validation

`gate_purpose` runs before a financial conversion is accepted. `accept_rate` runs on the selected quote before that quote is added to a total. Both return a `Suitability` value: outcome, purpose, indicative, derived, direct, suitable, rate types, providers, what is missing, and a message built from those fields.

Outcomes used: `approved`, `approved_with_disclosure`, `unsupported`, `policy_missing`, `rate_type_incompatible`, `provider_unavailable`, `observation_too_old`.

Informational, management reporting, and financial reporting conversions that use an allowed reference or official buy rate are `approved_with_disclosure`. Accounting and settlement without a configured policy are `policy_missing`. A reference or official buy rate offered for accounting or settlement is `rate_type_incompatible`. An observation outside the seven-day window is `observation_too_old`. A missing pair, including QAR/SGD, is `provider_unavailable` and the message says providers were not combined.

The structured outcome is on `StructuredQueryResponse.valuation` and on the conversion provenance. Wording is rendered from that metadata.

## 7. API and frontend changes

`GET /api/v1/datasets/fx-coverage` now includes the effective purpose, allowed rate types, allowed valuation purposes, fallback, triangulation status (`prohibited`) and the requirements above, whether indicative conversions are allowed, and whether accounting or settlement is configured. Provider credentials are not included.

`PUT /api/v1/datasets/fx-policy` accepts the new fields. Omitted fields keep the stored value. Triangulation cannot be enabled.

The Data Explorer FX panel on `/data` shows provider, rate meaning in plain language, latest observation, preferred provider, fallback, triangulation, configured uses, and missing or unpublished pairs. The policy form saves only after the server accepts it and then repeats the effective policy. A rejected triangulation request does not change the stored policy. Verified in the browser against the running Northstar workspace: Frankfurter reference (GBP, USD; QAR not published), QCB official buy (QAR, USD), accounting and settlement not configured.

The assistant conversion notice shows valuation purpose, whether the rate is direct or derived inside one provider, and whether it is indicative.

The frontend proxy now forwards the FX, reporting-currency, headcount, and currency-metadata routes the Data Explorer already calls.

## 8. Migration

Revision `0014_fx_valuation` revises `0013_fx_provider_gov`. It only adds columns and check constraints. Downgrade drops those columns and constraints and does not drop `exchange_rates`.

Applied on port 5434, downgraded back to `0013_fx_provider_gov`, and upgraded again. Row counts stayed one Frankfurter `reference` row and one QCB `official_buy` row. Northstar transaction rows were not rewritten. R3.10 and R3.11 fixtures were not regenerated.

`test_upgraded_catalog_matches_the_models` and `test_alembic_upgrade_and_downgrade_on_a_disposable_database` passed, so the model constraints match the migration.

## 9. Independent evaluation

`tests/unit/test_r312_fx.py` checks rate tokens, refusal to reclassify an official buy row, refusal to treat reference or official buy as accounting or settlement, default policy, invalid policy, missing policy, the independent USD 27,472.53 figure, the seven-day window, QAR/USD versus EUR/USD routing, QAR/SGD with both legs present, and a same-provider derived cross.

`grade_r312_execution` runs against live Northstar rows and `GovernedFixtureBook`. Expected spot money comes from `ground_truth_r312.py`.

Phrases such as “financial” and “reporting” are no longer read as department names, so “for financial reporting” does not filter the ledger down to zero rows.

## 10. Test results

| Suite | Result |
| --- | --- |
| R3.12 unit (`test_r312_fx.py`) | pass |
| R3.12 live Northstar (`test_r312_live_acceptance.py`) | 7/7 pass |
| R3.11 unit and live Northstar | pass |
| R3.10 FX unit, intelligence unit, live Northstar, governance API | pass |
| R3.9 governance unit and API | pass |
| R3.8 live Northstar (`test_r38_live_acceptance.py`) | pass |
| Numerical evaluation, query intelligence, follow-up continuity, financial comparison | pass |
| Assistant orchestrator unit and API, structured query execution | pass |
| Schema contract, including revision `0014_fx_valuation` | pass |
| Disposable Alembic upgrade/downgrade and model catalog match | pass |
| Frontend `tsc --noEmit` | pass |
| Frontend `npm run lint` | pass |
| Frontend proxy allowlist (`route.test.mjs`) | 5 passed |

The combined regression command covering R3.8–R3.10 live runs, governance, orchestration, structured execution, and the migration tests was **105 passed**. No previous numerical expectation was edited to make these pass.

## 11. Live Northstar acceptance

| Case | Result |
| --- | --- |
| QAR 100,000 informational spot | USD 27,472.53, QCB official buy, indicative, not a settlement quote |
| 2025 expenditure in USD | USD 5,082,401.17, 400/400 rows, Frankfurter reference and QCB official buy, management reporting, not accounting-approved |
| Same question for financial reporting | Same USD 5,082,401.17 and the same completeness statement, labelled financial reporting and not an accounting-approved valuation |
| Accounting value of 2025 expenditure | Refused. No accounting policy or accounting-approved rate |
| Settlement amount for 2025 expenditure | Refused. Reference and official buy rates are not a settlement source |
| QAR 1,000 in SGD | Refused. Triangulation not available |
| Follow-up “by department” | Keeps USD, management reporting, and the completeness statement |

Stored rate types on the database remained `frankfurter/reference` and `qcb/official_buy`. Neither had become settlement or accounting-approved.

The Data Explorer panel was loaded at `http://localhost:3000/data` after the API process was restarted so it would serve the new route. The panel showed the distinctions above. A triangulation save was rejected with HTTP 400 and the effective policy stayed the system default.

## 12. Remaining limitations

1. Relay cannot produce a settlement amount or an accounting-approved valuation. No provider supplies those rates, and the default policy does not pretend that it does.
2. Cross-provider triangulation is prohibited. QAR/SGD and any other pair that would require a QCB leg and a Frankfurter leg stay unsupported.
3. Official sell rates are a defined meaning only. Nothing ingests them.
4. A current QCB conversion is indicative. The QAR→USD figure is the inverse of the published buy rate, not a second published quote and not a bank dealing price.
5. Same-provider derived crosses remain available for informational, management, and financial reporting. They are disclosed as derived. They are not used for accounting or settlement.
6. This database’s `exchange_rates` table is not a full Frankfurter or QCB history. Live grading uses the frozen fixture book. A workspace whose stored book is missing a pair will exclude those rows instead of inventing a rate.
7. Ingestion is still `python -m relay.fx`. No new scheduler was added.
8. An unknown preferred-provider string inside `RatePolicy` still resolves to Frankfurter, which is the R3.11 behaviour. The settings API does not accept an unknown provider.

## 13. Verdict

**PASS WITH LIMITATIONS**

Relay can state an informational or management-reporting conversion, name the provider and rate type, and say when the result is indicative, direct, or derived inside one provider. It can repeat that a financial-reporting total is not an accounting valuation. It will not present a reference rate or an official buy rate as an accounting-approved value or a supplier settlement amount. It will not combine Qatar Central Bank and Frankfurter into one rate.

It cannot claim that any current Northstar total is an accounting-approved valuation or a settlement figure.
