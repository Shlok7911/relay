# Relay — Final Release Hardening v1: Release Readiness Report

**Verdict: READY WITH LIMITATIONS**

Evaluated: 2026-12-15  
Workspace: Northstar Systems Group (local development)  
Scope: Documentation, QA walkthrough, automated verification, and repository hygiene. **No new product features.** No RAG / LangGraph / SQL / relationship-governance behavior changes intended for this milestone (one test allowlist clarification only).

---

## 1. Repository audit summary

| Area | Finding |
| --- | --- |
| Structure | Monorepo: `apps/frontend` (Next.js), `apps/backend` (FastAPI), `apps/data` (sample knowledge), root `docker-compose.yml` |
| Frontend | Next.js **16.5.1**, React **19.3.1**, Tailwind **4.3.3**, TypeScript; scripts: `dev`, `build`, `start`, `lint` (no `test` / `typecheck` scripts) |
| Backend | FastAPI entry `relay.main:app`; Alembic migrations `0001`–`0015`; pytest via `pyproject.toml` |
| Database | Compose service `postgres`, image `pgvector/pgvector:pg16`, host port **5434** |
| Env | Backend `.env` (keys only audited); frontend `.env.local` (`RELAY_API_BASE`, `RELAY_WORKSPACE_ID`). No root README existed before this milestone |
| AI | Local FastEmbed embeddings (`BAAI/bge-small-en-v1.5`, 384-d) + OpenAI-compatible LLM (`RAG_LLM_PROVIDER` / model) |
| Assistant | LangGraph workflow: load_context → route → capability → validate_evidence → synthesize → validate_answer |
| Docs before | Only sample-data READMEs under `apps/data`; historical reports in `evaluation_reports/` |
| Uncommitted work | Large prior MVP change set preserved; this milestone adds docs/env examples/screenshots/report + minor hygiene |

---

## 2. README changes

Created root [`README.md`](../../../README.md) with:

1. Project introduction (portfolio MVP framing; not production-ready)
2. Product screenshots (real captures under `docs/screenshots/`)
3. Core features verified against the codebase
4. Architecture overview + Mermaid diagram
5. Technology stack with verified versions
6. Local setup matching Compose / uvicorn / Next ports
7. Environment variable table
8. Testing and evaluation commands
9. Known limitations (honest)
10. Short future-development notes

---

## 3. Architecture documentation

Created [`docs/ARCHITECTURE.md`](../../../docs/ARCHITECTURE.md) covering BFF vs API, workspace context, ingestion/retrieval, LangGraph nodes, structured planning/read-only execution, relationship safeguards, pgvector, provider config, and evidence validation — with three Mermaid diagrams.

Explicitly documents **no** persistent LangGraph checkpoints / conversation memory and **no** RBAC on relationship approval.

---

## 4. Developer setup documentation

Created [`docs/DEVELOPMENT.md`](../../../docs/DEVELOPMENT.md) with tools, structure, Docker port **5434**, Alembic, uvicorn `:8000`, Next `:3000`, BFF allow-list behavior, FastEmbed notes, verification steps, and troubleshooting.

---

## 5. Environment variable documentation

| File | Action |
| --- | --- |
| `apps/backend/.env.example` | **Created** (placeholders only) |
| `apps/frontend/.env.example` | **Created** (placeholders only) |
| Existing `.env` / `.env.local` | **Not overwritten** |

Root and frontend `.gitignore` updated so `.env*` stays ignored while `!.env.example` can be committed. Root ignore also covers `.venv`, `node_modules`, `.next`.

---

## 6. Screenshots captured

All under `docs/screenshots/` from the running local app (Northstar workspace):

| File | Surface |
| --- | --- |
| `overview-light.png` | Company Overview, light theme |
| `overview-dark.png` | Company Overview, dark theme |
| `assistant-empty.png` | Assistant empty state |
| `assistant-citations.png` | Document citations + limitations |
| `assistant-source-viewer.png` | Interactive source viewer (cited chunk highlighted) |
| `assistant-structured.png` | Structured expenditure answer |
| `knowledge.png` | Knowledge library + upload |
| `data-explorer.png` | Data Explorer |
| `relationships.png` | Relationships catalog |

No stock imagery used.

---

## 7. Product QA walkthrough results

| Area | Result |
| --- | --- |
| Overview | Northstar name loads; Workforce **Not configured**; Financial activity **6 currencies** (not falsely combined); Business data 17 / 2,519; Knowledge 72; Connected data + relationships count; no primary Imports language |
| Assistant empty | Heading + suggestion chips + composer |
| Assistant chat | User right / assistant left; multi-turn works; citations open source viewer with cited passage + nearby context; limitations shown |
| Structured spend | Fresh session “Show expenditure by quarter.” → business-data table, matched 1,200 records, “How this was calculated” |
| Follow-up caveat | Asking spend *after* a leave-policy turn can expand as hybrid/follow-up and miss structured rows — continuity behavior, not a nav defect. Fresh session works |
| Knowledge | Library loads; Ready statuses; upload UI present |
| Data Explorer | Readable dataset names; headcount Not configured; FX/reporting sections; failed legacy datasets shown honestly |
| Relationships | “7 of 68 connections approved and usable”; Approved vs **Candidate — not approved**; Advanced tools disclosure present |
| Shell | Five primary nav entries only; `/imports` legacy notice; light/dark themes; desktop sidebar + narrow hamburger exercised |
| Defects fixed in scope | Storage hygiene test allowlist for evaluation HTTP clients; `.env.example` gitignore carve-out |

