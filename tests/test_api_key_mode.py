"""`api-key` mode serves the header endpoints and a health check, and nothing OAuth."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from starlette.testclient import TestClient

from plane_mcp.__main__ import api_key_app
from plane_mcp.auth import PlaneHeaderAuthProvider
from plane_mcp.auth import plane_header_auth_provider as header_auth

INITIALIZE = {"jsonrpc": "2.0", "method": "initialize", "id": 1}


@pytest.fixture(scope="module")
def client():
    with TestClient(api_key_app(), raise_server_exceptions=False) as c:
        yield c


def test_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.text == "ok"


@pytest.mark.parametrize("path", ["/http/api-key/mcp", "/http/api-key/read-only/mcp"])
def test_both_endpoints_demand_a_key(client, path):
    assert client.post(path, json=INITIALIZE).status_code == 401


@pytest.mark.parametrize("path", ["/http/mcp", "/mcp", "/sse", "/register", "/authorize", "/token"])
def test_no_oauth_or_sse_surface(client, path):
    assert client.post(path, json=INITIALIZE).status_code == 404


def test_a_path_prefix_moves_every_route():
    with TestClient(api_key_app("/plane"), raise_server_exceptions=False) as c:
        assert c.get("/plane/healthz").status_code == 200
        assert c.post("/plane/http/api-key/read-only/mcp", json=INITIALIZE).status_code == 401
        assert c.get("/healthz").status_code == 404


# --- key validation cache ----------------------------------------------------


@pytest.fixture
def checks(monkeypatch):
    """Count round trips to Plane; `answers` decides each one."""
    seen = {"n": 0, "answers": [True]}

    async def fake_check(self, base_url, token):
        seen["n"] += 1
        return seen["answers"].pop(0) if len(seen["answers"]) > 1 else seen["answers"][0]

    monkeypatch.setattr(PlaneHeaderAuthProvider, "_check_api_key", fake_check)
    return seen


def _validate(provider, token):
    return asyncio.new_event_loop().run_until_complete(provider._validate_api_key(token))


def test_a_valid_key_is_checked_once_within_the_ttl(checks):
    provider = PlaneHeaderAuthProvider()
    assert _validate(provider, "k") and _validate(provider, "k")
    assert checks["n"] == 1


def test_a_failure_is_never_cached(checks):
    checks["answers"] = [False, True]
    provider = PlaneHeaderAuthProvider()
    assert not _validate(provider, "k")
    assert _validate(provider, "k")
    assert checks["n"] == 2


def test_keys_are_cached_apart(checks):
    provider = PlaneHeaderAuthProvider()
    _validate(provider, "a")
    _validate(provider, "b")
    assert checks["n"] == 2


def test_a_success_expires(checks, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(header_auth.time, "monotonic", lambda: now[0])
    provider = PlaneHeaderAuthProvider()
    _validate(provider, "k")
    now[0] += header_auth.VALID_KEY_TTL_SECONDS + 1
    _validate(provider, "k")
    assert checks["n"] == 2


def test_the_raw_key_is_not_stored(checks):
    provider = PlaneHeaderAuthProvider()
    _validate(provider, "secret-key")
    assert all("secret-key" not in k for k in provider._valid_until)


# --- Plane down is not a wrong key ---------------------------------------------

ENDPOINTS = ["/http/api-key/mcp", "/http/api-key/read-only/mcp"]


@pytest.fixture
def plane(monkeypatch):
    """What Plane does with a key check: a status to answer with, or an exception to raise."""
    monkeypatch.setenv("PLANE_BASE_URL", "http://plane.test")
    monkeypatch.delenv("PLANE_INTERNAL_BASE_URL", raising=False)
    answer = {"is": 200}

    async def handle(self, request):
        if isinstance(answer["is"], Exception):
            raise answer["is"]
        return httpx.Response(answer["is"], json={}, request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)
    return answer


def _list_tools(client, path, key="k"):
    return client.post(
        path,
        json={"jsonrpc": "2.0", "method": "tools/list", "id": 1},
        headers={
            "Authorization": f"Bearer {key}",
            "x-workspace-slug": "acme",
            "Accept": "application/json, text/event-stream",
        },
    )


@pytest.mark.parametrize("path", ENDPOINTS)
def test_a_session_outlives_a_plane_restart(client, plane, path):
    plane["is"] = httpx.ConnectError("connection refused")
    assert _list_tools(client, path, "restart").status_code == 503

    plane["is"] = 200
    response = _list_tools(client, path, "restart")
    assert response.status_code == 200
    assert '"tools"' in response.text


@pytest.mark.parametrize("path", ENDPOINTS)
@pytest.mark.parametrize(
    "failure",
    [500, 502, 503, 429, 404, 302, httpx.ConnectError("refused"), httpx.ReadTimeout("slow")],
    ids=str,
)
def test_a_check_plane_cannot_answer_is_unavailable(client, plane, path, failure):
    plane["is"] = failure
    response = _list_tools(client, path)
    assert response.status_code == 503
    assert response.json() == {"error": "Plane is unavailable"}
    assert "www-authenticate" not in response.headers


@pytest.mark.parametrize("path", ENDPOINTS)
@pytest.mark.parametrize("status", [401, 403])
def test_a_key_plane_rejects_is_refused(client, plane, path, status):
    plane["is"] = status
    assert _list_tools(client, path).status_code == 401
