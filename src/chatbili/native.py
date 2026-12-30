"""Clean-room native Bilibili API & multi-threaded ranged downloader.

Supports both UGC videos (BV / av) and Bangumi / PGC episodes & seasons (ep / ss / md):
- WBI-signed UGC playurl (including anonymous try_look 1080P) and PGC bangumi playurl
- P2P/MCDN CDN filtering + 1-byte Range GET probing (avoiding HEAD rejections)
- Multi-threaded ranged HTTP chunk downloading with retry and CDN failover
- Lossless atomic FFmpeg remuxing and direct danmaku XML download
"""

from __future__ import annotations

import concurrent.futures
import gzip
import hashlib
import http.client
import http.cookiejar
import json
import logging
import os
import queue
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from chatbili.mesh import PeerConnection, eligible_peers

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_THREADS = 6
CHUNK_SIZE = 2 * 1024 * 1024  # 2 MiB per ranged HTTP chunk
MAX_RETRIES = 5
RETRYABLE_HTTP_CODES = frozenset({408, 429, 500, 502, 503, 504})

# Known unreliable P2P / MCDN host substrings filtered out of the primary CDN tier.
P2P_HOST_PATTERNS = (
    "mcdn",
    "pcdn",
    "szbdyd.com",
    "mountaintoys.cn",
    "upos-sz-mirror14b.bilivideo.com",
    "nexusedgeio.com",
    "ahdohpiechei.com",
)

# Standard Bilibili WBI mixin index table.
_WBI_MIXIN_TABLE = (
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
    27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
    37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
    22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52,
)

# Web player anti-risk parameters required for try_look=1 1080P stream selection.
_DM_PARAMS = {
    "dm_img_list": "[]",
    "dm_img_str": "V2ViR0wgMS4wIChPcGVuR0wgRVMgMi4wIENocm9taXVtKQ",
    "dm_cover_img_str": "QU5HTEUgKE5WSURJQSkgR2VGb3JjZSBSVFggMzA5MCBEaXJlY3QzRDExIHZzXzVfMCBwc181XzAsIEQzRDExKQ",
    "dm_img_inter": '{"ds":[],"wh":[5330,5610,110],"of":[187,302,79]}',
}

# Mapping from Bilibili quality id (qn) to nominal vertical resolution.
QN_TO_HEIGHT = {
    127: 4320,
    126: 2160,
    125: 2160,
    120: 2160,
    116: 1080,
    112: 1080,
    80: 1080,
    74: 720,
    64: 720,
    32: 480,
    16: 360,
}

# Prefer H.264 (7) for universal playback compatibility, then HEVC (12), then AV1 (13).
CODEC_PRIORITY = (7, 12, 13)


class NativeDownloadError(RuntimeError):
    """Raised when native Bilibili resolution or download fails."""


@dataclass(frozen=True)
class ResolvedEpisode:
    """One concrete downloadable part (UGC page or Bangumi episode)."""

    episode_id: str
    title: str
    cid: int
    bvid: str = ""
    aid: int | None = None
    ep_id: int | None = None
    season_id: int | None = None
    duration: int = 0
    referer: str = "https://www.bilibili.com/"
    is_bangumi: bool = False
    badge: str = ""


@dataclass(frozen=True)
class ProbedStream:
    """Selected CDN URL and exact total byte size discovered via Range probe."""

    url: str
    size: int
    supports_range: bool
    fallbacks: tuple[str, ...] = ()


