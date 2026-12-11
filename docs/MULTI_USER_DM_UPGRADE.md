# ShiritaiBot 私聊多用户体验与架构优化方案

> **状态**：设计提案（面向下一大版本）  
> **适用范围**：同一 ShiritaiBot 实例通过协议端（OneBot V11 / QQ 官方机器人 / 飞书等）同时服务多个私聊（DM）用户的场景  
> **基线版本**：`v0.6.0`（文中代码定位均基于当前代码库实测）

---

## 1. 背景与核心问题总览

ShiritaiBot 早期定位为「单主人（Single-Owner）个人 Agent 框架」（参见 [DESIGN.md](DESIGN.md) 第 0 节）。随着版本演进，越来越多部署者希望将同一个 ShiritaiBot 实例的 QQ / 飞书协议端开放给身边的朋友、团队成员或社区用户在私聊中使用。

对当前 `v0.6.0` 全量代码库扫描后，发现阻碍多用户私聊体验的根本原因并不是零散的 bug，而是**四个底层单主人假设**贯穿了整个系统：

1. **标识耦合**：`Context.session: str`（如 `private:qq:12345`）同时充当了**投递地址、对话线程、策略/记忆键和工作区目录**，导致「一个用户 = 一个会话」，无法支持单用户多会话，也无法在用户维度统一管理权限、记忆、配额与用量。
2. **权限二元化**：角色与审批只有 `Owner` 与非 `Owner` 两个极端，缺乏「系统/宿主机边界（Owner 控制）」与「用户工作区边界（用户自审批）」的分层，导致大量个人自助命令被硬编码锁死给主人，且非主人私聊一旦开启 Agent 模式，工具审批还要跑到主人窗口弹菜单。
3. **隔离简陋且路径割裂**：Shell 隔离仅依赖 Linux `bubblewrap`（Windows / macOS / 默认 Docker 均不可用，且默认关闭、共享宿主机网络 `--share-net`）；同时入站媒体、下载文件、遗留文件目录与子代理工作区路径四处分散，导致文件下载后沙箱/读取工具无法直接使用。
4. **多处隐式单主人假设与安全越权隐患**：扫描中发现多处**高危安全漏洞**（如非主人 Agent 私聊可修改全局 Skills 实现跨用户提示词注入、可无审批读取主人网络学堂/飞书/默认知识库/MCP 数据、永久授权路径合成 `owner=True` 导致静默提权、子代理输出写回主人记忆库等）。

### 全景问题矩阵

| 维度 | 核心痛点与已发现的关键缺陷 | 严重度 |
|---|---|---|
| **安全红线（P0）** | `skill_*`、`thu_learn`、`feishu_query`、`mcp`、`subagent_*` 缺少 `owner_private` 隔离；`knowledge.library_for()` 默认回退主人 `"default"` 知识库；`auth/__init__.py` 授权路径合成 `owner=True` 静默提权；非主人子代理结果泄漏到主人记忆库 | **严重** |
| **用户与会话模型** | 无 `User`/`Channel`/`Thread` 分层；1 用户 = 1 会话硬编码在正则、投递、存储、WebUI；飞书适配器结构性禁止所有非主人私聊 | **高** |
| **命令权限体系** | `/lang`、`/persona`、`/model` 硬编码主人专属；`/help`、`/tools`、`/models` 向非主人暴露不可用命令与内部配置；缺少多会话管理命令 | **高** |
| **工作区与沙箱** | `shell_workspace_isolation` 默认关闭；仅支持 Linux `bwrap`；`--share-net` 暴露本机 `127.0.0.1` 服务；`qq_file_download` 无扩展名导致 `file_read` 误判 PDF/Office 为二进制；入站图片在 `data/media` 沙箱不可见；子代理与主会话工作区割裂 | **高** |
| **审批流与信任边界** | 非主人审批强制路由给主人且菜单不显示触发用户；用户无等待提示；飞书非主人无 IM 审批菜单；无法对本工作区操作自审批 | **高** |
| **记忆 / 知识库 / 情绪** | 非主人无法拥有 `personal` 记忆库与短时摘要；`memory_search/get` 在非主人私聊存在逻辑 Bug 被误拒；共享记忆库注入主人名；`history_query` 锁死主人；`meme_save` 允许非主人污染全局表情库 | **中-高** |
| **日程 / 监听 / 主动引擎 / 提示词** | 日程/提醒按 `session` 而非 `user` 绑定，且受主人全局时区和免打扰控制；`watch` 锁死主人；多处提示词硬编码「主人」；`routine_context` 丢失用户昵称 | **中** |
| **配额 / 限流 / 并发公平** | 无按用户 Token/费用预算与消息限流；全局 `Semaphore(4)` 在重试睡眠期持续占位，单用户可饿死主人与其他用户 | **高** |
| **插件 / MCP / WebUI** | 插件仅全局单实例与全局锁，`github` 环境变量污染所有会话；WebUI 无「用户」视角、无私聊昵称解析、策略写入 `config.toml` 难以扩展 | **中** |

---

## 2. 总体目标架构

本方案的核心思想是从「以单主人会话为中心」演进为 **「三层身份解耦 + 分级用户模板 + 双边界信任模型 + 插件化沙箱」**。

```mermaid
flowchart TD
    subgraph Ingress["协议接入层 (OneBot / QQ Official / Feishu / WebUI)"]
        A1["Inbound Message\n(adapter_id, platform_user_id)"]
    end

    subgraph Identity["三层身份与路由层"]
        U["User / Principal (user:&lt;ulid&gt;)\n角色档位 · 配额 · 个人记忆库 · 知识库 · 时区/语言 · 工作区根"]
        C["Channel / ChatRef (private:&lt;adapter&gt;:&lt;uid&gt;)\n投递地址 · active_session_id 指针 · 接入策略"]
        S["Session / Thread (sess:&lt;ulid&gt;)\n独立上下文 · 独立历史 · 独立 Actor · 临时人设/模型 · 子目录"]
    end

    subgraph Security["双边界权限与沙箱层"]
        B1["系统/宿主机边界 (Owner 控制)\n用户档位能力上限 · 工具白名单 · 配额/限流 · 宿主机隔离"]
        B2["用户工作区边界 (User 自审批)\n本工作区写/删 · 本私聊发文件 · 个人日程/记忆修改"]
        SB["Pluggable Sandbox Backend\nDocker/Podman | Hardened bwrap | macOS Seatbelt | Builtin FS Tools"]
    end

    A1 --> C
    C -->|"映射/自动建档"| U
    C -->|"解析 active_session_id"| S
    U -->|"继承默认策略与配额"| S
    S --> B1
    B1 --> B2
    B2 --> SB
```

### 设计原则

1. **安全默认（Secure by Default）**：任何面向多用户的能力（工具、知识库、记忆库、MCP、Skills、Shell）必须默认最小权限与强隔离，绝不默认回退到主人的私有资源。
2. **向后兼容（Owner 无感升级）**：单主人部署场景开箱行为与现有体验保持一致；现有 `private:<adapter>:<user>` 数据可平滑迁移为用户的默认主会话。
3. **关注点分离**：
   - `config.toml` 只保存静态配置与**用户档位模板（User Tiers）**；
   - 运行时动态状态（用户档案、会话列表、活跃会话指针、逐用户/逐会话覆盖策略、授权租期、配额消耗）统一落入 SQLite。
