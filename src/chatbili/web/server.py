"""FastAPI application. All pages and data need a ChatLogin account."""

import mimetypes
import os
import re
import secrets
import shutil
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi import Path as PathParam
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, PlainTextResponse, RedirectResponse, Response
from pydantic import BaseModel, Field

from chatbili import __version__
from chatbili.auth import (
    BiliAuthError,
    clear_cookies,
    default_tokens_dir,
    generate_qrcode,
    inspect_account,
    poll_qrcode,
    user_cookie_path,
)
from chatbili.download import BiliDownloadError, VideoTarget, download_danmaku, parse_target
from chatbili.info import BiliInfoError, fetch_bangumi_episode_season, fetch_video, is_part_trailer, parse_uploader
from chatbili.web.benefits import benefits_router
from chatbili.web.leisure import BatchEntry, export_list, import_batch, parse_batch_entries
from chatbili.web.store import MAX_CACHE_WORKERS, Store
from chatbili.web.todo_bridge import TodoFeedbackBridge
from chatbili.web.worker import Worker

STATIC = resources.files("chatbili.web") / "static"
Bvid = Annotated[str, PathParam(pattern=r"^(?:BV[0-9A-Za-z]{10}|(?:ep|ss)[0-9]+)$")]
Page = Annotated[int, PathParam(ge=1)]
DraftId = Annotated[str, PathParam(pattern=r"^[0-9a-f]{16}$")]
PickListId = Annotated[str, PathParam(pattern=r"^[0-9A-Za-z_-]{4,48}$")]
QRKey = Annotated[str, PathParam(pattern=r"^[0-9A-Za-z_-]{8,128}$")]
QR_TTL = 300.0
VIDEO_TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".mov": "video/mp4", ".webm": "video/webm"}
COVER_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
THEME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".webp": "image/webp",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
}
THEME_NAME = re.compile(r"^[A-Za-z0-9._-]+$")
MAX_COVER = 10 * 1024**2


@dataclass(frozen=True)
class Settings:
    home: Path
    origin: str
    extra_origins: tuple[str, ...] = ()
    login_instance: str = "ChatBili"
    quota_gb: float = 50
    event_command: str | None = None
    tokens_dir: Path | None = None
    cookies_file: Path | None = None
    todo_bridge_url: str = ""
    todo_bridge_key: str = ""

    def all_origins(self) -> tuple[str, ...]:
        parts = [p.strip().rstrip("/") for p in re.split(r"[,;\s]+", self.origin) if p.strip()]
        parts.extend(p.strip().rstrip("/") for p in self.extra_origins if p.strip())
        return tuple(dict.fromkeys(parts)) or ("http://127.0.0.1:18097",)

    @classmethod
    def from_env(cls) -> "Settings":
        env = os.environ
        raw_origin = env.get("CHATBILI_PUBLIC_ORIGIN") or "http://127.0.0.1:18097"
        raw_extra = env.get("CHATBILI_EXTRA_ORIGINS") or ""
        extras = tuple(p.strip().rstrip("/") for p in re.split(r"[,;\s]+", raw_extra) if p.strip())
        raw_cookies = (env.get("CHATBILI_COOKIES_FILE") or "").strip()
        return cls(
            home=Path(env.get("CHATBILI_HOME") or "~/.chatarch/chatbili").expanduser(),
            origin=raw_origin,
            extra_origins=extras,
            login_instance=env.get("CHATBILI_LOGIN_INSTANCE") or "ChatBili",
            quota_gb=float(env.get("CHATBILI_USER_QUOTA_GB") or 50),
            event_command=env.get("CHATBILI_CHATEVENT_COMMAND") or None,
            tokens_dir=default_tokens_dir(),
            cookies_file=Path(raw_cookies).expanduser() if raw_cookies else None,
            todo_bridge_url=(env.get("CHATBILI_TODO_BRIDGE_URL") or "").strip(),
            todo_bridge_key=(env.get("CHATBILI_TODO_BRIDGE_KEY") or "").strip(),
        )


class VideoInput(BaseModel):
    target: str = Field(min_length=1, max_length=2000)


class FollowInput(BaseModel):
    uploader: str = Field(min_length=1, max_length=500)
    mine: bool = False


