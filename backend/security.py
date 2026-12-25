"""Centralized authentication, loopback demo gating, CORS, origin, redaction & CSV safety helpers.

Security policy:
- Production (`GUARDIAN_ENV=production`): fail closed! Requires `DEVICE_API_KEY` / `ADMIN_API_KEY`,
  disables demo mutation endpoints unless `ENABLE_DEMO_ENDPOINTS=true`, and rejects unauthenticated
  WebSocket / remote requests.
- Local development / offline hackathon demo (`PRESENT-OFFLINE.bat`): allows unauthenticated
  loopback-only (`127.0.0.1` / `::1` / `testclient` with no proxy forwarding headers) access
  when `ALLOW_UNAUTH_LOCAL_DEMO=true` (default in development) and keys are not enforced for the
  local UI demo buttons (`virtual_silo`).
"""

from __future__ import annotations

import hmac
import os
import re
from typing import Any
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, WebSocket

DEFAULT_CORS_ORIGINS: list[str] = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
]

# Strict RFC-1918 octet matching (no 999.999.999.999 and no wildcard *.onrender.com / *.trycloudflare.com).
_OCTET = r"(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)"
STRICT_LOCAL_LAN_ORIGIN_REGEX: str = (
    r"^https?://("
    r"localhost|127\.0\.0\.1|"
    rf"192\.168\.{_OCTET}\.{_OCTET}|"
    rf"10\.{_OCTET}\.{_OCTET}\.{_OCTET}|"
    rf"172\.(?:1[6-9]|2\d|3[0-1])\.{_OCTET}\.{_OCTET}"
    r")(?::(?:6553[0-5]|655[0-2]\d|65[0-4]\d{2}|6[0-4]\d{3}|[1-5]?\d{1,4}))?$"
)

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost", "testclient"})
_PROXY_HEADERS = (
    "x-forwarded-for",
    "forwarded",
    "cf-connecting-ip",
    "x-real-ip",
    "true-client-ip",
)
_FORMULA_PREFIX_CHARS = ("=", "+", "-", "@", "\t", "\r")
_SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._-]+")
_STRICT_LOCAL_LAN_RE = re.compile(STRICT_LOCAL_LAN_ORIGIN_REGEX)
_SENSITIVE_KV_RE = re.compile(
    r"(?i)\b(password|passwd|pwd|secret|token|api[_-]?key|authorization)\s*([=:])\s*([^\s;&,]+)"
)


def env_is_truthy(value: str | None, *, default: bool = False) -> bool:
    if value is None:
        return default
    cleaned = value.strip().lower()
    if not cleaned:
        return default
    return cleaned not in {"0", "false", "no", "off"}


def is_production() -> bool:
    return os.getenv("GUARDIAN_ENV", "development").strip().lower() in {"production", "prod"}


def is_demo_endpoints_enabled() -> bool:
    return env_is_truthy(os.getenv("ENABLE_DEMO_ENDPOINTS"), default=not is_production())


def is_unauth_local_demo_allowed() -> bool:
    if is_production():
        return False
    return env_is_truthy(os.getenv("ALLOW_UNAUTH_LOCAL_DEMO"), default=True)


def build_cors_settings() -> tuple[list[str], str]:
    origins = list(DEFAULT_CORS_ORIGINS)
    extra = os.getenv("CORS_ALLOWED_ORIGINS", "")
    for raw in extra.split(","):
        cleaned = raw.strip().rstrip("/")
        if cleaned and cleaned != "*" and cleaned not in origins:
            origins.append(cleaned)
    return origins, STRICT_LOCAL_LAN_ORIGIN_REGEX


def is_origin_allowed(origin: str | None, allowed_origins: list[str] | None = None) -> bool:
    if not origin:
        # Non-browser clients (ESP32, curl, TestClient) omit Origin.
        return True
    cleaned = origin.strip().rstrip("/")
    origins = allowed_origins if allowed_origins is not None else build_cors_settings()[0]
    if cleaned in origins:
        return True
    return bool(_STRICT_LOCAL_LAN_RE.match(cleaned))


def is_same_host_origin(origin: str | None, host_header: str | None) -> bool:
    if not origin or not host_header:
        return False
    try:
        parsed = urlsplit(origin.strip())
    except ValueError:
        return False
    return bool(parsed.netloc and parsed.netloc.lower() == host_header.strip().lower())


def is_loopback_connection(conn: Request | WebSocket) -> bool:
    client = conn.client
    if client is None or not client.host:
        return False
    if client.host.strip().lower() not in _LOOPBACK_HOSTS:
        return False
    headers = conn.headers
    return not any(headers.get(h) for h in _PROXY_HEADERS)


def extract_bearer_or_header_key(
    *,
    primary_header: str | None = None,
    x_api_key: str | None = None,
    authorization: str | None = None,
    query_token: str | None = None,
) -> str | None:
    for candidate in (primary_header, x_api_key):
        if candidate and candidate.strip():
            return candidate.strip()
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        if token:
            return token
    if query_token and query_token.strip():
        return query_token.strip()
    return None


