<div align="center">

<img src="https://shiritaibot.dev/shiritai.webp" width="180" alt="ShiritaiBot" />

# ShiritaiBot

**「知りたい」—— 住在消息平台里的下一代 Proactive Agent 框架**


![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)
![Node.js](https://img.shields.io/badge/Node.js-20.19+-339933?logo=node.js&logoColor=white)
![Adapters](https://img.shields.io/badge/Adapters-OneBot%20V11%20%7C%20QQ%20Official%20%7C%20Feishu-black)
![Status](https://img.shields.io/badge/status-0.6.0-orange)
[![License](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)

[官网](https://shiritaibot.dev/) ·
[文档](https://shiritaibot.dev/docs/models) ·
[插件开发](https://shiritaibot.dev/docs/plugins) ·
[问题反馈](https://github.com/ShiritaiBot-Devs/ShiritaiBot/issues)

[English](README.en.md) · **简体中文**

</div>

## 设计理念

### Everywhere Agent（随身助手）

现在的 Agent 工作流是：人 → 打开电脑 → 输入 prompt → Agent 干活 → 人看结果。但尽管Agent省下了大量写代码的时间，人依旧被绑在了电脑前面，依旧没有跳开人坐在电脑前面工作这个场景。

而ShiritaiBot希望更进一步，能够把人从电脑前解放出来，随时随地用自己最熟悉的社交平台最大化利用生产力。

### Proactive Loop（主动型能力）

ShiritaiBot践行Proactive Agent的设计理念，除了与用户对话的Main Loop之外，还设计了基于事件的Proactive Loop。

事件源在进入新消息后会激活Proactive Engine，并由判断模型判断重要性。不同重要性的事件会遵循不同的处理方式：低重要性事件直接丢弃，中重要性事件整理归档，高重要性事件处理后直接通知用户。

我们希望，ShiritaiBot能够做到“行动在指令之前”：在你输入一段prompt之前，ShiritaiBot已经做好了一切先期工作。

### Tools for Everything（一切皆工具）

ShiritaiBot践行“一切皆工具（与 Skill）”的理念，希望能够尽可能减少对话中命令和WebUI的使用，用自然语言让ShiritaiBot处理尽可能多的工作，实现自我维护与更新。

### Self-improvement（自我进化）
我们希望ShiritaiBot不止是帮你工作的Agent，更是随时随地陪伴你的虚拟伴侣。随着ShiritaiBot与你的相处，它能够记住你的一点一滴，不断让自己更贴合你的工作与生活习惯。

## 功能一览

- 🔔 **主动性引擎**：事件驱动的「判断 → 分级 → 行动」循环，带免打扰、分级通知策略与情绪关怀触发
- 🧠 **复合记忆层**：结构化的长期记忆，支持多记忆库隔离（个人 / 群聊共享与飞书专用库）、语义检索、证据回溯、冲突确认和主动遗忘（详见 [记忆系统](docs/MEMORY.md)）
- 📅 **日程管理**：待办、日程、课程、提醒和定时任务，可以根据对话自动整理；课程默认不提醒、不触发 Proactive Loop，月历点击日期后可在浮窗查看
- 💬 **情感陪伴与群聊心流**：高度自定义的人格配置、独立情绪系统（`emotion`）、Chat / Work 模式分流、群聊上下文感知与可选的被动插话 / 心流模式（`heartflow`），以及表情包自动收集与回复发送（详见 [表情包系统](docs/MEMES.md)）；协议端进程消失时可配置自动拉起
- 🎯 **长程任务与上下文预算**：支持 `/goal` 自主多轮推进（步数 / 时间 / Token / 续跑预算与独立完成判定）、任务计划与 `/context` Token 预算视图
- 🔍 **网页搜索**：支持 Tavily、SerpAPI、DeepSeek Search 等多种网页搜索提供商
- 🤖 **子代理**：在 WebUI「子代理」中添加 ShiritaiBot 内置实例，可选择已配置的文本模型、工具和 Skill，按需开启人工审批。主 Agent 委派后，子代理在独立工作目录运行，完成或需要补充输入时由主动循环汇报。也支持本机 Codex / Claude Code / DeepSeek Harness / Google Antigravity CLI（`agy`）/ 通用 CLI，并可为 CLI 实例单独指定网络代理。
- 🧩 **插件系统**：用插件添加工具、命令或事件源，支持 ZIP / GitHub 安装、隔离运行环境依赖管理与热重载（详见 [插件指南](docs/PLUGINS.md)）
- 📖 **知识库**：支持多知识库与会话绑定，可在 WebUI 上传或在私聊里发给 Bot，支持 txt、md、pdf、doc(x)、csv、xls(x)、ppt(x)，关键词与 Embedding 混合检索（详见 [知识库](docs/KNOWLEDGE.md)）
- 📚 **技能系统**：安装 `.skill` 技能包（WebUI 上传或直接在聊天里发给 Bot），内置 `skill-creator` 与 `shiritai-plugin-dev`，助手可自己编写和改进技能或开发插件（详见 [技能系统](docs/SKILLS.md)）
- 🔌 **MCP 接入**：连接 stdio / Streamable HTTP MCP 服务器，工具统一纳入权限与审批（详见 [MCP 接入](docs/MCP.md)）
- 🌐 **多模型路由与订阅登录**：支持 OpenAI Chat Completions / Responses、OpenAI 订阅 OAuth、Anthropic、Gemini 协议，可设置主备模型和按任务路由，也可接入 Jev 等决策模型
- 🖥️ **WebUI 工作台与桌面端**：提供全新工作台、首次引导向导、多会话 Web Chat（支持文件与工作区）、权限/Shell 隔离管理、配置导入导出、日志与数据看板，并提供 Windows / macOS Electron 桌面客户端
- 🌏 **多语言**：支持简体中文（默认）和英文。WebUI、机器人回复、内置工具与 Skill 均已完成双语支持；可在 WebUI「设置 → 通用」切换界面语言与全局机器人语言（登录页和引导向导也提供界面语言切换），或用 `/lang` 单独切换某个会话

## 快速部署

### 一键部署正式版

选一条适合自己系统的命令即可，无须提前克隆仓库。命令从 `main` 获取安装脚本，脚本按 GitHub Releases 上标为 Latest 的正式标签安装 ShiritaiBot。

**Windows · PowerShell**（已有新版源码也可以双击根目录的 `install.cmd`）

```powershell
irm -UseBasicParsing https://raw.githubusercontent.com/ShiritaiBot-Devs/ShiritaiBot/main/scripts/install.ps1 | iex
```

**macOS / Linux · 直接运行**

```bash
curl -fsSL https://raw.githubusercontent.com/ShiritaiBot-Devs/ShiritaiBot/main/scripts/install.sh | bash
```

这两种方式会准备 Python 和 Node.js、构建 WebUI，并在当前终端启动服务。打开 <http://127.0.0.1:8765>，按终端提示获取登录令牌。

**Linux 服务器 · Docker 后台运行**（需要 Git、curl、flock 和已启动的 Docker Engine，以及支持 `up --wait-timeout` 的 Compose 插件）

```bash
curl -fsSL https://raw.githubusercontent.com/ShiritaiBot-Devs/ShiritaiBot/main/scripts/deploy-docker.sh | bash
```

Docker 会从发行版标签构建镜像，等待健康检查通过后输出访问地址和令牌命令，关闭终端后继续运行。自定义端口、数据目录和更新步骤见[部署指南](scripts/README.md)。Windows 和 macOS 的桌面安装包见 [GitHub Releases](https://github.com/ShiritaiBot-Devs/ShiritaiBot/releases/latest)。

部署后可连接 OneBot、[QQ 官方机器人](docs/QQ-OFFICIAL.md)或[飞书应用机器人](docs/FEISHU.md)。

### 从源码手动部署

需要 Python 3.12+、[uv](https://docs.astral.sh/uv/) 和 Node.js 20.19+。

```bash
git clone https://github.com/ShiritaiBot-Devs/ShiritaiBot.git
cd ShiritaiBot
uv sync
npm --prefix web ci
npm --prefix web run build
uv run shiritaibot run
```

首次启动会根据 Core 锁文件和已安装插件的依赖声明，自动准备 `<home>/runtime/` 下的独立运行环境。仓库的 `.venv` 用于启动和开发，后续在仓库执行 `uv sync` 不会清掉运行环境中的插件依赖。依赖组合变化后按提示重启生效；声明格式、冲突处理和可选依赖见 [插件依赖管理](docs/PLUGINS.md#插件依赖管理)。

启动后，点击终端里 `Uvicorn running on` 后面的完整链接即可自动登录。如果直接访问 <http://127.0.0.1:8765>，需要先在新终端获取令牌：

```bash
uv run shiritaibot token      # 源码启动
shiritaibot token             # 一键安装（macOS / Linux）
```

除 `run` 和 `token` 外，CLI 还提供 `sync`（同步隔离运行环境）、`export-config` / `import-config`（配置导出/导入）与 `doctor`（检查本机可执行环境）。

> 服务默认只监听本机。远程访问建议使用 SSH 端口转发，如果要暴露到公网，请在启动命令后加上 `--allowed-host <域名>`。

通过官网或 GitHub Releases 安装的桌面稳定版会自动检查更新。看到带蓝点的「更新到 v…」后，点击即可下载、校验安装包并安装，新版会自动重启。旧版如果只会打开下载页，请先手动安装一次带有此功能的稳定版。

原生安装或手动 Git 部署时，在 WebUI 点击「检查更新」即可更新并重启（需通过 `shiritaibot run` 启动）。原生安装支持选择发布版本或最新开发版；手动 Git 部署更新到当前分支所跟踪的远程分支最新提交。Git 更新要求工作区干净，包含未跟踪文件在内的本地修改需先提交或移走；有本地独有提交、分支分叉、detached HEAD 或未设置 upstream 时会停止并提示。被 Git 忽略的数据、虚拟环境和独立插件会保留。

两种部署都会构建 WebUI、同步 Python 依赖，并在重启前用新版代码检查当前配置；配置不兼容时取消重启并尝试恢复旧版，具体原因见更新日志。


## 消息发送

> **权限升级提示**　首次升级后，旧版完全放行会重置为高自治。安全和一般操作默认直接允许，敏感和危险操作默认由模型审批。其他预设保持原样。若重新开启完全放行，Bot 可在工作区外操作文件，不受工具禁令、Shell 隔离或逐次审批限制。群内所有能触发 Bot 的成员都会获得这些能力。详见[权限层设计](docs/superpowers/specs/2026-12-07-permission-layer-renovation-design.md#2-权限求值与执行)。

在 WebUI「设置 → 通用 → 消息发送」可以配置 OneBot 长消息折叠，以及 `/help` 的文字、亮色图片或暗色图片样式。图片菜单优先使用系统中文字体，缺少时使用随程序附带的 Noto Sans SC 2.004，可离线渲染。飞书发送图片需要应用开通 `im:resource` 权限。 [字体来源](https://github.com/notofonts/noto-cjk/blob/Sans2.004/Sans/SubsetOTF/SC/NotoSansSC-Regular.otf) · [SIL Open Font License 1.1](src/shiritaibot/agent/fonts/OFL-NotoSansSC.txt)

同页的「`/help` 菜单分区」可设置内置功能分区和已加载插件分区的显示及顺序。文字和图片共用这份设置，仍按发起者的会话权限筛选命令。未配置的分区按默认顺序追加。

## 许可证

本项目使用 [GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0-or-later）开源。

## 参与贡献

欢迎参与ShiritaiBot的开发！

新增面向用户的文字时，请遵循[国际化指南](docs/I18N.md)（英文），以便翻译。

[![贡献者](https://contrib.rocks/image?repo=ShiritaiBot-Devs/ShiritaiBot)](https://github.com/ShiritaiBot-Devs/ShiritaiBot/graphs/contributors)

加入ShiritaiBot Issue反馈群，参与ShiritaiBot的后续工作：1134225815

## Also try...

- [NapNeko/NapcatQQ](https://github.com/NapNeko/NapCatQQ) - 绝赞Onebot QQ协议端接入实现
- [AstrBotDevs/AstrBot](https://github.com/AstrBotDevs/AstrBot) - 经典的可扩展性Bot框架，ShiritaiBot参考了AstrBot的插件API设计
    - [lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory) - 经典的AstrBot记忆层插件

> 应该说2025年3月，在自己的电脑上试着用AstrBot部署自己的Bot，慢慢尝试AstrBot的插件开发是我在开发路上走到现在的起点。
> 
> Astrbot教会了我很多：开源精神，架构设计，社区协作，以及有一个想法就要敢于尝试去实现的勇气。
> 
> —— M42

- [Mai-with-u/MaiBot](https://github.com/Mai-with-u/MaiBot) - 用于构建你的数字生命的Bot框架，ShiritaiBot参考了MaiBot的记忆层设计
- [Einsia/OpenChronicle](https://github.com/Einsia/OpenChronicle) - 开创性的主动记忆设计
- [XCM42-Orion/AutoWater](https://github.com/XCM42-Orion/AutoWater) - 轻量化的整活水群框架，！？轻量化的整整的化量轻？！


