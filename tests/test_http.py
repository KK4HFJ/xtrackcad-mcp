"""The HTTP server: no token, no service; and no session sees another's open layout."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import time

import httpx2
import pytest
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client

from xtcmcp import http

TOKEN = "test-only-" + "x" * 32
HELLO = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
    "protocolVersion": "2025-06-18", "capabilities": {},
    "clientInfo": {"name": "test", "version": "1"}}}
ACCEPT = {"Accept": "application/json, text/event-stream"}


def start(tmp_path, token=TOKEN, *options):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if k != http.TOKEN}
    env.update(XTCMCP_DIR=str(tmp_path / "plans"), XTCMCP_ENV_FILE=str(tmp_path / ".env"))
    if token is not None:
        env[http.TOKEN] = token
    p = subprocess.Popen([sys.executable, "-m", "xtcmcp.server", "--http", "--port", str(port),
                          *options], env=env, stderr=subprocess.PIPE, text=True)
    return p, port


@pytest.fixture
def url(tmp_path):
    p, port = start(tmp_path, TOKEN, "--public-host", "plans.example.com")
    try:
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), 0.2).close()
                break
            except OSError:
                assert p.poll() is None, p.stderr.read()
                time.sleep(0.1)
        yield f"http://127.0.0.1:{port}/mcp"
    finally:
        p.terminate()
        p.communicate(timeout=20)


def bearer(token=TOKEN):
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize("headers", [
    {}, {"Authorization": "Bearer"}, bearer("wrong"), bearer(TOKEN[:-1]), bearer(TOKEN + "x"),
    {"Authorization": TOKEN}, {"Authorization": f"Basic {TOKEN}"}, {"X-Api-Key": TOKEN}])
def test_every_request_needs_the_token(url, headers):
    base = url.removesuffix("/mcp")
    for method, where in (("POST", url), ("GET", url), ("DELETE", url), ("GET", base + "/"),
                          ("POST", f"{url}?token={TOKEN}"), ("OPTIONS", url)):
        r = httpx2.request(method, where, headers={**ACCEPT, **headers},
                           json=HELLO if method == "POST" else None)
        assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"
        assert "mcp-session-id" not in r.headers


def test_two_authorization_headers_are_refused(url):
    r = httpx2.post(url, json=HELLO, headers=[
        *ACCEPT.items(), ("Authorization", "Bearer wrong"), ("Authorization", f"Bearer {TOKEN}")])
    assert r.status_code == 401


@pytest.mark.parametrize("extra,status", [
    ({}, 200), ({"Host": "plans.example.com"}, 200), ({"Host": "evil.example.com"}, 421),
    ({"Origin": "https://evil.example.com"}, 403)])
def test_only_known_hosts_and_origins(url, extra, status):
    r = httpx2.post(url, json=HELLO, headers={**ACCEPT, **bearer(), **extra})
    assert r.status_code == status


@pytest.mark.parametrize("token,says", [
    (None, "needs a token"), ("", "needs a token"), ("short", "32 or more"),
    ("has a space in it " + "x" * 32, "no spaces")])
def test_it_will_not_start_without_a_good_token(tmp_path, token, says):
    p, _ = start(tmp_path, token)
    _, err = p.communicate(timeout=30)
    assert p.returncode != 0 and says in err


def test_token_file(tmp_path, monkeypatch):
    monkeypatch.delenv(http.TOKEN, raising=False)
    monkeypatch.setenv("XTCMCP_ENV_FILE", str(tmp_path / ".env"))
    (tmp_path / ".env").write_text("OTHER=1")
    path = http.make_token()
    assert len(http.read_token()) >= 43 and "OTHER=1\n" in path.read_text()
    if sys.platform != "win32":
        assert path.stat().st_mode & 0o777 == 0o600
    with pytest.raises(http.TokenError):                    # never replaces a token
        http.make_token()


async def call(client, tool, /, **args):
    r = await client.call_tool(tool, args)
    return r.is_error, r.content[0].text


def connect(url, **options):
    web = httpx2.AsyncClient(headers=bearer(), timeout=30)
    return Client(streamable_http_client(url, http_client=web), **options)


def test_sessions_do_not_share_the_open_layout(url):
    async def go():
        # "auto" first tries the newest protocol, which has no sessions, and must step down.
        async with connect(url, mode="auto") as a, connect(url, mode="legacy") as b:
            assert not (await call(a, "new_layout", title="A", width=96, height=48))[0]
            failed, text = await call(b, "describe")
            assert failed and "no layout is open" in text
            assert not (await call(b, "new_layout", title="B", width=48, height=48))[0]
            await asyncio.gather(*(call(c, "add_part", part="44511", x=20, y=y, angle=90)
                                   for c, y in ((a, 10), (b, 10), (a, 20), (a, 30), (b, 20))))
            for c, title, count in ((a, "A", 3), (b, "B", 2)):
                got = json.loads((await call(c, "describe"))[1])
                assert (got["title"], got["track_count"]) == (title, count)
            # What has been saved is in one folder, for whoever holds the token.
            await call(a, "save_layout", name="mine")
            assert (await call(b, "save_layout", name="mine"))[0]       # no silent overwrite
            assert not (await call(b, "open_layout", name="mine.xtc"))[0]
        async with connect(url) as c:                       # a new session starts with nothing
            assert (await call(c, "describe"))[0]
    asyncio.run(go())


def test_the_sessionless_protocol_is_refused(url):
    r = httpx2.post(url, headers={**ACCEPT, **bearer(), "MCP-Protocol-Version": "2026-07-28"},
                    json={"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {}})
    body = r.json()
    assert r.status_code == 400 and body["id"] == 7 and body["error"]["code"] == -32022
    assert "2026-07-28" not in body["error"]["data"]["supported"]
