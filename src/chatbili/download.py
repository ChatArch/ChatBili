"""Download Bilibili videos and bangumi by BV/av/ep/ss/md id, URL, or b23.tv link."""

from __future__ import annotations

import re
import shutil
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from chatbili.auth import resolve_default_cookie_file
from chatbili.native import (
    BiliSession,
    DEFAULT_THREADS,
    NativeDownloadError,
    download_danmaku_xml,
    download_episode_native,
    resolve_episodes,
)

DEFAULT_QUALITY = 1080
DEFAULT_ENGINE: Literal["native", "yt-dlp"] = "native"

_BV_RE = re.compile(r"[Bb][Vv](1[0-9A-Za-z]{9})")
_AV_RE = re.compile(r"[Aa][Vv]([0-9]+)")
_EP_RE = re.compile(r"[Ee][Pp]([0-9]+)")
_SS_RE = re.compile(r"[Ss][Ss]([0-9]+)")
_MD_RE = re.compile(r"[Mm][Dd]([0-9]+)")


class BiliDownloadError(RuntimeError):
    """A video or bangumi episode could not be resolved or downloaded."""


@dataclass(frozen=True)
class VideoTarget:
    """A Bilibili id (``BV...``, ``av...``, ``ep...``, ``ss...``, or ``md...``) with optional 1-based part."""

    video_id: str
    page: int | None = None

    @property
    def is_bangumi(self) -> bool:
        return self.video_id.startswith(("ep", "ss", "md"))

    @property
    def url(self) -> str:
        if self.video_id.startswith("ep"):
            return f"https://www.bilibili.com/bangumi/play/{self.video_id}"
        if self.video_id.startswith("ss"):
            return f"https://www.bilibili.com/bangumi/play/{self.video_id}"
        if self.video_id.startswith("md"):
            return f"https://www.bilibili.com/bangumi/media/{self.video_id}"
        base = f"https://www.bilibili.com/video/{self.video_id}/"
        return f"{base}?p={self.page}" if self.page else base


@dataclass(frozen=True)
class DownloadedVideo:
    """One downloaded part or episode. ``height`` is None for audio-only downloads."""

    video_id: str
    title: str
    path: Path
    height: int | None = None
    danmaku_path: Path | None = None
    mesh_bytes: int = 0


def _host_matches(host: str | None, domain: str) -> bool:
    return bool(host) and (host == domain or host.endswith(f".{domain}"))


def _parse_id(text: str) -> str | None:
    if match := _BV_RE.fullmatch(text):
        return f"BV{match.group(1)}"
    if match := _AV_RE.fullmatch(text):
        return f"av{match.group(1)}"
    if match := _EP_RE.fullmatch(text):
        return f"ep{match.group(1)}"
    if match := _SS_RE.fullmatch(text):
        return f"ss{match.group(1)}"
    if match := _MD_RE.fullmatch(text):
        return f"md{match.group(1)}"
    return None


