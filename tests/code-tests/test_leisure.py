import json
import sqlite3

from click.testing import CliRunner

from chatbili.cli import main
from chatbili.info import BiliInfoError, VideoInfo, VideoPart
from chatbili.web import leisure
from chatbili.web.store import Store

A = "BV1ix4y1t7L9"
B = "BV12R4y1n7vg"
C = "BV1VA411i7mT"


def make_video(bvid: str, duration: int = 1200, title: str = "解说视频", owner: str = "UP主") -> VideoInfo:
    return VideoInfo(
        bvid=bvid,
        title=f"{title}-{bvid}",
        cover=f"https://i0.hdslb.com/{bvid}.jpg",
        description="desc",
        duration=duration,
        published=1700000000,
        owner_id=42,
        owner_name=owner,
        parts=[VideoPart(1, title, duration)],
    )


def test_parse_batch_entries_supports_json_pipes_markdown_and_dedup():
    raw = f"""
    # comment
    {A} | 雍正王朝 | 开篇赈灾
    | 2 | 16:21 | 吸奇侠 | [标题](https://www.bilibili.com/video/{B}) | 邬思道人物志 |
    https://www.bilibili.com/video/{C}?p=1
    {A} | 重复项 | 不应重复
    """
    entries = leisure.parse_batch_entries(raw, default_tag="历史")
    assert [(e.target, e.tag, e.note) for e in entries] == [
        (A, "雍正王朝", "开篇赈灾"),
        (f"https://www.bilibili.com/video/{B}", "历史", "邬思道人物志"),
        (f"https://www.bilibili.com/video/{C}?p=1", "历史", ""),
    ]

    catalog = json.dumps({
        "title": "午休片单",
        "subtitle": "15-45 分钟",
        "items": [{"bvid": A, "tag": "雍正王朝", "note": "第一回"}, B],
    })
    meta, cat_entries = leisure.parse_catalog_payload(catalog, default_tag="默认")
    assert meta["title"] == "午休片单"
    assert [(e.target, e.tag, e.note) for e in cat_entries] == [
        (A, "雍正王朝", "第一回"),
        (B, "默认", ""),
    ]


def test_import_batch_filters_duration_and_tolerates_partial_errors(tmp_path):
    store = Store(tmp_path / "chatbili.sqlite3")
    store.create_pick_list("u1", "lunch", "午休片单")

    def fake_fetch(target):
        if target.video_id == A:
            return make_video(A, duration=1200)  # 20 min -> keep
        if target.video_id == B:
            return make_video(B, duration=300)   # 5 min -> too short
        raise BiliInfoError("boom")

    entries = [
        leisure.BatchEntry(A, "雍正王朝", "ok"),
        leisure.BatchEntry(B, "雍正王朝", "short"),
        leisure.BatchEntry(C, "大明王朝1566", "fail"),
        leisure.BatchEntry("not-a-video", "", ""),
    ]
    res = leisure.import_batch(
        store, "u1", "lunch", entries,
        fetcher=fake_fetch, min_duration=900, max_duration=2700, pause=0,
    )
    assert [x["bvid"] for x in res.added] == [A]
    assert [x["bvid"] for x in res.skipped] == [B]
    assert len(res.errors) == 2

    exported = leisure.export_list(store, "u1", "lunch")
    assert exported["counts"] == {"pending": 1, "picked": 0, "dismissed": 0, "total": 1}
    assert exported["items"][0]["bvid"] == A
    assert f"{A} | 雍正王朝 | ok" == leisure.format_list_text(exported)
    store.close()


def test_resolve_user_id_reads_chatlogin_db_and_auto_selects_sole_user(tmp_path):
    acc_dir = tmp_path / "accounts" / "chatlogin" / "instances" / "chatbili"
    acc_dir.mkdir(parents=True)
    con = sqlite3.connect(acc_dir / "users.sqlite3")
    con.execute(
        "CREATE TABLE chatlogin_managed_users ("
        "user_id TEXT, username TEXT, display_name TEXT, enabled INTEGER, deleted INTEGER, created_at REAL)"
    )
    con.execute("INSERT INTO chatlogin_managed_users VALUES ('uid-1', 'rex', 'Rex_Wzh', 1, 0, 1.0)")
    con.commit()
    con.close()

    assert leisure.resolve_user_id(tmp_path) == "uid-1"
    assert leisure.resolve_user_id(tmp_path, "REX") == "uid-1"
    assert leisure.resolve_user_id(tmp_path, "Rex_Wzh") == "uid-1"


def test_leisure_cli_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(leisure, "fetch_video", lambda target: make_video(target.video_id, duration=1500))
    home = tmp_path / "chatbili"
    runner = CliRunner()

    r_create = runner.invoke(main, [
        "leisure", "create", "午休推荐", "--id", "20261224-demo", "--subtitle", "测试",
        "--home", str(home), "--user", "alice",
    ])
    assert r_create.exit_code == 0, r_create.output
    assert r_create.output.strip() == "20261224-demo"

    catalog_file = tmp_path / "catalog.json"
    catalog_file.write_text(json.dumps({
        "title": "午休推荐",
        "items": [
            {"bvid": A, "tag": "雍正王朝", "note": "第1回"},
            {"bvid": B, "tag": "大明王朝1566", "note": "第2回"},
        ],
    }, ensure_ascii=False), encoding="utf-8")

    r_imp = runner.invoke(main, [
        "leisure", "import", "20261224-demo", str(catalog_file),
        "--min-minutes", "15", "--max-minutes", "45",
        "--home", str(home), "--json",
    ])
    assert r_imp.exit_code == 0, r_imp.output
    imp_data = json.loads(r_imp.output)
    assert [x["bvid"] for x in imp_data["added"]] == [A, B]

    r_lists = runner.invoke(main, ["leisure", "lists", "--home", str(home), "--json"])
    assert r_lists.exit_code == 0, r_lists.output
    lists_data = json.loads(r_lists.output)
    assert lists_data[0]["counts"]["pending"] == 2

    r_exp = runner.invoke(main, ["leisure", "export", "20261224-demo", "--format", "text", "--home", str(home)])
    assert r_exp.exit_code == 0, r_exp.output
    assert f"{A} | 雍正王朝 | 第1回" in r_exp.output
    assert f"{B} | 大明王朝1566 | 第2回" in r_exp.output

    r_del = runner.invoke(main, ["leisure", "delete", "20261224-demo", "--home", str(home)])
    assert r_del.exit_code == 0, r_del.output
