# ShiritaiBot workspace instructions

- All agents should make the requested changes and leave them uncommitted in default.
- Follow any task-specific instructions from the user about committing or pushing.

## WebUI 设计原语与组件复用

- 以 `web/src/features/settings/AppearanceSettings.tsx` 的外观设置为视觉基准。工作台与设置保留独立侧栏和原有分组，回到工作台要恢复原入口。运行监控保留概览、待审批、日志、子代理四页。旧动态链接兼容到概览。
- 页面直接使用工作区底色，按标题、说明、分组、行组织。用留白和 1px 通栏细线分隔，普通表单、指标和记录不套卡片。多行编辑、对话、日历、图库、日志和图表保留适合内容的结构。模型路由是按优先级排序的列表，保留添加、上移、删除和会话继承。用量图使用保留采样点、无过冲的平滑曲线，同一模型跨图同色。
- 从 `web/src/ui/primitives.tsx` 复用 `PageHeader`、`SectionHeader`、`Toolbar`、`MetricStrip`、`StatusDot`。工作区壳负责页首，页面无需重复。组内操作传 `actions`。状态必须带文字。记录行、展开详情、胶囊、文字次动作分别用 `.ui-record`、`.ui-details`、`.ui-control`、`.ui-quiet`。
- 设置分组和按配置生成的表单复用 `features/settings/SettingsFields.tsx` 的 `SettingSection`、`SettingsFields`、`InstanceFields`。实例列表与详情用 `ui/SettingsCollection.tsx`。自定义字段用 `ui/workspace.tsx` 的 `SettingRow`，左侧 `label` 和简短 `description`，长说明用 `help`，错误用 `error`，长文本、列表、多选和 JSON 用 `wide`。沿用 `Switch`、`IconButton`、`HelpPopover`、`ActionDialog`、`SecretControl`、`EmptyState` 和 `LoadingBar`，保留即时偏好与配置草稿各自的保存行为。
- 少量平级页签用 `ui/SegmentedControl.tsx`。单选下拉用 `ui/ChoiceMenu.tsx` 的 `ChoiceMenu`，同时复用触发器与展开层，不直接渲染原生 select。选项传 `value`、`label` 和可选的 `group`、`disabled`、`title`。模型与会话用 `components/ModelOptions.tsx` 的 `modelOptions` 和 `components/SessionPicker.tsx` 的 `sessionOptions`，保留内部 ID、分组和重名区分。给控件提供可访问名称，表单提交时显式传递选中的值。
- 颜色用 `ui/ColorField.tsx` 的 `ColorField`，支持 HEX、RGB、色板和色相，浮层内先预览再应用，保留 `valid` 校验，不调用系统颜色弹窗。菜单和浮层校验视口避让、键盘操作、Esc 取消和焦点归还。
- 共用尺寸与交互写在 `web/src/ui/primitives.css`，主题沿用 `styles/shared.css`、`styles/tokens.css` 和 `lib/appearance.ts` 的语义变量。页面样式只补业务布局，避免跨页覆盖。设置版心 780px、功能页 1120px，页标题 22px、组标题 15px、行标签 14px、说明 13px。组间 28px，设置行上下各 16px，记录行各 12px，常规单行控件高 36px、圆角 18px。
- 响应式按内容区宽度处理。540px 以下优先将长控件换到下一行，320px 附近优先单列，分段、表格与日志可局部滚动。视觉改动核对深浅色、中英文、键盘焦点、移动端和长内容，新增文案同步更新两套语言文件。

## WebUI 格式检查

- 修改 `web/src/` 下的 `.ts`、`.tsx` 或 `.css` 文件后，在 `web/` 目录运行 `npm run format`，再运行与 CI 一致的 `npm run format:check`。
- 交付、提交或推送前，确保最终改动已通过格式检查。若检查失败，修复后重新检查。

## 测试文件仅用于本地验证

- 可以在本地编写和运行自动化测试。提交、推送和 PR 均不得包含测试文件的新增、修改或删除。此规则涵盖 pytest、unittest 和端到端测试，包括 `tests/`、`web/tests/` 以及放在源码旁的测试文件。
- 测试产物也留在本地，包括 `.pytest_cache/`、覆盖率报告和浏览器测试生成的截图、录像及跟踪文件。验证结果可以写入 PR 描述。
- 提交前用 `git diff --cached --name-status` 核对暂存内容。推送前用 `git log --name-status <目标分支>..HEAD` 逐个检查待发布的提交。发现测试文件或产物时，先将其排除，保留本地副本。
