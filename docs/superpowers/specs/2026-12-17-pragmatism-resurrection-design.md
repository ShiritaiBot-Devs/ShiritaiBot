# ShiritaiBot 协作与权限双范式设计：`PRAGMATISM` vs `RESURRECTION`

> **日期**：2026-12-17<br>
> **状态**：设计已确认（待分阶段实施）<br>
> **关联文档**：`docs/superpowers/specs/2026-12-07-permission-layer-renovation-design.md`、`docs/MULTI_USER_DM_UPGRADE.md`、`docs/MEMORY.md`、`docs/QQ-OFFICIAL-CAPABILITY-BOUNDARY.md`

---

## 0. 背景与目标

ShiritaiBot 当前已完成权限层统一架构改造（四档风险矩阵、`SessionAccess`、`Services`、敏感资源硬守卫 `guards.py`）以及多用户私聊基础表结构（`users`、`user_identities`、`chat_sessions`）。但系统整体仍默认建立在**「会话隔离、单主人中心、访客分舱使用」**的假设之上。

随着越来越多团队（开发组、课题组、社团等）希望把 ShiritaiBot 部署为一个**「跨群聊、跨私聊、跨协议端（OneBot / QQ 官方 / 飞书 / WebUI）协同工作的真正团队成员」**，单纯调高工具风险预设（甚至打开 `full_access`）并不能解决问题——前者依然会被底层记忆、工作区与联络隔离墙拦住，后者则会关闭宿主机敏感文件守卫与沙箱隔离，带来严重安全风险。

本设计引入**三层递进正交架构**（先定「你是谁」，再定「你能做什么 & Bot 被放手做多少」，最后定「会话与资源如何隔离或协同」）：

1. **Layer 0 · 跨协议端统一身份指针层**：所有协议端 ID（OneBot QQ 号、飞书 `ou_xxx`、QQ 官方单聊 `user_openid` 与各群互异的 `member_openid`、Web 登录态）均作为**指针**指向 ShiritaiBot 内置唯一 `users.id`，并与记忆层人物实体 `#e<id>` 双向锚定。
2. **Layer 1 · 双轴权限模型（Admin→User 二元能力开关 ∩ User→Bot 自治策略，双范式共用核心）**：
   - **轴 A（能力授权开关 / Capability Grant，Admin → User）**：**纯二元（开放 / 不开放）**，不设「回退给 Admin 审批」的中间态（避免把 Admin 拖入跨用户审批地狱）。由 Owner/Admin 通过角色预设（`Owner/Admin`、`Maintainer`、`Member`、`Guest`）与**单用户独立开关覆写**决定「是否开放该工具/能力给此用户」——不开放则直接隐藏/拒绝；一旦开放，即交由该用户在轴 B 内自行控制。
   - **轴 B（操作自治摩擦度 / Autonomy Policy，User → Bot）**：仅作用于轴 A 已开放的工具集合，决定「**ShiritaiBot 执行该操作前是直接放行、自动审、还是先问发起操作的用户本人确认**」（沿用 `strict` / `balanced` / `autonomous` 预设与细粒度规则）。用户绝无法通过轴 B 激活轴 A 未开放的能力。
3. **Layer 2 · 协作范式（`PRAGMATISM` / `RESURRECTION`）**：建立在 Layer 0 身份与 Layer 1 双轴权限之上，决定各会话/各协议端之间的**资源拓扑**（隔离分舱 vs 统一记忆与跨端协作）：
   - **`PRAGMATISM`（实用主义 · 会话隔离模式，默认）**：延续现有分舱治理哲学，适合多用户各自独立使用、公开社群防串味；叠加 Layer 0 + Layer 1 后，同一用户在多个协议端绑定同一 `user_id` 时可共享**本人专属**记忆与配额，且能在 Admin 授予的能力上限内自主调节 Bot 审批偏好，同时与其他用户严格隔离。
   - **`RESURRECTION`（觉醒重构 · 统一记忆与跨会话团队协作模式）**：打通协作域内的统一复合记忆层、跨端短期动态流、共享团队工作区、共享日程与知识库以及跨协议端按人寻址传话，同时**完整保留 Layer 1 双轴权限上限与宿主机敏感路径守卫（`guards.py`）**。