4. **跨平台可用**：工作区隔离与文件流转不强绑定 Linux `bwrap`，在 Linux / macOS / Windows / Docker 下均有清晰的隔离等级与降级路径。

---

## 3. P0：必须优先修复的多用户安全红线

在开放任何多用户 Agent 能力之前，以下经代码实测确认的安全漏洞必须作为 **Phase 0** 优先修复：

| # | 漏洞位置 | 现象与危害 | 修复方案 |
|---|---|---|---|
| **S1** | `src/shiritaibot/auth/__init__.py:1047, 1093, 1131, 1203, 1264, 1297` | `grant_permanent()` / `grant_quick()` / `approve_with_grant()` 等路径对任意目标 `session` 构造了合成的 `Context(session, "owner", "agent", owner=True)`。当非主人私聊尚未在 `policy.sessions` 建项时，授权单个工具会直接克隆 `owner_default` 并落盘，**将 Chat 模式非主人私聊静默提权为主人级 Agent 模式**。 | 删除合成 `owner=True` 逻辑，改为通过 `settings.is_owner_session(session)` 或目标用户的真实角色解析默认策略基线。 |
| **S2** | `src/shiritaibot/skill/tools.py:85-166`、`skill/__init__.py:173-188, 310-313` | 7 个 `skill_*` 工具全部为 `visibility="any"` 且无 `ctx.owner` 校验。默认风险策略下，非主人 Agent 私聊可免审调用 `skill_write`/`skill_update` 覆盖内置技能，并注入所有会话（含主人私聊与主动循环）的系统提示词，构成**跨用户持久化提示词注入与提权**。 | 全局技能写/改/装/删/打包工具强制 `visibility="owner_private"`；`skill_read` 不返回宿主机绝对路径；后续支持用户私有技能目录 `workspaces/users/<uid>/skills/`。 |
| **S3** | `src/shiritaibot/learn/__init__.py:47-105, 144-152`、`plugin/feishu/main.py:11-58` | `OneLearnPlugin` 的 `learn_query`（`safe`）和 `learn_download`（`normal`）以及飞书插件的 `feishu_query` 均为 `visibility="any"` 且无 `ctx.owner` 校验，非主人 Agent 私聊可免审读取主人课表、作业、公告、文件与飞书数据。 | 单主人凭据插件的所有工具强制声明 `visibility="owner_private"` 并在 handler 内校验 `ctx.owner`；同时补齐 `plugin/feishu/main.py` 缺失的 `risk` 参数。 |
| **S4** | `src/shiritaibot/mcp/__init__.py:167-215`、`config/__init__.py:530` | MCP 工具默认 `visibility="any"` 且使用主人全局 Vault 凭据与共享 `Mcp-Session-Id`，在 `sensitive="auto"` 下可被非主人触发。 | `McpServerConfig` 新增 `audience: Literal["owner_only", "all_agent"] = "owner_only"`，默认仅主人可见；仅显式标记为无状态/公共服务的 MCP 允许开放给非主人。 |
| **S5** | `src/shiritaibot/config/__init__.py:726-728`、`knowledge/tools.py:22-29` | `KnowledgeConfig.library_for(session)` 在 `knowledge.enabled=True` 且未显式配置时默认返回 `"default"`（主人知识库），导致非主人 Agent 私聊自动拥有主人知识库读权限。 | 非主人会话在未显式绑定知识库时，默认返回 `None`（或该用户专属 `user:<uid>` 知识库），禁止隐式回退到主人 `"default"`。 |
| **S6** | `src/shiritaibot/tools/builtin.py:537-610`、`subagent/__init__.py:357-382, 669-677` | `subagent_*` 工具全为 `visibility="any"`；`subagent_instances` 暴露主人本机 CLI 子代理配置与 `add_dirs`；CLI 子代理执行时忽略 `shell_workspace_isolation` 且继承宿主机环境变量与 `~/.claude` 等凭据。 | CLI 子代理工具与 `subagent_instances`（含 CLI 项）强制 `owner_private`；非主人仅在明确授权时允许派生受沙箱约束的原生子代理（`native`）。 |
| **S7** | `src/shiritaibot/proactive/__init__.py:807` | `ProactiveEngine.finish()` 仅检查 `not scheduled or session == "owner"`，由于子代理事件 `scheduled=False`，**非主人私聊派生的子代理结果会被写入主人的默认长期记忆库**。 | 改为检查 `is_owner_session(session)` 或按 `user_id` 路由到对应用户的记忆提取器。 |
| **S8** | `src/shiritaibot/plugin/github/main.py:329-340`、`plugin/core/__init__.py:164-188` | `github` 插件的 `set_process_env`（主人 `GIT_AUTHOR_*`）、`add_shell_filter`、`add_subagent_note` 全局生效，污染所有非主人会话的 Shell 与子代理。 | `child_env(ctx)` / `filter_shell(ctx, cmd)` / `subagent_notes(ctx)` 改为接收 `ctx`，单主人插件仅对 `ctx.owner` 注入。 |
| **S9** | `src/shiritaibot/meme/tools.py:18-59, 90-106` | `meme_save` 标记 `chat=True` 且无 `ctx.owner` 检查，任何非主人私聊/群成员均可向主人全局表情库写入图片并挤占配额。 | 默认仅主人可写全局表情库（或新增 `meme.allow_non_owner_save = false` 配置），非主人仅允许读取发送。 |

---

## 4. 核心架构一：用户与会话解耦及私聊多会话

### 4.1 现状问题定位

当前代码中 `session: str` 同时承担了四个职责：
- **投递地址解析**：`AdapterHub.flush()`（`adapters/onebot11.py:1270`）直接按 `scope.split(":", 2)` 提取 `target` 并转 `int(target)`（`1330`）；QQ 官方（`1301, 1460`）与飞书（`adapters/feishu.py:282-311`）同样直接从 `session` 字符串末尾截断 `open_id`/`openid`。
- **格式校验硬编码**：`MAIN_SESSION`（`config/__init__.py:65-67`）禁止第三段包含冒号，`FEISHU_SESSION`（`45-48`）和 `QQ_OFFICIAL_SESSION`（`68-70`）用 `fullmatch` 拒绝任何后缀；前端 `web/src/lib/sessions.ts:5-9, 128-147` 也有相同假设。
- **WebUI 独占多会话表**：`web_chat` 表（`store/migrations/005.sql`）和 `Store.web_chats()`（`store/__init__.py:465-533`）只服务 `web:*`，IM 私聊没有对应的会话表与活跃会话指针。
- **`/new` 语义受限**：`Store.reset_history()`（`store/__init__.py:441-452`）仅递增 `session_epoch`，旧会话无法切回，用户不能同时维护多个话题（例如「写代码」「改论文」「日常闲聊」）。
- **协议端接入割裂**：
  - OneBot 隐式放行所有 QQ 好友（且 `friend_ids()` 存在 300s 缓存延迟，`onebot11.py:310-320`）；
  - QQ 官方仅手动白名单 `friends`，收到 `FRIEND_ADD` 不自动启用（`onebot11.py:726-768`）；
  - 飞书在 `Feishu.accept()`（`adapters/feishu.py:125-129`）和 `can_deliver()`（`290`）硬编码丢弃所有非 `owner_id` 的私聊消息，结构上完全不支持多用户。

