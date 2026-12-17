# Relay — Developer setup

This guide matches the current repository layout and verified local ports. Prefer it over ad-hoc commands from older evaluation notes.

## Required tools

| Tool | Notes |
| --- | --- |
| Docker Desktop | Runs `postgres` with pgvector |
| Python 3.12+ | Backend (`requires-python = ">=3.12"`) |
| Node.js 20+ | Frontend (development verified on Node 22) |
| npm | Ships with Node |
| Git | Source control |

Optional: an OpenAI or OpenRouter account for chat completions. Local embeddings via FastEmbed do not need an embedding API key.

## Repository structure

```text
relay/
  docker-compose.yml          # Postgres + pgvector on host port 5434
  README.md
  docs/
    ARCHITECTURE.md
    DEVELOPMENT.md
    screenshots/
  apps/
    frontend/                 # Next.js UI + BFF
    backend/                  # FastAPI + Alembic + tests
    data/                     # Sample knowledge bases (large fixtures)
```

## PostgreSQL and Docker

From the repository root:

```bash
docker compose up -d
```

| Setting | Value |
| --- | --- |
| Compose service | `postgres` |
| Image | `pgvector/pgvector:pg16` |
| Host port | **5434** → container `5432` |
| User / password / database | `relay` / `relay` / `relay` (Compose defaults; override only via your own Compose/env changes) |
| Volume | `relay_postgres` |

Connection string used by Alembic defaults and backend settings:

```text
postgresql+psycopg://relay:relay@localhost:5434/relay
```

Confirm the container is healthy with `docker compose ps` before migrating.

## Backend development

```bash
cd apps/backend
python -m venv .venv
```

Activate:

```powershell
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
```

```bash
# macOS / Linux
source .venv/bin/activate
```

Install:

```bash
pip install -e ".[dev]"
# Required when RAG_EMBEDDING_PROVIDER=local
pip install "fastembed>=0.6"
```

Configure environment:

```powershell
copy .env.example .env
```

Edit `.env` — at minimum `DATABASE_URL`, LLM provider + model + API key, and embedding provider/model/dimensions. See the README environment table and `.env.example`.

### Alembic migrations

From `apps/backend` with the venv active:

```bash
alembic upgrade head
```

Migrations live in `apps/backend/alembic/versions/` (`0001` … `0015_governed_relationships.py` at time of writing). `alembic.ini` defaults to the same localhost:5434 URL; `DATABASE_URL` in `.env` is what the running app uses via pydantic-settings.

### Start the API

```bash
python -m uvicorn relay.main:app --host 127.0.0.1 --port 8000
```

| Item | Value |
| --- | --- |
| Entry module | `relay.main:app` |
| Port | **8000** |
| OpenAPI | http://127.0.0.1:8000/docs |
| API prefix | `/api/v1` |

Routers: workspaces, imports, profiles, documents, datasets, relationships, assistant.

**Local embedding note:** the first local FastEmbed call downloads the model (for example `BAAI/bge-small-en-v1.5`). Dimensions in config must match the model (`384` for that small English model). Install `fastembed` into the **same** Python environment that runs uvicorn.

### Backend tests

```bash
pytest
```

Pytest is configured in `pyproject.toml` (`testpaths = ["tests"]`, `pythonpath = ["src"]`).

## Frontend development

```bash
cd apps/frontend
copy .env.example .env.local
npm install
npm run dev
```

| Item | Value |
| --- | --- |
| Dev server | http://localhost:3000 |
| Home | Redirects to `/overview` |
| BFF | `/api/relay/*` → `{RELAY_API_BASE}/api/v1/*` |
| Workspace header | BFF sets `X-Workspace-Id` from `RELAY_WORKSPACE_ID` |

`RELAY_WORKSPACE_ID` must be a real UUID that exists in the database. The sidebar display name (`Northstar Systems Group`) is a frontend constant for the demo workspace; Overview also loads the workspace name from the API when available.

### Frontend checks

```bash
npx tsc --noEmit
npx eslint src
# or: npm run lint

npx tsx --test "src/**/*.test.ts" "src/**/*.test.tsx"
```

