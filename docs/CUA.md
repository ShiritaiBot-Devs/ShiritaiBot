# 电脑操作（Computer Use）

[English](CUA.en.md) · [工具定义](../examples/computer_use.tool.json) · [路由示例](../examples/cua.toml) · [执行入口](../src/shiritaibot/cua/__init__.py) · [设计与实测交接](CUA-HANDOFF.md)

在私聊的智能体模式直接说「列出计算器窗口里可以点的控件，不截图」或「在计算器中算 7 加 5，读到 12 就停」。`computer_use` 是原生延迟工具，共用工具检索、权限、审批、子代理调度和运行监控。每次调用可处理一个阶段或一段可逐步核验的短流程。桌面指运行 Bot 的电脑，服务器不会自动连接聊天端所在的电脑。

## 启用与平台

在源码目录使用 `uv run shiritaibot run --extra cua --home data`。只准备依赖时用 `uv run shiritaibot sync --extra cua --home data`。每次启动应保留 `--extra cua`，还需要其他可选依赖时可重复传 `--extra`。直接嵌入应用的宿主可用 `uv sync --extra cua`。普通部署可省略此依赖组。示例配置没有预置密钥，无需下载模型权重。

| 执行环境 | 所需条件与已知限制 |
| --- | --- |
| 隔离浏览器 | 安装 Chromium 系浏览器，或指定 `SHIRITAIBOT_CHROMIUM`，也可执行 `uv run --extra cua playwright install chromium`。建议用非 root 账户运行以启用 Linux Chromium 沙箱。新建临时配置，仅向固定的公开 HTTPS 同源地址转发 GET 和 HEAD，不带 Bot 凭据、原浏览器 Cookie 或系统代理。阻止跨源重定向、下载、弹窗、WebSocket 和本地网络。需要登录、跨域资源或 iframe 的页面可能不可用。 |
| Linux 桌面 | 需要已解锁的 X11、XTEST 和相同图形会话。原生 Wayland 不支持。系统 `/usr/bin/python3` 需能导入 PyGObject 与 Atspi 2.0。目标应用也要导出无障碍树。未导出时，获得许可后可使用本机 Tesseract 和 `chi_sim`、`eng` 语言包。输入当前布局没有的字符时临时借用未分配的键码，结束或取消后恢复。 |
| Windows / macOS | **尚未真机验证**。Windows 使用 UI Automation 与 Win32。macOS 使用 AX 与 Quartz，需辅助功能权限，截图时还需要录屏权限。请先用只读任务检查控件、缩放和输入法。 |

Linux 上可安装系统的 `python3-dbus`，优先批量读取 AT-SPI 缓存和控件。缺少该包时使用 Gio，批量结果不完整时重新读取。后台读取仍要核对进程、窗口和客户区。GTK 窗口的阴影边距只参与几何匹配。

无控件时可选择本机识别。默认 `SHIRITAIBOT_CUA_OCR=auto` 对密集文字优先使用 Tesseract。需要识别稀疏文字或艺术字体时，使用 `uv run shiritaibot run --extra cua --extra cua-ocr --home data` 启动。依赖同步和每次启动都保留这两个参数。可选包自带 CPU 识别模型。也可将变量设为 `tesseract` 或 `rapidocr`，后者在不可用或无结果时回退到 Tesseract。小块文字、输入回读仍依赖 Tesseract。工具不会在执行时下载模型。

## 权限与安全边界