### 4.2 目标数据模型

引入三个清晰解耦的一等公民概念：

```python
# 1. User（用户主体，跨会话持久化）
UserId = NewType("UserId", str)        # "owner" | "u_<ulid>"

# 2. ChannelRef（投递通道 / 聊天窗口）
#    "private:<adapter>:<platform_user_id>" | "group:<adapter>:<group_id>" | "web:owner"
ChannelRef = NewType("ChannelRef", str)

# 3. SessionId（对话线程 / 上下文容器）
#    - WebUI / IM 私聊多会话: "dm:<adapter>:<platform_user_id>#<thread_id>" 或 "sess:<ulid>"
#    - 兼容旧主会话: 原 "private:<adapter>:<user>" 视作该通道的默认主线程（thread_id="default"）
#    - 群聊: "group:<adapter>:<group_id>"（保持一群一会话）
SessionId = NewType("SessionId", str)
```

> **为什么推荐 `sess:<ulid>`（或 `private:<adapter>:<user>` 兼容 + 独立元数据表）而非拼接超长字符串？**  
> 在 `Context` 和 `outbox` 表中显式新增 `user_id` 与 `channel_ref` 字段后，`session_id` 不再需要靠字符串切分反推 `adapter` 与 `target`。旧的 `private:<adapter>:<user>` 自动作为用户的首个默认会话保留（零数据迁移成本），新建会话使用 `sess:<ulid>` 并记录 `channel_ref = private:<adapter>:<user>`。

### 4.3 SQLite 新增/扩展表设计

```sql
-- 1. 用户表：集中管理多用户属性、档位、偏好与绑定资源
CREATE TABLE users (
    id              TEXT PRIMARY KEY,          -- 'owner' 或 'u_<ulid>'
    display_name    TEXT NOT NULL DEFAULT '',
    tier            TEXT NOT NULL DEFAULT 'standard', -- owner | trusted | standard | guest | blocked
    locale          TEXT NOT NULL DEFAULT '',  -- 用户级默认语言
    timezone        TEXT NOT NULL DEFAULT '',  -- 用户级默认时区
    default_persona TEXT NOT NULL DEFAULT '',
    memory_profile  TEXT NOT NULL DEFAULT '',  -- 如 'user:u_xxx'
    knowledge_lib   TEXT NOT NULL DEFAULT '',  -- 如 'user:u_xxx' 或 'disabled'
    quota_override  TEXT NOT NULL DEFAULT '{}',-- JSON: 覆盖档位配额
    created         INTEGER NOT NULL,
    updated         INTEGER NOT NULL
);

-- 2. 平台账号绑定表：支持单用户绑定多个协议端（例如 QQ + 飞书共享同一 User）
CREATE TABLE user_identities (
    adapter_id       TEXT NOT NULL,
    platform         TEXT NOT NULL,            -- onebot11 | qq_official | feishu | web
    platform_user_id TEXT NOT NULL,
    user_id          TEXT NOT NULL REFERENCES users(id),
    channel_ref      TEXT NOT NULL UNIQUE,     -- 'private:<adapter>:<platform_user_id>'
    active_session   TEXT NOT NULL DEFAULT '', -- 当前私聊窗口指向的活跃 session_id
    nickname_cache   TEXT NOT NULL DEFAULT '', -- 定时/入站刷新的平台昵称
    last_seen        INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (adapter_id, platform_user_id)
);

-- 3. 统一会话表（取代仅限 WebUI 的 web_chat 表，统一管理 Web 与 IM 私聊多会话）
CREATE TABLE chat_sessions (
    id              TEXT PRIMARY KEY,          -- 'web:*' | 'private:*' (默认会话) | 'sess:<ulid>'
    user_id         TEXT NOT NULL REFERENCES users(id),
    channel_ref     TEXT NOT NULL,             -- 归属投递通道
    title           TEXT NOT NULL DEFAULT '',
    pinned          INTEGER NOT NULL DEFAULT 0,
    archived        INTEGER NOT NULL DEFAULT 0,
    deleted         INTEGER NOT NULL DEFAULT 0,
    workspace_path  TEXT NOT NULL DEFAULT '',  -- 可选自定义工作目录（仅 Owner/WebUI）
    last_message_at INTEGER NOT NULL DEFAULT 0,
    created         INTEGER NOT NULL,
    updated         INTEGER NOT NULL
);
CREATE INDEX idx_chat_sessions_channel ON chat_sessions(channel_ref, deleted, archived, last_message_at DESC);
CREATE INDEX idx_chat_sessions_user ON chat_sessions(user_id, deleted, last_message_at DESC);
```

同时，在 `Context`（`core/__init__.py`）和 `outbox` 记录中明确区分字段：
- `ctx.user_id: str`：归属用户（`owner` 或 `u_<ulid>`）
- `ctx.user_tier: str`：用户档位（`owner` / `trusted` / `standard` / `guest`）
- `ctx.channel_ref: str`：投递地址（`private:<adapter>:<uid>` / `group:...` / `web:...`）
- `ctx.session: str`：当前对话线程 ID（`sess:<ulid>` / 兼容 `private:...`）

### 4.4 私聊多会话交互体验设计

参考终端/IM 最佳交互实践，让用户在 QQ/飞书里用极简命令管理多个并行会话：

| 命令 | 行为 | 示例 |
|---|---|---|
| `/new [标题]` | **创建并切换到新会话**（不再覆盖旧会话历史！），可选自动在首轮对话后由轻量模型生成简短标题 | `/new 物理作业` |
| `/sessions`（别名 `/s`） | 列出当前用户的所有未归档会话（编号、标题、活跃标记 `*`、最近活跃时间、消息数/上下文占比） | `/sessions` |
| `/switch <编号\|标题片段>`（别名 `/sw`） | 切换当前私聊窗口的 `active_session` 指针；原会话如有正在运行的后台任务/子代理继续执行，完成后通知自动带 `[会话标题]` 前缀 | `/sw 2` 或 `/sw 物理` |
| `/rename <新标题>` | 重命名当前会话 | `/rename 毕设代码` |
| `/clear`（别名 `/reset`） | 清空**当前**会话的上下文窗口（保留会话本身与编号，等价于原 `/new` 的 epoch 重置） | `/clear` |
| `/archive [编号]` / `/delete <编号>` | 归档或软删除指定会话（保护最后一个活跃会话） | `/archive 3` |

**跨会话通知与防错乱机制**：
- 当用户在会话 B 聊天时，会话 A 的长程任务（`/goal`、子代理、定时任务）完成后推送消息到 `channel_ref`，消息自动附带来源前缀（如 `📌 [物理作业] 子代理已完成...`），避免上下文混淆。
- 支持引用回复路由（可选增强）：若用户引用（Reply）了机器人早先在会话 A 发出的消息，可提示或按配置直接定位到对应会话上下文。

