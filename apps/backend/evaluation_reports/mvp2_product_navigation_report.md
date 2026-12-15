# Relay MVP-2 — Product Navigation & Relationships UX Cleanup

**Verdict: PASS WITH LIMITATIONS**

Evaluated: 2026-12-15  
Workspace: Northstar Systems Group  
Application: `http://localhost:3000`  
API: existing `/api/v1` via Next BFF `/api/relay/*`  
Scope: Frontend-led navigation productization and Relationships presentation. No backend relationship, RAG, LangGraph, SQL execution, Imports/mapping, or RBAC changes.

---

## 1. Existing navigation and route audit

### Primary shell (before)

| Order | Label | Route | Notes |
|------:|-------|-------|-------|
| 1 | Overview | `/overview` | Product |
| 2 | Knowledge | `/knowledge` | Product |
| 3 | Imports | `/imports` | Full multi-step legacy pipeline |
| 4 | Data Explorer | `/data` | Product; also hosted governed Relationships |
| 5 | AI Assistant | `/assistant` | Product |
| 6 | Settings | `/settings` | Placeholder only |

### Relationships (before)

- Governed catalog lived as `RelationshipBoard` on `/data`, above the dataset library.
- Presentation was technical: React Flow graph, raw enum filters, cardinality/validation on edges, Approve/Reject always visible.
- Import-job relationships remained under `/imports/:jobId/relationships` (unchanged, still frozen legacy).

### Imports entry points (before)

- Sidebar nav item
- Overview header “New import” → `/imports/new`
- Overview quick action “New import”
- Overview “View all imports”
- Knowledge copy: “Spreadsheets stay in Imports.”
- Full `/imports/**` route tree and BFF allowlist (preserved)

### Design system (unchanged)

- Deep Teal brand tokens, Raleway (`--font-relay`), light/dark themes in `globals.css`
- Shared page chrome: `overviewPageClass`, `text-h1` / `text-body-lg` headers

---

## 2. Final navigation structure

Primary sidebar (`NAV_ITEMS`) is exactly five items:

1. **Overview** → `/overview`
2. **Assistant** → `/assistant`
3. **Knowledge** → `/knowledge`
4. **Data Explorer** → `/data`
5. **Relationships** → `/relationships`

Imports and Settings remain reachable by URL for bookmarks and placeholders. They are stored as auxiliary page metadata only (`getNavItem`, `titleForPath`) and are **not** rendered in the sidebar.

Active states continue to use exact or prefix match (`pathname === href || pathname.startsWith(href + "/")`).

---

## 3. Imports visibility changes and route behavior

### Removed from the normal journey

| Surface | Change |
|---------|--------|
| Sidebar | Imports removed |
| Overview CTA | “Explore data” → `/data` |
| Quick actions | Data Explorer / Knowledge / Assistant only |
| Recent uploads | Removed “View all imports” link |
| Attention links | When present, point to Data Explorer (not `/imports`) |
| Knowledge upload hint | “Spreadsheets belong in Data Explorer.” |

### Preserved (not deleted)

- All `/imports/**` pages, components, APIs, models, mapping/commit workflow
- Job deep links (`/imports/:jobId/...`) continue to work for in-progress work
- BFF import routes unchanged

### Direct visit behavior

- `/imports` and `/imports/new` show a **Legacy Imports notice** with links to Knowledge and Data Explorer, while keeping the legacy UI available.
- No redirect that would break an active job bookmark.

---

## 4. Relationships UX changes

### Routing

- New page: `/relationships`
- Data Explorer no longer embeds the relationship board; it focuses on datasets and governance settings already on that page.

### Everyday presentation

- Framing question: “How is information across our company datasets connected?”
- Default **Cards** view for readable connection summaries
- Optional **Connection map** view (React Flow canvas) so users can still see the Miro-style dataset graph; selecting an edge opens the same plain-language card in a side panel
- Source → destination datasets from real evidence metadata
- Connecting field(s) and plain-language cardinality
- Backend `explanation` when present; otherwise a generated connection summary
- Status badges derived from `safe_for_execution`, `approval_status`, and `validation_status`
- Limitation callouts from `block_reason` / status rules
- Audience filters: All / Usable / Needs attention / Not usable
- **Technical details** accordion for raw metrics and Approve/Reject

Live catalog observed in browser: **7 of 68** connections approved and usable (API truth).

---

## 5. How approved / unapproved states are represented

| Condition | Badge | Query messaging |
|-----------|-------|-----------------|
| `safe_for_execution === true` | Approved and usable | “Available to cross-dataset queries.” |
| `validation_status === high_confidence_candidate` | Candidate — not approved | Block reason / approval required |
| `needs_review` / other pending | Needs review | Limitation callout |
| Rejected | Rejected | Rejected / not available |
| Stale | Needs revalidation | Revalidation required |

