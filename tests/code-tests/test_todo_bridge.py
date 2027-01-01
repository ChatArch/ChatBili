"""Contract tests for the private ChatTodo website-feedback bridge."""

import io
import json
import urllib.error

import pytest

from chatbili.web.todo_bridge import TodoFeedbackBridge


class Response:
    status = 200
    def __init__(self, payload):
        self.payload = payload
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return None
    def read(self, _limit):
        return json.dumps(self.payload).encode()


def test_bridge_sends_server_identity_source_and_idempotency(monkeypatch):
    seen = {}
    def open_url(request, timeout):
        seen.update({
            "url": request.full_url,
            "headers": dict(request.headers),
            "body": json.loads(request.data.decode()),
            "timeout": timeout,
        })
        return Response({"feedback_id": "feedback-1", "task_id": "task-1", "state": "review", "model_status": "ready"})
    monkeypatch.setattr("urllib.request.urlopen", open_url)
    result = TodoFeedbackBridge("https://todo.invalid/api/integrations/website-feedback", "test-key").submit(
        submitter_user_id="chatbili-user-a", submitter_auth_revision="rev-a",
        idempotency_key="a" * 64, source_route="#/feedback", source_ref="",
        raw_text="改进播放器", retry=False)
    assert result.status == "ready" and result.task_id == "task-1"
    assert seen["body"] == {
        "submitter_user_id": "chatbili-user-a", "submitter_auth_revision": "rev-a",
        "idempotency_key": "a" * 64, "source_route": "#/feedback", "source_ref": "",
        "raw_text": "改进播放器", "retry": False,
    }
    assert seen["headers"]["X-chattodo-integration-key"] == "test-key"
    assert "Cookie" not in seen["headers"]


def test_bridge_maps_processing_failure_auth_and_unconfigured(monkeypatch):
    assert TodoFeedbackBridge().submit(
        submitter_user_id="a", submitter_auth_revision="", idempotency_key="a" * 64,
        source_route="#/feedback", source_ref="", raw_text="idea").status == "unavailable"
    def fail(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 502, "failed", {}, io.BytesIO(b"{}"))
    monkeypatch.setattr("urllib.request.urlopen", fail)
    bridge = TodoFeedbackBridge("https://todo.invalid/api/integrations/website-feedback", "test-key")
    result = bridge.submit(submitter_user_id="a", submitter_auth_revision="", idempotency_key="b" * 64,
                          source_route="#/feedback", source_ref="", raw_text="idea")
    assert result.status == "failed" and "模型" in result.error
