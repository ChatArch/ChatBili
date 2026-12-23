from pathlib import Path

import pytest
import yt_dlp

from chatbili import download as dl


@pytest.mark.parametrize(
    ("raw", "video_id", "page"),
    [
        ("BV17x411w7KC", "BV17x411w7KC", None),
        ("  bv17x411w7KC ", "BV17x411w7KC", None),
        ("av170001", "av170001", None),
        ("https://www.bilibili.com/video/BV17x411w7KC/?p=3&t=9", "BV17x411w7KC", 3),
        ("m.bilibili.com/video/av170001", "av170001", None),
        ("https://www.bilibili.com/video/BV17x411w7KC?p=0", "BV17x411w7KC", None),
    ],
)
def test_parse_target(raw, video_id, page):
    assert dl.parse_target(raw) == dl.VideoTarget(video_id, page)


@pytest.mark.parametrize(
    "raw",
    ["", "BV123", "BV17x411w7KCxx", "https://example.com/video/BV17x411w7KC",
     "https://notbilibili.com/video/BV17x411w7KC", "https://www.bilibili.com/"],
)
def test_parse_target_rejects_other_input(raw):
    with pytest.raises(ValueError, match="Not a Bilibili video"):
        dl.parse_target(raw)


def test_short_link_is_resolved(monkeypatch):
    monkeypatch.setattr(
        dl, "_resolve_short_link", lambda url: "https://www.bilibili.com/video/BV17x411w7KC?p=2"
    )
    assert dl.parse_target("b23.tv/abc") == dl.VideoTarget("BV17x411w7KC", 2)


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


def test_all_parts_are_returned(fake_ydl, tmp_path):
    fake_ydl["info"] = {"entries": [_entry(1), _entry(2)]}
    videos = dl.download_video("BV17x411w7KC", tmp_path / "out", danmaku=True, quality=720)

    assert [v.path for v in videos] == [Path("/v/1.mp4"), Path("/v/2.mp4")]
    assert videos[0].danmaku_path == Path("/v/1.danmaku.xml")
    assert fake_ydl["options"]["format_sort"][0] == "res:720"
    assert fake_ydl["options"]["retries"] > 0
    assert fake_ydl["options"]["http_chunk_size"] > 0
    assert (tmp_path / "out").is_dir()


def test_page_overrides_url_and_audio_only(fake_ydl, tmp_path):
    fake_ydl["info"] = _entry(4)
    dl.download_video(
        "https://www.bilibili.com/video/BV17x411w7KC?p=2", tmp_path, page=4, audio_only=True
    )
    assert fake_ydl["url"].endswith("?p=4")
    assert fake_ydl["options"]["format"].startswith("bestaudio")
    assert "writesubtitles" not in fake_ydl["options"]


def test_retry_delay_works_with_yt_dlp(fake_ydl, tmp_path, monkeypatch):
    fake_ydl["info"] = _entry(1)
    dl.download_video("BV17x411w7KC", tmp_path)
    sleep = fake_ydl["options"]["retry_sleep_functions"]["http"]
    delays = []
    monkeypatch.setattr("time.sleep", delays.append)
    for count in (1, 2, 10):
        yt_dlp.utils.RetryManager.report_retry(
            OSError("HTTP 567"), count, 10, info=str, warn=str, sleep_func=sleep
        )
    assert delays == [1, 2, 30]


@pytest.mark.parametrize("page", [0, -1])
def test_page_below_one_is_rejected(fake_ydl, tmp_path, page):
    with pytest.raises(ValueError, match="page must be 1 or greater"):
        dl.download_video("BV17x411w7KC", tmp_path, page=page)
    assert "url" not in fake_ydl


def test_download_failure_is_translated(fake_ydl, tmp_path):
    fake_ydl["info"] = yt_dlp.utils.DownloadError("blocked")
    with pytest.raises(dl.BiliDownloadError, match="blocked"):
        dl.download_video("BV17x411w7KC", tmp_path)