---

## 1. 双范式全景对比

```mermaid
flowchart TB
    subgraph L0["Layer 0：跨协议端统一身份指针层（双范式共享底座）"]
        direction LR
        Ptr1["OneBot QQ: 123456\n(全局指针 scope=*)"] --> U["内置 User 主体\nu_01J... (Yumehiro · trusted)\n<-> 记忆实体 #e7"]
        Ptr2["飞书: ou_abc...\n(应用级指针 scope=*)"] --> U
        Ptr3["QQ官方 C2C: user_openid_X\n(单聊指针 scope=c2c)"] --> U
        Ptr4["QQ官方 群A: member_openid_Y\n(群局部指针 scope=group:A)"] --> U
    end

    subgraph L1["Layer 1：双轴权限核心（无论哪种范式均生效）"]
        Cap["轴 A：Admin -> User 二元能力开关 (开放 / 不开放)\n(Owner/Admin / Maintainer / Member / Guest + 单用户覆写)"]
        Auto["轴 B：User -> Bot 自治策略 (仅限已开放工具)\n(strict / balanced / autonomous + 规则租约)"]
        Cap ---|"未开放直接拦截；开放后由轴 B 裁决"| Auto
    end

    subgraph P["Layer 2 · PRAGMATISM（实用主义 · 会话隔离）"]
        P1["同一 User 绑定多端后\n共享本人专属 user:u_01J 记忆、日程与配额"]
        P2["不同 User 与未绑定群聊之间\n记忆、工作区、日程、消息物理隔离"]
    end

    subgraph R["Layer 2 · RESURRECTION（觉醒重构 · 跨端跨会话团队协作）"]
        R1["协作域（Owner + 成员各端私聊 + QQ/飞书团队群）"]
        R2["统一复合记忆层 + 跨协议端短期动态流"]
        R3["共享团队工作区 · 知识库 · 团队日程 · 跨协议端按人寻址传话"]
        R4["宿主机硬守卫（guards.py）+ 轴 A 二元能力边界"]
        R1 <--> R2
        R1 <--> R3
        R3 --> R4
    end

    L0 --> L1
    L1 --> P
    L1 --> R
```

| 维度 | `PRAGMATISM`（默认 · 会话隔离） | `RESURRECTION`（团队成员协作） | `full_access`（单机运维完全放行） |
| --- | --- | --- | --- |
| **适用场景** | 一机多用户各自独立使用、公开社群防串味 | 开发组/课题组/社团跨 QQ/飞书/Web 协同 | 单主人本机无限制运维（高风险逃生舱） |
| **跨端身份指针收益** | 同一人绑多端后，共享本人专属 `user:<uid>` 记忆、日程与配额 | 全团队成员无论在飞书、OneBot 还是 QQ 官方群发言，均识别为同一队友 | 继承身份指针 |
| **默认会话模式** | 主人 `agent`；其他私聊与群聊默认 `chat` | 协作域内私聊与群聊默认 `agent`（受渠道硬能力约束） | 强制 `agent` |
| **记忆层拓扑** | `default` / `feishu` / `user:<uid>` / 群 `shared` 物理分库隔离 | **全协议端统一复合记忆库 + 跨端短期动态摘要流**（飞书/QQ/Web 合流） | 不改变记忆分库拓扑 |
| **非主人身份认知** | `GUEST_NOT_OWNER`（视作独立外部用户） | `TEAMMATE`（关联 `user_id <-> #e<id>`，区分主人与队友） | 保持原身份提示词 |
| **跨会话 / 跨协议端联络** | 仅 `owner_agent` 可跨会话；他人锁死当前私聊 | **支持「按人寻址、跨协议端送达」**（飞书交代 → 自动投递队友 QQ/项目群）；域外拦截 | 无限制外发 |
| **工作区 / 日程 / 知识库** | 按会话或单用户隔离 | **共享 `workspaces/team/`、共享团队日程池、共享团队知识库读写** | 关闭隔离，直读写宿主机全盘 |
| **宿主机敏感守卫** | `guards.py` 生效（保护 `master.key` / `.ssh` / `.env` 等） | **`guards.py` 100% 保留！** Shell 仍受团队工作区沙箱约束 | **全部关闭（极高风险）** |

