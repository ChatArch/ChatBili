from pathlib import Path

from click.testing import CliRunner

from chatbili import download as dl
from chatbili.cli import main


def test_download_passes_options_and_prints_paths(monkeypatch):
    calls = []

    def fake(target, output_dir, **options):
        calls.append((target, output_dir, options))
        return [dl.DownloadedVideo("BV17x411w7KC", "t", Path("/v/a.mp4"), 720, Path("/v/a.xml"))]

    monkeypatch.setattr(dl, "download_video", fake)
    result = CliRunner().invoke(
        main, ["download", "BV17x411w7KC", "-o", "out", "-p", "2", "-q", "720", "--danmaku"]
    )
    assert result.exit_code == 0, result.output
    assert result.output == f"{Path('/v/a.mp4')}\n{Path('/v/a.xml')}\n"
    target, output_dir, options = calls[0]
    assert (target, output_dir) == ("BV17x411w7KC", "out")
    assert options == {
        "page": 2,
        "quality": 720,
        "audio_only": False,
        "danmaku": True,
        "cookies_from_browser": None,
        "cookies": None,
        "threads": 6,
        "engine": "native",
    }


def test_download_accepts_bangumi_and_native_options(monkeypatch):
    calls = []

    def fake(target, output_dir, **options):
        calls.append((target, output_dir, options))
        return [dl.DownloadedVideo("ep32374", "《罗小黑战记》第1话 喵", Path("/v/ep32374.mp4"), 1080)]

    monkeypatch.setattr(dl, "download_video", fake)
    result = CliRunner().invoke(
        main,
        [
            "download",
            "https://www.bilibili.com/bangumi/play/ep32374",
            "-o",
            "anime",
            "--threads",
            "8",
            "--engine",
            "native",
        ],
    )
    assert result.exit_code == 0, result.output
    assert result.output == f"{Path('/v/ep32374.mp4')}\n"
    assert calls[0][0] == "https://www.bilibili.com/bangumi/play/ep32374"
    assert calls[0][2]["threads"] == 8
    assert calls[0][2]["engine"] == "native"


def test_download_without_target_fails_when_not_interactive():
    result = CliRunner().invoke(main, ["download", "-I"])
    assert result.exit_code != 0
    assert "Traceback" not in result.output


def test_download_reports_invalid_target():
    result = CliRunner().invoke(main, ["download", "nonsense", "-I"])
    assert result.exit_code == 1
    assert "Not a Bilibili video" in result.output
