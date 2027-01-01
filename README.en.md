<div align="center">
    <a href="https://pypi.python.org/pypi/ChatBili">
        <img src="https://img.shields.io/pypi/v/ChatBili.svg" alt="PyPI version" />
    </a>
    <a href="https://github.com/ChatArch/ChatBili/actions/workflows/ci.yml">
        <img src="https://github.com/ChatArch/ChatBili/actions/workflows/ci.yml/badge.svg" alt="Tests" />
    </a>
    <a href="https://arch.gh.wzhecnu.cn/ChatBili/">
        <img src="https://img.shields.io/badge/docs-mkdocs-blue.svg" alt="Documentation" />
    </a>
</div>

<div align="center">

[English](README.en.md) | [简体中文](README.md)
</div>

# ChatBili

Bilibili integration package for ChatArch workflows


Documentation entry: <https://arch.gh.wzhecnu.cn/ChatBili/en/>

Choose documentation by scenario:

| Scenario | Document |
| --- | --- |
| Install the package, run the CLI, and confirm it works | `docs/cli-tree.en.md` |
| Run and maintain the Web application | `docs/web.en.md` |
| Check first-class capabilities and current boundaries | `docs/capability-map.en.md` |
| Call package behavior directly from Python | `docs/interface-tree.md` |

## Quick Start

```bash
pip install -e ".[dev]"
chatbili --help
chatbili --version
chatbili --tree
chatbili --tree-brief
python -m pytest -q
python -m build
```

## Download Videos & Bangumi

```bash
chatbili download BV17x411w7KC                                # All parts, into the current directory
chatbili download BV17x411w7KC -p 2 -q 720                    # Part 2 only, 720p at most
chatbili download https://www.bilibili.com/bangumi/play/ep32374 --danmaku  # Single bangumi episode + danmaku
chatbili download ss1733 -p 1 -q 1080                         # Episode 1 of a bangumi season (ss/md)
chatbili download BV17x411w7KC --audio-only                   # Audio only
chatbili download BV17x411w7KC --threads 8 --engine native    # Native multi-threaded engine (default; --engine yt-dlp fallback)
```

BV/av ids, bangumi `ep`/`ss`/`md` ids, video/bangumi URLs (`?p=N` selects that part), and `b23.tv` / `bili2233.cn` short links all work; `-o` sets the output directory. By default ChatBili uses its built-in native multi-threaded ranged HTTP engine (filtering P2P/MCDN hosts, 1-byte Range probing, and lossless FFmpeg muxing). File paths go to stdout and progress goes to stderr.

For higher resolutions or VIP bangumi episodes, run `chatbili auth login` (or scan the QR code under **My space -> Settings** in the website; cookies are stored per-user with `0600` permissions under `~/.chatarch/tokens/ChatBili/`), or pass `--cookies-from-browser chrome` / `--cookies cookies.txt`. ChatBili never logs or exposes cookies in APIs. Download only content you are entitled to use.

## Web application

A Bilibili page for content you choose yourself, without a recommendation feed. Every page needs a ChatLogin account, and users cannot see each other's data.

```bash
pip install "ChatBili[web]"
chatlogin users bootstrap <username> --instance ChatBili --home ~/.chatarch/chatbili/accounts
chatbili serve
```

