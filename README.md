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

## 下载视频

```bash
chatbili download BV17x411w7KC              # 下载全部分 P 到当前目录
chatbili download BV17x411w7KC -p 2 -q 720  # 只下第 2 P，最高 720p
chatbili download BV17x411w7KC --audio-only # 只下音频
chatbili download BV17x411w7KC --danmaku    # 同时保存弹幕 XML
```

也可以传 av 号、视频链接（`?p=N` 会选中该分 P）或 b23.tv 短链；`-o` 指定输出目录。文件路径输出到 stdout，进度输出到 stderr。

未登录时 B 站只提供较低的清晰度。需要更高清晰度时，用 `--cookies-from-browser chrome` 读取本机浏览器的登录态；ChatBili 不保存也不输出 cookie。请只下载你有权使用的内容。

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
