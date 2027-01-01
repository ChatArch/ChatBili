"""Trusted, server-side ChatTodo feedback bridge."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit


@dataclass(frozen=True)
class TodoBridgeResult:
    status: str
    task_id: str = ""
    feedback_id: str = ""
    state: str = ""
    model_status: str = ""
    error: str = ""
    deduplicated: bool = False

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "task_id": self.task_id,
            "feedback_id": self.feedback_id,
            "state": self.state,
            "model_status": self.model_status,
            "error": self.error,
            "reason": self.error,
            "deduplicated": self.deduplicated,
        }


class TodoFeedbackBridge:
    """Call Todo's private website-feedback endpoint without browser credentials."""

    def __init__(self, url: str = "", key: str = "", *, timeout: float = 25.0) -> None:
        self.url = (url or "").strip()
        parsed = urlsplit(self.url)
        if parsed.scheme != "https" or not parsed.netloc:
            self.url = ""
        self.key = (key or "").strip()
        self.timeout = timeout

    @property
    def configured(self) -> bool:
        return bool(self.url and self.key)

    def submit(
        self,
        *,
        submitter_user_id: str,
        submitter_auth_revision: str,
        idempotency_key: str,
        source_route: str,
        source_ref: str,
        raw_text: str,
        retry: bool = False,
    ) -> TodoBridgeResult:
        if not self.configured:
            return TodoBridgeResult(status="unavailable", error="Todo 桥接未配置")
        payload = {
            "submitter_user_id": submitter_user_id,
            "submitter_auth_revision": submitter_auth_revision,
            "idempotency_key": idempotency_key,
            "source_route": source_route,
            "source_ref": source_ref,
            "raw_text": raw_text,
            "retry": retry,
        }
        request = urllib.request.Request(
            self.url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "X-ChatTodo-Integration-Key": self.key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read(64 * 1024)
                status_code = response.status
        except urllib.error.HTTPError as exc:
            if exc.code == 409:
                return TodoBridgeResult(status="conflict", error="Todo 反馈在重试期间发生变化")
            if exc.code == 502:
                return TodoBridgeResult(status="failed", error="Todo 模型处理失败")
            if exc.code in (401, 403):
                return TodoBridgeResult(status="failed", error="Todo 桥接鉴权失败")
            return TodoBridgeResult(status="failed", error="Todo 桥接拒绝了反馈")
        except (urllib.error.URLError, TimeoutError, OSError):
            return TodoBridgeResult(status="failed", error="Todo 桥接不可用")
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return TodoBridgeResult(status="failed", error="Todo 桥接返回了无效 JSON")
        if not isinstance(data, dict):
            return TodoBridgeResult(status="failed", error="Todo 桥接返回了无效数据")
        if status_code == 202 or data.get("model_status") == "processing":
            status = "processing"
        elif data.get("state") == "review" and data.get("model_status") == "ready":
            status = "ready"
        else:
            status = "failed"
        return TodoBridgeResult(
            status=status,
            task_id=str(data.get("task_id") or ""),
            feedback_id=str(data.get("feedback_id") or ""),
            state=str(data.get("state") or ""),
            model_status=str(data.get("model_status") or ""),
            error=str(data.get("error") or "")[:240],
            deduplicated=bool(data.get("deduplicated")),
        )
