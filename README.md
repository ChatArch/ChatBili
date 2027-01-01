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

[英文版](README.en.md) | [简体中文](README.md)
</div>

# ChatBili

Bilibili integration package for ChatArch workflows


文档入口：<https://arch.gh.wzhecnu.cn/ChatBili/>

按场景选择文档：

| 场景 | 文档 |
| --- | --- |
| 第一次安装、运行命令行、确认包可用 | [CLI 树](docs/cli-tree.md) |
| 运行和维护 Web 应用 | [Web 应用指南](docs/web.md) |
| 校对当前包有哪些一等能力和边界 | [能力地图](docs/capability-map.md) |
| 从 Python 代码调用包能力 | [接口树](docs/interface-tree.md) |

## 快速开始

```bash
pip install -e ".[dev]"
chatbili --help
chatbili --version
chatbili --tree
chatbili --tree-brief
python -m pytest -q
python -m build
```

## 下载视频与番剧

```bash
chatbili download BV17x411w7KC                                # 下载全部分 P 到当前目录
chatbili download BV17x411w7KC -p 2 -q 720                    # 只下第 2 P，最高 720p
chatbili download https://www.bilibili.com/bangumi/play/ep32374 --danmaku  # 下载单集番剧与弹幕
chatbili download ss1733 -p 1 -q 1080                         # 按季度 ss/md 下载指定集数
chatbili download BV17x411w7KC --audio-only                   # 只下音频
chatbili download BV17x411w7KC --threads 8 --engine native    # 原生多线程分片下载（默认，可用 --engine yt-dlp 回退）
```

支持 BV/av 号、番剧 ep/ss/md 号、视频/番剧链接（`?p=N` 选中分 P）或 `b23.tv` / `bili2233.cn` 短链；`-o` 指定输出目录。默认使用内置原生多线程 Range 分片下载引擎（自动过滤 P2P/MCDN 节点、Range 探测与无损 FFmpeg 混流），文件路径输出到 stdout，进度与提示输出到 stderr。

需要更高清晰度或大会员番剧时，可直接运行 `chatbili auth login` 扫码登录 B 站（或到网站「我的主页 · 设置」扫码登录，会话以 `0600` 权限保存在 `~/.chatarch/tokens/ChatBili/`），也可以用 `--cookies-from-browser chrome` 或 `--cookies cookies.txt`；ChatBili 不在日志或接口中输出 cookie。请只下载你有权使用的内容。

## Web 应用

自己挑内容看的 B 站页面，没有推荐流。所有页面都要登录（ChatLogin），每个用户的数据互相不可见。

```bash
pip install "ChatBili[web]"
chatlogin users bootstrap <用户名> --instance ChatBili --home ~/.chatarch/chatbili/accounts
chatbili serve
```

