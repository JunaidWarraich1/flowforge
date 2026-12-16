# FlowForge — Architecture & API Contract

## Overview
FlowForge is a visual workflow automation engine. Users build automation
pipelines by connecting nodes on a drag-and-drop canvas, then execute
them in-process with real-time WebSocket step visualization.

---

## Tech Stack
- **Backend:** Python 3.11+, FastAPI, SQLAlchemy 2.0 (async), Alembic, PostgreSQL / SQLite
- **Frontend:** React 18, TypeScript, Vite, Tailwind CSS, @xyflow/react (React Flow v12), Zustand, Framer Motion, Lucide React, Monaco Editor
- **Auth:** JWT (access + refresh tokens; `type="access"` enforced on API & WebSocket), bcrypt
- **Real-time:** WebSocket (FastAPI native)
- **Deploy:** Docker Compose, GitHub Actions CI, Vercel

---

## Database Schema

### users
| Column | Type | Constraints |
|---|---|---|
| id | UUID | PK, default uuid4 |
| email | VARCHAR(255) | UNIQUE, NOT NULL |
| full_name | VARCHAR(100) | NOT NULL |
| hashed_password | VARCHAR(255) | NOT NULL |
| role | ENUM('user','admin') | DEFAULT 'user' |
| created_at | TIMESTAMPTZ | DEFAULT now() |

### workflows
| Column | Type | Constraints |
|---|---|---|
| id | UUID | PK, default uuid4 |
| user_id | UUID | FK → users.id, NOT NULL |
| name | VARCHAR(200) | NOT NULL |
| description | TEXT | NULLABLE |
| status | ENUM('draft','active','archived') | DEFAULT 'draft' |
| graph | JSON / JSONB | NOT NULL, DEFAULT '{"nodes":[],"edges":[]}' |
| version | INTEGER | DEFAULT 1 |
| created_at | TIMESTAMPTZ | DEFAULT now() |
| updated_at | TIMESTAMPTZ | DEFAULT now(), on update |

### executions
| Column | Type | Constraints |
|---|---|---|
| id | UUID | PK, default uuid4 |
| workflow_id | UUID | FK → workflows.id, NOT NULL |
| status | ENUM('pending','running','completed','failed','cancelled') | DEFAULT 'pending' |
| triggered_by | VARCHAR(20) | DEFAULT 'manual' |
| input_data | JSON / JSONB | NULLABLE |
| started_at | TIMESTAMPTZ | NULLABLE |
| finished_at | TIMESTAMPTZ | NULLABLE |
| error | TEXT | NULLABLE |
| created_at | TIMESTAMPTZ | DEFAULT now() |

### node_executions
| Column | Type | Constraints |
|---|---|---|
| id | UUID | PK, default uuid4 |
| execution_id | UUID | FK → executions.id, NOT NULL |
| node_id | VARCHAR(100) | NOT NULL (matches graph node id) |
| node_type | VARCHAR(50) | NOT NULL |
| status | ENUM('pending','running','completed','failed','skipped') | DEFAULT 'pending' |
| input_data | JSON / JSONB | NULLABLE |
| output_data | JSON / JSONB | NULLABLE |
| started_at | TIMESTAMPTZ | NULLABLE |
| finished_at | TIMESTAMPTZ | NULLABLE |
| duration_ms | INTEGER | NULLABLE |
| error | TEXT | NULLABLE |

---

## API Endpoints

### Auth
```
POST /api/v1/auth/register
  Body: { email, full_name, password }
  Response: { id, email, full_name, role, created_at }
  Notes: role always forced to "user"

POST /api/v1/auth/login
  Body: { email, password }  (OAuth2 form: username=email, password=password)
  Response: { access_token, refresh_token, token_type: "bearer" }

GET /api/v1/auth/me
  Headers: Authorization: Bearer <access_token>
  Response: { id, email, full_name, role, created_at }
```

### Workflows
```
GET /api/v1/workflows
  Query: ?status=draft|active|archived&search=<name>&page=1&limit=20
  Response: { items: [WorkflowSummary], total, page, pages }

POST /api/v1/workflows
  Body: { name, description?, graph? }
  Response: 201 Workflow (full)
  Notes: Graph capped at 100 nodes / 300 edges (422 if exceeded)

GET /api/v1/workflows/{id}
  Response: Workflow (full, includes graph)

PUT /api/v1/workflows/{id}
  Body: { name?, description?, status?, graph? }
  Response: Workflow (full)
  Notes: version auto-increments on graph change; graph capped at 100 nodes / 300 edges

DELETE /api/v1/workflows/{id}
  Response: 204

POST /api/v1/workflows/{id}/execute
  Body: { input_data?: {} }
  Response: 201 Execution (with status "pending")
  Notes: Launches async in-process execution with EXECUTION_TIMEOUT_SECONDS;
         returns 429 when MAX_ACTIVE_EXECUTIONS_PER_USER or MAX_CONCURRENT_EXECUTIONS is reached
```

