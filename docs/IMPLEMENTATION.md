# 实现范围与现状（0.8.0-Beta1）

本文件记录 `0.8.0-Beta1` 的实现范围与当时尚未实现的设计项。参见[设计原则与架构](DESIGN.md)、[早期架构草案](DESIGN-v0.5.md)及[专题设计](superpowers/specs/)。`src/shiritaibot/plugin/` 下同时包含插件核心 `core/` 与随仓内置插件（`email`、`feishu`、`github`、`thu_learn` 等）。

| 模块 | 已实现内容 | 尚未实现的设计项 |
|---|---|---|
| AgentLoop & 长程任务 | 会话串行/跨会话并发、同一发送者消息去抖、插话、取消、工具参数校验、步数/墙钟/重复调用限制、消息持久化、中断历史修复、L2 Turn 状态机（`agent/execution.py`）、`update_plan` 任务清单、`/goal` 长程目标（步数/时间/Token/续跑预算 + 独立完成判断 + 看门狗）、`/context` Token 预算与构成视图 | 撤回事件处理、优先级信号量、只读工具并行、按日费用预算、多子代理共享任务看板 / DAG（`task_create/list/get/update`） |
| 权限与审批 | Main 会话 Chat / Agent 模式、角色及个人工具授权、[审批预设](DESIGN.md#53-基于会话的模式与工具策略)（`strict` / `balanced` / `autonomous` / `full_access`，后者只让已授权工具免审）、`/help permissions` 命令用法、会话及私聊/群聊默认、Proactive 创建时权限快照、人工/独立模型审批、交互式审批菜单与批量授权（`auth/menu.py`、`/grants`）、Linux `bubblewrap` Shell 工作区隔离、插件安全等级必填 | 完整七层配置来源展示、Windows / macOS 原生 OS 沙箱、跨平台 `PrincipalId` / `/bind` |
| 工具 | 网页搜索（Tavily / SerpAPI / DeepSeek Search）、`shell`、时间、QQ 工具集（收发消息/文件/合并转发、撤回、消息历史、好友与申请、群成员分页、精华、公告、禁言、踢人、群邀请卡片）、飞书文件发送（`feishu_file_send`）、记忆、知识库、表情包、技能、日程、子代理、大输出 artifact 分页与首尾预览 | 通用网页正文抓取工具、OCR、独立文件管理套件、工具 Schema 精简与按需延迟加载（`tool_search` / `tool_load`） |
| 协议适配器 | **OneBot V11**（多实例正向 Universal WS、Bearer、echo、登录校验、ping/pong、重连、协议端掉线自动拉起、CQ 段、白名单、入群可选自动启用、持久化 Outbox、长消息折叠、文件/图片/视频引用）；**飞书应用机器人**（长连接、扫码一键创建、文本/图片/合并转发、附件发送、群唤醒、独立记忆库，见 [FEISHU.md](FEISHU.md)）；**QQ 官方机器人**（Webhook 回调、沙箱开关、文本/图片上传与被动回复，见 [QQ-OFFICIAL.md](QQ-OFFICIAL.md)） | OneBot 反向 WS / HTTP / NapCat heartbeat 超时 / 撤回事件；QQ 官方频道收发、非图片媒体上传与主动推送；Telegram / Discord 适配器 |
| LLM Gateway | 多 Provider / 模型 / 10 路路由（`chat` / `agent` / `agent_chat` / `router` / `light` / `memory` / `approval` / `embedding` / `vision` / `meme` + 会话级路由覆盖）；6 种协议（OpenAI Chat Completions / Responses、`openai_subscription` OAuth、Anthropic、Gemini、`systemone` 决策模型）；默认 SSE 流式与首字耗时采集；Embedding（OpenAI 兼容 & Gemini）；多断点提示词缓存（Anthropic `cache_ttl`、OpenAI `prompt_cache_key`）；不透明推理状态 / Gemini thought signature 同模型回传；代理与超时重试；图片原生上传或 vision 转述与按批淘汰；usage 落库与统计 | 原生提供商联网搜索、音频/视频输入（Schema 预留 `audio`/`video`，运行时未接入）、Gemini 显式 `cachedContents` API、按路由统计缓存命中率、精确多模型 tokenizer |
| Subagent | **ShiritaiBot 内置子代理**（`subagent/native.py`，可选文本模型、工具集、Skill 范围与审批）以及外部 CLI 实例（Codex / Claude Code / DeepSeek Harness / Google Antigravity CLI `agy` / Generic CLI）；按实例独立代理、权限配置、工作目录隔离、三并发、手动取消、完成与 `needs_input` 主动汇报、`subagent_send` 原生续接 | 外部 CLI 实时事件流、app-server / ACP、MCP 审批桥接（运行中实时应答权限请求）、登录状态检测、`WORKTREE_PER_SESSION` |
| 记忆层（Memory） | 短期每轮摘要（7 天，短纯文本轮次免调模型）；长期记忆 P1/P2/P3（[MEMORY.md](MEMORY.md)）：多记忆库物理隔离（`personal` 个人库 / `shared` 共享会话库、飞书独立库）、实体/事实/事件/证据/冲突/tombstone、自动抽取、Jev 判断层与维护任务；聊天记录原文全文检索 `history_query` 与 `<history>` 旧记录提示 | Jev 阈值的真实中文样本校准、实体简介自动压缩、群备忘、被动观察型关注群 |
| 知识库（Knowledge） | 多知识库隔离与会话绑定；支持 txt / md / csv / pdf / doc(x) / xls(x) / ppt(x) 本地解析与分块；FTS5 BM25 + Embedding 混合检索；WebUI 上传与私聊文件入库（[KNOWLEDGE.md](KNOWLEDGE.md)） | 扫描版 PDF 内置 OCR、大规模向量近似索引 |
| 情绪与群聊心流 | 独立情绪系统（`emotion/`：规则初筛 + 决策模型判断 + 状态衰减与融合 + 提示词渲染 + 主动情绪关怀事件）；群聊上下文感知、随机水群插话与**心流模式**（`heartflow.py`：四维评分、精力曲线、专注/休眠周期，OneBot 11） | 飞书与 QQ 官方机器人的心流模式接入 |
| 表情包（Memes） | 群聊表情自动收录（概率控制 + 多模态描述 + Jev 人设契合与分类判断）、向量/关键词检索、`meme_search/view/save` 工具、OneBot 回复拆段发表情与 WebUI 管理（[MEMES.md](MEMES.md)） | 飞书/QQ 官方机器人原生表情发送 |
| 技能（Skills） | `.skill` 技能包安装（WebUI / 聊天文件 / 本地目录）、渐进式 `<skills>` 注入、双语 `SKILL.en.md`、7 个 `skill_*` 工具、子代理技能作用域；内置 `skill-creator` 与 `shiritai-plugin-dev`（[SKILLS.md](SKILLS.md)） | — |
| MCP 客户端 | 最小无额外依赖客户端（`mcp/client.py`），支持 stdio 与 Streamable HTTP、`tools/list` 分页、`tools/call`、`ping`、`list_changed` 自动刷新、Vault 密钥加密与统一权限审批（[MCP.md](MCP.md)） | 旧版 HTTP+SSE 双端点传输、MCP Resources / Prompts、ShiritaiBot 作为 MCP Server |
| 插件系统 | API v2（`shiritaibot.api`：`metadata.yaml`、`_conf_schema.json`、指令/指令组、监听器、LLM 工具、Agent/发送/主动性 hook、`on_loaded`）与 v1 兼容；ZIP / GitHub 安装、`<home>/runtime/` 独立运行环境依赖管理、热重载与失败回退；内置 `email`、`feishu`（只读 CLI）、`github`、`thu_learn` 等插件（[PLUGINS.md](PLUGINS.md)） | 自动文件监视热重载（`--dev`）、插件市场 |
| Routine | SQLite 待办/日程/课程/提醒/cron；增改删查工具与自动清理（30 天）；heapq 调度、UTC 持久化、时区 cron、重启补发；WebUI 月历视图与点击浮窗 | ICS 导入/订阅/导出、RFC 5545 RRULE、free slots、snooze、过期提醒汇总策略 |
| Proactive | 统一单条/批量事件入口与状态 API；预处理、持久化去重、light/Jev 分类 Filter（0–4）；Proactive Loop 按默认权限快照执行；4 级强制通知、免打扰与通知策略；`InteractionRequired` 等待交互重跑；审计与短期摘要分离 | Markdown Playbook、细粒度动作模板、反馈学习、关注群、课程日程自动延后 |
| WebUI、桌面端与分发 | 新版 Modern Workspace、首次引导向导、多会话 Web Chat（工作区与文件附件、重启队列恢复、Token 用量条）、日程月历、记忆/知识库/表情库管理、监控看板、13 组设置页与搜索、配置导入导出、内置在线更新器；Electron 桌面端（Windows / macOS）；Docker 与一键安装脚本；中英双语 i18n（[I18N.md](I18N.md)） | 手机端实机全面验收、密码/QQ 验证码登录、生产级 HttpOnly Cookie session、CLI `init` / `backup` / `plugin` / `service` 子命令 |

## 关键运行语义

- 免打扰只延后非紧急主动通知。新安装默认 `proactive.quiet_enabled = false`。加载或导入旧配置时，显式开关优先。缺少开关时，即使整个 `[proactive]` 段省略，也按旧默认值补齐缺失的 `quiet_start`（23:30）和 `quiet_end`（08:00），再按起止时间是否不同决定是否开启。开启时起止时间不能相同，允许跨午夜。关闭后，下一次刷新立即投递因免打扰延后的通知。
- 群聊主动回复由 `group_context.interject_mode` 独立控制。心流和简单插话不受免打扰影响。升级后即使旧配置开启了免打扰，机器人仍可能在夜间主动插话。要停用这两种模式，将群聊主动回复设为 `off`。
- 文本协议默认从提供商接收 SSE，在返回完整回复前采集首段输出和生成时间。模型的自定义请求参数可设 `{"stream": false}` 使用普通 JSON 响应。按模型的调用错误率从启用采集后开始统计，同一候选的内部重试合并计一次，路由回退按各候选分别计数。
- Chat 模式仅允许基础对话安全工具（`Tool.chat=True`，如时间查询、网页搜索、artifact 读取、群聊上下文查询、以及按配置开放的知识库/表情/共享记忆只读工具），其余工具由执行层拒绝。每个 Main 会话可由主人或 WebUI 配置为 Agent，其他成员不能自行提权。
- Shell 按当前会话的工具权限执行。权限设置可对 Main 会话开启「Shell 工作区隔离」。Linux 上由 bubblewrap 按原路径挂载本会话目录，系统工具只读，其他会话和宿主机数据目录不挂载，`/tmp` 独立。网络仍可用。现有会话默认关闭隔离，继续在原会话工作目录运行。Codex 默认 `read-only`，可配置 `workspace-write`。Claude 默认只暴露 Read/Glob/Grep，edit 模式增加 Edit/Write。Generic CLI 的行为由管理员提供的程序决定。
- 子代理启动按当前工具策略审批；这不是子代理内部逐个工具的审批桥接。子代理拿不到额外的 ShiritaiBot 工具权限。
- 插件是可信进程内代码，工具策略不能防止恶意插件绕过框架直接访问系统。
- API 只绑定 loopback，使用本地随机 token；浏览器令牌放在 sessionStorage。敏感凭据使用 Fernet 加密保存在 SQLite，配置只保存引用。密钥和数据库在同一台机器，不能抵御该账号已被控制的情况。
- OneBot 外发在超时/断线且结果未知时标记 `uncertain`，不自动重发以避免重复。跨数据库和外部消息平台没有 exactly-once 保证。后台事件、提醒和通知均持久化；进程在外部发送成功、写状态之前崩溃仍存在重复窗口。
- 热更新会重连 Adapter；模型参数在下轮生效。并发信号量修改需要重启。插件重载失败保留上一个运行实例，并记录活动日志；配置保存成功不代表每个插件加载成功，需看概览和日志。
- QQ / WebUI 共用斜杠命令，支持会话重置、模型切换、状态/工具/权限查看与修改、私人记忆/子代理查询和一次性审批。命令不交给 LLM；重置仅推进会话历史游标，消息统计和旧记录保留。群聊无法借助命令读取私人记忆或执行审批。
- 配置 API 接受直接填写的凭据，应用配置前自动写入加密存储，再保存不透明引用；GET 不返回密钥明文。验证错误不回显提交的输入。配置文件中的旧引用继续有效。
- 数据看板从消息和 usage 历史聚合，不受普通记录列表 500 条上限影响；所有桶补零，首尾小时按实际滚动区间截断。Anthropic 的缓存读写计入输入，Gemini 的思考 token 计入输出。没有上游 usage 的失败请求不估算 tokens。
- 记忆和业务状态落 SQLite，历史和工具输出可能包含私人内容。日志只存操作标识/安全错误类型，不保存 Provider 请求体或密钥。请自行保护整个数据目录。
- 默认 WebUI 显示最多 500 条记录；后台事件/Outbox 按 pending 状态批量处理，不被历史完成记录挤出查询窗口。调度器一次扫描上限 10,000 条 scheduled 项，适用于个人实例。

## 模型费用估算

- [公开价表](https://fallaxaura.com/model-pricing)每天核对 DeepSeek、OpenAI、Anthropic、Gemini、xAI 和 Z.ai 的官方定价。只取直连 API 的常规文本或文本向量单价，排除促销、免费额度、套餐、工具调用和缓存存储费。未核实的型号维持 0。自定义兼容入口沿用原有手填或从当前提供商获取单价的方式。
- 联网更新默认关闭，升级后同样适用。在「模型与路由 → 模型」开启「联网更新价表」（`pricing_updates = true`）后，只有已启用的官方预设下存在启用且跟随官方价的模型时，Bot 才每 24 小时从 [fallaxaura.com](https://fallaxaura.com/api/shiritaibot/pricing/v1) 下载整份价表。请求不携带密钥、模型清单、对话或用量。关闭更新、停用相关模型或全部转为手填价后，后台停止发起新请求。
- 价表通过校验后才会原子替换实例目录的 `cache/model-pricing-v1.json`。请求失败或响应异常时继续用上次的有效价格，单家核对时间回退或个别型号缺失时保留对应旧值。设置页的核对日期属于整家厂商价表，沿用的单个型号价格可能更早。
- 缓存不可用时回退到[内置价表](../src/shiritaibot/pricing/rates.json)，两份都不可用时仍能启动和调用模型，未定价的模型不估算费用。内置价表与接口共用 v1 格式。发布前可用已核实的接口快照更新该文件，让离线新安装也能使用近期价格。
- 具名预设保留 `preset`。旧配置通过默认 ID（含数字后缀）、协议和官方地址识别。旧的非零单价继续使用。手填后 `price_auto = false`，只按填入的固定价或峰谷价估算，不再叠加官方长上下文、缓存写入和地区倍率。缓存命中单价为 0 时沿用同一时段的输入单价。三项全为 0 时该时段不估算费用。点击“恢复官方价格”重新跟随本地价表，不会开启联网更新。同步不会改写配置文件或覆盖手填价。
- `rates` 依次为每百万 tokens 的输入、缓存命中、输出美元单价。缓存命中单价为 0 时沿用输入价。`long_context` 首项为单次请求的最低输入量，达到后整次使用其余三项单价。`writes` 对已计入输入的写入量仅补差价，依据提供商返回的用量明细估算。Claude 支持的模型在明确指定 `inference_geo = "us"` 时使用对应倍率。
- [DeepSeek](https://api-docs.deepseek.com/zh-cn/quick_start/pricing/) 使用北京时间周一至周五 09:00–12:00 和 14:00–18:00 为高峰，结束时刻归空闲。周末和中国法定节假日全天空闲。两种币种各用官网公布的高峰价，空闲价为其一半。手填时 `price_offpeak` 保存独立的三项空闲价，关闭峰谷计价后使用固定价。[节假日表](../src/shiritaibot/pricing/deepseek.py)现覆盖 2026、2027 年，其他年份只判断星期和时段，需根据国务院放假通知更新。
- 概览按当前单价逐笔估算，再按币种汇总。成功请求以发送时间判断时段，旧记录使用入库时间。没有用量明细的调用不估价。修改单价会影响历史估算。
- 私聊的按费用限额和 `/usage` 只计算手填价格，自动更新不会影响用户能否继续聊天。点击“转为手填价”可复制当前单价（含峰谷两档）并停止跟随。恢复官方价格后，该模型在当前额度周期内的消费也会从限额统计中移除。手填价需统一币种，私聊额度不做汇率换算。若要限制未定价或自动计价模型，可选择按 Token 或按轮次限额。

## 历史阶段验证记录（早期里程碑）

群聊上下文感知：214 项 pytest、26 项 Vitest、Ruff、核心 Pyright、TypeScript / Vite 构建及 Prettier 检查通过。覆盖开关控制的群消息记录、触发消息去重、条数/字符预算、注入不入档、查询工具的群隔离与分页、Chat 模式多步调用基础工具及 WebUI 配置。


会话权限更新：203 项 pytest、26 项 Vitest、Ruff、核心 Pyright、TypeScript / Vite 构建及 Prettier 检查通过。覆盖预设矩阵、逐工具覆盖、Chat 仅基础对话工具、群聊 Agent 授权、权限持久化、Proactive 默认快照、模型审批严格格式/失败拒绝/取消、等待审批时撤权、斜杠修改命令、API 校验及 WebUI 配置交互。

本次 WebUI 合并验证：12 项 Vitest 前端交互测试、TypeScript / Vite 构建和 Prettier 格式检查通过；后端 pytest 为 77 项通过、2 项跳过。保留邮件插件的配置模板，补齐类型化表单，并验证已有凭据保留、模板填入和多个通知收件人的逐行输入。

水群与协议端自愈：早期版本的群聊插话按概率、冷却和每群每小时上限触发，避开免打扰时段和忙碌会话。现行版本的群聊插话已取消免打扰限制。观察轮不落库触发文本、不提供工具，模型输出 `<pass>` 时不发送也不写入历史。OneBot 在连接连续失败超过设定秒数后按配置命令尝试拉起协议端（默认关闭，五分钟内最多一次，失败记活动日志）。审批链复用一分钟内相同调用的批准结论，并把复核上下文压缩到最近 12 条、每条 1200 字符，审批记录附带耗时。当时的 pytest 新增水群开关/冷却/概率/免打扰/忙碌、auto_start 间隔与失败记录、审批缓存用例，全量通过。

此前实现验证：63 项 pytest 后端测试、6 项 Vitest 前端交互测试通过；Ruff、核心 Pyright 和前端 TypeScript / Vite 构建通过。新增测试覆盖未保存模型的直接测试、已有/新填密钥、测试不落配置，以及学校登录/验证工具和权限限制。具体本地插件不在主仓库的 Pyright 扫描范围内；清华客户端已单独安装可选依赖并通过导入检查，飞书参数白名单和学校协议层分别有测试。

测试通过本地假 WebSocket 服务、HTTP MockTransport、临时 SQLite 和 Python 测试子进程验证；**没有使用或迁移用户服务器上的真实账号、Cookie、密钥**，也没有更改服务器插件。

覆盖工具闭环、审批允许/拒绝/取消/重放、群聊越权阻断、中文记忆、重启恢复、提醒去重、免打扰、四种协议的工具和推理状态转换、Provider fallback、多实例配置、OneBot echo、CLI 输出限额/超时、Generic 子代理、插件热重载/失败回退、OneLearn stdin 和首次同步基线、Web API 鉴权/验证/WS。

真实 Tavily、四类 LLM 服务、NapCat QQ 收发/文件下载、Codex/Claude 的模型任务、飞书 CLI 和学校 SSO/下载尚未在 ShiritaiBot 内联调。参考 AstrBot 插件的历史验证不替代本项目联调。

前端已通过本地隔离实例的无头 Edge 浏览器验收：看板区间切换、模拟模型列表获取/添加、真实配置 API 保存、无效标识错误弹窗、斜杠菜单与 `/help`。已检查桌面和 390px 手机视口截图，无横向溢出。浏览器测试使用独立临时数据目录和模拟模型列表，没有使用用户账号或调用真实模型；手机实机尚未验收。

## 接口参考

- [OneBot V11 WebSocket](https://github.com/botuniverse/onebot-11/blob/master/communication/ws.md)
- [Tavily Search](https://docs.tavily.com/documentation/api-reference/endpoint/search)
- [Codex 非交互模式](https://learn.chatgpt.com/docs/non-interactive-mode)；同时核对过本机 `codex exec --help`。
- [Claude Code CLI](https://code.claude.com/docs/en/cli-reference)
- [OpenAI 模型列表](https://developers.openai.com/api/reference/resources/models/methods/list)、[Anthropic 模型列表](https://platform.claude.com/docs/en/api/models/list)、[Gemini 模型列表](https://ai.google.dev/api/models)
- 命令交互参考 [Codex 命令](https://learn.chatgpt.com/docs/developer-commands) 和 [Claude Code 命令速查](https://support.claude.com/en/articles/14553413-claude-code-cheatsheet)；实际支持范围以 README 为准。

## 2026-12-03 提示词缓存与 Token 优化

设计与取舍见 [superpowers/specs/2026-12-03-cache-and-token-optimization-design.md](superpowers/specs/2026-12-03-cache-and-token-optimization-design.md) 第 7 节。

- 请求前缀在两次显式裁剪/压缩之间保持不变：系统提示词每轮只含人设、渠道说明、Skills 目录与 `/goal` 目标；任务清单、子代理结果和清单提醒仅在变化时附在尚未发送的尾部消息上，且不入库。
- Anthropic 在工具、系统提示词和最近两个用户边界上设置缓存断点（最多 4 个），模型可选 `cache_ttl`；`api.openai.com` 与订阅后端带会话级哈希 `prompt_cache_key`。
- 上下文裁剪按批进行：`discard` 策略与 Agent Chat 窗口超限后裁到低水位；轮内旧工具输出 1.4x 起折叠、两次折叠间隔至少 0.25x 预算和 3 轮工具调用；原图按批淘汰。
- 短期摘要与情绪块不重复注入可见窗口内已有的内容；短纯文本轮次的摘要不调模型，工具结果先首尾截断。
- 工具结果超过 `context.tool_inline_chars`（默认 8000）转存 artifact，模型看到首尾预览。没有决策模型时，含代码、链接、路径或超长的输入不经文本 router 直接进入 Agent Work。
- 验证：`tests/test_prompt_cache.py` 新增 15 项测试，覆盖断点数量与位置、跨步前缀稳定、尾部附注、缓存键、摘要/情绪去重、折叠迟滞（旧实现下连续步改写，新实现间隔 ≥3 步）、窗口批量裁剪（旧实现 30 轮内首条消息变化 20 次）、短轮摘要、artifact 预览、router 前置规则与图片批量淘汰；全部 pytest、Ruff、i18n 检查、TypeScript 构建通过。**未在真实 Provider 上测量命中率。**

## 2026-10-28 双 Loop 状态机对齐

- Main Agent 保持常规模型/工具循环；Proactive 事件统一经过预处理、Filter 和独立后台 Turn。分类批次按 importance 降序启动，同级 FIFO，不是全局 LLM 抢占调度。
- `short_term` 只保存模型摘要；`proactive_trace` 保存事件阶段审计。摘要任务在 `memory_summary` 持久化，模型不可用时保留并重试，不以日志代替摘要。每轮摘要和尚未实现的 epoch 上下文压缩是不同机制。
- 后台最终消息进入通知队列后，以 assistant 消息追加至目标 Main 会话；活动 Main Turn 结束后再交接，避免拆散工具调用/结果。审批提示仍即时发送。
- 4 级必须尝试通知并进入持久化 Outbox；这不保证离线 QQ 平台已经实际送达，仍须检查 Outbox 状态。

## 2026-10-31 长期记忆 P3：Jev 判断层框架

- `memory/judge.py` 封装所有记忆相关的 Jev 判断，全部经 `llm.decide()` 走 `memory` 路由；没有判断模型、调用失败、回答缺字段或置信度不足时返回"未决定"，调用方沿用 P2 的文本模型或规则。阈值集中为模块常量，判定日志存 `memory_judgment` 记录 30 天，供校准。
- 两个零额外请求的接入：分诊请求附加"是否值得记住"（存入 `Decision.remember`，事件抽取直接复用）；开启分流且 router 用 Jev 时，分流请求附加"是否依赖过去"，作为本轮注入门槛。
- 每日维护：归档久未出现的新名字，把 14 天未处理的冲突合并成一个低优先级内部事件交给主动性引擎（不丢弃、不紧急、不回读进记忆），清理判定日志。
- 验证：新增 8 项测试，用脚本化的 Jev 回答覆盖未配置时不调用、闸门跳过、复用分诊回答、核验分级与丢弃、合并只把不确定项交给文本模型并记录双方回答、对齐、注入门槛与重排、维护任务；分流与分诊的 Jev 测试改为同时回答附加问题。**未调用真实 Jev，阈值未校准。**

## 2026-10-31 长期记忆 P2：自动整理

- 后台每 30 秒检查一次：主人私聊累计 20 条消息或空闲 10 分钟后读一个窗口；Proactive Engine 在每个事件处理完后把它交给记忆层（核心代码），插件只提供 `actors` 身份数据。邮件插件按发件人填写 `email:` 身份，事件时间取收信时间。
- 一次抽取调用，必要时再各一次实体判断和合并判断，均走 `memory` 路由（为空时用 `light`）。代码丢弃：证据不在所引原文中、证据是助手的话、相对时间词、非绝对时间、未知编号、原文没有出现的新名字、主人要求忘掉的内容。
- 新状态是否取代旧状态由证据时间在代码里比较；同等可靠的来源互相矛盾时开冲突，注入时由 Agent 问主人；名字相近又无法确定的人开身份冲突，确认后合并。
- 只读已结束的 Turn，不读注入的 `<context>` 和记忆类工具结果；已有会话从当前末尾开始，不回填历史。失败按会话退避，事件任务重试 6 次后标记失败。
- 验证：新增 8 项抽取测试（邮件事件端到端、窗口取代与校验丢弃、同级矛盾闭环、相近名字身份冲突与合并、空闲触发与退避、事件任务重试上限、未配置时不调用、旧陈述只作历史）和邮件入口 `actors` / 核心挂钩断言。

## 2026-10-30 长期记忆 P1

- 记忆由 Agent 通过工具维护（DESIGN.md §1.1）：事实和事件必须带原样摘自本轮消息的证据；摘自主人私聊消息为 owner 权威，摘自工具结果为 derived，助手自己的话不算。低权威不能取代高权威，会开冲突，下次相关时注入 `[待确认]` 引导 Agent 问主人，7 天内不重复追问。
- 存储中不出现相对时间：内容含“昨天”“下周”等词直接拒绝；事件时间只接受绝对时间（年/月/日/分钟粒度），模糊时间保留原文。
- 每轮注入只在命中已知实体名称、关键词足够匹配或向量足够相似时发生；Chat 与群聊不调用记忆接口。
- 模型页拆分为语言模型 / 判断模型（Jev）/ Embedding 三个标签，每条路由附用途和适合模型说明；新增 `memory`、`embedding` 路由；记忆页改为只读浏览和证据查看；设置页新增注入开关与预算。
- 验证：新增 11 项记忆测试（MEMORY.md 第 0 节示例原样渲染、门槛与去重、Chat 隔离、时间与证据校验、取代与冲突闭环、Proactive 事件证据、歧义与合并、tombstone、旧记忆迁移、Embedding 语义路、路由规则）和 3 项前端测试；Ruff、Vitest、TypeScript / Vite 构建通过。`tests/test_plugin_management.py` 的 3 项和 `tests/test_plugins.py` 的 1 项在本次改动前已失败，与记忆层无关。核心 Pyright 仅余 `core/logs.py` 一处既有错误。

## 消息去抖

- 私聊和群聊空闲时，同一发送者的连续消息合并为一轮：默认等待 1.5 秒，最长 6 秒；以问号、句号或感叹号结尾时立即开始。WebUI 会话和 Proactive 后台任务不参与。
- `policy.debounce_enabled` 控制开关，`policy.debounce_suffixes` 配置立即开始的结尾后缀（空列表表示总是等满时间）。
- 不同发送者的消息不合并；`/stop` 丢弃本人尚未开始的缓冲消息。
- 验证：新增 5 项行为测试和 1 项配置校验，全部通过。
