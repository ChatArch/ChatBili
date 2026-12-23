"""Download Bilibili videos by BV id, av id, video URL, or b23.tv short link."""

from __future__ import annotations

import re
import shutil
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

DEFAULT_QUALITY = 1080

_BV_RE = re.compile(r"[Bb][Vv](1[0-9A-Za-z]{9})")
_AV_RE = re.compile(r"[Aa][Vv]([0-9]+)")


class BiliDownloadError(RuntimeError):
    """A video could not be resolved or downloaded."""


@dataclass(frozen=True)
class VideoTarget:
    """A video id (``BV...`` or ``av...``) with an optional 1-based part number."""

    video_id: str
    page: int | None = None

    @property
    def url(self) -> str:
        base = f"https://www.bilibili.com/video/{self.video_id}/"
        return f"{base}?p={self.page}" if self.page else base


@dataclass(frozen=True)
class DownloadedVideo:
    """One downloaded part. ``height`` is None for audio-only downloads."""

    video_id: str
    title: str
    path: Path
    height: int | None = None
    danmaku_path: Path | None = None


def _host_matches(host: str | None, domain: str) -> bool:
    return bool(host) and (host == domain or host.endswith(f".{domain}"))


def _parse_id(text: str) -> str | None:
    if match := _BV_RE.fullmatch(text):
        return f"BV{match.group(1)}"
    if match := _AV_RE.fullmatch(text):
        return f"av{match.group(1)}"
    return None


def _resolve_short_link(url: str) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.geturl()
    except OSError as exc:
        raise BiliDownloadError(f"Could not resolve short link {url}: {exc}") from exc


def parse_target(raw: str) -> VideoTarget:
    """Parse user input. Only b23.tv short links need network access.

    Raises ValueError when the input does not name a Bilibili video.
    """
    text = raw.strip()
    if video_id := _parse_id(text):
        return VideoTarget(video_id)

    url = text if "://" in text else f"https://{text}"
    parts = urlsplit(url)
    if _host_matches(parts.hostname, "b23.tv"):
        parts = urlsplit(_resolve_short_link(url))
    if _host_matches(parts.hostname, "bilibili.com"):
        for segment in parts.path.split("/"):
            if video_id := _parse_id(segment):
                page = parse_qs(parts.query).get("p", [""])[0]
                valid_page = page.isascii() and page.isdigit() and int(page) > 0
                return VideoTarget(video_id, int(page) if valid_page else None)
    raise ValueError(
        f"Not a Bilibili video: {raw!r}. Expected a BV id, av id, video URL, or b23.tv link."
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


def download_danmaku(target: str, page: int, output_dir: str | Path) -> Path | None:
    """Save the current danmaku of one part as XML. Return None when there is none."""
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import YoutubeDLError

    parsed = VideoTarget(parse_target(target).video_id, page)
    options = {
        "outtmpl": str(Path(output_dir).resolve()).replace("%", "%%") + "/%(id)s.%(ext)s",
        "logtostderr": True,
        "skip_download": True,
        "writesubtitles": True,
        "subtitleslangs": ["danmaku"],
        "overwrites": True,
        "extractor_retries": 3,
    }
    try:
        with YoutubeDL(options) as downloader:
            info = downloader.extract_info(parsed.url, download=True) or {}
    except YoutubeDLError as exc:
        raise BiliDownloadError(str(exc)) from exc
    path = ((info.get("requested_subtitles") or {}).get("danmaku") or {}).get("filepath")
    return Path(path) if path else None


def download_video(
    target: str,
    output_dir: str | Path = ".",
    *,
    page: int | None = None,
    quality: int = DEFAULT_QUALITY,
    audio_only: bool = False,
    danmaku: bool = False,
    cookies_from_browser: str | None = None,
    on_progress: Callable[[int], None] | None = None,
) -> list[DownloadedVideo]:
    """Download a video and return one result per part.

    All parts are downloaded unless ``page`` or a ``?p=N`` URL selects one.
    ``quality`` caps the resolution, for example 1080 or 720. An existing file for
    the same part is reused, even if it was downloaded at another quality.

    ``on_progress`` receives the total number of bytes downloaded so far.

    Raises ValueError for invalid input and BiliDownloadError when a download fails.
    """
    if page is not None and page < 1:
        raise ValueError(f"page must be 1 or greater, got {page}.")
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import YoutubeDLError

    parsed = parse_target(target)
    if page is not None:
        parsed = VideoTarget(parsed.video_id, page)
    directory = Path(output_dir).expanduser().resolve()
    options = _build_options(
        directory,
        quality=quality,
        audio_only=audio_only,
        danmaku=danmaku,
        cookies_from_browser=cookies_from_browser,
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


__all__ = [
    "BiliDownloadError",
    "DEFAULT_QUALITY",
    "DownloadedVideo",
    "VideoTarget",
    "download_danmaku",
    "download_video",
    "find_ffmpeg",
    "parse_target",
]
