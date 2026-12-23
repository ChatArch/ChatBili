"""Hand newly published videos to ChatEvent through its local command."""

from __future__ import annotations

import json
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def video_event(video: dict) -> dict:
    """Describe one public upload. Website users never appear in the event."""
    return {
        "id": f"video.published:{video['bvid']}",
        "source": "bilibili",
        "kind": "video.published",
        "occurred_at": datetime.fromtimestamp(video["published"], timezone.utc).isoformat(),
        "capture_mode": "poll",
        "subject_type": "video",
        "subject_id": video["bvid"],
        "conversation_id": f"uploader:{video['owner_id']}",
        "actor": {"id": str(video["owner_id"]), "type": "user", "display": video["owner_name"]},
        "url": f"https://www.bilibili.com/video/{video['bvid']}",
        "payload": {"summary": f"{video['owner_name']} 发布了《{video['title']}》", "title": video["title"],
                    "duration": video["duration"], "parts": len(video["parts"])},
    }


def send(command: str, video: dict) -> None:
    """Record the event. ChatEvent ignores an id it already has, so repeating is safe."""
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "event.json"
        path.write_text(json.dumps(video_event(video), ensure_ascii=False), encoding="utf-8")
        subprocess.run([command, "record-json", str(path)], check=True, capture_output=True, timeout=60)