There is currently no `test` or `typecheck` script in `package.json`; use the commands above.

## BFF routing and allow-list

Browser code calls `/api/relay/...`. The route handler in `src/app/api/relay/[...path]/route.ts`:

1. Rejects methods/paths that are not allow-listed.
2. Reads `RELAY_API_BASE`, `RELAY_WORKSPACE_ID`, and `RELAY_SERVICE_SECRET` on the server.
3. Forwards to FastAPI with `X-Workspace-Id`, `X-Relay-Service-Token`, and a 120s timeout.
4. Ignores browser `X-Workspace-Id`, `Authorization`, and `X-Relay-Service-Token` headers.

Do not expose the workspace header or service secret from client-side fetch helpers — go through the BFF. Direct server-component calls use the same server-side headers. On the public demo, set `RELAY_DEMO_MODE=true` on FastAPI so writes are rejected even if a caller has the service secret.

## Workspace configuration

Backend auth mode defaults to `dev_header`:

- Missing / invalid header → 401
- Unknown workspace UUID → 404
- Identity/membership mode is stubbed and returns 501 if `AUTH_MODE=identity`

Bootstrap a workspace through the workspaces API (see OpenAPI) before pointing `RELAY_WORKSPACE_ID` at it. Sample document and structured data under `apps/data` and `apps/backend/sample_data` can populate a demo workspace after ingestion.

## Verifying frontend ↔ backend communication

1. `docker compose ps` — Postgres up on 5434.
2. Open http://127.0.0.1:8000/docs — FastAPI responds.
3. Open http://localhost:3000/overview — company name and KPIs load (or clear configuration errors).
4. In browser DevTools → Network, Overview list calls should hit `/api/relay/documents`, `/api/relay/datasets`, etc., and return JSON (not 502).
5. Ask a short Assistant question; a 502 from the BFF usually means the backend is down or `RELAY_API_BASE` is wrong.

## Troubleshooting

| Symptom | Likely cause | What to try |
| --- | --- | --- |
| `connection refused` on 5434 | Compose not running / wrong port | `docker compose up -d`; confirm **5434**, not 5432 |
| Alembic fails to connect | URL host/port mismatch | Align `alembic.ini` / `DATABASE_URL` with Compose |
| Frontend 503 `workspace_not_configured` | Missing `RELAY_WORKSPACE_ID` | Set UUID in `.env.local` and restart `npm run dev` |
| Frontend 502 `network_error` | Backend down or bad `RELAY_API_BASE` | Start uvicorn; use `http://127.0.0.1:8000` |
| Embedding / knowledge errors with `local` | `fastembed` missing in the running interpreter | `pip install fastembed` in that environment |
| Dimension mismatch | Model dims ≠ `RAG_EMBEDDING_DIMENSIONS` | Match config to the model (384 for bge-small) |
| LLM 401 / credit errors | Missing or wrong provider key | Set `OPENAI_API_KEY` or `OPENROUTER_API_KEY` for `RAG_LLM_PROVIDER` |
| Empty Overview KPIs | Empty workspace or query limits | Confirm documents/datasets exist for that workspace id |
| Frontend tests cannot resolve `@/` | Wrong runner | Use `npx tsx --test` as above, not bare `node --test` |

## Scripts reference

| Location | Command |
| --- | --- |
| Repo root | `docker compose up -d` |
| `apps/backend` | `alembic upgrade head` |
| `apps/backend` | `python -m uvicorn relay.main:app --host 127.0.0.1 --port 8000` |
| `apps/backend` | `pytest` |
| `apps/frontend` | `npm run dev` / `npm run build` / `npm run lint` |
| `apps/frontend` | `npx tsc --noEmit` |
| `apps/frontend` | `npx tsx --test "src/**/*.test.ts" "src/**/*.test.tsx"` |

## Safety

- Do not commit `.env` or `.env.local`.
- Do not paste API keys into README screenshots or evaluation reports.
- Do not weaken SQL validation, relationship approval gates, or citation checks to “make demos easier.”
