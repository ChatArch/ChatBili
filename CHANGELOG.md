# Changelog

## 0.1.0 - Unreleased

### Added

- Promoted the authenticated Web application to a first-class release surface with maintained Web API, deployment-boundary and isolated-data documentation.
- Documented the per-account cache concurrency selector, bounded five-task site ceiling, optional ChatMesh HTTPS paths, Bilibili account benefits and the privacy boundary between the package and a deployment's LoginHub adapter.
- Added an isolated Web release smoke suite for authentication, personal cache settings, CSRF protection, static assets, feedback submission and per-user state separation.
- Added the first ChatBili feedback pilot page with idempotent local storage and an explicit `Todo bridge unavailable` status.
- Added a per-user Web feedback page and API. Feedback is stored privately in ChatBili while the trusted Todo bridge is unavailable, and it is never treated as an automatic execution instruction.

### Release boundary

- This release candidate does not deploy production, migrate existing databases, include private LoginHub runner code or transfer user data and credentials.

## 0.0.16 - 2026-12-31

### Added

- Added a persistent per-account limit of one to five simultaneous episodes on the Cache page. Raising it wakes queued work. Lowering it preserves active downloads. The default remains two, with a maximum of five site-wide.

## 0.0.15 - 2026-12-31

### Fixed

- When a media CDN redirects an extra connection, try approved mirrors from the same authorized stream before falling back to a local request. Arbitrary redirect locations are never passed to ChatMesh.

## 0.0.14 - 2026-12-31

### Added

- Parallel web caching with two episodes by default, bounded DNS retries, shared queue protection and separate running and waiting counts.
- Optional ChatMesh HTTPS paths for authorized CDN ranges with local fallback, end-to-end TLS at the downloader and per-episode byte counts.

### Fixed

- Website cache jobs no longer fall back to a CLI login when no website session is configured. Cache failures redact signed URLs.

## 0.0.13 - 2026-12-30

### Added

- Added Live battery balance and manually confirmed B-coin coupon exchanges to My space → Settings. Quotes expire after two minutes and can be submitted once. The website rechecks the account, price and both wallets before placing an order, verifies settlement and never retries an order automatically.

## 0.0.12 - 2026-12-30

### Added

- Added annual VIP B-coin coupon status, manual claims and opt-in scheduled claims to the website. Each schedule is bound to the web user and the verified Bilibili UID. The worker reads the next period from Bilibili and never spends coupons.
- Added a read-only Live battery quote for wallets funded entirely by coupons.

## 0.0.11 - 2026-12-27

### Added

