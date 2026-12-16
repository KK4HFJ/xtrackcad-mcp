"""Serve over Streamable HTTP. Every request needs the token; there is no way to turn that off.

It listens on this computer only. To reach it from elsewhere, put a web server that does HTTPS
in front, on the same computer, and name its address with --public-host.
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import sys
from pathlib import Path

from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.inbound import MCP_PROTOCOL_VERSION_HEADER
from mcp_types.jsonrpc import UNSUPPORTED_PROTOCOL_VERSION
from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS

TOKEN = "XTCMCP_HTTP_TOKEN"
SHORTEST = 32
IDLE = 4 * 3600.0           # seconds before an unused session, and its unsaved layout, is dropped
MAX_SESSIONS = 20


class TokenError(Exception):
    pass


def env_file() -> Path:
    return Path(os.environ.get("XTCMCP_ENV_FILE", ".env")).expanduser()


def read_token() -> str:
    """The token from the environment, or from .env in the folder the server is started in."""
    token = os.environ.get(TOKEN, "")
    if not token and env_file().is_file():
        for line in env_file().read_text("utf-8").splitlines():
            name, eq, value = line.strip().partition("=")
            if eq and name.strip() == TOKEN:
                token = value.strip().strip("\"'")
    if not token:
        raise TokenError(f"HTTP needs a token. Run xtrackcad-mcp make-token, or set {TOKEN}")
    if len(token) < SHORTEST or not token.isascii() or not token.isprintable() or " " in token:
        raise TokenError(f"{TOKEN} must be {SHORTEST} or more plain characters with no spaces")
    return token


def make_token() -> Path:
    """Add a new random token to .env, which only this user can read. Never replaces one."""
    path = env_file()
    old = path.read_text("utf-8") if path.is_file() else ""
    if any(x.strip().partition("=")[0].strip() == TOKEN for x in old.splitlines()):
        raise TokenError(f"{path.resolve()} already has {TOKEN}; delete that line to make a new one")
    if old and not old.endswith("\n"):
        old += "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        if sys.platform != "win32":
            os.fchmod(f.fileno(), 0o600)
        f.write(f"{old}{TOKEN}={secrets.token_urlsafe(32)}\n")
    return path.resolve()


class Guard:
    """Turns away any request without the token, before anything else looks at it."""

    def __init__(self, app, token: str):
        if not token:
            raise TokenError("no token")
        self.app, self.token = app, token.encode("ascii")

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":
            return None
        headers = scope["headers"]
        given = [v for k, v in headers if k == b"authorization"]
        kind, _, token = given[0].partition(b" ") if len(given) == 1 else (b"", b"", b"")
        if kind.lower() != b"bearer" or not hmac.compare_digest(token.strip(), self.token):
            return await _reply(send, 401, {"error": "a valid token is required"},
                                [(b"www-authenticate", b"Bearer")])
        # From 2026-07-28 on, MCP has no sessions, so there would be nothing to tell one
        # client's open layout from another's. Clients that get this answer use an older version.
        name = MCP_PROTOCOL_VERSION_HEADER.lower().encode("ascii")
        version = next((v.decode("latin-1") for k, v in headers if k == name), None)
        if version is not None and version not in HANDSHAKE_PROTOCOL_VERSIONS:
            return await _reply(send, 400, {"jsonrpc": "2.0", "id": await _request_id(receive),
                                            "error": {
                "code": UNSUPPORTED_PROTOCOL_VERSION, "message": "Unsupported protocol version",
                "data": {"supported": list(HANDSHAKE_PROTOCOL_VERSIONS), "requested": version}}})
        await self.app(scope, receive, send)


async def _request_id(receive, limit=1 << 20):
    body, more = b"", True
    while more and len(body) <= limit:
        message = await receive()
        body += message.get("body", b"")
        more = message.get("more_body", False)
    try:
        found = json.loads(body)["id"]
    except (ValueError, KeyError, TypeError, RecursionError):
        return None
    return found if type(found) in (str, int) else None


async def _reply(send, status, body, headers=()):
    data = json.dumps(body).encode("utf-8")
    await send({"type": "http.response.start", "status": status, "headers": [
        (b"content-type", b"application/json"), (b"content-length", str(len(data)).encode()),
        *headers]})
    await send({"type": "http.response.body", "body": data})


def app(mcp, token: str, public_host: str | None = None):
    hosts = ["127.0.0.1:*", "localhost:*"]
    origins = ["http://127.0.0.1:*", "http://localhost:*"]
    if public_host:
        hosts += [public_host, f"{public_host}:443"]
        origins.append(f"https://{public_host}")
    return Guard(mcp.streamable_http_app(
        session_idle_timeout=IDLE, max_sessions=MAX_SESSIONS,
        transport_security=TransportSecuritySettings(allowed_hosts=hosts,
                                                     allowed_origins=origins)), token)


def serve(mcp, port: int, public_host: str | None = None):
    import uvicorn
    guarded = app(mcp, read_token(), public_host)
    print(f"xtrackcad-mcp: serving http://127.0.0.1:{port}/mcp, on this computer only",
          file=sys.stderr)
    uvicorn.run(guarded, host="127.0.0.1", port=port, log_level="warning", ws="none",
                server_header=False)
