# Python 接口树

`ChatBili` 的 CLI 应保持薄入口；实质能力应放在可 import 的 Python 函数、类或 service 层里。

## 包入口

```python
from chatbili import __version__
```

## 视频下载

```python
from chatbili.download import download_video

for video in download_video("BV17x411w7KC", "videos", page=1, quality=720):
    print(video.title, video.path)
```

```text
chatbili.download
├── download_video(target, output_dir=".", *, page, quality, audio_only, danmaku, cookies_from_browser) -> list[DownloadedVideo]
├── download_danmaku(target, page, output_dir) -> Path | None
├── parse_target(raw) -> VideoTarget      # 输入不是 B 站视频时抛 ValueError
├── DownloadedVideo                       # video_id、title、path、height、danmaku_path
└── BiliDownloadError                     # 解析短链或下载失败
```

## 休闲推荐候选清单管理

```text
chatbili.web.leisure
├── parse_batch_entries(raw, *, default_tag="") -> list[BatchEntry]
├── parse_catalog_payload(raw, *, default_tag="") -> tuple[dict, list[BatchEntry]]
├── import_batch(store, user, list_id, entries, *, fetcher, min_duration, max_duration, pause) -> BatchResult
├── export_list(store, user, list_id, *, status="all") -> dict
├── format_list_text(exported) -> str
└── resolve_user_id(home, user=None, *, store=None, login_instance=None) -> str
```

## 更新清单

- 每个实质 CLI 命令都要能映射到 importable API。
- 文档里的函数签名应和代码一致。
- 对外输出默认不要泄漏 token、cookie、内部 URL 或人员信息。