def keys_match(provided: str | None, expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def get_configured_device_key(app: FastAPI) -> str:
    return str(getattr(app.state, "device_api_key", "") or "").strip()


def get_configured_admin_key(app: FastAPI) -> str:
    return str(getattr(app.state, "admin_api_key", "") or "").strip()


def require_device_api_key(
    request: Request,
    app: FastAPI,
    *,
    x_device_api_key: str | None = None,
    x_api_key: str | None = None,
    authorization: str | None = None,
    allow_local_virtual_demo: bool = False,
    all_virtual_silo: bool = False,
) -> None:
    """Validate device ingestion authorization (fail-closed in production & on remote callers)."""
    expected = get_configured_device_key(app)
    provided = extract_bearer_or_header_key(
        primary_header=x_device_api_key,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    if expected:
        if keys_match(provided, expected):
            return
        if (
            allow_local_virtual_demo
            and all_virtual_silo
            and is_demo_endpoints_enabled()
            and is_unauth_local_demo_allowed()
            and is_loopback_connection(request)
        ):
            return
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing DEVICE_API_KEY header (X-Device-API-Key).",
        )

    if is_production():
        raise HTTPException(
            status_code=503,
            detail="DEVICE_API_KEY must be configured in production.",
        )

    if is_unauth_local_demo_allowed() and is_loopback_connection(request):
        return

    raise HTTPException(
        status_code=401,
        detail="DEVICE_API_KEY is required for non-loopback telemetry ingestion.",
    )


def require_operator_auth(
    request: Request,
    app: FastAPI,
    *,
    demo_route: bool = False,
    x_admin_api_key: str | None = None,
    x_api_key: str | None = None,
    authorization: str | None = None,
) -> None:
    """Validate operator/admin write routes and gate demo-only routes."""
    if demo_route and not is_demo_endpoints_enabled():
        raise HTTPException(
            status_code=403,
            detail="Demo endpoints are disabled in this environment (ENABLE_DEMO_ENDPOINTS=false).",
        )

    expected = get_configured_admin_key(app)
    provided = extract_bearer_or_header_key(
        primary_header=x_admin_api_key,
        x_api_key=x_api_key,
        authorization=authorization,
    )
    if expected:
        if keys_match(provided, expected):
            return
        if (
            demo_route
            and is_demo_endpoints_enabled()
            and is_unauth_local_demo_allowed()
            and is_loopback_connection(request)
        ):
            return
        raise HTTPException(
            status_code=401,
            detail="Invalid or missing ADMIN_API_KEY header (X-Admin-API-Key).",
        )

    if is_production():
        raise HTTPException(
            status_code=503,
            detail="ADMIN_API_KEY must be configured in production.",
        )

    if is_unauth_local_demo_allowed() and is_loopback_connection(request):
        return

    raise HTTPException(
        status_code=401,
        detail="ADMIN_API_KEY is required for non-loopback operator actions.",
    )


def is_websocket_authorized(websocket: WebSocket, app: FastAPI) -> tuple[bool, str]:
    """Validate WebSocket Origin and optional/production token before accepting."""
    origin = websocket.headers.get("origin")
    host = websocket.headers.get("host")
    allowed = getattr(app.state, "cors_allowed_origins", None)
    if origin and not (is_origin_allowed(origin, allowed) or is_same_host_origin(origin, host)):
        return False, "Disallowed WebSocket origin."

    admin_key = get_configured_admin_key(app)
    device_key = get_configured_device_key(app)
    provided = extract_bearer_or_header_key(
        primary_header=websocket.headers.get("x-admin-api-key"),
        x_api_key=websocket.headers.get("x-api-key"),
        authorization=websocket.headers.get("authorization"),
        query_token=websocket.query_params.get("token"),
    )

    if is_production():
        if not (admin_key or device_key):
            return False, "WebSocket auth key not configured in production."
        if keys_match(provided, admin_key) or keys_match(provided, device_key):
            return True, ""
        return False, "Invalid or missing WebSocket auth token."

    if admin_key or device_key:
        if keys_match(provided, admin_key) or keys_match(provided, device_key):
            return True, ""
        if is_unauth_local_demo_allowed() and is_loopback_connection(websocket):
            return True, ""
        return False, "Invalid or missing WebSocket auth token."

    if is_unauth_local_demo_allowed() and is_loopback_connection(websocket):
        return True, ""
    return False, "WebSocket authentication required for non-loopback clients."


def sanitize_csv_cell(value: Any) -> Any:
    """Neutralize spreadsheet formula injection (`=`, `+`, `-`, `@`, tab, CR)."""
    if value is None or isinstance(value, (int, float, bool)):
        return value
    text = str(value)
    if not text:
        return text
    stripped = text.lstrip(" ")
    if text[0] in _FORMULA_PREFIX_CHARS or (stripped and stripped[0] in _FORMULA_PREFIX_CHARS):
        return "'" + text
    return text


def safe_filename_segment(raw: str, *, fallback: str = "batch") -> str:
    cleaned = _SAFE_FILENAME_RE.sub("_", str(raw or "").strip()).strip("._")
    return cleaned[:80] or fallback


def redact_secrets(message: str) -> str:
    """Remove URL credentials and common key/password DSN values from diagnostic messages."""
    redacted = re.sub(r"://([^:/@\s]+):([^@\s]+)@", r"://\1:***@", str(message))
    redacted = _SENSITIVE_KV_RE.sub(r"\1\2***", redacted)
    return redacted