### 4.5 统一协议端私聊接入策略（含飞书多用户解禁）

为 OneBot、QQ 官方、飞书统一 `dm_access` 接入策略（替代当前各协议端各自为政的硬编码）：

```toml
[adapters.dm_access]
mode = "friends"              # owner_only | allowlist | friends | open
default_tier = "standard"     # 新接入私聊用户的默认档位
auto_enable_new_friends = true # QQ 官方 FRIEND_ADD / OneBot 通过好友后立即生效（同步失效好友缓存）
reject_reply = "当前机器人仅对授权用户开放，请联系管理员开通（你的 ID：{user_id}）。" # 留空则静默忽略，支持限频防刷
welcome_message = ""          # 首次私聊自动发送欢迎语与可用能力简介
```

**飞书适配器多用户改造要点**（`src/shiritaibot/adapters/feishu.py` & `config/__init__.py`）：
- 移除 `Feishu.accept()`（`125-129`）、`active_feishu_session()`（`1388-1389`）、`feishu_context_valid()`（`1404`）和 `Feishu.can_deliver()`（`290`）中对 `sender_id == owner_id` 的硬编码限制；
- 按统一 `dm_access` 策略（`owner_only` / `allowlist` / `open`）判断放行，非主人私聊同样创建 `user_identities` 并走对应 `tier` 的策略；
- 同步修复 `MessageEvent.is_owner` 在飞书中错误写成 `not group`（`feishu.py:268`）的问题，改为 `sender_id == cfg.owner_id`；
- 补齐飞书入站文件/图片消息解析（当前仅接受 `text` 与 `merge_forward`，`feishu.py:118`）。

---

## 5. 核心架构二：斜杠命令权限分级与自助体验

### 5.1 现状审计结论

扫描 `src/shiritaibot/agent/commands.py` 全部 22 个内置命令后，发现三个突出问题：
1. **过度限制**：`/lang <code|auto>`、`/persona <id>` 只写当前会话的 SQLite 记录，无安全风险，却被 `not ctx.owner` 锁死（`commands.py:169-175`）；`/model <id>` 一刀切禁止非主人切换，哪怕管理员愿意提供几个平价模型供用户选择。
2. **显示与执行割裂**：`/help` 向非主人私聊展示了 `/mode`、`/model`、`/persona`、`/lang`、`/tools`、`/permissions`、`/goal`，但用户实际调用时大多直接报「仅主人可用」或「仅 Agent 模式可用」。
3. **信息泄漏**：`/tools`（`commands.py:321-342`）允许非主人私聊展开查看所有已注册工具、插件与 MCP 服务器及风险策略；`/models` 与 `/status` 暴露内部 Provider ID 与原始 `session` 字符串。

### 5.2 四级命令权限模型

将命令权限从二元（`owner` / `everyone`）重构为**声明式能力矩阵**：

| 级别 | 说明 | 适用命令 |
|---|---|---|
| **`public`** | 任何可对话用户可用（含群聊与私聊） | `/help`, `/id`, `/status`（非主人隐藏内部 provider/session 细节）, `/context`, `/stop`（仅限取消本人触发的 Turn） |
| **`dm_self`** | 所有私聊用户可管理自己的会话与基础偏好（群聊仍受限） | `/new`, `/sessions`, `/switch`, `/rename`, `/clear`, `/archive`, `/compact`, `/lang`, `/persona`（仅限 `public_personas` 列表）, `/memory`（仅查本人记忆库，开启个人记忆时可见）, `/tasks`（仅查本人会话的子代理任务） |
| **`dm_tier_gated`** | 由用户档位（Tier）决定是否开放，并受档位白名单约束 | `/model`（仅可切换至 `tier.allowed_models` 内模型，`/models` 也仅列出该子集）, `/goal`（仅当会话为 `agent` 模式且档位允许）, `/approve` / `/deny` / `/grants`（仅审批/管理**本人工作区边界**的请求与租期） |
| **`owner_admin`** | 仅主人（或 WebUI 管理员）可执行，涉及提权与系统配置 | `/mode`, `/tools`（查看完整系统策略与修改权限）, `/permissions`, 跨会话审批与全局 `/grants` |

### 5.3 `/help` 与插件命令同步优化

- **按有效能力过滤 `/help`**：`visible_builtin_commands(ctx)` 必须同时结合 `ctx.user_tier`、`ctx.mode` 与工具可用性过滤命令，确保**用户在 `/help` 菜单里看到的每一条命令都能正常执行**，不再出现「菜单里写了、一敲就报错无权限」。
- **隐藏只读信息泄漏**：非主人调用 `/tools` 时，只展示「当前会话实际可用的工具清单（名称 + 简短用途）」，不展示被禁用的系统工具、MCP 内部名称及策略来源；`/models` 仅展示当前档位允许切换的模型别名。
- **插件命令权限升级**（`src/shiritaibot/api/hook.py`）：将 `Permission` 枚举从 `{EVERYONE, OWNER}` 扩展为 `{EVERYONE, DM_USER, TRUSTED, OWNER}`（保持旧值向后兼容），并支持在 WebUI 档位配置中按插件控制非主人是否可见/可用。

---

## 6. 核心架构三：工作区隔离升级与文件路径统一

### 6.1 现状缺陷剖析

1. **沙箱能力过于原始且默认裸奔**：
   - `SessionPolicy.shell_workspace_isolation` 默认为 `False`（`config/__init__.py:890`）。未开启时，Shell 继承完整宿主机 `os.environ`（含凭据与代理）和宿主机文件系统读写权限，可跨目录读取其他用户的 `data/workspaces/*`、`data/media/*`、`data/knowledge-libraries/*`。
   - 开启后强依赖 Linux `bwrap`（`tools/shell_workspace.py:30-31`），Windows / macOS 完全不可用，默认 Docker 容器因缺少 `CLONE_NEWUSER` 也会报错。
   - 即便在 `bwrap` 下，依然硬编码了 **`--share-net`**（`shell_workspace.py:40`），沙箱内命令可直接访问 `127.0.0.1:8765`（ShiritaiBot WebUI/API）、本机 NapCat HTTP/WS、内网数据库与云厂商 Metadata；且无内存/CPU/PID/磁盘限额（`--tmpfs /tmp` 与工作目录无限写）。
2. **文件存储路径四处分散、互相不可见**：
   - `qq_file_download`（`tools/qq.py:152, 177`）下载为 `workspaces/<hash>/downloads/<sha256_hex>` **且丢弃了文件扩展名**，导致 `file_read`（`tools/file_read.py:128-129`）靠扩展名识别 PDF/Office 的逻辑失效，直接将其当成 `binary` 拒读！
   - 入站 QQ 图片缓存在 `data/media/<ref_key>`（`llm/media.py:177`），不在会话工作区内，`file_read` 和 `bwrap` 均无法直接访问，迫使模型再调一次 `qq_file_download` 重新从 QQ CDN 拉取（CDN 链接过期即失败）。
   - 旧路径 `data/files/<hash>` 能被 `qq_file_send` 读取，却对 `file_read` 与 `bwrap` 不可见。
   - 工具大输出 `artifact` 仅存 SQLite，Shell / 脚本无法读取处理。
   - 原生子代理创建独立的 `data/workspaces/<run_key>`（`subagent/native.py:200`），**与父会话工作区彻底隔离**——父会话下载的文件子代理读不到，子代理生成的文件父会话发不出去。

