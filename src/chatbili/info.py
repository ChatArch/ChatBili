"""Read public video details and paginate an uploader's video catalog."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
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
    ep_id: int | None = None
    badge: str = ""
    is_trailer: bool = False


_TRAILER_TITLE_RE = re.compile(r"(?:预告|先导|花絮|(?<![A-Za-z0-9])PV(?![A-Za-z0-9]))", re.I)


def is_part_trailer(part: dict | VideoPart) -> bool:
    """Return True when a bangumi part represents a trailer / preview clip."""
    if isinstance(part, VideoPart):
        if part.is_trailer:
            return True
        badge, title, duration = part.badge, part.title, part.duration
    else:
        if part.get("is_trailer"):
            return True
        badge = str(part.get("badge") or "")
        title = str(part.get("title") or "")
        duration = int(part.get("duration") or 0)
    if "预告" in badge or badge.strip().upper() == "PV":
        return True
    if not badge and 0 < duration <= 120 and _TRAILER_TITLE_RE.search(title):
        return True
    return False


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


@dataclass(frozen=True)
class UploadPage:
    videos: list[VideoInfo]
    page: int
    page_size: int
    total: int


def _https(url: str) -> str:
    return re.sub(r"^(http:)?//", "https://", url or "")


def _parse_duration(value: object) -> int:
    if isinstance(value, (int, float)):
        return max(0, int(value))
    text = str(value or "").strip()
    if not text:
        return 0
    if text.isdigit():
        return int(text)
    total = 0
    for part in text.split(":"):
        if not part.isdigit():
            return 0
        total = total * 60 + int(part)
    return total


def _build_bangumi_season_info(season: dict, fallback_id: str) -> VideoInfo:
    from chatbili.native import _duration_seconds

    season_title = str(season.get("season_title") or season.get("title") or fallback_id).strip()
    season_cover = _https(str(season.get("cover") or ""))
    evaluate = str(season.get("evaluate") or "").strip()
    up_info = season.get("up_info") or {}
    owner_id = int(up_info.get("mid") or 0)
    owner_name = str(up_info.get("uname") or season_title or "番剧").strip()

    main_eps = list(season.get("episodes") or [])
    if not main_eps:
        for sec in season.get("section") or []:
            main_eps.extend(sec.get("episodes") or [])
    if not main_eps:
        raise BiliInfoError(f"番剧 {fallback_id} 暂时没有可播放的剧集。")
    season_id = int(season.get("season_id") or 0)
    parts: list[VideoPart] = []
    for idx, ep in enumerate(main_eps, 1):
        eid = int(ep.get("id") or ep.get("ep_id") or 0) or None
        label = str(
            ep.get("show_title")
            or " ".join(p for p in (str(ep.get("title") or ""), str(ep.get("long_title") or "")) if p)
            or f"第{idx}话"
        ).strip()
        dur = _duration_seconds(ep.get("duration"), is_ms=True)
        badge = str(ep.get("badge") or "").strip()
        trailer = bool(
            ep.get("badge_type") == 1
            or "预告" in badge
            or badge.upper() == "PV"
            or (not badge and 0 < dur <= 120 and _TRAILER_TITLE_RE.search(label))
        )
        parts.append(VideoPart(idx, label, dur, ep_id=eid, badge=badge, is_trailer=trailer))
    first_pub = int(main_eps[0].get("pub_time") or 0)
    return VideoInfo(
        bvid=f"ss{season_id}" if season_id else fallback_id,
        title=season_title,
        cover=season_cover or _https(str(main_eps[0].get("cover") or "")),
        description=evaluate,
        duration=parts[0].duration,
        published=first_pub,
        owner_id=owner_id,
        owner_name=owner_name,
        parts=parts,
    )


def _fetch_bangumi_video(target: VideoTarget, *, cookies: Path | None = None) -> VideoInfo:
    from chatbili.native import (
        BiliSession,
        NativeDownloadError,
        _duration_seconds,
        _format_bangumi_episode_title,
        fetch_bangumi_season,
    )

    session = BiliSession(cookies_file=cookies)
    try:
        if target.video_id.startswith("ep"):
            ep_id = int(target.video_id[2:])
            season = fetch_bangumi_season(session, ep_id=ep_id)
        elif target.video_id.startswith("ss"):
            ep_id = None
            season = fetch_bangumi_season(session, season_id=int(target.video_id[2:]))
        else:
            ep_id = None
            season = fetch_bangumi_season(session, media_id=int(target.video_id[2:]))
    except NativeDownloadError as exc:
        if "412" in str(exc):
            raise BiliBlockedError("B 站暂时限制了读取，请过一会儿再试。") from exc
        raise BiliInfoError(f"读取番剧信息失败：{exc}") from exc

    if ep_id is not None:
        season_title = str(season.get("season_title") or season.get("title") or target.video_id).strip()
        season_cover = _https(str(season.get("cover") or ""))
        evaluate = str(season.get("evaluate") or "").strip()
        up_info = season.get("up_info") or {}
        owner_id = int(up_info.get("mid") or 0)
        owner_name = str(up_info.get("uname") or season_title or "番剧").strip()
        pool = list(season.get("episodes") or [])
        for sec in season.get("section") or []:
            pool.extend(sec.get("episodes") or [])
        ep = next((e for e in pool if int(e.get("id") or e.get("ep_id") or 0) == ep_id), None)
        if ep is None:
            raise BiliInfoError(f"B 站番剧里没有找到 ep{ep_id}")
        dur = _duration_seconds(ep.get("duration"), is_ms=True)
        title = _format_bangumi_episode_title(season_title, ep)
        part_title = str(ep.get("show_title") or ep.get("long_title") or ep.get("title") or title).strip()
        badge = str(ep.get("badge") or "").strip()
        trailer = bool(ep.get("badge_type") == 1 or "预告" in badge or badge.upper() == "PV")
        return VideoInfo(
            bvid=f"ep{ep_id}",
            title=title,
            cover=_https(str(ep.get("cover") or "")) or season_cover,
            description=evaluate,
            duration=dur,
            published=int(ep.get("pub_time") or 0),
            owner_id=owner_id,
            owner_name=owner_name,
            parts=[VideoPart(1, part_title, dur, ep_id=ep_id, badge=badge, is_trailer=trailer)],
        )

    return _build_bangumi_season_info(season, target.video_id)


def fetch_bangumi_episode_season(ep_id: int, *, cookies: Path | None = None) -> tuple[VideoInfo, int]:
    """Fetch the full season containing ``ep_id`` and return ``(season_info, matched_page)``."""
    from chatbili.native import BiliSession, NativeDownloadError, fetch_bangumi_season

    session = BiliSession(cookies_file=cookies)
    try:
        season = fetch_bangumi_season(session, ep_id=ep_id)
    except NativeDownloadError as exc:
        if "412" in str(exc):
            raise BiliBlockedError("B 站暂时限制了读取，请过一会儿再试。") from exc
        raise BiliInfoError(f"读取整季番剧信息失败：{exc}") from exc
    info = _build_bangumi_season_info(season, f"ep{ep_id}")
    matched_page = next((p.page for p in info.parts if p.ep_id == ep_id), 1)
    return info, matched_page


def fetch_video(target: VideoTarget, *, cookies: Path | None = None) -> VideoInfo:
    """Return public details of one video or bangumi episode/season."""
    if target.is_bangumi:
        return _fetch_bangumi_video(target, cookies=cookies)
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


def fetch_upload_page(uploader_id: int, page: int = 1, page_size: int = 30) -> UploadPage:
    """Fetch one page of an uploader's videos (full card metadata + total count) via WBI."""
    from yt_dlp import YoutubeDL
    from yt_dlp.extractor.bilibili import BilibiliSpaceVideoIE
    from yt_dlp.utils import ExtractorError, YoutubeDLError

    uid = str(int(uploader_id))
    url = f"https://space.bilibili.com/{uid}/video"
    options = {"quiet": True, "no_warnings": True, "logtostderr": True, "socket_timeout": 20}
    try:
        with YoutubeDL(options) as reader:
            ie = BilibiliSpaceVideoIE(reader)
            spi = ie._download_json("https://api.bilibili.com/x/frontend/finger/spi", "spi", fatal=False) or {}
            spi_data = spi.get("data") or {}
            if spi_data.get("b_3"):
                ie._set_cookie(".bilibili.com", "buvid3", spi_data["b_3"])
            if spi_data.get("b_4"):
                ie._set_cookie(".bilibili.com", "buvid4", spi_data["b_4"])
            query = {
                "keyword": "",
                "mid": uid,
                "order": "pubdate",
                "order_avoided": "true",
                "platform": "web",
                "pn": max(1, int(page)),
                "ps": max(1, min(50, int(page_size))),
                "tid": 0,
                "web_location": "333.1387",
                "special_type": "",
                "index": 0,
                **ie._dm_params,
            }
            payload = ie._download_json(
                "https://api.bilibili.com/x/space/wbi/arc/search",
                uid,
                query=ie._sign_wbi(query, uid),
                headers={
                    "Referer": url,
                    "Origin": "https://space.bilibili.com",
                    "Accept-Language": "en,zh-CN;q=0.9,zh;q=0.8",
                },
            )
    except (ExtractorError, YoutubeDLError) as exc:
        text = str(exc)
        if "412" in text or "352" in text or "-401" in text:
            raise BiliBlockedError("B 站暂时限制了读取，稍后会自动重试。") from exc
        raise BiliInfoError(f"读取 UP 主的视频列表失败：{exc}") from exc

    code = payload.get("code")
    if code in (-401, -352, -412):
        raise BiliBlockedError("B 站暂时限制了读取，稍后会自动重试。")
    if code != 0 or not payload.get("data"):
        raise BiliInfoError(f"读取 UP 主的视频列表失败：{payload.get('message') or f'错误码 {code}'}")

    data = payload["data"]
    page_meta = data.get("page") or {}
    vlist = (data.get("list") or {}).get("vlist") or []
    videos: list[VideoInfo] = []
    for entry in vlist:
        bvid = entry.get("bvid") or ""
        if not re.fullmatch(r"BV[0-9A-Za-z]{10}", bvid):
            continue
        title = str(entry.get("title") or bvid)
        duration = _parse_duration(entry.get("length"))
        videos.append(
            VideoInfo(
                bvid=bvid,
                title=title,
                cover=_https(entry.get("pic") or ""),
                description=str(entry.get("description") or ""),
                duration=duration,
                published=int(entry.get("created") or 0),
                owner_id=int(entry.get("mid") or uploader_id),
                owner_name=str(entry.get("author") or ""),
                parts=[VideoPart(1, title, duration)],
            )
        )
    return UploadPage(
        videos=videos,
        page=int(page_meta.get("pn") or page),
        page_size=int(page_meta.get("ps") or page_size),
        total=int(page_meta.get("count") or len(videos)),
    )


def list_uploads(uploader_id: int, limit: int = 30) -> list[str]:
    """Return BV ids of an uploader's latest videos, newest first."""
    page_size = min(30, max(1, int(limit)))
    collected: list[str] = []
    page_num = 1
    while len(collected) < limit:
        result = fetch_upload_page(uploader_id, page=page_num, page_size=page_size)
        if not result.videos:
            break
        for video in result.videos:
            collected.append(video.bvid)
            if len(collected) >= limit:
                break
        if page_num * result.page_size >= result.total:
            break
        page_num += 1
    return collected


__all__ = [
    "BiliBlockedError", "BiliInfoError", "UploadPage", "VideoInfo", "VideoPart",
    "fetch_upload_page", "fetch_video", "list_uploads", "parse_uploader",
]