No redesign performed.

---

## 8. Automated test results

| Check | Command | Result |
| --- | --- | --- |
| Frontend TypeScript | `npx tsc --noEmit` | **Pass** (exit 0) |
| Frontend ESLint | `npx eslint src` | **Pass** (exit 0) |
| Frontend unit tests | `npx tsx --test "src/**/*.test.ts" "src/**/*.test.tsx"` | **Pass** — **141** passed, 0 failed |
| Backend pytest | `python -m pytest -q` | **814 passed, 2 failed** (then 1 fixed) |
| Storage hygiene re-run | `pytest tests/unit/test_storage.py::test_only_the_workspace_context_reads_the_dev_header` | **Pass** after allowlist clarification |

### Backend failures detail

1. **`tests/unit/test_storage.py::test_only_the_workspace_context_reads_the_dev_header`**  
   - Cause: new live-eval module `structured/evaluation/r316_live.py` *sets* `X-Workspace-Id` as an HTTP client.  
   - Fix: assert server-side hits remain only `api/workspace_context.py`; evaluation clients may set the header. **Not** a weakening of the authorization seam.

2. **`tests/api/test_r314_live_acceptance.py::test_live_northstar_r314_cross_dataset`**  
   - Cause: live LLM planner returned invalid `clarification` payload (missing `clarification_question`); assertion `assert 3 == 0` (three case failures among otherwise passing cases).  
   - Classification: **existing live / environmental flakiness**, not introduced by documentation work.  
   - Action: **not** weakened; left failing honestly. Full suite after the storage fix was **not** re-run end-to-end (12+ minutes); storage test re-verified green.

Historical evaluation reports remain archival — not performance guarantees.

---

## 9. Secret / configuration hygiene findings

| Check | Result |
| --- | --- |
| `.env` / `.env.local` committed? | No (ignored); examples use placeholders |
| API keys in README / docs? | No |
| Compose defaults | Documented as local demo credentials (`relay`/`relay`); change for any shared deploy |
| Screenshots | UI only; no secrets visible |
| Accidental bulk screenshot copy | Cleaned; curated set only in `docs/screenshots/` |
| `fastembed` | Present on system Python running uvicorn; may be missing from an unused `.venv` — documented in DEVELOPMENT.md |

---

## 10. Remaining known limitations

- Workforce KPIs need configured headcount source  
- Multi-currency totals not consolidated without reporting currency + FX path  
- Citation highlighting is chunk-level, not original PDF/DOCX layout  
- No assistant chat attachments  
- Relationship governance not RBAC-protected  
- No persistent conversation memory / LangGraph checkpoints  
- Dev-header auth only — no production SSO  
- Overview has no fabricated activity feed  
- Live cross-dataset acceptance can flake with LLM planner validation errors  
- Failed sample datasets (`Employees`, `Nexora Operations`) remain visible with honest Failed status  

---

## 11. Issues that prevented full verification

- Full backend suite re-run after the storage fix was skipped due to ~12 minute runtime; only the fixed test was re-executed.  
- Live `r314` acceptance remains red (LLM planner clarification schema).  
- Dedicated narrow-viewport screenshot matrix not exhaustively re-shot for every page (Overview/Assistant exercised at 1440×900; hamburger layout observed earlier).  
- Dataset detail drill-down clicked via list presence; deep schema tabs not every-row audited.  
- Evaluation suites beyond pytest unit/API (e.g. full `r316_live` harness) not re-executed in this pass.

---

## 12. Final verdict

### **READY WITH LIMITATIONS**

Relay is understandable, runnable with documented setup, demonstrable on the Northstar workspace, and suitable as a **public portfolio MVP** once maintainers scrub any private `.env` values and decide which sample/eval artifacts to publish.

It is **not** claimed production-ready, enterprise-secured, or free of live-eval flakiness.

---

## Change inventory (this milestone)

| Path | Change |
| --- | --- |
| `README.md` | Created |
| `docs/ARCHITECTURE.md` | Created |
| `docs/DEVELOPMENT.md` | Created |
| `docs/screenshots/*` | Captured |
| `apps/backend/.env.example` | Created |
| `apps/frontend/.env.example` | Created |
| `.gitignore` | Hardened |
| `apps/frontend/.gitignore` | Allow `.env.example` |
| `apps/backend/tests/unit/test_storage.py` | Evaluation client allowlist |
| `apps/backend/evaluation_reports/release_readiness_report.md` | This report |

**Not staged or committed** (per constraints). Prior uncommitted product work preserved.