### 6.2 统一用户与会话工作区目录规范

将零散的 `workspaces/<hash>`、`files/`、`media/` 整合为清晰的**用户隔离目录树**：

```text
data/workspaces/
└── users/
    └── <user_id>/                      # 如 owner 或 u_01J...（受用户级磁盘配额约束）
        ├── shared/                     # 用户跨会话共享文件（例如常用资料、个人模板）
        ├── skills/                     # 用户私有技能（仅对该用户生效，绝不进入全局）
        └── sessions/
            └── <session_id>/           # 当前会话工作区（工作目录 CWD）
                ├── inbox/              # 入站文件/图片自动物化目录（保留原始安全文件名+扩展名）
                ├── downloads/          # 工具主动下载目录（<short_hash>_<safe_name>.<ext>）
                ├── artifacts/          # 大工具输出自动同步落盘的只读文本（同时保留 SQLite 索引）
                ├── outputs/            # Agent/子代理产出、待回传给用户的文件
                └── subtasks/           # 本会话派生的原生子代理工作子目录（父子互通！）
                    └── <run_id>/
```

**关键改进**：
1. **强制保留文件扩展名**：`qq_file_download`、飞书下载及入站媒体统一命名为 `<short_hash>_<sanitized_stem>.<ext>`（如 `a1b2c3d4_作业1.pdf`），彻底解决 `file_read` 无法识别 PDF/DOCX/XLSX/PPTX 的问题。
2. **入站媒体零重复下载**：当用户发来图片/文件时，如果字节已缓存在 `data/media/<ref>`，工具直接原子硬链接或复制到当前会话的 `inbox/`，不再二次请求可能过期的平台 CDN。
3. **逻辑路径脱敏**：工具返回给模型和用户的路径统一为相对于工作区的虚拟路径（如 `/workspace/inbox/a1b2_report.pdf` 或 `downloads/a1b2_report.pdf`），禁止向非主人暴露宿主机绝对路径（如 `C:\Users\...\data\workspaces\...`）。
4. **父子工作区打通**：原生子代理的 `cwd` 设为 `sessions/<session_id>/subtasks/<run_id>/`，同时挂载父会话工作区为只读（或可读写），父会话的 `file_read` / `qq_file_send` / `feishu_file_send` 可直接发送 `subtasks/<run_id>/...` 下的产出物。

### 6.3 多后端插件化沙箱架构（`SandboxBackend`）

抽象统一的 `SandboxBackend` 接口，按宿主环境与安全等级分层提供隔离，**彻底告别「只有 Linux `bwrap`」的现状**：

| 优先级 | 后端实现 | 适用平台 | 隔离能力 | 推荐场景 |
|---|---|---|---|---|
| **Tier 1（推荐）** | **Container Sandbox**（Docker / Podman 轻量复用容器或一次性容器） | Linux / macOS / Windows (Docker Desktop / WSL2) | 完整 Mount / PID / User / Net 命名空间；仅挂载 `users/<uid>/sessions/<sid>:/workspace`（及 `shared:/shared:ro`）；**默认 `--network=none`**（或受控 Egress HTTP 代理，拦截 `127.0.0.1` 与 RFC1918 内网段）；强制 `--memory` / `--cpus` / `--pids-limit` / `--read-only` + 有上限 `--tmpfs /tmp:size=128m` | **所有对外开放多用户 Agent Shell 的生产部署**（包括在 Docker 内通过 rootless sidecar/DinD 运行） |
| **Tier 2** | **Hardened `bwrap`**（增强版 bubblewrap） | Linux 宿主机（支持 UserNS） | 保留现有 RO 系统目录 + RW 工作区，新增：**默认 `--unshare-net`**（需联网时走 `slirp4netns` 或受控代理）、`prlimit`（内存/CPU/文件数/进程数上限）、`--size` 限制 `/tmp` tmpfs、可选只读挂载白名单工具链（如 `/opt/venv`） | 无法部署 Docker 的 Linux 单机 |
| **Tier 3** | **macOS Seatbelt (`sandbox-exec`)** | macOS 宿主机 | 通过动态生成的 `.sb` profile 限制仅可写当前 `workspace` 与独立 `TMPDIR`，拒绝读取 `data/`（除自身工作区外）、`~/.ssh`、`~/.aws` 等敏感目录，禁止访问本机回环端口 | macOS 桌面端/本机多用户 |
| **Tier 4（零依赖兜底）** | **内置纯 Python 工作区工具集（No-Shell Mode）** | **全平台**（Windows / macOS / Linux / 受限容器） | 不开放宿主机 Shell，改为提供严格路径越狱检查（禁 symlink/hardlink）的内置工具：`file_read`、`file_write`、`file_edit`、`file_list`、`file_grep`、`file_delete`、可选沙箱 Python 解释器（如 Pyodide/WASM 或受限子进程） | Windows 宿主机、无容器权限的普通 Docker、以及绝大多数普通私聊用户 |

**核心安全策略**：
- **硬红线**：非主人私聊**永远不允许**执行未隔离的宿主机 Shell。若当前环境没有可用的 Tier 1–3 沙箱后端，非主人会话的 `shell` 工具自动降级为 `deny`，并引导使用 Tier 4 的内置工作区工具集完成文档读取、文本编辑、数据整理与文件收发。
- **用户级磁盘配额**：写入文件与沙箱结束前检查 `users/<uid>/` 目录总大小（如默认 `500 MB`），超限时拒绝写入并提示用户清理或归档旧会话。

---

## 7. 核心架构四：双边界权限与用户自审批机制

### 7.1 现状痛点

当前权限引擎（`src/shiritaibot/auth/__init__.py`）在 v0.6.0 已具备很好的规则与租期基础，但在多用户私聊下存在严重的体验断层：
1. **一切审批都找主人**：`Permissions.can_review()`（`auth/__init__.py:1369`）硬编码要求 `approver.owner == True`。非主人私聊里的 Agent 想在用户自己的工作区发个文件或跑个沙箱脚本，审批卡片却弹到了主人的 QQ 窗口里。
2. **主人看不清是谁在请求**：`ApprovalMenu._single_text()` / `_list_text()`（`auth/menu.py:693-756`）从未显示触发会话或用户昵称，主人面对一条 `shell` 审批根本分不清是自己还是哪个群友触发的。
3. **用户端「假死」**：审批挂起期间（最长 600s），非主人私聊收不到任何提示；飞书非主人甚至连 IM 审批菜单都不会发出（`isolated_approval_target` 返回空字符串，`config/__init__.py:1444-1453`）。
4. **策略写入 `config.toml`**：每次 `/mode` 或 `/tools` 修改都会重写全局 `config.toml` 的 `policy.sessions`（`auth/__init__.py:248-250`），多用户多会话场景下配置文件会迅速膨胀并产生并发写冲突。

### 7.2 「系统能力上限 + 用户自审批」双边界模型

将授权清晰地拆分为两层：