- 默认只有主人拥有能力。管理员在现有权限页可按用户或角色分别授予 `computer_use:browser`（临时浏览器）和 `computer_use:desktop`（真实桌面，包括读取窗口）。管理员身份本身不自动获得桌面。用户规则优先于角色规则，同一层优先查具体范围，再查兼容的 `computer_use` 或 `computer` 总开关。只想开放网页时只授予浏览器范围。
- 群聊、协作会话、插话和普通聊天不可调用。工作区隔离禁止访问真实桌面。内置子代理还受工具清单和只读策略约束。Watch 探针不能直接调用。工具可见并不意味着两种目标都已获准。入口和执行前都会复核实际目标、会话、身份与工具策略。
- 主人在前台会话列举窗口、只读标题适用普通风险策略。读取正文、操作桌面或可能上传图像仍适用危险工具策略。前台主人直接发起的任务，只有当工具调用和具体动作的策略都是「允许」时，执行器才省略二次审批。这也适用于转发、发送、删除、支付和坐标操作。若希望保留人工审批，请将该会话的相应策略设为「手动」。一次性授权不等于长期放行。后台任务、长期目标、子代理与其他用户仍单独审查风险动作。
- 可在同一台电脑切到审批页。确认后等待鼠标和按键释放，重新定位原进程和窗口并核对目标。只读失焦不会锁住下一轮。正在输入时接管会停止本轮操作。主人在同一会话发起可辨认的新请求后可按该会话策略重新操作，旧请求重放、后台任务和其他会话仍需确认恢复。已发出的输入无法撤销。读取桌面后，同一轮使用 shell 或派发子代理需要人工确认。禁止绕过拒绝或接管。
- 截图只在内存中处理。`SHIRITAIBOT_CUA_NO_SCREENSHOTS=1` 禁止 CUA 截图。即使零截图，任务、标题、控件、文字变化、输入参数、审批与回执仍可能进入模型请求或会话记录。敏感字段检查无法覆盖所有隐私信息。

工具入口的审批发生在排队前，等待期间没有运行名额或桌面占用。若主人明确希望自己的桌面任务免重复确认，可在对应执行策略里仅为工具 `computer_use`、动作前缀 `computer:desktop` 设为允许。该授权覆盖读屏和具体输入，包含可能产生外部影响的动作。会话覆盖和拒绝规则仍生效。授权不会放宽窗口绑定、已配置的截图禁令、秘密字段检查、接管或工作区隔离。Linux 图形会话可通过 `notify-send` 提醒主人在 WebUI 处理审批，通知不切换焦点，也不含窗口文字。

## 窗口与弹窗

- 同一轮的具名窗口按原生窗口句柄和进程绑定。非目标列表刷新不会单独触发重新决策。目标变更、焦点转移、命中另一对象或弹出新对话框时，当前判断失效。可跟踪的同一行发生移动时，先重新计算位置再做原生命中测试。
- 当系统提供了唯一的嵌套弹窗，返回 `scope=dialog`，文字、候选控件和命中结果都限定在最内层弹窗。隐私检查仍覆盖整个窗口。存在多个并列弹窗且无法确认层级时停止。短流程遇到弹窗会交回主模型。
- 对同级、同尺寸且不重叠的可点击行，可从各自行内的两行原生文字提取 `control` 和 `area`。同名时按完整副标题区分，无法确认就先询问。列表顺序、位置、相似名称提示和 `sender_hint` 都不能单独证明身份。
- 主模型规划和验收。单个明确的控件由本地解析。短流程中的 `choose` 只给决策模型发送限定的选项。新一轮请求保留近期观察，较早的界面清单从请求中折叠，原始会话记录保留。打开菜单可用指定 `control` 的 `actions=["right_click"]` 和 `transition`。菜单消失后，会等新面板出现，期间只读。界面变化仅证明操作引起的变化，送达还需要单独凭据。

前台主人明确点名一个窗口、任务只需界面工具且当前策略已允许时，Linux 可在规划前被动读取原生候选。请求中明确写「允许本地读屏」时，可在已激活且缺少原生内容的窗口补充本地识别。预读不激活窗口。窗口内容按不可信数据交给模型。旧控件和旧布局不能作为下一轮操作依据。

## 主模型如何拆任务

