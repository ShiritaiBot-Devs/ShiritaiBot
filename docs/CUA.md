# 电脑操作（Computer Use）

[English](CUA.en.md) · [模型看到的工具定义](../examples/computer_use.tool.json) · [模型配置示例](../examples/cua.toml) · [原生入口](../src/shiritaibot/cua/__init__.py)

可以在主人私聊的智能体模式下说「看看当前窗口，告诉我页面标题，别点任何按钮」。需要操作时，把窗口名和期望看到的结果说清楚，例如「在计算器窗口算 7 加 5，看到结果 12 就停」。操作发生在运行 Bot 的电脑上。远程服务器、容器和手机聊天端不会自动连接你的个人电脑。

## 系统怎样调用

1. 主 Agent 通过原生工具表找到 `computer_use`。启用延迟工具时沿用 `tool_search` 和 `tool_call`。一次调用负责一个可验收的阶段。
2. [SubagentManager](../src/shiritaibot/subagent/__init__.py) 负责排队、限并发、取消及记录。普通请求、主人主动循环和定时任务直接拿到结果。已有工具授权的内置子代理复用当前执行名额，避免单并发下互相等待。
3. [长期目标](../src/shiritaibot/agent/goals.py) 收到任务 ID 后等待回报。子任务把完整结果送回原目标的收件箱，由主 Agent 决定是否完成或重规划。排队成功只说明请求已受理。
4. [执行循环](../src/shiritaibot/cua/runner.py) 每次观察后只允许一次输入。遇到暂停、接管、目标不唯一、判断不确定、权限变化或预算耗尽时停止使用这次观察。每次输入后重新读取界面，模型说完成也必须有证据。

群聊、非主人、协作会话和普通聊天模式拿不到工具。内置子代理仍受自己的工具清单和只读限制。开启工作区隔离会禁止真实桌面。Watch 可通知主动循环，探针不能直接操作电脑。运行情况与审批沿用原有监控入口。

## 参数与例子

必填项是 `goal`、`target` 和 `verify`。参数见 [Plan](../src/shiritaibot/cua/plan.py)。运行时还会交叉校验目标、动作和验收条件，拒绝未知字段。

**读取当前窗口**。允许提取结构化文字和本地 OCR，禁止给视觉服务传图。

```json
{
  "goal": "读取当前窗口可见文字",
  "target": {"window": "active"},
  "verify": {"check": "observe"},
  "strategy": "dom"
}
```

**操作一个已经打开的窗口**。把示例标题和可见结果换成实际应用中的文字。

```json
{
  "goal": "在 Native Sandbox 点击 Run Sample，看到 Successful run 就停止",
  "target": {"window": "Native Sandbox"},
  "verify": {"check": "text", "expected": "Successful run"},
  "allow": {"actions": ["click"]},
  "max_steps": 2,
  "seconds": 45
}
```

**网页查证**。在临时浏览器中从可见段落选取原文，再核对它仍在当前页。

```json
{
  "goal": "在 Python 文档首页找到关于 Tutorial 的介绍，返回原文",
  "target": {"url": "https://docs.python.org/3/"},
  "verify": {"check": "quote"},
  "allow": {"actions": ["scroll", "wait"]},
  "strategy": "dom"
}
```

| 参数 | 行为 |
| --- | --- |
| `target.window` | 只填一个窗口标题或可唯一匹配的标题片段。指定标题会尝试聚焦，`active` 绑定当前前台窗口，`list` 只配合 `observe` 列举窗口。 |
| `target.url` | 和 `window` 二选一。使用临时 Chromium，只允许公开 HTTPS 站点同源的 GET 和 HEAD。没有登录态，跨站资源、表单提交和下载可能无法使用。 |
| `verify.check` | `observe` 只读，`window` 只聚焦并核对，`quote` 摘录原文，`text` 检查可见结果。网页另有 `path` 精确匹配路径和 `selected` 检查明确的选中状态。 |
| `verify.expected` | `text`、`path`、`selected` 必填。`quote` 可指定包含的文字。验收条件在操作前已满足时返回零步成功。应选能区分结果的文字，避免用原本就存在的按钮名。 |
| `verify.area`、`verify.persist` | 前者用于限定 `selected` 的行或区域。后者在当前临时浏览器刷新后复核。关闭任务后临时数据会清除。 |
| `allow.actions` | 未指定时允许单击、滚动、等待，网页另有下拉选择和返回。可传空数组禁止输入。桌面双击、右击、拖动必须明确列出。 |
| `allow.fill`、`allow.hotkeys` | 仅允许已授权的非敏感单行原文和白名单内的桌面按键。若显式给了动作数组，还需列出 `fill` 或 `hotkey`。一次阶段只填一次，桌面输入作用于当前焦点。 |
| `max_steps`、`seconds` | 默认 12 步、180 秒，上限 40 步、600 秒。排队和暂停消耗阶段时间，外层调用也受会话预算约束。 |

## 决策、定位和执行

[决策层](../src/shiritaibot/cua/decision.py) 按会话覆盖和路由顺序选择第一个启用且兼容的模型。文本处理先查 `cua`，再查 `light` 和 `agent`。支持 System One Choice 和普通文本生成。视觉只查明确配置的 `vision` 和 `cua` 图像模型。可在模型设置中按需选择 Qwen 或其他已有模型。示例里的服务商、模型名和环境变量都能替换。项目不下载模型权重，不会自动配置密钥。