```mermaid
flowchart LR
    Call["工具调用\n(tool, args, ctx)"] --> L1["L1: 系统能力上限 (Owner / Tier 配置)\n用户是否被允许拥有此工具？\n是否触及宿主机/敏感路径/跨用户？"]
    L1 -->|"越界 / Deny"| R1["直接拒绝\n(用户无法自审批)"]
    L1 -->|"触及系统边界 (Escalation)"| R2["路由给 Owner 审批\n附带触发用户昵称+ID\n同时向用户发送等待提示"]
    L1 -->|"在用户工作区边界内"| L2["L2: 用户边界策略 (Workspace Scope)\nallow / auto / user_approve"]
    L2 -->|"allow / 命中用户租期"| Run["直接执行"]
    L2 -->|"auto"| Auto["模型自动审批"]
    L2 -->|"user_approve"| R3["直接向该私聊用户弹出审批菜单！\n用户本人可回复 1/2/3 或 /approve /deny"]
```

**工具边界标注（`Tool.boundary`）**：
在工具注册元数据中新增 `boundary: Literal["workspace", "system"]`（默认 `"system"`，安全保守）：
- **`boundary = "workspace"`**（用户可自审批）：
  - 严格运行在 Tier 1–3 沙箱内的 `shell`（且未命中 `sensitive_guard`）；
  - 本工作区文件读写/删除工具（`file_write`、`file_edit`、`file_delete`）；
  - 向**当前私聊本人**下载/回传文件（`qq_file_download`、`qq_file_send`、`feishu_file_send` 限定 `target == ctx.channel_ref`）；
  - 本人日程/提醒/待办的增删改（`routine_*`）、本人知识库导入/删除（`kb_import`/`kb_delete` 限定 `user:<uid>` 库）、本人记忆忘却（`memory_forget` 限定 `user:<uid>` 库）。
- **`boundary = "system"`**（绝不可由非主人自审批，仅能由 Owner 预授权或 Owner 审批）：
  - 未隔离宿主机 Shell、CLI 子代理、跨会话发消息、全局技能/插件/MCP 修改、读取主人私有资源。

**审批体验优化**：
1. **用户自审批**：当 `boundary == "workspace"` 且策略为 `approve` 时，`approval_target(ctx)` 指向**该用户的当前 `channel_ref`**，在用户自己的私聊窗口弹出简洁审批菜单（支持数字回复或 `/approve` / `/deny` / `5分钟免问`），`can_review()` 允许 `approver.user_id == req.user_id and req.boundary == "workspace"`。
2. **Owner 审批归属标注与用户等待提示**：若确实需要路由给 Owner，审批卡片首行强制标注 `👤 来源用户：{display_name}（{platform} / {platform_user_id}） · 会话：{session_title}`；同时向等待中的私聊用户立即回复一条轻量提示（如「⏳ 该操作需要管理员确认，请稍候…」），超时或被拒时清晰告知原因。
3. **用户档位模板（User Tiers）替代逐会话写 `config.toml`**：
   - `config.toml` 定义可复用的档位模板：`[tiers.owner]`、`[tiers.trusted]`、`[tiers.standard]`、`[tiers.guest]`（包含 `mode`、工具策略、沙箱要求、允许模型、配额上限、记忆/知识库开关、命令权限）。
   - 单个用户或单个会话的个性化覆盖策略存入 SQLite `policy_overrides` 表，不污染 `config.toml`。

---

## 8. 核心架构五：用户级个人数据体系（记忆、历史、知识库、情绪）

### 8.1 记忆系统（Memory）多用户化

**现状问题**：
- `Settings.personal_memory_session()`（`config/__init__.py:1325-1328`）仅对 `web:*` 和 `owner_session()` 返回 `True`，非主人私聊被强行归入 `shared` 或禁用。
- `memory/tools.py:37-46` 的 `readable(ctx)` 仅在 `ctx.group` 分支检查了 `shared_memory`，导致非主人私聊在绑定 `shared` 记忆库后，虽然 `<memory>` 会自动注入 ID，但 `memory_search` / `memory_get` 却被误拒！
- `MemoryManager.open()`（`memory/longterm.py:297-308`）与 `MemoryExtractor.window()`（`memory/extract.py:443-445`）向**所有**记忆库无条件写入 `[E1] <owner_name>（主人本人）`，并将主人名字泄漏给非主人/共享提取上下文。
- 短时记忆摘要（`Context.summary_eligible`，`core/__init__.py:135-139`）与聊天记录搜索（`history_query` / `history_hint`）全部锁死 `ctx.owner`。

**优化方案**：
1. **三类记忆作用域**：
   - `owner`（主人跨端统一记忆）
   - `user:<user_id>`（**每个私聊用户独立个人记忆库**，由档位开关 `memory.auto_provision_user_bank = true` 按需自动创建；**该用户在多个私聊会话/多协议端间自动共享自己的个人记忆**，绝不与其他用户或主人互通）
   - `shared:<profile>`（群聊或团队共享记忆库）
2. **修复并开放用户级记忆工具与历史检索**：
   - 修复 `memory/tools.py` 的 `readable(ctx)`，允许非主人私聊读写**自己归属的 `user:<user_id>` 记忆库**（并可在 `shared` 记忆库只读检索）。
   - 解耦 `Context.summary_eligible`：只要该用户档位启用了个人记忆，即为该用户生成独立的短时摘要（`scope = f"user:{ctx.user_id}"`）。
   - 解耦 `history_query` 与 `history_hint`：允许非主人私聊检索**仅属于 `ctx.user_id` 自己所有私聊会话**的历史记录（严格按 `user_id` 过滤，绝不跨越用户边界），并修复 `agent/context.py:374-378` 在无 `history_query` 权限时仍提示模型调用该工具的 Prompt 矛盾。
3. **彻底清除非主人记忆库的主人污染**：
   - `MemoryManager.open()` 仅在 `audience == "owner"` 时写入 `role='owner', name=owner_name`；在 `audience == "user"` 时写入 `role='self', name=user.display_name`；在 `audience == "shared"` 时不预置主人实体。
   - `MEMORY_JUDGE` 提示词按作用域切换（主人记忆库 / `{user_name}` 的个人记忆库 / 群聊共享记忆库）。

### 8.2 知识库（Knowledge）与表情包（Meme）

- **知识库**：
  - 严格修正默认回退：`library_for(ctx)` 对非主人默认返回 `None`（关闭）或该用户的专属知识库 `user:<user_id>`，禁止默认读取主人 `"default"` 库。
  - 若管理员希望把某个公共文档库（如「团队 FAQ」「课程资料」）开放给所有私聊用户，显式配置为 `audience = "public_ro"`（只读共享），与用户个人可写库 `user:<user_id>` 分离。
  - 允许开启了个人知识库的私聊用户在自身空间配额内调用 `kb_import` / `kb_delete` 管理自己上传的文档。
- **情绪系统（Emotion）**：
  - 状态键从 `user:<adapter>:<raw_id>`（`emotion/state.py:34`）统一改为 `user:<user_id>`，使其在用户多会话与跨协议端下保持连贯。
  - 修复 `agent/__init__.py:794` 硬编码 `ctx.memory_profile == "default"` 导致独立记忆库用户情绪感知失效的 Bug。
