"""MCP server test fixtures."""

from __future__ import annotations

import os

# Provide a deterministic test secret before importing app modules.
os.environ.setdefault(
    "JWT_SECRET", "test-only-secret-value-at-least-32-characters-long"
)
os.environ.setdefault("COMMERCE_API_BASE_URL", "http://commerce.test")
