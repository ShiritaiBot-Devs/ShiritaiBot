# 权限层修缮与统一授权架构设计

2026-12-12 修订。第 2 节定义当前权限优先级。第 1 节记录改造前的问题，第 3 节以后的守卫、拒绝规则和审批流程适用于普通策略，历史计划保留供参考。

---

## 1. 背景与现状审计

ShiritaiBot 在设计初期已建立了较好的权限安全底座（见 `docs/DESIGN.md` 第 5 节、`docs/superpowers/specs/2026-11-09-approval-interaction-design.md`）：

- **四档风险分层**：工具注册强制声明 `safe` / `normal` / `sensitive` / `dangerous`，并与 `strict` / `balanced` / `autonomous` / `full_access` 预设解耦。
- **隔离的后台策略快照**：`Proactive Loop` 在创建时冻结 `policy.proactive_default`，与 Main 会话互不影响。
- **双模审批与零主模型开销的 IM 菜单**：`auto` 审批走独立 `approval` 路由（Jev 决策模型 + 文本模型复核），`manual` 审批在 IM 中通过 `ApprovalMenu`（数字回复、2 秒合批、按风险分组）直接拦截处理，避免每次审批拉起主模型。
- **不信任外部声明**：MCP 工具风险等级由宿主配置决定，绝不信任远端 Server 自报安全等级。

但随着内置工具扩展（含 20+ 个 QQ 工具、`file_read`、记忆、知识库、日程、子代理、`watch`）、插件工具和外部 MCP Server 的接入，工具总量已轻松突破 60–100+，当前权限层暴露出 **6 类结构性问题**：

| # | 问题类别 | 现状与代码位置 | 实际后果 |
| --- | --- | --- | --- |
| 1 | **资源守卫分叉与新工具漏防** | 敏感文件保护分裂为 3 套实现：`auth/menu.py` 的 `SENSITIVE_FILE` 仅在 `auth/__init__.py` 中检查 `tool.name == "shell"`；`tools/qq.py` 自建 `SENSITIVE_FILES` / `SENSITIVE_DIRS`；`tools/file_read.py` 再拼出一套 `PROTECTED_PARTS`（含 `.git` / `.ssh` / `.env`）。而新增的 `watch/probes.py`（`local_path` + `file` 探针 `tail` 模式，默认 `risk="normal"` 即放行）允许读取 `Path.home()` 下任意常规文件，**完全遗漏敏感文件校验**。 | 非 Vault 托管的敏感文件（如 `~/.ssh/id_rsa`、`~/.env`、`~/.shiritaibot/master.key`）存在被 `watch_test` / `file` 探针绕过读取的风险；每新增一个文件/命令工具都要手写防线，极易漏防。 |
| 2 | **权限无单一事实源** | 一部分访问控制在 `Tool.available`，另一部分散落在各 `handler` 内部（`knowledge/tools.py`、`plugin/github/main.py`、`tools/builtin.py`、`watch/__init__.py`）；平台特判（`is_feishu_session` / `is_qq_official_session`）硬编码散落在 `auth/__init__.py`（第 164、584、604、619 行）与 `auth/menu.py`（第 82、483、506 行）。 | WebUI 与模型侧看到工具“可用”，调用时才被 `handler` 拒绝；接入新 IM 渠道需要四处补丁式修改 `auth/`。 |
| 3 | **静态 `Tool.risk` 兜不住参数级风险** | `shell`（`git status` vs `rm -rf`）、`watch_create`（`http` vs `command` vs `tool`）等复合工具的风险取决于调用参数。为绕过限制，不得不在 `tools/__init__.py` 中加入 `permission_target` + `watch_grant` + `replace(tool, risk=...)` 等特判。 | 每次出现新的复合工具或后台受限场景（如动态 Watch、多步编排），就会在补丁之上再叠补丁，边界越来越脆弱。 |
| 4 | **扁平工具配置难以承载规模化工具集** | `ToolPolicy` 只有“全局 4 档风险”和“单工具名覆写”两层；`web/src/pages/ApprovalsPage.tsx` 按工具名每页 5 条扁平分页；`/tools` 命令直接输出全量工具长列表；`/api/tools` 未暴露 `Tool.category` 与 `read_only`。 | 用户无法按功能组（如 `qq`、`watch`、`plugin:github`、`mcp:<server>`）批量授权，配置和排障成本随工具数线性恶化。 |
| 5 | **密集审批的交互僵化与隐性 Token 损耗** | ① 免问授权仅支持 `(session, tool_name)` 一刀切，导致 `shell` 要么狂弹窗、要么全裸奔；② 拒绝审批（`2`）无法附带原因，主模型盲猜重试反而多烧 Token；③ `auth/menu.py` 的 `submit()` 为**每条**请求无条件调一次 `light` 生成说明（哪怕多条合批直接点“全部同意”）；④ 审批等待超时 5 分钟常导致主 Turn 的 Prompt KV Cache 失效，续跑重算全价上下文。 | 密集工具循环下既打断体验，又产生可观的审批小模型开销与缓存击穿成本。 |
| 6 | **决策链路过长且不可解释** | 单次调用要依次穿过 `adapter_context_valid`、`mode/chat`、`interactive`、`available`、`allowed_tools`、`denied_tools`（旧）、`scope_tools`（旧）、`tools`、`risks`、`SENSITIVE_FILE`、`require_manual_approval`、`quick_granted`、`auto/manual` 等十余层判断，却没有统一的判定追踪结构。 | 出现意外拒绝或意外放行时，日志和 WebUI 无法直接说明“究竟是哪一层、哪条规则命中”。 |