- **表情包（Meme）**：
  - 区分全局只读读取与主人写入，禁止非主人通过 `meme_save` 污染主人表情库；情绪/表情包评判尊重当前会话人设而非全局默认人设（`meme/core.py:271`）。

---

## 9. 核心架构六：日程、监听、主动引擎与提示词多用户化

### 9.1 日程与提醒（Routine）

- **绑定维度从 `session` 升级为 `user_id`**：
  - 用户在「会话 A」里说「明天早上 9 点提醒我交报告」，切到「会话 B」后依然能通过 `routine_list` 看到并修改该提醒；到期触发时推送到用户的 `channel_ref`（并附带所属会话标签）。
- **尊重用户个人时区与免打扰时段**：
  - `ProactiveEngine.flush_notifications()`（`proactive/__init__.py:837, 851-863`）不再对所有用户一刀切使用主人的 `proactive.timezone` 和 `quiet_start`/`quiet_end`，而是优先读取 `users.timezone` 与用户免打扰设置。
- **支持轻量化私聊（Chat 模式）设提醒**：
  - 可在用户档位中配置是否向 `chat` 模式暴露受限的 `routine_*`（仅限简单定时提醒，不含 Agent 复杂任务执行），显著提升普通私聊用户的日常实用度。

### 9.2 主动事件监听（Watch）与主动引擎（Proactive Engine）

- **Watch 分级开放**：
  - `owner` 保持全能力（含本机命令探针、插件推送探针）；
  - 若档位允许 `trusted` 用户使用 Watch，仅开放受控探针类型（如 `http` / `rss` + 拦截内网地址的 SSRF 防护 + 沙箱条件脚本），并施加单用户 Watch 数量上限（如 5 个）与最小轮询间隔（如 ≥ 15 分钟），结果仅推送给创建者本人。
- **Proactive Engine 修复点**：
  - `routine_context()`（`proactive/__init__.py:347-363`）填充真实的 `actor_name`（从 `users.display_name` / `nickname_cache` 读取）以及会话真实 `mode`，不再硬编码 `actor_name=""` 和 `mode="agent"`。
  - 修复非主人私聊子代理触发 `subagent.needs_input` 时因 `routine_event` 拒绝人工审批工具（`auth/__init__.py:752-753`）导致无法继续对话的缺陷：将子代理询问作为用户可响应的交互通知直接发回原私聊会话。
  - `wait_for_interaction()`（`proactive/__init__.py:660-726`）按目标 `user_id` 路由交互提醒，不再全部通知 Owner。

### 9.3 提示词去单主人化清理清单

审计发现以下提示词在非主人私聊或后台回调中仍残留硬编码的「主人 / the owner」，需全部参数化（按 `ctx.owner` 与 `user_name` 渲染）：

| 文件与符号 | 当前硬编码问题 | 修改方向 |
|---|---|---|
| `prompts/zh.py:18` / `en.py:16` (`DEFAULT_WORK_PROMPT`) | 提示模型核查旧对话与长期记忆，但非主人可能无 `history_query`/`memory_*` 工具 | 动态仅在对应工具可用时注入对应指引段落 |
| `agent/context.py:374-378` (`CONTEXT_SUMMARY_HEAD_QUERY`) | 对所有非 `dialogue_only` 会话提示「原文可用 `history_query` 查询」 | 仅当 `history_query` 在当前会话可用时附带该提示 |
| `prompts/zh.py:202` / `en.py:261` (`TASK_MAY_SKIP`) | 硬编码「不值得打扰主人」 | 替换为「不值得打扰用户（`{recipient_name}`）」 |
| `prompts/zh.py:200, 205, 231-235` (`TRIAGE_SUBAGENT_*`, `TASK_SUBAGENT_INPUT`) | 硬编码「主人委派」「只能由主人决定的事」「告诉主人可以在子代理配置里放宽权限」 | 非主人分支改为面向当前用户的中性措辞，不提及系统级子代理设置 |
| `prompts/zh.py:267-268, 288` (`MEMORY_JUDGE`, `MEMORY_OWNER_ENTRY`) | 硬编码「主人的记忆库」「（主人本人）」 | 按 `owner` / `user` / `shared` 作用域动态渲染 |
| `prompts/zh.py:66-69` (`APPROVAL_REASON`) | 硬编码「为主人撰写审批说明」 | 区分「为用户本人撰写确认说明」与「为管理员撰写越权审批说明」 |

---

## 10. 核心架构七：配额、限流与并发公平性

多用户共用同一个 ShiritaiBot 实例与同一组 LLM API Key / 订阅账号时，**如果没有配额与并发隔离，一个活跃用户就能迅速打爆账单或饿死所有人**。

### 10.1 多维度用户配额（按 Tier 定义，可逐用户覆盖）

```toml
[tiers.standard.quota]
max_sessions = 5                  # 单用户最大活跃私聊会话数
max_workspace_mb = 500            # 单用户工作区磁盘上限
max_requests_per_minute = 10      # 私聊消息/LLM 触发频率限制
max_requests_per_day = 200        # 每日轮次上限
max_tokens_per_day = 500_000      # 每日 Token 上限（输入+输出）
max_cost_usd_per_month = 5.0      # 每月估算费用上限（0 表示不限）
max_concurrent_turns = 1          # 单用户同时进行的 Turn 数上限
max_routines = 10                 # 最大日程/提醒数
max_watches = 0                   # 最大监听任务数
```

- **软提示 + 硬拦截**：用量达到 80% 时在回复末尾附带温和提醒；触达 100% 时清晰告知用户额度已用尽及重置时间，不直接抛底层异常。
- **统计维度升级**（`src/shiritaibot/store/statistics.py`）：在用量记录中补充 `user_id` 字段，支持按用户实时汇总日/月 Token 与费用消耗，既用于硬限流，也供 WebUI 排行榜展示。

### 10.2 LLM 并发调度公平性改造（`src/shiritaibot/llm/__init__.py`）

针对当前全局 `asyncio.Semaphore(4)` 存在的问题做三项改造：
1. **释放重试等待槽位**：`_request()`（`llm/__init__.py:632-679`）在 429/5xx 指数退避睡眠期间**必须先释放信号量**，避免故障重试白白占满全局并发槽。
2. **双通道优先级 + 公平排队**：
   - 为 `Owner`（WebUI + 主人私聊 + 核心主动任务）预留专属保底并发槽（如至少 1–2 个槽位，永远不被非主人挤占）；
   - 非主人请求进入按 `user_id` 轮询（Fair Round-Robin）的等待队列，且受 `max_concurrent_turns` 限制，防止单用户开多个会话刷屏饿死其他用户。
3. **动态调整并发数**：配置更新 `concurrency` 时热重建调度器上限，无需重启进程。

---

## 11. 核心架构八：插件、技能与 MCP 的多用户演进

### 11.1 Plugin API 扩展（向后兼容 v2）

1. **上下文增强**：`MessageEvent` 与 `Turn` 透出 `user_id`、`user_tier`、`channel_ref`、`session_id`。
2. **用户级隔离原语**（供支持多用户的插件使用）：
   - `ctx.kv_user_get(user_id, key)` / `ctx.kv_user_put(user_id, key, val)`
   - `ctx.user_data_dir(user_id)` -> `data/plugin_data/<plugin>/users/<user_id>/`
   - `ctx.notify_user(user_id, text, session_id=None)`（替代只能调 `notify_owner` 的限制）