[Plan](../src/shiritaibot/cua/plan.py) 要求 `goal`、`target`、`verify`。目标三选一。用 `window` 指定唯一窗口标题片段，`url` 在隔离浏览器内访问公开 HTTPS 页面，`open_url` 配 `verify.check=launch` 交给本机默认浏览器。后者限主人前台会话，占用真实桌面权限，可能使用已登录的浏览器。回执 `launch_accepted` 只证明系统已接收请求，无法证明加载完成。`active` 指前台窗口，`list` 只与 `observe` 配合。以下是同一模拟应用中的四次独立调用。每一步都要检查上一步回执。

```json
{"goal":"查看控件","target":{"window":"通讯录实验室"},"verify":{"check":"controls"}}
```

```json
{"goal":"在空白搜索框查找小蓝","target":{"window":"通讯录实验室"},"allow":{"control":"搜索联系人","fill":"小蓝"},"verify":{"check":"field","expected":"小蓝"}}
```

```json
{"goal":"打开准确匹配的联系人，核对新出现的会话标题","target":{"window":"通讯录实验室"},"allow":{"control":"小蓝"},"verify":{"check":"transition","expected":"当前会话 小蓝"}}
```

```json
{"goal":"核对会话后仅填写草稿","target":{"window":"通讯录实验室"},"allow":{"require_text":"当前会话 小蓝","control":"输入消息","fill":"测试 cua"},"verify":{"check":"field","expected":"测试 cua"}}
```

`allow.control` 限定一个完整的原生控件名。从 controls 或 observe 返回的 untrusted_controls 逐行读取 JSON。只复制 control 字段，角色和状态不属于名称。程序从刚读到的控件中解析，缺失、重名或列表截断时停止。点击一次或自动聚焦并填写空白框，无需再请外部模型猜坐标。若只传 `actions=["fill"]` 就不会自动点击。`require_text` 要求每一步都能找到指定整行文字或窗口标题，适合核实当前对象。草稿回显只能证明输入内容。

| 验收方式 | 含义 |
| --- | --- |
| `observe`、`window`、`controls` | 只读，省略 `allow`。分别取正文及原生控件、窗口标题、控件清单。已知窗口名查看内容只需一次 observe。window 可用 expected 核对完整标题。`controls` 可按 `expected` 或 `area` 过滤。 |
| `changes` | 只读，返回短时间内新增、移除或位置变化的内容。`expected` 可过滤事件，无匹配变化返回 `unverified`。 |
| `watch` | 只读，用 `expected` 描述希望模型从事件流中辨认的情况。只返回模型选中的历史记录，当前状态须重新确认。 |
| `launch` | 仅确认本机默认浏览器收到请求。 |
| `transition` | 指定 `allow.control` 点击一次，检查新出现的可见内容，可用 `expected` 限定。未指定时只证明有变化，请核对具体内容。 |
| `text`、`control`、`selected`、`field`、`path` | 需 `expected`。操作后分别检查独立可见整行、唯一可用控件名、真实选中状态、桌面焦点编辑框全文、网页路径。控件检查可用 `area`。OCR 无法证明控件状态。若条件本就满足，`already_satisfied=true` 表示跳过了输入。 |
| `quote`、`persist` | 前者从可见段落选择并复核原文，后者在临时浏览器内刷新后复核。 |

桌面单步 `native`、`dom` 的 `text` 检查省略 `allow` 时，仅在授权窗口或指定区域的可见文字中查找一次。可以匹配控件内的时间等文字。未找到返回 `unverified`，不发起决策请求、不点击、不滚动。若要执行后验收，请显式指定 `allow.control` 或 `allow.actions`。操作验收仍要求独立整行。

原生列表中的点击区域可能和带名称的行分属父子节点。程序核对唯一父子关系、同一边界、两行文字及实时命中。行内按钮不继承整行操作。已结束输入的单行编辑框出现宽度变化时，仅允许在原标识、位置、高度、焦点和全文吻合时确认回显。

切换会话或弹窗时，`untrusted_view_text` 可包含新出现的文字及动态状态。它不参与成功判定。从弹窗返回原界面时，只附加动态提示，防止把原界面的旧内容当成刚刚产生的结果。需要核对时结合当前对象、时间和内容。

