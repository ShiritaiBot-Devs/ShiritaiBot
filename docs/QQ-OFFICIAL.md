# QQ 官方机器人

[English](QQ-OFFICIAL.en.md) · **简体中文**

在 WebUI 打开 **设置 → 协议连接 → 添加 → QQ 官方机器人**。打开 QQ 官方扫码创建页，在手机 QQ 扫码创建机器人，把凭据分别填入 App ID 和 App Secret，也可以把 `AppID:AppSecret` 粘贴到 App Secret 字段。启用并保存后，WebUI 会显示连接状态。同一 App ID 只能启用一个实例。

新配置默认使用 WebSocket，本机只需能访问 QQ API 和 Gateway。新版开放平台已取消沙箱群，官方通道会强制关闭 `qq_sandbox`，管理员账号可直接测试。已有配置沿用 Webhook，可在协议连接中切换。若使用 Webhook，在开放平台配置公网 HTTPS 回调，并通过反向代理转发，启动时用 `--allowed-host` 允许该域名。例如实例 ID 为 `qq-official` 时，回调路径是 `/api/adapters/qq-official/qq-official/callback`。平台要求 API IP 白名单时填写实例的出口 IP。

在 QQ 单聊发送 `/id`，或在群里 @ 机器人后发送 `/id`，即可查看当前发送者和会话的 OpenID。将主人单聊 OpenID 填入通道连接中的 `owner_id`。单聊用户和各群成员的 OpenID 分开使用。

在 **设置 → 用户与群聊** 中选择协议端实例，进入「私聊用户」管理白名单和忽略名单，进入「群聊」启用指定群。「接入策略」可设置是否自动启用新群。保存名单时连接保持在线。

旧配置会在启动时自动迁移。例如实例 `qq-official` 绑定 App ID `12345` 时，`friends`、`ignore_users`、`groups` 和 `auto_enable_new_groups` 存放在 `[access.instances."qq-official:qqofficial.12345"]`。换绑其他应用时需重新设置这些规则。

被动回复优先使用 60 分钟内的入站消息，单聊最多 4 条，群聊默认最多 5 条。如果机器人开发者在指定群拥有平台认定的 50 条额度，可用 `qq_group_reply_limit = 50` 提高此适配器的本地上限。可用额度耗尽后，后续回复和定时任务、监控、审批等通知可使用主动消息，遵守 QQ 的主动消息开关和频率限制。

群内开启接收全部消息后，群上下文和 Heartflow 可以使用普通群消息。入站图片可交给视觉模型，其他附件可通过 `qq_file_download` 保存。出站支持图片、视频、语音和文件，文件工具支持分片上传。开启 `qq_group_management` 后可使用平台授权的成员查询、成员禁言、移除成员和入群审批。群成员列表和群信息接口受 QQ 白名单限制。

私聊可选开启输入状态、原生 Markdown 和流式回复。Markdown 权限不足时回退为普通文本。流式回复用于可直接展示的无工具模型输出，需 QQ 开放流式接口。

[QQ 官方扫码创建页](https://q.qq.com/qqbot/openclaw/index.html) · [WebSocket 接入](https://bot.q.qq.com/wiki/develop/api-v2/dev-prepare/event-emit/websocket.html) · [消息收发](https://bot.q.qq.com/wiki/develop/api-v2/server-inter/message/overview.html) · [群成员列表接口](https://bot.q.qq.com/wiki/develop/api-v2/autogen/api/v2_groups_group_openid_members.get.html)
