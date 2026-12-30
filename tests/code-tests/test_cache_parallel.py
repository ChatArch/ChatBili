"""Synthetic cache jobs only. No Bilibili, Mesh or account files are needed."""
import socket
import threading
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from chatbili.web import worker as module
from chatbili.web.store import Store
from chatbili.web.worker import Worker


@pytest.fixture
def store(tmp_path):
    db = Store(tmp_path / "cache.db")
    yield db
    db.close()


@pytest.mark.parametrize("value,expected", [("0", 1), ("3", 3), ("5", 5), ("6", 5), ("invalid", 2)])
def test_worker_limit_and_peer_defaults(store, tmp_path, monkeypatch, value, expected):
    monkeypatch.setenv("CHATBILI_CACHE_WORKERS", value)
    monkeypatch.delenv("CHATBILI_MESH_PEERS", raising=False)
    worker = Worker(store, tmp_path)
    assert worker.cache_workers == expected and not worker.mesh_peers


def test_two_downloads_per_wake_and_no_duplicate_for_shared_claim(store, tmp_path, monkeypatch):
    monkeypatch.delenv("CHATBILI_CACHE_WORKERS", raising=False)
    monkeypatch.setenv("CHATBILI_MESH_PEERS", " a, b ,a,, ")
    worker = Worker(store, tmp_path, cookie_resolver=lambda user: tmp_path / user)
    idle, ready, release, third = (threading.Event() for _ in range(4))
    calls = {}
    waiting = set()
    threads = []
    run = worker._download_loop
    claim = store.next_cache

    def next_cache(default):
        job = claim(default)
        if job is None:
            waiting.add(threading.current_thread())
            if len(waiting) == 5:
                idle.set()
        return job

    def watch():
        threads.append(threading.current_thread())
        run()

    def fake_download(target, folder, *, page, cookies, use_default_cookies, mesh_peers, **kwargs):
        assert use_default_cookies is False and mesh_peers == ("a", "b")
        assert target == "video" and page not in calls
        calls[page] = cookies
        if len(calls) == 2:
            ready.set()
        if page == 3:
            third.set()
        assert release.wait(3)
        folder.mkdir(parents=True)
        path = folder / "file.mp4"
        path.write_bytes(b"video")
        return [SimpleNamespace(path=path, height=1080, danmaku_path=None, mesh_bytes=3)]

    monkeypatch.setattr(module, "download_video", fake_download)
    monkeypatch.setattr(store, "next_cache", next_cache)
    monkeypatch.setattr(worker, "_download_loop", watch)
    monkeypatch.setattr(worker, "_refresh_loop", lambda: None)
    monkeypatch.setattr(worker, "_coupon_loop", lambda: None)
    worker.start()
    try:
        assert idle.wait(2)
        for page in (1, 2, 3):
            store.request_cache("alice", "video", page)
        assert not store.request_cache("bob", "video", 1)
        worker.wake()
        assert ready.wait(2) and len(threads) == 5
        assert {r["page"]: r["status"] for r in store.caches("alice")} == {
            1: "running", 2: "running", 3: "queued"}
        assert calls == {1: tmp_path / "bob", 2: tmp_path / "alice"}
        assert not store.release_cache("alice", "video", 1)  # Bob still wants this page.
        assert not store.release_cache("alice", "video", 2)  # No claims, cleaned on completion.
        release.set()
        assert third.wait(2)
    finally:
        release.set()
        worker.stop()
        for thread in threads:
            thread.join(timeout=3)
            assert not thread.is_alive()
    assert store.user_cache("bob", "video", 1)["status"] == "ready"
    assert store.user_cache("bob", "video", 1)["mesh_bytes"] == 3
    assert store.user_cache("alice", "video", 3)["status"] == "ready"
    assert not worker.folder("video", 2).exists()


def test_claims_are_exclusive_across_connections_and_restart_skips_orphans(store, tmp_path):
    other = Store(tmp_path / "cache.db")
    try:
        for page in (1, 2):
            store.request_cache("user", "v", page)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = list(pool.map(lambda db: db.next_cache(), (store, other)))
        assert {job["page"] for job in jobs} == {1, 2}
        assert other.next_cache() is None
        other.release_cache("user", "v", 1)
        store.cache_size("v", 2, 128)
        assert store.requeue_running() == [("v", 1)]
        job = other.next_cache()
        assert job["page"] == 2 and job["size"] == 0
        assert store.next_cache() is None
    finally:
        other.close()


def test_batch_cancel_preserves_newly_ready_page_and_cleanup_skips_reclaimed_path(store, tmp_path):
    worker = Worker(store, tmp_path)
    store.request_cache("a", "v", 1)
    store.next_cache()
    store.finish_cache("v", 1, status="ready")
    assert store.release_cache("a", "v", 1, pending_only=True) is None
    assert store.user_cache("a", "v", 1)["status"] == "ready"
    assert store.release_cache("a", "v", 1)
    store.request_cache("b", "v", 1)
    store.next_cache()
    folder = worker.folder("v", 1)
    folder.mkdir(parents=True)
    worker.remove_files("v", 1)
    assert folder.is_dir()


@pytest.mark.parametrize("transient,count", [(True, 3), (False, 1)])
def test_dns_retries_are_bounded_and_urls_private(store, tmp_path, monkeypatch, caplog, transient, count):
    worker = Worker(store, tmp_path)
    calls = []

    def fail(*args, **kwargs):
        calls.append(1)
        cause = socket.gaierror(socket.EAI_AGAIN if transient else socket.EAI_NONAME, "dns")
        raise RuntimeError("https://cdn.invalid/path?sign=secret") from cause

    monkeypatch.setattr(module, "DNS_RETRY_DELAYS", (0, 0))
    monkeypatch.setattr(module, "download_video", fail)
    store.request_cache("a", "v", 1)
    store.next_cache()
    worker.run_download("v", 1, user="a")
    row = store.user_cache("a", "v", 1)
    assert row["status"] == "failed" and len(calls) == count
    assert "secret" not in row["error"] + caplog.text


def test_site_limit_applies_across_independent_claimers(store, tmp_path):
    other = Store(tmp_path / "cache.db")
    try:
        for user in ("a", "b"):
            store.set_cache_concurrency(user, 5)
            for page in range(1, 6):
                store.request_cache(user, user, page)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs = list(pool.map(lambda db: db.next_cache(), (store, other) * 5))
        assert len([job for job in jobs if job]) == 5
        assert other.next_cache() is None
        store.finish_cache("a", 1, status="ready")
        assert other.next_cache()["user"] == "b"
    finally:
        other.close()


def test_limit_change_applies_to_waiting_jobs_only(store, tmp_path):
    for page in range(1, 7):
        store.request_cache("alice", "v", page)
    assert [store.next_cache()["page"] for _ in range(2)] == [1, 2]
    assert store.next_cache() is None
    store.set_cache_concurrency("alice", 5)
    assert [store.next_cache()["page"] for _ in range(3)] == [3, 4, 5]
    assert store.next_cache() is None
    store.set_cache_concurrency("alice", 1)
    assert sum(row["status"] == "running" for row in store.caches("alice")) == 5
    for page in range(1, 5):
        store.finish_cache("v", page, status="ready")
        assert store.next_cache() is None
    store.request_cache("bob", "another", 1)
    assert store.next_cache()["user"] == "bob"
    store.finish_cache("v", 5, status="ready")
    assert store.next_cache()["page"] == 6
    reopened = Store(tmp_path / "cache.db")
    try:
        assert reopened.cache_concurrency("alice") == 1
        assert reopened.cache_concurrency("bob") == 2
    finally:
        reopened.close()