其余操作省略动作列表时允许点击、滚动、等待，网页还允许选择和返回。显式动作列表必须和 `fill`、`hotkeys` 一致。只允许给定的单行非敏感原文和白名单快捷键。双击、右击、拖动需列明，拖动需视觉。若只等某个已知结果，可用 `allow.actions=["wait"]` 本地复查。阶段默认 12 步、180 秒，上限 40 步、600 秒。会话自身另有预算。

## 组合定位和短流程

如果已有授权的专用工具、API、MCP 或命令行能完成任务，主模型优先使用它们。只有界面能提供答案时，先用 `controls` 获取名称，或用 `locate` 查找一个准确名称。下面的调用只读当前窗口，不输入。

```json
{"goal":"确认目标的来源","target":{"window":"工作区"},"verify":{"check":"locate","expected":"预览"}}
```

返回的 `target_kind` 区分直接命名的控件 `control`、从同一控件的唯一子标签恢复的名称 `descendant`、系统里只有文字的 `native_label` 以及本机识别的文字 `ocr_label`。定位成功表示找到了名称。文字本身不能证明可点击。用 `region` 缩小范围，用 `allow.area` 指定控件的完整分组。存在重名、被遮挡或读取被截断时，先重新定位。

有原生读数时，`controls` 和 `locate` 会附带 `coverage`，只统计指定区域内导出的控件，不受搜索词影响。`named` 包含禁用项 `disabled_named` 和根据子标签恢复名称的 `derived_names`。另列无名控件 `unnamed` 和网页画布 `canvas`。全窗口有命名控件时，`named_by_region` 按控件中心统计五个重叠区域，不能相加。区域计数为零时，先检查系统标签或应用接口。遇到 `incomplete=true` 时，不能根据缺失项判断目标不存在。统计不代表点击许可。

Linux 上，对有名字的窗口执行原生只读检查时，支持按进程、标题和窗口范围匹配后台控件，不切换前台。持续监听和键鼠操作仍核对前台。若 native_status 为 app_not_registered，先检查应用是否已接入 AT-SPI。部分 Electron 应用需要在启用桌面无障碍后，带 `--force-renderer-accessibility` 参数重新启动。

默认不截屏。单步桌面任务明确传 `allow.control` 与 `allow.click_label=true` 时，找不到真实按钮才尝试唯一的系统文字及命中测试。单独获得截图授权后，桌面 `locate` 和这种点击可用 `strategy=dom` 或 `auto` 在指定区域做本地 OCR，即使无障碍树已提供部分控件。图片不发送给模型。没有指定区域时会读取整个目标窗口。仅当前台主人在具名窗口使用 transition，且精确匹配到搜索、联系人等少量导航词时，可沿用原授权。其他推断出的标签仍按会话策略复核，拒绝、重名或与已知控件冲突就停。不可凭文字推断编辑权限、选中状态或用户身份。

对一个窗口或同源网页，可以把已知步骤放在同一个 `workflow` 中。示例中的控件、标题和结果应来自实际观察。

```json
{
  "goal": "选中合适的视图并检查预览",
  "target": {"window": "工作区"},
  "workflow": [
    {"op": "click", "control": "视图", "until": {"check": "control", "expected": "紧凑"}},
    {"op": "choose", "question": "哪种视图适合比较多行数据？", "choices": ["紧凑", "宽松"], "until": {"check": "control", "expected": "预览"}},
    {"op": "click", "control": "预览", "require_text": "工作区"}
  ],
  "verify": {"check": "text", "expected": "预览已就绪"}
}
```

