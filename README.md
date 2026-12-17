# Relay — Enterprise AI Knowledge & Business Intelligence Assistant

Relay is a **workspace-scoped** MVP that unifies **document RAG** and **structured business intelligence** in one conversational assistant. Ask in natural language; Relay retrieves evidence from indexed company documents, runs governed read-only queries against ingested CSV/Excel datasets, or combines both—and returns answers with citations, limitations, and source context.

### The problem

Organizations typically keep policies, contracts, and SOPs in documents while operational truth lives in spreadsheets and exports. Teams switch tools, lose provenance, and either invent unsafe joins across datasets or leave business questions unanswered. Relay bridges those worlds so answers can cite a policy clause *and* a transaction total—without inventing joins or treating unapproved dataset links as safe.

### At a glance

| Capability | What you get |
| --- | --- |
| Document Q&A | Evidence-backed answers with citation markers and an interactive source viewer |
| Structured BI | Natural-language queries over ingested CSV/Excel, planned and executed as read-only SQL |
| Cross-dataset | Joins only through **approved, current, validated** relationships |
| Orchestration | LangGraph workflow for routing, retrieval, structured/hybrid paths, synthesis, and validation |
| Isolation | Workspace-scoped data access via a Next.js BFF that injects `X-Workspace-Id` |
| Exploration | Company Overview, Knowledge library, Data Explorer, and Relationships catalog |

This repository is a **portfolio / interview demonstration MVP**. It is **not production-ready** and does not claim enterprise SSO, RBAC, or durable conversation memory.

**Docs:** [Architecture](docs/ARCHITECTURE.md) · [Development setup](docs/DEVELOPMENT.md) · [Evaluation reports](apps/backend/evaluation_reports/)

---

## Product walkthrough

Screenshots are from the local Northstar Systems Group development workspace.

**1. Company Overview** — Workspace snapshot: knowledge coverage, business data, relationships, and honest gaps (e.g. workforce not configured, multi-currency activity not falsely consolidated).

![Company Overview](docs/screenshots/overview-light.png)

**2. Ask the Assistant** — Empty state with suggested prompts; conversation UI supports light and dark themes.

![Assistant empty state](docs/screenshots/assistant-empty.png)

**3. Document answers with citations** — Evidence-grounded responses, citation markers, and explicit limitations when coverage is incomplete.

![Assistant with document citations](docs/screenshots/assistant-citations.png)

**4. Interactive source viewer** — Open a citation to see the stored chunk text with the cited excerpt highlighted (chunk-level, not original PDF layout).

![Interactive source viewer](docs/screenshots/assistant-source-viewer.png)

**5. Structured business answers** — Natural-language spend and operational questions return tables, match counts, and calculation context from governed query plans.

![Structured expenditure answer](docs/screenshots/assistant-structured.png)

**6. Knowledge, data, and relationships** — Index documents, explore datasets and governance settings, and manage relationship candidates vs approved edges.

| Knowledge | Data Explorer | Relationships |
| --- | --- | --- |
| ![Knowledge library](docs/screenshots/knowledge.png) | ![Data Explorer](docs/screenshots/data-explorer.png) | ![Relationships catalog](docs/screenshots/relationships.png) |

<details>
<summary>Additional theme capture (Overview, dark)</summary>

![Company Overview dark theme](docs/screenshots/overview-dark.png)

</details>

---

## Core features

### Knowledge and RAG

- Upload and extract text from supported document formats (including PDF, DOCX, and Markdown where configured).
- Chunk documents and generate embeddings into PostgreSQL with **pgvector**.
- Workspace-scoped retrieval (vector mode by default; hybrid retrieval is configurable on the server).
- Evidence-grounded answers with citation markers tied to retrieved chunks.
- Citation validation so unsupported claims are constrained or limited rather than silently invented.
- Interactive **source viewer** that opens the stored chunk text and highlights the cited excerpt.

### Business intelligence

