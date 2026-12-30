from dataclasses import replace

import pytest

pytest.importorskip("chatlogin")
from fastapi import APIRouter, HTTPException
from fastapi.testclient import TestClient

from chatbili import download as dl
from chatbili.info import BiliBlockedError, BiliInfoError, UploadPage, VideoInfo, VideoPart, _parse_duration, parse_uploader
from chatbili.web import server, worker as worker_module
from chatbili.web.events import video_event

A, B = "BV17x411w7KC", "BV1wvkqzAEAr"


def info(bvid=A, owner=7, parts=2):
    return VideoInfo(bvid, "title", "https://i0.hdslb.com/x.jpg", "", 60, 100, owner, "up",
                     [VideoPart(n, f"p{n}", 30) for n in range(1, parts + 1)])


class FakeAuth:
    router = APIRouter()

    async def current_user(self, request):
        name = request.headers.get("x-user")
        if not name:
            raise HTTPException(401)
        return type("P", (), {"user_id": name})()

    async def csrf_user(self, request):
        if request.headers.get("x-csrf-token") != "ok":
            raise HTTPException(403)
        return await self.current_user(request)


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "fetch_video", lambda target: info())
    settings = server.Settings(home=tmp_path, origin="http://127.0.0.1:1", quota_gb=1e-6)  # about 1 KB
    return server.create_app(settings, auth=FakeAuth(), start_worker=False)


def client(app, name):
    return TestClient(app, headers={"x-user": name, "x-csrf-token": "ok"})


def fake_download(size=500):
    def run(target, folder, **kwargs):
        folder.mkdir(parents=True)
        path = folder / "v.mp4"
        path.write_bytes(b"x" * size)
        return [dl.DownloadedVideo(target, "t", path, 1080)]
    return run


def test_everything_needs_login_and_writes_need_csrf(app):
    anonymous = TestClient(app)
    assert anonymous.get("/", follow_redirects=False).status_code == 303
    for path in ("/api/home", "/api/me", "/api/news", "/api/leisure", "/api/cache", "/api/drafts", f"/media/{A}/1/video", f"/api/videos/{A}"):
        assert anonymous.get(path).status_code == 401
    assert TestClient(app, headers={"x-user": "a"}).post("/api/videos", json={"target": A}).status_code == 403


def test_lists_and_progress_are_private(app):
    a, b = client(app, "a"), client(app, "b")
    assert a.post("/api/videos", json={"target": A}).json() == {"bvid": A, "page": 1}
    a.put(f"/api/videos/{A}/2/progress", json={"position": 12})
    home = a.get("/api/home").json()
    assert home["saved"][0]["resume"] == {"page": 2, "position": 12}
    assert home["continue"][0]["bvid"] == A
    assert b.get("/api/home").json()["saved"] == []
    assert a.put(f"/api/videos/{A}/3/progress", json={"position": 1}).status_code == 404
    assert a.post("/api/videos", json={"target": "nonsense"}).status_code == 400


def test_cache_is_shared_on_disk_but_private_per_user(app, monkeypatch):
    monkeypatch.setattr(worker_module, "download_video", fake_download())
    a, b = client(app, "a"), client(app, "b")
    a.post("/api/videos", json={"target": A})
    a.post(f"/api/cache/{A}/1")
    job = app.state.store.next_cache()
    app.state.worker.run_download(job["bvid"], job["page"])
    assert a.get(f"/media/{A}/1/video", headers={"range": "bytes=0-9"}).status_code == 206
    assert b.get(f"/media/{A}/1/video").status_code == 404
    b.post(f"/api/cache/{A}/1")
    assert app.state.store.next_cache() is None  # reused, not downloaded twice
    a.delete(f"/api/cache/{A}/1")
    assert a.get(f"/media/{A}/1/video").status_code == 404
    assert b.get(f"/media/{A}/1/video").status_code == 200
    b.delete(f"/api/cache/{A}/1")
    assert not app.state.worker.folder(A, 1).exists()


