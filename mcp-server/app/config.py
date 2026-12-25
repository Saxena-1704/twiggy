"""MCP server configuration."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE), env_file_encoding="utf-8", extra="ignore", case_sensitive=False
    )

    COMMERCE_API_BASE_URL: str = "http://127.0.0.1:8000"
    JWT_SECRET: str = Field(min_length=32)
    JWT_ALG: str = "HS256"
    MCP_RESOURCE_URL: str = "http://127.0.0.1:8001/mcp"
    MCP_ISSUER_URL: str = "http://127.0.0.1:8001"
    MCP_HOST: str = "0.0.0.0"
    MCP_PORT: int = 8001
    HTTP_TIMEOUT_SECONDS: float = 30.0


settings = Settings()