Candidates are never labeled executable. Approve remains disabled when `validation_status === "stale"` or `fan_out_risk === "unsafe"` (same gates as before).

---

## 6. Technical governance functionality retained and where

| Capability | Location |
|------------|----------|
| Discover candidates | Advanced relationship tools (collapsed section) |
| Revalidate | Advanced relationship tools |
| Approve / Reject | Per card, under Technical details |
| Raw evidence (cardinality, coverage, fan-out, etc.) | Technical details |

Copy explicitly states these actions do **not** bypass backend approval or execution safeguards. No admin-only or fake role boundary was added.

---

## 7. Backend relationship safeguards

**Unchanged.** No edits to:

- `apps/backend` relationship routes, schemas, discovery, approval, validation, or execution gates
- RAG, retrieval, embeddings, LangGraph, or SQL execution
- Legacy Imports/mapping implementation

Frontend still posts to the existing `/api/relay/relationships/*` endpoints and trusts `safe_for_execution` / `block_reason` from the API.

---

## 8. Tests and results

### Commands

```text
npx tsc --noEmit                                          # pass
npx eslint <touched paths>                                # pass
npx tsx --test "src/**/*.test.ts" "src/**/*.test.tsx"     # 114 passed, 0 failed
```

### New / updated coverage

| Suite | Focus |
|-------|--------|
| `nav-items.test.ts` | Five-item nav order; Imports absent; Knowledge/Data/Relationships still resolvable; legacy titles |
| `overview-navigation.test.tsx` | Overview CTA and quick actions avoid `/imports` |
| `relationships.test.ts` | Plain-language helpers, filters, approve gating |
| `relationship-board.test.tsx` | Approved vs candidate rendering, technical expansion, empty/error, non-executable candidates |

Backend tests were not re-run: no backend files were changed.

---

## 9. Browser walkthrough results

Path: Overview → Assistant → Knowledge → Data Explorer → Relationships; plus direct `/imports`.

| Step | Result |
|------|--------|
| Overview | Five-item nav; “Explore data”; quick actions without Imports |
| Assistant | Title “Assistant”; chat shell intact (MVP-1 behavior not revisited) |
| Knowledge | Library loads; spreadsheet hint points to Data Explorer |
| Data Explorer | Dataset library and settings load; Relationships board removed from this page |
| Relationships | Real API cards; approved / candidate / rejected states; Advanced tools collapsed |
| `/imports` | Legacy notice + links to Knowledge / Data Explorer; routes intact |
| Light theme | Relationships cards remain readable |
| Technical details | Expands Approve/Reject without implying candidates are executable |

No primary nav path led into Imports.

---

## 10. Screenshots / screenshot descriptions

1. **Sidebar (dark)** — Overview active; nav shows Overview, Assistant, Knowledge, Data Explorer, Relationships only; “Explore data” CTA visible.
2. **Relationships (dark)** — Framing question; “7 of 68 connections approved and usable”; cards for `purchase_orders → vendor_master` (Approved and usable) and a Rejected connection with limitation callout; Technical details collapsed.
3. **Relationships (light)** — Same card layout with Deep Teal active filter; status badges and connecting-field labels remain clear.
4. **Technical details expanded (light)** — Approve / Reject appear under the accordion; governance copy present.

Screenshot files captured under the Cursor browser-screenshots folder during this session.

---

## 11. Remaining limitations

- Overview KPI still labeled **Import jobs** (metric about legacy import aggregates, not a navigation entry).
- Settings is no longer in primary nav; the placeholder page remains at `/settings` without a shell shortcut.
- Dataset names on relationship cards often come through as technical dataset identifiers from API evidence (e.g. `purchase_orders`); presentation is clearer than before but not fully marketing-polished display names.
- Advanced governance is visually separated, not authorization-gated (no RBAC exists; intentionally not faked).
- Import-job React Flow canvas under `/imports/:jobId/relationships` is untouched legacy UX.
- Responsive verification relied on the mobile drawer nav plus card layout; dedicated narrow-viewport screenshot matrix was not automated.

---

## 12. Final verdict

**PASS WITH LIMITATIONS**

Acceptance criteria met for the five-item primary navigation, Imports removed from the normal journey, Knowledge and Data Explorer still working, Relationships understandable from API truth without inventing executability, safeguards unchanged, themes consistent, and typecheck/lint/frontend tests green. Limitations above are product polish and known non-goals (no RBAC, no Imports deletion), not blockers for MVP-2 scope.
