# ShiritaiBot Desktop

源码部署使用仓库根目录的 WebUI 部署流程。Windows 和 macOS 桌面版使用同一个 WebUI，
由 Electron 启动本地 Python 服务。安装包自带 Python 和 uv，首次启动需要联网安装依赖。
插件仍可通过 ZIP 或公开 GitHub 仓库安装。数据、配置和插件保存在桌面应用的用户数据目录下的
`data/`。Windows 安装向导可分别选择程序目录和数据目录。桌面版也可在通用设置中
选择数据目录，重启后生效，原目录里的数据会保留。首次启动时重新准备 Python 运行环境。

桌面版启动时进入对话模式。通用设置可启用会话任务结束通知，并设置关闭窗口时询问、
退出或最小化到托盘。Windows 用户可从同一页面打开系统通知设置。

在「设置 → 通用 → 桌面应用」开启「显示桌宠」后，桌宠会随工作状态切换动作，
每个动作播完都会停一会儿。拖动可调整位置。双击 Alt（macOS 上双击 Option）
可直接在气泡中提问。按 Enter 在默认工作区新建会话并后台处理，按 Esc 收起气泡。
托盘菜单可临时隐藏桌宠，隐藏期间快捷键仍然有效。关闭设置开关会同时释放快捷键。

「设置 → 快捷键」中可以录入新组合、按 Backspace 清除或按组恢复默认。
旧版保存的桌宠唤起键会保留。以下是开启桌宠后的全局默认键。

| 操作 | Windows | macOS |
| --- | --- | --- |
| 唤起桌宠对话框 | 双击 Alt | 双击 ⌥ |
| 区域截图 | Ctrl+Shift+A | ⌘⇧A |
| 全屏截图 | Ctrl+Shift+F | ⌘⇧F |

截图使用鼠标所在的屏幕。区域截图可按 Esc 取消。截图会先附在气泡里，可以补充文字或移除图片，
提交时才上传。重新截图会替换上一张。收起气泡或切到其他窗口会丢弃未提交的截图并保留文字。
macOS 首次使用截图时可能需要在系统设置中允许屏幕录制。

最终回复开始输出时，气泡同步显示前两行，过长的内容以省略号截断。
后台会话结束后，红点提示有未读回复。此时单击桌宠会打开最近结束的未读会话。
快捷键和右键菜单中的「新对话」始终打开提问气泡。

小人头顶的气泡显示当前活动。人工审批优先显示，处理后自动恢复任务动画。
右键选择「查看待审批」可打开工作台审批页，审批仍由你在工作台完成。
空闲时可右键选择「逗一逗」。

准备 Python 依赖时会探测官方 PyPI、清华、中科大和阿里云镜像。首次启动优先尝试
响应最快的源，后续会优先复用已准备好的环境。遇到解析或同步失败会切换到下一个源。
设置了 `UV_DEFAULT_INDEX` 等 uv 源配置时使用指定的源。

## 从 CLI 迁移配置

在 CLI 的部署目录运行 `shiritaibot export-config`（源码运行使用
`uv run shiritaibot export-config`）。如果启动时指定了 `--home`，导出时也传入同一目录。
在桌面端打开「设置 → 通用」，滚动到底部，选择「导入配置」并打开导出的
`shiritaibot-config.toml`。浏览器 WebUI 和桌面端都可以在此导入或导出已保存的配置。

导出的文件包含配置引用的本地 Vault 凭据。配置文件中可能包含 API 密钥，请勿分享给他人。
`env:` 引用需要在目标环境设置对应变量，ChatGPT 订阅需要在目标实例重新登录。

要导入到 CLI 实例，先停止目标实例，再运行 `shiritaibot import-config shiritaibot-config.toml`。
覆盖已有配置时加上 `--replace`。

## 本地开发

安装 Node.js 24 和 uv 后，在仓库根目录运行：

```sh
npm --prefix web ci
npm --prefix desktop ci
npm run dev
```

命令会打开 Electron 窗口，终端会打印 Vite 的本地地址和后端日志。React 和 CSS
保存后热更新，Python 源码变更后自动重启本地服务。修改 Electron 主进程或
preload 脚本后，重新运行命令。默认开发数据和桌面偏好保存在 `.local/desktop-dev/`。
按 Ctrl+C 结束开发会话。

## 构建试包

在 Windows 或 macOS 上安装 Git、Node.js 24 和 uv，然后在仓库根目录运行：

```sh
npm --prefix web ci
npm --prefix desktop ci
npm --prefix desktop run dist
```

构建产物在 `desktop/dist/`。Windows 生成 NSIS `.exe`，macOS 生成 `.dmg`。
每个平台用目标架构的机器构建，因为安装包中的 Python 和 uv 与系统架构绑定。
`npm --prefix desktop run pack` 可生成解包目录，用于本地调试。
更新版本时，保持 Core 版本与 `desktop/package.json`、`desktop/package-lock.json` 一致。

## 发布

发布 GitHub Release 时，**Desktop packages** 会从该 Release 的 tag 构建 Windows x64 的 NSIS
安装包，以及 macOS Apple Silicon 和 Intel 的 DMG。三种安装包全部构建成功后会自动上传到同一个
Release。tag 须与 Core 和桌面包版本一致，可带 `v` 前缀，例如 `0.3.2` 或 `v0.3.2`。

也可以在 GitHub Actions 中手动运行 **Desktop packages**，下载构建产物进行验收。
稳定版桌面应用在启动时及之后每六小时读取官网的 `/download/latest.json`。点击带蓝点的更新按钮后，
应用按版本和架构下载对应安装包，核对大小及 SHA-256，停止本地服务并更新、重启。
Windows 使用 NSIS 的静默升级模式；macOS 从 DMG 将新版复制到已安装应用所在的卷，并原子替换应用。
在 macOS 上请先将应用从 DMG 拖到可写的应用程序目录后再使用自动更新。
自动构建沿用现有签名配置。Windows 安装包未做可信签名，macOS 使用临时签名且未公证。
