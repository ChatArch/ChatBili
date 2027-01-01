"""Release smoke for the Web application using only an isolated temporary store."""

from types import SimpleNamespace

import pytest
from fastapi import APIRouter, HTTPException
from fastapi.testclient import TestClient

from chatbili import __version__
from chatbili.web import server


class ReleaseAuth:
    router = APIRouter()

    async def current_user(self, request):
        user = request.headers.get("x-user")
        if not user:
            raise HTTPException(401)
        return SimpleNamespace(user_id=user)

    async def csrf_user(self, request):
        if request.headers.get("x-csrf-token") != "release-test":
            raise HTTPException(403)
        return await self.current_user(request)


@pytest.fixture
def app(tmp_path):
    app = server.create_app(
        server.Settings(home=tmp_path, origin="https://release.invalid"),
        auth=ReleaseAuth(),
        start_worker=False,
    )
    yield app
    app.state.store.close()


def client(app, user="alice", csrf=True):
    headers = {"x-user": user}
    if csrf:
        headers["x-csrf-token"] = "release-test"
    return TestClient(app, headers=headers, base_url="https://release.invalid")


def test_web_health_and_auth_boundary(app):
    anonymous = TestClient(app, base_url="https://release.invalid")
    assert anonymous.get("/health").json() == {"ok": True, "version": __version__}
    assert anonymous.get("/api/me").status_code == 401
    assert anonymous.get("/api/home").status_code == 401
    assert client(app, csrf=False).put("/api/cache/concurrency", json={"concurrency": 5}).status_code == 403


def test_personal_cache_settings_are_isolated_and_validated(app):
    alice, bob = client(app, "alice"), client(app, "bob")
    assert alice.get("/api/cache").json()["concurrency"] == 2
    assert bob.get("/api/cache").json()["concurrency"] == 2
    for invalid in (0, 6, True, 2.5, "5", None):
        assert alice.put("/api/cache/concurrency", json={"concurrency": invalid}).status_code == 422
    assert alice.put("/api/cache/concurrency", json={"concurrency": 5}).json() == {"concurrency": 5}
    assert alice.get("/api/cache").json()["concurrency"] == 5
    assert bob.get("/api/cache").json()["concurrency"] == 2
    assert alice.get("/static/app.js").status_code == 200
    assert "同时缓存" in alice.get("/static/app.js").text
