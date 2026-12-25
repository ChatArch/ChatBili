import http.server
import socketserver
import threading
import zlib
from pathlib import Path

import pytest
import yt_dlp

from chatbili import download as dl
from chatbili import native


@pytest.mark.parametrize(
    ("raw", "video_id", "page", "is_bangumi"),
    [
        ("BV17x411w7KC", "BV17x411w7KC", None, False),
        ("  bv17x411w7KC ", "BV17x411w7KC", None, False),
        ("av170001", "av170001", None, False),
        ("https://www.bilibili.com/video/BV17x411w7KC/?p=3&t=9", "BV17x411w7KC", 3, False),
        ("m.bilibili.com/video/av170001", "av170001", None, False),
        ("https://www.bilibili.com/video/BV17x411w7KC?p=0", "BV17x411w7KC", None, False),
        ("ep32374", "ep32374", None, True),
        ("EP32374", "ep32374", None, True),
        ("ss1733", "ss1733", None, True),
        ("md1733", "md1733", None, True),
        ("https://www.bilibili.com/bangumi/play/ep32374?from_spmid=666", "ep32374", None, True),
        ("https://www.bilibili.com/bangumi/play/ss1733", "ss1733", None, True),
        ("https://www.bilibili.com/bangumi/media/md1733", "md1733", None, True),
        ("m.bilibili.com/bangumi/play/ep32374", "ep32374", None, True),
    ],
)
def test_parse_target(raw, video_id, page, is_bangumi):
    parsed = dl.parse_target(raw)
    assert parsed == dl.VideoTarget(video_id, page)
    assert parsed.is_bangumi is is_bangumi


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "BV123",
        "BV17x411w7KCxx",
        "ep",
        "ss0x",
        "https://example.com/video/BV17x411w7KC",
        "https://notbilibili.com/bangumi/play/ep32374",
        "https://www.bilibili.com/",
    ],
)
def test_parse_target_rejects_other_input(raw):
    with pytest.raises(ValueError, match="Not a Bilibili video"):
        dl.parse_target(raw)


def test_short_link_is_resolved_for_video_and_bangumi(monkeypatch):
    monkeypatch.setattr(
        dl, "_resolve_short_link", lambda url: "https://www.bilibili.com/video/BV17x411w7KC?p=2"
    )
    assert dl.parse_target("b23.tv/abc") == dl.VideoTarget("BV17x411w7KC", 2)

    monkeypatch.setattr(
        dl, "_resolve_short_link", lambda url: "https://www.bilibili.com/bangumi/play/ep32374"
    )
    assert dl.parse_target("bili2233.cn/ep-short") == dl.VideoTarget("ep32374", None)


def test_cdn_ranking_filters_p2p_and_mcdn_to_fallback():
    urls = [
        "https://xy123.mcdn.bilivideo.cn:4483/upgcxcode/a.m4s",
        "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/a.m4s",
        "https://upos-sz-mirror14b.bilivideo.com/upgcxcode/a.m4s",
        "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/a.m4s",
        "https://node.szbdyd.com/upgcxcode/a.m4s",
    ]
    primary, fallback = native.rank_cdn_urls(urls)
    assert primary == [
        "https://upos-sz-mirrorcos.bilivideo.com/upgcxcode/a.m4s",
        "https://upos-sz-mirrorali.bilivideo.com/upgcxcode/a.m4s",
    ]
    assert len(fallback) == 3


def test_dash_stream_selection_respects_quality_cap_and_h264_preference():
    streams = [
        {"id": 120, "width": 3840, "height": 2160, "codecid": 12, "bandwidth": 9000},
        {"id": 80, "width": 1920, "height": 1080, "codecid": 13, "bandwidth": 6000},
        {"id": 80, "width": 1920, "height": 1080, "codecid": 7, "bandwidth": 5000},
        {"id": 64, "width": 1280, "height": 720, "codecid": 7, "bandwidth": 3000},
    ]
    best_1080 = native.select_dash_video(streams, 1080)
    assert best_1080["id"] == 80 and best_1080["codecid"] == 7
    best_720 = native.select_dash_video(streams, 720)
    assert best_720["id"] == 64

    # Portrait video capped by shorter side
    portrait = [
        {"id": 80, "width": 1080, "height": 1920, "codecid": 7, "bandwidth": 5000},
        {"id": 64, "width": 720, "height": 1280, "codecid": 7, "bandwidth": 3000},
    ]
    assert native.select_dash_video(portrait, 720)["id"] == 64