def test_cancelled_download_is_removed_when_it_finishes(app, monkeypatch):
    monkeypatch.setattr(worker_module, "download_video", fake_download())
    a = client(app, "a")
    a.post("/api/videos", json={"target": A})
    a.post(f"/api/cache/{A}/1")
    app.state.store.next_cache()
    a.delete(f"/api/cache/{A}/1")
    app.state.worker.run_download(A, 1)
    assert not app.state.worker.folder(A, 1).exists()
    assert app.state.store._all("SELECT * FROM caches") == []


def test_failed_download_can_be_retried_and_quota_applies(app, monkeypatch):
    def fail(*args, **kwargs):
        raise dl.BiliDownloadError("blocked")

    monkeypatch.setattr(worker_module, "download_video", fail)
    a = client(app, "a")
    a.post("/api/videos", json={"target": A})
    a.post(f"/api/cache/{A}/1")
    app.state.store.next_cache()
    app.state.worker.run_download(A, 1)
    assert a.get("/api/cache").json()["items"][0]["error"] == "blocked"
    a.post(f"/api/cache/{A}/1")
    monkeypatch.setattr(worker_module, "download_video", fake_download(5000))
    app.state.store.next_cache()
    app.state.worker.run_download(A, 1)
    assert a.post(f"/api/cache/{A}/2").status_code == 409


def test_follow_marks_own_account_and_survives_a_bad_video(app, monkeypatch):
    monkeypatch.setattr(worker_module, "fetch_upload_page", lambda uploader, page=1, page_size=30: UploadPage([info(B)], page, page_size, 1))
    monkeypatch.setattr(worker_module, "PAGE_PAUSE", 0)
    a = client(app, "a")
    a.post("/api/follows", json={"uploader": "https://space.bilibili.com/7/video"})
    app.state.worker.run_refresh(7)
    assert [v["bvid"] for v in a.get("/api/home").json()["following"]] == [B]
    a.post("/api/follows", json={"uploader": "7", "mine": True})
    home = a.get("/api/home").json()
    assert home["following"] == [] and home["mine"][0]["bvid"] == B
    assert a.get("/api/follows").json()[0]["name"] == "up"


def test_blocked_uploader_is_retried_later(app):
    a, store = client(app, "a"), app.state.store
    a.post("/api/follows", json={"uploader": "7"})
    assert store.due_uploaders(100, 10) == [7]
    store.set_uploader(7, name=None, error="blocked")
    assert store.due_uploaders(100, 10) == []
    assert store.due_uploaders(100, -1) == [7]
    assert a.get("/api/home").json()["refresh_error"] == "blocked"
    store.set_uploader(7, name="up", error=None, complete=True)
    assert store.due_uploaders(100, -1) == []


def test_topics_filter_the_feed_and_dismissed_videos_stay_hidden(app, monkeypatch):
    a, b = client(app, "a"), client(app, "b")
    for user in (a, b):
        user.post("/api/follows", json={"uploader": "7"})
    app.state.store.put_video(info(B))
    topic = a.post("/api/topics", json={"name": "分集", "words": "P2，none"}).json()["id"]
    assert a.get("/api/home").json()["following"][0]["topics"] == [topic]
    assert b.get("/api/topics").json() == []
    a.put(f"/api/videos/{B}/dismissed")
    assert a.get("/api/home").json()["following"] == []
    assert len(b.get("/api/home").json()["following"]) == 1
    a.delete(f"/api/videos/{B}/dismissed")
    a.post("/api/topics", json={"name": "TITLE", "hide": True})
    home = a.get("/api/home").json()
    assert home["following"] == [] and home["hidden_count"] == 1


