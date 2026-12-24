# FlowForge — Visual Workflow Automation Engine

[![CI](https://github.com/JunaidWarraich1/flowforge/actions/workflows/ci.yml/badge.svg)](https://github.com/JunaidWarraich1/flowforge/actions)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-blue.svg)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.141+-009688.svg)](https://fastapi.tiangolo.com)
[![React 18](https://img.shields.io/badge/React-18-61DAFB.svg)](https://react.dev)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.5+-3178C6.svg)](https://www.typescriptlang.org/)

**FlowForge** is an asynchronous visual workflow automation platform with real-time WebSocket node telemetry and deterministic DAG execution. Built with **FastAPI**, **SQLAlchemy 2.0**, **Alembic**, **React 18**, and **React Flow (`@xyflow/react` v12)**.

---

## Architecture Overview

FlowForge validates canvas graphs as **Directed Acyclic Graphs (DAGs)** using Kahn's algorithm, stores workflow definitions and execution logs via async SQLAlchemy 2.0, and executes runs in-process as `asyncio` tasks while streaming step updates over WebSockets.

```
┌────────────────────────────────────────────────────────────────────────┐
│                        React 18 Visual Canvas                          │
│        (React Flow v12 + Custom Nodes + Monaco Editor + Zustand)       │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │ HTTP / WebSocket
                                    ▼
┌────────────────────────────────────────────────────────────────────────┐
│                          FastAPI Gateway                               │
│     (Access JWT Auth, Role-Scoped Queries, Pydantic v2 Contracts)      │
└──────────────┬──────────────────────────────────────────┬──────────────┘
               │                                          │
               ▼                                          ▼
┌───────────────────────────────┐          ┌─────────────────────────────┐
│       DAG Execution Engine    │          │      Relational Datastore   │
│  - Kahn TopoSort & Branching  │          │  - Alembic Migrations       │
│  - In-Process Async Runner    │          │  - JSON/JSONB Graph Storage │
│  - Node Handlers & SSRF Guard │          │  - Execution & Step Audit   │
│  - WebSocket Status Broadcast │          │  - User-Scoped Data Filters │
└───────────────────────────────┘          └─────────────────────────────┘
```

---

## Key Engineering Highlights

### 1. DAG Execution Engine & Controls
- **Cycle Detection & Topological Sort:** Kahn's algorithm validates acyclicity and computes execution order before running nodes.
- **Conditional Branching:** Condition nodes evaluate expressions (`eq`, `neq`, `gt`, `lt`, `gte`, `lte`, `contains`, `exists`, `not_exists`) and activate `true` or `false` handles, marking deactivated downstream paths as `skipped`.
- **Safe Cancellation & Timeouts:** The cancel endpoint stops the running task first (even in the middle of an HTTP request or a delay) and only then marks the run `cancelled`; if the task has not stopped after 10 seconds it returns `409` and leaves the status unchanged. The executor also checks cancellation before each node and uses a single conditional `UPDATE` in `_finish_execution()` so terminal states (`completed`, `failed`, `cancelled`) are never overwritten. Executions exceeding `EXECUTION_TIMEOUT_SECONDS` (default `300s`) mark running node rows `failed` and terminate cleanly.
- **Execution & Graph Limits:** Graph payloads are capped at **100 nodes** and **300 edges** (`422`). Active runs are capped via `MAX_ACTIVE_EXECUTIONS_PER_USER` (default `5`) and `MAX_CONCURRENT_EXECUTIONS` (default `20`), returning `429` when exceeded (stale rows older than `2 * EXECUTION_TIMEOUT_SECONDS` are ignored).
- **Graph Validation:** Saving or running a workflow with a malformed node or edge, a repeated id, or an edge to a missing node returns `422`.
- **Output Limits:** A node's output is capped at **5,000,000** (items plus string characters) and a whole run at **20,000,000**, and a `{...}` template cannot expand past 5,000,000 characters. A run that goes over fails.
- **Run Snapshots:** Each execution stores a copy of the workflow graph taken when it is triggered (`executions.graph_snapshot`), so editing a workflow afterwards does not change a pending or running run. Runs created before migration `0002` have no snapshot and use the current graph.
- **Restricted Code Node (Off by Default):** Disabled unless `ENABLE_CODE_NODE=true`. When enabled, scripts run in a worker thread under a pure-Python **restricted AST interpreter** (no `eval`/`exec`, no `import`, no `def`/`class`/`lambda`/`with`, no `_`-prefixed identifiers, no `str % ...`, and no attribute reads outside explicit container/string methods) with hard bounds on steps (`10,000`), nesting depth (`50`), integer size (`4,096` bits / `1,000` string digits), strings (`100,000` chars), collections (`100,000` items), exponents/shifts (`1,000`), and timeouts (`30s` max). The size of the final result is also capped (`1,000,000` values, counted through shared references, so `a = [a, a]` loops cannot build a huge result from a tiny object). **It is not an OS-level sandbox and should not be enabled for untrusted users.**

### 2. HTTP Request SSRF Protection
- **Public `http`/`https` Only:** Rejects non-HTTP schemes, unresolvable hosts, and non-public IP targets (private, loopback, link-local/cloud metadata, CGNAT, reserved, multicast, unspecified, and NAT64 IPv6 `64:ff9b::/96`).
- **Manual Redirect Handling:** Follows up to **5 redirects**, checking DNS resolution on every hop, stripping `Authorization` and `Cookie` headers on cross-origin redirects, and converting `POST` to `GET` on `301`/`302`/`303`.
- **Response & Timeout Caps:** Caps response bodies at **1 MB (`1,000,000` bytes)** while streaming and caps request timeouts at **30 seconds**.

### 3. Security, Configuration & Migrations
- **Strict Auth & Role Isolation:** Public `/api/v1/auth/register` always assigns the `user` role. API routes and WebSocket connections require an `access` JWT (`refresh` tokens are rejected). Users only access their own workflows, executions, and dashboard metrics (admins can view all).
- **Strict CORS:** Only origins listed in `BACKEND_CORS_ORIGINS` receive CORS headers; there is no wildcard or regex fallback (covered by `tests/test_cors.py`).
- **Input Limits:** Passwords are limited to **72 bytes** (bcrypt only reads that much, and accented letters or emoji take 2 to 4 bytes each); longer passwords are rejected at registration (`422`) and never match at login (`401`). Workflow names are limited to 200 characters and descriptions to 5,000, on both create and update (`422`). Any request body over `MAX_REQUEST_BODY_BYTES` (default 1 MB) is refused with `413` before it is stored. Registering the same email twice, even at the same moment, returns `400`.
- **Required Configuration:** `JWT_SECRET_KEY` (minimum 32 characters, cannot start with `change-me`) and `DATABASE_URL` have no defaults and must be configured explicitly via environment variables or `.env`.
- **Alembic Migrations:** Schema creation and upgrades are managed solely via Alembic (`alembic upgrade head`); application startup never runs `create_all`.

### 4. Visual Canvas Frontend
- **Dark Theme:** Custom carbon/gold palette (`#0b0b0c` background, `#d4af37` gold primary, `#f59e0b` amber accent) with React Flow v12, Framer Motion animations, and an integrated Monaco Editor for the Code node.

---

## Supported Node Ecosystem

| Node Type | Category | Capability & Limits |
|---|---|---|
| **Trigger** | Ingress | Workflow entry point forwarding initial execution `input_data`. |
| **HTTP Request** | Integration | Outbound `GET`/`POST`/`PUT`/`DELETE`/`PATCH` with `{$.path}` interpolation, SSRF checks, max `5` redirects, `1 MB` response cap, `30s` timeout cap. |
| **Transform** | Data Processing | Maps and restructures nested payload fields across upstream node outputs. |
| **Condition** | Logic Branching | Evaluates `eq`, `neq`, `gt`, `lt`, `gte`, `lte`, `contains`, `exists`, `not_exists` and routes down `true`/`false` handles. |
| **Delay** | Control Flow | Non-blocking `asyncio.sleep` pause, clamped to `0`–`300` seconds. |
| **Code** | Scripting | Off by default (`ENABLE_CODE_NODE=false`). Restricted AST-based Python subset with resource/step/time bounds; not an OS sandbox. |
| **Log** | Utility | Interpolates `{$.path}` templates and records `info`/`warning`/`error` messages. |

---

## Configuration & Environment Variables

See [`.env.example`](.env.example) and [`backend/.env.example`](backend/.env.example).

| Variable | Required | Default | Notes |
|---|---|---|---|
| `DATABASE_URL` | Yes | — | Async SQLAlchemy URL (`postgresql+asyncpg://...` or `sqlite+aiosqlite:///...`). |
| `JWT_SECRET_KEY` | Yes | — | At least 32 characters; cannot start with `change-me`. |
| `JWT_ALGORITHM` | No | `HS256` | JWT signing algorithm. |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | No | `30` | Access token lifetime in minutes. |
| `REFRESH_TOKEN_EXPIRE_DAYS` | No | `7` | Refresh token lifetime in days. |
| `APP_NAME` | No | `FlowForge` | FastAPI application title. |
| `ENVIRONMENT` | No | `development` | Environment label returned by `/health`. |
| `BACKEND_CORS_ORIGINS` | No | `["http://localhost:5173","http://localhost:3000"]` | JSON array or comma-separated allowed origins. **Only these origins are allowed.** In production set it to your frontend URL (for example `["https://your-frontend.vercel.app"]`), or the browser will block API calls. |
| `ENABLE_CODE_NODE` | No | `false` | Enables the restricted AST `code` node when `true`. Keep `false` for untrusted users. |
| `MAX_CONCURRENT_EXECUTIONS` | No | `20` | Global limit on active (`pending`/`running`) executions (`>= 1`). |
| `MAX_ACTIVE_EXECUTIONS_PER_USER` | No | `5` | Per-user limit on active executions (`>= 1`). |
| `EXECUTION_TIMEOUT_SECONDS` | No | `300` | Maximum duration for a single workflow execution (`>= 1`). |
| `LOGIN_MAX_ATTEMPTS` | No | `5` | Failed logins allowed per email and client address before `429` (`>= 1`). |
| `LOGIN_WINDOW_SECONDS` | No | `300` | Time window for that limit, in seconds (`>= 1`). |
| `MAX_REQUEST_BODY_BYTES` | No | `1000000` | Largest request body the API accepts (`>= 1024`); bigger requests get `413`. |
| `VITE_API_URL` | For deployments | `http://localhost:8000` | Frontend API base URL, read when the frontend is built. The WebSocket address is derived from it. **Set it in your hosting settings (for example Vercel) before building**, or the site will try to reach `localhost`. |

---

## Directory Structure

```
flowforge/
├── .github/workflows/ci.yml     # CI: backend lint, tests (SQLite, PostgreSQL), frontend build, docker build
├── backend/
│   ├── alembic/                 # Alembic migrations (0001_initial_schema.py, 0002_add_execution_graph_snapshot.py)
│   ├── app/
│   │   ├── api/                 # v1 routers & dependencies (auth, workflows, executions, dashboard, ws)
│   │   ├── core/                # pydantic-settings config & JWT/bcrypt security
│   │   ├── db/                  # Async engine, session factory, DeclarativeBase
│   │   ├── models/              # SQLAlchemy 2.0 models (User, Workflow, Execution, NodeExecution)
│   │   ├── schemas/             # Pydantic v2 request/response contracts & graph size limits
│   │   ├── services/engine/     # DAG graph, executor, runner, and node handlers
│   │   └── main.py              # FastAPI app factory & lifespan
│   ├── tests/                   # Pytest suite (247 tests, in-memory SQLite or PostgreSQL + offline fake DNS/HTTP)
│   ├── .env.example             # Backend environment template
│   ├── alembic.ini              # Alembic configuration
│   ├── Dockerfile               # Multi-stage Python 3.11 build (runs alembic upgrade head)
│   ├── main.py                  # Vercel ASGI entry point (imports app from app.main)
│   ├── pytest.ini               # Pytest configuration
│   ├── requirements.txt         # Pinned (==) production backend dependencies
│   ├── requirements-test.txt    # Pinned (==) test/lint dependencies
│   └── ruff.toml                # Ruff lint & format rules
├── frontend/
│   ├── src/
│   │   ├── api/                 # Axios API clients with JWT refresh interceptor
│   │   ├── components/
│   │   │   ├── canvas/          # React Flow canvas, node palette, config panel, execution overlay
│   │   │   ├── nodes/           # 7 custom workflow node components + BaseNode
│   │   │   ├── layout/          # AppLayout, Sidebar, TopBar
│   │   │   └── ui/              # Reusable UI components
│   │   ├── hooks/               # Auth & execution WebSocket hooks
│   │   ├── pages/               # Login, Register, Dashboard, Workflows, Editor, Executions, Settings
│   │   ├── stores/              # Zustand state stores
│   │   └── styles/              # Tailwind CSS & custom canvas styles
│   ├── Dockerfile               # Node 20 build + Nginx Alpine
│   ├── nginx.conf               # SPA routing & /api/ reverse proxy
│   └── package.json
├── .env.example                 # Root environment template (Docker Compose + Vite)
├── ARCHITECTURE.md              # Architecture & API contract
├── docker-compose.yml           # Local Postgres 16 + backend + frontend stack
└── README.md
```

---

## Database Migrations

- **New database:** Run `alembic upgrade head` from `backend/` (the backend `Dockerfile` runs `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000`).
- **Neon and other hosted PostgreSQL URLs:** `DATABASE_URL` may end with `?sslmode=require&channel_binding=require`, as Neon shows it. Both the app and Alembic rewrite it for the asyncpg driver (`app/db/url.py`: `sslmode=require` becomes `ssl=require`, `channel_binding` is dropped), so the same string works for `alembic upgrade head` and for the running app.
- **Pre-existing database created before Alembic:** If your database already has the four application tables (`users`, `workflows`, `executions`, `node_executions`) but no `alembic_version` table, stamp it once before running future migrations:
  ```bash
  alembic stamp 0001
  alembic upgrade head
  ```
  Stamp `0001`, not `head`: that database has the original tables only, and `stamp head` would mark the later migrations as applied without running them. Running `alembic upgrade head` against an unstamped pre-existing database will fail with an "already exists" error.

---

## Local Development Setup

### 1. Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate  # On Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-test.txt

cp .env.example .env       # Set real DATABASE_URL and >=32-char JWT_SECRET_KEY

alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

Run backend checks (from `backend/`):

```bash
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
```

### 2. Frontend

```bash
cd frontend
npm install
npm run dev
```

Build and type-check frontend:

```bash
npm run build
```

*(Note: No frontend linter such as ESLint is configured; `npm run build` runs `tsc -b && vite build`.)*

### 3. Docker Compose (Optional)

Requires a `.env` file next to `docker-compose.yml` defining `JWT_SECRET_KEY` (at least 32 characters, not starting with `change-me`) and `POSTGRES_PASSWORD` (the password for the local Postgres container; use letters and digits only, because it is placed inside the database URL). There is no default password in the repository. If you started the stack before with the old password, a saved database volume still uses it: either set `POSTGRES_PASSWORD` to that old value or remove the volume with `docker compose down -v` (this deletes the local data).

```bash
docker compose up --build
```

- **Frontend:** `http://localhost:3000`
- **Swagger UI:** `http://localhost:8000/docs`
- **Health Check:** `http://localhost:8000/health`

---

## Verification Status & Known Limits

### Verification Coverage
- **Backend tests (`python -m pytest -q`):** **246 tests** pass, and 1 PostgreSQL-only test is skipped, using an isolated in-memory SQLite database (`StaticPool`) and offline fake DNS/HTTP fixtures in `backend/tests/conftest.py`. CI also runs the suite on PostgreSQL 16 (**247 tests**): set `TEST_DATABASE_URL` to a database with `test` in its name (its tables are dropped afterwards). Migrations are also tested for upgrade/downgrade and SQLAlchemy model parity.
- **Backend lint & format:** Verified with `ruff check .` and `ruff format --check .` (configured in `backend/ruff.toml`, CI runs on Python 3.11).
- **Frontend build:** Verified with `npm run build` (`tsc -b && vite build`). **No frontend linter (ESLint) is configured.**
- **Not verified in CI/local:** Full `docker compose up --build` runtime stack has not been executed inside Docker locally (the Alembic + Uvicorn startup sequence was tested outside Docker against PostgreSQL 16 and SQLite).

### Known Limits
1. **In-Process Execution Queue:** Workflow executions run as `asyncio` tasks inside the web process (`backend/app/services/engine/runner.py`) with no durable external queue or worker pool. Active runs are lost if the server restarts, and there is no startup recovery: an interrupted run stays `pending`/`running` in the database, and stops counting toward the limits after `2 * EXECUTION_TIMEOUT_SECONDS`.
2. **Concurrency Limit Locking:** The limit check and the insert of the execution row run under one lock (`execution_slot` in `runner.py`): an in-process lock, plus a PostgreSQL advisory lock that also covers several server processes. On SQLite the lock only covers one process. `tests/test_simultaneous_triggers.py` checks this with SQLite, and `tests/test_postgres_lock.py` checks the PostgreSQL advisory lock in CI.
3. **Code Node Is Not an OS Sandbox:** Even with `ENABLE_CODE_NODE=true` and the restricted AST interpreter, code executes in a thread inside the backend process without OS/container isolation. Keep `ENABLE_CODE_NODE=false` (the default) unless workflows are authored only by trusted operators.
4. **HTTP Request / SSRF Caveats:**
   - **DNS Rebinding Window:** `check_url_is_public` resolves DNS before `httpx` connects; a malicious authoritative DNS server could return a public IP during validation and an internal IP on connect.
   - **Proxy Environment Variables:** `httpx.AsyncClient` reads standard proxy environment variables (`HTTP_PROXY`/`HTTPS_PROXY`) if present in the host environment.
   - **Request Body Limit:** Response bodies are capped at `1 MB`, while outbound request body sizes are not explicitly capped. Incoming API request bodies are limited to `MAX_REQUEST_BODY_BYTES` (1 MB by default), so workflow graphs, node config values and execution input cannot be larger than that.
5. **Cancellation Only Reaches This Process:** `stop_execution` can only stop tasks started by the same process (`running_tasks` in `runner.py`). With several server processes or serverless instances, a cancel handled by another process marks the run `cancelled` but cannot stop the task. A Code node runs in a worker thread that cannot be interrupted; it stops at its own step or time limit (`30s` at most). If a run finishes just before the cancel is applied, the cancel returns `400` and the finished status is kept.
6. **Public Demo Account:** The login page has a 1-click demo button that signs in as `demo@flowforge.dev` with a password that is visible in the frontend source on purpose. Treat that account as public and never store anything private in it. It must stay a normal `user` account: never give it the `admin` role.
7. **Dependency Advisories (checked with `pip-audit` and `npm audit` on 2026-12-23):** `python-jose` 3.5.0 (algorithm confusion with asymmetric keys) and `ecdsa` (Minerva timing attack on ECDSA signing) have no fixed release; FlowForge signs tokens with HS256 and a shared secret only, so neither code path is used. `react-router-dom` 6.x has open-redirect and regex-slowdown (ReDoS) advisories fixed only in 7.x; FlowForge only navigates to fixed paths and server-generated IDs, never to user-supplied URLs, and the 7.x upgrade has not been tested in a browser. `vite` 5 (reported as critical) and `esbuild` have advisories about the development server started by `npm run dev`; they do not affect the production build, which is plain static files, but do not expose `npm run dev` to an untrusted network. Fixing them needs Vite 8, a major upgrade that has not been tested. `dompurify`, which `monaco-editor` pins to a vulnerable version, is forced to `3.5.1` with an `overrides` entry in `frontend/package.json`.
8. **Transitive Dependencies:** Direct packages in `backend/requirements.txt` and `backend/requirements-test.txt` are pinned with `==`, whereas transitive sub-dependencies are not locked in a separate lockfile.
9. **Login Rate Limit Is Basic:** After `LOGIN_MAX_ATTEMPTS` (default 5) failed logins for one email from one client address within `LOGIN_WINDOW_SECONDS` (default 300), further attempts get `429`. The counts are kept in memory, so they reset on restart and are not shared between processes. Behind a reverse proxy all clients can appear as one address, so someone could lock a known email (including the demo account) for the window. It does not stop one client trying many different emails; use a proxy or platform rate limit for that.

---

## Author

**Muhammad Junaid Warraich**  
*Full-Stack & Backend Systems Engineer*  
- **Email:** [j.warraich2004@gmail.com](mailto:j.warraich2004@gmail.com)  
- **GitHub:** [@JunaidWarraich1](https://github.com/JunaidWarraich1)  
- **LinkedIn:** [Muhammad Junaid Warraich](https://www.linkedin.com/in/muhammad-junaid-warraich-dev)  
- **Portfolio:** [myportfolio-seven-eta-43.vercel.app](https://myportfolio-seven-eta-43.vercel.app/)