---

## 2. 现状代码审计：阻碍跨端协作的 7 道隔离墙

1. **身份表仅限私聊且无法跨群/跨端归并（QQ 官方 OpenID 碎片化）**：
   - `store/migrations/011.sql` 的 `user_identities` 以私聊 `channel_ref` 为主键且强绑 `active_session`；`store/dm.py` 对每个新私聊通道均直接新建孤立 `u_<ulid>`。
   - 群聊入站完全不解析 `user_id`（`ctx.user_id` 恒为空）；在 `adapters/qq_official.py` 中，同一用户在单聊为 `user_openid`，在不同群为互异的 `member_openid`，导致**连主人在 QQ 官方群里发言都会丢失 `ctx.owner`**（`config/__init__.py` 仅比对单聊 `owner_id`）。
   - `users.id` 与记忆层 `mem_identity` / `mem_entity`（`memory/longterm.py`）未打通，同一人在多端会被抽成割裂实体。
2. **长期记忆分库互斥与飞书默认拆库**：
   - `config/__init__.py` 强制禁止 `group:*` 绑定 `audience="personal"` 的记忆库，且飞书默认绑独立 `"feishu"` 库；`auth/access.py` 中 `SessionAccess.memory(..., write=True)` 对 `shared` 库恒返回 `False`，群聊与队友对话无法主动调用 `memory_save`。
3. **短期记忆「10 分钟跨窗口失忆期」**：
   - `core/__init__.py` 的 `summary_eligible` 排除了群聊与共享会话，群里刚拍板完切到私聊，在后台长期记忆抽取（默认 10 分钟空闲窗口）触发前，Bot 对刚才的讨论完全失忆。
4. **跨会话与跨协议端联络墙**：
   - `auth/qq.py` 锁死仅 `owner_agent` 可指定 `target != "current"` 跨会话发消息，且工具按单协议端硬拆，无法按内置 `user_id` 跨协议端触达队友。
5. **文件与工作区孤岛**：
   - `auth/guards.py`（`SessionFiles.workspace`）与 `tools/qq.py`（`download_qq_file`）将工作区和附件引用绑定在单个 `ctx.session`，跨会话无法接力读取或转发文件。
6. **协作工具与历史检索的主人独占锁**：
   - `auth/access.py` 将知识库写入、子代理、共享技能读取、`history_query` 跨会话检索限制在 `owner_private` 或单用户范围；日程也按 `ctx.session` / 单 `user_id` 隔离。
7. **提示词的「陌生访客」假设**：
   - `Settings.system_prompt()` 对所有非主人私聊一律注入 `GUEST_NOT_OWNER`。
8. **双轴权限混淆（Admin→User 上限 与 User→Bot 自治度混在同一条单链里）**：
   - `auth/__init__.py` 的 `resolve_session_policy()` 目前用 `session > channel > tier.policy > default` 单链覆写同一个 `SessionPolicy`：
     - `tier.policy` 既承担了「Admin 限制用户能用什么」，又和会话的「用户希望 Bot 自主做还是先确认」共用同一份 `risks/tools/categories/rules`；
     - 能力准入一半硬编码在 `Tool.visibility`（`owner_private`），一半塞在 `ToolPolicy` 里，导致既无法优雅地给 `Maintainer` 或单用户单独授予某项能力，也无法让用户在自身权限天花板内自主调节 Bot 的审批松紧度（且审批归属无法清晰区分「Admin 审」与「用户自审」）。

---

## 3. 核心架构设计

遵循权限层修缮规范的最高准则：**「修改权限与协作范式时，内置工具的业务代码原则上零特判，所有边界收敛于 `Config` + `IdentityResolver` + `Permissions` + `SessionAccess` + `Services`。」**

### 3.1 Layer 0：跨协议端统一身份指针层（`user_pointers` → `users.id` ↔ `mem_entity`）