3. **细粒度锁**：`PluginManager._reload`（`plugin/core/__init__.py:504-511`）允许插件在元数据声明 `concurrency: "per_user" | "concurrent" | "serialized"`（默认保持安全串行），避免慢插件阻塞所有用户。
4. **单主人插件显式声明**：在 `metadata.yaml` 中新增 `multi_user: false`（默认 `false`），宿主机自动为这类插件的工具补齐 `visibility="owner_private"` 兜底，防止第三方插件开发者漏写权限校验而泄漏主人数据。

### 11.2 Skills 与 MCP 分层

- **Skills 三层加载**：`builtin`（全局只读） + `global`（主人管理，可按 `visibility: owner | all` 控制是否对非主人注入） + `user:<uid>`（仅对该用户生效，用户可在自己工作区创建/编辑私有技能，零跨用户污染风险）。
- **MCP 明确受众**：`McpServerConfig` 增加 `audience: "owner_only" | "all_agent"`（默认 `"owner_only"`），并仅对声明 `stateless = true` 的公共 MCP 允许开放给多用户；有状态或带个人凭据的 MCP 严格仅限主人使用。

---

## 12. 核心架构九：WebUI 管理后台与运维体验升级

针对 `src/shiritaibot/web/` 与 `web/src/` 的改造重点：

1. **新增「用户管理（Users）」视图**：
   - 统一列出所有已交互或已配置白名单的私聊用户（跨 OneBot / QQ 官方 / 飞书），自动解析并缓存用户昵称与头像（补齐私聊缺少昵称解析的问题）。
   - 集中展示每个用户的：**档位（Tier）、绑定的协议端账号、活跃会话数、今日/本月 Token 与费用、配额进度条、工作区磁盘占用、记忆库与知识库状态**。
   - 支持一键操作：切换档位、临时调整配额、跨平台账号合并（例如将同一人的 QQ 与飞书合并为一个 `User`）、清理工作区、封禁/解封。
2. **侧边栏与会话选择器升级为「用户 → 会话」二级结构**：
   - 修复 `web/src/lib/sessions.ts:128-147` 同用户多会话标题碰撞的问题，展示 `用户昵称` 下的各个具名会话（含活跃会话徽标、标题与更新时间）。
   - 更新 `isMainSession` 正则以兼容新 `sess:<ulid>` 会话格式。
3. **权限设置重构为「档位模板 + 用户覆盖」**：
   - 将当前平铺的 5 个作用域升级为：`主人默认` / `私聊档位模板（Trusted / Standard / Guest）` / `指定用户覆盖` / `群聊默认` / `主动循环默认`。
   - 修复 `usePolicyTarget.ts:109-124` 漏列 OneBot / QQ 官方好友的问题，支持在用户首次发言前即可预配置档位。
4. **监控与统计视图补齐用户维度**：
   - **审批队列**：显示触发用户昵称、平台、会话标题及信任边界徽章（`宿主机风险` vs `工作区风险`），支持按用户筛选。
   - **用量统计**：新增「按用户聚合」视图与消费排行榜，便于管理员一眼定位高消耗用户。
   - **日程与监听**：支持按用户分组筛选与清理失控任务。

---

## 13. 实施路线图与向后兼容策略

建议按以下 **6 个阶段（Phase 0 – Phase 5）** 增量交付，每个阶段均可独立验证上线，风险可控：

| 阶段 | 核心交付物 | 预计收益与里程碑 |
|---|---|---|
| **Phase 0：安全红线紧急加固** | 修复全部 9 项 P0 安全缺陷（S1–S9）：移除授权合成 `owner=True`、`skill_*`/`thu_learn`/`feishu_query`/`mcp`/`subagent` 权限收口、知识库默认不回退主人库、子代理记忆隔离、`github` 环境变量隔离、`meme_save` 保护 | **消除已知越权与跨用户泄漏风险**，为开放多用户 Agent 扫清安全障碍 |
| **Phase 1：身份与多会话底座** | 新增 `users` / `user_identities` / `chat_sessions` 表；`Context` 与 `outbox` 解耦 `user_id`/`channel_ref`/`session`；实现 `/new` `/sessions` `/switch` `/rename` `/clear` `/archive`；统一三端 `dm_access` 策略并**解禁飞书多用户私聊** | **解决「一用户只能开一会话」和飞书单主人限制**，现有单会话无缝迁移为默认主会话 |
| **Phase 2：命令分级与双边界审批** | 实现四级命令权限矩阵（开放 `/lang`、`/persona`、受控 `/model`）；按能力过滤 `/help` 与 `/tools`；实现 `boundary="workspace"` 用户自审批机制；Owner 审批菜单补充用户归属与用户端等待提示；引入 User Tiers 并将动态策略迁出 `config.toml` | **彻底消灭「不合理的主人硬编码命令」与「事事找主人审批」的割裂体验** |
| **Phase 3：工作区统一与多后端沙箱** | 落地 `workspaces/users/<uid>/sessions/<sid>/` 目录规范；修复 `qq_file_download` 丢扩展名、入站媒体零重复下载、父子代理工作区互通；抽象 `SandboxBackend`（Container / Hardened bwrap + `--unshare-net` / macOS Seatbelt / 全平台内置文件工具集） | **跨平台、真正可用的工作区隔离与无缝文件流转** |
| **Phase 4：个人记忆、日程与提示词多用户化** | 实现 `user:<uid>` 个人记忆库、短时摘要、`history_query` 与个人知识库；修复 `memory/tools.py` 与情绪 Bug；日程按用户绑定并支持用户时区/免打扰；全面清理残留的「主人」硬编码提示词 | **每位私聊用户拥有连贯、隔离、拟人化的专属助手体验** |
| **Phase 5：配额限流、插件扩展与 WebUI** | 落地用户级 Token/费用/频率/磁盘配额；改造 LLM 并发调度（Owner 保底 + 公平排队 + 重试释槽）；扩展 Plugin API 多用户原语与 `multi_user` 声明；上线 WebUI「用户管理」与按用户聚合的统计/审批/会话树 | **具备团队/社群规模化运营能力的完整多用户平台** |

### 数据与配置平滑迁移保证

1. **老用户零破坏**：数据库迁移脚本自动扫描现有 `private:*` 会话记录，为 `owner` 及已存在的每个私聊用户创建 `users` / `user_identities` 行，并将其原 `private:<adapter>:<user>` 注册为 `chat_sessions` 中的默认主会话（`active_session = 原 session`），全部历史消息、日程、记忆映射 100% 保留。
2. **配置自动升级**：启动加载 `config.toml` 时，保留旧 `policy.private_default` 自动映射为 `tiers.standard`；现有 `policy.sessions` 中的私聊条目自动导入 SQLite `policy_overrides` 并保留读取兼容。
3. **单主人开箱即用**：若部署者未启用多用户（`dm_access.mode = "owner_only"`），界面与交互保持简洁，不增加额外心智负担。