### 设计原则与非目标

#### 核心原则
1. **单一事实源（Single Source of Truth）**：工具可见性、敏感资源守卫、策略判定均收敛到权限层唯一入口；模型可见集合、运行时校验、WebUI 展示共享同一结果。
2. **零 Token 确定性优先**：资源守卫、分组策略、参数规则匹配、任务租约与常规审批摘要全部在本地零 Token 完成；只有真正需要语义研判或人工确认时才触达模型或主人。
3. **完全放行优先**。已生效的 `full_access` 覆盖所有操作限制。普通策略保留敏感资源守卫和逐次审批。
4. **保 KV Cache 与降打扰并重**：通过细粒度规则授权、任务级租约与带反馈拒批，大幅减少不必要的中断与盲猜重试。
5. **复用配置结构**：新增字段均提供安全默认值，兼容既有 `config.toml`、`denied_tools`、`scope_tools` 与审批 API。

#### 非目标 / 反目标
- **不做多租户企业级 RBAC**：仍坚守 ShiritaiBot 单 Owner 个人助手模型（`docs/DESIGN.md` 第 0 节）。
- 权限来自现有会话策略和后台快照。模型输入、工具参数和插件返回值不能自行声明完全放行。
- **不引入任意代码求值规则引擎**：规则匹配全部采用受限声明式结构 + 词法白名单，禁止 `eval` 或任意脚本条件。
- **不以模糊自然语言替代 0 Token 菜单快路径**：IM 审批保留 `1 / 2 / 3 / 4` 一键快路径，仅增量补充 `2 <反馈>`。

---

## 2. 权限求值与执行

### 2.1 一份策略，两条执行路径

沿用 `ToolPolicy`、`SessionPolicy`、`Permissions` 和 `ToolRegistry`。无需另建配置、环境变量或并行授权服务。适配器先确认消息可以进入当前会话。工具必须已注册且运行条件具备。

```mermaid
flowchart TD
    Entry["已接入的会话或后台任务"] --> Profile["Permissions.tool_policy 解析策略"]
    Profile --> Full{"四档风险均为 allow"}
    Full -->|是| Direct["full_access 直接允许"]
    Full -->|否| Scope["模式、身份、可见性和工具范围"]
    Scope --> Assess["参数与委托目标评估"]
    Assess --> Rules["规则、逐工具、分组、风险"]
    Rules --> Guard["敏感资源、破坏性命令、强制审批"]
    Guard --> Decision{"审批与授权结果"}
    Decision -->|拒绝| Deny["记录原因并返回"]
    Decision -->|允许| Execute["执行工具"]
    Direct --> Execute
```

**完全放行**由 `ToolPolicy.full_access` 判断，兼容旧的 `preset` 字段和四档矩阵。命中后 `configured()` 返回 `allow`，`evaluate()` 返回 `layer=full_access`，`check()` 直接结束。工具目录、延迟搜索、WebUI 和执行入口共用这一判断。执行前从当前判定刷新 `Context.full_access`，保留实际发送人、会话、记忆档案和渠道。前台会话重新解析，Proactive 使用创建时快照。

| 场景 | 完全放行 | 普通策略 |
|---|---|---|
| Chat、群聊模式限制、Shell 工作区隔离 | 使用 Agent，不启用内置 Shell 隔离 | 依模式、渠道和隔离配置 |
| 工具可见性、子代理工具清单、全局禁用、作用域白名单 | 忽略 | 检查全部范围 |
| 细粒度拒绝、单工具或分组覆盖 | 忽略 | 按第 5 节求值 |
| 敏感命令、破坏性命令、强制人工确认 | 不扫描审批规则，不创建待审记录 | 保留守卫及人工或模型审批 |
| 文件读取、目录列表、发送、知识库导入、技能安装、Watch 文件探针 | 可访问进程能操作的路径，包括工作区外和敏感资源 | 复用 `auth/guards.py` 的 `FileAccess` 检查根目录和保护名单 |
| 命令型 Watch | 无需人工确认，保存探针指纹和权限来源 | 单次人工确认才授权 |
| 内置和插件斜杠命令 | 已接入会话可调用，保持发送者真实身份 | 检查角色、渠道、用户等级及命令对应的工具 |

### 2.2 对内置工具透明的授权

普通工具只声明输入、风险等级、用途和处理函数。`Permissions` 负责决定能否调用。工具注册和处理函数都不读取权限预设，不检查主人、群聊或后台身份来否决调用，也不直接发起审批。

例如，给已具备工作区读取能力的应用新增文本统计工具时，可以复用现有工作区服务。

```python
async def count_bytes(ctx, args):
    content = await ctx.files(app.home).read_bytes(args["path"])
    return {"bytes": len(content)}

Tool(
    "count_bytes", "统计文件字节数",
    schema({"path": {"type": "string", "minLength": 1}}, ["path"]),
    count_bytes, risk="safe", category="files", service=services.workspace,
)
```

