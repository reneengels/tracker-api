# tracker-api

Factory tracker-api: task tracking backend for the Kanban board and MCP agent workflow.

Built from [`fast_api_template`](https://github.com/reneengels/fast_api_template), with an
async SQLAlchemy + Alembic + Postgres layer added on top.

## Run locally with Docker Compose (recommended)

Brings up the full stack — Nginx, API, MCP, PgBouncer, Postgres — with one command:

```bash
cp .env.template .env   # first time only

# tracker-spa is a SEPARATE repo, expected as a sibling checkout
# (../tracker-spa relative to this repo). Build it first — Nginx serves
# its static output via a bind mount, and VITE_API_URL is baked in at
# build time (see "Production deployment" below for why this matters):
cd ../tracker-spa && VITE_API_URL=http://localhost/api yarn build && cd -

docker compose up --build
```

- SPA + reverse-proxied API/MCP: http://localhost (via Nginx)
- API directly (bypassing Nginx, useful for debugging): http://localhost:8000 (health check
  at `/health`)
- Postgres: `localhost:5432` (user/db `tracker` by default, see `docker-compose.yml`)
- PgBouncer: `localhost:6432` (the pooled connection api/mcp actually use)

`db` must report healthy before `migrate` runs (`alembic upgrade head`, a one-shot container
that applies all pending migrations automatically); `api`/`mcp` then wait for `migrate` to
exit successfully before starting. No manual `alembic upgrade head` step needed for
`docker compose up` — see "Production deployment" below for the full picture (PgBouncer,
Nginx routing, backups).

## Production deployment (ticket 14)

The full stack is designed for a single on-premises Linux server, both `tracker-api` and
`tracker-spa` checked out as sibling directories, brought up with a single
`docker compose up`.

**Containers:** `nginx` (reverse proxy + SPA static files) → `api`/`mcp` (same image,
different entrypoint) → `pgbouncer` (connection pool) → `db` (Postgres, persistent named
volume `tracker-db-data`). `migrate` is a one-shot container that runs the Alembic chain
before `api`/`mcp` start.

**Nginx routing** (`deploy/nginx/nginx.conf`):
- `/api/*` → `api:8000` (prefix stripped: `/api/tasks` → `api:8000/tasks`)
- `/ws` → `api:8000/ws` (WebSocket upgrade headers set) — kept at root, NOT nested under
  `/api/`, because the SPA's `realtime.ts` builds the WebSocket URL by replacing
  `VITE_API_URL`'s entire path with `/ws`, discarding any prefix
- `/mcp` → `mcp:8001` — this is how an external agent (outside the Compose stack, but still
  on the private network — never the public internet, per docs/03 §7) reaches Processo B
- everything else → the SPA's static files, with `try_files $uri /index.html` for
  client-side routing

**Known limitation, flagged for follow-up in `tracker-spa`:** `VITE_API_URL` is a Vite
build-time constant, not a runtime config — the built SPA bundle has to know its own future
public origin (e.g. `http://<server-hostname>/api`) at `yarn build` time. This works fine for
a single, known on-prem hostname, but isn't portable across environments without rebuilding
the SPA per target. A proper fix (deriving the API base from `window.location.origin` at
runtime instead) is out of scope here — it's a `tracker-spa` application-code change, not
infra.