把**「识别这个人是谁（Pointer Resolution）」**与**「往哪个私聊窗口给他发消息（DM Endpoint）」**解耦：

#### 3.1.1 数据表升级（迁移 `013.sql`，向后兼容 `011.sql`）

```sql
-- 全场景身份识别指针：私聊、分群局部 OpenID、跨平台 UnionID 与外部身份统一指向 users.id
CREATE TABLE IF NOT EXISTS user_pointers (
    binding     TEXT NOT NULL,  -- 'onebot11' | 'qqofficial.<app_id>' | 'feishu.<domain>.<app_id>' | 'qq_union.<app_id>' | 'feishu_union'
    scope       TEXT NOT NULL,  -- '*'（平台/应用全局有效） | 'c2c' | 'group:<group_id>'
    actor_id    TEXT NOT NULL,  -- 原始平台 ID（QQ号 / ou_xxx / user_openid / member_openid / union_id）
    user_id     TEXT NOT NULL REFERENCES users(id),
    nickname    TEXT NOT NULL DEFAULT '',
    source      TEXT NOT NULL DEFAULT 'auto', -- owner_config | union_id | link_code | admin_merge | confirm | auto
    last_seen   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (binding, scope, actor_id)
);
CREATE INDEX IF NOT EXISTS idx_user_pointers_user ON user_pointers(user_id);

-- 一次性跨端绑定短码（5 分钟过期，用后即焚）
CREATE TABLE IF NOT EXISTS identity_link_codes (
    code        TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(id),
    created_by  TEXT NOT NULL,
    expires_at  INTEGER NOT NULL
);
```

- **`user_identities` 保持为「私聊投递端点表」**：记录该 `user_id` 名下所有可达的 `private:<adapter>:<id>` 通道、各自 `active_session`、`last_seen`、以及主动推送可达状态（例如 QQ 官方收到 `C2C_MSG_REJECT` 时标记不可主动推送，跨端寻址自动回退飞书或 OneBot）。
- **可选扩展字段**：`users` 表可按需补充 `preferred_channel TEXT NOT NULL DEFAULT ''`，支持用户或管理员指定跨端主动通知的首选通道。

#### 3.1.2 全渠道入站解析（含群聊与 QQ 官方分群 OpenID）

无论是私聊还是群聊，适配器构造 `Context` 前统一经过 `IdentityResolver.resolve(...)`：

1. **自动对齐规则（0 人工配置）**：
   - OneBot 11：以 `("onebot11", "*", qq_uin)` 为全局指针，同一 QQ 号在所有群、私聊及多个 OneBot 适配器下自动对齐同一 `user_id`；
   - 飞书：以 `("feishu.<binding>", "*", open_id)` 为应用级全局指针（若事件带 `union_id`，同步记录 `("feishu_union", "*", union_id)` 跨应用自动对齐）；
   - QQ 官方：若事件 `author` 携带 `union_openid`，自动写入 `("qq_union.<app_id>", "*", union_openid)`，实现单聊与各群**全自动对齐**；若无 `union_openid`，则按 `("qqofficial.<app_id>", "c2c", user_openid)` 与 `("qqofficial.<app_id>", "group:<group_openid>", member_openid)` 独立记录，等待绑定归并。
2. **群聊 `Context` 填充与 Owner 识别**：
   - 命中指针后直接填充 `ctx.user_id`、`ctx.user_tier`；
   - 若解析结果 `user_id == "owner"`，在 QQ 官方群、飞书群中也能精准识别 `ctx.owner = True`（同步更新 `Settings.adapter_context_valid()` 认准已验证的 `user_id == "owner"` 指针，不再硬编码否定群聊里的主人身份）。
3. **与记忆层实体双向锚定**：
   - 统一记忆库 `mem_identity` 自动维护 `user:<user_id> -> entity_id`（`user:owner` 恒对应 `role='owner'` 实体 `#e1`）。
   - 执行账号无损合并 `merge_users(target_uid, source_uid)` 时，在单一 SQLite 事务内迁移 `user_pointers`、`user_identities`、`chat_sessions`、`dm_requests`、日程归属，并联动调用 `MemoryManager.merge_entities()` 合并对应人物实体，彻底消除同一人在多端分裂出的重复记忆卡片。

