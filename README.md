<div align="center">

<img src="https://shiritaibot.dev/shiritai.webp" width="180" alt="ShiritaiBot" />

# ShiritaiBot

**「知りたい」—— 住在消息平台里的下一代 Proactive Agent 框架**


![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)
![Node.js](https://img.shields.io/badge/Node.js-20.19+-339933?logo=node.js&logoColor=white)
![Adapters](https://img.shields.io/badge/Adapters-OneBot%20V11%20%7C%20QQ%20Official%20%7C%20Feishu-black)
![Status](https://img.shields.io/badge/status-0.8.0--Beta1-orange)
[![License](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)

[官网](https://shiritaibot.dev/) ·
[文档](https://shiritaibot.dev/docs/models) ·
[插件开发](https://shiritaibot.dev/docs/plugins) ·
[问题反馈](https://github.com/ShiritaiBot-Devs/ShiritaiBot/issues)

[English](README.en.md) · **简体中文**

</div>

## 设计理念

### Everywhere Agent（随时随地）

现在的 Agent 省下了大量写代码的时间，人却依旧被绑在电脑前。ShiritaiBot 住在你最熟悉的聊天软件里（QQ、飞书或桌面端），随时随地都能交代工作。它也能接管本机的 Codex / Claude Code，做 Coding Agent 的管理者。

### Proactive Loop（行动在指令之前）

除了与用户对话的 Main Loop，ShiritaiBot 还有基于事件的 Proactive Loop。新事件进入后由判断模型评估重要性：低重要性丢弃，中重要性整理归档，高重要性处理后直接通知你。在你输入 prompt 之前，先期工作已经做完。

### Watch（感知世界变化）

气象预警、金价涨跌、服务器温度、帖子里的新回复，想让 ShiritaiBot 替你盯着什么，说一句话就够了。Watch 用统一的探针观测运行时、本机与开放互联网，再由 Agent 自己写几行判断逻辑过滤变化。风平浪静时不调用模型、不消耗 Token，真正有事发生才来找你。

### Memory（越用越懂你）

聊过的朋友、正在忙的计划、后来改过的安排，ShiritaiBot 都会记住，并持续总结与反思。相处越久，它越贴合你的工作与生活习惯。

### Routine（日程自主管理）

ShiritaiBot 根据记忆与对话自主整理日程、待办和提醒。该做什么了，不用问，它会来告诉你。

### Companion（情感陪伴）

ShiritaiBot 不只是帮你工作的 Agent，也是随时随地陪伴你的情感助手。判断模型把消息分流到 Chat / Work 模式，让擅长陪伴和擅长工作的模型各司其职。

### Tools for Everything（一切皆工具）

尽量少用命令和 WebUI，用自然语言处理尽可能多的工作。能力通过工具、Skill 和插件扩展，ShiritaiBot 也能自己编写技能和插件，实现自我维护与更新。

## 功能一览

- 🔔 **主动性引擎**：事件驱动的「判断 → 分级 → 行动」循环，带免打扰、分级通知与情绪关怀触发
- 👀 **事件监听（Watch）**：用进程、文件、命令、网页、工具、消息、Webhook 和插件探针持续观测，条件满足才通知，未命中时不消耗 Token（详见 [事件监听](https://shiritaibot.dev/docs/watch)）
- 🧠 **复合记忆层**：结构化长期记忆，支持多记忆库隔离、语义检索、证据回溯、冲突确认和主动遗忘（详见 [记忆系统](docs/MEMORY.md)）
- 📅 **日程管理**：待办、日程、课程、提醒和定时任务，可根据对话自动整理
- 💬 **情感陪伴与群聊心流**：自定义人格、独立情绪系统、Chat / Work 模式分流、群聊上下文感知与可选的心流插话，以及表情包自动收集与发送（详见 [表情包系统](docs/MEMES.md)）
- 🎯 **长程任务与上下文预算**：`/goal` 自主多轮推进（步数 / 时间 / Token 预算与独立完成判定）、任务计划与 `/context` Token 预算视图
- 🔍 **网页搜索**：支持 Tavily、SerpAPI、DeepSeek Search 等提供商
- 🤖 **子代理**：内置子代理可单独选择模型、工具和 Skill，在独立工作目录运行，完成或需要补充输入时由主动循环汇报。也支持本机 Codex / Claude Code / DeepSeek Harness / Google Antigravity CLI（`agy`）/ 通用 CLI
- 🧩 **插件系统**：用插件添加工具、命令或事件源，支持 ZIP / GitHub 安装、隔离的依赖管理与热重载（详见 [插件指南](docs/PLUGINS.md)）
- 📖 **知识库**：多知识库与会话绑定，支持 txt、md、pdf、doc(x)、csv、xls(x)、ppt(x)，关键词与 Embedding 混合检索（详见 [知识库](docs/KNOWLEDGE.md)）
- 📚 **技能系统**：安装 `.skill` 技能包，内置 `skill-creator` 与 `shiritai-plugin-dev`，助手可自己编写技能或开发插件（详见 [技能系统](docs/SKILLS.md)）
- 🔌 **MCP 接入**：连接 stdio / Streamable HTTP MCP 服务器，工具统一纳入权限与审批（详见 [MCP 接入](docs/MCP.md)）
- 🌐 **多模型路由与订阅登录**：支持 OpenAI Chat Completions / Responses、OpenAI 订阅 OAuth、Anthropic、Gemini 协议，可设置主备模型和按任务路由，也可接入 Jev 等决策模型
- 🖥️ **WebUI 工作台与桌面端**：引导向导、多会话 Web Chat、权限与 Shell 隔离管理、配置导入导出、日志与数据看板，并提供 Windows / macOS 桌面客户端
- 🌏 **多语言**：WebUI、机器人回复、内置工具与 Skill 支持简体中文和英文，可在「设置 → 通用」全局切换，或用 `/lang` 单独切换某个会话

## 快速部署

### 一键部署正式版

根据运行环境选择一条命令，无须提前克隆仓库。原生安装器和 Docker 镜像都提供正式版。

**Windows · PowerShell**（已有源码也可以双击根目录的 `install.cmd`）

```powershell
irm -UseBasicParsing https://raw.githubusercontent.com/ShiritaiBot-Devs/ShiritaiBot/main/scripts/install.ps1 | iex
```

**macOS / Linux · 直接运行**

```bash
curl -fsSL https://raw.githubusercontent.com/ShiritaiBot-Devs/ShiritaiBot/main/scripts/install.sh | bash
```

这两种方式会准备 Python 和 Node.js、构建 WebUI，并在当前终端启动服务。打开 <http://127.0.0.1:8765>，按终端提示获取登录令牌。

**Docker 后台运行**（Linux AMD64 / ARM64，或 Docker Desktop 的 Linux 容器）

启动 Docker，在 Bash、zsh 或 PowerShell 7 中粘贴下面一行。Docker 会从 [Docker Hub](https://hub.docker.com/r/fallaxaura/shiritaibot) 拉取最新正式版，创建数据卷和容器，自动启动后台并打印登录链接。

```bash
docker create --name shiritaibot --pull=always --init --restart unless-stopped -p 127.0.0.1:8765:8765 -v shiritaibot-data:/data fallaxaura/shiritaibot:latest && docker start shiritaibot && docker exec shiritaibot login-link
```

点击终端打印的链接即可登录后台。链接含管理员令牌，请勿分享。默认仅本机可访问，数据保存在 `shiritaibot-data` 卷中。关闭终端后服务继续运行。再次获取链接可执行 `docker exec shiritaibot login-link`。

[自定义端口和存储](https://shiritaibot.dev/docs/quickstart#docker) · [Docker 更新与回退](https://shiritaibot.dev/docs/docker-update) · [远程访问、NapCat 与 Compose](scripts/README.md#docker-部署) · [Windows 和 macOS 桌面安装包](https://github.com/ShiritaiBot-Devs/ShiritaiBot/releases/latest)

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

启动后，点击终端里 `Uvicorn running on` 后面的完整链接即可自动登录。如果直接访问 <http://127.0.0.1:8765>，需要先在新终端获取令牌：

```bash
uv run shiritaibot token      # 源码启动
shiritaibot token             # 一键安装（macOS / Linux）
```

除 `run` 和 `token` 外，CLI 还提供 `sync`（同步隔离运行环境）、`export-config` / `import-config`（配置导出/导入）与 `doctor`（检查本机可执行环境）。

> 服务默认只监听本机。远程访问建议使用 SSH 端口转发，如果要暴露到公网，请在启动命令后加上 `--allowed-host <域名>`。

### 免打扰与群聊主动回复

在「设置 → 人设与交互 → 情绪主动」中开启免打扰，可在指定时段延后非紧急主动通知。新安装默认关闭，预设时段为 23:30–08:00。加载或导入没有 `quiet_enabled` 的旧配置时，缺失的起止时间按该时段补齐，起止时间不同则开启，相同则关闭。

**升级提醒**　心流与简单插话不受免打扰影响。即使旧配置已开启免打扰，升级后机器人仍可能在夜间主动参与群聊。要停用群聊主动插话，请在「设置 → 人设与交互 → 群聊心流 → 群聊主动回复」中选择「关闭主动回复」。

## 许可证

本项目使用 [GNU Affero General Public License v3.0](LICENSE)（AGPL-3.0-or-later）开源。

## 参与贡献

欢迎参与ShiritaiBot的开发！

<a href="https://github.com/ShiritaiBot-Devs/ShiritaiBot/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=ShiritaiBot-Devs/ShiritaiBot&anon=1" />
</a>

Made with [contrib.rocks](https://contrib.rocks).

加入ShiritaiBot Issue反馈群，参与ShiritaiBot的后续工作：1134225815

## Star History

<a href="https://www.star-history.com/?repos=shiritaibot-devs%2Fshiritaibot&type=date&legend=top-left">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=shiritaibot-devs/shiritaibot&type=date&theme=dark&legend=top-left" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=shiritaibot-devs/shiritaibot&type=date&legend=top-left" />
   <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=shiritaibot-devs/shiritaibot&type=date&legend=top-left" />
 </picture>
</a>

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


