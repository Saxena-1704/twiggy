"""Twiggy Commerce API entrypoint."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import auth, cart, catalog, eval as eval_routes, orders, profile
from app.core.config import settings
from app.core.errors import install_error_handlers


def create_app() -> FastAPI:
    app = FastAPI(
        title="Twiggy Commerce API",
        version="0.1.0",
        description="Authoritative commerce rules, persistence, and REST API for Twiggy Genie.",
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

    @app.get("/health", tags=["health"])
    def health() -> dict:
        return {"status": "ok", "service": "twiggy-commerce-api"}

    return app


app = create_app()