- **注册**仅描述依赖。`service` 可选，没有特殊资源的工具只需要原有 `Tool` 接口。技能和搜索即使尚未启用也可注册，权限层按服务状态决定目录和执行结果。不要根据工具名增设授权分支。
- **预览**由 `Permissions.evaluate()` 返回决策和 `PermissionTrace`。目录、延迟发现、WebUI 和实际调用共用同一套解析。预览不发起审批，不读取文件内容。
- **执行**由 `ToolRegistry.execute()` 校验参数后调用 `Permissions.authorize()`。调用被拒绝时不进入处理函数。审批前的规则、委托和菜单共用本次参数评估。等待结束后复核当前策略，防止使用已经撤销的授权。
- **资源操作**通过会话文件服务、知识库绑定、QQ 会话服务等完成。实际打开文件时仍校验链接和文件身份。服务会检查只能在运行时确认的约束，例如远端消息的真实归属。格式、大小、平台故障仍由相应业务实现处理。
- **持续执行**由 `auth/watch.py` 和 `auth/delegation.py` 处理授权的延续与失效。完全放行时新建的命令及工具探针在降权后需要重新授权。后台 Proactive 使用创建时快照。

新增工具通常无需修改 `auth/`。新增一种资源边界时，可在 `auth/` 提供可复用的服务。插件兼容原有 `visibility` 与 `available` 接口。第三方 Python 插件和外部程序仍按各自的运行环境执行，宿主的工具权限不提供进程隔离。

### 2.3 升级与退出

首次升级和旧配置导入共用 `ToolPolicy.upgrade_legacy_access()`。只重置未标记 `access_version` 且解析后四档均为 `allow` 的策略，包括旧版 `preset="full_access"`。重置为 `autonomous` 后，安全和一般操作默认允许，敏感和危险操作默认交给模型审批。敏感文件和破坏性命令等普通守卫重新生效。

- 保留原会话模式、Shell 隔离、显式禁止、人工及模型审批要求。移除这份策略内能跳过审批的单工具、分组和规则级 `allow`，原先关闭的破坏性命令守卫恢复预设值。其他策略和新安装默认值不变。
- 配置范围包括主人、私聊、群聊、Proactive 默认策略、单会话和用户等级策略。更新器预检只在内存中转换，正式启动时写回配置，同时迁移 SQLite 中的私聊覆盖、会话、Watch、子代理及目标的旧策略快照。任务恢复前完成迁移。
- 新版保存的策略带 `access_version = 2`，重新明确选择完全放行后，重启和新版导出再导入都保留该选择。群成员、外部消息或后台输入可能触发文件外发、配置修改或破坏性命令。

选择预设会清除规则、分组和逐工具覆盖。完全放行期间通过命令写入的单项覆盖暂不参与求值。降低任意一档风险后恢复普通求值。`/mode chat` 将完全放行切换成平衡矩阵并保留当前覆盖。`/tools preset balanced` 同时清空当前会话的工具覆盖和规则。退出后按需重新启用 Shell 隔离。

---

## 3. 模块一：统一资源守卫（`src/shiritaibot/auth/guards.py`）

将当前分散在 `auth/menu.py`、`tools/qq.py`、`tools/file_read.py` 的保护规则合并为唯一权威模块 `src/shiritaibot/auth/guards.py`，并立即封堵 `watch/probes.py` 的敏感文件读取缺口。

### 3.1 统一敏感路径守卫

```python
PROTECTED_FILE_NAMES = frozenset({
    "config.toml",
    "master.key",
    "web.token",
    "state.sqlite3",
    "state.sqlite3-shm",
    "state.sqlite3-wal",
    ".credentials",
    ".env",
})

PROTECTED_DIR_NAMES = frozenset({
    "logs",
    "memory-profiles",
    "profiles",
    ".git",
    ".ssh",
    ".aws",
    ".gnupg",
    ".kube",
})
```

核心函数契约：
- **`is_sensitive_path(path: Path, *, home: Path | None = None, workspace: Path | None = None) -> str`**
  - 返回空串表示通过，否则返回标准化原因码（如 `"sensitive_file"`、`"data_home"`、`"windows_reserved"`）。
  - 检查项：
    1. 路径中任意组件命中 `PROTECTED_FILE_NAMES`、`PROTECTED_DIR_NAMES` 或 `.env.*`（大小写不敏感）；
    2. 命中 ShiritaiBot 数据目录 `home` 下的非工作区内部路径（如 `home / "master.key"`、`home / "config.toml"`、`home / "state.sqlite3*"`、`home / "memory-profiles"`、`home / "logs"`）；
    3. Windows 下拒绝 ADS 冒号路径（`:`）与保留设备名（`Path.is_reserved()`）；
    4. 结合调用方 `resolve()` 与 `O_NOFOLLOW` / `is_symlink()` 检查，防止符号链接/目录联接逃逸。
- **`command_touches_sensitive(command: str) -> str`**
  - 统一检测 shell 命令文本中是否出现受保护文件名/目录模式（合并原 `SENSITIVE_FILE` 正则并覆盖 `.ssh` / `.aws` / `state.sqlite3` / `memory-profiles` / `master.key` / `web.token` / `config.toml` / `.credentials`）。
  - 命中时在 `shell` 路径中**强制升级为不可免问的单次 `manual`**（普通策略中的单项 `allow`、`auto`、规则或租约均不能免除审批）；在纯只读文件类工具上则直接 `deny`。

### 3.2 全量工具接入清单

