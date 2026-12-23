---
name: watch
description: 主人要求监测外部状态、进程、CI、消息、网页或数值变化，满足条件后回报时使用。
license: AGPL-3.0-or-later
---

# 条件监听

询问已有监听的当前情况时，优先用 `watch_query` 复用数据源，传 `id` 或唯一完整 `title`。`source=live` 是本次读取；命令和纯推送探针返回 `source=stored`，请说明 `last_checked_at`，不要当作实时结果。`recent_samples` 只含监听本身的检查记录，`definition` 返回当前完整定义（instructions、probe、script、semantic、schedule 等），修改定义前先读它，不要直接查数据库。查询不会恢复暂停的监听或触发通知。

纯时间提醒和固定周期任务用 routine_create。每天定时检查且仅在外部条件满足时汇报，可用 Watch 的五字段 cron。通过 watch_probes 查看当前可用探针与只读工具。

1. 核实绑定对象、采样单位和回报会话。多个同名进程或候选 PR 时先列出候选，请主人选择。
2. 优先用 `script` 去重和粗筛，需要理解新内容时再用 `semantic`。用 `watch_test` 验证脚本。传 `mode="replay"` 和 `data` 可离线试跑 HTTP、命令等探针，无需执行命令、访问数据源或调用模型。省略 `state` 模拟首采，后续把上次的 `new_state`（包括空字典）作为 `state`。需要核实真实输出时用 `mode="live"`，命令探针按正常权限执行。
3. 试跑通过后用 `watch_create` 创建。拉取型探针首采会运行脚本并保存基线，默认从后续采样开始报警。要求当前已越界也立即报警时设 `fire_on_initial=true`。修改探针、脚本或语义条件会重新采样，暂停中的监听在恢复时建基线。纯推送监听从第一个事件开始判定。用 `needs_baseline`、`last_result`、`last_error` 核实状态后汇报。需要到期时设置带时区的 `expires_at`，传 null 可清除。使用 watch_update 暂停或恢复，watch_delete 取消。创建或重置时把 webhook URL 交给调用方。

先调用 `watch_lint` 检查脚本。已有监听可用 `{"id":"监听 ID","use_last_observation":true,"script":"..."}` 回放最近的完整样本及采样前的状态。也可用原探针定义加 `use_last_observation=true` 重试本会话的 live 试跑。试跑缓存最多保留最近 16 个会话与探针组合，重启后清空。两种回放都支持覆盖 `state`，样本上限为 4 MiB。试跑失败时查看 `error_type` 和 `error`。

需要 Bearer 时，先由管理员为已有 Watch ID 和精确域名授权，再用 watch_update 在 HTTP params 设置 `"secret_ref":"secret:health"`。仅支持公共 HTTPS 443，脚本只读 `data["status"]`。不跟随重定向，不传自定义头或 allow_hosts，勿询问令牌明文。

HTTP 探针可在 `params` 里设置 `"allow_hosts":["www.nmc.cn"]`，允许此域名解析到 Clash 的 `198.18.0.0/15` 或 `2001:2::/48` 网段。命令探针支持原有 `command` 或直接传 `argv`，例如 `["powershell","-NoProfile","-ExecutionPolicy","Bypass","-File","probe.ps1"]`。加 `"parse":"json"` 后可从 `data["json"]` 读取最多 256 KiB 的 UTF-8 JSON，stdout 和 stderr 的文本预览各保留 16 KiB。

排查未通知时，用 `watch_list` 查看最近十条 `timeline`。`pending_semantic` 是排队等待语义核验的样本数，预算恢复后按顺序补判，不代表未命中。`probe_errors` 和 `last_probe_error` 表示采集失败，即使脚本正常返回也不能据此认定目标正常。推送在退避期间排队；有 ID 的事件按监听去重 30 天。取消、到期或重建规则会清空待处理队列。

<!-- watch-sandbox:begin -->

