"""Feedback page/API smoke with isolated users and no Todo bridge."""

from types import SimpleNamespace

import pytest
from fastapi import APIRouter, HTTPException
from fastapi.testclient import TestClient

from chatbili.web import server


class FeedbackAuth:
    router = APIRouter()

    async def current_user(self, request):
        user = request.headers.get("x-user")
        if not user:
            raise HTTPException(401)
        return SimpleNamespace(user_id=user)

    async def csrf_user(self, request):
        if request.headers.get("x-csrf-token") != "feedback-test":
            raise HTTPException(403)
        return await self.current_user(request)


@pytest.fixture
def app(tmp_path):
    app = server.create_app(
        server.Settings(home=tmp_path, origin="https://feedback.invalid"),
        auth=FeedbackAuth(),
        start_worker=False,
    )
    yield app
    app.state.store.close()


def client(app, user="alice", csrf=True):
    headers = {"x-user": user}
    if csrf:
        headers["x-csrf-token"] = "feedback-test"
    return TestClient(app, base_url="https://feedback.invalid", headers=headers)


def test_feedback_auth_csrf_and_validation(app):
    anonymous = TestClient(app, base_url="https://feedback.invalid")
    assert anonymous.get("/api/feedback").status_code == 401
    assert anonymous.post("/api/feedback", json={"body": "idea"}).status_code == 403
    assert client(app, csrf=False).post("/api/feedback", json={"body": "idea"}).status_code == 403
    alice = client(app)
    assert alice.post("/api/feedback", json={"body": " "}).status_code == 422
    assert alice.post("/api/feedback", json={"body": "x" * 1501}).status_code == 422


def test_feedback_is_private_and_todo_bridge_is_explicitly_unavailable(app):
    alice, bob = client(app), client(app, "bob")
    response = alice.post("/api/feedback", json={"body": "缓存页可以更快显示状态"})
    assert response.status_code == 200
    payload = response.json()
    assert payload["feedback"]["body"] == "缓存页可以更快显示状态"
    assert payload["feedback"]["todo_status"] == "bridge_unavailable"
    assert payload["feedback"]["source"] == "chatbili"
    assert payload["todo"]["status"] == "unavailable"
    assert "桥接" in payload["todo"]["reason"]
    assert alice.get("/api/feedback").json()["items"][0]["body"] == "缓存页可以更快显示状态"
    assert bob.get("/api/feedback").json()["items"] == []
    assert alice.get("/static/index.html").status_code == 200
    assert "反馈" in alice.get("/static/index.html").text


def test_feedback_request_id_is_idempotent_per_user(app):
    alice, bob = client(app), client(app, "bob")
    request_id = "a" * 64
    first = alice.post("/api/feedback", json={"body": "同一条意见", "request_id": request_id}).json()
    second = alice.post("/api/feedback", json={"body": "网络重试后的同一条意见", "request_id": request_id}).json()
    other = bob.post("/api/feedback", json={"body": "同一 request id 的另一个用户意见", "request_id": request_id}).json()
    assert second["feedback"]["id"] == first["feedback"]["id"]
    assert second["feedback"]["body"] == first["feedback"]["body"]
    assert other["feedback"]["id"] != first["feedback"]["id"]
    assert len(alice.get("/api/feedback").json()["items"]) == 1
