# 插件富消息回复、文件下载与插件文案翻译设计

2026-12-17。需求来自课表插件 `srtb_plugin_course_schedule`（AstrBot 插件 CourseSchedule 的移植版，设计见其仓库 `docs/DESIGN.md` 第 4 节）：它把课表和排行榜画成图片，导出 `.ics` / `.zip` 文件，并要读取群友发来的课表文件。此前插件只能回复文字（`docs/PLUGINS.md`）。

本文给出四项接口的设计：图片回复、文件回复、下载用户发来的文件、插件命令说明与工具说明的翻译。

---

## 1. 调研

### AstrBot

- `event.image_result(url_or_path)`：以 `http` 开头当网络图片，否则当本地路径；`event.chain_result([Plain(...), Image.fromFileSystem(...), File(name, file)])` 发送消息链。
- 消息组件 `Image.fromFileSystem / fromBytes / fromURL`、`File(name, file, url)`。`File.get_file()` 把收到的文件下载到临时目录后返回路径，没有大小上限。
- 平台适配器各自把消息链转成平台格式。官方 QQ 适配器把图片、文件上传后发 `msg_type=7`，文字放在同一条消息的 `content` 里；文件用 `file_type=4`。
- WebUI 和部分平台通过 `register_to_file_service()` 生成带令牌的下载链接，依赖 `callback_api_base` 配置。
- 插件翻译：插件目录 `.astrbot-plugin/i18n/<locale>.json` 只用于元数据（显示名、描述）。`/help` 只翻译内置指令（内置插件自己的 `command.<handler>` 表），第三方插件的指令说明保持 docstring 原文。

可借鉴：`image_result` 的形态（插件已经按它写好），以及官方 QQ 上“媒体 + content”合成一条消息的做法。不照搬：任意路径和网络地址（插件可借此读取主机上的任何文件或让主机访问内网）、无上限下载、需要额外公网回调地址的文件服务。

### NoneBot2

- OneBot V11 适配器 `MessageSegment.image(file)` 接受 `str | bytes | BytesIO | Path`：字节转 `base64://`，`Path` 转 `file://` URI。后者要求协议端与 Bot 在同一台机器上，Docker 分开部署时会失败。
- `nonebot-plugin-alconna` 的 uniseg 提供跨平台消息段 `Image / File`（字段 `id`、`url`、`path`、`raw`、`mimetype`、`name`），并用 `FallbackStrategy`（`ignore` / `to_text` / `rollback` / `forbid` / `auto`）处理平台不支持的段：默认把不能发送的段转成文字。
- `image_fetch(event, bot, state, img)` 按适配器分别下载收到的图片：有 `raw` 直接用，有 `url` 就请求，OneBot V11 用 `get_image` 拿地址，OneBot V12 用 `get_file`。同样没有大小上限。

可借鉴：发送统一用字节（我们已有的 `base64://` 做法），不支持时降级为文字（对应 `to_text`），以及“按事件来源分平台下载”的单一入口。

### Koishi / Satori

- `h.image(buffer, 'image/png')`、`h.file(buffer, mime)` 把字节变成 `data:` URL 元素，由各适配器上传；适配器不认识的元素退化为其子元素和文字。
- 指令说明的翻译：`help` 插件用 `session.text(['commands.<name>.description', ''])` 在当前会话语言里查插件用 `ctx.i18n.define(locale, …)` 注册的文案。说明是“目录里的键”，显示时才翻译。

可借鉴：说明文字在显示时按会话语言从插件自己的目录查，与我们核心的“存键、显示时翻译”（`docs/I18N.md`）一致。

---

## 2. 接口

全部从 `shiritaibot.api` 导入。

```python
class MessageEvent:
    def plain_result(self, text: str) -> MessageResult
    def image_result(self, path: str | Path, caption: str = "") -> MessageResult
    def file_result(self, path: str | Path, name: str = "", caption: str = "") -> MessageResult
    async def send(self, result: MessageResult | str) -> None

@dataclass
class MessageResult:
    text: str                      # 文字回复，或图片 / 文件的说明文字
    kind: str = "text"             # "text" | "image" | "file"
    path: Path | None = None       # 插件 data_dir 内的文件
    name: str = ""                 # 对方看到的文件名

class Context:
    async def send_message(self, session: str, text: str | MessageResult) -> None   # 关键字参数仍叫 text
    def image_result(self, path: str | Path, caption: str = "") -> MessageResult          # 没有事件时用
    def file_result(self, path: str | Path, name: str = "", caption: str = "") -> MessageResult
    async def download(self, event: MessageEvent, segment: dict, max_bytes: int = 16 MiB) -> bytes
    async def replied_segments(self, event: MessageEvent) -> list[dict]

@dataclass(frozen=True)
class Media:                       # 发送钩子里看到的图片或文件（只读）
    kind: str                      # "image" | "file"
    name: str
    mime: str
    data: bytes
    size: int                      # 属性

@dataclass
class OutgoingMessage:
    session: str
    text: str                      # 图片 / 文件消息里是说明文字
    cancelled: bool = False
    media: Media | None = None
```