### Executions
```
GET /api/v1/executions
  Query: ?workflow_id=<uuid>&status=<status>&page=1&limit=20
  Response: { items: [ExecutionSummary], total, page, pages }

GET /api/v1/executions/{id}
  Response: Execution (full, includes node_executions array)

POST /api/v1/executions/{id}/cancel
  Response: Execution (status "cancelled")
  Notes: Rejects terminal executions (completed/failed/cancelled) with 400
```

### WebSocket
```
WS /api/v1/ws/executions/{execution_id}?token=<access_jwt>
  Server sends JSON messages:
    { type: "execution_status", data: { status, started_at?, finished_at?, error? } }
    { type: "node_status", data: { node_id, status, input_data?, output_data?, duration_ms?, error? } }
    { type: "execution_complete", data: { status, finished_at, error? } }
```

### Dashboard Stats
```
GET /api/v1/dashboard/stats
  Response: {
    total_workflows: int,
    active_workflows: int,
    total_executions: int,
    successful_executions: int,
    failed_executions: int,
    avg_execution_time_ms: float,
    recent_executions: [ExecutionSummary] (last 10)
  }
```

---

## Graph Schema (`workflows.graph`)

```json
{
  "nodes": [
    {
      "id": "node_1",
      "type": "http_request",
      "position": { "x": 250, "y": 100 },
      "data": {
        "label": "Fetch Users",
        "config": {
          "url": "https://jsonplaceholder.typicode.com/users",
          "method": "GET",
          "headers": {},
          "body": null,
          "timeout_seconds": 30
        }
      }
    }
  ],
  "edges": [
    {
      "id": "edge_1",
      "source": "node_1",
      "target": "node_2",
      "sourceHandle": null,
      "targetHandle": null,
      "label": null
    }
  ]
}
```

### Node Types & Configs

**trigger** — Start node
```json
{ "trigger_type": "manual" }
```

**http_request** — Make an outbound HTTP call (public `http`/`https` only, max 5 redirects, 1 MB response limit, 30s timeout cap)
```json
{
  "url": "https://...",
  "method": "GET|POST|PUT|DELETE|PATCH",
  "headers": { "Content-Type": "application/json" },
  "body": "{ ... }",
  "timeout_seconds": 30
}
```

**transform** — Transform data with field mapping
```json
{
  "expression": "$.data",
  "mappings": [
    { "source": "$.data.users", "target": "$.users" }
  ]
}
```

**condition** — Branch based on a condition (has "true" and "false" output handles)
```json
{
  "field": "$.status_code",
  "operator": "eq|neq|gt|lt|gte|lte|contains|exists|not_exists",
  "value": 200
}
```

**delay** — Wait N seconds (clamped to `0`–`300`)
```json
{ "seconds": 5 }
```

**code** — Execute a restricted Python AST subset (disabled by default via `ENABLE_CODE_NODE=false`; timeout capped at `30s`; not an OS sandbox)
```json
{
  "code": "result = [u for u in input_data['users'] if u['active']]",
  "timeout_seconds": 5
}
```

**log** — Log a message
```json
{
  "message": "Processing complete: {$.count} items",
  "level": "info|warning|error"
}
```

---

## Execution Engine Logic

1. Parse workflow graph into a DAG
2. Topological sort (Kahn's algorithm) to validate acyclicity and determine execution order
3. Start from root / trigger nodes
4. For each node (in order):
   a. Check whether execution was cancelled; stop if cancelled
   b. Evaluate condition branch skipping and record `skipped` if inactive
   c. Set node status → "running", broadcast via WebSocket
   d. Execute node logic with merged upstream `output_data`
   e. Set node status → "completed" or "failed", broadcast
5. Finish execution via atomic conditional `UPDATE` so terminal states are never overwritten

---

## Frontend Design System

### Colors (`frontend/tailwind.config.js`)
- **Background:** `#0b0b0c` (default), `#060607` (deep), `#141416` (card), `#1a1a1e` (elevated)
- **Primary:** `#d4af37` (gold) → `#e5c07b` (hover)
- **Accent:** `#f59e0b` (amber) → `#fbbf24` (hover)
- **Surface Border:** `#2a2822`

### Canvas
- Dot-grid background pattern on `#0b0b0c`
- Custom node cards with colored left border per type
- Animated edges during execution
- Glow effect on active/running nodes

### Node Colors
- trigger: `#d4af37`
- http_request: `#38bdf8`
- transform: `#e5c07b`
- condition: `#f59e0b`
- delay: `#71717a`
- code: `#10b981`
- log: `#f43f5e`

### Typography
- Font: Inter
- Monospace: JetBrains Mono (for code/data)

---

## Pages

1. **Login / Register** — Clean split-screen auth + 1-click demo sign-in
2. **Dashboard** — Stats cards, recent executions table, quick-create workflow button
3. **Workflows List** — Grid of workflow cards with status badges, search/filter
4. **Workflow Editor** — Node palette, React Flow canvas, node configuration panel, save & execute controls
5. **Execution Viewer** — Read-only graph + real-time execution timeline with node logs
6. **Settings** — Profile view