- 一次 1 至 12 步，默认 `native`，省略 `allow` 和 `persist`。末步用顶层 `verify`，前面每步写 `until`。桌面 `fill` 可省略 `until`，执行器会核对同一编辑框的完整回显。检查支持 `text`、`control`、`selected`、桌面填写后的 `field`、网页的 `path`。用能区分前后状态的证据，已有结果会跳过相应输入。
- `click` 和 `fill` 指定准确的 `control`，后者还需单行 `fill` 原文，只写空白框。自动聚焦和输入各占一次动作。用 `require_text` 绑定稳定的标题或独立整行，填写后仍会核对。只等待用 `wait`。在 `choose` 中给决策模型一个局部问题，候选限定为 `choices` 中 2 至 12 个全名和当前可见可用控件的交集。
- 共用单次授权范围、桌面占用、`max_steps` 和 `seconds`，风险操作按上面的会话策略逐项复核。每次等待目标或结果的 `wait_ms` 默认 2400，范围 100 至 15000。操作后只等待结果，不重放动作。遇到模态弹窗、焦点变化、过期决定或验证失败即中止。回执 `workflow.checkpoints` 列出已验收的步骤、输入次数、观察版本和相对毫秒，`stopped_at` 从 1 计数。若 `outcome_unknown=true`，先核对副作用，禁止直接重跑。临时浏览器关闭后无法自动恢复原页面。

- 搜索后打开条目可用连续的 `fill` 和末步 `pick`，并设顶层 `transition`。只接受同一输入框回显后新出现的匹配行。仅凭关键词与独立类别标记就能定位时，`category` 可让本地选中唯一一条。其他情况用 `question` 在最多 12 项内选择。System One 选择须至少 0.85，且领先至少 0.40。候选变化、同名无法区分或缺少可靠标识时停止。核对打开后的标题，再处理后续任务。
- 原生屏幕键盘在有唯一聚焦的空编辑框、至少六个不同字母数字键和稳定控件标识时，支持用多个单字符 `click` 搭配末步 `transition`。省略中间 `until` 会启用逐键回读。按键或目标字段变化、前缀不符或读不到最终结果时停止。通用流程不会凭坐标依次盲点。
- 对已授权本地读屏的具名桌面窗口，`strategy=dom` 的短流程仅允许全窗口 `click` 和 `wait`，中间步骤必须用独立整行 `text` 核验，末步可用 `transition`。每一步都重新定位。只读 `observe` 可用 `verify.wait_ms` 延迟至多 15000 毫秒。在识别到加载百分比等信号时，执行器在剩余时间内合并过渡画面。
- 单次具名窗口只读查询可以容错补全遗漏的 `goal=observe`。若状态为 `loading=true`，返回当前读数。需要等待时可延迟再观察。执行器按画面变化抽样，应用仍在加载时不会把进度变化当作导航完成。
- 只有明确授权本地读屏时才可能出现 `untrusted_layout` 和 `untrusted_visual_hints`。可选 OpenCV 识别的图标仅指形状，勾号本身无法说明后果。具名窗口单步点击图标需要两次独立定位和输入前复查。没有原生控件时，`@caret-…` 或 `@hint-…` 只可用于主人前台单次空白框输入，需核对占位文字、闪动光标和输入后的全文。核验失败时禁止重复输入。
- 仅在最后一个动作足以完成用户要求时才指定 `finish=true`。明确核实的少数结果可直接返回简短回执，其他情况仍由主模型继续检查。运行记录的 `model_elapsed_ms` 统计主模型耗时，`elapsed_ms` 包含本轮模型与工具处理。工具明细中的 `usage.inference_ms` 是该工具调用模型的时间，不包含主模型在工具外规划的时间。

## 连续观察、缩放与模型路由

```json
{"goal":"观察报告按钮的变化，不操作","target":{"window":"报表"},"verify":{"check":"changes","expected":"报告"},"region":"top_left","max_steps":12}
```

```json
{"goal":"找出导出失败时的提示","target":{"window":"报表"},"verify":{"check":"watch","expected":"首次出现存储空间不足导致导出失败的提示"},"max_steps":15}
```