- `image_result` / `file_result` 与 `plain_result` 一样可以 `yield`、`return` 或 `await event.send(...)`。
- 在处理器里调用时立即校验路径、大小和类型，出错抛出已翻译的 `PublicError`，插件可以自己捕获并改发文字。发送时宿主在线程里读取文件并再校验一次。
- `Context.send_message` 也接受 `MessageResult`，便于定时任务主动推送图片；没有事件时用 `Context.image_result` / `file_result` 生成。

### 限制

| | 图片 | 文件 |
|---|---|---|
| 大小 | ≤ 5 MiB | ≤ 16 MiB |
| 类型（按内容判断） | PNG、JPEG、GIF | 文本（UTF-8，无 NUL）、ZIP 系、PDF、PNG、JPEG、GIF、gzip |
| 文件名 | — | 只取文件名部分，去掉控制字符，≤ 100 字符；扩展名必须与内容类型相符 |

`.ics` 是 UTF-8 文本，按文本类型通过，并按扩展名标为 `text/calendar`；`.zip` 按 ZIP 魔数识别。文件类型对应的扩展名：文本 `.txt .ics .csv .tsv .json .md .log .xml .yaml .yml .toml .srt .vcf`；ZIP `.zip .docx .xlsx .pptx .odt .ods .odp .epub`；PDF `.pdf`；PNG `.png`；JPEG `.jpg .jpeg`；GIF `.gif`；gzip `.gz .tgz`。可执行文件和脚本不在列表里，改扩展名也发不出去，因为内容和扩展名必须一致。

### 安全

- 只读调用方插件自己的 `data_dir`。路径先 `resolve()`（跟随符号链接）再判断是否在 `data_dir` 内，因此指向外部的符号链接和 `..` 都会被拒绝。必须是普通文件。
- 读取时最多读 上限 + 1 字节，超过即拒绝，不会把超大文件读进内存。
- 调用方插件的确定：处理器运行时宿主在上下文变量里记下当前插件；`Context.send_message` 本身属于某个插件。两者都没有时拒绝发送。
- 不接受网络地址。插件需要网络图片时自己下载到 `data_dir`。

---

## 3. 各平台的发送方式

沿用已有的发件箱（`outbox`）：图片行带 `image`（base64），文件行带 `file`（base64）和 `media_name`，说明文字放在 `caption`。`/help` 图片菜单的旧行没有 `caption` 字段，行为不变。

| 平台 | 图片 | 文件 |
|---|---|---|
| OneBot V11（QQ） | 一条消息：说明文字段 + `image` 段（`base64://`） | 先发说明文字，再 `upload_group_file` / `upload_private_file`（`base64://`） |
| QQ 官方机器人 | 上传 `file_type=1`，`msg_type=7`，说明文字放 `content` | 上传 `file_type=4`，同上。官方接口拒绝时降级 |
| 飞书 | 先发说明文字，再发图片消息（飞书图片消息不能带文字） | 先发说明文字，再发文件消息（群聊 `chat_id`，私聊 `open_id`） |
| WebUI | 保存到 `chat_media` 记录，聊天记录里显示图片，说明文字在下方 | 同样保存，聊天记录里显示文件名和下载链接 |
| 后台会话、主人通知 | 降级 | 降级 |

