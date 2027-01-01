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
├── download_video(target, output_dir=".", *, page, quality, audio_only, danmaku, cookies_from_browser, cookies, use_default_cookies, mesh_peers, threads, engine, on_progress) -> list[DownloadedVideo]
├── download_danmaku(target, page, output_dir) -> Path | None
├── parse_target(raw) -> VideoTarget      # 支持 BV/av/ep/ss/md 与短链，无效输入抛 ValueError
├── DownloadedVideo                       # video_id、title、path、height、danmaku_path、mesh_bytes
└── BiliDownloadError                     # 解析短链或下载失败

chatbili.auth
├── generate_qrcode() -> QRSession        # 请求 B 站官方登录二维码并生成内联 SVG
├── poll_qrcode(qrcode_key, *, cookie_path) -> QRPollResult
├── inspect_account(cookie_path) -> BiliAccount
├── clear_cookies(cookie_path) -> bool
└── default_tokens_dir() / user_cookie_path(user_id, tokens_dir)

chatbili.coupons
└── check_coupon(path, *, expected_mid, claim=False, still_enabled=None) -> dict  # 仅查当前券，显式传入 claim=True 时尝试领取

chatbili.battery
├── battery_balance(path, *, expected_mid) -> int  # 查看本人电池余额
├── battery_quote(path, *, expected_mid, amount) -> dict  # 查询直播电池报价
└── exchange_battery(path, *, quote, still_valid) -> dict  # 仅在手动确认后调用，未核实到账时禁止自动重试

chatbili.info
├── fetch_video(target, *, cookies=None) -> VideoInfo
├── fetch_bangumi_episode_season(ep_id, *, cookies=None) -> tuple[VideoInfo, int]
└── is_part_trailer(part) -> bool         # 识别番剧预告/PV 片段用于整季一键缓存自动跳过

chatbili.native
├── BiliSession                           # Cookie、buvid3/b_nut、WBI 签名与 Range CDN 探测
├── resolve_episodes(session, video_id, page=None) -> list[ResolvedEpisode]
├── download_stream(session, urls, dest, *, referer, threads, on_bytes) -> int
├── download_episode_native(session, ep, output_dir, *, quality, audio_only, danmaku, threads, ffmpeg, on_progress)
└── download_danmaku_xml(session, cid, output_path) -> Path | None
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

## Web 应用接口

```text
chatbili.web.server
├── create_app(settings=None, *, auth=None, start_worker=True) -> FastAPI
├── GET /health -> {ok, version}
├── GET /api/me -> 当前登录用户的私有主页、投稿、缓存和使用量
├── GET /api/cache -> 当前用户的缓存列表、配额和 concurrency
├── PUT /api/cache/concurrency -> 设置当前用户的 1–5 集并发上限
├── POST /api/cache/{bvid}/{page} -> 加入缓存队列
├── DELETE /api/cache/{bvid}/{page} -> 移除当前用户的缓存引用
├── GET /api/feedback -> 当前用户的私有反馈列表
├── POST /api/feedback -> 保存当前用户反馈并返回 Todo bridge 状态
├── POST /api/bili-auth/qrcode -> 生成当前用户专属的 B 站二维码
└── GET /api/bili-auth/status -> 返回不含 Cookie 的 B 站账户摘要
```

Web 路由由 ChatLogin 提供登录和 CSRF 保护。每个用户的缓存引用、观看记录、主题、草稿和 B 站会话彼此隔离。部署环境可以在应用外包一层 LoginHub 或其他 ASGI 适配器，适配器属于部署代码，不随 ChatBili wheel 发布。