def test_my_space_collects_uploads_history_and_hidden_videos(app):
    a, b = client(app, "a"), client(app, "b")
    a.post("/api/videos", json={"target": A})
    app.state.store.put_video(info(B, owner=9))
    a.post("/api/follows", json={"uploader": "7", "mine": True})
    a.post("/api/follows", json={"uploader": "9"})
    a.put(f"/api/videos/{A}/1/progress", json={"position": 30, "done": True})
    a.put(f"/api/videos/{A}/2/visit")
    a.put(f"/api/videos/{B}/1/visit")
    a.put(f"/api/videos/{B}/dismissed")
    space = a.get("/api/me").json()
    assert [x["id"] for x in space["accounts"]] == [7] and space["following"] == 1
    assert [v["bvid"] for v in space["uploads"]] == [A] and [v["bvid"] for v in space["dismissed"]] == [B]
    assert [(v["bvid"], v["last_page"]) for v in space["history"]] == [(B, 1), (A, 2)]
    other = b.get("/api/me").json()
    assert other["history"] == other["uploads"] == other["accounts"] == other["dismissed"] == []
    assert a.put(f"/api/videos/{A}/3/visit").status_code == 404
    b.delete(f"/api/videos/{A}/history")
    a.delete(f"/api/videos/{B}/history")
    assert [v["bvid"] for v in a.get("/api/me").json()["history"]] == [A]
    assert app.state.store.is_mine(7) and not app.state.store.is_mine(9)


def test_only_videos_after_the_first_look_become_news(app, monkeypatch):
    sent, uploads, future = [], [replace(info(A), published=100)], 4_000_000_000
    monkeypatch.setattr(worker_module, "fetch_upload_page",
                        lambda uploader, page=1, page_size=30: UploadPage(list(uploads), page, page_size, len(uploads)))
    monkeypatch.setattr(worker_module, "PAGE_PAUSE", 0)
    monkeypatch.setattr(worker_module, "send", lambda command, video: sent.append(video["bvid"]))
    a, b, worker = client(app, "a"), client(app, "b"), app.state.worker
    worker.event_command = "chatevent"
    a.post("/api/follows", json={"uploader": "7"})
    worker.run_refresh(7)
    assert a.get("/api/news").json() == []
    uploads.insert(0, replace(info(B), published=future))
    for _ in range(2):
        worker.run_refresh(7)
        worker.send_events()
    assert sent == [B]
    assert [(v["bvid"], v["unread"]) for v in a.get("/api/news").json()] == [(B, True)]
    assert b.get("/api/news").json() == []
    a.put("/api/news/seen")
    assert a.get("/api/news").json()[0]["unread"] is False


def test_event_names_the_uploader_and_no_website_user():
    video = {"bvid": B, "published": 100, "owner_id": 7, "owner_name": "up", "title": "t", "duration": 9, "parts": [1]}
    event = video_event(video)
    assert event["id"] == f"video.published:{B}" and event["actor"]["id"] == "7"
    assert event["occurred_at"] == "1970-01-01T00:01:40+00:00" and "user" not in event["payload"]


def test_danmaku_sync_needs_a_cached_video(app, monkeypatch):
    monkeypatch.setattr(worker_module, "download_video", fake_download())

    def danmaku(bvid, page, folder):
        path = folder / "new.danmaku.xml"
        path.write_text('<i><d p="1,1">a</d><d p="2,1">b</d></i>')
        return path

    monkeypatch.setattr(server, "download_danmaku", danmaku)
    a = client(app, "a")
    a.post("/api/videos", json={"target": A})
    assert a.post(f"/api/cache/{A}/1/danmaku").status_code == 404
    a.post(f"/api/cache/{A}/1")
    app.state.store.next_cache()
    app.state.worker.run_download(A, 1)
    assert a.post(f"/api/cache/{A}/1/danmaku").json() == {"count": 2}
    assert "<d " in a.get(f"/media/{A}/1/danmaku.xml").text


