"""Shared dependency helpers for rate limiting and identity extraction."""

from __future__ import annotations

from typing import TypedDict

from fastapi import Request


class ClientIdentity(TypedDict):
    """Client identity extracted from a request."""
    ip: str
    api_key: str | None


def normalize_client_ip(raw_ip: str) -> str:
    """Normalize loopback and IPv6-mapped-IPv4 addresses to a single canonical form,
    so the same physical client isn't split into multiple rate-limit identities."""
    if raw_ip in ("::1", "127.0.0.1", "0.0.0.0"):
        return "127.0.0.1"
    if raw_ip.startswith("::ffff:"):
        return raw_ip.replace("::ffff:", "")
    return raw_ip

def get_client_identity(request: Request) -> ClientIdentity:
    """Extract client identity from the request.

    Priority for IP:
    1. ``X-Forwarded-For`` header (if behind a reverse proxy)
    2. ``request.client.host`` (direct connection)

    SECURITY WARNING on X-Forwarded-For:
    Trusting the ``X-Forwarded-For`` header blindly is a spoofing risk.
    A malicious client connecting directly to this service can send a fake
    ``X-Forwarded-For`` header to bypass IP rate limits (e.g., they can
    cycle random IPs for every request).
    In a real production environment, this should only be trusted if the
    request comes from a known, trusted downstream reverse proxy/load balancer
    (like Nginx, AWS ALB, Cloudflare), which guarantees it stripped any
    client-provided X-Forwarded-For and injected the real connection IP.

    Returns
    -------
    ClientIdentity
        A dict containing 'ip' and 'api_key' (if provided).
    """
    # Extract API Key
    # It might be in 'Authorization: Bearer <key>' or 'X-API-Key: <key>'
    api_key = request.headers.get("x-api-key")
    if not api_key:
        auth_header = request.headers.get("authorization")
        if auth_header and auth_header.lower().startswith("bearer "):
            api_key = auth_header[7:]

    # Extract IP
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        # Take the first (original client) IP from the chain
        ip_raw = forwarded.split(",")[0].strip()
    else:
        ip_raw = request.client.host if request.client else "unknown"
        
    ip_normalized = normalize_client_ip(ip_raw)
    
    print(f"[DEBUG] dependencies: raw_client_ip={ip_raw} normalized_ip={ip_normalized}", flush=True)

    return {"ip": ip_normalized, "api_key": api_key}


def build_composite_key(scope: str, identity: ClientIdentity, endpoint: str) -> str | None:
    """Build a composite Redis key for a specific rule scope.

    Parameters
    ----------
    scope:
        The scope of the rule ("ip", "api_key", "endpoint", "global").
    identity:
        The extracted ClientIdentity.
    endpoint:
        The request path (e.g. "/api/search").

    Returns
    -------
    str | None
        The formatted key (e.g. "ratelimit:ip:192.168.1.1"), or None if the
        scope requires an identity that isn't present (e.g. scope is api_key
        but the client didn't provide one).
    """
    if scope == "ip":
        return f"ratelimit:ip:{identity['ip']}"
    elif scope == "api_key":
        if not identity.get("api_key"):
            return None  # Cannot apply API key limit if no API key is provided
        return f"ratelimit:apikey:{identity['api_key']}"
    elif scope == "endpoint":
        # Limit per endpoint per IP
        return f"ratelimit:endpoint:{identity['ip']}:{endpoint}"
    elif scope == "global":
        return "ratelimit:global"
    else:
        return f"ratelimit:unknown:{scope}"