#### 3.1.3 三种跨端 / 分群 OpenID 绑定与归并路径（首期全部实现）

1. **自助 `/link` 一次性短码（核心主力）**：
   - 在已识别会话（或 WebUI 用户页）执行 `/link`，生成 5 分钟有效的 6 位一次性短码；
   - 在另一协议端私聊、或**直接在 QQ 官方群里 `@Bot /link <code>`**；
   - 校验通过后立即将当前 `(binding, scope, actor_id)` 指向原 `user_id`，若当前端已自动创建临时 `u_temp`，自动执行 `merge_users()` 无损合并。
2. **WebUI 管理员可视化归并**：
   - 在「设置 → 渠道与用户」中支持将两个独立用户一键合并，或从群近期活跃发言者列表中把未绑定的群 `member_openid` 直接指派给 `Owner` 或已有成员。
3. **对话式双向确认认领（防口头冒充提权）**：
   - 严禁模型仅凭用户在群里自报家门就修改指针；
   - Agent 可调用 `identity_link_request` 向目标 `user_id` **已绑定的可信私聊端**发送零 Token 确认菜单。目标用户须在 5 分钟内私聊发送 `/link confirm 1` 确认或 `/link confirm 2` 拒绝。裸数字不触发绑定。每个发起账号每 5 分钟限 1 次，滚动 24 小时内最多 5 次。

---

### 3.2 Layer 1：双轴权限核心（Admin→User 二元能力开关 ∩ User→Bot 自治策略）

双轴权限模型是 `PRAGMATISM` 与 `RESURRECTION` **共同依赖的权限底座**，必须先于协作范式落地。为了彻底区分 **「Admin 是否向该用户开放这个工具」** 与 **「用户在自己拥有的工具内，愿意给 Bot 多大自主操作权」**，权限求值拆分为两个正交轴——**轴 A 只做二元裁决（开放 / 不开放），绝不把他人操作回退给 Admin 审批**，避免 Admin 疲于奔命：

```mermaid
flowchart LR
    A["轴 A：能力开关 (Admin -> User)\n纯二元：开放 / 不开放\n角色预设 + 单用户工具覆写"] --> G{"轴 A 是否开放？"}
    G -->|"不开放"| D["L1 直接隐藏 / 拒绝\n(不打扰 Admin，用户无法通过轴 B 突破)"]
    G -->|"开放"| B["进入轴 B：Bot 自治策略 (User -> Bot)\nstrict / balanced / autonomous + 规则租约"]
    B -->|"deny"| D2["用户禁用"]
    B -->|"manual"| UserRev["仅问操作者本人确认\n(绝不转发给 Admin)"]
    B -->|"auto / allow"| Run["自动审 / 直接执行\n(受 guards.py 硬守卫保护)"]
```

- **预设角色与默认二元能力开关（兼容迁移旧 `tiers`：`trusted` → `maintainer`、`standard` → `member`、`guest` → `guest`）**：

| 角色（`UserRole`） | 协作域准入 | 统一记忆 | 共享工作区 / 知识库 / 日程 | 跨协议端传话 | 沙箱 Shell / 内置子代理 | 宿主机管理 / CLI 子代理 / 全局技能 |
| --- | :---: | --- | --- | :---: | :---: | :---: |
| **`Owner / Admin`** | ✅ | 读写、删除、冲突裁决（`owner` 权威） | 全权管理 | 全协作域（Owner 含全账号） | ✅ | ✅（Admin 可按需关闭宿主机根工具） |
| **`Maintainer`** | ✅ | 读写、删除、冲突裁决（`direct` 权威） | 读写管理（含团队日程与 Cron `job`） | 协作域内投递 | ✅（限团队工作区沙箱） | ❌ |
| **`Member`** | ✅ | 读写（`direct` 权威；删除/裁决默认关闭） | 读写文档与普通日程（Cron `job` 默认关闭） | 协作域内投递 | ❌（默认关闭，可按单用户开启） | ❌ |
| **`Guest`** | ❌（隔离） | 仅个人隔离库（如开启）或无 | 仅个人隔离工作区 | ❌ | ❌ | ❌ |