def test_resolve_bangumi_episodes_for_ep_ss_and_md(monkeypatch):
    season = {
        "season_id": 1733,
        "season_title": "罗小黑战记",
        "episodes": [
            {"id": 32374, "cid": 34441989712, "bvid": "BV1fx411K7F1", "aid": 1082731, "share_copy": "《罗小黑战记》第1话 喵", "duration": 304458},
            {"id": 32375, "cid": 34441989713, "bvid": "BV1fx411K7F2", "aid": 1082732, "share_copy": "《罗小黑战记》第2话 逃", "duration": 310000},
        ],
        "section": [
            {"episodes": [{"id": 99999, "cid": 88888, "bvid": "BV1pv1111111", "title": "PV1", "duration": 90000}]}
        ],
    }
    session = native.BiliSession()

    def fake_get_json(url, *, referer="https://www.bilibili.com/"):
        if "media_id=1733" in url:
            return {"code": 0, "result": {"media": {"season_id": 1733}}}
        return {"code": 0, "result": season}

    monkeypatch.setattr(session, "get_json", fake_get_json)

    ep1 = native.resolve_episodes(session, "ep32374")
    assert len(ep1) == 1 and ep1[0].episode_id == "ep32374" and ep1[0].cid == 34441989712 and ep1[0].is_bangumi

    # Section episode matched directly by ep_id
    pv = native.resolve_episodes(session, "ep99999")
    assert len(pv) == 1 and pv[0].episode_id == "ep99999" and pv[0].cid == 88888

    # Season downloads all main episodes unless page selects one
    all_ss = native.resolve_episodes(session, "ss1733")
    assert [e.episode_id for e in all_ss] == ["ep32374", "ep32375"]
    md_p2 = native.resolve_episodes(session, "md1733", page=2)
    assert [e.episode_id for e in md_p2] == ["ep32375"]


