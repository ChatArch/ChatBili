"""Background work: cache downloads and paginated uploader refreshes."""

from __future__ import annotations

import logging
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path

from chatbili.download import download_video
from chatbili.info import BiliBlockedError, BiliInfoError, fetch_upload_page
from chatbili.web.events import send
from chatbili.web.store import Store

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


class Worker:
    """One download at a time and one refresh at a time, to stay gentle with Bilibili."""

    def __init__(
        self,
        store: Store,
        cache_dir: Path,
        event_command: str | None = None,
        cookie_resolver: Callable[[str | None], Path | None] | None = None,
    ) -> None:
        self.store, self.cache_dir, self.event_command = store, cache_dir, event_command
        self.cookie_resolver = cookie_resolver
        self._stop = threading.Event()
        self._download = threading.Event()
        self._refresh = threading.Event()
        self._pending: dict[int, tuple[int, bool]] = {}  # uploader_id -> (older_page_budget, older_only)
        self._active: set[int] = set()
        self._lock = threading.Lock()

    def start(self) -> None:
        self.store.requeue_running()
        self._download.set()
        self.refresh(self.store.due_uploaders(REFRESH_EVERY, RETRY_AFTER))
        for target in (self._download_loop, self._refresh_loop):
            threading.Thread(target=target, daemon=True, name=target.__name__).start()

    def stop(self) -> None:
        self._stop.set()
        self._download.set()
        self._refresh.set()

    def wake(self) -> None:
        self._download.set()

    # downloads --------------------------------------------------------------
    def folder(self, bvid: str, page: int) -> Path:
        return self.cache_dir / bvid / f"p{page}"

    def remove_files(self, bvid: str, page: int) -> None:
        shutil.rmtree(self.folder(bvid, page), ignore_errors=True)

    def _download_loop(self) -> None:
        while not self._stop.is_set():
            job = self.store.next_cache()
            if job is None:
                self._download.wait()
                self._download.clear()
                continue
            self.run_download(job["bvid"], job["page"], user=job.get("user"))

    def run_download(self, bvid: str, page: int, *, user: str | None = None) -> None:
        last = 0.0

        def progress(size: int) -> None:
            nonlocal last
            if time.monotonic() - last > 1:
                last = time.monotonic()
                self.store.cache_size(bvid, page, size)

        cookies = self.cookie_resolver(user) if self.cookie_resolver else None
        target_id, target_page = self.store.part_target(bvid, page)
        try:
            video = download_video(
                target_id, self.folder(bvid, page), page=target_page, danmaku=True,
                cookies=cookies, on_progress=progress)[0]
            unused = self.store.finish_cache(
                bvid, page, status="ready", path=str(video.path), size=video.path.stat().st_size,
                height=video.height, danmaku=str(video.danmaku_path) if video.danmaku_path else None)
        except Exception as exc:  # one failed video must not stop the queue
            log.warning("cache %s p%s failed: %s", bvid, page, exc)
            unused = self.store.finish_cache(bvid, page, status="failed", error=str(exc)[:300])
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