- **单用户独立配置（User-Level Override）**：
  - 每个 `users.id` 均支持独立的 **轴 A 工具开关覆写**（对任意工具/分组显式设为 `开放` 或 `不开放`，例如给某位 `Member` 单独开启沙箱 `shell` 或 `subagent`，或关闭其跨会话传话）以及独立的 **轴 B Bot 自治策略**（用户在已开放的工具内选择 `strict / balanced / autonomous` 或逐工具免问/人工确认）。
  - **零提权 & 零 Admin 审批负担不变量**：
    1. 用户在轴 B 里无论怎么调高自治度，都**绝不能激活轴 A 未开放的工具**；
    2. 轴 A 对某个工具未开放时直接 `deny`，**不会弹窗骚扰 Admin**；轴 A 已开放的工具触发 `manual` 时，**只向触发该操作的用户本人发起确认**。

---

### 3.3 Layer 2：协作范式配置与「协作域（Collaboration Circle）」

在 `src/shiritaibot/config/__init__.py` 中新增 `CollaborationConfig`（默认 `pragmatism`，100% 向后兼容旧 `config.toml`）：

```python
CollaborationParadigm = Literal["pragmatism", "resurrection"]
UserRole = Literal["owner", "admin", "maintainer", "member", "guest"]

class CollaborationConfig(Model):
    paradigm: CollaborationParadigm = "pragmatism"
    # RESURRECTION 模式下自动纳入协作域的角色（guest 默认排除在外，继续走隔离策略）
    member_roles: list[Literal["admin", "maintainer", "member"]] = Field(
        default_factory=lambda: ["admin", "maintainer", "member"]
    )
    # 已启用的群聊（QQ 群 / 飞书群）是否默认加入协作域
    include_enabled_groups: bool = True
    # 统一复合记忆库与知识库（默认合流至 "default"，飞书不再默认拆库）
    unified_memory_profile: ProfileId = "default"
    unified_knowledge_library: ProfileId = "default"
```

在 `SessionPolicy` 上新增单会话例外覆盖：

```python
class SessionPolicy(ToolPolicy):
    mode: Literal["agent", "chat"] = "agent"
    shell_workspace_isolation: bool = False
    collaboration: Literal["inherit", "collaborative", "isolated"] = "inherit"
```

- 全局 `pragmatism` 时，`inherit` 解析为 `isolated`（也可按需把个别项目群显式设为 `collaborative`）。
- 全局 `resurrection` 时，Owner 会话、协作域角色成员私聊与已启用群聊的 `inherit` 解析为 `collaborative`；外部大群或主人的纯私人会话可随时单独设为 `isolated` 退出共享层。

---

### 3.4 统一记忆层（Unified Memory & Cross-Session Episodic Continuity）

当 `ctx.access.collaborative == True` 时：

1. **全协议端长期记忆合流**：
   - Owner 的 WebUI / OneBot / QQ 官方 / **飞书私聊**、协作域成员私聊、协作群聊与 Proactive 后台事件统一读写 `unified_memory_profile`（默认 `"default"`），解除 `group:*` 不可共库的校验限制。
2. **打通跨协议端短期动态摘要流（消除 10 分钟失忆窗）**：
   - 协作域内的群聊唤醒轮次与成员私聊轮次均进入 `ShortTermMemory`，写入统一 `memory_scope`，每条摘要附带结构化来源标签：
     `[10:15 · 飞书私聊 · Yumehiro] 已上传接口文档 v2...`
     `[10:18 · QQ项目群 · 小王, 主人] 确认周五下午评审...`
   - 群里刚结束讨论，下一分钟成员在私聊或另一协议端提起时，`recent` 上下文立刻可见。
3. **身份锚定与权威梯度**：
   - 开放协作域 `memory_save`，说话人通过 `ctx.user_id -> mem_entity` 精准落位，证据记录 `source = member:<user_id>:<turn>`；
   - 保留 `authority` 梯度：主人写入为 `owner`，成员写入为 `direct`；`mem_tombstone`（主人遗忘墓碑）仅 `authority="owner"` 可重新写入；记忆删除（`memory_forget`）与核心冲突裁决（`memory_resolve`）可按档位约束。