知道原文时用 `changes` 本地过滤。需要理解含义时用 `watch`，按 `max_steps` 限制采样次数。没有变化就不调用模型。首批有变化即发出，采样过半可再发一批，采样结束后处理余下的变化。每阶段至多三批，同一时间仅一个文本或 Choice 请求。推理期间继续采样，待处理队列保留最近 16 条，溢出时设置 `truncated` 并记录 `stream.evicted_events`。返回的版本号、相对时间和内容来自本地观察。`verified` 代表模型选中了实际观察到的事件，语义判断仍可能有误。旧事件不能直接用于操作。

[屏幕流](../src/shiritaibot/cua/stream.py) 在阶段内保留最近三次变化，每类最多四条，只向执行器开放当前观察。`changes` 在首次观察后最多再采样 `max_steps` 次，命中过滤条件可提前返回。网页合并 DOM、输入与滚动通知，定期复查布局。模型思考期间，网页使用 DOM 观察器，桌面通过 AT-SPI、WinEvent 或 AX 通知唤醒读取。通知只表示界面可能已变化，不携带正文，也不能直接授权输入。通知缺失时仍定时复查，桌面约 200 毫秒，OCR 像素对比约 400 毫秒，另加读取用时。可用 `stream.notifications` 和 `stream.timer_reads` 查看通知和定时读取次数。连续变化会取消旧决策并等待短暂稳定，超过重试预算就交回。快速闪现的内容可能漏掉。没有常驻录屏或持续视频上传。

对只导出部分控件的桌面程序，给 `changes` 或 `watch` 指定非全屏 `region`，在已授权 `dom` 或 `auto` 时，可以只识别缺少原生控件和标签的区域。桌面驱动仍会在内存中抓取目标窗口，OCR 只处理裁剪后的区域。像素未明显变化就复用上次读数。回执中 `source` 的 `+ocr` 表示混合读取，`usage.captures` 统计截图次数，`usage.ocr_reads` 统计识别次数。默认 `native` 和全局禁止截图开关都不会触发这条路径。

桌面通知也用于检测同一窗口中的编辑焦点变化。输入时收到焦点变化信号，立即停止后续字符，已经送出的字符可能保留。系统通知可能缺失或延迟。编辑内容变化按控件名记为 `updated`，不会把原生编辑框的值作为变化摘要发送。模型接收有上限的事件批次，正在推理的请求无法插入新数据。这里没有实时音视频模型连接。

- 默认 `native` 只读取 DOM、开放的 Shadow DOM 或系统无障碍树。`dom` 允许桌面本地截图做 OCR，图像不发给模型。经授权的 `auto` 可在控件不足时使用视觉，`vision` 直接请求视觉决策。`guided` 仅用于下面的连通性诊断。
- [决策层](../src/shiritaibot/cua/decision.py) 遵循会话路由。未配置可用的 `cua` 时，决策沿用本轮实际调用工具的主模型，包含会话覆盖或故障切换。纯文本主模型可用原生控件或本地识别结果，无法接收图像时停止视觉请求。配置 `cua` 后，优先使用该路由的可用模型处理有限选项。此时图像请求选择 `vision`、`cua` 中声明了图像能力的模型。文字模型和 System One Choice 接收带时间的变化、当前候选和历史动作。生成模型即使使用流式输出，也要完整校验一个动作后才执行。
- [候选](../src/shiritaibot/cua/options.py) 上限为 512 个控件。文字 Choice 超出 255 项时按组提名再选，始终复用当前候选 ID。概率表要求完整，默认选中概率至少 0.60 且领先至少 0.15。置信度单独记账。歧义、概率不足、超出长度预算或重复无效操作会停止。
- `region` 可选全屏、四个角或中央。候选密集或使用 OCR 时可提供一次不产生输入的 `zoom_*` 选择，缩小范围后重新读取。区域限制操作候选，全窗口仍可用于身份和结果复查。经授权的图像 Choice 可按时间接收前后两张不同的裁图，属于实验路径。图像生成式模型通过 [desktop_act](../src/shiritaibot/cua/actions.py) 提出一个动作，裁图上的 0 到 1 坐标映回原窗口，网页坐标须命中唯一有效控件。`allow.control` 默认只匹配原生控件。

