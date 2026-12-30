import io
import json
import os
import stat
from pathlib import Path

import pytest
from click.testing import CliRunner
from fastapi.testclient import TestClient

from chatbili import auth as bili_auth
from chatbili.cli import main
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


def test_qr_render_svg_and_terminal():
    url = "https://account.bilibili.com/h5/account-h5/auth/scan-web?qrcode_key=abc123456789"
    svg = bili_auth.render_qr_svg(url)
    assert svg.startswith("<svg") and 'xmlns="http://www.w3.org/2000/svg"' in svg and "</svg>" in svg
    term = bili_auth.render_terminal_qr(url)
    assert len(term.splitlines()) >= 10


def test_poll_qrcode_saves_0600_cookies_and_refuses_symlinks(tmp_path, monkeypatch):
    callback_url = (
        "https://passport.biligame.com/x/passport-login/web/crossDomain"
        "?DedeUserID=42&DedeUserID__ckMd5=md5&Expires=1890000000&SESSDATA=secret_sess&bili_jct=csrf123"
    )

    class FakeResp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

    class FakeOpener:
        def __init__(self, payload):
            self.payload = payload

        def open(self, req, timeout=15):
            return FakeResp(json.dumps(self.payload).encode("utf-8"))

    monkeypatch.setattr(
        bili_auth.urllib.request,
        "build_opener",
        lambda *a: FakeOpener({"code": 0, "data": {"code": 86101, "message": "未扫码"}}),
    )
    pending = bili_auth.poll_qrcode("validkey12345")
    assert pending.status == "pending"

    monkeypatch.setattr(
        bili_auth.urllib.request,
        "build_opener",
        lambda *a: FakeOpener({"code": 0, "data": {"code": 86090, "message": "已扫码"}}),
    )
    assert bili_auth.poll_qrcode("validkey12345").status == "scanned"

    monkeypatch.setattr(
        bili_auth.urllib.request,
        "build_opener",
        lambda *a: FakeOpener({"code": 0, "data": {"code": 0, "url": callback_url}}),
    )
    monkeypatch.setattr(
        bili_auth,
        "inspect_account",
        lambda path: bili_auth.BiliAccount(logged_in=True, mid=42, uname="Misaka", vip_status=1, vip_label="年度大会员"),
    )
    dest = tmp_path / "tokens" / "users" / "u1.cookies.txt"
    confirmed = bili_auth.poll_qrcode("validkey12345", cookie_path=dest)
    assert confirmed.status == "confirmed"
    assert confirmed.account and confirmed.account.is_vip and confirmed.account.mid == 42
    assert dest.is_file()
    if os.name == "posix":
        assert stat.S_IMODE(dest.stat().st_mode) == 0o600
    content = dest.read_text(encoding="utf-8")
    assert "SESSDATA" in content and "secret_sess" in content

    # Refuse symlink overwrite
    link = tmp_path / "link.cookies.txt"
    link.symlink_to(dest)
    with pytest.raises(bili_auth.BiliAuthError, match="symlink"):
        bili_auth.poll_qrcode("validkey12345", cookie_path=link)
    with pytest.raises(bili_auth.BiliAuthError, match="symlink"):
        bili_auth.clear_cookies(link)
    assert bili_auth.clear_cookies(dest) is True
    assert not dest.exists()


def test_web_qr_login_isolation_auto_bind_and_worker_cookie_resolution(tmp_path, monkeypatch):
    tokens_dir = tmp_path / "tokens"
    settings = server.Settings(home=tmp_path / "home", origin="http://127.0.0.1:1", tokens_dir=tokens_dir)
    app = server.create_app(settings, auth=FakeAuth(), start_worker=False)

    monkeypatch.setattr(
        server,
        "generate_qrcode",
        lambda: bili_auth.QRSession(qrcode_key="qrkey_user_a_01", url="https://account.bilibili.com/h5/test", svg="<svg/>"),
    )

    def fake_poll(key, *, cookie_path=None):
        cookie_path.parent.mkdir(parents=True, exist_ok=True)
        cookie_path.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
        return bili_auth.QRPollResult(
            "confirmed",
            0,
            "登录成功",
            bili_auth.BiliAccount(logged_in=True, mid=5632230, uname="罗小黑", vip_status=1, vip_label="大会员"),
        )

    monkeypatch.setattr(server, "poll_qrcode", fake_poll)
    monkeypatch.setattr(
        server,
        "inspect_account",
        lambda path: bili_auth.BiliAccount(
            logged_in=bool(path and path.is_file()), mid=5632230, uname="罗小黑", vip_status=1, vip_label="大会员"
        ),
    )

    a = TestClient(app, headers={"x-user": "alice"})
    b = TestClient(app, headers={"x-user": "bob"})

    assert a.get("/api/bili-auth/status").json()["logged_in"] is False
    qr = a.post("/api/bili-auth/qrcode").json()
    assert qr["qrcode_key"] == "qrkey_user_a_01" and qr["svg"] == "<svg/>"

    # Cross-user isolation: bob cannot poll alice's QR key
    assert b.get("/api/bili-auth/qrcode/qrkey_user_a_01").status_code == 404

    # Alice confirms login -> cookie persisted per-user & UID auto-bound as mine
    polled = a.get("/api/bili-auth/qrcode/qrkey_user_a_01").json()
    assert polled["status"] == "confirmed"
    assert polled["account"]["is_vip"] is True
    assert "SESSDATA" not in json.dumps(polled)

    assert a.get("/api/bili-auth/status").json()["logged_in"] is True
    assert b.get("/api/bili-auth/status").json()["logged_in"] is False

    # Worker resolves alice's cookie file, not bob's
    assert app.state.worker.cookie_resolver("alice") == bili_auth.user_cookie_path("alice", tokens_dir)
    assert app.state.worker.cookie_resolver("bob") is None

    # Alice's Bilibili UID auto-bound as mine=True in /api/me
    me_a = a.get("/api/me").json()
    assert me_a["bili_logged_in"] is True
    assert any(acc["id"] == 5632230 for acc in me_a["accounts"])

    # Logout clears alice's cookies
    assert a.delete("/api/bili-auth").status_code == 200
    assert app.state.worker.cookie_resolver("alice") is None