| 工具 / 模块 | 现状 | 改造后 |
| --- | --- | --- |
| `shell` (`tools/builtin.py`, `auth/`) | 仅检 `SENSITIVE_FILE` | 统一调用 `command_touches_sensitive()` |
| `file_read` (`tools/file_read.py`) | 自拼 `PROTECTED_PARTS` | 改为调用 `is_sensitive_path()` |
| `qq_file_send` (`tools/qq.py`) | 自建 `SENSITIVE_FILES` / `SENSITIVE_DIRS` | 改为调用 `is_sensitive_path()` |
| `feishu_file_send` (`tools/feishu.py`) | 复用工作区检查 | 统一叠加 `is_sensitive_path()` |
| **`watch` `file` 探针** (`watch/probes.py`) | **仅检 `Path.home()` / `workspace`，无敏感路径校验** | **`local_path()` 与 `file()` 强制调用 `is_sensitive_path()` 且禁止符号链接逃逸，立即堵住漏洞** |
| `watch` `command` 探针 (`watch/probes.py`) | 仅靠 `shell` 手工审批 | 校验及执行前同样经过 `command_touches_sensitive()` |

---

## 4. 模块二：工具能力画像、`ActionAssessment` 与平台能力接口

### 4.1 `Tool` 声明式能力画像（消除 `available` / `handler` 双轨割裂）

在 `src/shiritaibot/core/__init__.py` 的 `Tool` dataclass 上补充声明式字段（全部带安全默认，兼容已有插件）：

```python
Visibility = Literal[
    "any",              # 所有有权限的会话（受 mode / chat 约束）
    "owner_any",        # 仅 Owner 触发（含 Owner 所在的 Agent 群聊）
    "owner_private",    # 仅 Owner 私聊 / WebUI / Background（严禁进入群聊）
    "foreground_owner", # 仅 Owner 前台私聊（排除 background / subagent / routine）
]
```

- 内置工具使用共享服务的可见性和参数范围。插件可继续声明 `Tool.visibility`。`Permissions.visibility_for()` 统一解析有效范围，并提供给工具目录和 WebUI。
- 工具自身保留业务校验。资源的归属、范围与输入身份由宿主提供的会话服务检查，避免重复判断调用者身份。
- 规范化 `Tool.category` 命名体系，并与 `Tool.plugin` 协同：
  - 内置工具按域归类：`core`、`files`、`shell`、`memory`、`knowledge`、`routine`、`watch`、`subagent`、`qq`、`feishu`、`meme`、`web`、`skills`。
  - 插件工具默认 `category = f"plugin:{plugin_id}"`（插件也可在 `metadata` / 注册时显式归类）。
  - MCP 工具沿用 `category = f"mcp:{server_id}"`（已在 `tools/deferred.py` 使用）。

### 4.2 参数感知评估器 `ActionAssessment`（取代 `permission_target` 特判）

在 `Tool` 上提供可选的纯函数钩子：

```python
@dataclass(frozen=True, slots=True)
class ActionAssessment:
    risk: ToolRisk | None = None        # None 表示沿用 tool.risk；不允许把风险降到低于策略允许的安全下限
    action_key: str = ""                # 归一化规则键，如 "shell:pytest" / "fs:write:src/" / "github:repo:owner/app"
    summary: str = ""                   # 0 Token 确定性一行操作摘要，供审批菜单直接使用
    delegate_tool: str | None = None    # 复合工具委托的目标工具名（替代 permission_target）
    delegate_args: dict[str, Any] | None = None
    sensitive_guard: str = ""           # 命中硬守卫时的原因码（非空时强制单次 manual 或 deny）
    safe_for_rule_grant: bool = False   # 是否允许生成细粒度规则免问（例如通过词法检查的简单 shell 命令）
```

典型工具的 `assess(ctx, args)` 行为示例：

| 工具 | `assess(ctx, args)` 输出 | 带来的直接收益 |
| --- | --- | --- |
| `shell` | 词法解析首命令与参数 → 检测敏感文件（置 `sensitive_guard`）→ 无管道/重定向/命令拼接的简单命令产出 `action_key="shell:pytest"`、`safe_for_rule_grant=True`、`summary="运行命令：pytest tests/..."` | 取代硬编码 `SENSITIVE_FILE` 特判；支持 `pytest *` 规则级放行；0 Token 审批摘要 |
| `watch_create` / `watch_test` / `watch_update` | `probe.type == "command"` → `delegate_tool="shell"`、`risk="dangerous"`；`probe.type == "tool"` → `delegate_tool=tool_name`；`probe.type == "http"` → `action_key=f"http:{host}"`、`summary="监听 https://..."` | **彻底移除 `Tool.permission_target` 与 `tools/__init__.py` 的特判逻辑** |
| `github_write` / `github_publish` | `action_key=f"github:{action}:{repo}"`、`summary=f"{action} on {repo}"` | 可按仓库/动作细粒度放行，且审批菜单零 Token 清晰可读 |
| `qq_message_send` 等 | `action_key=f"qq:{target}:{id}"`、`summary="向群/好友 xxx 发送消息"` | 审批菜单无需再调 `light` 模型解释简单发送动作 |

> **重要不变量**：`assess()` 是纯函数、无 I/O、无副作用；其返回的 `risk` 仅可在工具声明的允许范围内细化（例如复合工具按目标工具升级风险，或只读简单命令标记 `action_key` 交由显式规则放行），**不能单方面绕过硬守卫或用户显式设置的 `deny`**。

### 4.3 平台审批能力抽象（清除 `is_feishu_session` 硬编码）

将当前散落在 `auth/__init__.py` 与 `auth/menu.py` 的平台分支收口为统一的渠道能力描述（由 `ConfigService` / `AdapterHub` 按会话解析）：