def test_drafts_are_visible_to_the_author_only(app, tmp_path):
    a, b = client(app, "a"), client(app, "b")
    draft = a.post("/api/drafts", json={"title": "稿"}).json()["id"]
    put = lambda c, kind, name, data: c.put(f"/api/drafts/{draft}/{kind}", content=data, headers={"x-file-name": name})
    assert put(a, "video", "%E7%A8%BF.mp4", b"v" * 300).status_code == 200
    assert put(a, "cover", "c.png", b"c").status_code == 200
    assert put(a, "video", "x.html", b"v").status_code == 415
    assert put(a, "video", "big.mp4", b"v" * 5000).status_code == 413
    assert put(b, "video", "x.mp4", b"v").status_code == 404
    detail = a.get(f"/api/drafts/{draft}").json()
    assert detail["video_name"] == "稿.mp4" and detail["size"] == 300
    assert a.get(f"/drafts/{draft}/video").content == b"v" * 300
    assert b.get(f"/drafts/{draft}/video").status_code == 404
    assert b.get(f"/api/drafts/{draft}").status_code == 404
    b.delete(f"/api/drafts/{draft}")
    assert len(list((tmp_path / "drafts" / draft).iterdir())) == 2
    a.delete(f"/api/drafts/{draft}")
    assert not (tmp_path / "drafts" / draft).exists()


@pytest.mark.parametrize("raw", ["88461692", "UID: 88461692", "https://space.bilibili.com/88461692/video?x=1"])
def test_parse_uploader(raw):
    assert parse_uploader(raw) == 88461692


@pytest.mark.parametrize("raw", ["", "abc", "https://example.com/88461692"])
def test_parse_uploader_rejects_other_input(raw):
    with pytest.raises(ValueError):
        parse_uploader(raw)


def test_home_includes_followed_uploaders_excluding_mine(app):
    a = client(app, "a")
    a.post("/api/follows", json={"uploader": "7", "mine": True})
    a.post("/api/follows", json={"uploader": "9", "mine": False})
    a.post("/api/follows", json={"uploader": "11", "mine": False})
    app.state.store.set_uploader(9, name="闪客", error=None)
    app.state.store.set_uploader(11, name="钰子一", error="blocked")
    home = a.get("/api/home").json()
    assert [(u["id"], u["name"], u["error"]) for u in home["uploaders"]] == [
        (9, "闪客", None),
        (11, "钰子一", "blocked"),
    ]


def test_optional_theme_directory_serving_and_safety(tmp_path):
    settings = server.Settings(home=tmp_path, origin="http://127.0.0.1:1")
    plain_app = server.create_app(settings, auth=FakeAuth(), start_worker=False)
    plain = client(plain_app, "a")
    assert "/theme/site-theme.css" not in plain.get("/").text
    assert plain.get("/theme/site-theme.css").status_code == 404
    assert plain.get("/favicon.ico").status_code == 404

    theme = tmp_path / "theme"
    theme.mkdir()
    (theme / "site-theme.css").write_text("body{color:blue}", encoding="utf-8")
    (theme / "login-theme.css").write_text(".page{background:black}", encoding="utf-8")
    (theme / "site-banner-light.webp").write_bytes(b"RIFF")
    (theme / "favicon-32.png").write_bytes(b"\x89PNG")
    (theme / "apple-touch-icon.png").write_bytes(b"\x89PNG")
    (theme / "favicon.ico").write_bytes(b"\x00\x00\x01\x00")
    (theme / "secret.txt").write_text("nope", encoding="utf-8")
    secret = tmp_path / "outside.css"
    secret.write_text("leak", encoding="utf-8")
    (theme / "link.css").symlink_to(secret)

    themed_app = server.create_app(settings, auth=FakeAuth(), start_worker=False)
    themed = client(themed_app, "a")
    html = themed.get("/").text
    assert '/theme/site-theme.css' in html
    assert '/theme/favicon-32.png' in html
    assert '/theme/apple-touch-icon.png' in html
    assert 'class="hero-banner"' in html

    anon = TestClient(themed_app)
    r_css = anon.get("/theme/site-theme.css")
    assert r_css.status_code == 200 and r_css.headers["x-content-type-options"] == "nosniff"
    assert anon.get("/favicon.ico").status_code == 200
    assert anon.get("/theme/secret.txt").status_code == 404
    assert anon.get("/theme/link.css").status_code == 404
    assert anon.get("/theme/..%2Foutside.css").status_code == 404

    real_app = server.create_app(settings, start_worker=False)
    login_html = TestClient(real_app).get("/auth/").text
    assert "/theme/login-theme.css" in login_html