- Ingest CSV / XLSX structured datasets (including multi-sheet workbooks).
- Natural-language structured queries planned against a workspace catalog.
- Safe, parameterized, **read-only** SQL execution against validated plans.
- Currency and reporting-period handling, including honest multi-currency presentation when a reporting currency / FX path is not configured.
- Optional headcount-source configuration for workforce metrics.

### Relationship governance

- Relationship discovery between dataset columns (candidates are **not** auto-approved).
- Explicit **candidate** vs **approved** (and rejected / stale) states.
- Validation and revalidation of relationship edges.
- Cross-dataset execution only through **approved and validated** relationships—not candidate or stale edges.

### Unified Assistant

- Routes document, structured, hybrid, and clarification paths via a **LangGraph** workflow.
- Follow-up question expansion from short-lived conversation context in the request (not durable server-side memory).
- Evidence packing, synthesis, and answer validation before the response is returned.
- Surfaces limitations when evidence or configuration is incomplete.

### Product experience

- **Company Overview** dashboard composed from real workspace APIs.
- **Knowledge** library for indexed documents.
- **Data Explorer** for datasets, schemas, and governance settings.
- **Relationships** catalog with advanced controls behind an existing disclosure.
- Responsive conversational UI with light and dark themes.
- Legacy **Imports** workflow remains reachable by URL for older spreadsheet import jobs, but is **not** part of the primary navigation.

---

## Architecture overview

```text
Browser → Next.js (App Router UI)
       → Next.js BFF (/api/relay/*)
       → FastAPI (/api/v1/*)
       → PostgreSQL + pgvector
```

- **Frontend (`apps/frontend`)** — Next.js UI for Overview, Assistant, Knowledge, Data Explorer, and Relationships.
- **BFF** — Server-side route handlers under `/api/relay/[...path]` inject the configured workspace header and forward allow-listed methods/paths to the backend. Browser clients do not call FastAPI with trusted workspace credentials.
- **Backend (`apps/backend`)** — FastAPI services for documents, datasets, relationships, imports/profiles, workspaces, and the assistant.
- **Persistence** — PostgreSQL 16 with the pgvector extension (Docker Compose maps host port **5434** → container `5432`).
- **Embeddings** — Configurable provider (`openai`, `openrouter`, or **local FastEmbed**). Local setups commonly use `BAAI/bge-small-en-v1.5` (384 dimensions).
- **LLM** — OpenAI-compatible chat completions via OpenAI or OpenRouter (`RAG_LLM_*` settings).
- **Assistant orchestration** — LangGraph nodes: load context → route → documents / structured / cross-dataset / hybrid / clarify → validate evidence → synthesize → validate answer.
- **Workspace isolation** — Backend `dev_header` auth resolves `X-Workspace-Id` against an existing workspace row. Identity/membership SSO is not wired.

See **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** for deeper detail and **[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)** for local setup.

### Architecture diagram

```mermaid
flowchart LR
  User[User] --> UI[Next.js frontend]
  UI --> BFF[Next.js BFF<br/>/api/relay]
  BFF -->|X-Workspace-Id| API[FastAPI backend<br/>/api/v1]
  API --> Know[Knowledge ingestion<br/>and retrieval]
  API --> Asst[LangGraph assistant<br/>orchestration]
  API --> Struct[Structured-data<br/>services]
  API --> Rel[Relationship<br/>governance]
  Know --> DB[(PostgreSQL<br/>+ pgvector)]
  Struct --> DB
  Rel --> DB
  Asst --> Know
  Asst --> Struct
  Asst --> Rel
  Know --> Emb[Local FastEmbed<br/>or remote embeddings]
  Asst --> LLM[OpenAI-compatible<br/>LLM provider]
  Struct --> LLM
```

---

## Technology stack

