# Changelog

## Unreleased

### Added

- Added `chatbili download` and `chatbili.download.download_video()` to download Bilibili videos by BV id, av id, video URL, or b23.tv short link, with part selection, a resolution cap, audio-only mode, and danmaku export.
- Added `chatbili serve` and the `web` extra: a private website for chosen videos, followed uploaders, topic filters, online playback, server caching, danmaku sync, draft previews, and a personal space with uploads and watch history.
- Added Bilibili-style uploader tabs and grouped-by-uploader / mixed view switching on the homepage, paginated full-catalog uploader backfill with on-demand "load older videos" and detail hydration, moved own Bilibili account binding exclusively under My Space -> Settings, and added optional runtime theme asset serving from `$CHATBILI_HOME/theme/`.
- Added `yt-dlp` and `imageio-ffmpeg` as runtime dependencies.

## 0.0.2 - 2026-08-21

### Added

- Added `chatbili --tree-brief` for a command-and-description view without parameter signatures.

### Changed

- Migrated the top-level Click tree output to ChatStyle's shared runtime; `chatbili --tree` now includes parameter signatures by default.
- Updated the supported runtime ranges to `chatstyle>=0.2.0,<0.3.0` and `chatenv>=0.2.10,<0.3.0`.
