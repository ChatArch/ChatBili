"""Read public video details and list an uploader's latest videos."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from urllib.parse import urlencode, urlsplit

from chatbili.download import VideoTarget


class BiliInfoError(RuntimeError):
    """Public information could not be read from Bilibili."""


class BiliBlockedError(BiliInfoError):
    """Bilibili asked us to slow down. Wait before listing uploads again."""


@dataclass(frozen=True)
class VideoPart:
    page: int
    title: str
    duration: int


@dataclass(frozen=True)
class VideoInfo:
    bvid: str
    title: str
    cover: str
    description: str
    duration: int
    published: int
    owner_id: int
    owner_name: str
    parts: list[VideoPart] = field(default_factory=list)


def _https(url: str) -> str:
    return re.sub(r"^(http:)?//", "https://", url or "")


def fetch_video(target: VideoTarget) -> VideoInfo:
    """Return public details of one video."""
    key, value = (
        ("aid", target.video_id[2:]) if target.video_id.startswith("av") else ("bvid", target.video_id)
    )
    request = urllib.request.Request(
        "https://api.bilibili.com/x/web-interface/view?" + urlencode({key: value}),
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.bilibili.com/"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            payload = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 412:
            raise BiliBlockedError("B 站暂时限制了读取，请过一会儿再试。") from exc
        raise BiliInfoError(f"读取视频信息失败：HTTP {exc.code}") from exc
    except (OSError, ValueError) as exc:
        raise BiliInfoError(f"读取视频信息失败：{exc}") from exc
    if payload.get("code") != 0 or not payload.get("data"):
        raise BiliInfoError(f"B 站没有返回这个视频：{payload.get('message') or '未知原因'}")
    data = payload["data"]
    return VideoInfo(
        bvid=data["bvid"],
        title=data["title"],
        cover=_https(data.get("pic", "")),
        description=data.get("desc", ""),
        duration=int(data.get("duration") or 0),
        published=int(data.get("pubdate") or 0),
        owner_id=int(data["owner"]["mid"]),
        owner_name=data["owner"]["name"],
        parts=[
            VideoPart(int(p["page"]), p.get("part") or data["title"], int(p.get("duration") or 0))
            for p in data.get("pages") or []
        ]
        or [VideoPart(1, data["title"], int(data.get("duration") or 0))],
    )


def parse_uploader(raw: str) -> int:
    """Parse a numeric UID or a space.bilibili.com link."""
    text = raw.strip()
    if re.fullmatch(r"(?:UID:?\s*)?[0-9]{1,20}", text, re.IGNORECASE):
        return int(re.sub(r"\D", "", text))
    parts = urlsplit(text if "://" in text else f"https://{text}")
    match = re.match(r"/([0-9]{1,20})(?:/|$)", parts.path)
    if parts.hostname == "space.bilibili.com" and match:
        return int(match.group(1))
    raise ValueError("请输入 UP 主的 UID 或空间链接（space.bilibili.com/…）。")


def list_uploads(uploader_id: int, limit: int = 12) -> list[str]:
    """Return BV ids of an uploader's latest videos, newest first."""
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import YoutubeDLError

    options = {
        "quiet": True,
        "no_warnings": True,
        "logtostderr": True,
        "extract_flat": "in_playlist",
        "playlistend": limit,
        "socket_timeout": 20,
    }
    try:
        with YoutubeDL(options) as reader:
            info = reader.extract_info(
                f"https://space.bilibili.com/{int(uploader_id)}/video", download=False
            )
            entries = list((info or {}).get("entries") or [])
    except YoutubeDLError as exc:
        if "412" in str(exc) or "352" in str(exc):
            raise BiliBlockedError("B 站暂时限制了读取，稍后会自动重试。") from exc
        raise BiliInfoError(f"读取 UP 主的视频列表失败：{exc}") from exc
    return [e["id"] for e in entries if re.fullmatch(r"BV[0-9A-Za-z]{10}", e.get("id") or "")]


__all__ = [
    "BiliBlockedError", "BiliInfoError", "VideoInfo", "VideoPart", "fetch_video", "list_uploads", "parse_uploader",
]
