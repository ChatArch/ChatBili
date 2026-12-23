# Changelog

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