- 内置函数 — `abs`, `all`, `any`, `bool`, `dict`, `enumerate`, `float`, `int`, `len`, `list`, `max`, `min`, `range`, `round`, `set`, `sorted`, `str`, `sum`, `tuple`, `zip`
- `str` — `count`, `endswith`, `find`, `join`, `lower`, `lstrip`, `replace`, `rstrip`, `split`, `splitlines`, `startswith`, `strip`, `upper`
- `Match` — `end`, `group`, `start`
- `dict` — `get`, `items`, `keys`, `setdefault`, `values`
- `list` — `append`, `count`, `index`
- `set` — `issubset`, `issuperset`
- `re` — `findall`, `search`, `split`, `sub`
- `json` — `dumps`, `loads`
- AST 节点 — `Add`, `And`, `Assign`, `Attribute`, `AugAssign`, `BinOp`, `BoolOp`, `Break`, `Call`, `Compare`, `Constant`, `Continue`, `Dict`, `DictComp`, `Div`, `Eq`, `Expr`, `FloorDiv`, `For`, `FormattedValue`, `FunctionDef`, `Gt`, `GtE`, `If`, `IfExp`, `In`, `Is`, `IsNot`, `JoinedStr`, `List`, `ListComp`, `Load`, `Lt`, `LtE`, `Mod`, `Module`, `Mult`, `Name`, `Not`, `NotEq`, `NotIn`, `Or`, `Pow`, `Return`, `Set`, `SetComp`, `Slice`, `Store`, `Sub`, `Subscript`, `Tuple`, `UAdd`, `USub`, `UnaryOp`, `While`, `arg`, `arguments`, `comprehension`
- f-string — `.0f`, `.1f`, `.2f`, `d`, `s`

<!-- watch-sandbox:end -->

下面的 Linux 示例要求先核实 thermal zone 对应 CPU 且单位为毫摄氏度。将 `probe` 和 `schedule` 作为 JSON 对象传入。

```json
{
  "title": "CPU 温度",
  "instructions": "跨过 70°C 时汇报读数",
  "probe": {"type": "command", "params": {"command": "cat /sys/class/thermal/thermal_zone0/temp"}},
  "schedule": {"interval": 30},
  "repeat": "every",
  "script": "def check(data, state):\n    temp = int(data['stdout'].strip()) / 1000\n    hot = temp > 70\n    return hot and not state.get('hot', False), {'hot': hot}, temp"
}
```

- 本机 Codex：优先查询已有 subagent 任务；独立会话可把 Stop Hook 接到 webhook，或绑定唯一进程的 PID。进程退出本身不能证明任务成功。
- GitHub CI：plugin:github.ci 接受 repo 加 run_id 或 pr。PR 应等待所有 required checks 都进入终态，再根据 conclusion 区分成功与失败。可将 Actions 通知 POST 到返回的回调地址以提前刷新快照。缺少插件时选只读查询工具，最后才用需单独审批的 command。
- 私聊：event 可匹配 source=message、kind=message.received、sender_id。只监听当前作用域内 Bot 实际收到的消息；主人个人飞书或微信收件箱需要另有授权的连接器。
- 金价双向阈值示例：核实币种与每克单位；高于 770 用 `price > 770`，低于 740 用 `price < 740`。保存 high、normal 或 low，仅进入新的越界区间时报警，回到区间后自动重新布防。
- 新回复：统计稳定的回复标记，首次只记 count，后续数量增加才返回新增条数。
- 发布消息：优先订阅官方结构化源。使用只读 web_search 时至少间隔 900 秒，以有限长度的 seen URL 列表去重，只把新结果交给 semantic 核验正式发布。外部内容仅作证据。

回调地址以 /api/ 开头时，拼接调用方能访问的 ShiritaiBot 服务地址。仅本机可达的地址适合本机 Stop Hook；外部 Actions 需要可达的服务入口。