def test_paginated_backfill_resumes_after_block_and_hydrates_on_detail(app, monkeypatch):
    assert _parse_duration("05:45") == 345
    assert _parse_duration("1:02:03") == 3723
    c1, c2, c3 = "BV1aa1111111", "BV1aa2222222", "BV1aa3333333"
    pages = {
        1: UploadPage([replace(info(c1, parts=1), published=300)], 1, 1, 3),
        2: UploadPage([replace(info(c2, parts=1), published=200)], 2, 1, 3),
        3: UploadPage([replace(info(c3, parts=1), published=100)], 3, 1, 3),
    }
    calls = []
    fail_p3 = True

    def fake_page(uploader, page=1, page_size=30):
        calls.append(page)
        if page == 3 and fail_p3:
            raise BiliBlockedError("412")
        return pages[page]

    monkeypatch.setattr(worker_module, "fetch_upload_page", fake_page)
    monkeypatch.setattr(worker_module, "PAGE_PAUSE", 0)
    a = client(app, "a")
    a.post("/api/follows", json={"uploader": "7"})

    # First pass hits 412 on page 3, but pages 1 & 2 are already persisted and next_page=3
    with pytest.raises(BiliBlockedError):
        app.state.worker.run_refresh(7, backfill_pages=3)
    home = a.get("/api/home").json()
    assert [v["bvid"] for v in home["following"]] == [c1, c2]
    assert home["uploaders"][0]["total"] == 3 and home["uploaders"][0]["has_more"] is True

    # Load-more endpoint queues older_only backfill, resumes directly at page 3 without re-fetching page 1
    assert a.post("/api/follows/999/more").status_code == 404
    assert a.post("/api/follows/7/more").status_code == 200
    fail_p3 = False
    calls.clear()
    app.state.worker.run_refresh(7, backfill_pages=3, older_only=True)
    assert calls == [3]
    home = a.get("/api/home").json()
    assert [v["bvid"] for v in home["following"]] == [c1, c2, c3]
    assert home["uploaders"][0]["complete"] is True and home["uploaders"][0]["has_more"] is False

    # Opening video detail hydrates full multi-part info; summary refresh later must not clobber parts
    monkeypatch.setattr(server, "fetch_video", lambda target: info(c1, parts=3))
    detail = a.get(f"/api/videos/{c1}").json()
    assert len(detail["parts"]) == 3
    app.state.store.put_video(replace(info(c1, parts=1), title="updated"), hydrated=False)
    after = app.state.store.video(c1)
    assert after["title"] == "updated" and len(after["parts"]) == 3 and after["hydrated"] is True


