"""Background downloads, uploader refreshes and opt-in VIP coupon checks."""

from __future__ import annotations

import logging
import os
import re
import shutil
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path
from uuid import uuid4

from chatbili.coupons import CouponError, check_coupon
from chatbili.download import download_video
from chatbili.info import BiliBlockedError, BiliInfoError, fetch_upload_page
from chatbili.web.events import send
from chatbili.web.store import MAX_CACHE_WORKERS, Store

log = logging.getLogger("chatbili.web")
REFRESH_EVERY = 3 * 3600
RETRY_AFTER = 20 * 60
SWEEP_EVERY = 10 * 60
PAGE_SIZE = 30
PAGE_PAUSE = 4  # seconds between consecutive space pages, gentle on Bilibili
AUTO_BACKFILL_PAGES = 4  # extra older pages per pass (up to 150 videos/pass)
LOAD_MORE_PAGES = 5  # extra older pages per explicit user "load more" click
EVENT_MAX_AGE = 2 * 86400  # older unsent events are not worth announcing
PAUSE = 8  # seconds between two uploaders
DNS_RETRY_DELAYS = (1, 2)


def _temporary_dns(exc: Exception) -> bool:
    # urllib and the native engine can wrap socket errors in a download error.
    cause: BaseException | None = exc
    for _ in range(8):
        if cause is None:
            break
        reason = getattr(cause, "reason", cause)
        if isinstance(reason, socket.gaierror) and reason.errno == socket.EAI_AGAIN:
            return True
        cause = cause.__cause__
    return "temporary failure in name resolution" in str(exc).lower()


def _cache_error(exc: Exception) -> str:
    detail = str(exc)
    if re.search(r"(?i)https?[:%]|[?&]\w+=|sessdata|bili_jct|cookie", detail):
        return "缓存失败，请稍后重试。"
    return detail[:300]


