"""Stateless HMAC-SHA256 role-based authentication for AP IGRS Pilot Demo."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Optional

from fastapi import Depends, Header, HTTPException
from pydantic import BaseModel

from backend.app.core.config import ADMIN_API_TOKEN, CARD_HMAC_SECRET, IS_PRODUCTION

_RUNTIME_EPHEMERAL_SECRET = secrets.token_urlsafe(32)
_TOKEN_TTL_SECONDS = 12 * 3600


class AuthUser(BaseModel):
    username: str
    role: str  # "OFFICER" | "ADMIN"


def _auth_secret() -> str:
    secret = (os.getenv("PILOT_AUTH_SECRET") or CARD_HMAC_SECRET or "").strip()
    if secret:
        return secret
    if IS_PRODUCTION:
        raise HTTPException(status_code=503, detail="PILOT_AUTH_SECRET is not configured for production")
    return _RUNTIME_EPHEMERAL_SECRET


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(val: str) -> bytes:
    padding = "=" * (-len(val) % 4)
    return base64.urlsafe_b64decode(val + padding)


def create_access_token(username: str, role: str, ttl_seconds: int = _TOKEN_TTL_SECONDS) -> tuple[str, int]:
    """Create a signed HS256 JWT-format token for the pilot session."""
    exp = int(time.time()) + ttl_seconds
    header = _b64url_encode(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8"))
    payload = _b64url_encode(
        json.dumps({"sub": username, "role": role, "exp": exp}, separators=(",", ":")).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    sig = hmac.new(_auth_secret().encode("utf-8"), signing_input, hashlib.sha256).digest()
    return f"{header}.{payload}.{_b64url_encode(sig)}", exp


def decode_access_token(token: str) -> AuthUser:
    """Verify HS256 signature and expiry, returning the authenticated user."""
    parts = (token or "").split(".")
    if len(parts) != 3:
        raise HTTPException(status_code=401, detail="Invalid bearer token format")
    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = _b64url_encode(
        hmac.new(_auth_secret().encode("utf-8"), signing_input, hashlib.sha256).digest()
    )
    if not hmac.compare_digest(sig_b64, expected_sig):
        raise HTTPException(status_code=401, detail="Invalid bearer token signature")
    try:
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=401, detail="Malformed bearer token payload")
    if int(payload.get("exp", 0)) < int(time.time()):
        raise HTTPException(status_code=401, detail="Session expired; please log in again")
    username = str(payload.get("sub") or "").strip()
    role = str(payload.get("role") or "").strip().upper()
    if not username or role not in {"OFFICER", "ADMIN"}:
        raise HTTPException(status_code=401, detail="Invalid token claims")
    return AuthUser(username=username, role=role)


def authenticate_pilot_user(username: str, password: str) -> Optional[AuthUser]:
    """Authenticate a pilot user against environment-configured credentials."""
    u_in = (username or "").strip()
    p_in = password or ""
    if not u_in or not p_in:
        return None

    officer_user = (os.getenv("PILOT_OFFICER_USERNAME") or "officer").strip()
    officer_pass = os.getenv("PILOT_OFFICER_PASSWORD") or ""
    admin_user = (os.getenv("PILOT_ADMIN_USERNAME") or "admin").strip()
    admin_pass = os.getenv("PILOT_ADMIN_PASSWORD") or ""

    if admin_pass and hmac.compare_digest(u_in, admin_user) and hmac.compare_digest(p_in, admin_pass):
        return AuthUser(username=admin_user, role="ADMIN")
    if officer_pass and hmac.compare_digest(u_in, officer_user) and hmac.compare_digest(p_in, officer_pass):
        return AuthUser(username=officer_user, role="OFFICER")
    return None


def get_optional_user(
    authorization: Optional[str] = Header(default=None),
    x_admin_token: Optional[str] = Header(default=None),
) -> Optional[AuthUser]:
    """Return authenticated user if valid credentials are provided; else None."""
    if authorization and authorization.lower().startswith("bearer "):
        return decode_access_token(authorization[7:].strip())
    configured_admin_token = (os.getenv("ADMIN_API_TOKEN") or ADMIN_API_TOKEN or "").strip()
    if x_admin_token and configured_admin_token and hmac.compare_digest(x_admin_token, configured_admin_token):
        return AuthUser(username="admin-token", role="ADMIN")
    return None


def require_authenticated_user(
    authorization: Optional[str] = Header(default=None),
    x_admin_token: Optional[str] = Header(default=None),
) -> AuthUser:
    """Require any valid OFFICER or ADMIN session."""
    user = get_optional_user(authorization=authorization, x_admin_token=x_admin_token)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


def require_admin_user(
    authorization: Optional[str] = Header(default=None),
    x_admin_token: Optional[str] = Header(default=None),
) -> AuthUser:
    """Require ADMIN role (401 if unauthenticated, 403 if OFFICER)."""
    if authorization and authorization.lower().startswith("bearer "):
        user = decode_access_token(authorization[7:].strip())
        if user.role != "ADMIN":
            raise HTTPException(status_code=403, detail="Admin role required")
        return user
    configured_admin_token = (os.getenv("ADMIN_API_TOKEN") or ADMIN_API_TOKEN or "").strip()
    if x_admin_token:
        if configured_admin_token and hmac.compare_digest(x_admin_token, configured_admin_token):
            return AuthUser(username="admin-token", role="ADMIN")
        raise HTTPException(status_code=401, detail="Invalid admin token")
    raise HTTPException(status_code=401, detail="Admin authentication required")
