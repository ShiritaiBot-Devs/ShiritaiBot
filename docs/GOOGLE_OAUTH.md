# Google Calendar 与 Gmail 的 OAuth 接入方案

[Issue #134](https://github.com/ShiritaiBot-Devs/ShiritaiBot/issues/134) · 2026-12-23 · [代码基线 b46b442](https://github.com/ShiritaiBot-Devs/ShiritaiBot/tree/b46b4429d3fb74f1218794625e2b67280b1fee85)

**结论**　OAuth 快捷连接可行。建议先实现一个账户、两个独立授权入口，优先交付主日历只读导入，再做 Gmail 只读。发信、双向日历同步和自动提醒单独评审。“一键”可以省去终端用户填写邮件服务器、应用密码的过程，部署方仍须配置 Google Cloud 项目、API、客户端和回调，用户仍需同意授权。

> **状态**　待评审。本文依据现有代码和 Google 官方文档评估可行性，尚未用真实 Google 账户验证授权、同步或撤销。

## 1　决定方案的三处现有行为

| 代码位置（相对 src/shiritaibot/） | 已有行为 | 设计影响 |
|---|---|---|
| [plugin/email/main.py](../src/shiritaibot/plugin/email/main.py) · EmailSettings、initialize、sync_once、fetch、notify、deliver | 要求 imap_host 和 username。收件用 IMAP 密码登录、只读选择邮箱，按 UID/UIDVALIDITY 轮询，发出 email.received 后推进游标。SMTP 负责通知 | Google API 模式须单独校验配置和游标。复用事件与历史查询，不能把 OAuth token 当密码，也不能自动启用发信 |
| [routine/__init__.py](../src/shiritaibot/routine/__init__.py) · RoutineItem、schedule、RoutineManager.create/update | event 要求带时区的 due，end 晚于 due。只有 reminder/job 设置触发时间。create 生成新 ID，update 不改 kind | 导入为 event 会显示但不会主动提醒。同步须维护外部身份映射，重复执行 create 会重复建项 |
| [auth/__init__.py](../src/shiritaibot/auth/__init__.py) · Vault.set/resolve 与 [web/__init__.py](../src/shiritaibot/web/__init__.py) · subscription_start/finish/disconnect | 已有加密凭据和账户连接流程，订阅流程绑定模型供应商 | 借用交互与生命周期，Google 单独实现。刷新令牌仅宿主持有，普通插件、对话工具和配置导出不得拿到明文或可任意解析的引用 |

## 2　权限与部署选择

| 路径 | 优点 | 代价与建议 |
|---|---|---|
| 主日历 events.list，calendar.events.owned.readonly | 只读本人拥有的日历，首版使用 primary，无需列出全部日历 | 授权覆盖本人拥有的多个日历。应用侧固定 primary，不承诺读取他人共享日历。[Calendar 权限](https://developers.google.com/workspace/calendar/api/auth) |
| Gmail API，gmail.readonly | 能读取正文，不具有发送或删除能力。未来发信单独请求 gmail.send | 需适配 MIME、分页、历史增量。只读仍属于受限权限，公开分发需评估验证及服务器处理受限数据时的安全评估。先确认邮件正文进入模型的披露、数据用途和保留策略。[Gmail 权限](https://developers.google.com/workspace/gmail/api/auth/scopes) |
| IMAP/SMTP XOAUTH2 | 复用最多现有协议逻辑 | 需要 `https://mail.google.com/` 全邮箱权限，包括永久删除。当前只读收件用途难以证明需要完整权限，不推荐作公开默认方案。[XOAUTH2 官方说明](https://developers.google.com/workspace/gmail/imap/xoauth2-protocol) |

### 授权流程

**自托管 Web**　使用部署方的 Web 客户端和注册的固定 HTTPS 回调。通过受保护的 POST 发起，生成短期、一次性 state，绑定发起者、浏览器、功能和目标账户，回调不依赖浏览器自动附带 WebUI Bearer。校验 state、回调地址和授权结果，服务端交换授权码，后台同步请求 offline。授权地址及回调日志屏蔽 code、state 和 token。按实际获批 scope 分别启用能力，拒绝授权不覆盖原连接。[Web 流程](https://developers.google.com/identity/protocols/oauth2/web-server)

**桌面端**　另用桌面客户端、系统浏览器、环回回调及 PKCE，不能把共享机密打入安装包。[桌面流程](https://developers.google.com/identity/protocols/oauth2/native-app)

## 3　建议实现顺序

### 3.1　宿主账户连接

新增 `src/shiritaibot/google_auth.py`，提供 start、finish、access_token、disconnect，按连接串行刷新，缺少新 refresh token 时保留同一连接的既有令牌。访问令牌仅驻内存。新增宿主专用加密记录，避免通用 secret 引用越权。由 `app.py` 初始化和关闭任务，`web/__init__.py` 提供受保护的连接、状态、断开操作及独立回调。

未配置时隐藏入口或明确提示。断开停止任务、撤销授权、清理凭据，共用授权时提示另一项服务可能受影响。刷新令牌失效或授权撤销时转为待重连，429/5xx 做有上限的退避。

### 3.2　日历单向导入

新增 `src/shiritaibot/google_calendar.py`，对固定 owner 私有范围同步，绝不从外部事件写入 target、cron、群聊或团队。首版建议每 15 分钟完整分页读取未来 30 天，设置 `singleEvents=true` 展开重复事件，使用 `showDeleted=true` 获取取消记录。仅支持带时区的普通定时事件，全天项目在 UI 标明暂不导入。

保存连接、calendarId、event.id 与 routine ID、etag、上次导入值的映射。用 `routine/__init__.py` 中的管理器统一创建和更新，在管理器内增加原子写入映射的入口，避免崩溃后重复创建。

远端明确取消且本地未改时标为 cancelled。缺页或移出窗口时保留已有记录，不根据缺失推断删除。本地已编辑时提示冲突。若本地删除，记录抑制标记避免下次重建。只取标题、起止和时区，标题按外部数据处理，不执行其中指令。

滚动时间窗口方案容易核对，代价是重复读取。规模上来后可改为独立的全量加增量同步，不能把 timeMin/timeMax 与 syncToken 混用。只在最后一页保存 nextSyncToken，410 重建该连接的同步投影，不能清空本地日程。[events.list 参数](https://developers.google.com/workspace/calendar/api/v3/reference/events/list) · [增量同步](https://developers.google.com/workspace/calendar/api/guides/sync)

### 3.3　Gmail 只读

新增 `plugin/email/gmail.py`，在 `plugin/email/main.py` 和 `_conf_schema.json` 增加可选连接类型和连接 ID，旧配置默认沿用现有路径。通过宿主受限接口读取 INBOX，禁止传入任意目标 URL。

首连建立基线，默认不补发旧信。按账户和 Gmail message ID 去重。以 RAW 格式读取邮件，将 base64url 解码后的 MIME 字节交给 `describe`，复用 `email.received` 和 `history.py`。[邮件格式](https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.messages#Message)

事件成功后才提交 historyId，过期返回 404 时重建基线并保留去重记录。保留现有 Agent 对是否通知的决定。[Gmail 同步](https://developers.google.com/workspace/gmail/api/guides/sync)

### 3.4　WebUI

在 `web/src/api/client.ts`、`api/types.ts` 和 `features/settings/` 添加连接状态、授权范围、最后成功时间、重连和断开，复用 SettingRow、Switch、ActionDialog 和双语文案。现有 `features/routines/CalendarView.tsx` 继续渲染 event。给外部事件标明来源和同步方向，避免用户误以为本地编辑会回写 Google。

## 4　建议验收用例

| 用例 | 预期证据 |
|---|---|
| 只授权 Calendar，拒绝 Gmail，回调重放、错误 state、账号切换、并发刷新 | 只启用日历，错误回调拒绝，旧令牌不串号，10 个并发请求只刷新一次，日志和配置导出无凭据 |
| 纽约夏令时前后同一例会、单次改期、取消、分页中断、重复执行与本地编辑 | 同实例只有一条 event，时区与结束时间正确，无额外推送。中断不推进游标，手工任务不被修改。复跑 tests/test_routine_sessions.py 验证范围隔离 |
| 两账户收到相同邮件、同步失败后重试、historyId 失效、撤销连接 | 每账户只投递一次，不误发旧信，不触发 SMTP。旧 IMAP/SMTP 配置可继续收发。断开后停止网络请求 |
| 权限与跨端 | tests/test_web_chat_workspace.py 的 TestClient 模式覆盖未认证、伪造连接 ID、作用域隔离。中英文、深浅色、移动端和拒绝授权可恢复。最后用专用 Google 测试账号验证真实授权与撤销 |

## 5　待维护者确认

- 首版是否接受部署方自备 OAuth 客户端？这会影响用户首次连接前的配置步骤。
- 邮件正文能否进入现有 Agent 流程？确认前建议默认不向模型转发邮件正文，授权页明确说明哪些内容可能发送给模型服务商。
- Calendar 首版是否仅展示日程？若需要自动提醒，应另行约定触发时间、接收会话和避免重复通知的规则。
