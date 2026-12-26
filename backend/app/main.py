"""Twiggy Commerce API entrypoint."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, cart, catalog, eval as eval_routes, orders, profile
from app.core.config import settings
from app.core.errors import install_error_handlers
from app.genie.main import router as genie_router
from app.mcp_server.main import create_mcp_components


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Own all long-lived service resources in the single host application."""
    mcp, mcp_app, commerce_client = create_mcp_components()
    app.state.mcp = mcp
    app.state.mcp_client = commerce_client
    app.mount("/", mcp_app)
    try:
        async with mcp.session_manager.run():
            yield
    finally:
        await commerce_client.__aexit__(None, None, None)


def create_app() -> FastAPI:
    app = FastAPI(
        title="Twiggy Commerce API",
        version="0.1.0",
        description="Authoritative commerce rules, persistence, and REST API for Twiggy Genie.",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    install_error_handlers(app)
    app.include_router(auth.router)
    app.include_router(profile.router)
    app.include_router(eval_routes.router)
    app.include_router(catalog.router)
    app.include_router(cart.router)
    app.include_router(orders.router)
    app.include_router(genie_router)

    @app.get("/health", tags=["health"])
    def health() -> dict:
        return {"status": "ok", "service": "twiggy-commerce-api"}

    return app


app = create_app()
