"""Application configuration loaded from environment / backend/.env."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine.url import make_url

PROJECT_ROOT = Path(__file__).resolve().parents[3]

# City centroids used when the user's address has no coordinates.
CITY_CENTROIDS: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

ALLOWED_DIETS = frozenset({"veg", "jain", "eggetarian", "nonveg"})
ALLOWED_ALLERGENS = frozenset(
    {"dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"}
)
ALLOWED_CITIES = frozenset(CITY_CENTROIDS)

# Canonical dataset city names; aliases from the challenge contract map to them.
CITY_ALIASES: dict[str, str] = {
    "bangalore": "Bengaluru",
    "bengaluru": "Bengaluru",
    "mumbai": "Mumbai",
    "delhi": "Delhi",
    "new delhi": "Delhi",
    "hyderabad": "Hyderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "pune": "Pune",
}


def normalize_city(value: str) -> str | None:
    """Map common aliases (e.g. 'Bangalore') to canonical dataset city names."""
    key = str(value).strip().lower()
    return CITY_ALIASES.get(key)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(Path(__file__).resolve().parents[2] / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    DB_RUNTIME_URL: str = "postgresql+psycopg://twiggy_app@localhost:5432/twiggy_genie"
    DB_MIGRATION_URL: str | None = None
    TEST_DATABASE_URL: str | None = None
    JWT_SECRET: str = Field(min_length=32)
    JWT_ALG: str = "HS256"
    JWT_EXP_MINUTES: int = 60
    EVAL_TOKEN_EXP_MINUTES: int = 120
    CONFIRMATION_TTL_MINUTES: int = 10
    HIGH_VALUE_THRESHOLD_INR: Decimal = Decimal("2000.00")

    DELIVERY_FEE_INR: Decimal = Decimal("0.00")
    AVG_SPEED_KMPH: float = 20.0
    DEFAULT_TZ: str = "Asia/Kolkata"
    CLOCK_OVERRIDE_ISO: str | None = None

    ORDER_SIMULATION_ENABLED: bool = False
    SIMULATOR_STEP_SECONDS: float = 10.0

    DATASET_PATH: str = str(PROJECT_ROOT / "twiggy_genie_v1_dataset")
    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    GROQ_API_KEY: str | None = None
    GROQ_MODEL: str = "llama-3.3-70b-versatile"
    GENIE_LLM_MODE: str = "auto"

    COMMERCE_API_BASE_URL: str = "http://127.0.0.1:8000"
    MCP_URL: str = "http://127.0.0.1:8000/mcp"
    MCP_RESOURCE_URL: str = "http://127.0.0.1:8000/mcp"
    MCP_ISSUER_URL: str = "http://127.0.0.1:8000"
    MCP_HOST: str = "0.0.0.0"
    HTTP_TIMEOUT_SECONDS: float = 30.0

    @model_validator(mode="after")
    def _validate_db_role(self) -> Settings:
        """Refuse superuser or blank runtime role names."""
        url = make_url(self.DB_RUNTIME_URL)
        user = (url.username or "").strip().lower()
        if not user or user in {"postgres", "su", "root", "superuser"}:
            raise ValueError(
                "DB_RUNTIME_URL must use a dedicated non-superuser role (not blank or 'postgres')"
            )
        if self.DB_MIGRATION_URL:
            mig_user = (make_url(self.DB_MIGRATION_URL).username or "").strip().lower()
            if not mig_user or mig_user in {"postgres", "su", "root", "superuser"}:
                raise ValueError("DB_MIGRATION_URL must not use a superuser role")
        return self

    @field_validator("JWT_ALG")
    @classmethod
    def _validate_alg(cls, value: str) -> str:
        if value != "HS256":
            raise ValueError("Only HS256 is supported")
        return value

    @field_validator("AVG_SPEED_KMPH")
    @classmethod
    def _validate_speed(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("AVG_SPEED_KMPH must be positive")
        return value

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

    @property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo(self.DEFAULT_TZ)

    @property
    def dataset_path(self) -> Path:
        path = Path(self.DATASET_PATH)
        if not path.is_absolute():
            path = (Path(__file__).resolve().parents[2] / path).resolve()
        return path

    def clock_override(self) -> datetime | None:
        if not self.CLOCK_OVERRIDE_ISO:
            return None
        parsed = datetime.fromisoformat(self.CLOCK_OVERRIDE_ISO)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=self.timezone)
        return parsed.astimezone(self.timezone)


settings = Settings()


def get_settings() -> Settings:
    return settings


def now_local() -> datetime:
    """Current local time in DEFAULT_TZ, or the deterministic override if configured."""
    override = settings.clock_override()
    if override is not None:
        return override
    return datetime.now(tz=settings.timezone)


def now_utc() -> datetime:
    """Current timezone-aware UTC time (or override converted to UTC)."""
    return now_local().astimezone(ZoneInfo("UTC"))
