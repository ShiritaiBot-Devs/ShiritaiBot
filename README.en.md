<div align="center">

<img src="https://shiritaibot.dev/shiritai.webp" width="180" alt="ShiritaiBot" />

# ShiritaiBot

**知りたい (*shiritai*, "I want to know"): a next-generation proactive agent framework that lives in your messaging apps**


![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)
![Node.js](https://img.shields.io/badge/Node.js-20.19+-339933?logo=node.js&logoColor=white)
![Adapters](https://img.shields.io/badge/Adapters-OneBot%20V11%20%7C%20QQ%20Official%20%7C%20Feishu-black)
![Status](https://img.shields.io/badge/status-0.8.0--Beta1-orange)
[![License](https://img.shields.io/badge/license-AGPL--3.0-blue)](LICENSE)

[Website](https://shiritaibot.dev/) ·
[Docs](https://shiritaibot.dev/docs/models) ·
[Plugin development](https://shiritaibot.dev/docs/plugins) ·
[Report an issue](https://github.com/ShiritaiBot-Devs/ShiritaiBot/issues)

**English** · [简体中文](README.md)

</div>

> **Language note:** ShiritaiBot uses Simplified Chinese by default. To switch the bot to English, set **Settings → General → Language** [设置 → 通用 → 语言] in the WebUI, or send `/lang en` in a chat. The WebUI has its own language switch under **Settings → General**, on the sign-in page, and in the onboarding wizard. The WebUI, the bot's replies, built-in tools and Skills, and the user guides are all available in English: [plugins](docs/PLUGINS.en.md), [Skills](docs/SKILLS.en.md), [MCP](docs/MCP.en.md), [knowledge base](docs/KNOWLEDGE.en.md), [stickers](docs/MEMES.en.md), [official QQ bot](docs/QQ-OFFICIAL.en.md), and [Feishu / Lark](docs/FEISHU.en.md). The internal design documents (`DESIGN.md`, `MEMORY.md`, `IMPLEMENTATION.md`) are still in Chinese. Menu names in this README match the English WebUI, with the Chinese label in brackets.

## Why ShiritaiBot?

Most AI agents still work like this: you sit down at your computer, type a prompt, wait for the agent, then check the result. Agents save a lot of time, but you are still tied to your desk.

ShiritaiBot takes a different approach. It runs inside the chat apps you already use and works for you in the background, so you can stay productive wherever you are. Four ideas shape the project:

| Principle | What it means |
|---|---|
| **Agent everywhere** | You talk to ShiritaiBot in your everyday messaging app, not in a terminal or a web page. The WebUI is only for setup and monitoring. |
| **Proactive by design** | Alongside the normal conversation loop, an event-driven **Proactive Loop** watches for things that matter to you and acts *before* you ask. |
| **Everything is a tool** | Instead of making you learn commands or click through settings, ShiritaiBot exposes its abilities as tools and Skills. You ask in plain language and it does the work, including maintaining and updating itself. |
| **Grows with you** | ShiritaiBot is meant to be a companion as well as an assistant. It remembers the details you share and gradually adapts to how you work and live. |

## How it works

ShiritaiBot runs two loops side by side:

```
                        ┌──────────── Main Loop ────────────┐
 You ⇄ QQ / Feishu / Web ⇄ Adapter ⇄ Agent (LLM + tools) ⇄ memory, schedule, skills…
                                     ▲
 Event sources ──▶ Proactive Engine ─┘
 (email, GitHub, reminders,    rates each event:
  subagents, plugins…)          low → drop · medium → archive · high → act and notify you
```

- **Main Loop**: your normal back-and-forth conversation with the agent.
- **Proactive Loop**: when an event source (a new email, a reminder coming due, a finished subagent task, …) produces something new, the **Proactive Engine** wakes up and a judge model rates how important it is. Low-importance events are dropped, medium ones are filed away, and high-importance ones are handled and then sent to you.

The goal is simple: by the time you think to ask, ShiritaiBot has already done the groundwork.

### Key terms

| Term | Meaning |
|---|---|
| **OneBot V11** | An open protocol for chat bots, widely used with QQ. You run a protocol client such as [NapCatQQ](https://github.com/NapNeko/NapCatQQ) that signs in to QQ, and ShiritaiBot connects to it. |
| **QQ** | Tencent's messaging app, popular in China. ShiritaiBot can connect through OneBot or through the [official QQ Bot platform](docs/QQ-OFFICIAL.en.md). |
| **Feishu / Lark** | ByteDance's workplace messaging suite (Lark is the international edition). See [Feishu setup](docs/FEISHU.en.md). |
| **Owner** | Each instance serves one person, the owner. Proactive features, scheduling, subagents, and local machine access are for the owner only. |
| **Chat mode / Agent mode** | *Chat* mode is for conversation and allows only basic chat-safe tools (such as time lookup, web search, and optionally knowledge search). *Agent* (Work) mode has full tool access. The owner's private chat uses Agent mode; group chats default to Chat mode. |

## Features

**Personal assistant**

- 🔔 **Proactive engine**: an event-driven *triage → rate → act* cycle with Do Not Disturb hours, configurable notification rules, and emotion-triggered care check-ins.
- 🧠 **Layered memory**: structured long-term memory with multi-profile isolation (personal, shared group, and dedicated Feishu profiles), semantic search, links back to the original evidence, conflict confirmation, and deliberate forgetting.
- 📅 **Scheduling**: to-dos, calendar events, class timetables, reminders, and scheduled tasks, which can be organized automatically from your conversations. Classes don't send reminders or trigger the Proactive Loop by default. Click a date on the monthly calendar to see them in a pop-up.
- 💬 **Companionship & group heartflow**: a highly customizable persona, an independent emotion system, separate Chat and Work modes, awareness of group-chat context, optional unprompted chiming in or Heartflow pacing, and automatic sticker/meme collection and reply injection ([stickers guide](docs/MEMES.en.md)). If the protocol client's process dies, ShiritaiBot can be set to restart it automatically.

**Agent capabilities**

- 🎯 **Long-running goals & token budgets**: `/goal` autonomous multi-turn execution with step, time, token, and continuation budgets plus independent completion judging, plan tracking, and `/context` token usage inspection.
- 🔍 **Web search**: Tavily, SerpAPI, DeepSeek Search, and other providers.
- 🤖 **Subagents**: add built-in ShiritaiBot subagents on the WebUI's **Subagents** page [子代理]. Each one can use any text model, tools, and Skills you've configured, with optional human approval. When the main agent delegates a task, the subagent runs in its own working directory and reports back through the Proactive Loop when it finishes or needs more input. Local Codex, Claude Code, DeepSeek Harness, Google Antigravity CLI (`agy`), and generic CLI tools are also supported, and each CLI instance can use its own network proxy.
- 📖 **Knowledge base**: multiple isolated libraries with per-session bindings. Upload files in the WebUI or send them to the bot in a private chat. Supports txt, md, pdf, doc(x), csv, xls(x), and ppt(x), with hybrid keyword and embedding search ([knowledge base guide](docs/KNOWLEDGE.en.md)).
- 🌐 **Multi-model routing & OAuth**: supports the OpenAI Chat Completions and Responses APIs, OpenAI subscription OAuth, Anthropic, and Gemini. Set primary and fallback models, route different tasks to different models, and plug in lightweight decision models such as Jev.

**Extensibility**

- 🧩 **Plugins**: add new tools, commands, or event sources. Install from a ZIP file or GitHub, with isolated runtime dependency management and hot reload ([plugins guide](docs/PLUGINS.en.md)).
- 📚 **Skills**: install `.skill` packages by uploading them in the WebUI or sending them in chat. Built-in `skill-creator` and `shiritai-plugin-dev` let the assistant write and improve its own Skills or build plugins ([Skills guide](docs/SKILLS.en.md)).
- 🔌 **MCP**: connect stdio or Streamable HTTP MCP servers. Their tools follow the same permission and approval rules as built-in tools ([MCP guide](docs/MCP.en.md)).

**Management**

- 🖥️ **WebUI workspace & Desktop app**: modern workspace UI, onboarding wizard, multi-session Web Chat with file attachments and workspaces, permission & Shell workspace isolation settings, config export/import, logs, and usage dashboards — plus Electron desktop installers for Windows and macOS.
- 🌏 **Languages**: Simplified Chinese (the default) and English. The WebUI, bot replies, built-in tools, and Skills are all translated. Set the bot's global language and WebUI language under **Settings → General** [设置 → 通用] (or on the sign-in page / onboarding wizard), and switch a single chat with `/lang`.

## Quick start

### One-click stable release install

Run one command for your platform from any directory. Both the native installers and the Docker image provide a stable release.

**Windows · PowerShell** (in a current source checkout, you can also double-click `install.cmd`)

```powershell
irm -UseBasicParsing https://raw.githubusercontent.com/ShiritaiBot-Devs/ShiritaiBot/main/scripts/install.ps1 | iex
```

**macOS / Linux · Native install**

```bash
curl -fsSL https://raw.githubusercontent.com/ShiritaiBot-Devs/ShiritaiBot/main/scripts/install.sh | bash
```

Both installers prepare Python and Node.js, build the WebUI, and start the service in the current terminal. Open <http://127.0.0.1:8765> and use the token command printed by the installer to sign in.

**Docker in the background** (Linux AMD64 / ARM64 or Docker Desktop with Linux containers)

Start Docker and paste this one line into Bash, zsh or PowerShell 7. Docker pulls the latest stable image from [Docker Hub](https://hub.docker.com/r/fallaxaura/shiritaibot), creates the volume and container, starts the WebUI and prints a sign-in link.

```bash
docker create --name shiritaibot --pull=always --init --restart unless-stopped -p 127.0.0.1:8765:8765 -v shiritaibot-data:/data fallaxaura/shiritaibot:latest && docker start shiritaibot && docker exec shiritaibot login-link
```

Open the link printed in the terminal to sign in. Keep it private because it includes the admin token. The WebUI is local to the Docker host by default. The service keeps running after the terminal closes and stores your data in the `shiritaibot-data` volume. To see the link again, run `docker exec shiritaibot login-link`.

[Customize the port and storage](https://shiritaibot.dev/en/docs/quickstart#docker) · [Docker updates and rollback](https://shiritaibot.dev/en/docs/docker-update) · [Remote access, NapCat and Compose](scripts/README.en.md#docker-deployment) · [Windows and macOS desktop installers](https://github.com/ShiritaiBot-Devs/ShiritaiBot/releases/latest)

### Manual install from source

You'll need Python 3.12+, [uv](https://docs.astral.sh/uv/), and Node.js 20.19+.

```bash
git clone https://github.com/ShiritaiBot-Devs/ShiritaiBot.git
cd ShiritaiBot
uv sync
npm --prefix web ci
npm --prefix web run build
uv run shiritaibot run
```

On first launch, ShiritaiBot builds an isolated runtime environment under `<home>/runtime/`, based on the Core lock file and the dependencies declared by your installed plugins. The repository's `.venv` is only for starting and developing the app, so running `uv sync` in the repo later won't remove plugin dependencies from the runtime environment. If the set of dependencies changes, restart when prompted. For the declaration format, conflict handling, and optional dependencies, see [Plugin dependency management](docs/PLUGINS.en.md#managing-plugin-dependencies).

### Connect a chat platform

Once it's running, connect ShiritaiBot to OneBot (QQ), the [official QQ Bot platform](docs/QQ-OFFICIAL.en.md), or a [Feishu / Lark app bot](docs/FEISHU.en.md).

### Sign in to the WebUI

In the terminal output, click the full link after `Uvicorn running on` to sign in automatically. If you open <http://127.0.0.1:8765> directly instead, get a token from a new terminal first:

```bash
uv run shiritaibot token      # if you run from source
```

```bash
shiritaibot token             # if you used the one-click install (macOS / Linux)
```

Besides `run` and `token`, the CLI also provides `sync` (prepare the isolated runtime environment), `export-config` / `import-config`, and `doctor` (check local helper executables).

> By default, the server only listens on localhost. For remote access, SSH port forwarding is recommended. To expose it under a public domain, add `--allowed-host <domain>` to the start command.

### Updating

For Docker, [pull the image, back up the data and recreate the container](https://shiritaibot.dev/en/docs/docker-update). A restart keeps the original image.

Desktop stable releases installed from the website or GitHub Releases check for updates automatically. Open **Settings → System** and click **Update to v…** when a new version is available to download and verify the installer, install it, and restart. If your installed version still opens a download page, manually install a stable release that includes the updater once.

For native and manual Git installs, go to **Settings → System → Check for updates** in the WebUI to update and restart. This requires starting ShiritaiBot with `shiritaibot run`.

- **Native one-click installs** let you choose a release version or the latest development build.
- **Manual Git installs** update to the latest commit on the remote branch your current branch tracks. Your working tree must be clean, so commit or move any local changes first, including untracked files. The update stops with an explanation if you have local-only commits, a diverged branch, a detached HEAD, or no upstream branch. Git-ignored data, virtual environments, and standalone plugins are kept.

Both methods rebuild the WebUI, sync Python dependencies, and check your current configuration against the new code before restarting. If the configuration isn't compatible, the restart is cancelled and ShiritaiBot tries to roll back to the previous version. The update log explains why.

### Do Not Disturb and group chats

Under **Settings → Persona and interaction → Initiative**, enable **Do Not Disturb** to delay non-urgent proactive notifications during quiet hours. New installations start with it off and the times set to 23:30–08:00. When loading or importing older settings without `quiet_enabled`, ShiritaiBot fills in missing times from that window. Different start and end times enable Do Not Disturb. Matching times disable it.

**Upgrading?** Do Not Disturb doesn't affect Heartflow or Simple mode. The bot may still speak up in group chats at night even if Do Not Disturb was enabled in your old settings. To stop unprompted group replies, go to **Settings → Persona and interaction → Groups** and set **Joining group conversations** to **Off**.

## Message delivery and the `/help` menu

Under **Settings → General → Message Sending** [设置 → 通用 → 消息发送] in the WebUI, you can:

- **Fold long messages** on OneBot.
- **Choose the `/help` style**: plain text, a light image, or a dark image. Image menus use a system CJK font when one is installed, and otherwise fall back to the bundled Noto Sans SC 2.004, so they render fully offline. To send images on Feishu, the app needs the `im:resource` permission. ([Font source](https://github.com/notofonts/noto-cjk/blob/Sans2.004/Sans/SubsetOTF/SC/NotoSansSC-Regular.otf) · [SIL Open Font License 1.1](src/shiritaibot/agent/fonts/OFL-NotoSansSC.txt))
- **Arrange the `/help` menu sections** [`/help` 菜单分区]: show, hide, and reorder the built-in sections and the sections added by loaded plugins. The text and image menus share this setting, and commands are still filtered by the permissions of whoever opens the menu. Any section you haven't configured is added at the end in its default order.

## License

ShiritaiBot is open source under the [GNU Affero General Public License v3.0](LICENSE) (AGPL-3.0-or-later).

## Contributing

Contributions are welcome!

When you add text that users will read, follow the [internationalization guide](docs/I18N.md) so it can be translated.

<a href="https://github.com/ShiritaiBot-Devs/ShiritaiBot/graphs/contributors">
  <img src="https://contrib.rocks/image?repo=ShiritaiBot-Devs/ShiritaiBot&anon=1" />
</a>

Made with [contrib.rocks](https://contrib.rocks).

To help shape what comes next, join the ShiritaiBot feedback group on QQ: **1134225815**.

## Star History

<a href="https://www.star-history.com/?repos=shiritaibot-devs%2Fshiritaibot&type=date&legend=bottom-right">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=shiritaibot-devs/shiritaibot&type=date&theme=dark&legend=bottom-right" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=shiritaibot-devs/shiritaibot&type=date&legend=bottom-right" />
   <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=shiritaibot-devs/shiritaibot&type=date&legend=bottom-right" />
 </picture>
</a>

## Acknowledgements and related projects

- [NapNeko/NapCatQQ](https://github.com/NapNeko/NapCatQQ): an excellent OneBot protocol client for QQ.
- [AstrBotDevs/AstrBot](https://github.com/AstrBotDevs/AstrBot): a classic, highly extensible bot framework. ShiritaiBot's plugin API is modeled on AstrBot's.
    - [lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory](https://github.com/lxfight-s-Astrbot-Plugins/astrbot_plugin_livingmemory): a well-known memory-layer plugin for AstrBot.

> In March 2025, I tried deploying my own bot with AstrBot on my own computer, and slowly started writing AstrBot plugins. Looking back, that was where my journey as a developer began.
>
> AstrBot taught me a lot: the spirit of open source, architecture design, community collaboration, and the courage to try building an idea as soon as you have one.
>
> — M42

- [Mai-with-u/MaiBot](https://github.com/Mai-with-u/MaiBot): a bot framework for building your own digital companion. ShiritaiBot's memory layer draws on MaiBot's design.
- [Einsia/OpenChronicle](https://github.com/Einsia/OpenChronicle): a pioneering proactive-memory design.
- [XCM42-Orion/AutoWater](https://github.com/XCM42-Orion/AutoWater): a lightweight framework for goofing around in group chats. !?Lightweight thgiewthgiL?!