**PgBouncer:** [`edoburu/pgbouncer`](https://github.com/edoburu/docker-pgbouncer),
configured entirely via environment variables (no hand-written `pgbouncer.ini`), in
**transaction pooling mode**. This has one real, verified consequence: `LISTEN`/`NOTIFY`
(ticket 06's real-time fan-out) does not work through a transaction-pooled connection — a
persistent `LISTEN` session needs to keep the same physical connection, which transaction
pooling doesn't guarantee (confirmed: it hangs). `PostgresEventBus`'s dedicated `LISTEN`
connection therefore uses a separate `LISTEN_DATABASE_URL` setting that goes straight to
`db`, bypassing the pooler entirely — see `app/config/settings.py` and the `api` service's
environment in `docker-compose.yml`. Everything else (ordinary request-scoped queries) goes
through PgBouncer normally. Also: asyncpg's server-side prepared-statement cache is disabled
(`app/db/session.py`, `statement_cache_size=0`) — the standard, documented fix for asyncpg +
PgBouncer transaction-mode pooling; it only removes a wire-protocol optimization, not query
correctness.

**Backups:** `deploy/scripts/backup.sh` does a logical `pg_dump` plus a volume snapshot of
`tracker-db-data`. Automate daily via cron on the Docker host:

```
0 3 * * * cd /path/to/tracker-api && ./deploy/scripts/backup.sh >> /var/log/tracker-backup.log 2>&1
```

**Manual verification checklist performed for this ticket** (see PR description for the
full walkthrough): `docker compose up` brings up all 5 services from a clean state;
migrations apply automatically; the SPA is reachable through Nginx; MCP is reachable through
Nginx's `/mcp` proxy with auth still enforced; the air-gapped toggle (ticket 13) genuinely
suppresses outbound calls when disabled and genuinely attempts (and gracefully fails) them
when enabled, in both cases without affecting the underlying task transition; the full test
suite passes against the PgBouncer-fronted `DATABASE_URL`.

## Run locally without Docker

Requires a Postgres instance reachable at the `DATABASE_URL` configured in `.env`
(defaults to `postgresql+asyncpg://tracker:tracker@localhost:5432/tracker`).

```bash
uv sync
uv run alembic upgrade head   # apply migrations
uv run python main.py         # start the dev server
```

## Customizing this template

After cloning, customize project metadata:

```bash
uv run python scripts/setup.py \
  --project-name "my-awesome-api" \
  --author "Your Name" \
  --company "Your Company" \
  --python-version "3.12"
```

This automatically updates all files, docstrings, and dependencies.

## Database & migrations

- `app/db/session.py` configures the async SQLAlchemy engine/session (`asyncpg` driver),
  reading `DATABASE_URL` from `app/config/settings.py`.
- Alembic (`migrations/`) is configured for async migrations and reads the same
  `DATABASE_URL`, so migrations always target the app's own database.
- `uv run alembic revision -m "..."` creates a new migration; `uv run alembic upgrade head`
  applies pending migrations.
- The `16f04cdca985_baseline` migration is intentionally empty — domain tables (starting
  with `ACTOR`) are added in ticket 01 onward.

## Testing

```bash
uv run pytest
```

`tests/integration/database/test_connection.py` proves real connectivity to Postgres and
skips itself (rather than failing) when no database is reachable, so the suite stays green
in environments without Docker/Postgres available.

## Folder Structure

```
app/
├── config/          # Settings with Pydantic
├── core/            # Infrastructure (logger, security, exceptions)
├── db/              # SQLAlchemy async engine/session, declarative Base
├── schemas/         # Pydantic schemas
│   └── api/         # API schemas (requests, responses, base)
├── routers/         # API endpoints
├── services/        # Business logic
├── utils/           # Utilities
└── main.py          # FastAPI app

migrations/          # Alembic async migration environment

tests/
├── conftest.py      # Shared fixtures
├── unit/            # Unit tests (fast, isolated)
│   ├── core/        # Core module tests
│   ├── schemas/     # Schema validation tests
│   └── services/    # Service logic tests
└── integration/     # Integration tests (API, DB)
    ├── api/         # API endpoint tests
    └── database/    # Database tests (real Postgres connectivity)

scripts/
└── setup.py         # Template customization script
```

## Docs

1. [Using this template](/docs/template.md)
2. [Docker](/docs/docker.md)
3. [Testing](/docs/testing.md)

## Copyright

Copyright (c) 2025 Factory. All rights reserved.
