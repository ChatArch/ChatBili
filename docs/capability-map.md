# 能力地图

这个页面用于校对 `ChatBili` 当前有哪些一等能力、哪些能力已经验证，以及哪些事情不属于当前包。

## 能力分组

<div class="grid cards" markdown>

- **命令行入口**

    `chatbili --help`、`chatbili --version`、`chatbili --tree` 和 `chatbili --tree-brief` 是默认可验证入口。

- **Python 接口**

    实质能力应放到可 import 的 Python 函数、类或 service 层，而不是只写在 Click 回调里。

- **配置与环境**

    默认接入 ChatEnv；长期、常用、跨命令共享的配置放入 `config.py`。

</div>

## 当前边界

| 能力 | 状态 | 说明 |
| --- | --- | --- |
| 命令行基础入口 | 已实现 | 模板生成 Click group、`--version`、共享 CLI 树选项和基础测试。 |
| ChatEnv 配置提供者 | 已实现 | 默认生成 `config.py` 和 `chatenv.configs` 入口点。 |
| 视频与番剧下载 | 已验证 | `chatbili download` / `download_video()` / `chatbili.native`；默认原生多线程 Range 下载引擎（支持视频 BV/av、番剧 ep/ss/md、分 P/选集、清晰度上限、仅音频、弹幕与 Cookie），可选 `--engine yt-dlp` 回退。课程暂不支持，不绕过登录或会员限制。 |
| 网站 | 已验证 | `chatbili serve`；筛选、关注、休闲推荐候选清单、官方 B 站扫码登录（每用户 `0600` 隔离，用于大会员番剧与高码率缓存）、在线播放、缓存、弹幕和预览稿。不向 B 站发布。缓存页按账号选择同时缓存 1–5 集，默认 2 集，全站合计最多 5 集。可为 CDN 分片增加 ChatMesh HTTPS 出口，重定向时尝试同一流的授权备用 CDN，失败分片由本机补取。 |
| ChatBili 反馈试点 | 已实现 | Web 提供登录用户私有反馈页面和 API。Todo 受信桥接尚未配置，反馈只保存到 ChatBili，不创建或执行任务。 |
| 大会员 B 币券与直播电池 | 已实现 | 网站设置支持手动及后台领券、查看两种余额。兑换需要手动确认，提交前复核全券余额与报价，提交后核对扣券和电池到账。 |
| 休闲清单管理 | 已验证 | `chatbili leisure` / `chatbili.web.leisure`；批量解析导入 BV 号/链接/Markdown/JSON、按时长筛选、导出与清理临时清单。 |

## 不在当前范围

- 不生成计划类占位页。
- 不把未实现能力写成用户可执行教程。
- 不在 README、docs、issue、PR 评论或 CI log 中输出 secret、token、cookie 或 Authorization header。

## Web 发布边界

Web 是 ChatBili 的一等应用能力。发布包包含 Web 后端、静态前端和缓存服务层。生产环境可以额外使用 LoginHub 适配器来接入统一登录或多域入口，但该适配器属于部署项目，不合入 ChatBili 仓库，也不随 wheel 发布。