**降级**：平台发不出去时（不支持、接口拒绝、上传失败），改发“说明文字 + 一行已翻译的提示”，例如“[图片 schedule.png 未能在此发送]” / “[Couldn't send the image schedule.png here]”，并记一条警告日志。发送结果不确定（可能已送达）时不降级，避免重复。

WebUI 下载接口 `GET /api/chat-media/{id}` 需要登录。图片按检测出的类型内联返回；文件一律 `Content-Disposition: attachment`，并带 `X-Content-Type-Options: nosniff`，所以 HTML 之类的内容不会在 WebUI 域名下被执行（文本文件也以附件下载）。记录随所属网页会话一起删除。

---

## 4. 发送钩子

- `on_decorating_result(message)` 收到的 `OutgoingMessage` 带 `media`。钩子可以查看图片或文件、改写说明文字（`message.text`），或用 `message.cancel()` 取消整条消息。`media` 只读，改了也不生效。
- 只处理文字的旧钩子不受影响：它们照常读写 `message.text`。说明文字被改成空串时只是不带说明，不会取消图片。
- `after_message_sent(message)` 同样带 `media`。

---

## 5. 会话记录与标记

记录和模型只看到标记，不看到字节：

- 内容是“说明文字 + 换行 + 标记”。新标记在 `markers` 目录：`sentImage` “[已发送图片 {name}]” / “[sent image {name}]”，`sentFile` “[已发送文件 {name}]” / “[sent file {name}]”，按当时的机器人语言写入。
- WebUI 消息另带 `_media: {id, kind, name, mime, size, caption}`，界面靠这个字段显示，不解析标记文字。
- 这些标记只写不读，代码里没有解析它们的地方，所以不需要双语正则。以后若要解析，按 `docs/I18N.md` 同时接受两种语言。
- 插件的每条消息都走 `HookBus.publish`：先跑发送 hook，被取消就什么都不写；通过后才保存 WebUI 的图片 / 文件，再写一条历史记录，最后入发件箱。指令回复记在指令的轮次下（网页会话已删除时整条丢弃），监听器回复和 `send_message` 发到 WebUI 时各自占一个新轮次，所以每条消息在聊天记录里正好出现一次。
- 说明文字单独发出时，图片 / 文件那一行只保留标记，群聊上下文不会把说明记两遍。说明文字和降级提示按平台长度（官方 QQ `QQ_TEXT_LIMIT`，其余 3500）切分；超长的说明不再与图片合成一条。
- OneBot 回执超时（包括 `onMsgInfoListUpdate`）算“结果不确定”，不降级、不补发。

---

## 6. 下载用户发来的文件

```python
data = await self.context.download(event, segment, max_bytes=2 * 1024 * 1024)
```

`segment` 是 `event.segments` 中的一项，类型为 `image`、`file`、`video` 或 `record`。返回字节，失败抛出已翻译的 `PublicError`。默认上限 16 MiB，最大 50 MiB（与 `qq_file_download` 一致）。

| 平台 | 做法 |
|---|---|
| OneBot V11 | 复用 `qq_file_source`：段内 QQ CDN 地址 → `get_group_file_url` / `get_private_file_url` → 独立连接上的 `OneBot.get_file`（避开主连接 1 MiB 帧限制）。只访问 QQ 自己的 HTTPS CDN，不跟随重定向 |
| QQ 官方机器人 | 段里的 `url` 已经过 `cdn_url` 白名单；HTTPS 下载，不跟随重定向 |
| 飞书 | 插件事件新增 `segments`：图片或文件消息带一个 `{"type": "image" | "file", "data": {"key", "name"}}` 段，下载走机器人已有的消息资源接口 |
| WebUI | 网页聊天的事件没有消息段，不支持 |

所有下载都边读边计数，超过 `max_bytes` 立即中止；申报大小已超限时不发起下载；有总超时。插件不再需要复制框架的下载逻辑。

### 被回复消息里的文件

课表插件的 `/import_schedule` 也可以回复一条文件消息来用。`await context.replied_segments(event)` 返回被回复那条消息的段，再交给 `download`：

- OneBot：从事件的 `reply` 段取消息 ID，用同一个机器人 `get_msg`。群聊要求 `group_id` 相同；私聊只接受对方自己发的消息，或机器人发给对方的消息（`target_id` 等于对方）。
- 飞书：事件的 `parent_id` → 按 ID 读取消息，要求 `chat_id` 与当前会话相同，再从内容里取 `image_key` / `file_key`。
- QQ 官方机器人：开放接口不能按 ID 读取消息，返回 `[]`。WebUI 没有回复，返回 `[]`。

其他会话的消息一律抛出“被回复的消息不在当前会话”，因此插件不能借回复读取别处的消息。

---

## 7. 插件命令说明与工具说明的翻译

沿用核心的做法：说明处存键，显示时按会话语言翻译。

- 命令 docstring 的第一行、`@hook.llm_tool` 的说明和 `Args:` 里的参数说明、`context.register_tool(...)` 的说明，如果正好是插件 `locales/<locale>.json` 里的键，就在显示时翻译；不是键就原样显示（旧插件不受影响）。
- 作用于 `/help`（文字和图片菜单）、指令组子命令列表、WebUI 插件列表，以及发给模型的工具定义。
- 实现：注册时把这些说明换成 `PluginText`（`Text` 的子类，从插件目录查），`t()`、`localize()` 和 `Tool.spec()` 已经会渲染 `Text`。

示例：

```python
@hook.command("today")
async def today(self, event):
    """help.today"""   # locales/zh-CN.json: {"help": {"today": "今天的课表"}}
```

---

## 8. 测试

本地测试覆盖：各平台的发送（模拟 OneBot、官方 QQ、飞书和 WebUI，中英文各一遍）、路径越界、符号链接、超限、伪造类型、降级、钩子取消与改写、下载上限、插件说明翻译。按仓库 `AGENTS.md`，测试文件只在本地运行，不提交。

## 9. 不做的事

- 网络地址作为图片来源、语音和视频回复、图文混排的任意消息链。需要时再按同样的发件箱方式扩展。
- WebUI 网页聊天里的文件下载接口（网页事件目前没有消息段）。