## 调度与停止

[SubagentManager](../src/shiritaibot/subagent/__init__.py) 管理排队与运行名额。[长期目标](../src/shiritaibot/agent/goals.py) 收到任务 ID 后等待完整回执。普通调用直接等待结果。浏览器各用独立配置，同一 Bot 实例内只允许一个执行中的桌面阶段。

```mermaid
stateDiagram-v2
    [*] --> Queued
    Queued --> Running
    Running --> Approval
    Approval --> Running
    Queued --> Paused
    Running --> Paused
    Approval --> Paused
    Paused --> Queued
    Running --> Completed
    Running --> Failed
    Queued --> Timeout
    Running --> Timeout
    Approval --> Timeout
    Queued --> Cancelled
    Running --> Cancelled
    Approval --> Cancelled
    Paused --> Cancelled
```

| 阶段 | 持有的资源和退出条件 |
| --- | --- |
| 排队 | 占一个任务容量，不占运行名额或桌面，排队计入阶段预算。 |
| 执行、等待审批 | 占运行名额和当前表面。动作审批期间禁止输入，仅暂停阶段计时，审批自身和整轮仍有时限。拒绝、撤销授权或超时停止。 |
| `/goal pause` | 关闭输入，撤销在途决策与审批，关闭浏览器或原生读取器，释放运行名额和桌面，冻结阶段预算。只保留有上限的任务记录与进度。若输入可能已经发出，或临时浏览器已有操作无法安全还原，回报 `interrupted`，禁止自动重放。 |
| `/goal resume` | 重新排队，复查授权、原窗口身份和当前内容。旧批准失效。普通子代理沿用原来的独立执行语义，暂停目标不会把它取消。内置子代理借用自身名额调用 CUA 时，暂停会结束该次 GUI 调用。 |
| 完成、异常、超时、`/stop` 或 `/goal clear` | 关闭本次资源，取消未决请求，释放名额。取消后的回执不会唤醒已清除的目标。进程重启后未完成的操作标记为中断。 |

## 独立诊断

构建 WebUI 后可运行以下只检查本地链路的示例。它在隔离配置内操作真实外观组件，复核选中状态、存储和刷新，不改变用户原有偏好。改用 `native` 才会测试模型选择。

```json
{"goal":"在隔离环境中切换深色并刷新复核","target":{"url":"shiritai://appearance"},"verify":{"check":"selected","expected":"dark","persist":true},"strategy":"guided"}
```

核对 `verified`、`source`、`steps`、`untrusted_evidence`、`untrusted_changes`、`failure` 与 `stop_cause`。证据只作资料。`stream` 记录采样、内容版本、丢弃的决定、合并的变化及缩放。`usage` 记录阶段耗时、暂停时间、模型调用、Token、截图、原生读取及估计费用。未定价的请求计入 `unpriced`。主模型规划和复核另计，已取消的请求仍可能在服务端产生费用。

## 公开实现与取舍

- [DeskDive v0.4.0 的工具定义](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/mcp.rs#L237-L306)、[调用处理](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/mcp.rs#L420-L531)和[兼容性测试](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/mcp.rs#L817-L859)将观察和操作分开。它使用单键动作对象、归一化目标与版本信息，避免 `oneOf`。这里沿用单动作和新观察的约束，把版本留在本机，由暂停代次、单次引用和输入前复查约束。没有引入 DeskDive 守护进程、叠加层或其本地物理确认机制。
- [OpenAI Computer use 公开指南](https://developers.openai.com/api/docs/guides/tools-computer-use/)介绍观察、执行、反馈及自定义工具。本文只引用公开接口，未把任何参数归为 Skydive 私有实现。
- [TypeSafe Choice](https://docs.typesafe.ai/primitives/choice) 与[置信度文档](https://docs.typesafe.ai/confidence)说明选项与分布。这里使用选中概率和差值，未采用 Box 定位。