- **首页**：继续看、关注的 UP 主（支持横向 UP 主标签页与按 UP 主 / 全部混合切换）、自己挑的视频、自己的投稿；可按主题、关键词和是否看完筛选。
- **休闲专栏**：管理个人推荐 / 每日临时候选清单，支持批量导入 BV 号、链接、Markdown 表格或 JSON，卡片直显可复制 BV 号，点「我想看」自动加入「我挑的视频」、点「取消」即可筛选，并支持导出与清理临时清单。
- **动态**：关注的 UP 主有新投稿时记一条，并显示未读数；可以同时写进 ChatEvent。
- **我的主页**：支持官方 **B 站扫码登录**（按用户隔离 `0600` 存储，解锁大会员番剧/高码率缓存并自动绑定本人 UID）、自己的 B 站投稿和预览稿、挑过的视频、观看记录，可恢复的“不感兴趣”。
- **大会员 B 币券**在「我的主页 → 设置」中显示券余额、本期到期时间和下期可领时间。可单次领取或开启后台自动领取。网站按 B 站返回的周期检查，关闭网页后仍会运行。退出 B 站或切换账号时关闭计划。
- **直播电池**在「我的主页 → 设置」查看电池余额。输入整数券额（默认 1），点「兑换电池」核对账号、消耗和到账数量。阅读并同意[兑换规则](https://live.bilibili.com/p/html/live-app-help/index.html#/bp-protocol)后，再点确认按钮才会扣款。报价 2 分钟有效，仅钱包全是券且余额足够时可用。B 站将 B 币与券合并结算，请勿同时在其他设备操作。若结果待核对，请先查看 B 站记录，避免重复支付。后台自动领取不会兑换。
- **反馈**：登录用户可以在「反馈」页面记录对 ChatBili 的改进想法。反馈按用户隔离保存；当前 Todo 受信桥接尚未接通，提交不会创建或执行任务。
- **反馈**：登录用户可以记录对 ChatBili 的改进想法，反馈按账号隔离保存。当前 Todo 受信桥接尚未接通，页面会明确显示未进入 Todo，不会自动执行。
- **主题**：用关键词定义感兴趣的内容，也可以屏蔽关键词。
- **播放**：默认用 B 站官方播放器在线看；缓存到服务器后可续播、下载、同步弹幕，番剧/多 P 支持「缓存全季/全部」（自动跳过预告、显示进度、取消排队与失败一键重试），单集番剧支持按需「查看整季」。
- **投稿**：预览稿只有作者能看；发布仍在 B 站投稿页完成。

UP 主的列表每 3 小时更新一次。B 站限制读取时会暂停，20 分钟后再试。

### 并行缓存

在「缓存 → 同时缓存」选择 1–5 集，默认 2 集。设置按账号保存。调高时立即补入排队任务，调低时让已开始的下载继续完成。所有账号合计最多同时处理 5 集。单集仍由本站解析、分片、校验与合流。缓存页分别显示每个任务的近期速度和已完成任务经 ChatMesh 接收的媒体字节数。

可选 [ChatMesh 0.3.0 及以上](https://arch.gh.wzhecnu.cn/ChatMesh/config/#https-connect) 为大文件提供额外 HTTPS 出口。两端须为直连成员。在出口配置 `CHATMESH_HTTPS_PEERS` 为请求端的完整节点 ID，`CHATMESH_HTTPS_HOSTS=bilivideo.com,bilivideo.cn`。在网站进程配置 `CHATBILI_MESH_PEERS` 为出口名或 ID。授权、TLS、下载地址和落盘都由网站主机管理。出口仅接收目标主机名与加密流量。仅用于当前账号有权播放的内容。遇到 CDN 重定向时，额外出口优先尝试同一条流的其他授权地址。出口不可用时，本机补取未完成的分片。

### 休闲候选清单 CLI

```bash
chatbili leisure lists                                        # 查看当前用户的候选清单
chatbili leisure create "午休历史解说" --id 20261224-lunch      # 新建临时候选清单
chatbili leisure import 20261224-lunch catalog.json --min-minutes 15 --max-minutes 45 --json
chatbili leisure export 20261224-lunch --status picked --format text
chatbili leisure delete 20261224-lunch                        # 删除临时清单（保留已选入「我挑的视频」）
```

| 变量 | 用途 | 默认值 |
| --- | --- | --- |
| `CHATBILI_CACHE_WORKERS` | 未设置个人偏好时的默认并发集数，范围 1–5 | `2` |
| `CHATBILI_MESH_PEERS` | 额外直连出口名或 ID，逗号分隔，最多两个，每个最多 3 条额外连接 | 空 |
| `CHATBILI_TODO_BRIDGE_URL` | Todo website-feedback 服务端接口 URL | 空（未配置） |
| `CHATBILI_TODO_BRIDGE_KEY` | Todo website-feedback 服务端密钥，仅存在运行环境 | 空（未配置） |
| `CHATBILI_HOME` | 数据库、缓存、预览稿和账号的目录 | `~/.chatarch/chatbili` |
| `CHATBILI_PUBLIC_ORIGIN` | 浏览器访问网站的地址，登录校验要用（可填逗号分隔多个 Origin） | `http://127.0.0.1:18097` |
| `CHATBILI_EXTRA_ORIGINS` | 额外允许的内网/公网同源地址（逗号分隔，各自独立按 Host 严格校验 Origin） | 空 |
| `CHATBILI_LOGIN_INSTANCE` | ChatLogin 实例名 | `ChatBili` |
| `CHATBILI_USER_QUOTA_GB` | 每个用户的缓存和预览稿空间 | `50` |
| `CHATBILI_CHATEVENT_COMMAND` | `chatevent` 命令的路径；设置后，新投稿会写入本机的 ChatEvent | 不写入 |

## 命令行规范

这个模板默认依赖 `chatstyle>=0.2.0,<0.3.0` 和 `chatenv>=0.2.10,<0.3.0`，新增命令应优先使用：

- `CommandSchema` / `CommandField` 描述输入。
- `add_interactive_option()` 提供统一 `-i/-I`。
- `resolve_command_inputs()` 统一缺参补问、默认值、TTY 与校验。
- 顶层 Click CLI 使用 `add_tree_option()`：`--tree` 默认显示参数签名，`--tree-brief` 保留命令节点和说明但省略参数签名。
- 默认生成 `config.py` 和 `chatenv.configs` 入口点，使包可被 ChatEnv 发现；只有明确不需要 ChatEnv 接入时才使用 `--without-chatenv-provider`。

## 目录结构

- `src/`：包源码
- `tests/code-tests/`：代码测试和历史测试迁移
- `tests/cli-tests/`：真实 CLI 测试，doc-first
- `tests/mock-cli-tests/`：mock/fake CLI 测试，doc-first
- `docs/`：长期维护文档，由 mkdocs 构建

## 开发说明

扩展脚手架前，先阅读 `DEVELOP.md` 和 `AGENTS.md`。