def test_leisure_candidate_lists_are_private_and_sync_saved(app, monkeypatch):
    monkeypatch.setattr(server, "fetch_video", lambda target: info(target.video_id))
    a, b = client(app, "a"), client(app, "b")

    created = a.post("/api/leisure/lists", json={
        "title": "午休历史解说", "subtitle": "15–45 分钟", "temporary": True,
    })
    assert created.status_code == 200
    list_id = created.json()["id"]

    assert a.post(f"/api/leisure/lists/{list_id}/items", json={"target": A, "tag": "雍正王朝", "note": "开篇赈灾"}).status_code == 200
    assert a.post(f"/api/leisure/lists/{list_id}/items", json={"target": B, "tag": "大明王朝1566", "note": "改稻为桑"}).status_code == 200
    assert b.get("/api/leisure").json() == {"lists": [], "pending_total": 0}
    assert b.put(f"/api/leisure/lists/{list_id}/items/{A}", json={"status": "picked"}).status_code == 404

    data = a.get("/api/leisure").json()
    assert data["pending_total"] == 2
    assert data["lists"][0]["counts"] == {"pending": 2, "picked": 0, "dismissed": 0, "total": 2}
    assert a.get("/api/home").json()["leisure_pending"] == 2

    # Pick A -> saved automatically; dismiss B -> not saved
    r_pick = a.put(f"/api/leisure/lists/{list_id}/items/{A}", json={"status": "picked"})
    assert r_pick.status_code == 200 and r_pick.json()["saved"] is True
    assert [v["bvid"] for v in a.get("/api/home").json()["saved"]] == [A]

    r_dismiss = a.put(f"/api/leisure/lists/{list_id}/items/{B}", json={"status": "dismissed"})
    assert r_dismiss.status_code == 200 and r_dismiss.json()["saved"] is False
    assert a.get("/api/leisure").json()["pending_total"] == 0

    # Clearing dismissed removes B only; deleting the temporary list keeps picked A in saved
    assert a.delete(f"/api/leisure/lists/{list_id}/dismissed").json() == {"removed": 1}
    assert a.get("/api/leisure").json()["lists"][0]["counts"] == {"pending": 0, "picked": 1, "dismissed": 0, "total": 1}
    assert a.delete(f"/api/leisure/lists/{list_id}").status_code == 200
    assert a.get("/api/leisure").json() == {"lists": [], "pending_total": 0}
    assert [v["bvid"] for v in a.get("/api/home").json()["saved"]] == [A]

    # Cancelling a previously picked item unsaves it, while dismissing an unpicked pre-saved video keeps it saved
    l2 = a.post("/api/leisure/lists", json={"title": "第二批"}).json()["id"]
    a.post(f"/api/leisure/lists/{l2}/items", json={"target": A})
    a.put(f"/api/leisure/lists/{l2}/items/{A}", json={"status": "dismissed"})
    assert [v["bvid"] for v in a.get("/api/home").json()["saved"]] == [A]
    a.put(f"/api/leisure/lists/{l2}/items/{A}", json={"status": "picked"})
    a.put(f"/api/leisure/lists/{l2}/items/{A}", json={"status": "dismissed"})
    assert a.get("/api/home").json()["saved"] == []


def test_leisure_batch_import_and_export_endpoints(app, monkeypatch):
    monkeypatch.setattr(server, "fetch_video", lambda target: replace(info(target.video_id), duration=1200 if target.video_id == A else 300))
    a, b = client(app, "a"), client(app, "b")
    list_id = a.post("/api/leisure/lists", json={"title": "批量测试"}).json()["id"]

    res = a.post(f"/api/leisure/lists/{list_id}/items/batch", json={
        "raw": f"{A} | 雍正王朝 | 20分钟精讲\nhttps://www.bilibili.com/video/{B} | 短视频 | 5分钟",
        "min_minutes": 15,
        "max_minutes": 45,
    })
    assert res.status_code == 200
    body = res.json()
    assert [x["bvid"] for x in body["added"]] == [A]
    assert [x["bvid"] for x in body["skipped"]] == [B]

    exp = a.get(f"/api/leisure/lists/{list_id}/export?status=pending")
    assert exp.status_code == 200
    assert exp.json()["items"][0]["bvid"] == A
    assert exp.json()["items"][0]["tag"] == "雍正王朝"
    assert b.get(f"/api/leisure/lists/{list_id}/export").status_code == 404


