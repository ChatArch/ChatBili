# Capability Map

Use this page to check which first-class capabilities `ChatBili` currently owns, which ones are verified, and what remains out of scope for this package.

## Capability Groups

<div class="grid cards" markdown>

- **CLI Entry**

    `chatbili --help`, `chatbili --version`, `chatbili --tree`, and `chatbili --tree-brief` are the default verification entry points.

- **Python API**

    Substantive behavior should live in importable Python functions, classes, or service layers rather than only in Click callbacks.

- **Config and Environment**

    ChatEnv integration is enabled by default; stable, shared configuration belongs in `config.py`.

</div>

## Current Boundary

| Capability | Status | Notes |
| --- | --- | --- |
| CLI base entry | Implemented | The template generates a Click group, `--version`, shared CLI tree options, and base tests. |
| ChatEnv provider | Implemented | The template generates `config.py` and a `chatenv.configs` entry point. |
| Video & bangumi download | Verified | `chatbili download` / `download_video()` / `chatbili.native`: default native multi-threaded ranged engine supporting UGC (BV/av) and Bangumi (ep/ss/md), part/episode selection, resolution cap, audio-only, danmaku XML, and cookies (`--engine yt-dlp` fallback). Courses are unsupported; login and membership limits are not bypassed. |
| Website | Verified | `chatbili serve`: filtering, following, leisure candidate lists, official Bilibili QR login (per-user `0600` cookie store for VIP bangumi & high-bitrate caching), online playback, caching, danmaku, and drafts. Does not publish to Bilibili. The Cache page supports 1–5 concurrent episodes per account (default 2, site maximum 5) and direct ChatMesh HTTPS paths with local fallback for individual CDN ranges. |
| ChatBili feedback pilot | Implemented | The Web app provides a private feedback page and API for signed-in users. The trusted Todo bridge is not configured, so feedback stays in ChatBili and is not created or executed as a task. |
| ChatBili feedback pilot | Local storage implemented | Signed-in feedback is isolated per account, CSRF-protected and reports the Todo bridge state. The trusted bridge is currently unavailable, so feedback is never presented as a Todo or executed automatically. |
| VIP B-coin coupons and Live batteries | Implemented | Check balances, claim manually or on schedule and exchange coupons with a separate manual confirmation. The website checks both balances before and after exchange. |
| Leisure list management | Verified | `chatbili leisure` / `chatbili.web.leisure`: batch BV/URL/Markdown/JSON import with duration filtering, export, and temporary list cleanup. |

## Out of Scope

- No plan placeholder page is generated.
- No unimplemented capability should be written as a user operation tutorial.
- No secret, token, cookie, or Authorization header should appear in README, docs, issues, PR comments, or CI logs.

## Web release boundary

The Web application is a first-class ChatBili capability. The package contains its backend, static frontend and cache service layer. A production deployment may add a LoginHub adapter for shared login or multiple origins, but that adapter belongs to the deployment project and is not shipped in the ChatBili wheel.
