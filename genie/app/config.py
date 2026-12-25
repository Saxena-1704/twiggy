"""Genie agent configuration."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parents[1] / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    GROQ_API_KEY: str | None = None
    GROQ_MODEL: str = "llama-3.3-70b-versatile"
    MCP_URL: str = "http://127.0.0.1:8001/mcp"
    COMMERCE_API_BASE_URL: str = "http://127.0.0.1:8000"
    JWT_SECRET: str = Field(min_length=32)
    JWT_ALG: str = "HS256"
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"
    GENIE_LLM_MODE: str = "auto"
    GENIE_PORT: int = 8002
    GENIE_HOST: str = "0.0.0.0"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.CORS_ORIGINS.split(",") if o.strip()]

    @property
    def llm_mode(self) -> str:
        """auto = Groq when a key is configured, otherwise the deterministic stub."""
        mode = self.GENIE_LLM_MODE.strip().lower()
        if mode in {"groq", "stub"}:
            return mode
        if mode == "auto":
            return "groq" if self.GROQ_API_KEY else "stub"
        raise ValueError(f"Unsupported GENIE_LLM_MODE: {self.GENIE_LLM_MODE}")


settings = Settings()