def test_ranged_multithreaded_download_with_cdn_failover(tmp_path, monkeypatch):
    payload = bytes((i % 251 for i in range(60000)))
    seen_ranges = []

    class RangeHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/bad":
                self.send_response(503)
                self.end_headers()
                return
            rng = self.headers.get("Range")
            if rng and rng.startswith("bytes="):
                seen_ranges.append(rng)
                s_str, e_str = rng[6:].split("-", 1)
                start = int(s_str)
                end = int(e_str) if e_str else len(payload) - 1
                chunk = payload[start : end + 1]
                self.send_response(206)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Range", f"bytes {start}-{end}/{len(payload)}")
                self.send_header("Content-Length", str(len(chunk)))
                self.end_headers()
                self.wfile.write(chunk)
            else:
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        def log_message(self, *args):
            pass

    monkeypatch.setattr(native, "CHUNK_SIZE", 16384)
    server = socketserver.TCPServer(("127.0.0.1", 0), RangeHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        session = native.BiliSession()
        dest = tmp_path / "stream.m4s"
        progress = []
        size = native.download_stream(
            session,
            [f"http://127.0.0.1:{port}/bad", f"http://127.0.0.1:{port}/good"],
            dest,
            referer="https://www.bilibili.com/",
            threads=4,
            on_bytes=progress.append,
        )
    finally:
        server.shutdown()
        server.server_close()

    assert size == len(payload)
    assert dest.read_bytes() == payload
    assert "bytes=0-0" in seen_ranges  # Range probe used instead of HEAD
    assert len(seen_ranges) >= 5  # 1 probe + 4 parallel ranged chunks
    assert sum(progress) == len(payload)


def test_native_danmaku_xml_decodes_raw_deflate(tmp_path, monkeypatch):
    xml = '<?xml version="1.0" encoding="UTF-8"?><i><d p="1,1,25,16777215,0,0,a,1">喵</d></i>'
    comp = zlib.compressobj(wbits=-zlib.MAX_WBITS)
    compressed = comp.compress(xml.encode("utf-8")) + comp.flush()

    session = native.BiliSession()
    monkeypatch.setattr(session, "get_bytes", lambda url, referer="https://www.bilibili.com/": compressed)
    out = native.download_danmaku_xml(session, 34441989712, tmp_path / "ep32374.danmaku.xml")
    assert out is not None and out.read_text(encoding="utf-8") == xml


def test_native_download_video_orchestration(tmp_path, monkeypatch):
    ep = native.ResolvedEpisode(
        episode_id="ep32374",
        title="《罗小黑战记》第1话 喵",
        cid=34441989712,
        bvid="BV1fx411K7F1",
        ep_id=32374,
        is_bangumi=True,
    )
    monkeypatch.setattr(dl, "find_ffmpeg", lambda: "/bin/ffmpeg")
    monkeypatch.setattr(dl, "resolve_episodes", lambda session, vid, page=None: [ep])

    def fake_dl_ep(session, episode, out_dir, **kwargs):
        mp4 = out_dir / "ep32374.mp4"
        mp4.write_bytes(b"mp4data")
        xml = out_dir / "ep32374.danmaku.xml"
        xml.write_text("<i/>", encoding="utf-8")
        if kwargs.get("on_progress"):
            kwargs["on_progress"](7)
        return mp4, 1080, xml

    monkeypatch.setattr(dl, "download_episode_native", fake_dl_ep)
    seen = []
    videos = dl.download_video(
        "https://www.bilibili.com/bangumi/play/ep32374",
        tmp_path / "out",
        danmaku=True,
        on_progress=seen.append,
    )
    assert len(videos) == 1
    assert videos[0].video_id == "ep32374"
    assert videos[0].height == 1080
    assert videos[0].danmaku_path == (tmp_path / "out" / "ep32374.danmaku.xml").resolve()
    assert seen == [7]


@pytest.fixture
def fake_ydl(monkeypatch):
    state = {}

    class FakeYDL:
        def __init__(self, options):
            state["options"] = options

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def extract_info(self, url, download):
            state["url"] = url
            if isinstance(state["info"], Exception):
                raise state["info"]
            return state["info"]

    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr(dl, "find_ffmpeg", lambda: "/bin/ffmpeg")
    return state


def _entry(n):
    return {
        "id": f"BV17x411w7KC_p{n}",
        "title": f"part {n}",
        "height": 720,
        "requested_downloads": [{"filepath": f"/v/{n}.mp4"}],
        "requested_subtitles": {"danmaku": {"filepath": f"/v/{n}.danmaku.xml"}},
    }


def test_yt_dlp_engine_all_parts_are_returned(fake_ydl, tmp_path):
    fake_ydl["info"] = {"entries": [_entry(1), _entry(2)]}
    videos = dl.download_video("BV17x411w7KC", tmp_path / "out", danmaku=True, quality=720, engine="yt-dlp")

    assert [v.path for v in videos] == [Path("/v/1.mp4"), Path("/v/2.mp4")]
    assert videos[0].danmaku_path == Path("/v/1.danmaku.xml")
    assert fake_ydl["options"]["format_sort"][0] == "res:720"
    assert fake_ydl["options"]["retries"] > 0
    assert fake_ydl["options"]["http_chunk_size"] > 0
    assert (tmp_path / "out").is_dir()


def test_yt_dlp_engine_page_overrides_url_and_audio_only(fake_ydl, tmp_path):
    fake_ydl["info"] = _entry(4)
    dl.download_video(
        "https://www.bilibili.com/video/BV17x411w7KC?p=2",
        tmp_path,
        page=4,
        audio_only=True,
        engine="yt-dlp",
    )
    assert fake_ydl["url"].endswith("?p=4")
    assert fake_ydl["options"]["format"].startswith("bestaudio")
    assert "writesubtitles" not in fake_ydl["options"]


def test_retry_delay_works_with_yt_dlp(fake_ydl, tmp_path, monkeypatch):
    fake_ydl["info"] = _entry(1)
    dl.download_video("BV17x411w7KC", tmp_path, engine="yt-dlp")
    sleep = fake_ydl["options"]["retry_sleep_functions"]["http"]
    delays = []
    monkeypatch.setattr("time.sleep", delays.append)
    for count in (1, 2, 10):
        yt_dlp.utils.RetryManager.report_retry(
            OSError("HTTP 567"), count, 10, info=str, warn=str, sleep_func=sleep
        )
    assert delays == [1, 2, 30]


@pytest.mark.parametrize("page", [0, -1])
def test_page_below_one_is_rejected(tmp_path, page):
    with pytest.raises(ValueError, match="page must be 1 or greater"):
        dl.download_video("BV17x411w7KC", tmp_path, page=page)


def test_yt_dlp_download_failure_is_translated(fake_ydl, tmp_path):
    fake_ydl["info"] = yt_dlp.utils.DownloadError("blocked")
    with pytest.raises(dl.BiliDownloadError, match="blocked"):
        dl.download_video("BV17x411w7KC", tmp_path, engine="yt-dlp")