class Worker:
    """Bounded episode downloads, one uploader refresh loop and one coupon loop."""

    def __init__(
        self,
        store: Store,
        cache_dir: Path,
        event_command: str | None = None,
        cookie_resolver: Callable[[str | None], Path | None] | None = None,
        *,
        cache_workers: int | None = None,
        mesh_peers: tuple[str, ...] | None = None,
    ) -> None:
        self.store, self.cache_dir, self.event_command = store, cache_dir, event_command
        self.cookie_resolver = cookie_resolver
        if cache_workers is None:
            try:
                cache_workers = int(os.getenv("CHATBILI_CACHE_WORKERS", "2"))
            except ValueError:
                cache_workers = 2
        self.cache_workers = max(1, min(MAX_CACHE_WORKERS, cache_workers))
        if mesh_peers is None:
            mesh_peers = tuple(os.getenv("CHATBILI_MESH_PEERS", "").split(","))
        self.mesh_peers = tuple(dict.fromkeys(p.strip() for p in mesh_peers if p.strip()))
        # Downloads may fall back to site cookies. Account actions must never do so.
        self.coupon_resolver: Callable[[str], Path | None] | None = None
        self.coupon_settings_lock = threading.Lock()
        self.coupon_enabling: dict[str, object] = {}
        self._checking_coupons: set[int] = set()
        self._stop = threading.Event()
        self._download = threading.Condition()
        self._refresh = threading.Event()
        self._pending: dict[int, tuple[int, bool]] = {}  # uploader_id -> (older_page_budget, older_only)
        self._active: set[int] = set()
        self._lock = threading.Lock()

    def start(self) -> None:
        for bvid, page in self.store.requeue_running():
            self.remove_files(bvid, page)
        self.refresh(self.store.due_uploaders(REFRESH_EVERY, RETRY_AFTER))
        # Idle slots sleep until the queue or a user preference changes.
        for index in range(MAX_CACHE_WORKERS):
            threading.Thread(target=self._download_loop, daemon=True, name=f"cache-{index + 1}").start()
        for target in (self._refresh_loop, self._coupon_loop):
            threading.Thread(target=target, daemon=True, name=target.__name__).start()

    def stop(self) -> None:
        self._stop.set()
        self.wake()
        self._refresh.set()

    def wake(self) -> None:
        with self._download:
            self._download.notify_all()

    # VIP coupons ----------------------------------------------------------
    def check_coupon(self, user: str, mid: int, *, scheduled: bool = False) -> dict:
        """Check and claim for one verified account. Manual use does not imply opt-in."""
        with self._lock:
            if mid in self._checking_coupons:
                raise CouponError("正在检查 B 币券，请稍后再试。")
            self._checking_coupons.add(mid)
        reservation = None
        result = "error"
        retry = int(time.time()) + 6 * 3600
        try:
            reservation = self.store.reserve_coupon_check(user, mid, scheduled=scheduled)
            if reservation is None:
                if scheduled:  # disabled, rebound, busy or already checked since the sweep
                    return {}
                if (self.store.coupon_plan(user) or {}).get("mid") == mid:
                    raise CouponError("正在检查 B 币券，请稍后再试。")
            path = self.coupon_resolver(user) if self.coupon_resolver else None
            if path is None:
                raise CouponError("请先扫码登录本人 B 站账号。")
            if reservation is not None:
                status = check_coupon(path, expected_mid=mid, claim=True,
                                      still_enabled=lambda: self.store.coupon_check_active(user, mid, reservation))
            else:
                status = check_coupon(path, expected_mid=mid, claim=True)
            state = status["state"]
            if status["mid"] != mid or state not in ("claimed", "received", "available", "unavailable"):
                raise CouponError("无法确认 B 币券状态。")
            now = int(time.time())
            next_at = status.get("next_at") or 0
            if state in ("claimed", "received") and now < next_at <= now + 32 * 86400:
                retry = int(next_at) + 300
            elif state != "available":
                retry = now + 86400
            result = state
            return status
        except CouponError:
            raise
        except Exception:
            raise CouponError("B 币券检查失败，请稍后再试。") from None
        finally:
            with self._lock:
                self._checking_coupons.discard(mid)
            if reservation is not None:
                self.store.finish_coupon_check(user, mid, reservation, result, retry)

    def _coupon_loop(self) -> None:
        while not self._stop.is_set():
            try:
                for row in self.store.due_coupon_plans():
                    if self._stop.is_set():
                        return
                    try:
                        self.check_coupon(row["user"], row["mid"], scheduled=True)
                    except CouponError:
                        continue  # status recorded without logging upstream responses
            except Exception:
                log.warning("Could not process B coin coupon schedules")
            self._stop.wait(SWEEP_EVERY)

    # downloads --------------------------------------------------------------
    def folder(self, bvid: str, page: int) -> Path:
        return self.cache_dir / bvid / f"p{page}"

    def remove_files(self, bvid: str, page: int) -> None:
        # A new request can arrive after the old cache row was dropped. Detach
        # the old folder before a worker can claim the same path again.
        with self._download:
            if self.store.cache_exists(bvid, page):
                return
            folder = self.folder(bvid, page)
            old = folder.with_name(f".discard-{uuid4().hex}")
            try:
                folder.rename(old)
            except FileNotFoundError:
                return
            except OSError:
                log.warning("Could not detach cache %s p%s", bvid, page)
                return
        shutil.rmtree(old, ignore_errors=True)

    def _download_loop(self) -> None:
        while True:
            with self._download:
                while not self._stop.is_set():
                    job = self.store.next_cache(self.cache_workers)
                    if job:
                        break
                    self._download.wait()
                else:
                    return
            self.run_download(job["bvid"], job["page"], user=job.get("user"))

    def run_download(self, bvid: str, page: int, *, user: str | None = None) -> None:
        last = 0.0

        def progress(size: int) -> None:
            nonlocal last
            if time.monotonic() - last > 1:
                last = time.monotonic()
                self.store.cache_size(bvid, page, size)

        try:
            target_id, target_page = self.store.part_target(bvid, page)
            for attempt in range(len(DNS_RETRY_DELAYS) + 1):
                cookies = self.cookie_resolver(user) if self.cookie_resolver else None
                try:
                    video = download_video(
                        target_id, self.folder(bvid, page), page=target_page, danmaku=True,
                        cookies=cookies, use_default_cookies=False, mesh_peers=self.mesh_peers,
                        on_progress=progress)[0]
                    break
                except Exception as exc:
                    if attempt == len(DNS_RETRY_DELAYS) or not _temporary_dns(exc):
                        raise
                    if self._stop.wait(DNS_RETRY_DELAYS[attempt]):
                        return  # leave running for startup recovery
            unused = self.store.finish_cache(
                bvid, page, status="ready", path=str(video.path), size=video.path.stat().st_size,
                mesh_bytes=video.mesh_bytes, height=video.height, danmaku=str(video.danmaku_path) if video.danmaku_path else None)
        except Exception as exc:  # one failed video must not stop the queue
            error = _cache_error(exc)
            log.warning("cache %s p%s failed: %s", bvid, page, error)
            unused = self.store.finish_cache(bvid, page, status="failed", error=error)
        if unused:
            self.remove_files(bvid, page)

    # refreshes ----------------------------------------------------------------
    def refresh(self, uploader_ids: list[int], *, backfill_pages: int = AUTO_BACKFILL_PAGES) -> None:
        with self._lock:
            for uid in uploader_ids:
                prev_budget, _ = self._pending.get(uid, (0, False))
                self._pending[uid] = (max(prev_budget, backfill_pages), False)
        self._refresh.set()

    def load_more(self, uploader_id: int, *, pages: int = LOAD_MORE_PAGES) -> None:
        """Prioritize fetching older archive pages for one uploader."""
        with self._lock:
            prev_budget, _ = self._pending.pop(uploader_id, (0, True))
            self._pending = {uploader_id: (max(prev_budget, pages), True), **self._pending}
        self._refresh.set()

    def refreshing(self) -> set[int]:
        with self._lock:
            return set(self._pending) | self._active.copy()

    def _refresh_loop(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                uploader = next(iter(self._pending), None)
                budget, older_only = self._pending.pop(uploader) if uploader is not None else (0, False)
                if uploader is not None:
                    self._active.add(uploader)
            if uploader is None:
                if not self._refresh.wait(SWEEP_EVERY):
                    self.refresh(self.store.due_uploaders(REFRESH_EVERY, RETRY_AFTER))
                self._refresh.clear()
                continue
            blocked = False
            try:
                self.run_refresh(uploader, backfill_pages=budget, older_only=older_only)
            except BiliBlockedError as exc:
                blocked = True
                self.store.set_uploader(uploader, name=None, error=str(exc))
            except Exception as exc:
                log.exception("refresh %s failed", uploader)
                self.store.set_uploader(uploader, name=None, error=str(exc)[:300])
            self.send_events()
            with self._lock:
                self._active.discard(uploader)
                if blocked:  # the periodic sweep picks up the rest later
                    self._pending.clear()
                more = bool(self._pending)
            if more:
                self._stop.wait(PAUSE)

    def send_events(self) -> None:
        if not self.event_command:
            return
        for video in self.store.unsent_news(EVENT_MAX_AGE):
            try:
                send(self.event_command, video)
            except Exception as exc:  # retried after the next refresh
                log.warning("ChatEvent did not accept %s: %s", video["bvid"], exc)
                return
            self.store.mark_sent(video["bvid"])

    def _store_page(self, uploader: int, videos, *, check_news: bool, baseline: float | None) -> str | None:
        name = None
        for video in videos:
            self.store.put_video(video, hydrated=False)
            if video.owner_id == uploader:
                name = name or video.owner_name or None
                if check_news and baseline is not None and video.published > baseline:
                    self.store.add_news(uploader, video.bvid)
        return name

    def run_refresh(self, uploader: int, *, backfill_pages: int = AUTO_BACKFILL_PAGES, older_only: bool = False) -> None:
        name = error = None
        started = time.time()
        baseline = self.store.baseline(uploader)
        row = self.store.uploader(uploader) or {}
        next_page = max(2, int(row.get("next_page") or 2))
        complete = bool(row.get("complete"))
        total = row.get("total")
        try:
            skip_first = older_only and total is not None and not complete
            if not skip_first:
                # Always read page 1 first so newest uploads and news arrive immediately.
                first = fetch_upload_page(uploader, page=1, page_size=PAGE_SIZE)
                name = self._store_page(uploader, first.videos, check_news=True, baseline=baseline) or name
                total = first.total
                if first.page_size >= total or not first.videos:
                    complete = True
                    next_page = 2
                self.store.set_uploader_progress(
                    uploader, name=name, total=total, next_page=next_page, complete=complete
                )
                self.store.set_baseline(uploader, started)

            # Gently backfill older archive pages from resumable `next_page` cursor.
            fetched_older = 0
            while not complete and fetched_older < backfill_pages:
                if (not skip_first or fetched_older > 0) and self._stop.wait(PAGE_PAUSE):
                    return
                older = fetch_upload_page(uploader, page=next_page, page_size=PAGE_SIZE)
                name = self._store_page(uploader, older.videos, check_news=False, baseline=baseline) or name
                total = older.total
                fetched_older += 1
                if not older.videos or next_page * older.page_size >= total:
                    complete = True
                else:
                    next_page += 1
                self.store.set_uploader_progress(
                    uploader, name=name, total=total, next_page=next_page, complete=complete
                )
        except BiliBlockedError:
            raise
        except BiliInfoError as exc:
            error = str(exc)[:300]
        self.store.set_uploader(uploader, name=name, error=error, total=total, next_page=next_page, complete=complete)