| Layer | Technology | Version (verified) |
| --- | --- | --- |
| Frontend framework | Next.js (App Router) | 16.5.1 |
| UI | React | 19.3.1 |
| Styling | Tailwind CSS | 4.3.3 |
| Language (frontend) | TypeScript | 5.9.3 (toolchain) |
| Backend framework | FastAPI | 0.165.0 |
| ASGI server | Uvicorn | 0.54.0 |
| ORM / migrations | SQLAlchemy / Alembic | 2.1.9 / 1.20.1 |
| Database | PostgreSQL + pgvector | Postgres 16 (`pgvector/pgvector:pg16`) |
| Orchestration | LangGraph | 1.3.3 |
| Embeddings | FastEmbed (local) / OpenAI-compatible APIs | fastembed 0.9.1 when installed |
| LLM client | OpenAI Python SDK | 3.55.1 |
| Python | CPython | ≥ 3.12 (project requires) |

---

## Local setup

Full Windows-friendly and macOS/Linux notes live in **[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)**. Condensed path:

### Prerequisites

- Docker Desktop (for PostgreSQL + pgvector)
- Python **3.12+**
- Node.js **20+** (Node 22 used in development)
- An OpenAI or OpenRouter API key for chat completions (embeddings may be local)

### 1. Clone

```bash
git clone <your-fork-or-remote-url> relay
cd relay
```

### 2. Start the database

```bash
docker compose up -d
```

Postgres listens on **localhost:5434** (user/db `relay` — see Compose file / `.env.example`).

### 3. Backend

```bash
cd apps/backend
python -m venv .venv

# Windows PowerShell
.\.venv\Scripts\Activate.ps1

# macOS / Linux
# source .venv/bin/activate

pip install -e ".[dev]"
# Local embeddings also need: pip install "fastembed>=0.6"

copy .env.example .env   # Windows
# cp .env.example .env   # macOS / Linux
# Edit .env — set DATABASE_URL, LLM provider key, embedding settings
```

```bash
alembic upgrade head
python -m uvicorn relay.main:app --host 127.0.0.1 --port 8000
```

API docs: http://127.0.0.1:8000/docs

### 4. Frontend

```bash
cd apps/frontend
copy .env.example .env.local   # Windows
# cp .env.example .env.local   # macOS / Linux
# Set RELAY_API_BASE and RELAY_WORKSPACE_ID (UUID of an existing workspace)

npm install
npm run dev
```

App: http://localhost:3000 (home redirects to `/overview`)

### 5. Tests (smoke)

```bash
# Backend — from apps/backend with venv active
pytest

# Frontend — from apps/frontend
npx tsc --noEmit
npx eslint src
npx tsx --test "src/**/*.test.ts" "src/**/*.test.tsx"
```

---

## Environment variables

Create local env files from the examples. **Never commit real secrets.**

| Variable | Application | Required | Description |
| --- | --- | --- | --- |
| `DATABASE_URL` | Backend | Yes | SQLAlchemy URL, e.g. `postgresql+psycopg://relay:relay@localhost:5434/relay` |
| `OPENAI_API_KEY` | Backend | If using OpenAI | API key for OpenAI chat/embeddings |
| `OPENROUTER_API_KEY` | Backend | If using OpenRouter | API key for OpenRouter |
| `RAG_LLM_PROVIDER` | Backend | Yes | `openai` or `openrouter` |
| `RAG_LLM_MODEL` | Backend | Yes | Chat model id for the chosen provider |
| `RAG_LLM_BASE_URL` | Backend | No | Optional OpenAI-compatible base URL override |
| `RAG_EMBEDDING_PROVIDER` | Backend | Yes | `openai`, `openrouter`, or `local` |
| `RAG_EMBEDDING_MODEL` | Backend | Yes | Embedding model id (e.g. `BAAI/bge-small-en-v1.5` for local) |
| `RAG_EMBEDDING_DIMENSIONS` | Backend | Yes | Must match the model (e.g. `384` for bge-small) |
| `RAG_EMBEDDING_VERSION` | Backend | No | Embedding space version label |
| `RAG_RETRIEVAL_MODE` | Backend | No | `vector` (default) or `hybrid` |
| `RAG_TOP_K` / `RAG_MIN_SIMILARITY` | Backend | No | Retrieval knobs |
| `AUTH_MODE` | Backend | No | `dev_header` (default). Identity mode is not implemented |
| `RELAY_SERVICE_SECRET` | Backend and frontend | On public deploy | Shared server-side secret. FastAPI expects `X-Relay-Service-Token`. Not a `NEXT_PUBLIC_` variable |
| `RELAY_DEMO_MODE` | Backend and frontend | On public deploy | `true` blocks writes, uploads, imports, and workspace changes. Read-only queries stay available |
| `RELAY_WORKSPACE_ID` | Backend and frontend | Frontend yes; backend on public deploy | Workspace the BFF sends. When set on FastAPI, a different `X-Workspace-Id` is rejected |
| `RELAY_API_BASE` | Frontend | Yes | Backend origin, default `http://127.0.0.1:8000` |

