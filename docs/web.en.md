# Web application guide

ChatBili's Web application is a first-class package capability. It provides login protection, personal content selection, playback, server-side caching, danmaku, draft previews and Bilibili account benefits.

## Start

```bash
pip install "ChatBili[web]"
chatbili serve --host 127.0.0.1 --port 18097
```

Production operators manage the reverse proxy, TLS, login entry and process lifecycle. ChatBili does not create or publish a ChatGPT Sites-hosted version. A deployment may wrap the app with LoginHub or another ASGI adapter for shared login and multiple origins. That adapter belongs to the deployment project and is outside the ChatBili wheel.

## Web configuration

| Variable | Purpose | Default |
| --- | --- | --- |
| `CHATBILI_HOME` | SQLite, cache, drafts and theme directory | `~/.chatarch/chatbili` |
| `CHATBILI_PUBLIC_ORIGIN` | Primary Origin | `http://127.0.0.1:18097` |
| `CHATBILI_EXTRA_ORIGINS` | Additional strict same-origin entries | Empty |
| `CHATBILI_LOGIN_INSTANCE` | ChatLogin instance | `ChatBili` |
| `CHATBILI_USER_QUOTA_GB` | Per-user cache and draft quota | `50` |
| `CHATBILI_CACHE_WORKERS` | Default concurrent episodes for users without a preference, 1–5 | `2` |
| `CHATBILI_MESH_PEERS` | Allowed direct ChatMesh exits | Empty |
| `CHATBILI_TODO_BRIDGE_URL` | Todo website-feedback server endpoint URL | Empty (local failure receipt only) |
| `CHATBILI_TODO_BRIDGE_KEY` | Todo website-feedback service key, runtime-only | Empty (bridge disabled) |

Bilibili cookies are managed by ChatBili's standard token directory. Do not write cookies, tokens, passwords or payment data to SQLite, source repositories, logs, URLs or browser responses.

## Cache concurrency

The Cache page stores the concurrent-episode setting per Web user. A user can choose 1–5 episodes, with 2 as the default. Raising the setting wakes queued work. Lowering it lets active transfers finish. The site-wide ceiling is five running jobs. Shared cache references prevent downloading the same episode twice for two users.

The application still performs Bilibili resolution, permission checks, ranged requests, media validation and FFmpeg remuxing for each episode. `CHATBILI_MESH_PEERS` only adds optional HTTPS range paths. TLS and HTTP requests remain on the ChatBili host, and incomplete ranges fall back locally when an exit is unavailable.

## Feedback pilot

The Feedback page lets a signed-in user record ideas for improving ChatBili. Entries are private per user. The server requires the current ChatLogin user and CSRF. Feedback is material for review and never an automatic execution instruction.

ChatTodo currently accepts its own cookie, same-site Origin and CSRF only. ChatBili has a server-side bridge client, but the default environment has no bridge URL or key. Submissions return `todo.status=unavailable`, do not pretend to enter Todo, and do not trigger scheduling until the bridge is explicitly enabled.

## Feedback pilot

The Feedback page lets a signed-in user record improvement ideas for ChatBili. Feedback is isolated by the current Web user, requires CSRF, and uses `request_id` to avoid duplicate rows after a network retry. Feedback text is treated as material, never as an execution command.

The running ChatTodo center currently accepts only its own login cookie, same-origin Origin and CSRF. The trusted server-side ChatBili bridge is disabled in the default configuration. After submission the page reports `Todo bridge unavailable`, stores the feedback only in ChatBili, creates no Todo and never enters an execution queue. A future bridge must be coordinated and separately verified for owner mapping and `review/new` state.

## Main API

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Version and health summary without user data |
| `GET` | `/api/me` | Private summary for the signed-in user |
| `GET` | `/api/cache` | The user's cache list, quota and concurrency |
| `PUT` | `/api/cache/concurrency` | Set the user's limit with `{ "concurrency": 1..5 }` |
| `POST` | `/api/cache/{bvid}/{page}` | Add a cache reference and wake the queue |
| `DELETE` | `/api/cache/{bvid}/{page}` | Remove the user's cache reference |
| `POST` | `/api/bili-auth/qrcode` | Create a QR login code for the current user |
| `GET` | `/api/bili-auth/status` | Return an account summary without cookies |
| `GET` | `/api/feedback` | List feedback for the current user |
| `POST` | `/api/feedback` | Save an improvement idea and explicitly report `bridge_unavailable` when Todo is not bridged |

Feedback submission uses the current Web user and CSRF and accepts a 64-hex `request_id` for idempotency. Todo currently accepts only its own session, same-origin Origin and CSRF, so ChatBili does not forge a cross-origin write. Feedback stays in the current ChatBili user's isolated table and never becomes an execution instruction.

Write operations require the ChatLogin CSRF header. User content endpoints require login. The app does not return one user's cache, progress, drafts or Bilibili session to another user.

## Pre-release verification

Run tests in an isolated temporary directory so production SQLite, caches, cookies and ChatMesh state are untouched.

```bash
python -m pytest -q
chatbili --version
chatbili --tree
mkdocs build --strict
```

Before a Web release, also check `/health`, anonymous API requests returning 401, writes without CSRF returning 403, and separate cache preferences for two synthetic users. Production deployment, database migration and private login adapters are separate deployment checks.