```python
@dataclass(frozen=True, slots=True)
class ChannelApprovalCaps:
    inline_menu: bool = True            # 是否支持在当前聊天窗口直接用数字菜单审批
    cross_session_review: bool = True   # 是否允许审阅其他会话（如群聊/后台）的审批请求
    can_grant_permanent: bool = True    # 是否允许在菜单中直接写入永久免问
    force_chat_in_group: bool = False   # 群聊是否强制锁定 Chat 模式（如飞书群）
```

| 渠道 | `inline_menu` | `cross_session_review` | `can_grant_permanent` | `force_chat_in_group` |
| --- | --- | --- | --- | --- |
| WebUI (`web:*`) | `True`（另有 WebUI 面板） | `True` | `True` | `False` |
| OneBot 11 (`private:` / `group:`) | `True` | `True` | `True` | `False` |
| 飞书 (`feishu`) | `True`（仅绑定 Owner 私聊） | `False`（仅限本会话） | `False` | `True` |
| QQ 官方 (`qq_official`) | `True`（仅绑定 Owner 私聊） | `False`（仅限本会话） | `True` | `False` |

后续接入 Telegram / Discord / Slack 等新 Adapter 时，只需声明 `ChannelApprovalCaps`，无需再改动 `auth/` 核心逻辑。

---

## 5. 模块三：分层策略、细粒度规则与任务租约

### 5.1 策略配置模型扩展（向后兼容）

在 `src/shiritaibot/config/__init__.py` 中扩展 `ToolPolicy`（保留现有 `risks` 与 `tools`，旧配置无需迁移即可加载）：

```python
class PolicyRule(Model):
    id: str = Field(min_length=1, max_length=64)
    effect: ToolPermission                       # "deny" | "manual" | "auto" | "allow"
    tool: str = ""                               # 精确工具名或通配符，如 "shell" / "qq_*"（空表示不限）
    category: str = ""                           # 分组名，如 "qq" / "mcp:notion" / "plugin:github"
    action_prefix: str = ""                      # 匹配 ActionAssessment.action_key 前缀，如 "shell:pytest"
    read_only: bool | None = None                # True 表示仅匹配声明 read_only=True 的工具
    note: str = Field(default="", max_length=200)

class ToolPolicy(Model):
    risks: RiskPolicy = Field(default_factory=RiskPolicy)
    categories: dict[str, ToolPermission] = Field(default_factory=dict)
    tools: dict[str, ToolPermission] = Field(default_factory=dict)
    rules: list[PolicyRule] = Field(default_factory=list, max_length=100)
```

### 5.2 确定性策略求值顺序（含 `PermissionTrace`）

`Permissions.evaluate(ctx, tool, args)` 严格按以下顺序求值，全部 **0 Token** 完成，并产出结构化 `PermissionTrace`：

0. **策略分流**。先核验会话绑定。完全放行的可用工具按第 2 节直接执行，其余策略依次执行以下步骤。
1. **普通策略的前置检查**：
   - `adapter_context_valid(ctx)` / `subagent` 记忆 profile 一致性；
   - `mode != "agent"` 且非 `tool.chat` → `deny`；
   - `(ctx.background or ctx.routine_event)` 且 `tool.interactive` → `deny`；
   - 服务可见性和运行状态检查 → 不满足则 `deny`；
   - `ctx.allowed_tools` 白名单检查 → 不在集合中则 `deny`；
   - 兼容层：全局 `policy.denied_tools` 与 `policy.scope_tools` → 命中拒绝则 `deny`。
2. **参数评估与复合委托**：
   - 执行 `assessment = tool.assess(ctx, args)`（若无则构造默认 `ActionAssessment(risk=tool.risk)`）；
   - 若存在 `assessment.delegate_tool`：一并求值目标工具策略，最终取**更严格者**（`deny > manual > auto > allow`），并保证外层显式覆盖与目标工具限制同时生效。
3. **规则级 `deny`（永远优先于放行）**：
   - `profile.rules` 中任意匹配且 `effect == "deny"` → 立即 `deny`。
4. **策略层解析（从最具体到最通用）**：
   - 命中 `profile.rules`（按声明顺序取首条匹配的 `allow`/`auto`/`manual`）；
   - 否则命中 `profile.tools[tool.name]`；
   - 否则命中 `profile.categories[tool.category]`（MCP 工具支持 `mcp:<server>` 及总分组 `mcp`）；
   - 否则回落 `profile.risks.for_risk(effective_risk)`。
5. **租约与硬守卫收口**：
   - 若结果为 `manual` / `auto` 且未命中 `sensitive_guard` 且未置 `ctx.require_manual_approval`，检查活跃 `GrantLease`（命中则转为 `allow`）；
   - 若命中 `assessment.sensitive_guard`：
     - 对 `shell` 类工具：强制降级为不可免问的单次 `manual`（即使前面结果是 `allow` / `auto` / 租约命中）；
     - 对文件读取/上传类工具：直接 `deny`；
   - 若 `ctx.require_manual_approval` 为真：任何 `allow` / `auto` 均收紧为单次 `manual`。

```python
@dataclass(frozen=True, slots=True)
class PermissionTrace:
    decision: Literal["deny", "approve", "auto", "allow"]
    layer: str              # "visibility" | "guard" | "legacy" | "rule" | "lease" | "tool" | "category" | "risk"
    rule_id: str = ""
    effective_risk: str = ""
    action_key: str = ""
    sensitive_guard: str = ""
    reason: str = ""
```

### 5.3 Shell 规则匹配的词法安全守卫（防绕过关键）

允许 `action_prefix = "shell:pytest"` 这类细粒度规则时，**绝不能只做 `command.startswith("pytest")`**，否则 `pytest && rm -rf /` 或 `pytest $(cat master.key)` 会直接绕过！

