# 协议端接入

在 Python 宿主创建 Application 时注册协议。每个配置实例得到独立的连接和事件接收器。
协议名称使用 `ext_` 前缀，例如 `ext_demo`。配置中的 `id` 是实例 ID，同一协议可以有多个实例。

```toml
[[adapters]]
id = "office"
type = "ext_demo"
owner_id = "123"
enabled = true
```

下面的 `client_factory` 由接入方提供。客户端负责连接、认证、重连和将平台收发格式映射到下面的调用。

```python
from shiritaibot.api.adapter import Adapter, Delivery, EventSink, IncomingMessage
from shiritaibot.app import Application


class Demo:
    def __init__(self, cfg, emit: EventSink, client):
        self.emit = emit
        self.client = client
        self.status = "disconnected"

    async def run(self):
        async with self.client as client:
            self.status = "connected"
            try:
                async for item in client.messages():
                    await self.emit(IncomingMessage(
                        message_id=item.id,
                        sender_id=item.sender,
                        group_id=item.group_id,  # 私聊传 None
                        mentioned=item.mentioned,
                        text=item.text,
                    ))
            finally:
                self.status = "disconnected"

    async def send(self, message: Delivery) -> str:
        return await self.client.send(
            message.kind, message.target, message.text,
            image=message.image, file=message.file, filename=message.filename,
            request_id=message.id,
        )


def build(home, client_factory):
    def connect(cfg, emit):
        return Demo(cfg, emit, client_factory(cfg))

    return Application(home, adapters=(Adapter("ext_demo", connect),))
```

- 工厂只创建对象，在 `run()` 中开始收件。宿主通过取消任务关闭连接，连接关闭后旧接收器不再转发事件。
- `IncomingMessage` 的发送者和群 ID 使用稳定的平台 ID，允许字母、数字和 `_.@-`，最长 128 字符。消息 ID 在同一渠道内去重。宿主根据配置和身份目录决定权限。
- 私聊审批菜单优先处理回复，已处理的消息不会进入插件或对话。开启群上下文时，未唤醒机器人的群消息也会按会话记忆作用域记录。
- 插件事件的 `event.platform` 保留协议名（如 `ext_demo`）。命令帮助、命令执行和消息监听均匹配 `Platform.EXTENSION`，默认的 `Platform.ALL` 包含扩展协议；仅限 `Platform.QQ` 等内置平台的处理器不匹配。
- `GroupJoined(group_id=...)` 报告机器人入群，是否启用由群策略决定。`AdapterNotice(event_id=..., topic=..., title=..., payload=...)` 交给主动任务管线。可用 `EVENT_SCHEMA.json_schema()` 获取入站联合类型的 JSON Schema。
- `send()` 成功应返回非空回执 ID。发送异常或缺少回执时，发件箱保留 uncertain 状态，避免重复投递。
- `Adapter` 可指定私聊和群聊能力、文本长度上限、提示词和回复流。提示词属于宿主策略，Agent 只使用返回的工作与对话文本。内置协议的专用附件解析和回执策略保留在 adapters 下。
