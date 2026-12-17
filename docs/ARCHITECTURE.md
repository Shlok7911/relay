# Relay — Architecture

This document describes the **implemented** architecture of the Relay MVP. It is not a product roadmap. Features that are stubbed or absent are called out explicitly.

## 1. System overview

Relay is a monorepo with three primary surfaces:

| Path | Role |
| --- | --- |
| `apps/frontend` | Next.js App Router UI and server-side BFF |
| `apps/backend` | FastAPI domain services, LangGraph assistant, ingestion |
| `docker-compose.yml` | PostgreSQL 16 + pgvector |

The browser never talks directly to FastAPI with a trusted workspace credential for product flows. The Next.js BFF injects `X-Workspace-Id` from server env and proxies allow-listed `/api/v1` routes.

```mermaid
flowchart TB
  subgraph Client
    Browser[Browser UI]
  end
  subgraph Frontend["apps/frontend"]
    Pages[App Router pages]
    BFF["BFF /api/relay/*"]
  end
  subgraph Backend["apps/backend"]
    API[FastAPI /api/v1]
    KG[Knowledge pipeline]
    LG[LangGraph assistant]
    SD[Structured query services]
    RG[Relationship governance]
  end
  subgraph Data
    PG[(PostgreSQL + pgvector)]
  end
  subgraph External
    LLM[OpenAI-compatible LLM]
    Emb[FastEmbed local or remote embeddings]
  end
  Browser --> Pages
  Pages --> BFF
  BFF -->|X-Workspace-Id| API
  API --> KG
  API --> LG
  API --> SD
  API --> RG
  KG --> PG
  SD --> PG
  RG --> PG
  LG --> KG
  LG --> SD
  LG --> RG
  KG --> Emb
  LG --> LLM
  SD --> LLM
```

## 2. Frontend and BFF responsibilities

### UI

Primary navigation (`NAV_ITEMS`):

1. Overview — `/overview`
2. Assistant — `/assistant`
3. Knowledge — `/knowledge`
4. Data Explorer — `/data`
5. Relationships — `/relationships`

Legacy Imports (`/imports…`) and Settings (`/settings`) remain reachable by URL but are **not** primary nav entries.

Server components compose Overview and library pages by calling the BFF (or server helpers that use the same config). Client components drive the Assistant chat transcript, source viewer, and interactive boards.

### BFF

`apps/frontend/src/app/api/relay/[...path]/route.ts`:

- Allow-lists HTTP method + path patterns (documents, datasets, relationships, assistant, imports, etc.).
- Reads `RELAY_API_BASE` and `RELAY_WORKSPACE_ID` via `readRelayConfig()`.
- Sets `X-Workspace-Id` on the upstream request.
- Returns structured JSON errors for misconfiguration (503) or upstream network failure (502).

This separation keeps workspace identity out of the browser as a trusted authorization token.

## 3. Backend API structure

Entry point: `relay.main:create_app()` → `uvicorn relay.main:app`.

Routers under `/api/v1`:

| Router | Concerns |
| --- | --- |
| `workspaces` | Workspace metadata |
| `documents` | Knowledge upload, list, chunks, delete |
| `datasets` | Structured ingest, catalog, query, FX / headcount governance |
| `relationships` | Discover, list, approve/reject, revalidate, graph |
| `assistant` | Unified query / questions |
| `imports` / `profiles` | Legacy spreadsheet import and mapping-assist flows |

Shared error type: `APIError` with stable `code` / `message` payloads.

## 4. Workspace isolation and request context

`relay.api.workspace_context.require_workspace` is the **only** place that reads the client workspace header.

- Default `AUTH_MODE=dev_header`: validate `X-Workspace-Id` as a UUID and require a matching `Workspace` row. The header is context, not a credential.
- When `RELAY_SERVICE_SECRET` is set, `/api` requests must send the same value in `X-Relay-Service-Token`. Comparison is constant-time. The Vercel BFF attaches it server-side and does not accept it from the browser.
- When `RELAY_WORKSPACE_ID` is set on the backend, the header must match that workspace.
- `RELAY_DEMO_MODE=true` allows reads and read-only assistant/dataset queries, and rejects writes, uploads, imports, and workspace changes. `/docs`, `/redoc`, and `/openapi.json` are disabled when demo mode or the service secret is set.
- `AUTH_MODE=identity`: not wired; dependency refuses with `identity_not_implemented`.
- Route handlers accept `WorkspaceContext` and scope queries by `workspace_id`.

There is no multi-tenant RBAC on relationship approval or dataset mutation beyond workspace scoping.

## 5. Document ingestion lifecycle

```mermaid
flowchart LR
  Upload[Upload file] --> Extract[Extract text]
  Extract --> Chunk[Chunk with overlap]
  Chunk --> Embed[Embed batches]
  Embed --> Store[Store document + chunks<br/>+ vectors in Postgres]
  Store --> Ready[status ready]
  Extract -->|failure| Failed[status failed]
```

Implemented in `relay.knowledge` (`pipeline`, `extract`, `chunk`, `embeddings`, `spaces`, …):

1. Accept upload within configured size limits.
2. Extract text (PDF / DOCX / text formats as supported by extractors).
3. Split with configured `rag_chunk_size` / `rag_chunk_overlap`.
4. Embed via the configured provider into a workspace embedding space.
5. Persist document metadata, chunks, and vectors; mark ready or failed.

## 6. Chunking and embedding generation

