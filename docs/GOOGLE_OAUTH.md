# Google Calendar 与 Gmail 的 OAuth 接入方案

[Issue #134](https://github.com/ShiritaiBot-Devs/ShiritaiBot/issues/134) · 2026-12-23 · [代码基线 b46b442](https://github.com/ShiritaiBot-Devs/ShiritaiBot/tree/b46b4429d3fb74f1218794625e2b67280b1fee85)

**结论**　OAuth 快捷连接可行。建议先实现一个账户、两个可分别停用的服务入口，优先交付主日历只读导入，再做 Gmail 新信计数。发信、双向日历同步和自动提醒单独评审。“一键”可以省去终端用户填写邮件服务器、应用密码的过程，部署方仍须配置 Google Cloud 项目、API、客户端和回调，用户仍需同意授权。

> **状态**　待评审。本文依据现有代码和 Google 官方文档评估可行性，尚未用真实 Google 账户验证授权、同步或撤销。

## 1　决定方案的三处现有行为

| 代码位置（相对 src/shiritaibot/） | 已有行为 | 设计影响 |
|---|---|---|
| [plugin/email/main.py](../src/shiritaibot/plugin/email/main.py) · EmailSettings、initialize、sync_once、fetch、notify、deliver | 要求 imap_host 和 username。收件用 IMAP 密码登录、只读选择邮箱，按 UID/UIDVALIDITY 轮询，发出 email.received 后推进游标。SMTP 负责通知 | Google API 模式须单独校验配置和游标。沿用事件类型，在发出前按白名单构造事件。不能把 OAuth token 当密码，也不能自动启用发信 |
| [routine/__init__.py](../src/shiritaibot/routine/__init__.py) · RoutineItem、schedule、RoutineManager.create/update | event 要求带时区的 due，end 晚于 due。只有 reminder/job 设置触发时间。create 生成新 ID，update 不改 kind | 导入为 event 会显示但不会主动提醒。同步须维护外部身份映射，重复执行 create 会重复建项 |
| [auth/__init__.py](../src/shiritaibot/auth/__init__.py) · Vault.set/resolve 与 [web/__init__.py](../src/shiritaibot/web/__init__.py) · subscription_start/finish/disconnect | 已有加密凭据和账户连接流程，订阅流程绑定模型供应商 | 借用交互与生命周期，Google 单独实现。刷新令牌仅宿主持有，普通插件、对话工具和配置导出不得拿到明文或可任意解析的引用 |

## 2　权限与部署选择

| 路径 | 优点 | 代价与建议 |
|---|---|---|
| 主日历 events.list，calendar.events.owned.readonly | 只读本人拥有的日历，首版使用 primary，无需列出全部日历 | 授权覆盖本人拥有的多个日历。应用侧固定 primary，不承诺读取他人共享日历。[Calendar 权限](https://developers.google.com/workspace/calendar/api/auth) |
| Gmail API，`gmail.metadata` | 可读取邮件头和标签，不能读取正文。首版只申请此邮箱权限 | 仍属于受限权限，公开分发前评估验证和数据处理要求。不申请 `gmail.readonly` 或发信权限。[Gmail 权限](https://developers.google.com/workspace/gmail/api/auth/scopes) |
| IMAP/SMTP XOAUTH2 | 复用最多现有协议逻辑 | 需要 `https://mail.google.com/` 全邮箱权限，包括永久删除。当前只读收件用途难以证明需要完整权限，不推荐作公开默认方案。[XOAUTH2 官方说明](https://developers.google.com/workspace/gmail/imap/xoauth2-protocol) |

### 授权流程

**自托管 Web**　首版由部署方提供 Web 客户端和注册的固定 HTTPS 回调。通过受保护的 POST 发起，生成短期、一次性 state，绑定发起者、浏览器、功能和目标账户，回调不依赖浏览器自动附带 WebUI Bearer。校验 state、回调地址和授权结果，服务端交换授权码，后台同步请求 offline。授权地址及回调日志屏蔽 code、state 和 token。按实际获批 scope 分别启用能力，拒绝授权不覆盖原连接。[Web 流程](https://developers.google.com/identity/protocols/oauth2/web-server)

**部署注意事项**　若用户类型为 External、发布状态为 Testing，申请本文的日历或邮箱权限时，刷新令牌会在 **7 天后**过期。仅申请基本身份信息的例外不适用。部署说明和连接页应提示此限制，失效时引导重新授权。[Google 刷新令牌有效期](https://developers.google.com/identity/protocols/oauth2#expiration)

**桌面端**　另用桌面客户端、系统浏览器、环回回调及 PKCE，不能把共享机密打入安装包。[桌面流程](https://developers.google.com/identity/protocols/oauth2/native-app)

## 3　建议实现顺序

### 3.1　宿主账户连接

新增 `src/shiritaibot/google_auth.py`，提供 start、finish、access_token、disable_service、revoke_project，按连接串行刷新，缺少新 refresh token 时保留同一连接的既有令牌。访问令牌仅驻内存。新增宿主专用加密记录，避免通用 secret 引用越权。由 `app.py` 初始化和关闭任务，`web/__init__.py` 提供受保护的连接、状态、断开操作及独立回调。

连接记录按 Google 账号、Cloud 项目和服务区分，记录客户端及实际授权范围。未配置时提示部署方。刷新令牌失效时停止使用该凭据的任务，显示“待重连”。对 429/5xx 做有限退避。

| 用户操作 | 确认范围与结果 |
|---|---|
| 本机停用 Gmail 或 Calendar | 只停止所选服务的轮询、重试和事件投递，丢弃其在途结果，解除该服务的本地凭据引用。保留其他服务仍需的凭据，不调用 Google 撤销接口，明确提示 Google 端授权仍在。 |
| 撤销此账号对整个项目的授权 | 确认前显示账号、项目及本机已知的全部受影响连接，提示同项目其他客户端和设备也会受影响。取消确认不改变任何连接。确认后暂停该组任务并向 Google 请求撤销。成功后清除组内访问令牌和刷新令牌，所有关联服务停止同步并显示“待重连”。 |

[Google 撤销说明](https://developers.google.com/identity/protocols/oauth2/web-server#tokenrevoke)规定，撤销覆盖该账号授予同一项目的所有权限和所有客户端签发的令牌。单独创建客户端不能隔离撤销范围。其他账号或项目不受此次操作影响。撤销请求失败或结果未知时保持暂停，显示“撤销待确认”并提供重试，不宣称已撤销。重连前不得让旧请求恢复任务或提交结果。

### 3.2　日历单向导入

新增 `src/shiritaibot/google_calendar.py`，对固定 owner 私有范围同步，绝不从外部事件写入 target、cron、群聊或团队。首版建议每 15 分钟完整分页读取未来 30 天，设置 `singleEvents=true` 展开重复事件，使用 `showDeleted=true` 获取取消记录。仅支持带时区的普通定时事件，全天项目在 UI 标明暂不导入。

以 `(连接 ID, calendarId, event.id)` 唯一映射到 Routine ID，保存 `etag`、上次导入值和同步状态。复用 `RoutineManager`，在同一事务内更新日程及映射。只取标题、起止和时区，不执行标题中的指令。导入为 `event`，保持 `next_fire=None`。

每轮固定时间边界和查询参数，逐页收集实例 ID，直到没有 `nextPageToken`。按上次同步的远端起止时间判断哪些已映射事件应与本轮窗口重叠，避免本地改期掩盖远端变化。

1. **分页失败**。丢弃本轮未完成的扫描，不计算缺失、不删除、不推进成功时间，标注同步未完成并重试。
2. **完整扫描后缺失**。`timeMax` 限制事件开始时间，改到窗口外不会产生取消记录。对缺失项按原 `calendarId` 和 `event.id` 调用 [events.get](https://developers.google.com/workspace/calendar/api/v3/reference/events/get)，沿用原只读权限。核实前保留映射并标为“待核实”。超时、无权访问或仅返回 404 时维持此状态，单独重试，不因后续窗口滑动丢失待核实项。
3. **核实与更新**。列表或单项查询确认改期时，即使新日期超出 30 天，也在原 Routine 上同时更新起止时间、时区及映射，旧时段立即消失。回到窗口时按同一键更新，禁止重复创建。只有明确收到 `status=cancelled` 才将未被本地修改的条目标为取消。
4. **本地优先保护**。提交前重读本地值并与上次导入值比较。本地有修改且远端也有变化时保留本地值和远端候选，标注“冲突”供用户选择，不覆盖或另建。用户本地删除时保留抑制标记，防止再次导入。

滚动时间窗口方案容易核对，代价是重复读取。规模上来后可改为独立的全量加增量同步，不能把 timeMin/timeMax 与 syncToken 混用。只在最后一页保存 nextSyncToken，410 重建该连接的同步投影，不能清空本地日程。[events.list 参数](https://developers.google.com/workspace/calendar/api/v3/reference/events/list) · [增量同步](https://developers.google.com/workspace/calendar/api/guides/sync)

### 3.3　Gmail 新信计数与可选邮件头

新增 `plugin/email/gmail.py`，在 `plugin/email/main.py` 和 `_conf_schema.json` 增加可选连接类型和连接 ID，保留既有 IMAP/SMTP 行为。宿主只提供固定 Gmail 接口。通过 [messages.list](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/list) 配合 `labelIds=INBOX` 建立基线，不用 `q`。首连不补发旧信。按连接和 Gmail message ID 在本地去重，用 [history.list](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.history/list) 追踪新增消息。事件成功后才推进 `historyId`，游标过期返回 404 时重建基线并保留去重记录。

**在插件调用 `emit` 之前，从空对象按白名单构造整个事件。** [现有邮件解析](../src/shiritaibot/plugin/email/main.py)中的 `describe` 会将正文前缀放入 `snippet`。[主动引擎](../src/shiritaibot/proactive/__init__.py)先持久化事件，再把事件传给决策模型及必要的回退模型。[历史查询](../src/shiritaibot/plugin/email/history.py)也会搜索已存的主题和正文片段。最终决定忽略通知无法阻止这些读取。

| 模式 | 获取与允许进入事件、模型和本地历史的内容 |
|---|---|
| 默认，仅计数 | 仅在本地处理 ID 和游标，不请求邮件详情。事件固定为 `source=email`、`kind=email.received`，标题仅含新信数量，`payload` 仅含 `count`，不生成 `messages`，`actors=[]`。事件 ID、时间、紧急度沿用框架默认值，去重键使用本地持久化的随机批次标识，重试复用。 |
| 用户逐项同意后 | 仅对选中的 From 或 Subject 使用 [messages.get](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages/get) 的 `format=METADATA` 和对应 `metadataHeaders`。仅在 `payload.messages[]` 新建获准的 `from`、`subject` 字段，标题仍只报数量，不派生参与者。未选择任何字段时回到仅计数。 |

连接页分别说明发件人和主题会被保存、可供历史查询、可能传给决策及回退模型。两项默认关闭，Google 授权不代替用户对这些用途的同意。收紧权限时丢弃未发出的旧载荷，重新按当前选择构造。历史查询只读已获准保存的字段，不回源补全。

首版不读取全文。正文、预览、`snippet`、附件名、收件人、原始邮件 ID 和未获准的邮件头不得进入事件、日志或模型请求。即使本地解析器已持有全文，也不得展开原始响应、复用整个 `describe` 结果或用原邮件构造标题和参与者。Agent 只基于过滤后的事件决定是否通知。

### 3.4　WebUI

在 `web/src/api/client.ts`、`api/types.ts` 和 `features/settings/` 展示授权范围、邮件字段选择、最后成功时间及重连入口。用 `Switch` 控制本机服务，用独立的 `ActionDialog` 确认项目级撤销，提供双语文案。

[CalendarView](../web/src/features/routines/CalendarView.tsx) 按本地日期分组，不能仅保留旧的 `open` 记录。同步状态放在映射上，由接口提供给日历和列表。分组前排除已取消项，把待核实和冲突项单独列出，显示上次已知时间及状态，不能把旧时段展示为已确认的 Google 安排。本地编辑仍可查看，不回写 Google。

## 4　建议验收用例

| 场景 | 操作与通过条件 |
|---|---|
| 邮件正文隔离 | 合成主题为 Office、仅正文含 `PR144_ONLY_IN_BODY` 的邮件。让 `llm.decide` 返回 `None`，`llm.complete` 返回 `ignore`。默认模式下，持久化事件和两次模型入参均无标记，`email_history` 关键词查询返回 0 封。另用未经筛选的 `describe` 结果做阳性对照，四处均应命中，即使两组最终都为 `drop`。 |
| 字段授权与重试 | 给发件人、主题、附件名各放不同标记。默认只报数量。分别只选发件人或主题时，四处只能出现获准字段。用 `email_history` 的 `sender` 参数查发件人，用 `keyword` 查主题和正文。重试不重复投递，游标过期不补发旧信。旧 IMAP/SMTP 配置仍可使用。 |
| 分页与核实失败 | 第二页失败时不做缺失推断、不删除、不推进成功时间。完整扫描后缺失且单项请求超时时保留原 ID，显示待核实，旧时段不作为确认日程展示。 |
| 移出窗口再移回 | 导入明天 15:00–16:00 的会议，远端移到 45 天后。完整扫描后用 `events.get` 核实，旧时段消失。再移回明天 17:00–18:00，重复同步仍只有原 ID 一条记录，不触发提醒。另测本地已改标题、远端改期或取消，保留本地修改并提示冲突。 |
| 单项停用与整项撤销 | 同账号同项目下用不同客户端接通两项。本机停 Gmail 后 Calendar 仍同步且无撤销请求。重新启用 Gmail，再发起项目撤销，确认页列出两项。取消时均继续运行，确认成功后两项停同步并显示待重连，迟到结果无效。另一个账号不受影响。 |
| 授权边界 | 覆盖错误或重放的 state、部分授权、账号切换、并发刷新和撤销失败。验证日志无凭据，External + Testing 部署提示 7 天有效期。真实授权、刷新及撤销留到实现 PR 用专用账号验证。 |

## 5　首版范围

自托管部署方提供 OAuth 客户端。日历仅单向展示，不自动提醒。Gmail 默认只报数量，发件人和主题分别征得同意。读取正文、发信、日历回写及额外提醒都需要另行评审。