- **Home**: continue watching, followed uploaders (with horizontal uploader tabs and grouped / mixed view switching), chosen videos, and your own uploads, filtered by topic, text, or unfinished videos.
- **Leisure column**: manage temporary personal recommendation candidate lists with batch import (BV ids, URLs, Markdown tables, or catalog JSON), copyable BV badges, one-click pick (syncs to chosen videos) / dismiss screening, and JSON/text export.
- **News**: new uploads from followed uploaders, with an unread count; they can also be recorded in ChatEvent.
- **VIP B-coin coupons** in My space → Settings show the coupon balance, current expiry and next claim date. Claim once or opt in to background claims. The server checks the benefit period reported by Bilibili even when the browser is closed. Signing out of Bilibili or switching accounts clears the schedule.
- **Live batteries** in My space → Settings show your current balance. Enter a whole coupon amount (default 1), request a quote, verify your account and totals, review the [exchange rules](https://live.bilibili.com/p/html/live-app-help/index.html#/bp-protocol) and confirm manually. The quote expires in two minutes. Both wallets must show sufficient coupons and no other B-coin funds. Bilibili settles from a combined wallet, so avoid concurrent changes on another device. Check your account history before repeating any unverified transaction. Automatic claims never spend funds.
- **My space**: official **Bilibili QR code login** (per-user `0600` cookie store to unlock VIP bangumi & high-bitrate caching and auto-bind your UID), your Bilibili uploads and drafts, chosen videos, watch history, and dismissed videos you can restore.
- **Feedback**: signed-in users can record ideas about improving ChatBili from the Feedback page. Feedback is private per user. The trusted Todo bridge is not connected yet, so submission does not create or execute a task.
- **Feedback**: signed-in users can record improvement ideas with per-account isolation. The trusted Todo bridge is not connected yet, so the page reports that the item did not enter Todo and never executes feedback automatically.
- **Topics**: keywords that describe your interests; keywords can also hide videos.
- **Playback**: Bilibili's official player online; videos cached on the server support resuming, downloading, danmaku sync, one-click season/multi-part batch caching (auto-skipping trailers, live progress, cancel queue, and retry failed), and on-demand "View full season" on single-episode bangumi pages.
- **Drafts**: previews visible to their author only. Publishing still happens on Bilibili's upload page.

Uploader lists refresh every 3 hours. When Bilibili limits access, refreshing pauses and is retried after 20 minutes.

### Parallel caching

Choose 1–5 concurrent episodes on the Cache page (default 2). Each account keeps its own preference. Raising the limit wakes queued tasks immediately. Lowering it lets active transfers finish. All users share a site-wide ceiling of five downloads. Its cache view shows sampled rates for active tasks and the amount of media delivered by ChatMesh on completed entries.

Optionally use [ChatMesh 0.3.0 or later](https://arch.gh.wzhecnu.cn/ChatMesh/en/config/#https-connect) for additional HTTPS paths. Both nodes must be direct members. On the exit set `CHATMESH_HTTPS_PEERS` to the requesting member's full ID and `CHATMESH_HTTPS_HOSTS=bilivideo.com,bilivideo.cn`. On the website set `CHATBILI_MESH_PEERS` to the exit name or ID. The website handles authorization, TLS, URLs, scheduling, verification and storage. The exit sees a hostname and encrypted traffic only. Existing playback permissions apply. On redirects, an exit can try other approved mirrors of the same stream. Failed ranges fall back to the website host.

### Leisure Candidate Lists CLI

```bash
chatbili leisure lists                                        # List candidate lists for the user
chatbili leisure create "Lunch History" --id 20261224-lunch   # Create a temporary candidate list
chatbili leisure import 20261224-lunch catalog.json --min-minutes 15 --max-minutes 45 --json
chatbili leisure export 20261224-lunch --status picked --format text
chatbili leisure delete 20261224-lunch                        # Delete temporary list (keeps saved videos)
```

| Variable | Purpose | Default |
| --- | --- | --- |
| `CHATBILI_CACHE_WORKERS` | Default concurrent episodes for users without a preference, 1–5 | `2` |
| `CHATBILI_MESH_PEERS` | Comma-separated names or IDs of up to two additional direct exits with up to three connections per exit | Empty |
| `CHATBILI_HOME` | Database, cache, drafts, and accounts | `~/.chatarch/chatbili` |
| `CHATBILI_PUBLIC_ORIGIN` | Address used in the browser; needed for login checks (supports comma-separated origins) | `http://127.0.0.1:18097` |
| `CHATBILI_EXTRA_ORIGINS` | Additional allowed origins (comma-separated, dispatched strictly by Host with per-origin ChatLogin checks) | empty |
| `CHATBILI_LOGIN_INSTANCE` | ChatLogin instance name | `ChatBili` |
| `CHATBILI_USER_QUOTA_GB` | Cache and draft space per user | `50` |
| `CHATBILI_CHATEVENT_COMMAND` | Path of the `chatevent` command; when set, new uploads are recorded in the local ChatEvent | not recorded |

## CLI Contract

This template depends on `chatstyle>=0.2.0,<0.3.0` and `chatenv>=0.2.10,<0.3.0`. New commands should prefer:

- `CommandSchema` / `CommandField` for inputs.
- `add_interactive_option()` for the shared `-i/-I` switch.
- `resolve_command_inputs()` for missing args, defaults, TTY behavior, and validation.
- Use `add_tree_option()` on the top-level Click CLI: `--tree` includes parameter signatures by default, while `--tree-brief` keeps command nodes and descriptions but omits signatures.
- Generate `config.py` and a `chatenv.configs` entry point by default so the package is ChatEnv-discoverable; use `--without-chatenv-provider` only when ChatEnv integration is intentionally not needed.

## Layout

- `src/`: package source code
- `tests/code-tests/`: code tests and migrated historical tests
- `tests/cli-tests/`: real CLI tests, doc-first
- `tests/mock-cli-tests/`: mock/fake CLI tests, doc-first
- `docs/`: long-lived project docs built by mkdocs

## Development Notes

See `DEVELOP.md` and `AGENTS.md` before expanding the scaffold.