def _resolve_short_link(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.geturl()
    except OSError as exc:
        raise BiliDownloadError(f"Could not resolve short link {url}: {exc}") from exc


def parse_target(raw: str) -> VideoTarget:
    """Parse user input. Only b23.tv / bili2233.cn short links need network access.

    Raises ValueError when the input does not name a Bilibili video or bangumi.
    """
    text = raw.strip()
    if video_id := _parse_id(text):
        return VideoTarget(video_id)

    url = text if "://" in text else f"https://{text}"
    parts = urlsplit(url)
    if _host_matches(parts.hostname, "b23.tv") or _host_matches(parts.hostname, "bili2233.cn"):
        parts = urlsplit(_resolve_short_link(url))
    if _host_matches(parts.hostname, "bilibili.com"):
        for segment in parts.path.split("/"):
            if video_id := _parse_id(segment):
                page = parse_qs(parts.query).get("p", [""])[0]
                valid_page = page.isascii() and page.isdigit() and int(page) > 0
                return VideoTarget(video_id, int(page) if valid_page and not video_id.startswith(("ep", "ss", "md")) else None)
    raise ValueError(
        f"Not a Bilibili video or bangumi: {raw!r}. "
        "Expected a BV/av/ep/ss/md id, video or bangumi URL, or b23.tv link."
    )


def find_ffmpeg() -> str:
    """Return ffmpeg from PATH, or the binary bundled with imageio-ffmpeg."""
    if found := shutil.which("ffmpeg"):
        return found
    import imageio_ffmpeg

    try:
        return imageio_ffmpeg.get_ffmpeg_exe()
    except RuntimeError as exc:
        raise BiliDownloadError("ffmpeg was not found; install it and retry.") from exc


def _build_options(
    output_dir: Path,
    *,
    quality: int,
    audio_only: bool,
    danmaku: bool,
    cookies_from_browser: str | None,
    cookies: str | Path | None,
    ffmpeg: str,
) -> dict:
    options: dict = {
        "outtmpl": str(output_dir).replace("%", "%%") + "/%(title).150B [%(id)s].%(ext)s",
        "ffmpeg_location": ffmpeg,
        # Keep stdout free for the resulting paths.
        "logtostderr": True,
        # The CDN rejects unchunked requests. yt-dlp releases for Python 3.10 lack this default.
        "http_chunk_size": 10 << 20,
        # Bilibili's CDN fails sporadically, and the yt-dlp API does not retry by default.
        "retries": 10,
        "fragment_retries": 10,
        "extractor_retries": 3,
        # yt-dlp passes the attempt number as the keyword "n".
        "retry_sleep_functions": {"http": lambda n: min(2**n, 30)},
    }
    if audio_only:
        options["format"] = "bestaudio[ext=m4a]/bestaudio"
    else:
        options["format"] = "bestvideo+bestaudio/best"
        # "res" is the shorter side, so portrait videos are limited correctly too.
        # H.264 plays everywhere, unlike the HEVC and AV1 variants.
        options["format_sort"] = [f"res:{quality}", "vcodec:h264", "acodec:m4a"]
        options["merge_output_format"] = "mp4"
    if danmaku:
        options["writesubtitles"] = True
        options["subtitleslangs"] = ["danmaku"]
    if cookies_from_browser:
        options["cookiesfrombrowser"] = (cookies_from_browser,)
    if cookies:
        options["cookiefile"] = str(Path(cookies).expanduser())
    return options


def _to_result(entry: dict) -> DownloadedVideo:
    downloads = entry.get("requested_downloads") or []
    if not downloads:
        raise BiliDownloadError(f"No file was downloaded for {entry.get('id')}.")
    danmaku = (entry.get("requested_subtitles") or {}).get("danmaku") or {}
    danmaku_path = danmaku.get("filepath")
    return DownloadedVideo(
        video_id=entry["id"],
        title=entry.get("title") or entry["id"],
        path=Path(downloads[0]["filepath"]),
        height=entry.get("height"),
        danmaku_path=Path(danmaku_path) if danmaku_path else None,
    )


def download_danmaku(
    target: str,
    page: int,
    output_dir: str | Path,
    *,
    cookies: str | Path | None = None,
) -> Path | None:
    """Save the current danmaku of one video part or bangumi episode as XML."""
    parsed = parse_target(target)
    directory = Path(output_dir).expanduser().resolve()
    effective_cookies = cookies if cookies is not None else resolve_default_cookie_file()
    try:
        session = BiliSession(cookies_file=effective_cookies)
        episodes = resolve_episodes(session, parsed.video_id, page=page)
        if not episodes:
            return None
        ep = episodes[0]
        return download_danmaku_xml(session, ep.cid, directory / f"{ep.episode_id}.danmaku.xml")
    except NativeDownloadError as exc:
        raise BiliDownloadError(str(exc)) from exc


def _download_with_native(
    parsed: VideoTarget,
    directory: Path,
    *,
    quality: int,
    audio_only: bool,
    danmaku: bool,
    cookies: str | Path | None,
    cookies_from_browser: str | None,
    threads: int,
    mesh_peers: tuple[str, ...],
    on_progress: Callable[[int], None] | None,
) -> list[DownloadedVideo]:
    ffmpeg = find_ffmpeg()
    try:
        session = BiliSession(cookies_file=cookies, cookies_from_browser=cookies_from_browser)
        session.mesh_peers = mesh_peers
        episodes = resolve_episodes(session, parsed.video_id, page=parsed.page)
        if not episodes:
            raise BiliDownloadError(f"No video or episode was found at {parsed.url}.")
        directory.mkdir(parents=True, exist_ok=True)
        results: list[DownloadedVideo] = []
        completed_bytes = 0
        for ep in episodes:
            ep_progress = None
            if on_progress is not None:
                base = completed_bytes

                def report(n: int, *, _base: int = base) -> None:
                    on_progress(_base + n)

                ep_progress = report
            session.range_bytes.clear()
            path, height, danmaku_path = download_episode_native(
                session,
                ep,
                directory,
                quality=quality,
                audio_only=audio_only,
                danmaku=danmaku,
                threads=threads,
                ffmpeg=ffmpeg,
                on_progress=ep_progress,
            )
            if path.is_file():
                completed_bytes += path.stat().st_size
            results.append(
                DownloadedVideo(
                    video_id=ep.episode_id,
                    title=ep.title,
                    path=path,
                    height=height,
                    danmaku_path=danmaku_path,
                    mesh_bytes=sum(n for route, n in session.range_bytes.items() if route != "local"),
                )
            )
        return results
    except NativeDownloadError as exc:
        raise BiliDownloadError(str(exc)) from exc


def _download_with_yt_dlp(
    parsed: VideoTarget,
    directory: Path,
    *,
    quality: int,
    audio_only: bool,
    danmaku: bool,
    cookies: str | Path | None,
    cookies_from_browser: str | None,
    on_progress: Callable[[int], None] | None,
) -> list[DownloadedVideo]:
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import YoutubeDLError

    options = _build_options(
        directory,
        quality=quality,
        audio_only=audio_only,
        danmaku=danmaku,
        cookies_from_browser=cookies_from_browser,
        cookies=cookies,
        ffmpeg=find_ffmpeg(),
    )
    if on_progress is not None:
        received: dict[str, int] = {}

        def report(status: dict) -> None:
            received[status.get("filename") or ""] = int(status.get("downloaded_bytes") or 0)
            on_progress(sum(received.values()))

        options["progress_hooks"] = [report]
    directory.mkdir(parents=True, exist_ok=True)
    try:
        with YoutubeDL(options) as downloader:
            info = downloader.extract_info(parsed.url, download=True)
    except YoutubeDLError as exc:
        raise BiliDownloadError(str(exc)) from exc
    if not info:
        raise BiliDownloadError(f"No video information was returned for {parsed.url}.")
    entries = info["entries"] if "entries" in info else [info]
    results = [_to_result(entry) for entry in entries if entry]
    if not results:
        raise BiliDownloadError(f"No video was found at {parsed.url}.")
    return results


def download_video(
    target: str,
    output_dir: str | Path = ".",
    *,
    page: int | None = None,
    quality: int = DEFAULT_QUALITY,
    audio_only: bool = False,
    danmaku: bool = False,
    cookies_from_browser: str | None = None,
    cookies: str | Path | None = None,
    use_default_cookies: bool = True,
    mesh_peers: tuple[str, ...] = (),
    threads: int = DEFAULT_THREADS,
    engine: Literal["native", "yt-dlp"] = DEFAULT_ENGINE,
    on_progress: Callable[[int], None] | None = None,
) -> list[DownloadedVideo]:
    """Download a Bilibili video or bangumi episode/season and return one result per part.

    For UGC videos and ``ss``/``md`` bangumi seasons, all parts/episodes are downloaded unless
    ``page`` or a ``?p=N`` URL selects one. For a single ``ep`` bangumi link, only that episode
    is downloaded by default.

    ``quality`` caps the resolution, for example 1080 or 720. ``threads`` controls parallel
    ranged HTTP chunks in the default ``native`` engine (inspired by Bili23-Downloader).
    Optional ``mesh_peers`` provide additional HTTPS routes for native CDN ranges.
    Pass ``engine="yt-dlp"`` to use the legacy yt-dlp engine instead.
    """
    if page is not None and page < 1:
        raise ValueError(f"page must be 1 or greater, got {page}.")
    if threads < 1:
        raise ValueError(f"threads must be 1 or greater, got {threads}.")
    if engine not in ("native", "yt-dlp"):
        raise ValueError(f"Unsupported engine {engine!r}. Expected 'native' or 'yt-dlp'.")

    parsed = parse_target(target)
    if page is not None:
        parsed = VideoTarget(parsed.video_id, page)
    directory = Path(output_dir).expanduser().resolve()
    effective_cookies = cookies
    if use_default_cookies and effective_cookies is None and cookies_from_browser is None:
        effective_cookies = resolve_default_cookie_file()

    if engine == "yt-dlp":
        return _download_with_yt_dlp(
            parsed,
            directory,
            quality=quality,
            audio_only=audio_only,
            danmaku=danmaku,
            cookies=effective_cookies,
            cookies_from_browser=cookies_from_browser,
            on_progress=on_progress,
        )
    return _download_with_native(
        parsed,
        directory,
        quality=quality,
        audio_only=audio_only,
        danmaku=danmaku,
        cookies=effective_cookies,
        cookies_from_browser=cookies_from_browser,
        threads=threads,
        mesh_peers=mesh_peers,
        on_progress=on_progress,
    )


__all__ = [
    "BiliDownloadError",
    "DEFAULT_ENGINE",
    "DEFAULT_QUALITY",
    "DEFAULT_THREADS",
    "DownloadedVideo",
    "VideoTarget",
    "download_danmaku",
    "download_video",
    "find_ffmpeg",
    "parse_target",
]