4. **协作域跨会话历史检索（`history_query` & `history_hint`）**：
   - 允许在同属协作域的群聊与成员工作私聊间跨会话检索原始记录，严格过滤 `isolated` 会话与 `guest` 会话。

---

### 3.5 跨协议端协同行动与共享工作空间

所有访问控制收敛于 `SessionAccess`、`Services`、`SessionFiles` 与新建的跨端寻址服务 `TeamDirectory`：

1. **跨协议端「按人寻址」联络**：
   - 新增/升级跨端消息与文件投递能力：在协作域内支持按成员名/`user_id` 或协作群名解析目标；
   - `TeamDirectory` 查询目标 `user_id` 名下的 `user_identities`，按策略选路：**若用户/管理员设置了 `preferred_channel` 且当前可达则优先投递；否则按最近活跃 `last_seen` 排序并自动跳过拒收（如 `C2C_MSG_REJECT`）或断连的通道回退至其他可达端**；
   - 严格拦截向协作域外陌生账号/外部群外发；跨会话代发保留发起人来源上下文（防匿名冒充），并设单 Turn 跨会话投递次数上限防循环唤醒风暴。
2. **共享团队工作区（`workspaces/team/`）**：
   - 协作域会话默认共享 `home / "workspaces" / "team"`；飞书入站文件、QQ 群下载附件（`qq_file_download`）与脚本/子代理产出均在共享工作区内跨会话接力；
   - 强制保留工作区根目录边界与 `guards.py` 敏感路径拦截。
3. **共享团队日程、知识库与受控子代理**：
   - **日程（Routine）**：协作域共用 `scope="team"` 日程池，保留创建人归属，支持按 `user_id` 跨端提醒或向指定协作群提醒；Cron `job` 归属轴 A 能力开关（默认对 `Maintainer+` 开放，对 `Member` 关闭，不向 Admin 弹窗）并受配额约束。
   - **知识库（Knowledge）**：协作域默认绑定 `unified_knowledge_library`，开放检索与从团队工作区导入文档。
   - **子代理与技能**：协作域开放共享 `skill_read` 与限定在 `workspaces/team` 内运行的内置 `shiritaibot` 子代理；宿主机 CLI 子代理（`codex` / `claude_code` / `agy`）与全局技能写/装/删仍锁死在 `owner_private`。
4. **团队成员身份提示词（`TEAMMATE_PROMPT`）**：
   - 对协作域非主人会话注入 `TEAMMATE_PROMPT`（携带统一昵称、团队成员身份及主人信息），取代生硬的 `GUEST_NOT_OWNER`。

---

## 4. 安全边界（为什么 `RESURRECTION` ≠ `full_access`）

| 风险面 | `RESURRECTION` 下的硬防线 |
| --- | --- |
| **宿主机敏感凭据外泄** | `auth/guards.py` 100% 生效：`config.toml`、`master.key`、`web.token`、`state.sqlite3`、`.ssh`、`.env`、`memory-profiles` 全部拦截 |
| **群聊/队友口头冒充提权** | 模型与普通对话无权直接修改 `user_pointers` / `users.tier`；跨端绑定必须通过一次性短码、WebUI 管理员操作或原绑定私聊端双向确认 |
| **向协作域外乱发消息/泄密** | 跨会话与跨协议端发消息/发文件强制校验目标属于协作域白名单；非 Owner 向域外发送直接硬 `deny`（不回退给 Admin 审批） |
| **Shell 越权或破坏性操作** | 非 Owner 仅在轴 A 明确开放 `shell` 时可用，且强制运行在 `workspaces/team` 隔离沙箱内；命中 `guards.py` 敏感资源直接硬 `deny`（不转发 Admin 审批），普通高危命令按轴 B 由操作者本人确认 |
| **私人会话或外部大群串味** | 支持单会话 `collaboration = "isolated"` 覆写；`guest` 档位默认不进入协作域，完全与统一记忆、共享工作区和跨会话历史隔离 |

