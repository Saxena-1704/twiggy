
---
name: FastAPI Backend
description: Build and maintain secure production-oriented FastAPI backends using Pydantic, SQLAlchemy, JWT authentication, service layers and Pytest.
---

# FastAPI Backend Engineering

## Project stack
- FastAPI
- Pydantic
- SQLAlchemy 2.x
- PostgreSQL
- Alembic
- JWT authentication
- Pytest and HTTPX

## Architecture

Keep responsibilities separate:

- api/: HTTP routes and dependencies
- schemas/: Pydantic request and response models
- models/: SQLAlchemy ORM models
- services/: business logic
- repositories/: database access
- core/: configuration, security and shared utilities
- tests/: unit and integration tests

## Rules

1. Read AGENTS.md and ARCHITECTURE.md first.
2. Use dependency injection for database sessions.
3. Keep routes thin; put business logic in services.
4. Validate inputs and outputs with Pydantic.
5. Use secure password hashing.
6. Derive user identity from authenticated JWT claims.
7. Enforce authorization on every user-owned resource.
8. Use transactions for multi-step business operations.
9. Use consistent exception handling and HTTP status codes.
10. Never expose secrets or stack traces in API responses.
11. Use async endpoints only when their dependencies support async execution.
12. Write tests for successful and failure paths.
13. Never bypass business rules for LLM-generated requests.

## Twiggy-specific rules

- Commerce API is the source of truth.
- MCP server must call the Commerce API, not access its database directly.
- Enforce diet and allergen restrictions in backend services.
- Check restaurant operating hours and availability before placement.
- Require valid, unexpired, user-bound order confirmation IDs.
- Enforce the ₹2,000 confirmation threshold in backend logic.
- Never accept an order without server-side price recalculation.
