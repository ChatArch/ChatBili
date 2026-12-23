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
└── download [TARGET]          # 按 BV 号、av 号或链接下载视频
```

## 基础入口

```text
chatbili --help           # 验证命令已安装，并查看当前命令树
chatbili --version        # 验证当前安装版本
chatbili --tree           # 回读带参数签名的真实 CLI contract
chatbili --tree-brief     # 回读省略参数签名的简明 CLI contract
```

`--help`、`--version`、`--tree` 和 `--tree-brief` 是模板默认可验证入口。顶层 CLI 通过 ChatStyle 的共享 `add_tree_option()` 注册树选项。`--tree` 会显示命令的参数签名，`--tree-brief` 会保留命令节点和说明并省略签名。

## 下载视频

```bash
chatbili download BV17x411w7KC              # 下载全部分 P 到当前目录
chatbili download BV17x411w7KC -p 2 -q 720  # 只下第 2 P，最高 720p
chatbili download BV17x411w7KC --audio-only # 只下音频
chatbili download BV17x411w7KC --danmaku    # 同时保存弹幕 XML
```

也可以传 av 号、视频链接（`?p=N` 会选中该分 P）或 b23.tv 短链；`-o` 指定输出目录。文件路径输出到 stdout，进度输出到 stderr。

未登录时 B 站只提供较低的清晰度。需要更高清晰度时，用 `--cookies-from-browser chrome` 读取本机浏览器的登录态；ChatBili 不保存也不输出 cookie。请只下载你有权使用的内容。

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