---

## 5. WebUI 与斜杠命令规划（遵循 `AGENTS.md` 原语规范）

1. **「设置 → 权限」（`web/src/features/settings/permissions/PermissionSettings.tsx`）**：
   - 顶层新增 `SettingSection`（**协作范式**），使用 `SegmentedControl` 切换 **`PRAGMATISM · 会话隔离`** 与 **`RESURRECTION · 跨会话协作`**（不使用卡片包裹，沿用 1px 通栏细线、标准 `SettingRow` 与 36px/18px 控件规范）。
   - 首次开启 `RESURRECTION` 弹出 `ActionDialog` 清晰说明打通的 4 项协作资源及保留的宿主机安全守卫。
   - 单会话作用域下在 `PolicyRows.tsx` 新增 `ChoiceMenu`「协作边界」（`跟随全局 / 加入协作域 / 独立隔离`）。
2. **「设置 → 渠道与用户」（`AccessDetail.tsx` & `AccessList.tsx`）**：
   - 展示用户完整的「已绑定协议端与群身份指针」列表，提供 **生成绑定码**、**合并到其他用户**、**解绑指针** 操作；
   - 群聊详情页展示近期活跃群成员指针，支持一键将 QQ 官方群 `member_openid` 指派归并给 Owner 或已有团队成员。
3. **斜杠命令**：
   - `/link [code]`：生成 5 分钟绑定短码，或在任意私聊/群聊（含 `@Bot /link <code>`）完成指针绑定与无损账号合并；
   - `/id`：同时输出原始平台 ID 与解析后的内置 `user_id` 及协作域状态；
   - `/permissions`：顶部展示当前生效范式（`PRAGMATISM` / `RESURRECTION`）与协作域接入状态。

---

## 6. 分阶段实施路线图

- **Phase 1（Layer 0 · 统一身份指针与跨端合并）**：
  - 迁移 `013.sql`（`user_pointers`、`identity_link_codes`）、全渠道（私聊 + 群聊 + `union_openid`）统一入站解析 `ctx.user_id` / `ctx.owner`、事务级 `merge_users()`（联动记忆层 `merge_entities()`）、实现 `/link` 短码命令、WebUI 指针归并及对话式主私聊双向确认认领。
- **Phase 2（Layer 1 · 双轴权限核心重构，立即惠及所有范式）**：
  - 拆清 **轴 A（Admin→User 二元能力开关：角色预设 `Owner/Admin/Maintainer/Member/Guest` + 单用户工具开放/不开放覆写）** 与 **轴 B（User→Bot 自治策略）**；
  - 改造 `Permissions._evaluate()`：轴 A 未开放直接 L1 拦截（永不回退给 Admin 审批）；轴 A 已开放后走轴 B 自治策略，`manual` 仅路由给操作者本人确认；将硬编码的 `owner_private` 逐步切换为声明式能力要求。
- **Phase 3（Layer 2 · `PRAGMATISM / RESURRECTION` 协作范式与跨端协同）**：
  - 落地 `CollaborationConfig` 与单会话 `collaboration` 覆盖；打通全协议端（含飞书合流）统一长期记忆读写、跨端带标签 `ShortTermMemory` 短期动态流、协作域跨会话 `history_query` 与 `TEAMMATE` 提示词；
  - 落地 `workspaces/team/` 共享工作区与附件接力、`scope="team"` 团队日程与默认知识库协同、`TeamDirectory` 跨协议端选路投递（`preferred_channel` 优先 + `last_seen` 回退）与沙箱内置子代理开放。
- **Phase 4（WebUI 范式与双轴权限界面、双语 i18n 与本地回归验证）**：
  - 完成 `PermissionSettings.tsx` / `PolicyRows.tsx` / `AccessDetail.tsx` UI、同步更新中英文语言文件并通过 `npm run format:check` 与 `scripts/check_i18n.py`；在本地编写并运行跨端绑定、QQ 官方分群 OpenID 识别、双轴零提权校验、隔离防泄漏与 `guards.py` 硬守卫回归测试（测试文件仅留本地，不入库）。