- Added one-click season / multi-part batch caching (`POST /api/cache/{bvid}/batch`, `DELETE /api/cache/{bvid}/batch`) with automatic trailer skipping (`is_part_trailer` / `VideoPart.is_trailer`), live progress counter, per-episode cache status indicators, queue cancellation, and one-click retry for failed episodes in the watch page sidebar.
- Added on-demand **"查看整季"** (`POST /api/videos/{bvid}/season` + `fetch_bangumi_episode_season`) on single-episode bangumi (`ep...`) watch pages so pasted `ep...` links stay single-episode by default and can expand to the full season positioned at that episode in one click (without overwriting an already-cached season's page mapping).

## 0.0.10 - 2026-12-27

### Fixed

- Resolved stored bangumi season parts (`ss...` / `md...`) to their exact `ep<id>` target during web server caching (`Worker.run_download`) and danmaku sync (`/api/cache/{bvid}/{page}/danmaku`), preventing index drift or out-of-range errors when Bilibili returns different episode counts between anonymous and VIP sessions (e.g., trailers omitted for VIP users).

## 0.0.9 - 2026-12-26

### Added

- Added official Bilibili QR code login (`chatbili.auth` + `chatbili auth {login,status,logout}` + Web UI in `#/me/settings` and `/api/bili-auth/*`) with isolated per-user `0600` Netscape cookie storage under `$CHATARCH_HOME/tokens/ChatBili/`.
- Wired per-user Bilibili cookies into the web cache `Worker` and default CLI downloads (`CHATBILI_COOKIES_FILE` / `$CHATARCH_HOME/tokens/ChatBili/bilibili-cookies.txt`) so signed-in VIP accounts can cache and download full VIP bangumi episodes and higher bitrates, and auto-bind the signed-in Bilibili UID on confirmation.
- Prevented VIP preview-only bangumi responses from being silently cached as full episodes when not signed in.

## 0.0.8 - 2026-12-26

### Added

- Built a clean-room MIT-licensed native Bilibili download engine (`chatbili.native`, inspired by Bili23-Downloader's architecture) with WBI-signed UGC playurl, PGC bangumi playurl, P2P/MCDN CDN filtering, 1-byte `Range` GET probing, multi-threaded ranged HTTP chunk downloads (`--threads`, default 6) with CDN failover, lossless atomic FFmpeg remuxing, and direct danmaku XML download (`comment.bilibili.com/{cid}.xml`).
- Added full Bangumi / PGC support (`ep`, `ss`, `md` bare ids, `/bangumi/play/...`, `/bangumi/media/...`, and `b23.tv` / `bili2233.cn` short links) across `chatbili download` (`--cookies`, `--threads`, `--engine native|yt-dlp`), `chatbili.info.fetch_video()`, and the ChatBili website (adding, `episodeId` online playback, and server-side caching).
- Added anonymous 1080P stream upgrade for free full bangumi episodes and UGC videos via WBI `try_look=1` + session bootstrap with duration verification.

## 0.0.7 - 2026-12-24

### Fixed

- Added `referrerpolicy="strict-origin-when-cross-origin"` and `danmakuClosed` to the online Bilibili player `<iframe>` (plus absolute inset sizing on `.player iframe`), fixing mobile Safari / iOS WebKit rendering a blank black player when `<meta name="referrer" content="no-referrer">` stripped `document.referrer` across Bilibili's `player.html` -> `mbplayer.html` redirect and making the danmaku toggle apply on mobile embeds too.
- Fixed a `ReferenceError` (`danmuku is not defined`) regression in `localPlayer()` when opening cached videos with danmaku.

## 0.0.6 - 2026-12-24

### Fixed

- Scaled cached player danmaku font size dynamically by player height (e.g. ~13px on mobile portrait instead of fixed 25px), constrained danmaku to the upper half of the viewport with lower opacity, synced danmaku speed with playback rate, and added a persistent danmaku on/off toggle (in both online Bilibili embed and cached Artplayer, including an in-player fullscreen toolbar toggle) plus `小 / 中 / 大` size presets.

## 0.0.5 - 2026-12-24

### Changed

- Simplified copy and visual density across the homepage and Leisure column (`未看完`, `待选 / 想看 / 全部 / 已取消`, compact single-line notes, and concise controls).

## 0.0.4 - 2026-12-24

### Added

- Added multi-origin support (`CHATBILI_EXTRA_ORIGINS` or comma-separated `CHATBILI_PUBLIC_ORIGIN`) via strict per-Host ASGI dispatch to per-origin `ChatLogin` `ManagedAuth` routers sharing one `ManagedUsers`, `Store`, and `Worker`, allowing both `.local` and `.public` HTTPS entries to authenticate cleanly without weakening same-origin or `__Host-` cookie boundaries.

## 0.0.3 - 2026-12-24

### Added

- Added `chatbili download` and `chatbili.download.download_video()` to download Bilibili videos by BV id, av id, video URL, or b23.tv short link, with part selection, a resolution cap, audio-only mode, and danmaku export.
- Added `chatbili serve` and the `web` extra: a private website for chosen videos, followed uploaders, topic filters, online playback, server caching, danmaku sync, draft previews, and a personal space with uploads and watch history.
- Added Bilibili-style uploader tabs and grouped-by-uploader / mixed view switching on the homepage, paginated full-catalog uploader backfill with on-demand "load older videos" and detail hydration, moved own Bilibili account binding exclusively under My Space -> Settings, and added optional runtime theme asset serving from `$CHATBILI_HOME/theme/`.
- Added the Leisure column (`#/leisure`) and `chatbili leisure` CLI (`lists`, `create`, `import`, `export`, `delete`) for temporary personal recommendation candidate lists, with copyable BV badges, batch import (BV ids, URLs, Markdown tables, or catalog JSON) + duration filtering, one-click pick (auto-saved) / dismiss screening, and JSON/text export.
- Added `yt-dlp` and `imageio-ffmpeg` as runtime dependencies.

## 0.0.2 - 2026-08-21

### Added

- Added `chatbili --tree-brief` for a command-and-description view without parameter signatures.

### Changed

- Migrated the top-level Click tree output to ChatStyle's shared runtime; `chatbili --tree` now includes parameter signatures by default.
- Updated the supported runtime ranges to `chatstyle>=0.2.0,<0.3.0` and `chatenv>=0.2.10,<0.3.0`.
