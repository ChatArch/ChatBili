"""Background work: cache downloads and uploader refreshes."""

from __future__ import annotations

import logging
import shutil
import threading
import time
from pathlib import Path

from chatbili.download import VideoTarget, download_video
from chatbili.info import BiliBlockedError, BiliInfoError, fetch_video, list_uploads
from chatbili.web.events import send
from chatbili.web.store import Store

log = logging.getLogger("chatbili.web")
REFRESH_EVERY = 3 * 3600
RETRY_AFTER = 20 * 60
SWEEP_EVERY = 10 * 60
DETAIL_PAUSE = 2  # seconds between two video lookups
OWN_UPLOADS = 30  # one page of Bilibili's list, for accounts marked as the user's own
EVENT_MAX_AGE = 2 * 86400  # older unsent events are not worth announcing
PAUSE = 10  # seconds between two uploaders


class Worker:
    """One download at a time and one refresh at a time, to stay gentle with Bilibili."""

    def __init__(self, store: Store, cache_dir: Path, event_command: str | None = None) -> None:
        self.store, self.cache_dir, self.event_command = store, cache_dir, event_command
        self._stop = threading.Event()
        self._download = threading.Event()
        self._refresh = threading.Event()
        self._pending: dict[int, None] = {}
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
            self.run_download(job["bvid"], job["page"])

    def run_download(self, bvid: str, page: int) -> None:
        last = 0.0

        def progress(size: int) -> None:
            nonlocal last
            if time.monotonic() - last > 1:
                last = time.monotonic()
                self.store.cache_size(bvid, page, size)

        try:
            video = download_video(
                bvid, self.folder(bvid, page), page=page, danmaku=True, on_progress=progress)[0]
            unused = self.store.finish_cache(
                bvid, page, status="ready", path=str(video.path), size=video.path.stat().st_size,
                height=video.height, danmaku=str(video.danmaku_path) if video.danmaku_path else None)
        except Exception as exc:  # one failed video must not stop the queue
            log.warning("cache %s p%s failed: %s", bvid, page, exc)
            unused = self.store.finish_cache(bvid, page, status="failed", error=str(exc)[:300])
        if unused:
            self.remove_files(bvid, page)

    # refreshes ----------------------------------------------------------------
    def refresh(self, uploader_ids: list[int]) -> None:
        with self._lock:
            self._pending.update(dict.fromkeys(uploader_ids))
        self._refresh.set()

    def refreshing(self) -> set[int]:
        with self._lock:
            return set(self._pending)

    def _refresh_loop(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                uploader = next(iter(self._pending), None)
            if uploader is None:
                if not self._refresh.wait(SWEEP_EVERY):
                    self.refresh(self.store.due_uploaders(REFRESH_EVERY, RETRY_AFTER))
                self._refresh.clear()
                continue
            blocked = False
            try:
                self.run_refresh(uploader)
            except BiliBlockedError as exc:
                blocked = True
                self.store.set_uploader(uploader, name=None, error=str(exc))
            except Exception as exc:
                log.exception("refresh %s failed", uploader)
                self.store.set_uploader(uploader, name=None, error=str(exc)[:300])
            self.send_events()
            with self._lock:
                self._pending.pop(uploader, None)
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

    def run_refresh(self, uploader: int) -> None:
        name = error = None
        started, baseline = time.time(), self.store.baseline(uploader)
        try:
            for bvid in list_uploads(uploader, OWN_UPLOADS if self.store.is_mine(uploader) else 12):
                known = self.store.video(bvid)
                if known is None:
                    if self._stop.wait(DETAIL_PAUSE):
                        return
                    try:
                        info = fetch_video(VideoTarget(bvid))
                    except BiliBlockedError:
                        raise  # videos stored so far are kept
                    except BiliInfoError as exc:
                        error = str(exc)[:300]
                        continue
                    self.store.put_video(info)
                    known = {"owner_id": info.owner_id, "owner_name": info.owner_name, "published": info.published}
                if known["owner_id"] == uploader:
                    name = name or known["owner_name"]
                    if baseline is not None and known["published"] > baseline:
                        self.store.add_news(uploader, bvid)
        except BiliBlockedError:
            raise
        except BiliInfoError as exc:
            error = str(exc)[:300]
        if error is None:
            self.store.set_baseline(uploader, started)
        self.store.set_uploader(uploader, name=name, error=error)
