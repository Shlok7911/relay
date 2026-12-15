# Relay MVP-3 — Overview Dashboard & Company Intelligence

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-15  
Workspace: Northstar Systems Group (`6b01b8ce-4ed0-4831-8199-881be1f1093a`)  
Application: `http://localhost:3000/overview`  
API: existing `/api/v1` (Overview server composition; browser CTAs use product routes / BFF elsewhere)  
Scope: Frontend Overview productization from real APIs. No new analytics service, no LangGraph/RAG/SQL governance changes, no Imports/mapping edits.

---

## 1. Existing Overview audit

### Before MVP-3

| Area | State |
|------|--------|
| Route | `/overview` server page → `loadOverview()` → `OverviewDashboard` |
| Data fetch | Only `GET /api/v1/workspaces/{id}`; then `unavailableSnapshot(...)` for all KPIs |
| KPIs | Total records, **Import jobs**, Data quality, Data sources — all em dash / unavailable |
| Panels | Canonical entity distribution, Needs attention, Recent uploads (import-oriented) |
| CTAs | Explore data → `/data`; quick actions to Data / Knowledge / Assistant |
| Company identity | Workspace badge from API when fetch succeeded; sidebar still used `ACTIVE_WORKSPACE_NAME` |
| Activity | No workspace activity feed API; recent imports could not be listed |

### Design system (unchanged)

Deep Teal tokens, Raleway (`--font-relay`), light/dark themes, shared `overviewPageClass` / card chrome.

---

## 2. Data availability matrix

| Dashboard area | Available source | Can be displayed? | Limitations |
|---|---|---|---|
| Company / workspace name | `GET /workspaces/{id}` → `name`, `slug` | Yes | No description field on workspace model |
| Workforce / headcount | `GET /datasets/headcount-source` + `POST /datasets/query` (`employee_count`) | Conditional | Northstar is **unconfigured** → honest “Not configured”; no directory/planning substitute |
| Financial totals | `POST /datasets/query` expenditure questions | Conditional | Multi-currency; no combined total without reporting currency + complete FX conversion |
| Business data (datasets / rows) | `GET /datasets` (`row_count`, status) | Yes | Sum of current-version row counts, not operational commit totals |
| Knowledge indexed docs | `GET /documents` (`status`, `chunk_count`, timestamps) | Yes | Indexed = `status === "ready"`; distinct from processing/failed |
| BI: expenditure by quarter | Fixed question via structured query → `rows` | Yes | Original currencies per period; dense but labeled |
| BI: department / vendors | Structured query supports patterns | Omitted for load | Avoided second expensive query; would need same currency rules |
| Relationships count | `GET /relationships` | Yes | Count only; no inventing executability |
| Recent activity feed | None | No | Replaced with **Your connected data** inventory |
| Import job aggregates | No list endpoint | No | Imports language removed from Overview; legacy routes untouched |

---

## 3. APIs and sources reused

| Source | Use on Overview |
|--------|------------------|
| `GET /api/v1/workspaces/{id}` | Company header name + slug (page fails only if this fails when workspace is configured) |
| `GET /api/v1/datasets` | Business data KPI, connected data list |
| `GET /api/v1/documents` | Knowledge KPI + snapshot (indexed vs uploaded states) |
| `GET /api/v1/datasets/headcount-source` | Workforce configuration gate |
| `GET /api/v1/datasets/reporting-currency` | Currency note / future single-total path |
| `GET /api/v1/relationships` | Relationship count in connected data |
| `POST /api/v1/datasets/query` | One canned question: `Show transaction expenditure by quarter in 2025.`; optional employee count when headcount configured |

Independent list/governance calls run concurrently; structured queries run after headcount status is known. Section failures become unavailable states — they do not blank the page.

No new backend endpoints. Canonical identifiers and payloads unchanged.

---

## 4. Final dashboard sections and metrics

1. **Company header** — workspace name as H1, product tagline, slug badge, primary CTA **Ask Assistant** → `/assistant`
2. **Company snapshot (KPIs)** — Workforce, Financial activity, Business data, Knowledge
3. **Business intelligence** — Expenditure by quarter · 2025 (multi-currency rows)
4. **Knowledge snapshot** — indexed/total/processing/failed, document types, recently added, link to `/knowledge`
5. **Your connected data** — human-readable datasets by row count, relationship count, links to `/data` and `/relationships`
6. **Quick actions** — Assistant, Knowledge, Data Explorer, Relationships

Legacy Import jobs KPI, canonical distribution, attention-from-imports, and recent-uploads activity are no longer primary Overview content. Unused legacy panel modules remain in the tree for non-Overview consumers/tests.

---

## 5. Metric definitions, periods and currencies

| Metric | Definition | Period | Currency |
|--------|------------|--------|----------|
| Workforce | Authoritative `employee_count` only when headcount-source is `configured` and query `answered` | N/A | N/A |
| Financial activity | Distinct currencies present in 2025 transaction expenditure rows; **or** single-currency sum; **or** converted total only if reporting currency conversion is complete | 2025 | Never mixed without approved conversion |
| Business data | Count of datasets; detail = sum of `row_count` on current versions | Current versions | N/A |
| Knowledge | Count of documents with `status === "ready"` | N/A | N/A |
| Expenditure by quarter | Structured query rows: `period`, `currency_code`, `total_amount` | 2025 quarters | Per-currency amounts shown inline |