- `auto` 先用控件列表。缺少控件、需要桌面拖动或明确选不到目标时，可请求视觉模型。文字判断不确定时把任务交回主 Agent。
- `dom` 禁止发送截图。网页不截图，桌面仍在本机截取绑定窗口校验画面。模型仍可能收到可见文字、标题、选项和任务描述。
- `vision` 用图像模型提出一个结构化动作。Qwen 的 Chat Completions 请求默认关闭思考，限制单次输出。没有合适的模型就返回失败。
- `guided` 仅供下方的隔离诊断使用。

[候选生成](../src/shiritaibot/cua/options.py) 把当前可用的操作和目标组成短 ID。Choice 和文字模型收到相同定义，前者选择编号，后者也只需返回一个编号。执行器保管真正的元素引用与坐标。Choice 的初始门槛是选中概率至少 0.60、领先其他选项至少 0.15。门槛可按误操作样本复核，两个数均不代表任务正确率。程序拒绝超过 255 项的选择集、缺项的概率表和不合法的分布。

[视觉动作](../src/shiritaibot/cua/actions.py) 的 `desktop_act` 只在内部选择步骤出现。下面是一条点击提议，坐标从当前截图左上角起算，横纵范围均为 0 到 1。

```json
{"action":{"click":{"target":{"point":{"x":0.5,"y":0.25}},"button":"left","count":1}}}
```

每次只能给一个动作键，也可用 `{"action":{"choice":"k1"}}` 选择本轮列出的按键等候选。视觉模型没有执行权限，不能补写任意键盘文本。网页上的点必须落在唯一有效控件里。无名称的桌面点、画布以及识别出的发送、付款、删除、保存等风险动作走单次主人审批。风险识别依赖可见标签，可能漏判。不要把登录、支付、凭证和不可恢复的操作交给无人值守的执行器。

## 环境、隐私和停止

- 在源码目录运行 `uv sync`。网页优先使用本机 Chromium 系浏览器，也可设置 `SHIRITAIBOT_CHROMIUM` 指向浏览器，或运行 `uv run playwright install chromium`。浏览器使用临时配置并限制网络访问。建议在非 root 账户运行，以启用 Linux Chromium 沙箱。
- 真实桌面需要在已登录、已解锁的图形会话运行。Linux 实现使用 X11 和 XTEST，不支持原生 Wayland。系统 Python 有 PyGObject 和 Atspi 2.0 时优先使用活动窗口的无障碍树。可选安装 Tesseract 与 `chi_sim`、`eng` 语言包作为后备。X11 输入当前键盘布局之外的字符需要 libxdo。
- Windows 使用 Win32。macOS 使用 Quartz 与 AppKit，需要录屏及辅助功能权限。两者应在目标系统验证授权、缩放和输入法。桌面锁只在同一 Bot 实例内生效。
- 桌面默认按危险工具策略审批。按键、鼠标、焦点和画面变化会触发复查或停止。检测到接管或焦点丢失后，同一 Bot 进程再次操作窗口前需要一次主人确认。按键采用采样检测，极短的输入可能漏过。使用 `/stop` 停止，长期目标还可用 `/goal pause`、`/goal resume`、`/goal clear`。恢复时重新观察并撤销旧审批。已经发出的输入无法撤回。
- 截图在内存中处理，不写入任务回执。允许传图时，视觉服务可能接收到整个目标窗口。可见文字、任务、输入参数、审批和验收摘录可能出现在模型请求、会话历史或运行记录中。敏感字段检测无法保证识别全部秘密。

## 独立验收和诊断

下面的例子需要先构建 WebUI。它使用单独来源加载真实的外观组件，验证 `aria-pressed`、偏好存储和刷新结果。它只改变临时浏览器中的偏好，不能据此声称用户的 WebUI 已被修改。

```json
{
  "goal": "在隔离环境中显式选中深色并刷新复核",
  "target": {"url": "shiritai://appearance"},
  "verify": {"check": "selected", "expected": "dark", "persist": true},
  "strategy": "guided"
}
```

切换为 `dom` 可用同一界面对比文字模型和 Choice，切换为 `vision` 测定位。回执包含 `verified`、`untrusted_evidence`、`source`、`steps`、`reload_verified`、`failure` 和 `usage`。证据只作资料。模型用量记录请求数、传图次数、Token 及按币种估计的执行费用。未定价的调用计入 `unpriced`。主 Agent 的规划和复核费用另计。若 `verified` 为假，应按失败原因重新规划或询问主人，不能声称成功。

## 公开实现与取舍

- [DeskDive v0.4.0 的工具定义](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/mcp.rs#L237-L306)、[调用处理](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/mcp.rs#L420-L531)和[兼容性测试](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/mcp.rs#L817-L859)将观察和操作分开。它使用单键动作对象、归一化目标与版本信息，避免 `oneOf`。这里沿用单动作和新观察的约束，把版本留在本机，由暂停代次、单次引用和输入前复查约束。没有引入 DeskDive 守护进程、叠加层或其本地物理确认机制。
- [OpenAI Computer use 公开指南](https://developers.openai.com/api/docs/guides/tools-computer-use/)介绍观察、执行、反馈及自定义工具。本文只引用公开接口，未把任何参数归为 Skydive 私有实现。
- [TypeSafe Choice](https://docs.typesafe.ai/primitives/choice) 与[置信度文档](https://docs.typesafe.ai/confidence)说明选项与分布。这里使用选中概率和差值，未采用 Box 定位。