def test_multi_origin_dispatch_supports_local_and_public_strictly(tmp_path):
    from chatlogin.managed import ManagedUsers

    settings = server.Settings(
        home=tmp_path,
        origin="https://bili.public.example",
        extra_origins=("https://bili.local.example",),
        login_instance="chatbili",
    )
    users = ManagedUsers.for_instance("chatbili", home=tmp_path / "accounts")
    users.bootstrap_owner("rex@example.com", "CorrectHorseBatteryStaple1!", display_name="Rex")

    multi_app = server.create_app(settings, start_worker=False)
    pub = TestClient(multi_app, base_url="https://bili.public.example")
    loc = TestClient(multi_app, base_url="https://bili.local.example")

    # Both configured origins authenticate cleanly against the same ManagedUsers store
    r_pub = pub.post(
        "/auth/login",
        headers={"Origin": "https://bili.public.example"},
        json={"username": "rex@example.com", "password": "CorrectHorseBatteryStaple1!"},
    )
    assert r_pub.status_code == 200 and r_pub.json()["authenticated"] is True
    assert pub.get("/api/home").status_code == 200

    r_loc = loc.post(
        "/auth/login",
        headers={"Origin": "https://bili.local.example"},
        json={"username": "rex@example.com", "password": "CorrectHorseBatteryStaple1!"},
    )
    assert r_loc.status_code == 200 and r_loc.json()["authenticated"] is True
    assert loc.get("/api/home").status_code == 200

    # Cross-origin login between local and public (or any unknown origin) is strictly rejected (403)
    r_cross = loc.post(
        "/auth/login",
        headers={"Origin": "https://bili.public.example"},
        json={"username": "rex@example.com", "password": "CorrectHorseBatteryStaple1!"},
    )
    assert r_cross.status_code == 403

    # Unknown Host rejected with 400, while loopback /health still succeeds
    evil = TestClient(multi_app, base_url="https://evil.example")
    assert evil.get("/").status_code == 400
    assert evil.get("/health").status_code == 400
    loopback = TestClient(multi_app, base_url="http://127.0.0.1:18097")
    assert loopback.get("/health").status_code == 200
    assert loopback.get("/").status_code == 400


def test_static_player_assets_fix_ios_iframe_and_danmaku_binding(app):
    c = client(app, "a")
    js = c.get("/static/app.js").text
    css = c.get("/static/style.css").text
    # Online Bilibili iframe must override parent no-referrer so mobile Safari WebKit
    # preserves player.bilibili.com referrer across mbplayer.html redirect.
    assert "referrerpolicy: 'strict-origin-when-cross-origin'" in js
    assert "danmakuClosed:" in js
    # Cached Artplayer danmaku plugin expects option key `danmuku` bound to `danmaku`.
    assert "danmuku: danmaku," in js
    assert "episodeId: epId" in js
    assert ".player iframe{position:absolute;inset:0;" in css


def test_bangumi_video_can_be_added_viewed_and_cached(app, monkeypatch):
    ep_info = VideoInfo(
        bvid="ep32374",
        title="《罗小黑战记》第1话 喵",
        cover="https://i0.hdslb.com/ep32374.jpg",
        description="罗小黑战记",
        duration=304,
        published=1398392760,
        owner_id=5632230,
        owner_name="罗小黑战记",
        parts=[VideoPart(1, "第1话 喵", 304, ep_id=32374)],
    )
    monkeypatch.setattr(server, "fetch_video", lambda target: ep_info)
    a = client(app, "a")
    added = a.post("/api/videos", json={"target": "https://www.bilibili.com/bangumi/play/ep32374"})
    assert added.status_code == 200
    assert added.json() == {"bvid": "ep32374", "page": 1}

    detail = a.get("/api/videos/ep32374").json()
    assert detail["title"] == "《罗小黑战记》第1话 喵"
    assert detail["parts"][0]["ep_id"] == 32374
    assert a.post("/api/cache/ep32374/1").status_code == 200


def test_cache_limit_is_personal_validated_and_wakes_queue(app, monkeypatch):
    a, b = client(app, "a"), client(app, "b")
    url = "/api/cache/concurrency"
    wakes = []
    monkeypatch.setattr(app.state.worker, "wake", lambda: wakes.append(True))
    assert a.get("/api/cache").json()["concurrency"] == 2
    assert TestClient(app, headers={"x-user": "a"}).put(url, json={"concurrency": 5}).status_code == 403
    for invalid in (0, 6, True, 2.5, "5", None):
        assert a.put(url, json={"concurrency": invalid}).status_code == 422
    assert not wakes
    assert a.put(url, json={"concurrency": 5}).json() == {"concurrency": 5}
    assert wakes == [True]
    assert a.get("/api/cache").json()["concurrency"] == 5
    assert b.get("/api/cache").json()["concurrency"] == 2
