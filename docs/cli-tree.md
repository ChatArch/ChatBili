# CLI 能力地图

这篇文档是 `ChatBili` CLI 的简明能力地图，用来校对哪些命令已经是一等入口、哪些仍然只是边界或规划。生成后请按真实命令树更新；不要把未实现命令写成已可用操作。

可导入 Python 函数映射见 [接口树](interface-tree.md)。当前包能力边界见 [能力地图](capability-map.md)。

## 顶层命令

```text
chatbili
├── --help                     # 显示 CLI 帮助和已注册命令
├── --version                  # 输出当前包版本
├── --tree                     # 输出带参数签名的真实 CLI 树
├── --tree-brief               # 保留命令节点和说明，但省略参数签名
├── auth                       # 管理 B 站官方扫码登录态
│   ├── login                  # 生成终端二维码并扫码保存 0600 Cookie
│   ├── logout                 # 删除已保存的 B 站登录 Cookie
│   └── status                 # 查看当前 B 站登录与大会员状态
├── download [TARGET]          # 按 BV/av/ep/ss/md 号或链接下载视频/番剧
├── leisure                    # 管理个人休闲推荐候选清单
│   ├── create <TITLE>         # 新建或更新候选清单
│   ├── delete <LIST-ID>       # 删除候选清单（保留已选入「我挑的视频」）
│   ├── export <LIST-ID>       # 导出含 BV 号与筛选状态的清单
│   ├── import <LIST-ID>       # 批量导入 BV 号、链接、Markdown 表格或 JSON
│   └── lists                  # 列出当前用户的候选清单
└── serve                      # 启动网站（需要 web 依赖）
```

## 基础入口

```text
chatbili --help           # 验证命令已安装，并查看当前命令树
chatbili --version        # 验证当前安装版本
chatbili --tree           # 回读带参数签名的真实 CLI contract
chatbili --tree-brief     # 回读省略参数签名的简明 CLI contract
```

`--help`、`--version`、`--tree` 和 `--tree-brief` 是模板默认可验证入口。顶层 CLI 通过 ChatStyle 的共享 `add_tree_option()` 注册树选项。`--tree` 会显示命令的参数签名，`--tree-brief` 会保留命令节点和说明并省略签名。

## 下载视频与番剧

```bash
chatbili download BV17x411w7KC                                # 下载全部分 P 到当前目录
chatbili download BV17x411w7KC -p 2 -q 720                    # 只下第 2 P，最高 720p
chatbili download https://www.bilibili.com/bangumi/play/ep32374 --danmaku  # 下载单集番剧与弹幕
chatbili download ss1733 -p 1 -q 1080                         # 按季度 ss/md 下载指定集数
chatbili download BV17x411w7KC --audio-only                   # 只下音频
chatbili download BV17x411w7KC --threads 8 --engine native    # 原生多线程分片下载（默认，可用 --engine yt-dlp 回退）
```

支持 BV/av 号、番剧 ep/ss/md 号、视频/番剧链接（`?p=N` 会选中该分 P）或 `b23.tv` / `bili2233.cn` 短链；`-o` 指定输出目录，`--threads` 控制并发分片数（默认 6）。文件路径输出到 stdout，进度输出到 stderr。

需要更高清晰度或大会员番剧时，用 `--cookies-from-browser chrome` 读取本机浏览器登录态或 `--cookies cookies.txt` 指定 Cookie 文件；ChatBili 不保存也不输出 cookie。请只下载你有权使用的内容。

## 网站

自己挑内容看的 B 站页面，没有推荐流。所有页面都要登录（ChatLogin），每个用户的数据互相不可见。

```bash
pip install "ChatBili[web]"
chatlogin users bootstrap <用户名> --instance ChatBili --home ~/.chatarch/chatbili/accounts
chatbili serve
```

- **首页**：继续看、关注的 UP 主、自己挑的视频、自己的投稿；可按主题、关键词和是否看完筛选。
- **休闲专栏**：管理个人推荐临时候选清单，支持批量导入/导出 BV 清单与「我想看 / 取消」筛选。
- **动态**：关注的 UP 主有新投稿时记一条，并显示未读数；可以同时写进 ChatEvent。
- **我的主页**：自己的 B 站投稿和预览稿、挑过的视频、观看记录，可恢复的“不感兴趣”；在设置里填 UID 绑定自己的 B 站账号。
- **主题**：用关键词定义感兴趣的内容，也可以屏蔽关键词。
- **播放**：默认用 B 站官方播放器在线看；缓存到服务器后可续播、下载，并同步弹幕。
- **投稿**：预览稿只有作者能看；发布仍在 B 站投稿页完成。

缓存页提供每账号 1–5 集的并发选择，默认 2 集。它显示运行速度和 ChatMesh 传输量，详见 [Web 应用指南](web.md)。

UP 主的列表每 3 小时更新一次。B 站限制读取时会暂停，20 分钟后再试。

| 变量 | 用途 | 默认值 |
| --- | --- | --- |
| `CHATBILI_HOME` | 数据库、缓存、预览稿和账号的目录 | `~/.chatarch/chatbili` |
| `CHATBILI_PUBLIC_ORIGIN` | 浏览器访问网站的地址，登录校验要用（可填逗号分隔多个 Origin） | `http://127.0.0.1:18097` |
| `CHATBILI_EXTRA_ORIGINS` | 额外允许的内网/公网同源地址（逗号分隔，各自独立按 Host 严格校验 Origin） | 空 |
| `CHATBILI_LOGIN_INSTANCE` | ChatLogin 实例名 | `ChatBili` |
| `CHATBILI_USER_QUOTA_GB` | 每个用户的缓存和预览稿空间 | `50` |
| `CHATBILI_CHATEVENT_COMMAND` | `chatevent` 命令的路径；设置后，新投稿会写入本机的 ChatEvent | 不写入 |

## 状态约定

| 状态 | 含义 |
| --- | --- |
| 已实现 | 命令、函数和测试已经存在 |
| 已验证 | 已通过 CI、本地 smoke 或真实服务实践 |
| 规划 / checkpoint | 只保留边界说明；实现前不要写操作教程 |

## 实现合约

- 每个已实现命令都要能追到 Python 函数、类或 service 层。
- 如果命令会写远端状态，文档必须说明凭据、权限、dry-run/checkpoint 或确认边界。
- 新增命令时，同步更新 README、接口树、能力地图、测试和相关 Flow 页面。
