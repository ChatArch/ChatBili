# CLI Capability Map

This page is the compact capability map for the `ChatBili` CLI. Use it to review which commands are first-class entries and which are still boundary or planned slots. After scaffolding, update it with the real command tree; do not present unimplemented commands as available operations.

Importable Python functions are mapped in [Interface Tree](interface-tree.md). Current package boundaries are tracked in [Capability Map](capability-map.md).

## Top-Level Commands

```text
chatbili
├── --help                     # Show CLI help and registered commands
├── --version                  # Print the current package version
├── --tree                     # Print the registered CLI tree with parameter signatures
├── --tree-brief               # Keep command nodes and descriptions, but omit signatures
├── auth                       # Manage Bilibili QR code login cookies
│   ├── login                  # Sign in via official Bilibili QR code (0600 cookie store)
│   ├── logout                 # Delete stored Bilibili login cookies
│   └── status                 # Check current Bilibili login and VIP status
├── download [TARGET]          # Download a video or bangumi by BV/av/ep/ss/md id or link
├── leisure                    # Manage personal leisure recommendation candidate lists
│   ├── create <TITLE>         # Create or update a leisure candidate list
│   ├── delete <LIST-ID>       # Delete a leisure candidate list (keeps saved videos)
│   ├── export <LIST-ID>       # Export BV ids and screening statuses
│   ├── import <LIST-ID>       # Batch-import BV ids, URLs, Markdown tables, or catalog JSON
│   └── lists                  # List leisure recommendation candidate lists
└── serve                      # Run the website (needs the web extra)
```

## Base Entries

```text
chatbili --help           # Verify the command is installed and inspect the current command tree
chatbili --version        # Verify the installed version
chatbili --tree           # Read back the CLI contract with parameter signatures
chatbili --tree-brief     # Read back the brief CLI contract without parameter signatures
```

`--help`, `--version`, `--tree`, and `--tree-brief` are the scaffolded verification entries. The top-level CLI registers both tree flags through ChatStyle's shared `add_tree_option()`. `--tree` shows command parameter signatures and `--tree-brief` keeps their nodes and descriptions while omitting those signatures.

## Download Videos & Bangumi

```bash
chatbili download BV17x411w7KC                                # All parts, into the current directory
chatbili download BV17x411w7KC -p 2 -q 720                    # Part 2 only, 720p at most
chatbili download https://www.bilibili.com/bangumi/play/ep32374 --danmaku  # Single bangumi episode + danmaku
chatbili download ss1733 -p 1 -q 1080                         # Episode 1 of a bangumi season (ss/md)
chatbili download BV17x411w7KC --audio-only                   # Audio only
chatbili download BV17x411w7KC --threads 8 --engine native    # Native multi-threaded engine (default; --engine yt-dlp fallback)
```

BV/av ids, bangumi `ep`/`ss`/`md` ids, video/bangumi URLs (`?p=N` selects that part), and `b23.tv` / `bili2233.cn` short links all work; `-o` sets the output directory and `--threads` sets parallel chunk workers (default 6). File paths go to stdout and progress goes to stderr.

For higher resolutions or VIP bangumi episodes, pass `--cookies-from-browser chrome` or `--cookies cookies.txt`; ChatBili neither stores nor prints cookies. Download only content you are entitled to use.

## Website

A Bilibili page for content you choose yourself, without a recommendation feed. Every page needs a ChatLogin account, and users cannot see each other's data.

```bash
pip install "ChatBili[web]"
chatlogin users bootstrap <username> --instance ChatBili --home ~/.chatarch/chatbili/accounts
chatbili serve
```

- **Home**: continue watching, followed uploaders, chosen videos, and your own uploads, filtered by topic, text, or unfinished videos.
- **Leisure column**: temporary personal recommendation candidate lists with batch BV import/export and pick/dismiss screening.
- **News**: new uploads from followed uploaders, with an unread count; they can also be recorded in ChatEvent.
- **My space**: your Bilibili uploads and drafts, chosen videos, watch history, and dismissed videos you can restore. Bind your own Bilibili accounts by UID in its settings.
- **Topics**: keywords that describe your interests; keywords can also hide videos.
- **Playback**: Bilibili's official player online; videos cached on the server support resuming, downloading, and danmaku sync.
- **Drafts**: previews visible to their author only. Publishing still happens on Bilibili's upload page.

The Cache page supports a per-account concurrency choice from 1 to 5 episodes (default 2), with sampled rates and ChatMesh transfer totals. See the [Web application guide](web.en.md).

Uploader lists refresh every 3 hours. When Bilibili limits access, refreshing pauses and is retried after 20 minutes.

| Variable | Purpose | Default |
| --- | --- | --- |
| `CHATBILI_HOME` | Database, cache, drafts, and accounts | `~/.chatarch/chatbili` |
| `CHATBILI_PUBLIC_ORIGIN` | Address used in the browser; needed for login checks (supports comma-separated origins) | `http://127.0.0.1:18097` |
| `CHATBILI_EXTRA_ORIGINS` | Additional allowed origins (comma-separated, dispatched strictly by Host with per-origin ChatLogin checks) | empty |
| `CHATBILI_LOGIN_INSTANCE` | ChatLogin instance name | `ChatBili` |
| `CHATBILI_USER_QUOTA_GB` | Cache and draft space per user | `50` |
| `CHATBILI_CHATEVENT_COMMAND` | Path of the `chatevent` command; when set, new uploads are recorded in the local ChatEvent | not recorded |

## Status Contract

| Status | Meaning |
| --- | --- |
| Implemented | Command, function, and tests exist |
| Verified | Covered by CI, local smoke, or real-service practice |
| Planned / checkpoint | Keep only boundary notes; do not write operation tutorials before implementation |

## Implementation Contract

- Every implemented command must map back to a Python function, class, or service layer.
- If a command writes remote state, document credentials, permissions, dry-run/checkpoint behavior, or confirmation boundaries.
- When adding a command, update README, the interface tree, capability map, tests, and related flow pages together.