def test_cli_auth_status_and_logout(tmp_path, monkeypatch):
    tokens = tmp_path / "tok"
    res = CliRunner().invoke(main, ["auth", "status", "--tokens-dir", str(tokens)])
    assert res.exit_code == 0 and "Not logged in" in res.output

    cookie_file = bili_auth.default_cli_cookie_path(tokens)
    cookie_file.parent.mkdir(parents=True)
    cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
    monkeypatch.setattr(
        bili_auth,
        "inspect_account",
        lambda path: bili_auth.BiliAccount(logged_in=True, mid=99, uname="Rex", vip_status=1, vip_label="年度大会员"),
    )
    res_json = CliRunner().invoke(main, ["auth", "status", "--tokens-dir", str(tokens), "--json"])
    assert res_json.exit_code == 0
    assert json.loads(res_json.output)["is_vip"] is True

    res_out = CliRunner().invoke(main, ["auth", "logout", "--tokens-dir", str(tokens)])
    assert res_out.exit_code == 0 and "Logged out" in res_out.output
    assert not cookie_file.exists()


def test_worker_and_danmaku_resolve_bangumi_part_by_ep_id(tmp_path, monkeypatch):
    from chatbili.download import DownloadedVideo
    from chatbili.info import VideoInfo, VideoPart
    from chatbili.web import worker as worker_mod

    app = server.create_app(
        server.Settings(home=tmp_path / "home", origin="http://127.0.0.1:18097", tokens_dir=tmp_path / "tokens"),
        auth=FakeAuth(),
        start_worker=False,
    )
    app.state.store.put_video(
        VideoInfo(
            bvid="ss1733",
            title="罗小黑战记",
            cover="",
            description="",
            duration=983,
            published=1,
            owner_id=0,
            owner_name="罗小黑战记",
            parts=[
                VideoPart(page=49, title="第46集预告", duration=32, ep_id=7340798),
                VideoPart(page=50, title="第42话 龙游的风在轻轻地吹", duration=983, ep_id=6762151),
            ],
        )
    )
    app.state.store.save("alice", "ss1733")
    app.state.store.request_cache("alice", "ss1733", 50)
    assert app.state.store.part_target("ss1733", 50) == ("ep6762151", 1)

    seen_dl: list[tuple[str, int]] = []

    def fake_download(target, directory, *, page=None, danmaku=False, cookies=None, on_progress=None,
                      use_default_cookies=True, mesh_peers=()):
        assert not use_default_cookies
        seen_dl.append((target, page))
        directory.mkdir(parents=True, exist_ok=True)
        mp4 = directory / "ep6762151.mp4"
        mp4.write_bytes(b"mp4data")
        return [DownloadedVideo(video_id=target, title="ep", path=mp4, height=1080, danmaku_path=None)]

    monkeypatch.setattr(worker_mod, "download_video", fake_download)
    app.state.worker.run_download("ss1733", 50, user="alice")
    assert seen_dl == [("ep6762151", 1)]

    seen_dm: list[tuple[str, int]] = []

    def fake_dm(target, page, folder, **kwargs):
        seen_dm.append((target, page))
        dm = folder / "dm.xml"
        dm.write_text("<i ><d p='0,1,25,16777215,0,0,0,0'>hi</d></i>", encoding="utf-8")
        return dm

    monkeypatch.setattr(server, "download_danmaku", fake_dm)
    client = TestClient(app, headers={"x-user": "alice"})
    resp = client.post("/api/cache/ss1733/50/danmaku")
    assert resp.status_code == 200 and resp.json()["count"] == 1
    assert seen_dm == [("ep6762151", 1)]