- Chunking uses LangChain text splitters with operator settings from `Settings`.
- Embedding providers: OpenAI-compatible remote APIs **or** in-process **FastEmbed** (`LocalEmbeddingProvider`).
- Dimensions and model id must agree with the stored embedding space; mismatches are configuration errors (not silently hashed).
- Local mode does not call an embedding HTTP API after the model is available on disk.

## 7. Retrieval and citation generation

- Retrieval (`relay.knowledge.retrieve`) is workspace-scoped against pgvector (and optional hybrid lexical fusion when `RAG_RETRIEVAL_MODE=hybrid`).
- Operator knobs: `rag_top_k`, `rag_min_similarity`, candidate pool / RRF weights for hybrid.
- Citations reference document and chunk ids with excerpts; the Assistant UI source viewer highlights the **stored chunk text**, not original PDF coordinates.
- Grounding / validation paths reject or limit answers when evidence is insufficient.

## 8. LangGraph assistant workflow

Compiled in `relay.assistant.graph.workflow.build_conversation_graph()`.

```mermaid
flowchart TD
  START([START]) --> load_context
  load_context --> route
  route -->|documents| documents
  route -->|structured| structured
  route -->|cross_dataset| cross_dataset
  route -->|hybrid| hybrid
  route -->|clarify| clarify
  documents --> validate_evidence
  structured --> validate_evidence
  cross_dataset --> validate_evidence
  hybrid --> validate_evidence
  clarify --> validate_evidence
  validate_evidence --> synthesize
  synthesize --> validate_answer
  validate_answer --> END([END])
```

Important properties of the **implemented** graph:

- Nodes call existing router, retrieval, structured-query, and synthesis services; the graph orders work and records the path.
- It does **not** invent SQL, auto-approve relationships, or create evidence.
- Conversation context is resolved from the incoming request payload (`load_context` / follow-up expansion). There is **no** persistent LangGraph checkpoint store and **no** durable chat history service.
- After capability execution, evidence is validated, an answer is synthesized, then the answer is validated again before return.

## 9. Structured-data ingestion

`relay.structured` pipeline + dataset routes:

- Accept CSV/XLSX uploads (multi-sheet workbooks supported).
- Profile schemas, store versions/tables/records, surface issues.
- Workspace governance settings include reporting currency, FX coverage, and optional headcount source selection.

Sample operational workbooks live under `apps/backend/sample_data/`.

## 10. Natural-language query planning and validation

Flow (simplified):

1. Load workspace catalog (`catalog_loader` / `catalog`).
2. Plan a structured query (LLM planner and/or specialized intelligence paths such as expenditure).
3. Validate the plan against catalog types, allowed operations, and policy (`validate` / plan models).
4. Compile to parameterized SQLAlchemy Core SELECT statements (`compiler`).

Invalid plans never reach the executor.

## 11. Read-only SQL execution

`relay.structured.query.executor` runs validated plans inside a **read-only** PostgreSQL transaction path.

- Plans are parameterized; execution is not free-form user SQL.
- Timeouts and row limits constrain runaway queries.
- Answer shaping may include FX notes, limitations, and structured rows for the UI.

## 12. Relationship discovery, approval, and execution safeguards

Governed relationships (`relay.structured.relationships`):

| State | Meaning |
| --- | --- |
| Candidate | Discovered or proposed; **not executable** for cross-dataset answers |
| Approved | Operator-approved and validated for use |
| Rejected / stale | Not used; stale edges can be revalidated |

Safeguards observed in code and product UI:

- High-confidence discovery does **not** auto-approve (`relationship_auto_approve` defaults false).
- Cross-dataset question paths require approved, validated edges.
- Advanced approve/reject controls are behind a disclosure in the Relationships UI — **not** RBAC.
- Cap on edges and coverage thresholds are operator settings.

## 13. Database and pgvector persistence

- SQLAlchemy models cover workspaces, knowledge documents/chunks, structured datasets, FX, governed relationships, and legacy import artifacts.
- Alembic migrations `0001`–`0015` evolve schema through knowledge embedding spaces, structured datasets, FX, and governed relationships.
- pgvector stores embedding vectors for retrieval; embedding space metadata keeps provider/model/dimension alignment.

## 14. LLM and embedding provider configuration

Centralized in `relay.core.config.Settings` (env file `.env`):

| Concern | Settings |
| --- | --- |
| Chat LLM | `rag_llm_provider`, `rag_llm_model`, `rag_llm_base_url`, API keys |
| Embeddings | `embedding_provider` / `RAG_EMBEDDING_*`, dimensions, version |
| Pacing | `llm_min_interval_seconds`, retry budget / backoff |
| Auth | `auth_mode` |

OpenAI and OpenRouter both use the OpenAI SDK-compatible client interface. Local embeddings use FastEmbed in-process.

## 15. Error handling and evidence validation

- HTTP layer: `APIError` → consistent JSON `detail.code` / `detail.message`.
- Knowledge: configuration and provider failures surface as typed knowledge errors (missing keys, wrong vector width, unavailable provider).
- Assistant: evidence packing, conflict classification, coverage/limitation policies, and answer validation reduce unsupported claims.
- Structured answers expose limitations (for example multi-currency without reporting currency) rather than inventing a single total.

When evidence is insufficient, the product prefers an explicit insufficient/partial state over a fluent hallucination.

---

## Explicitly not implemented

- Persistent conversation memory / LangGraph checkpoints
- Production SSO / membership-based identity adapter (stub only)
- RBAC on relationship governance
- Assistant chat file attachments
- Original-layout PDF/DOCX citation overlays
- Guaranteed consolidated multi-currency reporting without FX configuration

Treat evaluation reports under `apps/backend/evaluation_reports/` as historical run records, not architectural contracts.