def sanitize_filename(name: str, max_bytes: int = 150) -> str:
    """Make a safe, compact cross-platform filename stem capped by UTF-8 byte length."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", (name or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    if not cleaned:
        cleaned = "video"
    encoded = cleaned.encode("utf-8")
    if len(encoded) <= max_bytes:
        return cleaned
    return encoded[:max_bytes].decode("utf-8", errors="ignore").rstrip(" ._") or "video"


def rank_cdn_urls(urls: list[str]) -> tuple[list[str], list[str]]:
    """Split candidate URLs into (primary_non_p2p, fallback_p2p), deduplicated in order."""
    primary: list[str] = []
    fallback: list[str] = []
    for url in dict.fromkeys(u for u in urls if u):
        try:
            host = urllib.parse.urlsplit(url).netloc.lower()
        except ValueError:
            host = ""
        if any(pat in host for pat in P2P_HOST_PATTERNS):
            fallback.append(url)
        else:
            primary.append(url)
    return primary, fallback


def extract_stream_urls(stream: dict) -> list[str]:
    """Collect primary and backup URLs from a Bilibili DASH or DURL stream entry."""
    urls: list[str] = []
    for key in ("baseUrl", "base_url", "backupUrl", "backup_url", "url"):
        val = stream.get(key)
        if isinstance(val, str) and val:
            urls.append(val)
        elif isinstance(val, list):
            urls.extend(u for u in val if isinstance(u, str) and u)
    return list(dict.fromkeys(urls))


def _codec_rank(stream: dict) -> int:
    codecid = stream.get("codecid")
    if codecid in CODEC_PRIORITY:
        return CODEC_PRIORITY.index(codecid)
    codecs = str(stream.get("codecs") or "").lower()
    if codecs.startswith("avc"):
        return 0
    if codecs.startswith(("hev", "hvc")):
        return 1
    if codecs.startswith("av01"):
        return 2
    return len(CODEC_PRIORITY)


def _stream_height(stream: dict) -> int:
    height = int(stream.get("height") or 0)
    width = int(stream.get("width") or 0)
    if height and width:
        # Use shorter side so portrait videos obey quality caps consistently.
        return min(height, width)
    if height:
        return height
    return QN_TO_HEIGHT.get(int(stream.get("id") or 0), 0)


def select_dash_video(videos: list[dict], quality: int) -> dict | None:
    """Choose the best DASH video stream capped by ``quality`` (shorter-side pixels)."""
    if not videos:
        return None
    capped = [v for v in videos if _stream_height(v) <= quality]
    pool = capped or videos
    if capped:
        target_height = max(_stream_height(v) for v in pool)
    else:
        target_height = min(_stream_height(v) for v in pool)
    at_height = [v for v in pool if _stream_height(v) == target_height]
    return min(
        at_height,
        key=lambda v: (_codec_rank(v), -int(v.get("id") or 0), -int(v.get("bandwidth") or 0)),
    )


def select_dash_audio(dash: dict) -> dict | None:
    """Choose the best DASH audio stream (preferring standard M4A, then Dolby/FLAC)."""
    audios = list(dash.get("audio") or [])
    if audios:
        return max(audios, key=lambda a: (int(a.get("id") or 0), int(a.get("bandwidth") or 0)))
    flac = (dash.get("flac") or {}).get("audio")
    if isinstance(flac, dict):
        return flac
    dolby = (dash.get("dolby") or {}).get("audio")
    if isinstance(dolby, list) and dolby:
        return max(dolby, key=lambda a: int(a.get("bandwidth") or 0))
    return None


def _parse_content_range_total(header_value: str | None) -> int:
    if not header_value:
        return 0
    total = header_value.rpartition("/")[2].strip()
    return int(total) if total.isdigit() else 0


class BiliSession:
    """Lightweight Bilibili HTTP client with cookie jar, session bootstrap, and WBI signing."""

    def __init__(
        self,
        *,
        cookies_file: str | Path | None = None,
        cookies_from_browser: str | None = None,
        timeout: float = 20.0,
    ) -> None:
        self.timeout = timeout
        self.mesh_peers: tuple[str, ...] = ()
        self.range_bytes: dict[str, int] = {}
        self.unavailable_peers: set[str] = set()
        self.cookiejar: http.cookiejar.CookieJar = http.cookiejar.CookieJar()
        self._opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cookiejar))
        self._lock = threading.Lock()
        self._wbi_key: str | None = None
        self._bootstrapped = False

        if cookies_file:
            self._load_cookies_file(Path(cookies_file).expanduser())
        if cookies_from_browser:
            self._load_browser_cookies(cookies_from_browser)

    def _load_cookies_file(self, path: Path) -> None:
        if not path.is_file():
            raise NativeDownloadError(f"Cookie file not found: {path}")
        jar = http.cookiejar.MozillaCookieJar(str(path))
        try:
            jar.load(ignore_discard=True, ignore_expires=True)
        except Exception as exc:
            raise NativeDownloadError(f"Could not read cookie file {path}: {exc}") from exc
        for cookie in jar:
            self.cookiejar.set_cookie(cookie)

    def _load_browser_cookies(self, browser: str) -> None:
        try:
            from yt_dlp.cookies import extract_cookies_from_browser

            jar = extract_cookies_from_browser(browser)
        except Exception as exc:
            raise NativeDownloadError(f"Could not load cookies from browser {browser!r}: {exc}") from exc
        for cookie in jar:
            self.cookiejar.set_cookie(cookie)

    @property
    def is_logged_in(self) -> bool:
        return any(
            c.name == "SESSDATA" and c.value and "bilibili.com" in (c.domain or "")
            for c in self.cookiejar
        )

    def _has_cookie(self, name: str) -> bool:
        return any(c.name == name and c.value for c in self.cookiejar)

    def _headers(self, referer: str = "https://www.bilibili.com/", extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {
            "User-Agent": USER_AGENT,
            "Referer": referer,
            "Origin": "https://www.bilibili.com",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }
        if extra:
            headers.update(extra)
        return headers

    def open_url(
        self,
        url: str,
        *,
        referer: str = "https://www.bilibili.com/",
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ):
        req = urllib.request.Request(url, headers=self._headers(referer, headers))
        return self._opener.open(req, timeout=timeout or self.timeout)

    def get_bytes(self, url: str, *, referer: str = "https://www.bilibili.com/") -> bytes:
        try:
            with self.open_url(url, referer=referer) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            raise NativeDownloadError(f"HTTP {exc.code} fetching {url}") from exc
        except OSError as exc:
            raise NativeDownloadError(f"Network error fetching {url}: {exc}") from exc

    def get_json(self, url: str, *, referer: str = "https://www.bilibili.com/") -> dict:
        raw = self.get_bytes(url, referer=referer)
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise NativeDownloadError(f"Invalid JSON response from {url}") from exc
        if not isinstance(data, dict):
            raise NativeDownloadError(f"Unexpected JSON payload from {url}")
        return data

    def ensure_session_cookies(self) -> None:
        """Bootstrap buvid3 / b_nut cookies so anonymous 1080P try_look works cleanly."""
        with self._lock:
            if self._bootstrapped:
                return
            self._bootstrapped = True
            if self._has_cookie("buvid3") and self._has_cookie("b_nut"):
                return
            try:
                with self.open_url("https://www.bilibili.com/", timeout=15) as resp:
                    resp.read(4096)
            except Exception:
                pass
            if not self._has_cookie("buvid3"):
                try:
                    spi = self.get_json("https://api.bilibili.com/x/frontend/finger/spi").get("data") or {}
                    for cname, key in (("buvid3", "b_3"), ("buvid4", "b_4")):
                        val = spi.get(key)
                        if val:
                            self.cookiejar.set_cookie(
                                http.cookiejar.Cookie(
                                    version=0, name=cname, value=str(val), port=None, port_specified=False,
                                    domain=".bilibili.com", domain_specified=True, domain_initial_dot=True,
                                    path="/", path_specified=True, secure=False, expires=None, discard=True,
                                    comment=None, comment_url=None, rest={}, rfc2109=False,
                                )
                            )
                except Exception:
                    pass

    def wbi_mixin_key(self) -> str:
        """Fetch and cache the 32-char WBI signing key from /x/web-interface/nav."""
        with self._lock:
            if self._wbi_key:
                return self._wbi_key
            payload = self.get_json("https://api.bilibili.com/x/web-interface/nav")
            wbi = (payload.get("data") or {}).get("wbi_img") or {}
            img_url = str(wbi.get("img_url") or "")
            sub_url = str(wbi.get("sub_url") or "")
            img_key = img_url.rsplit("/", 1)[-1].split(".")[0] if img_url else ""
            sub_key = sub_url.rsplit("/", 1)[-1].split(".")[0] if sub_url else ""
            raw = img_key + sub_key
            if len(raw) <= max(_WBI_MIXIN_TABLE):
                raise NativeDownloadError("Could not obtain Bilibili WBI signing keys.")
            self._wbi_key = "".join(raw[i] for i in _WBI_MIXIN_TABLE)[:32]
            return self._wbi_key

    def sign_wbi(self, params: dict[str, object]) -> str:
        """Return a WBI-signed query string."""
        mixin = self.wbi_mixin_key()
        signed: dict[str, str] = {}
        for key, value in sorted({**params, "wts": int(time.time())}.items()):
            signed[str(key)] = "".join(ch for ch in str(value) if ch not in "!'()*")
        encoded = urllib.parse.urlencode(signed)
        signed["w_rid"] = hashlib.md5((encoded + mixin).encode("utf-8")).hexdigest()
        return urllib.parse.urlencode(signed)

    def probe_stream_url(self, urls: list[str], *, referer: str) -> ProbedStream:
        """Probe candidate CDN URLs using a 1-byte Range GET (never HEAD)."""
        primary, fallback = rank_cdn_urls(urls)
        if self.mesh_peers:
            primary.sort(key=lambda url: not eligible_peers(self.mesh_peers, url))
        ordered = primary + fallback
        if not ordered:
            raise NativeDownloadError("No downloadable stream URLs were returned by Bilibili.")
        errors: list[str] = []
        dns_failure = None
        for idx, url in enumerate(ordered):
            try:
                req = urllib.request.Request(
                    url,
                    headers={
                        "User-Agent": USER_AGENT,
                        "Referer": referer,
                        "Range": "bytes=0-0",
                    },
                )
                with self._opener.open(req, timeout=15) as resp:
                    ctype = (resp.headers.get("Content-Type") or "").lower()
                    if not ctype or "text" in ctype or "json" in ctype:
                        errors.append(f"{urllib.parse.urlsplit(url).netloc}: unexpected content-type {ctype!r}")
                        continue
                    status = getattr(resp, "status", 200)
                    total = _parse_content_range_total(resp.headers.get("Content-Range"))
                    supports_range = status == 206 and total > 0
                    if total <= 0:
                        clen = resp.headers.get("Content-Length") or ""
                        total = int(clen) if clen.isdigit() else 0
                    if total < 256 and supports_range:
                        errors.append(f"{urllib.parse.urlsplit(url).netloc}: tiny file size {total}")
                        continue
                    remaining = tuple(ordered[idx + 1 :])
                    return ProbedStream(url=url, size=total, supports_range=supports_range, fallbacks=remaining)
            except urllib.error.HTTPError as exc:
                errors.append(f"{urllib.parse.urlsplit(url).netloc}: HTTP {exc.code}")
            except OSError as exc:
                cause = getattr(exc, "reason", exc)
                if isinstance(cause, socket.gaierror) and cause.errno == socket.EAI_AGAIN:
                    dns_failure = cause
                errors.append(f"{urllib.parse.urlsplit(url).hostname}: {type(exc).__name__}")
        raise NativeDownloadError("All Bilibili CDN candidates failed probe: " + "; ".join(errors[:5])) from dns_failure


# ---------------------------------------------------------------------------
# Metadata & PlayURL resolution
# ---------------------------------------------------------------------------


def resolve_media_to_season_id(session: BiliSession, media_id: int) -> int:
    payload = session.get_json(
        f"https://api.bilibili.com/pgc/review/user?media_id={media_id}",
        referer=f"https://www.bilibili.com/bangumi/media/md{media_id}",
    )
    if payload.get("code") != 0:
        raise NativeDownloadError(f"Could not resolve bangumi md{media_id}: {payload.get('message') or payload.get('code')}")
    season_id = ((payload.get("result") or {}).get("media") or {}).get("season_id")
    if not season_id:
        raise NativeDownloadError(f"Bangumi md{media_id} returned no season_id.")
    return int(season_id)


def fetch_bangumi_season(
    session: BiliSession,
    *,
    ep_id: int | None = None,
    season_id: int | None = None,
    media_id: int | None = None,
) -> dict:
    if media_id is not None and season_id is None and ep_id is None:
        season_id = resolve_media_to_season_id(session, media_id)
    if ep_id is not None:
        query = f"ep_id={ep_id}"
        referer = f"https://www.bilibili.com/bangumi/play/ep{ep_id}"
    elif season_id is not None:
        query = f"season_id={season_id}"
        referer = f"https://www.bilibili.com/bangumi/play/ss{season_id}"
    else:
        raise ValueError("One of ep_id, season_id, or media_id is required.")
    payload = session.get_json(f"https://api.bilibili.com/pgc/view/web/season?{query}", referer=referer)
    if payload.get("code") != 0 or not payload.get("result"):
        raise NativeDownloadError(
            f"Could not read bangumi metadata ({query}): {payload.get('message') or payload.get('code')}"
        )
    return payload["result"]


def _format_bangumi_episode_title(season_title: str, ep: dict) -> str:
    share_copy = str(ep.get("share_copy") or "").strip()
    if share_copy:
        return share_copy
    show_title = str(ep.get("show_title") or "").strip()
    if show_title:
        return f"{season_title} {show_title}".strip() if season_title else show_title
    ep_num = str(ep.get("title") or "").strip()
    long_title = str(ep.get("long_title") or "").strip()
    parts = [p for p in (season_title, ep_num, long_title) if p]
    return " ".join(parts) or f"ep{ep.get('id') or ''}"


def _duration_seconds(raw_ms_or_sec: object, *, is_ms: bool = False) -> int:
    try:
        val = int(raw_ms_or_sec or 0)
    except (TypeError, ValueError):
        return 0
    if val <= 0:
        return 0
    return max(1, val // 1000) if is_ms else val


def _episode_from_bangumi_dict(season: dict, ep: dict) -> ResolvedEpisode:
    season_title = str(season.get("season_title") or season.get("title") or "").strip()
    ep_id = int(ep.get("id") or ep.get("ep_id") or 0)
    cid = int(ep.get("cid") or 0)
    if not ep_id or not cid:
        raise NativeDownloadError(f"Bangumi episode is missing ep_id or cid: {ep.get('title')!r}")
    return ResolvedEpisode(
        episode_id=f"ep{ep_id}",
        title=_format_bangumi_episode_title(season_title, ep),
        cid=cid,
        bvid=str(ep.get("bvid") or ""),
        aid=int(ep["aid"]) if ep.get("aid") else None,
        ep_id=ep_id,
        season_id=int(season.get("season_id") or 0) or None,
        duration=_duration_seconds(ep.get("duration"), is_ms=True),
        referer=f"https://www.bilibili.com/bangumi/play/ep{ep_id}",
        is_bangumi=True,
        badge=str(ep.get("badge") or ""),
    )


def resolve_episodes(session: BiliSession, video_id: str, page: int | None = None) -> list[ResolvedEpisode]:
    """Resolve a BV/av/ep/ss/md id into one or more concrete downloadable episodes."""
    if video_id.startswith("ep"):
        ep_id = int(video_id[2:])
        season = fetch_bangumi_season(session, ep_id=ep_id)
        if page is not None:
            main_eps = list(season.get("episodes") or [])
            if page < 1 or page > len(main_eps):
                # For explicit ep<id> with page=1 (e.g. ChatBili web cache), match ep_id directly.
                if page == 1:
                    pass
                else:
                    raise NativeDownloadError(f"Episode {page} out of range (1..{len(main_eps)}).")
            else:
                # If ep_id is requested with page=1, prefer matching that exact ep_id rather than episode #1!
                if page != 1:
                    return [_episode_from_bangumi_dict(season, main_eps[page - 1])]
        pool = list(season.get("episodes") or [])
        for section in season.get("section") or []:
            pool.extend(section.get("episodes") or [])
        for ep in pool:
            if int(ep.get("id") or ep.get("ep_id") or 0) == ep_id:
                return [_episode_from_bangumi_dict(season, ep)]
        raise NativeDownloadError(f"Episode ep{ep_id} was not found in season metadata.")

    if video_id.startswith(("ss", "md")):
        if video_id.startswith("ss"):
            season = fetch_bangumi_season(session, season_id=int(video_id[2:]))
        else:
            season = fetch_bangumi_season(session, media_id=int(video_id[2:]))
        main_eps = list(season.get("episodes") or [])
        if not main_eps:
            for section in season.get("section") or []:
                main_eps.extend(section.get("episodes") or [])
        if not main_eps:
            raise NativeDownloadError(f"Bangumi {video_id} has no downloadable episodes.")
        if page is not None:
            if page < 1 or page > len(main_eps):
                raise NativeDownloadError(f"Episode {page} out of range for {video_id} (1..{len(main_eps)}).")
            return [_episode_from_bangumi_dict(season, main_eps[page - 1])]
        return [_episode_from_bangumi_dict(season, ep) for ep in main_eps]

    # UGC video (BV... or av...)
    key, value = ("aid", video_id[2:]) if video_id.startswith("av") else ("bvid", video_id)
    payload = session.get_json(
        "https://api.bilibili.com/x/web-interface/view?" + urllib.parse.urlencode({key: value}),
        referer=f"https://www.bilibili.com/video/{video_id}/",
    )
    if payload.get("code") != 0 or not payload.get("data"):
        raise NativeDownloadError(
            f"Could not read video {video_id}: {payload.get('message') or payload.get('code')}"
        )
    data = payload["data"]
    bvid = str(data.get("bvid") or video_id)
    aid = int(data["aid"]) if data.get("aid") else None
    base_title = str(data.get("title") or bvid)
    pages = list(data.get("pages") or [])
    if not pages:
        redirect = str(data.get("redirect_url") or "")
        if match := re.search(r"/bangumi/play/ep([0-9]+)", redirect):
            return resolve_episodes(session, f"ep{match.group(1)}", page=page)
        cid = int(data.get("cid") or 0)
        if not cid:
            raise NativeDownloadError(f"Video {bvid} returned no playable parts.")
        pages = [{"page": 1, "cid": cid, "part": base_title, "duration": data.get("duration") or 0}]

    if page is not None:
        matched = [p for p in pages if int(p.get("page") or 0) == page]
        if not matched:
            if 1 <= page <= len(pages):
                matched = [pages[page - 1]]
            else:
                raise NativeDownloadError(f"Part {page} out of range for {bvid} (1..{len(pages)}).")
        selected = matched
    else:
        selected = pages

    multi = len(pages) > 1
    result: list[ResolvedEpisode] = []
    for p in selected:
        pnum = int(p.get("page") or 1)
        cid = int(p.get("cid") or 0)
        part_name = str(p.get("part") or "").strip()
        title = f"{base_title} p{pnum:02d} {part_name}".strip() if multi else base_title
        ep_id_str = f"{bvid}_p{pnum}" if multi else bvid
        result.append(
            ResolvedEpisode(
                episode_id=ep_id_str,
                title=title,
                cid=cid,
                bvid=bvid,
                aid=aid,
                duration=_duration_seconds(p.get("duration") or data.get("duration")),
                referer=f"https://www.bilibili.com/video/{bvid}/?p={pnum}" if multi else f"https://www.bilibili.com/video/{bvid}/",
                is_bangumi=False,
            )
        )
    return result


def _quality_to_qn(quality: int, *, logged_in: bool) -> int:
    if quality >= 2160:
        return 127 if logged_in else 120
    if quality >= 1080:
        return 116 if logged_in else 80
    if quality >= 720:
        return 74 if logged_in else 64
    if quality >= 480:
        return 32
    return 16


def _max_dash_height(play_data: dict) -> int:
    videos = (play_data.get("dash") or {}).get("video") or []
    return max((_stream_height(v) for v in videos), default=0)


def _fetch_ugc_playurl(session: BiliSession, bvid: str, cid: int, *, referer: str, quality: int, qn: int | None = None) -> dict:
    session.ensure_session_cookies()
    params: dict[str, object] = {
        "bvid": bvid,
        "cid": cid,
        "fnval": 4048,
        "fnver": 0,
        "fourk": 1,
        **_DM_PARAMS,
    }
    if qn is not None:
        params["qn"] = qn
    elif session.is_logged_in:
        params["qn"] = 127
    else:
        params["try_look"] = 1
    url = "https://api.bilibili.com/x/player/wbi/playurl?" + session.sign_wbi(params)
    payload = session.get_json(url, referer=referer)
    if payload.get("code") != 0 or not payload.get("data"):
        raise NativeDownloadError(
            f"Could not fetch stream info for {bvid}: {payload.get('message') or payload.get('code')}"
        )
    data = payload["data"]

    # Bili23-style on-demand supplement: some older videos omit lower tiers when qn=127 is requested.
    if qn is None and session.is_logged_in and isinstance(data.get("dash"), dict):
        videos = list(data["dash"].get("video") or [])
        declared = [
            int(f["quality"])
            for f in (data.get("support_formats") or [])
            if isinstance(f, dict) and isinstance(f.get("quality"), int)
        ]
        present_qns = {int(v.get("id") or 0) for v in videos}
        highest_returned = max(present_qns, default=0)
        desired_qn = _quality_to_qn(quality, logged_in=True)
        missing_targets = [
            q for q in declared
            if q <= highest_returned and q not in present_qns and QN_TO_HEIGHT.get(q, 0) <= quality
        ]
        if desired_qn not in present_qns and missing_targets:
            sup_qn = max(missing_targets)
            try:
                sup = _fetch_ugc_playurl(session, bvid, cid, referer=referer, quality=quality, qn=sup_qn)
                sup_videos = (sup.get("dash") or {}).get("video") or []
                if sup_videos:
                    data["dash"]["video"] = videos + sup_videos
            except NativeDownloadError:
                pass
    return data


def _fetch_bangumi_playurl(session: BiliSession, ep: ResolvedEpisode, *, quality: int) -> dict:
    session.ensure_session_cookies()
    params: dict[str, object] = {
        "ep_id": ep.ep_id,
        "cid": ep.cid,
        "qn": 127 if session.is_logged_in else _quality_to_qn(quality, logged_in=False),
        "fnver": 0,
        "fnval": 4048,
        "fourk": 1,
        "try_look": 1,
    }
    if ep.bvid:
        params["bvid"] = ep.bvid
    url = "https://api.bilibili.com/pgc/player/web/playurl?" + urllib.parse.urlencode(params)
    payload = session.get_json(url, referer=ep.referer)
    code = payload.get("code")
    if code != 0 or not payload.get("result"):
        msg = payload.get("message") or f"code {code}"
        if code == -10403:
            raise NativeDownloadError(
                f"Bangumi {ep.episode_id} requires login/VIP or is region-restricted ({msg}). "
                "Try --cookies-from-browser or --cookies."
            )
        raise NativeDownloadError(f"Could not fetch bangumi stream for {ep.episode_id}: {msg}")
    result = payload["result"]

    is_preview = bool(result.get("is_preview"))
    if is_preview:
        if session.is_logged_in:
            raise NativeDownloadError(
                f"Bangumi {ep.episode_id} only returned a preview stream (VIP or region limit)."
            )
        raise NativeDownloadError(
            f"该集（{ep.episode_id}）为大会员专享，未登录仅能试看；请先在「我的主页 · 设置」扫码登录 B 站（或使用 chatbili auth login）后再缓存/下载。"
        )

    # Free full bangumi episodes often cap anonymous PGC playurl at 480P while allowing
    # 1080P via WBI playurl with try_look=1. Verify timelength matches before upgrading.
    if not session.is_logged_in and not is_preview and ep.bvid and _max_dash_height(result) < quality:
        try:
            wbi_data = _fetch_ugc_playurl(session, ep.bvid, ep.cid, referer=ep.referer, quality=quality)
            pgc_len = int(result.get("timelength") or 0)
            wbi_len = int(wbi_data.get("timelength") or 0)
            same_length = not pgc_len or not wbi_len or abs(wbi_len - pgc_len) <= 5000
            if same_length and _max_dash_height(wbi_data) > _max_dash_height(result):
                return wbi_data
        except NativeDownloadError:
            pass
    return result


# ---------------------------------------------------------------------------
# Multi-threaded ranged HTTP downloading + FFmpeg muxing + Danmaku XML
# ---------------------------------------------------------------------------


def _download_single_stream(
    session: BiliSession,
    urls: list[str],
    dest: Path,
    *,
    referer: str,
    on_bytes: Callable[[int], None] | None = None,
) -> int:
    last_err: Exception | None = None
    for url in urls:
        for attempt in range(MAX_RETRIES):
            written = 0
            try:
                req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Referer": referer})
                with session._opener.open(req, timeout=30) as resp, dest.open("wb") as out:
                    while True:
                        buf = resp.read(65536)
                        if not buf:
                            break
                        out.write(buf)
                        written += len(buf)
                        if on_bytes:
                            on_bytes(len(buf))
                return written
            except urllib.error.HTTPError as exc:
                last_err = exc
                if on_bytes and written:
                    on_bytes(-written)
                if exc.code not in RETRYABLE_HTTP_CODES:
                    break
                time.sleep(min(2**attempt, 16))
            except OSError as exc:
                last_err = exc
                if on_bytes and written:
                    on_bytes(-written)
                time.sleep(min(2**attempt, 16))
    raise NativeDownloadError(f"Failed downloading stream: {last_err}")


def download_stream(
    session: BiliSession,
    urls: list[str],
    dest: Path,
    *,
    referer: str,
    threads: int = DEFAULT_THREADS,
    on_bytes: Callable[[int], None] | None = None,
) -> int:
    """Probe CDN candidates and download one media stream using ranged parallel chunks."""
    probed = session.probe_stream_url(urls, referer=referer)
    candidate_urls = [probed.url, *probed.fallbacks]
    workers = max(1, int(threads))

    if not probed.supports_range or probed.size < CHUNK_SIZE or workers == 1:
        return _download_single_stream(session, candidate_urls, dest, referer=referer, on_bytes=on_bytes)

    pending: queue.SimpleQueue[tuple[int, int]] = queue.SimpleQueue()
    for start in range(0, probed.size, CHUNK_SIZE):
        pending.put((start, min(start + CHUNK_SIZE, probed.size) - 1))

    # Only use alternate URLs from the same stream in the authorized play response.
    # A CDN redirect must never expand the set of hosts or expose the signed request.
    mesh_urls = [u for u in candidate_urls if eligible_peers(session.mesh_peers, u)]
    peers = ([p for p in eligible_peers(session.mesh_peers, mesh_urls[0])
              if p not in session.unavailable_peers] if mesh_urls else [])
    # Each lane claims the next unassigned range. Faster exits naturally take more work.
    direct_count = min(workers, pending.qsize())
    peer_count = min(3 * len(peers), pending.qsize() // 2)
    context = ssl.create_default_context() if peer_count else None
    file_lock = threading.Lock()
    stop_event = threading.Event()
    counts: dict[str, int] = {}
    started = time.monotonic()
    with dest.open("wb") as fp:
        fp.truncate(probed.size)

        def write_range(resp, start: int, end: int, route: str) -> None:
            expected = end - start + 1
            cr = resp.headers.get("Content-Range", "")
            length = resp.headers.get("Content-Length")
            if (resp.status != 206 or cr.lower() != f"bytes {start}-{end}/{probed.size}"
                    or (length is not None and length != str(expected))
                    or resp.headers.get("Content-Encoding", "identity").lower() != "identity"):
                raise NativeDownloadError("Incorrect CDN range response")
            # Validate a complete bounded chunk before counting or committing it.
            data = resp.read(expected + 1)
            if len(data) != expected:
                raise NativeDownloadError("Incorrect CDN range length")
            with file_lock:
                fp.seek(start)
                fp.write(data)
                counts[route] = counts.get(route, 0) + expected
            if on_bytes:
                on_bytes(expected)

        def direct(start: int, end: int) -> None:
            last_err = "no available CDN"
            for url in candidate_urls:
                for attempt in range(MAX_RETRIES):
                    if stop_event.is_set():
                        return
                    try:
                        req = urllib.request.Request(url, headers={
                            "User-Agent": USER_AGENT, "Referer": referer, "Range": f"bytes={start}-{end}",
                        })
                        with session._opener.open(req, timeout=30) as resp:
                            write_range(resp, start, end, "local")
                        return
                    except urllib.error.HTTPError as exc:
                        last_err = f"HTTP {exc.code}"
                        if exc.code not in RETRYABLE_HTTP_CODES:
                            break
                    except (OSError, NativeDownloadError, http.client.HTTPException) as exc:
                        last_err = type(exc).__name__
                    if attempt + 1 < MAX_RETRIES:
                        stop_event.wait(min(2**attempt, 16))
            stop_event.set()
            raise NativeDownloadError(f"Chunk {start}-{end} failed across all CDN candidates: {last_err}")

        def lane(peer: str | None) -> None:
            sources = iter(mesh_urls)
            conn = PeerConnection(peer, next(sources), context) if peer and context else None
            try:
                while not stop_event.is_set():
                    try:
                        start, end = pending.get_nowait()
                    except queue.Empty:
                        return
                    if conn is None:
                        direct(start, end)
                        continue
                    try:
                        while True:
                            with conn.get_range(start, end, referer, USER_AGENT) as resp:
                                if resp.status not in (301, 302, 303, 307, 308):
                                    write_range(resp, start, end, peer)
                                    break
                            alternate = next(sources, None)
                            if alternate is None:
                                raise NativeDownloadError("No remaining authorized CDN mirror")
                            conn.close()
                            conn = PeerConnection(peer, alternate, context)
                    except (OSError, NativeDownloadError, http.client.HTTPException, ValueError):
                        # Keep good ranges and avoid a second timeout on the audio track.
                        with file_lock:
                            session.unavailable_peers.add(peer)
                        direct(start, end)
                        return
            finally:
                if conn is not None:
                    conn.close()

        routes = [peers[i % len(peers)] for i in range(peer_count)] + [None] * direct_count
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(routes)) as pool:
            futures = [pool.submit(lane, peer) for peer in routes]
            for fut in concurrent.futures.as_completed(futures):
                fut.result()

    if sum(counts.values()) != probed.size:
        raise NativeDownloadError("Not all CDN ranges were completed")
    for route, count in counts.items():
        session.range_bytes[route] = session.range_bytes.get(route, 0) + count
    if peers:
        logging.getLogger("chatbili.cache").info("CDN range bytes %s in %.2f s", counts, time.monotonic() - started)
    actual = dest.stat().st_size
    if actual != probed.size:
        raise NativeDownloadError(f"Downloaded stream size mismatch: got {actual}, expected {probed.size}")
    return actual


def _run_ffmpeg(ffmpeg: str, args: list[str]) -> None:
    proc = subprocess.run(
        [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", *args],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or f"exit code {proc.returncode}").strip()
        raise NativeDownloadError(f"ffmpeg failed: {detail[:300]}")


def _decode_danmaku_bytes(raw: bytes) -> str:
    if not raw:
        return ""
    for wbits in (-zlib.MAX_WBITS, zlib.MAX_WBITS | 32):
        try:
            return zlib.decompress(raw, wbits).decode("utf-8", errors="replace")
        except zlib.error:
            pass
    try:
        return gzip.decompress(raw).decode("utf-8", errors="replace")
    except OSError:
        return raw.decode("utf-8", errors="replace")


def download_danmaku_xml(session: BiliSession, cid: int, output_path: Path) -> Path | None:
    """Download danmaku XML for a given cid from comment.bilibili.com."""
    url = f"https://comment.bilibili.com/{cid}.xml"
    try:
        raw = session.get_bytes(url)
    except NativeDownloadError as exc:
        if "HTTP 404" in str(exc):
            return None
        raise
    text = _decode_danmaku_bytes(raw)
    if "<i" not in text and "<d " not in text:
        return None
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_path.with_suffix(output_path.suffix + ".part")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(output_path)
    return output_path


def download_episode_native(
    session: BiliSession,
    ep: ResolvedEpisode,
    output_dir: Path,
    *,
    quality: int,
    audio_only: bool,
    danmaku: bool,
    threads: int,
    ffmpeg: str,
    on_progress: Callable[[int], None] | None = None,
) -> tuple[Path, int | None, Path | None]:
    """Download one resolved episode (DASH or DURL) and return (media_path, height, danmaku_path)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{sanitize_filename(ep.title)} [{ep.episode_id}]"
    ext = "m4a" if audio_only else "mp4"
    final_path = output_dir / f"{stem}.{ext}"

    danmaku_path: Path | None = None
    if danmaku:
        danmaku_path = download_danmaku_xml(session, ep.cid, output_dir / f"{stem}.danmaku.xml")

    if final_path.is_file() and final_path.stat().st_size > 0:
        return final_path, None, danmaku_path

    play_data = (
        _fetch_bangumi_playurl(session, ep, quality=quality)
        if ep.is_bangumi
        else _fetch_ugc_playurl(session, ep.bvid, ep.cid, referer=ep.referer, quality=quality)
    )

    progress_lock = threading.Lock()
    total_downloaded = 0

    def add_bytes(delta: int) -> None:
        nonlocal total_downloaded
        if on_progress is None:
            return
        with progress_lock:
            total_downloaded = max(0, total_downloaded + delta)
            on_progress(total_downloaded)

    with tempfile.TemporaryDirectory(prefix=".chatbili-", dir=str(output_dir)) as tmp_str:
        tmp_dir = Path(tmp_str)
        dash = play_data.get("dash")
        durl = play_data.get("durl") or []

        if isinstance(dash, dict) and (dash.get("video") or dash.get("audio")):
            audio_stream = select_dash_audio(dash)
            if audio_only:
                if not audio_stream:
                    raise NativeDownloadError(f"No audio stream found for {ep.episode_id}.")
                raw_audio = tmp_dir / "audio.m4s"
                download_stream(
                    session, extract_stream_urls(audio_stream), raw_audio,
                    referer=ep.referer, threads=threads, on_bytes=add_bytes,
                )
                part_out = tmp_dir / f"out.{ext}"
                _run_ffmpeg(ffmpeg, ["-i", str(raw_audio), "-c", "copy", "-movflags", "+faststart", str(part_out)])
                part_out.replace(final_path)
                return final_path, None, danmaku_path

            video_stream = select_dash_video(list(dash.get("video") or []), quality)
            if not video_stream:
                raise NativeDownloadError(f"No video stream found for {ep.episode_id}.")
            height = _stream_height(video_stream) or None
            raw_video = tmp_dir / "video.m4s"
            download_stream(
                session, extract_stream_urls(video_stream), raw_video,
                referer=ep.referer, threads=threads, on_bytes=add_bytes,
            )
            part_out = tmp_dir / f"out.{ext}"
            if audio_stream:
                raw_audio = tmp_dir / "audio.m4s"
                download_stream(
                    session, extract_stream_urls(audio_stream), raw_audio,
                    referer=ep.referer, threads=threads, on_bytes=add_bytes,
                )
                _run_ffmpeg(
                    ffmpeg,
                    ["-i", str(raw_video), "-i", str(raw_audio), "-c", "copy", "-movflags", "+faststart", str(part_out)],
                )
            else:
                _run_ffmpeg(ffmpeg, ["-i", str(raw_video), "-c", "copy", "-movflags", "+faststart", str(part_out)])
            part_out.replace(final_path)
            return final_path, height, danmaku_path

        if durl:
            seg_paths: list[Path] = []
            for idx, entry in enumerate(durl):
                seg = tmp_dir / f"seg_{idx}.media"
                download_stream(
                    session, extract_stream_urls(entry), seg,
                    referer=ep.referer, threads=threads, on_bytes=add_bytes,
                )
                seg_paths.append(seg)
            height = QN_TO_HEIGHT.get(int(play_data.get("quality") or 0))
            part_out = tmp_dir / f"out.{ext}"
            if len(seg_paths) == 1:
                if audio_only:
                    _run_ffmpeg(ffmpeg, ["-i", str(seg_paths[0]), "-vn", "-c:a", "copy", str(part_out)])
                else:
                    _run_ffmpeg(ffmpeg, ["-i", str(seg_paths[0]), "-c", "copy", "-movflags", "+faststart", str(part_out)])
            else:
                concat_file = tmp_dir / "concat.txt"
                concat_file.write_text(
                    "".join(f"file '{p.name}'\n" for p in seg_paths), encoding="utf-8"
                )
                args = ["-f", "concat", "-safe", "0", "-i", str(concat_file)]
                args += ["-vn", "-c:a", "copy", str(part_out)] if audio_only else ["-c", "copy", "-movflags", "+faststart", str(part_out)]
                _run_ffmpeg(ffmpeg, args)
            part_out.replace(final_path)
            return final_path, None if audio_only else height, danmaku_path

    raise NativeDownloadError(f"Bilibili returned neither DASH nor DURL streams for {ep.episode_id}.")
