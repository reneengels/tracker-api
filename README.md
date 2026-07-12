# tracker-api

Factory tracker-api: task tracking backend for the Kanban board and MCP agent workflow.

Built from [`fast_api_template`](https://github.com/reneengels/fast_api_template), with an
async SQLAlchemy + Alembic + Postgres layer added on top.

## Run locally with Docker Compose (recommended)

Brings up the API and a Postgres database with one command:

```bash
cp .env.template .env   # first time only
docker compose up --build
```

- API: http://localhost:8000 (health check at `/health`)
- Postgres: `localhost:5432` (user/db `tracker` by default, see `docker-compose.yml`)

The `db` service must report healthy before `api` starts (`depends_on: condition:
service_healthy`). `docker-compose.yml` is structured so a future `mcp` service (ticket 07)
can reuse the same image with a different entrypoint/command — see the commented-out `mcp`
service block.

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