`shell` 的 `assess()` 必须执行轻量词法安全扫描（复用 `plugin/github/main.py` 中 `add_commit_trailer` 已验证过的 shell 扫描器思路）：
- **禁止复合控制符**：一旦在引号外出现 `;`、`&`、`&&`、`||`、`|`、`\n`、`` ` ``、`$()`、`>`、`<`、heredoc `<<`，**立即置 `safe_for_rule_grant = False` 且 `action_key = "shell:compound"`**，绝不匹配任何单命令前缀放行规则！
- **禁止环境变量注入敏感执行**：如 `LD_PRELOAD=...`、`PYTHONPATH=...` 等前缀赋值时，不归入安全前缀。
- **敏感路径先检**：任何参数命中 `command_touches_sensitive()` 直接置 `sensitive_guard`，强制人工单次确认。
- **典型安全命令规范化**：仅对单条简单命令提取规范前缀，例如 `git status` → `shell:git:status`、`git diff` → `shell:git:diff`、`pytest ...` → `shell:pytest`、`ruff check ...` → `shell:ruff:check`。

### 5.4 任务/Goal 级租约（`GrantLease`）

把现有内存中孤立的 `quick: dict[(session, tool), float]` 升级为统一的租约抽象 `GrantLease`（仍为内存态，重启自动失效，不污染永久配置）：

```python
@dataclass(frozen=True, slots=True)
class GrantLease:
    id: str
    scope_kind: Literal["session", "turn", "goal"]
    scope_id: str                # session_id / turn_id / goal_id
    tool: str = ""
    category: str = ""
    action_prefix: str = ""      # 例如 "shell:pytest"（优先于整工具放行）
    expires_at: float = 0.0      # monotonic 或 epoch，超时自动失效
    granted_by: str = ""         # 授权来源菜单/WebUI
