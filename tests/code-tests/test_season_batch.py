import pytest
from fastapi.testclient import TestClient

from chatbili.info import VideoInfo, VideoPart, is_part_trailer
from chatbili.web import server


class FakeAuth:
    from fastapi import APIRouter

    def __init__(self):
        self.router = self.APIRouter()

    async def current_user(self, request):
        from types import SimpleNamespace

        return SimpleNamespace(user_id=request.headers["x-user"], display_name=request.headers["x-user"])

    async def csrf_user(self, request):
        return await self.current_user(request)


def _make_app(tmp_path):
    return server.create_app(
        server.Settings(home=tmp_path / "home", origin="http://127.0.0.1:18097", tokens_dir=tmp_path / "tokens"),
        auth=FakeAuth(),
        start_worker=False,
    )


def test_is_part_trailer_detects_badge_flag_and_legacy_title():
    assert is_part_trailer(VideoPart(1, "第42话 正片", 983, ep_id=1, badge="会员", is_trailer=False)) is False
    assert is_part_trailer(VideoPart(2, "第42集预告", 38, ep_id=2, badge="预告", is_trailer=True)) is True
    assert is_part_trailer({"page": 45, "title": "第42集预告 龙游的风", "duration": 38, "ep_id": 7340794}) is True
    assert is_part_trailer({"page": 1, "title": "第1话 预告中的秘密", "duration": 304, "ep_id": 32374}) is False
    assert is_part_trailer({"page": 2, "title": "正式 PV", "duration": 60, "badge": "PV"}) is True


def test_batch_cache_skips_trailers_retries_failed_and_cancels_pending(tmp_path):
    app = _make_app(tmp_path)
    app.state.store.put_video(
        VideoInfo(
            bvid="ss1733",
            title="罗小黑战记",
            cover="",
            description="",
            duration=304,
            published=1,
            owner_id=0,
            owner_name="罗小黑战记",
            parts=[
                VideoPart(1, "第1话 喵", 304, ep_id=32374, badge="", is_trailer=False),
                VideoPart(2, "第2话 逃", 320, ep_id=32375, badge="会员", is_trailer=False),
                VideoPart(3, "第3集预告", 35, ep_id=7340794, badge="预告", is_trailer=True),
                VideoPart(4, "第3话 嘿", 410, ep_id=32376, badge="会员", is_trailer=False),
            ],
        )
    )
    app.state.store.save("alice", "ss1733")
    # Mark p1 ready and p2 failed beforehand
    app.state.store.request_cache("alice", "ss1733", 1)
    app.state.store.finish_cache("ss1733", 1, status="ready", path="/tmp/p1.mp4", size=100, height=1080)
    app.state.store.request_cache("alice", "ss1733", 2)
    app.state.store.finish_cache("ss1733", 2, status="failed", error="need vip")

    client = TestClient(app, headers={"x-user": "alice"})

    # Video detail enriches is_trailer on parts
    detail = client.get("/api/videos/ss1733").json()
    assert [p["is_trailer"] for p in detail["parts"]] == [False, False, True, False]

    # Retry failed only -> queues p2 only
    retry = client.post("/api/cache/ss1733/batch", json={"skip_trailers": True, "failed_only": True})
    assert retry.status_code == 200
    assert retry.json()["queued"] == 1
    assert retry.json()["skipped_trailers"] == 1
    statuses = {c["page"]: c["status"] for c in client.get("/api/videos/ss1733").json()["caches"]}
    assert statuses == {1: "ready", 2: "queued"}

    # Full season batch -> skips p1 (ready), skips p2 (already active), skips p3 (trailer), queues p4
    full = client.post("/api/cache/ss1733/batch", json={"skip_trailers": True, "failed_only": False})
    assert full.status_code == 200
    body = full.json()
    assert body["queued"] == 1
    assert body["already_ready"] == 1
    assert body["already_active"] == 1
    assert body["skipped_trailers"] == 1
    assert body["total_eligible"] == 3
    statuses = {c["page"]: c["status"] for c in client.get("/api/videos/ss1733").json()["caches"]}
    assert statuses == {1: "ready", 2: "queued", 4: "queued"}

    # Cancel pending keeps p1 (ready) and drops p2 & p4
    cancel = client.delete("/api/cache/ss1733/batch?pending_only=true")
    assert cancel.status_code == 200
    assert cancel.json()["removed"] == 2
    statuses = {c["page"]: c["status"] for c in client.get("/api/videos/ss1733").json()["caches"]}
    assert statuses == {1: "ready"}


def test_open_bangumi_season_from_single_episode_and_preserves_existing_season(tmp_path, monkeypatch):
    app = _make_app(tmp_path)
    season_from_api = VideoInfo(
        bvid="ss1733",
        title="罗小黑战记",
        cover="",
        description="",
        duration=304,
        published=1,
        owner_id=0,
        owner_name="罗小黑战记",
        parts=[
            VideoPart(1, "第1话 喵", 304, ep_id=32374),
            VideoPart(2, "第30话 游戏中的众生", 526, ep_id=400672),
        ],
    )
    monkeypatch.setattr(server, "fetch_bangumi_episode_season", lambda ep_id, **kw: (season_from_api, 2))

    client = TestClient(app, headers={"x-user": "alice"})
    # Non-ep id rejected
    assert client.post("/api/videos/ss1733/season").status_code == 400

    # First time: inserts ss1733, saves for user, returns matched page 2
    res = client.post("/api/videos/ep400672/season")
    assert res.status_code == 200
    assert res.json() == {"bvid": "ss1733", "page": 2, "title": "罗小黑战记", "part_count": 2}
    assert app.state.store.is_saved("alice", "ss1733")

    # Existing hydrated season with different page numbers (e.g. legacy 54-part row) is preserved untouched
    app.state.store.put_video(
        VideoInfo(
            bvid="ss1733",
            title="罗小黑战记",
            cover="",
            description="",
            duration=304,
            published=1,
            owner_id=0,
            owner_name="罗小黑战记",
            parts=[
                VideoPart(1, "第1话 喵", 304, ep_id=32374),
                VideoPart(33, "第30话 游戏中的众生", 526, ep_id=400672),
                VideoPart(50, "第42话", 983, ep_id=6762151),
            ],
        )
    )
    res2 = client.post("/api/videos/ep400672/season")
    assert res2.status_code == 200
    assert res2.json()["bvid"] == "ss1733"
    assert res2.json()["page"] == 33
    assert res2.json()["part_count"] == 3
    assert len(app.state.store.video("ss1733")["parts"]) == 3
