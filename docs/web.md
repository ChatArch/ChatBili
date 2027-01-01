# Web 应用指南

ChatBili 的 Web 应用是包的一等能力。它提供登录保护、个人内容选择、视频播放、服务器缓存、弹幕、投稿预览和 B 站账户权益操作。

## 启动

```bash
pip install "ChatBili[web]"
chatbili serve --host 127.0.0.1 --port 18097
```

生产部署应由使用者管理反向代理、TLS、登录入口和进程生命周期。ChatBili 不会创建 ChatGPT Sites 托管版本。部署可以在应用外包一层 LoginHub 或其他 ASGI 适配器来提供统一登录和多域入口。适配器属于部署项目，不随 ChatBili wheel 发布。

## Web 配置

| 变量 | 作用 | 默认值 |
| --- | --- | --- |
| `CHATBILI_HOME` | SQLite、缓存、草稿和主题目录 | `~/.chatarch/chatbili` |
| `CHATBILI_PUBLIC_ORIGIN` | 主站 Origin | `http://127.0.0.1:18097` |
| `CHATBILI_EXTRA_ORIGINS` | 额外允许的严格同源入口 | 空 |
| `CHATBILI_LOGIN_INSTANCE` | ChatLogin 实例名 | `ChatBili` |
| `CHATBILI_USER_QUOTA_GB` | 每用户缓存和草稿配额 | `50` |
| `CHATBILI_CACHE_WORKERS` | 未设置个人偏好时的默认并发集数，范围 1–5 | `2` |
| `CHATBILI_MESH_PEERS` | 允许使用的 ChatMesh 直连出口名或 ID | 空 |
| `CHATBILI_TODO_BRIDGE_URL` | Todo website-feedback 服务端接口 URL | 空（未配置时保留本地失败回执） |
| `CHATBILI_TODO_BRIDGE_KEY` | Todo website-feedback 服务端密钥，仅存在运行环境 | 空（未配置时停用桥接） |

B 站 Cookie 由 ChatBili 的标准 token 目录管理。不要把 Cookie、Token、密码或支付信息写入 SQLite、源码仓库、日志、URL 或前端响应。

## 缓存并发

缓存页的「同时缓存」设置按 Web 用户保存。用户可以选择 1–5 集，默认是 2 集。提高上限会唤醒排队任务，降低上限不会中断已经开始的下载。站点总上限是 5 个运行任务，多个用户共享同一个磁盘缓存时同一分集只下载一次。

每个分集仍由应用完成 B 站解析、权限校验、Range 分片、媒体完整性检查和 FFmpeg 合流。`CHATBILI_MESH_PEERS` 只增加可选的 HTTPS 分片路径，TLS 和 HTTP 请求仍由 ChatBili 主机发起，出口不可用时未完成分片回到本机。

## 反馈试点

「反馈」页面允许登录用户记录 ChatBili 改进想法，内容按用户隔离保存。服务端要求当前 ChatLogin 用户和 CSRF，反馈正文只作为改进材料，不能成为自动执行指令。

当前 ChatTodo 只接受其自身 Cookie、同站 Origin 和 CSRF，ChatBili 尚未配置受信服务端桥接。提交结果会明确返回 `todo.status=unavailable`，不会伪装成已进入 Todo，也不会触发调度。

## 反馈试点

导航栏的「反馈」页面让登录用户记录对 ChatBili 的改进想法。反馈按当前 Web 用户隔离保存，提交需要 CSRF，并用 `request_id` 防止网络重试重复写入。反馈文字被当作资料，不是执行命令。

当前运行中的 ChatTodo 只接受 Todo 自身的登录 Cookie、同源 Origin 和 CSRF。ChatBili 已准备服务端桥接客户端，但默认环境没有配置桥接 URL 和密钥，因此提交后页面会显示 `Todo bridge unavailable`，反馈只保存在 ChatBili，未创建 Todo，也不会进入执行队列。启用桥接前必须验证 owner 映射和 `review/new` 状态。

## 主要 API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/health` | 版本和健康摘要，不包含用户数据 |
| `GET` | `/api/me` | 当前登录用户的私有主页摘要 |
| `GET` | `/api/cache` | 当前用户的缓存列表、配额和并发上限 |
| `PUT` | `/api/cache/concurrency` | 设置当前用户的并发上限，JSON 为 `{ "concurrency": 1..5 }` |
| `POST` | `/api/cache/{bvid}/{page}` | 为当前用户加入缓存引用并唤醒队列 |
| `DELETE` | `/api/cache/{bvid}/{page}` | 删除当前用户的缓存引用 |
| `POST` | `/api/bili-auth/qrcode` | 创建当前用户专属的 B 站登录二维码 |
| `GET` | `/api/bili-auth/status` | 返回不含 Cookie 的账户摘要 |
| `GET` | `/api/feedback` | 当前用户自己的反馈记录 |
| `POST` | `/api/feedback` | 保存当前用户的改进想法；当前 Todo 桥接缺失时明确返回 `bridge_unavailable` |

反馈提交使用当前 Web 用户和 CSRF，支持 64 位十六进制 `request_id` 幂等。当前 Todo 只接受 Todo 自身的会话、同源 Origin 和 CSRF，ChatBili 不会跨域伪造写入。反馈只保存在当前 ChatBili 用户的隔离表中，不会变成自动执行指令。

写操作需要 ChatLogin 的 CSRF Header。所有用户内容接口都需要登录，应用不会把一个用户的缓存、进度、草稿或 B 站会话返回给另一个用户。

## 发布前验收

在隔离临时目录运行测试，避免触碰生产 SQLite、缓存、Cookie 或 ChatMesh 状态。

```bash
python -m pytest -q
chatbili --version
chatbili --tree
mkdocs build --strict
```

Web 发布前还应检查 `/health`、匿名接口返回 401、无 CSRF 的写操作返回 403，以及两名合成用户的缓存并发偏好互不影响。生产部署、数据库迁移和私有登录适配器属于单独的部署验收步骤。
