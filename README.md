# Twiggy Genie

Twiggy is a food-commerce API with Genie conversational ordering and a
Streamable HTTP MCP interface, hosted by one FastAPI process. The frontend
remains an independent application.

## Unified local server

Configure `backend/.env` from [`backend/.env.example`](backend/.env.example),
including a reachable PostgreSQL/Supabase `DB_RUNTIME_URL` and a random
`JWT_SECRET` of at least 32 characters. From `backend/`, install the project
dependencies and start exactly one Uvicorn worker:

```powershell
uv pip install --python .venv\Scripts\python.exe -e ".[dev]"
& .venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1
```

The unified server exposes:

- Commerce REST API and `/health`
- Genie SSE chat at `POST /api/chat`
- MCP Streamable HTTP at `/mcp`
- FastAPI documentation at `/docs` and `/openapi.json`

The MCP bearer token is the same signed user token used by the Commerce API.
Create an evaluator token with `POST /api/eval/token`; the response contains a
fresh user's `token`.

## Tests

Run the consolidated suite from `backend/`:

```powershell
& .venv\Scripts\python.exe -m pytest -q
```

The original rollback-copy suites remain runnable from `genie/` and
`mcp-server/`. Database-backed tests require a reachable test PostgreSQL
database configured by `TEST_DATABASE_URL`; tests that need unavailable
PostgreSQL are reported as skipped rather than replaced with a fake commerce
path.

`genie/` and `mcp-server/` are intentionally retained as untouched rollback
copies. Their migrated implementations live under `backend/app/genie/` and
`backend/app/mcp_server/` and use the shared settings in
`backend/app/core/config.py`.