Placeholder files: [`apps/backend/.env.example`](apps/backend/.env.example), [`apps/frontend/.env.example`](apps/frontend/.env.example).

---

## Testing and evaluation

| Check | Command | Notes |
| --- | --- | --- |
| Backend unit / API tests | `pytest` from `apps/backend` | Uses `pyproject.toml` pytest config |
| Frontend TypeScript | `npx tsc --noEmit` | No separate `typecheck` script |
| Frontend ESLint | `npx eslint src` or `npm run lint` | `lint` runs `eslint` |
| Frontend unit tests | `npx tsx --test "src/**/*.test.ts" "src/**/*.test.tsx"` | Node's test runner via `tsx` |
| Historical eval reports | `apps/backend/evaluation_reports/` | Results from specific runs — **not** guarantees of future performance |

Final backend verification (2026-12-15) is **PASS WITH LIMITATIONS**: targeted suites and r314 live acceptance passed after a governance fix; the full suite reported **816 passed** with one **order-dependent / intermittent** failure (`tests/api/test_assistant_query.py::test_unified_query_document_only`, which passes in isolation). Do not treat the entire suite as unconditionally green.

Live evaluation harnesses under `apps/backend/src/relay/structured/evaluation/` may require a populated workspace, LLM access, and operator judgment; prefer unit tests for day-to-day verification.

---

## Known limitations

- Conversation context is **client-carried / request-scoped** — there is **no persistent conversation memory** or LangGraph checkpoint store.
- Cross-dataset joins require **approved, current, safe** relationships; candidate and stale edges are not executable.
- FX / multi-currency figures are **indicative** when presented; they are **not** accounting or settlement values. Totals are not consolidated without reporting-currency and FX configuration.
- Headcount / workforce questions require an appropriate **configured** headcount source in Data Explorer.
- Citation highlighting is **chunk-level** (stored text), not original-layout PDF/DOCX annotation.
- Assistant **attachments** in chat are not implemented (upload via Knowledge / Data Explorer instead).
- Relationship governance controls are **not RBAC-protected**; advanced actions are disclosure-gated only.
- Auth is development workspace-header based — **no production SSO** or full enterprise authorization.
- Overview activity feeds depend on available backend list APIs; there is no fabricated timeline.
- Legacy Imports routes remain for older jobs but are omitted from primary navigation.
- Backend verification is **PASS WITH LIMITATIONS**; one known intermittent full-suite failure remains (`test_unified_query_document_only`).

Intentional safeguards (read-only SQL, unapproved relationships not executable, citation validation) are product constraints, not defects.

---

## Future development

Plausible directions (not committed, not scheduled):

- Persistent conversation history and memory
- Richer original-document viewing
- More configurable reporting and FX workflows
- Enterprise authentication and authorization
- Expanded operational insights on Overview

---

## Documentation

| Doc | Purpose |
| --- | --- |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | System design in depth |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | Setup, ports, troubleshooting |
| [apps/backend/evaluation_reports/](apps/backend/evaluation_reports/) | Historical MVP / milestone reports |

---

## License / portfolio note

Relay is shared as an engineering portfolio project. Treat credentials, workspace data, and evaluation fixtures as private unless you intentionally publish sanitized sample data.