---

## 6. Headcount source behavior

- `unconfigured` → KPI **Not configured** (Northstar live state)
- `unavailable` → KPI unavailable with API `reason`
- `configured` → run employee-count structured query; numeric value from aggregations/rows only
- No silent use of planning baselines, directory row counts, or other datasets

---

## 7. Dataset naming changes

Presentation helper: `apps/frontend/src/lib/data/dataset-labels.ts` (`formatDatasetLabel`).

| Internal identifier | Display label |
|---|---|
| `purchase_orders` | Purchase Orders |
| `vendor_master` | Vendor Directory |
| `employee_registry` / `employee_directory` | Employee Directory |
| `expense_transactions` | Expense Transactions |

Applied on Overview connected data, Relationships cards/map labels, Data Explorer library/detail titles, and headcount source dropdown. API payloads unchanged. Unknown snake_case is lightly title-cased; already-readable names preserved.

---

## 8. Missing and partial data handling

- Missing workspace (when configured) → full-page error panel
- Soft workspace config missing/disabled → dashboard with unavailable sections, shell workspace name
- Per-section fetch/parse/query failure → that KPI/panel unavailable; others still render
- Multi-currency without reporting FX → **6 currencies** (not a fake combined total, not zero)
- Unconfigured headcount → **Not configured** (not zero)
- No activity API → connected data inventory instead of fabricated events
- Empty dataset list → empty state copy pointing to Data Explorer

---

## 9. Tests and results

Commands (from `apps/frontend`):

```text
npx tsc --noEmit                          # pass
npx eslint <touched overview/data paths>  # pass (0 errors)
npx tsx --test "src/**/*.test.ts" "src/**/*.test.tsx"
# 141 passed, 0 failed, 33 suites
```

Coverage added/updated:

| Suite | Focus |
|-------|--------|
| `build-snapshot.test.ts` | Workspace name, unconfigured headcount, multi-currency, single currency, missing financial, knowledge indexed vs processing/failed, labels, missing timestamps, partial failures, quarterly insight, configured headcount |
| `overview-dashboard.test.tsx` | Header, KPI rendering, CTAs, unavailable states |
| `overview-navigation.test.tsx` | No `/imports`; Assistant / Knowledge / Data / Relationships CTAs |
| `dataset-labels.test.ts` | Known labels + graceful unknown |

No backend test changes (no backend code changes).

---

## 10. Live Northstar browser verification

Walkthrough on `http://localhost:3000/overview` against live APIs:

| UI claim | API / source check | Result |
|----------|--------------------|--------|
| Company **Northstar Systems Group** · slug `northstar-systems-group` | `GET /workspaces/{id}` | Verified |
| Workforce **Not configured** | `GET /datasets/headcount-source` → `unconfigured` | Verified |
| Financial **6 currencies** · 2025 | Expenditure query currencies CAD, EUR, GBP, QAR, SGD, USD | Verified |
| Business data **17** · **2,519** records | `GET /datasets` count + Σ `row_count` = 2519 | Verified |
| Knowledge **72** indexed | `GET /documents` all `ready` = 72 | Verified |
| Q1 line CAD 116,619.60 · … · USD 96,460.09 | Same structured query `rows` | Verified |
| Connected labels e.g. Expense Transactions, Purchase Orders | `formatDatasetLabel` on API names | Verified |
| No “Import jobs” | DOM / a11y snapshot | Verified |
| Light + dark themes | Theme menu Light/Dark screenshots | Verified |
| Responsive stacking | Mobile-width chrome shows 2×2 KPI stack / nav drawer | Visually OK in narrow browser chrome |

Screenshots (local browser tooling): `mvp3-overview-dark.png`, `mvp3-overview-light.png`.

---

## 11. Screenshot descriptions

- **Dark:** Deep teal surfaces; company H1; four KPI cards including Not configured workforce and 6 currencies; Q1 multi-currency expenditure row visible.
- **Light:** Same structure on light card/background tokens; Ask Assistant primary CTA; no Imports copy.

---

## 12. Remaining limitations

1. Workspace API has no company description — Overview uses a fixed product tagline, not tenant-authored prose.
2. Sidebar workspace chip still uses `ACTIVE_WORKSPACE_NAME` (pre-existing); Overview header uses live API name.
3. Only one BI insight tile (expenditure by quarter) to keep load bounded; department/vendor insights omitted though the query engine can answer them.
4. Financial KPI shows currency count when multi-currency and reporting currency is unconfigured — intentional honesty, not a single spend figure.
5. Connected data shows top 8 datasets by row count; full list remains on Data Explorer.
6. No real-time activity feed exists; inventory timestamps are the only chronology shown.
7. Overview server still calls the backend directly (same pattern as other server loaders); browser never sends `X-Workspace-Id`.

---

## 13. Final verdict

**PASS WITH LIMITATIONS**

Acceptance criteria are met: company identity from workspace metadata, real KPIs with honest unconfigured/multi-currency states, knowledge and dataset availability, grounded BI only where safe, Imports language removed from the primary dashboard, human-readable dataset names, loading/empty/partial-failure handling, light/dark themes, and green typecheck/lint/frontend tests. Limitations are product honesty and existing API gaps, not fabricated metrics or scope breaches.
