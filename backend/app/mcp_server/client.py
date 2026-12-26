"""HTTP client forwarding MCP tool calls to the authoritative Commerce API."""

from __future__ import annotations

from typing import Any

import httpx

from app.core.config import settings


class CommerceAPIError(Exception):
    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or {}


class CommerceClient:
    def __init__(
        self,
        base_url: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.base_url = (base_url or settings.COMMERCE_API_BASE_URL).rstrip("/")
        self._client = http_client
        self._owns_client = http_client is None

    async def __aenter__(self) -> CommerceClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=settings.HTTP_TIMEOUT_SECONDS)
        return self

    async def __aexit__(self, *_exc: object) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def request(
        self,
        *,
        method: str,
        path: str,
        token: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=settings.HTTP_TIMEOUT_SECONDS)
        clean_params = {k: v for k, v in (params or {}).items() if v is not None}
        try:
            response = await self._client.request(
                method,
                f"{self.base_url}{path}",
                headers={"Authorization": f"Bearer {token}"},
                params=clean_params,
                json=json_body,
            )
        except httpx.HTTPError as exc:
            raise CommerceAPIError(
                status_code=503,
                code="commerce_api_unavailable",
                message="Commerce API could not be reached",
                details={"reason": exc.__class__.__name__},
            ) from exc

        try:
            data = response.json()
        except ValueError:
            data = None

        if response.status_code >= 400:
            err = (data or {}).get("error") if isinstance(data, dict) else None
            if isinstance(err, dict):
                raise CommerceAPIError(
                    status_code=response.status_code,
                    code=str(err.get("code", "commerce_api_error")),
                    message=str(err.get("message", "Commerce API request failed")),
                    details=err.get("details") or {},
                )
            raise CommerceAPIError(
                status_code=response.status_code,
                code="commerce_api_error",
                message=f"Commerce API returned HTTP {response.status_code}",
            )
        return data