```

- **5 分钟规则租约**：在审批菜单针对 `shell:pytest` 点选后，只放行 `action_prefix="shell:pytest"` 5 分钟，其他 `shell` 命令（如 `rm`、`git push`）仍严格拦截。
- **Turn / Goal 任务租约**：针对密集多步任务（特别是 `/goal`），Owner 可在任务开始或首次审批时授予本次 Goal 的有界租约（例如“允许当前 Goal 运行 `pytest`/`ruff` 并写工作区文件，15 分钟或 Goal 结束即自动回收”），让整个循环在**热 KV Cache 窗口内一口气跑完**，避免反复暂停击穿缓存。
- **绝对边界**：租约对命中 `sensitive_guard` 或 `require_manual_approval` 的调用永不生效；Owner 随时可通过 `/grants` 或 `/stop` 撤销。

---

## 6. 模块四：审批交互与 Token 成本优化

在保持 [2026-11-09 审批交互设计](2026-11-09-approval-interaction-design.md) 手机友好、0 Token 数字快路径的前提下，做 4 项高收益修缮：

### 6.1 「带反馈拒批」：0 额外解析 Token 的自然纠偏通道

- **单条菜单**：保留 `1`（同意）、`2`（拒绝）、`3`（细粒度/5 分钟免问）、`4`（永久免问）；同时扩展 `ApprovalMenu.reply()` 识别 **`2 <反馈文本>`** 或 **`拒绝 <反馈文本>`**（纯正则切分，**0 LLM 调用**）。
- **批量菜单**：支持 **`2 <反馈文本>`** 批量拒绝并附带统一纠偏说明。
- **回流方式**：`Permissions.resolve(key, allow, feedback=...)` 将 `feedback` 传回等待中的 `check()`，作为结构化字段返回给主 Agent 的 tool result：
  ```json
  {"error": "主人拒绝了此次调用", "owner_feedback": "别用 --force，改新建分支再推"}
  ```
- **收益**：主 Agent 下一步原本就会处理 tool error，现在直接拿到主人的精确指示，不再盲猜重来，**同时提升交互自由度并减少重试 Token**。

### 6.2 细粒度选项优先于整工具裸奔

单条菜单的选项 `3` 改为动态适应 `ActionAssessment`：
- 当 `assessment.safe_for_rule_grant` 为真且 `assessment.action_key` 非空（如 `shell:pytest`）时：
  - `3 五分钟内同类命令（pytest）免问`
  - 永久授权（选项 `4`）也可选择按规则 `PolicyRule(tool="shell", action_prefix="shell:pytest", effect="allow")` 落盘，而不是把整个 `shell` 设为 `allow`！
- 当工具无细粒度 `action_key` 时，平滑退回原有“5 分钟内 / 以后 `<tool>` 免问”。

### 6.3 审批说明生成改为「0 Token 确定性优先 + 懒加载 `light`」

修复当前 `auth/menu.py:130` 对每条请求无条件调 `light` 模型的问题：
1. **0 Token 优先**：若 `assessment.summary` 已给出清晰的一行说明（覆盖 `shell` 短命令、`file_read`、`qq_*`、`github_*`、`routine_*`、`watch_*` 等绝大多数工具），直接渲染，**不触发任何 `light` LLM 调用**。
2. **复用同轮意图**：若主模型在发起 `tool_call` 的同一条 assistant 消息里已经输出了简短说明文本，优先截断复用作为“为什么”，0 额外调用。
3. **按需懒加载**：仅当工具参数晦涩/超长（如未知 MCP 工具、长脚本）且真正进入单条展示阶段时，才按需调用一次 `light` 模型（预算仍为 2 秒）；批量合批菜单在用户未点“看详情”前绝不为 N 条请求并发起 N 次 `light` 调用。

### 6.4 自动审批（`auto`）缓存升级

- 保留当前 60 秒精确 `(hash, turn, args)` 缓存；
- 对同一 `turn` 内、具有相同 `action_key` 且被声明为 `read_only=True` 的工具调用（例如连续对同一仓库执行多次 `github_read`），允许在同轮内复用已通过的 `auto_review` 结论，减少密集只读场景的重复审批模型开销。
- 写操作与非只读命令保持逐次完整参数审查（或走明确的 0 Token 确定性规则）。

---

## 7. 配置、API、命令与 WebUI 变更

### 7.1 配置文件与兼容性
- `config.toml` 中 `[policy.owner_default]` / `[policy.sessions."..."]` / `[policy.proactive_default]` 新增可选字段 `categories` 和 `rules`，默认 `{}` 与 `[]`。
- 旧字段 `policy.denied_tools` 和 `policy.scope_tools` 保持完全兼容；后续可在 WebUI 提供“一键转为规则”提示，不强行破坏旧配置。
- `approval_grant` 持久化记录增加可选 `action_prefix` / `rule_id` 字段，支持 `/grants` 统一展示与撤销工具级和规则级永久授权。

### 7.2 HTTP API
- `GET /api/tools?session=...` 响应中每个工具补充字段：
  - `category: string`
  - `read_only: boolean`
  - `visibility: string`
  - `trace: { decision, layer, rule_id, reason }`（直接告诉前端为什么允许/被拒）
- `POST /api/approvals/{key}` 请求体 `ApprovalInput` 新增可选字段 `feedback: str = ""`，让 WebUI 拒绝时也能附带纠偏意见。
- 新增 `POST /api/policy/explain`（可选调试接口）：输入 `(session, tool, args)` 返回完整 `PermissionTrace` 与 `ActionAssessment`，便于排查复杂规则。

### 7.3 斜杠命令
- `/tools`：默认改为**按 Category 分组摘要**输出（每组一行：分组名、工具数、当前生效策略与自定义数），告别 80+ 行刷屏；输入 `/tools <category>` 展开该组详情。
- 新增分组操作命令：
  - `/tools group <category> deny|manual|auto|allow|inherit`
  - `/tools rule add|list|remove ...`（或先在 WebUI + 审批菜单管理，斜杠命令提供查询与删除）
- `/grants`：同时列出工具级永久授权、规则级永久授权与当前活跃租约，支持 `/grants 撤销 <tool|rule_id>`。

### 7.4 WebUI（`ApprovalsPage.tsx`）
- **工具权限面板默认按 `category` / `plugin` / `mcp:<server>` 分组折叠**：
  - 组头直接提供该分组的统一策略下拉框（`继承风险 / 拒绝 / 人工 / 自动 / 允许`）；
  - 展开组后可对单个工具覆写，并直接显示每个工具的 `trace.layer` 标签（如“来自规则”“仅限主人私聊”“继承分组”）；
  - 保留搜索框与“仅看自定义”筛选，不再强迫用户在 80+ 扁平工具里逐页翻找。
- **新增「规则与活跃租约」卡片**：集中展示当前会话的 `PolicyRule`（如 `shell:pytest → allow`）与活跃 `GrantLease`，支持一键撤销。
- **待审批卡片**：拒绝按钮旁支持可选输入一句话反馈。

---

## 8. 与 Watch / Goal / Background Loop 的协同

本修缮直接打通后续主动性能力的权限底座，避免再为每个新特性写特判补丁：

- **Watch 复合授权**：`watch_test` / `watch_create` / `watch_update` 通过标准 `ActionAssessment(delegate_tool=...)` 接入权限层，删除 `Tool.permission_target` 特殊分支；同时 `watch` 的 `file` 探针通过 `auth/guards.py` 彻底封堵敏感文件泄露。
- **后台自主派生 Watch（未来扩展）**：当允许后台 Proactive Loop 在安全护栏下派生一次性 Watch 时，只需复用标准的 `visibility`、`proactive_default.categories["watch"]`、`ActionAssessment`（限定安全探针、`allow_private_http=False`）与 `chain_depth` 上限，无需在 `tools/__init__.py` 里再叠特殊豁免。
- **长程 `/goal` 协同**：`/goal` 可配合 `GrantLease(scope_kind="goal")` 在启动时获得有界租约，把密集开发验证循环控制在热 KV Cache 窗口内运行，结束即收回权限。

---

## 9. 竞态、安全边界与防退化约束

| 风险场景 | 防护约束 |
| --- | --- |
| **Shell 复合命令绕过前缀规则**（如 `pytest && rm -rf /`、``pytest `cat master.key` ``） | 词法扫描一旦发现引号外控制符、管道、重定向、子命令替换或多行，直接判定 `safe_for_rule_grant=False`，禁止命中任何前缀放行规则。 |
| **通过路径别名/符号链接绕过敏感文件守卫** | 所有文件类工具与 `watch` `file` 探针统一走 `guards.is_sensitive_path()`，在 `resolve()` 前后双检，并配合 `O_NOFOLLOW` / `is_symlink()` / `is_junction()` 检查。 |
| **审批等待期间策略被收紧或会话切回 Chat** | 沿用并强化 `check()` 在 `future` 返回后重跑 `evaluate()` 的二次校验；同时保留 `config.lock` + `resolve_lock` 串行化。 |
| **群聊或子代理借规则/租约越权** | `GrantLease` 与 `PolicyRule` 严格绑定会话作用域，不跨会话传播；`Tool.visibility = "owner_private"` 在群聊中于 L1 直接 `deny`，不受规则覆盖。 |
| **规则爆炸或误配导致死锁** | 限制单会话 `rules` 上限（100 条）；`deny` 规则恒优先；`sensitive_guard` 恒优先；`/tools reset` 一键恢复默认策略。 |
| **多审批并发与 `feedback` 错配** | `ApprovalMenu` 冻结批次的既有机制不变；`2 <反馈>` 仅作用于当前已展示的 `batch.shown` 条目，过期重排时按原有保护拒绝误落到新条目。 |

---

## 10. 分阶段实施路线与验收标准

### 各阶段共同的验收原则

**修改权限策略时，内置工具的业务代码原则上应当零修改。**

验收时检查变更差异。若仅调整权限预设、角色范围或审批规则，就需要在工具注册处或处理函数中增删授权判断，说明权限决策仍然分散，应将判断收回权限层。具体分工见第 2.2 节。

> 注：所有自动化测试均按 `AGENTS.md` 规范仅在本地编写和运行验证，不提交入库。

### Phase 0（P0，立即止血 — 安全补漏 + 零成本审批提效）
- **改动范围**：
  1. 新增 `src/shiritaibot/auth/guards.py`，统一 `is_sensitive_path()` 与 `command_touches_sensitive()`，迁移 `auth/__init__.py`、`auth/menu.py`、`tools/file_read.py`、`tools/qq.py`，并在 **`watch/probes.py` 接入敏感路径与符号链接拦截**。
  2. `ApprovalMenu` 与 `Permissions.resolve()` 支持 `2 <反馈>` / `拒绝 <反馈>`，将 `owner_feedback` 注入被拒工具的返回结果；`POST /api/approvals/{key}` 同步支持可选 `feedback`。
  3. 审批菜单引入零 Token 确定性摘要（覆盖 `shell`、文件、QQ、GitHub、Watch、Routine），并将 `light` 摘要改为仅在需要时懒加载，消除密集批处理的多余小模型调用。
- **验收**：
  - `watch_test` / `watch_create` 使用 `file` 探针尝试读取 `~/.ssh/id_rsa`、`.env`、`~/.shiritaibot/master.key`、`config.toml` 或指向它们的符号链接时全部被拒绝；
  - 手机/IM 回复 `2 别用 -f` 能立即拒批并把反馈传入主 Agent 的 tool result，且不触发额外 LLM 轮次；
  - 5 条并发 `shell` 审批合批时，`light` 解释模型调用次数从 5 次降至 0 次（有确定性摘要时）。

### Phase 1（P1，统一评估与分组治理 — 解决工具规模化与补丁堆积）
- **改动范围**：
  1. `Tool` 增加 `visibility` 与 `assess` 钩子；统一清理散落在各 `handler` 里的重复 `ownerOnly` 检查（使其与可见性同源）；用 `assess(delegate_tool=...)` 替代 `Tool.permission_target` 与 `tools/__init__.py` 特判。
  2. `Permissions.evaluate()` 返回 `(decision, PermissionTrace)`；`ToolPolicy` 新增 `categories` 分组覆写。
  3. 抽取 `ChannelApprovalCaps`，清除 `auth/__init__.py` 与 `auth/menu.py` 中散落的 `is_feishu_session` / `is_qq_official_session` 硬编码。
  4. 更新 `/api/tools`、`/tools` 分组输出、WebUI `ApprovalsPage.tsx` 按分组折叠展示与整组授权。
- **验收**：
  - 群聊中 `owner_private` 工具在 `/api/tools` 与模型工具列表中均正确标记/隐藏，不再出现“可见但调用报错”；
  - 旧 `config.toml`（无 `categories` / `rules`）无损加载；
  - 通过分组策略可一键控制全部 `qq` 或指定 `mcp:<server>` 工具权限，单工具覆写优先级高于分组。

### Phase 2（P2，细粒度规则与任务租约 — 根治密集审批与 KV Cache 击穿）
- **改动范围**：
  1. `ToolPolicy` 接入 `rules: list[PolicyRule]` 与 Shell 词法安全扫描器；
  2. 内存 `quick` 升级为统一 `GrantLease`（支持会话规则租约与 Turn / Goal 级任务租约）；
  3. 单条审批菜单选项 `3` / `4` 优先提供细粒度规则授权（如 `shell:pytest`），`/grants` 与 WebUI 支持规则与租约的查看和撤销。
- **验收**：
  - 放行 `shell:pytest` 后，`pytest tests/test_a.py` 零 Token 自动放行，但 `pytest && rm -rf /`、`pytest; cat config.toml`、`pytest $(whoami)` 全部被拦截；
  - 命中 `sensitive_guard` 的命令在普通策略下强制单次人工确认，完全放行时不创建审批记录；
  - Goal 租约在 `/goal clear`、`/stop`、完成或超时后立即失效，不泄漏到后续普通对话。

### Phase 3（P3，可观测性与自适应建议）
- **改动范围**：
  - 在审批审计日志与 `statistics` 中记录规则命中率、人工审批等待时长与暂停导致的缓存重算估算；
  - 当同一规则键被主人连续多次人工批准时，在对话或 WebUI 温和提示是否固化为显式 `PolicyRule`（始终需主人显式确认，绝不自动提权）。