class TopicInput(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    words: str = Field(default="", max_length=500)
    hide: bool = False


def matches(video: dict, words: list[str]) -> bool:
    """True when any word occurs in the title, description, uploader name, or part titles."""
    text = "\n".join([video["title"], video["description"] or "", video["owner_name"] or "",
                      *(p["title"] for p in video["parts"])]).casefold()
    return any(word.casefold() in text for word in words)


class ProgressInput(BaseModel):
    position: float = Field(ge=0, allow_inf_nan=False)
    done: bool = False


class DraftInput(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    description: str = Field(default="", max_length=2000)
    tags: str = Field(default="", max_length=300)


class PickListInput(BaseModel):
    title: str = Field(min_length=1, max_length=80)
    subtitle: str = Field(default="", max_length=240)
    kind: str = Field(default="leisure", max_length=32)
    temporary: bool = True


class PickItemInput(BaseModel):
    target: str = Field(min_length=1, max_length=2000)
    tag: str = Field(default="", max_length=40)
    note: str = Field(default="", max_length=240)


class PickBatchInput(BaseModel):
    raw: str = Field(default="", max_length=100_000)
    items: list[PickItemInput] = Field(default_factory=list, max_length=200)
    default_tag: str = Field(default="", max_length=40)
    min_minutes: float | None = Field(default=None, ge=0, le=600)
    max_minutes: float | None = Field(default=None, ge=0, le=600)


class PickStatusInput(BaseModel):
    status: Literal["pending", "picked", "dismissed"]
    sync_saved: bool = True


class CacheConcurrencyInput(BaseModel):
    concurrency: int = Field(strict=True, ge=1, le=MAX_CACHE_WORKERS)


class FeedbackInput(BaseModel):
    body: str = Field(min_length=1, max_length=1500)
    request_id: str = Field(default="", pattern=r"^(?:[0-9a-f]{64})?$")
    retry: bool = False


class BatchCacheInput(BaseModel):
    skip_trailers: bool = True
    failed_only: bool = False
    pages: list[int] | None = Field(default=None, max_length=500)


class _HostDispatcher:
    """Route requests by exact Host header to per-origin ChatLogin FastAPI apps."""

    def __init__(self, primary: FastAPI, sites: dict[str, FastAPI]) -> None:
        self.primary = primary
        self.sites = sites
        self.state = primary.state

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            await self.primary(scope, receive, send)
            return
        hosts = [v.decode("latin1").strip().lower() for k, v in scope.get("headers", ()) if k == b"host"]
        if len(hosts) == 1 and hosts[0] in self.sites:
            await self.sites[hosts[0]](scope, receive, send)
            return
        if len(hosts) == 1 and scope.get("path") == "/health":
            hostname = urlsplit(f"http://{hosts[0]}").hostname
            if hostname in ("127.0.0.1", "localhost", "::1"):
                await self.primary(scope, receive, send)
                return
        await PlainTextResponse("Invalid host", status_code=400)(scope, receive, send)


def _theme_file_in(theme_dir: Path, name: str) -> Path | None:
    if not THEME_NAME.fullmatch(name):
        return None
    if Path(name).suffix.lower() not in THEME_TYPES:
        return None
    candidate = theme_dir / name
    if candidate.is_symlink() or not candidate.is_file():
        return None
    try:
        resolved = candidate.resolve(strict=True)
        resolved.relative_to(theme_dir.resolve(strict=True))
    except (OSError, ValueError):
        return None
    return resolved


def _cookie_for_user(settings: Settings, user: str | None) -> Path | None:
    tokens_dir = settings.tokens_dir or (settings.home / "tokens")
    if user:
        candidate = user_cookie_path(user, tokens_dir)
        if not candidate.is_symlink() and candidate.is_file():
            return candidate
    if settings.cookies_file and not settings.cookies_file.is_symlink() and settings.cookies_file.is_file():
        return settings.cookies_file
    return None


def create_app(settings: Settings | None = None, *, auth=None, start_worker: bool = True):
    settings = settings or Settings.from_env()
    settings.home.mkdir(parents=True, exist_ok=True)
    store = Store(settings.home / "chatbili.sqlite3")
    worker = Worker(
        store,
        settings.home / "cache",
        settings.event_command,
        cookie_resolver=lambda user: _cookie_for_user(settings, user),
    )
    theme_dir = settings.home / "theme"
    qr_sessions: dict[str, tuple[str, float]] = {}

    if auth is not None:
        return _build_site_app(
            settings, store, worker, auth=auth, start_worker=start_worker, qr_sessions=qr_sessions
        )

    from chatlogin.managed import ManagedUsers
    from chatlogin.managed_web import create_managed_auth
    from chatlogin.ui import LoginUI

    origins = settings.all_origins()
    login_css = "/theme/login-theme.css" if _theme_file_in(theme_dir, "login-theme.css") else None
    login_logo = "/theme/brand-emblem.webp" if _theme_file_in(theme_dir, "brand-emblem.webp") else None
    ui = LoginUI(
        title="ChatBili", subtitle="看自己挑的视频。", style="minimal",
        stylesheet_url=login_css, logo_url=login_logo,
    )
    shared_users = ManagedUsers.for_instance(settings.login_instance, home=settings.home / "accounts")

    def make_site(origin: str, run_worker: bool) -> FastAPI:
        site_auth = create_managed_auth(
            instance=settings.login_instance,
            origin=origin,
            users=shared_users,
            ui=ui,
            allow_insecure_loopback=origin.startswith(("http://127.0.0.1", "http://localhost")),
        )
        return _build_site_app(
            settings, store, worker, auth=site_auth, start_worker=run_worker, qr_sessions=qr_sessions
        )

    if len(origins) == 1:
        return make_site(origins[0], start_worker)

    sites: dict[str, FastAPI] = {}
    primary: FastAPI | None = None
    for idx, origin in enumerate(origins):
        host = urlsplit(origin).netloc.lower()
        if not host:
            raise ValueError(f"Invalid origin: {origin!r}")
        app_i = make_site(origin, start_worker and idx == 0)
        sites[host] = app_i
        if primary is None:
            primary = app_i
    assert primary is not None
    return _HostDispatcher(primary, sites)


def _build_site_app(
    settings: Settings,
    store: Store,
    worker: Worker,
    *,
    auth,
    start_worker: bool = True,
    qr_sessions: dict[str, tuple[str, float]] | None = None,
) -> FastAPI:
    drafts_dir = settings.home / "drafts"
    theme_dir = settings.home / "theme"
    tokens_dir = settings.tokens_dir or (settings.home / "tokens")
    qr_store = qr_sessions if qr_sessions is not None else {}
    quota = int(settings.quota_gb * 1024**3)
    todo_bridge = TodoFeedbackBridge(settings.todo_bridge_url, settings.todo_bridge_key)

    def theme_file(name: str) -> Path | None:
        return _theme_file_in(theme_dir, name)

    @asynccontextmanager
    async def lifespan(_app):
        if start_worker:
            worker.start()
        yield
        if start_worker:
            worker.stop()

    app = FastAPI(title="ChatBili", version=__version__, docs_url=None, redoc_url=None,
                  openapi_url=None, lifespan=lifespan)
    app.state.store, app.state.worker, app.state.todo_bridge = store, worker, todo_bridge
    app.include_router(auth.router)

    async def reader(request: Request) -> str:
        return (await auth.current_user(request)).user_id

    async def writer(request: Request) -> str:
        return (await auth.csrf_user(request)).user_id

    Reader = Annotated[str, Depends(reader)]
    Writer = Annotated[str, Depends(writer)]
    app.include_router(benefits_router(worker, tokens_dir, Reader, Writer))

    def video_or_404(bvid: str, page: int = 1) -> dict:
        video = store.video(bvid)
        if video is None or page > len(video["parts"]):
            raise HTTPException(404, "没有这个视频")
        return video

    def cards(user: str, videos: list[dict]) -> list[dict]:
        progress: dict[str, list[dict]] = {}
        for row in store.progress(user):
            progress.setdefault(row["bvid"], []).append(row)
        cached = {row["bvid"] for row in store.caches(user) if row["status"] == "ready"}
        topics = [t for t in store.topics(user) if not t["hide"]]
        result = []
        for video in videos:
            rows = progress.get(video["bvid"], [])
            latest = rows[0] if rows else None
            result.append({
                **{k: video[k] for k in ("bvid", "title", "cover", "duration", "published", "owner_id", "owner_name")},
                "part_count": len(video["parts"]), "cached": video["bvid"] in cached,
                "topics": [t["id"] for t in topics if matches(video, t["words"])],
                "done": len([r for r in rows if r["done"]]) >= len(video["parts"]),
                "resume": {"page": latest["page"], "position": latest["position"]} if latest else None})
        return result

    def render_index() -> str:
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        head_extras = []
        if theme_file("favicon-32.png"):
            head_extras.append('<link rel="icon" type="image/png" sizes="32x32" href="/theme/favicon-32.png">')
        if theme_file("apple-touch-icon.png"):
            head_extras.append('<link rel="apple-touch-icon" sizes="180x180" href="/theme/apple-touch-icon.png">')
        if theme_file("site-theme.css"):
            head_extras.append('<link rel="stylesheet" href="/theme/site-theme.css">')
        if head_extras:
            html = html.replace("</head>", "\n".join(head_extras) + "\n</head>", 1)
        if theme_file("site-banner-light.webp") or theme_file("site-banner-dark.webp"):
            html = html.replace("<body>", '<body>\n<div class="hero-banner" aria-hidden="true"></div>', 1)
        return html

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> Response:
        try:
            await auth.current_user(request)
        except HTTPException:
            return RedirectResponse("/auth/?next=/", status_code=303)
        return HTMLResponse(render_index())

    @app.get("/static/{name:path}")
    def static(name: str) -> Response:
        allowed = {f.name: f for f in STATIC.iterdir() if f.is_file()}
        allowed |= {f"vendor/{f.name}": f for f in (STATIC / "vendor").iterdir() if f.is_file()}
        if name not in allowed:
            raise HTTPException(404)
        media = mimetypes.guess_type(name)[0] or "application/octet-stream"
        return Response(allowed[name].read_bytes(), media_type=media, headers={"Cache-Control": "no-cache"})

    @app.get("/theme/{name}")
    def theme_asset(name: str) -> Response:
        path = theme_file(name)
        if path is None:
            raise HTTPException(404)
        return Response(
            path.read_bytes(),
            media_type=THEME_TYPES[path.suffix.lower()],
            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/favicon.ico")
    def favicon() -> Response:
        path = theme_file("favicon.ico")
        if path is None:
            raise HTTPException(404)
        return Response(
            path.read_bytes(),
            media_type=THEME_TYPES[".ico"],
            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "version": __version__}

    def uploader_view(f: dict, busy: set[int]) -> dict:
        stored = int(f.get("stored_count") or 0)
        total = f.get("total")
        complete = bool(f.get("complete"))
        has_more = (not complete) and (total is None or stored < total)
        return {
            "id": f["id"],
            "name": f["name"],
            "error": f["error"],
            "refreshing": f["id"] in busy,
            "stored": stored,
            "total": total,
            "complete": complete,
            "has_more": has_more,
        }

    @app.get("/api/home")
    def home(user: Reader) -> dict:
        follows = store.follows(user)
        busy = worker.refreshing()
        hidden = [w for t in store.topics(user) if t["hide"] for w in t["words"]]
        feed = store.feed(user, mine=False)
        shown = [v for v in feed if not matches(v, hidden)]
        started = []
        for bvid in dict.fromkeys(r["bvid"] for r in store.progress(user)):
            if video := store.video(bvid):
                started.append(video)
        return {
            "continue": [c for c in cards(user, started) if not c["done"]][:8],
            "saved": cards(user, store.saved(user)),
            "following": cards(user, shown),
            "uploaders": [uploader_view(f, busy) for f in follows if not f["mine"]],
            "mine_accounts": [uploader_view(f, busy) for f in follows if f["mine"]],
            "hidden_count": len(feed) - len(shown),
            "topics": store.topics(user),
            "mine": cards(user, store.feed(user, mine=True)),
            "leisure_lists": store.pick_lists(user),
            "leisure_pending": store.pending_pick_count(user),
            "refresh_error": next((f["error"] for f in follows if f["error"]), None),
            "refreshing": bool(busy & {f["id"] for f in follows}),
        }

    @app.get("/api/me")
    def me(user: Reader) -> dict:
        follows, busy = store.follows(user), worker.refreshing()
        history = store.history(user)
        return {
            "accounts": [uploader_view(f, busy) for f in follows if f["mine"]],
            "bili_logged_in": _cookie_for_user(settings, user) is not None,
            "coupon_auto": store.coupon_plan(user) is not None,
            "following": sum(not f["mine"] for f in follows),
            "cached": sum(r["status"] == "ready" for r in store.caches(user)),
            "used": store.usage(user), "quota": quota,
            "uploads": cards(user, store.feed(user, mine=True)),
            "drafts": [draft_view(row) for row in store.drafts(user)],
            "saved": cards(user, store.saved(user)),
            "history": [{**card, "last_page": h["page"], "last_at": h["at"]}
                        for card, h in zip(cards(user, [h["video"] for h in history]), history)],
            "dismissed": cards(user, store.dismissed(user)),
        }

    # Bilibili QR login (per-user 0600 Netscape cookie store) --------------------
    def _prune_qr() -> None:
        cutoff = time.monotonic() - QR_TTL
        for key in [k for k, (_, ts) in qr_store.items() if ts < cutoff]:
            qr_store.pop(key, None)

    @app.get("/api/bili-auth/status")
    def bili_auth_status(user: Reader) -> dict:
        return inspect_account(_cookie_for_user(settings, user)).to_dict()

    @app.post("/api/bili-auth/qrcode")
    def bili_auth_qrcode(user: Writer) -> dict:
        _prune_qr()
        try:
            qr = generate_qrcode()
        except BiliAuthError as exc:
            raise HTTPException(502, str(exc)) from exc
        qr_store[qr.qrcode_key] = (user, time.monotonic())
        return {"qrcode_key": qr.qrcode_key, "url": qr.url, "svg": qr.svg}

    @app.get("/api/bili-auth/qrcode/{qrcode_key}")
    def bili_auth_poll(qrcode_key: QRKey, user: Reader) -> dict:
        _prune_qr()
        entry = qr_store.get(qrcode_key)
        if entry is None or entry[0] != user:
            raise HTTPException(404, "二维码已失效，请重新生成。")
        cookie_dest = user_cookie_path(user, tokens_dir)
        try:
            result = poll_qrcode(qrcode_key, cookie_path=cookie_dest)
        except BiliAuthError as exc:
            raise HTTPException(502, str(exc)) from exc
        if result.status in ("confirmed", "expired", "error"):
            qr_store.pop(qrcode_key, None)
        if result.status == "confirmed":
            with worker.coupon_settings_lock:
                worker.coupon_enabling.pop(user, None)
                store.discard_battery(user)
                plan = store.coupon_plan(user)
                if plan and (not result.account or result.account.mid != plan["mid"]):
                    store.set_coupon_plan(user, None)
        if result.status == "confirmed" and result.account and result.account.mid:
            store.follow(user, result.account.mid, mine=True)
            worker.refresh([result.account.mid])
        return result.to_dict()

    @app.delete("/api/bili-auth")
    def bili_auth_logout(user: Writer) -> dict:
        try:
            with worker.coupon_settings_lock:
                worker.coupon_enabling.pop(user, None)
                store.discard_battery(user)
                store.set_coupon_plan(user, None)
                clear_cookies(user_cookie_path(user, tokens_dir))
        except BiliAuthError as exc:
            raise HTTPException(400, str(exc)) from exc
        return {"ok": True}

    @app.post("/api/videos")
    def add_video(body: VideoInput, user: Writer) -> dict:
        user_cookies = _cookie_for_user(settings, user)
        try:
            target = parse_target(body.target)
            info = fetch_video(target, cookies=user_cookies) if (user_cookies and target.is_bangumi) else fetch_video(target)
        except ValueError as exc:
            raise HTTPException(400, "没有认出视频或番剧，请粘贴 BV/av/ep/ss/md 号或链接。") from exc
        except (BiliInfoError, BiliDownloadError) as exc:
            raise HTTPException(502, str(exc)) from exc
        store.put_video(info)
        store.save(user, info.bvid)
        return {"bvid": info.bvid, "page": min(target.page or 1, len(info.parts))}

    @app.post("/api/videos/{bvid}/season")
    def open_bangumi_season(bvid: Bvid, user: Writer) -> dict:
        if not bvid.startswith("ep"):
            raise HTTPException(400, "只有单集番剧支持切换到整季。")
        ep_id = int(bvid[2:])
        user_cookies = _cookie_for_user(settings, user)
        try:
            season_info, matched_page = (
                fetch_bangumi_episode_season(ep_id, cookies=user_cookies)
                if user_cookies
                else fetch_bangumi_episode_season(ep_id)
            )
        except BiliInfoError as exc:
            raise HTTPException(502, str(exc)) from exc
        existing = store.video(season_info.bvid)
        if existing is not None and existing.get("hydrated", True):
            target_bvid = existing["bvid"]
            target_page = next((p["page"] for p in existing["parts"] if p.get("ep_id") == ep_id), 1)
            title = existing["title"]
            part_count = len(existing["parts"])
        else:
            store.put_video(season_info)
            target_bvid = season_info.bvid
            target_page = matched_page
            title = season_info.title
            part_count = len(season_info.parts)
        store.save(user, target_bvid)
        return {"bvid": target_bvid, "page": target_page, "title": title, "part_count": part_count}

    @app.get("/api/videos/{bvid}")
    def video_detail(bvid: Bvid, user: Reader) -> dict:
        existing = store.video(bvid)
        if existing is None or not existing.get("hydrated", True):
            user_cookies = _cookie_for_user(settings, user)
            target = VideoTarget(bvid)
            try:
                info = fetch_video(target, cookies=user_cookies) if (user_cookies and target.is_bangumi) else fetch_video(target)
                store.put_video(info, hydrated=True)
            except BiliInfoError as exc:
                if existing is None:
                    raise HTTPException(502, str(exc)) from exc
        video = video_or_404(bvid)
        parts = [{**p, "is_trailer": is_part_trailer(p)} for p in video["parts"]]
        follow = next((f for f in store.follows(user) if f["id"] == video["owner_id"]), None)
        return {**video, "parts": parts, "saved": store.is_saved(user, bvid), "followed": follow is not None,
                "progress": store.progress(user, bvid),
                "caches": [cache_view(row) for row in store.caches(user, bvid)]}

    @app.put("/api/videos/{bvid}/saved")
    def save_video(bvid: Bvid, user: Writer) -> dict:
        video_or_404(bvid)
        store.save(user, bvid)
        return {"ok": True}

    @app.delete("/api/videos/{bvid}/saved")
    def unsave_video(bvid: Bvid, user: Writer) -> dict:
        store.unsave(user, bvid)
        return {"ok": True}

    @app.put("/api/videos/{bvid}/{page}/progress")
    def set_progress(bvid: Bvid, page: Page, body: ProgressInput, user: Writer) -> dict:
        video_or_404(bvid, page)
        store.set_progress(user, bvid, page, body.position, body.done)
        return {"ok": True}

    @app.put("/api/videos/{bvid}/{page}/visit")
    def visit(bvid: Bvid, page: Page, user: Writer) -> dict:
        video_or_404(bvid, page)
        store.visit(user, bvid, page)
        return {"ok": True}

    @app.delete("/api/videos/{bvid}/history")
    def forget(bvid: Bvid, user: Writer) -> dict:
        store.forget(user, bvid)
        return {"ok": True}

    @app.put("/api/videos/{bvid}/dismissed")
    def dismiss(bvid: Bvid, user: Writer) -> dict:
        store.dismiss(user, bvid, True)
        return {"ok": True}

    @app.delete("/api/videos/{bvid}/dismissed")
    def undismiss(bvid: Bvid, user: Writer) -> dict:
        store.dismiss(user, bvid, False)
        return {"ok": True}

    # news -----------------------------------------------------------------------
    @app.get("/api/news")
    def news(user: Reader) -> list[dict]:
        items = store.news(user)
        return [{**card, "found": n["found"], "unread": n["unread"]}
                for card, n in zip(cards(user, [n["video"] for n in items]), items)]

    @app.put("/api/news/seen")
    def see_news(user: Writer) -> dict:
        store.see_news(user)
        return {"ok": True}

    # topics ---------------------------------------------------------------------
    @app.get("/api/topics")
    def topics(user: Reader) -> list[dict]:
        return store.topics(user)

    @app.post("/api/topics")
    def add_topic(body: TopicInput, user: Writer) -> dict:
        name = body.name.strip()
        words = list(dict.fromkeys(w.strip() for w in re.split(r"[,，、\n]", body.words) if w.strip()))
        if not name:
            raise HTTPException(400, "请填写名称")
        return {"id": store.add_topic(user, name, words or [name], body.hide)}

    @app.delete("/api/topics/{topic_id}")
    def delete_topic(topic_id: int, user: Writer) -> dict:
        store.delete_topic(user, topic_id)
        return {"ok": True}

    # leisure / personal recommendation candidate lists --------------------------
    def pick_list_or_404(user: str, list_id: str) -> dict:
        row = store.pick_list(user, list_id)
        if row is None:
            raise HTTPException(404, "没有这个候选清单")
        return row

    @app.get("/api/leisure")
    def leisure_index(user: Reader) -> dict:
        lists = store.pick_lists(user)
        saved_ids = {v["bvid"] for v in store.saved(user)}
        enriched = []
        for entry in lists:
            raw_items = store.pick_items(user, entry["id"])
            item_cards = cards(user, [row["video"] for row in raw_items])
            items = [
                {
                    **card,
                    "tag": row["tag"],
                    "note": row["note"],
                    "status": row["status"],
                    "position": row["position"],
                    "saved": card["bvid"] in saved_ids,
                }
                for card, row in zip(item_cards, raw_items)
            ]
            enriched.append({**entry, "items": items})
        return {"lists": enriched, "pending_total": store.pending_pick_count(user)}

    @app.post("/api/leisure/lists")
    def leisure_create_list(body: PickListInput, user: Writer) -> dict:
        title = body.title.strip()
        if not title:
            raise HTTPException(400, "请填写清单名称")
        list_id = secrets.token_hex(8)
        store.create_pick_list(
            user, list_id, title,
            subtitle=body.subtitle.strip(),
            kind=body.kind.strip() or "leisure",
            temporary=body.temporary,
        )
        return {"id": list_id}

    @app.delete("/api/leisure/lists/{list_id}")
    def leisure_delete_list(list_id: PickListId, user: Writer) -> dict:
        if not store.delete_pick_list(user, list_id):
            raise HTTPException(404, "没有这个候选清单")
        return {"ok": True}

    @app.post("/api/leisure/lists/{list_id}/items")
    def leisure_add_item(list_id: PickListId, body: PickItemInput, user: Writer) -> dict:
        pick_list_or_404(user, list_id)
        try:
            target = parse_target(body.target)
        except ValueError as exc:
            raise HTTPException(400, "没有认出视频或番剧，请粘贴 BV/av/ep/ss/md 号或链接。") from exc
        bvid = target.video_id
        existing = store.video(bvid) if bvid.startswith(("BV", "ep", "ss")) else None
        if existing is None:
            try:
                info = fetch_video(target)
            except (BiliInfoError, BiliDownloadError) as exc:
                raise HTTPException(502, str(exc)) from exc
            store.put_video(info)
            bvid = info.bvid
        store.add_pick_item(user, list_id, bvid, tag=body.tag.strip(), note=body.note.strip())
        return {"bvid": bvid}

    @app.post("/api/leisure/lists/{list_id}/items/batch")
    def leisure_batch_items(list_id: PickListId, body: PickBatchInput, user: Writer) -> dict:
        pick_list_or_404(user, list_id)
        entries: list[BatchEntry] = []
        if body.items:
            entries.extend(
                BatchEntry(
                    target=item.target.strip(),
                    tag=(item.tag or body.default_tag).strip()[:40],
                    note=item.note.strip()[:240],
                )
                for item in body.items
            )
        if body.raw.strip():
            entries.extend(parse_batch_entries(body.raw, default_tag=body.default_tag.strip()))
        if not entries:
            raise HTTPException(400, "没有识别到任何 BV 号或视频链接。")
        if len(entries) > 200:
            raise HTTPException(400, "单次批量导入最多支持 200 条视频。")
        min_sec = int(body.min_minutes * 60) if body.min_minutes is not None else None
        max_sec = int(body.max_minutes * 60) if body.max_minutes is not None else None
        result = import_batch(
            store, user, list_id, entries,
            fetcher=fetch_video, min_duration=min_sec, max_duration=max_sec, pause=0.2,
        )
        return result.to_dict()

    @app.get("/api/leisure/lists/{list_id}/export")
    def leisure_export_list(
        list_id: PickListId,
        user: Reader,
        status: Literal["all", "pending", "picked", "dismissed"] = "all",
    ) -> dict:
        pick_list_or_404(user, list_id)
        return export_list(store, user, list_id, status=status)

    @app.put("/api/leisure/lists/{list_id}/items/{bvid}")
    def leisure_set_status(list_id: PickListId, bvid: Bvid, body: PickStatusInput, user: Writer) -> dict:
        pick_list_or_404(user, list_id)
        prev = store.set_pick_status(user, list_id, bvid, body.status)
        if prev is None:
            raise HTTPException(404, "清单里没有这个视频")
        if body.sync_saved:
            if body.status == "picked":
                store.save(user, bvid)
            elif prev == "picked" and body.status in ("pending", "dismissed"):
                store.unsave(user, bvid)
        return {"ok": True, "status": body.status, "saved": store.is_saved(user, bvid)}

    @app.delete("/api/leisure/lists/{list_id}/items/{bvid}")
    def leisure_remove_item(list_id: PickListId, bvid: Bvid, user: Writer) -> dict:
        pick_list_or_404(user, list_id)
        store.remove_pick_item(user, list_id, bvid)
        return {"ok": True}

    @app.delete("/api/leisure/lists/{list_id}/dismissed")
    def leisure_clear_dismissed(list_id: PickListId, user: Writer) -> dict:
        pick_list_or_404(user, list_id)
        return {"removed": store.clear_dismissed_picks(user, list_id)}

    # following ------------------------------------------------------------------
    @app.get("/api/follows")
    def follows(user: Reader) -> list[dict]:
        busy = worker.refreshing()
        return [{**f, **uploader_view(f, busy)} for f in store.follows(user)]

    @app.post("/api/follows")
    def add_follow(body: FollowInput, user: Writer) -> dict:
        try:
            uploader = parse_uploader(body.uploader)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        store.follow(user, uploader, body.mine)
        worker.refresh([uploader])
        return {"id": uploader}

    @app.post("/api/follows/{uploader}/more")
    def load_more_follow(uploader: int, user: Writer) -> dict:
        if not any(f["id"] == uploader for f in store.follows(user)):
            raise HTTPException(404, "没有关注这位 UP 主")
        worker.load_more(uploader)
        return {"ok": True}

    @app.delete("/api/follows/{uploader}")
    def remove_follow(uploader: int, user: Writer) -> dict:
        store.unfollow(user, uploader)
        return {"ok": True}

    @app.post("/api/refresh")
    def refresh(user: Writer) -> dict:
        worker.refresh([f["id"] for f in store.follows(user) if time.time() - f["checked"] > 60])
        return {"ok": True}

    # server cache -----------------------------------------------------------------
    def cache_view(row: dict) -> dict:
        view = {k: row.get(k) for k in ("bvid", "page", "status", "size", "mesh_bytes", "height", "error", "title", "cover", "owner_name")}
        view["has_danmaku"] = bool(row.get("danmaku"))
        return view

    @app.get("/api/cache")
    def cache_list(user: Reader) -> dict:
        return {"items": [cache_view(r) for r in store.caches(user)], "used": store.usage(user), "quota": quota,
                "concurrency": store.cache_concurrency(user, worker.cache_workers)}

    @app.put("/api/cache/concurrency")
    def cache_concurrency(body: CacheConcurrencyInput, user: Writer) -> dict:
        store.set_cache_concurrency(user, body.concurrency)
        worker.wake()
        return {"concurrency": body.concurrency}

    @app.get("/api/feedback")
    def feedback_list(user: Reader, response: Response) -> dict:
        response.headers["Cache-Control"] = "private, no-store"
        return {"items": store.feedback(user)}

    @app.post("/api/feedback")
    def feedback_add(body: FeedbackInput, user: Writer, response: Response) -> dict:
        response.headers["Cache-Control"] = "private, no-store"
        text = body.body.strip()
        if not text:
            raise HTTPException(422, "反馈内容不能为空。")
        request_id = body.request_id or secrets.token_hex(32)
        existing = store.feedback_by_request(user, request_id)
        if existing:
            if existing["body"] != text:
                raise HTTPException(409, "同一 request_id 已提交了不同内容。")
            if existing["todo_status"] in {"ready", "processing", "submitting"} or not body.retry:
                return {"feedback": existing, "todo": {"status": existing["todo_status"], "deduplicated": True}}
            item = existing
        else:
            item = store.add_feedback(user, text, request_id=request_id, todo_status="submitting")
        bridge = todo_bridge.submit(
            submitter_user_id=user,
            submitter_auth_revision="",
            idempotency_key=request_id,
            source_route="#/feedback",
            source_ref="",
            raw_text=text,
            retry=body.retry,
        )
        stored_status = "bridge_unavailable" if bridge.status == "unavailable" else bridge.status
        item = store.update_feedback_todo(
            user, item["id"], status=stored_status, todo_id=bridge.task_id, error=bridge.error)
        return {"feedback": item, "todo": bridge.to_dict()}

    @app.post("/api/cache/{bvid}/batch")
    def cache_batch_add(bvid: Bvid, body: BatchCacheInput, user: Writer) -> dict:
        video = video_or_404(bvid)
        if store.usage(user) >= quota:
            raise HTTPException(409, "缓存空间已用完，请先删除一些缓存。")
        parts = video["parts"]
        valid_pages = {p["page"] for p in parts}
        skipped_trailers = 0
        if body.pages is not None:
            selected_pages: list[int] = []
            seen: set[int] = set()
            for pg in body.pages:
                if pg not in valid_pages:
                    raise HTTPException(400, f"没有第 {pg} 集")
                if pg not in seen:
                    seen.add(pg)
                    selected_pages.append(pg)
        else:
            eligible = [p for p in parts if not (body.skip_trailers and is_part_trailer(p))]
            skipped_trailers = len(parts) - len(eligible)
            if not eligible:
                eligible = list(parts)
                skipped_trailers = 0
            selected_pages = [p["page"] for p in eligible]

        existing = {row["page"]: row for row in store.caches(user, bvid)}
        already_ready = 0
        already_active = 0
        queued = 0
        wake = False
        for pg in selected_pages:
            row = existing.get(pg)
            status = row["status"] if row else None
            if body.failed_only:
                if status != "failed":
                    if status == "ready":
                        already_ready += 1
                    elif status in ("queued", "running"):
                        already_active += 1
                    continue
            else:
                if status == "ready":
                    already_ready += 1
                    continue
                if status in ("queued", "running"):
                    already_active += 1
                    continue
            if store.request_cache(user, bvid, pg):
                wake = True
            queued += 1
        if wake:
            worker.wake()
        return {
            "ok": True,
            "queued": queued,
            "already_ready": already_ready,
            "already_active": already_active,
            "skipped_trailers": skipped_trailers,
            "total_eligible": len(selected_pages),
        }

    @app.delete("/api/cache/{bvid}/batch")
    def cache_batch_remove(bvid: Bvid, user: Writer, pending_only: bool = True) -> dict:
        video_or_404(bvid)
        removed = 0
        for row in store.caches(user, bvid):
            if pending_only and row["status"] == "ready":
                continue
            unused = store.release_cache(user, bvid, row["page"], pending_only=pending_only)
            if unused is None:
                continue
            if unused:
                worker.remove_files(bvid, row["page"])
            removed += 1
        return {"ok": True, "removed": removed}

    @app.post("/api/cache/{bvid}/{page}")
    def cache_add(bvid: Bvid, page: Page, user: Writer) -> dict:
        video_or_404(bvid, page)
        if store.usage(user) >= quota:
            raise HTTPException(409, "缓存空间已用完，请先删除一些缓存。")
        if store.request_cache(user, bvid, page):
            worker.wake()
        return {"ok": True}

    @app.delete("/api/cache/{bvid}/{page}")
    def cache_remove(bvid: Bvid, page: Page, user: Writer) -> dict:
        if store.release_cache(user, bvid, page):
            worker.remove_files(bvid, page)
        return {"ok": True}

    def cached_file(user: str, bvid: str, page: int, field: str) -> Path:
        row = store.user_cache(user, bvid, page)
        path = Path(row[field]) if row and row["status"] == "ready" and row[field] else None
        if path is None or not path.is_file():
            raise HTTPException(404, "还没有缓存")
        return path

    @app.get("/media/{bvid}/{page}/video")
    def media_video(bvid: Bvid, page: Page, user: Reader, download: bool = False) -> FileResponse:
        path = cached_file(user, bvid, page, "path")
        return FileResponse(path, media_type="video/mp4", filename=path.name if download else None,
                            headers={"Cache-Control": "private, no-cache"})

    @app.get("/media/{bvid}/{page}/danmaku.xml")
    def media_danmaku(bvid: Bvid, page: Page, user: Reader) -> FileResponse:
        return FileResponse(cached_file(user, bvid, page, "danmaku"), media_type="application/xml",
                            headers={"Cache-Control": "private, no-cache"})

    @app.post("/api/cache/{bvid}/{page}/danmaku")
    def sync_danmaku(bvid: Bvid, page: Page, user: Writer) -> dict:
        folder = cached_file(user, bvid, page, "path").parent
        user_cookies = _cookie_for_user(settings, user)
        target_id, target_page = store.part_target(bvid, page)
        try:
            path = (
                download_danmaku(target_id, target_page, folder, cookies=user_cookies)
                if user_cookies
                else download_danmaku(target_id, target_page, folder)
            )
        except BiliDownloadError as exc:
            raise HTTPException(502, f"同步弹幕失败：{exc}"[:300]) from exc
        if path is None:
            raise HTTPException(404, "这个视频没有弹幕")
        store.set_danmaku(bvid, page, str(path))
        return {"count": path.read_text(encoding="utf-8", errors="ignore").count("<d ")}

    # drafts: visible to their author only ---------------------------------------------
    def draft_or_404(user: str, draft_id: str) -> dict:
        draft = store.draft(user, draft_id)
        if draft is None:
            raise HTTPException(404, "没有这份预览稿")
        return draft

    def draft_view(row: dict) -> dict:
        view = {k: row[k] for k in ("id", "title", "description", "tags", "video_name", "size", "created", "updated")}
        return {**view, "has_video": bool(row["video"]),
                "cover": f"/drafts/{row['id']}/cover?v={int(row['updated'])}" if row["cover"] else None}

    async def receive(request: Request, folder: Path, kind: str, types: dict[str, str], limit: int) -> tuple[Path, str, int]:
        """Stream a request body to disk; the file appears only when complete."""
        name = Path(unquote(request.headers.get("x-file-name", ""))).name[:200]
        suffix = Path(name).suffix.lower()
        if suffix not in types:
            raise HTTPException(415, "只支持 " + "、".join(s[1:] for s in types) + " 文件")
        too_large = HTTPException(413, "文件太大，或存储空间不够")
        if int(request.headers.get("content-length") or 0) > limit:
            raise too_large
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / f"{kind}-{secrets.token_hex(4)}{suffix}"
        partial = target.with_suffix(".part")
        size = 0
        try:
            with partial.open("wb") as out:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise too_large
                    await run_in_threadpool(out.write, chunk)
            if not size:
                raise HTTPException(400, "文件是空的")
            partial.replace(target)
        finally:
            partial.unlink(missing_ok=True)
        return target, name, size

    def replace_file(user: str, draft_id: str, folder: Path, new: Path, **values) -> None:
        old = store.draft(user, draft_id)
        if old is None:  # deleted while uploading
            shutil.rmtree(folder, ignore_errors=True)
            raise HTTPException(404, "没有这份预览稿")
        field = "video" if "video" in values else "cover"
        store.update_draft(user, draft_id, **values)
        if old[field] and Path(old[field]) != new:
            Path(old[field]).unlink(missing_ok=True)

    @app.get("/api/drafts")
    def draft_list(user: Reader) -> list[dict]:
        return [draft_view(row) for row in store.drafts(user)]

    @app.post("/api/drafts")
    def draft_create(body: DraftInput, user: Writer) -> dict:
        draft_id = secrets.token_hex(8)
        store.create_draft(user, draft_id, body.title)
        store.update_draft(user, draft_id, description=body.description, tags=body.tags)
        return {"id": draft_id}

    @app.get("/api/drafts/{draft_id}")
    def draft_detail(draft_id: DraftId, user: Reader) -> dict:
        return draft_view(draft_or_404(user, draft_id))

    @app.put("/api/drafts/{draft_id}")
    def draft_update(draft_id: DraftId, body: DraftInput, user: Writer) -> dict:
        draft_or_404(user, draft_id)
        store.update_draft(user, draft_id, **body.model_dump())
        return {"ok": True}

    @app.put("/api/drafts/{draft_id}/video")
    async def draft_video(draft_id: DraftId, request: Request, user: Writer) -> dict:
        draft = draft_or_404(user, draft_id)
        folder = drafts_dir / draft_id
        room = quota - store.usage(user) + draft["size"]
        path, name, size = await receive(request, folder, "video", VIDEO_TYPES, max(room, 0))
        replace_file(user, draft_id, folder, path, video=str(path), video_name=name, size=size)
        return {"ok": True}

    @app.put("/api/drafts/{draft_id}/cover")
    async def draft_cover(draft_id: DraftId, request: Request, user: Writer) -> dict:
        draft_or_404(user, draft_id)
        folder = drafts_dir / draft_id
        path, _, _ = await receive(request, folder, "cover", COVER_TYPES, MAX_COVER)
        replace_file(user, draft_id, folder, path, cover=str(path))
        return {"ok": True}

    @app.delete("/api/drafts/{draft_id}")
    def draft_delete(draft_id: DraftId, user: Writer) -> dict:
        if store.delete_draft(user, draft_id):
            shutil.rmtree(drafts_dir / draft_id, ignore_errors=True)
        return {"ok": True}

    @app.get("/drafts/{draft_id}/{kind}")
    def draft_file(draft_id: DraftId, kind: str, user: Reader, download: bool = False) -> FileResponse:
        draft = draft_or_404(user, draft_id)
        types = {"video": VIDEO_TYPES, "cover": COVER_TYPES}.get(kind)
        if types is None or not draft[kind] or not Path(draft[kind]).is_file():
            raise HTTPException(404, "没有这个文件")
        path = Path(draft[kind])
        return FileResponse(path, media_type=types[path.suffix], filename=draft["video_name"] if download else None,
                            headers={"Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff"})

    return app
