# 一键部署

[English](README.en.md) · **简体中文**

首次部署可直接复制[首页对应系统的命令](../README.md#一键部署正式版)。入口脚本随仓库维护，实际安装的 Bot 版本取自 GitHub Releases 的 Latest 正式标签。原生安装器会显示所选标签，准备运行环境、安装依赖、构建 WebUI，然后在当前终端启动服务。

已有源码时可以直接执行：

```sh
bash scripts/install.sh
```

Windows 可以双击仓库根目录的 `install.cmd`，或在 PowerShell 中运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/install.ps1
```

`install.sh` 的提示语跟随终端语言：`LC_ALL` / `LANG` 为英文时显示英文，其余情况显示中文。`install.ps1` 的提示语为英文。

## 选项

| 用途 | macOS / Linux | Windows |
|---|---|---|
| 安装目录 | `--dir PATH` | `-InstallDir PATH` |
| 端口（默认 8765） | `--port 8765` | `-Port 8765` |
| Python 包镜像 | `--index URL` | `-PypiIndex URL` |
| 安装完成后暂不启动 | `--no-start` | `-NoStart` |

`--index` / `-PypiIndex` 只影响本次安装，导出为 `uv` 的 `UV_DEFAULT_INDEX`。不传时
沿用环境里已有的值；网络访问 PyPI 慢时可以用它指定镜像，例如
`--index https://pypi.tuna.tsinghua.edu.cn/simple`。

默认目录是 macOS 的 `~/Library/Application Support/ShiritaiBot`、Linux 的
`${XDG_DATA_HOME:-~/.local/share}/shiritaibot`、Windows 的
`%LOCALAPPDATA%\ShiritaiBot`。目录中 `app/` 保存源码、`data/` 保存聊天和配置、
`runtime/` 保存运行环境与缓存。再次执行会复用已有源码和数据。

其中 `app/.venv/` 用于启动和开发，Bot 与插件实际使用的总锁文件和 Python 环境位于 `data/runtime/projects/<generation>/`，由 `data/runtime/current.json` 选择。安装脚本会提前准备该环境，包括选择暂不启动时；以后也可在 `app/` 中执行 `uv run shiritaibot sync --home ../data` 单独同步。详见 [插件依赖管理](../docs/PLUGINS.md#插件依赖管理)。

安装输出会给出管理页面、重启命令和获取令牌的命令。Bash 使用安装目录里的
`start.sh` 启动、`start.sh token` 获取令牌；Windows 使用输出的 PowerShell
命令启动，附加 `-Token` 获取令牌。尚未启动过时也能直接运行令牌命令，它会当场
生成并保存令牌。在管理页面添加模型并连接 QQ；按 Ctrl+C 停止前台服务。

macOS / Linux 还会在 `~/.local/bin` 添加 `shiritaibot` 快捷入口。
该目录已在 PATH 中时，可从任意目录运行 `shiritaibot token`，获取的始终是
安装实例的令牌；`shiritaibot` 可重新启动同一实例。已有的其他同名命令不会被覆盖。
可用 `SHIRITAI_COMMAND_DIR` 指定快捷入口目录。Windows 继续使用 `start.ps1 -Token`。

首次安装从正式版标签下载源码，通过 uv 遵循该版本的 `.python-version` 准备 Python，
复用兼容的 Node.js 或下载校验过 SHA256 的官方 Node.js 24。新增环境放在安装目录，
无须修改系统包、Shell 配置或全局 PowerShell 执行策略。
检测会实际运行 Node.js 与配套 npm，并逐个尝试 PATH 中的候选项。Windows 使用
原生 `node.exe` 直接运行 `npm-cli.js`，兼容系统自带的 PowerShell 5.1。
已有可用环境会直接复用；损坏的安装器私有 Node 会保留到 `runtime/.node-backup-*`
后再替换。

实现参考了 [uv 安装文档](https://docs.astral.sh/uv/getting-started/installation/)、
[uv Python 管理](https://docs.astral.sh/uv/concepts/python-versions/) 和
[Node.js 官方分发](https://nodejs.org/download/release/latest-v24.x/)。没有复制第三方安装器源码。

## 验证

```sh
bash -n scripts/install.sh
```

## Docker 部署

### 一键部署

启动 Docker，在 Bash、zsh 或 PowerShell 7 中粘贴下面一行。Docker 会从 [Docker Hub](https://hub.docker.com/r/fallaxaura/shiritaibot) 拉取最新正式版，创建数据卷和容器，自动启动后台并打印登录链接。

```bash
docker create --name shiritaibot --pull=always --init --restart unless-stopped -p 127.0.0.1:8765:8765 -v shiritaibot-data:/data fallaxaura/shiritaibot:latest && docker start shiritaibot && docker exec shiritaibot login-link
```

镜像包含管理后台和默认插件运行环境，支持 Linux AMD64 和 ARM64。Docker Desktop 请选择 Linux 容器。只有 `docker create` 成功后才会执行 `docker start`，同名容器只需创建一次。

等后台就绪后，打开终端打印的链接。链接包含管理员令牌，请勿转发或截图分享。默认仅宿主机可访问 <http://127.0.0.1:8765>。关闭终端不影响容器运行。

| 操作 | 命令或设置 |
| --- | --- |
| 再次获取链接 | `docker exec shiritaibot login-link` |
| 查看日志 | `docker logs --tail 100 -f shiritaibot` |
| 停止、启动已有容器 | `docker stop shiritaibot`、`docker start shiritaibot` |
| 改用宿主机端口 9876 | 改为 `-p 127.0.0.1:9876:8765`，末尾改为 `login-link --port 9876` |
| 从电脑访问服务器 | 本地运行 `ssh -N -L 8765:127.0.0.1:8765 user@server` 并保持连接，替换 SSH 账号、主机和两处端口 |

[官网可生成自定义命令](https://shiritaibot.dev/docs/quickstart#docker)。默认卷 `shiritaibot-data` 挂载到 `/data`，保存配置、聊天、密钥和插件。若使用已有目录，将 `-v shiritaibot-data:/data` 替换为 `--mount 'type=bind,source=/srv/shiritaibot,target=/data'`，先创建目录并确认 UID/GID 1000:1000 可写。使用域名时配置 HTTPS 反向代理，在镜像名前加 `-e SHIRITAI_ALLOWED_HOSTS=bot.example.com`。

如果 NapCat 也在 Docker 中，让两个容器加入同一个自定义网络，在 OneBot 中填写服务名，例如 `ws://napcat:3001`。如果 NapCat 只监听 Linux 宿主机的回环地址，将默认的 `-p 127.0.0.1:8765:8765` 整段替换为 `--network host -e SHIRITAI_BIND=127.0.0.1`。

### 更新和迁移

使用 `docker create` 或 `docker run` 部署时，请按 [Docker 更新与回退手册](https://shiritaibot.dev/docs/docker-update)操作。Docker Hub 更新 `latest` 后，已有容器仍使用原镜像，重启容器也不会升级。

1. 在原服务运行时执行 `docker pull fallaxaura/shiritaibot:latest`。比较 `docker inspect -f '{{.Image}}' shiritaibot` 和 `docker image inspect -f '{{.Id}}' fallaxaura/shiritaibot:latest` 的输出。两行相同就无需停服。
2. [停服并备份整个 `/data`](https://shiritaibot.dev/docs/docker-update#backup)，保留原容器为 `shiritaibot-old`。备份包含密钥和聊天记录，请妥善保管。
3. [重建容器](https://shiritaibot.dev/docs/docker-update#replace)时用 `--pull=never --volumes-from shiritaibot-old` 复用已下载的镜像和原挂载，另行保留原端口、网络、用户和环境变量。确认版本、会话和消息平台连接正常后再移除旧容器。
4. 两个容器共用数据，不能同时启动。如果新版已经启动过，请先[把备份恢复到新卷](https://shiritaibot.dev/docs/docker-update#rollback)，再切回旧镜像。

从旧版 Compose 迁移时，先在部署目录执行 `docker compose stop` 并备份 `./.local/docker-data` 或原来的自定义数据目录。按上面的目录挂载方式使用它的绝对路径，核对写入权限和 NapCat 连接方式。继续使用 Compose 时请按 [Linux Compose 源码构建](#linux-compose-源码构建)更新。

### 已用脚本管理的容器

既有脚本用户可继续使用 [deploy-docker.sh](https://shiritaibot.dev/deploy-docker.sh)。脚本不会接管手动创建的容器，也不会重建带自定义网络的容器。在最新版仓库根目录运行 `bash scripts/deploy-docker.sh`。如果原来设置了自定义名称和端口，可以按下面的方式指定。

```bash
SHIRITAI_CONTAINER_NAME=mybot SHIRITAI_PORT=9876 bash scripts/deploy-docker.sh
```

- `SHIRITAI_CONTAINER_NAME` 默认为 `shiritaibot`，数据卷默认为 `<容器名>-data`。更新时请指定同一容器名。
- `SHIRITAI_PORT` 默认为 `8765`，只发布到 `127.0.0.1`。`SHIRITAI_ALLOWED_HOSTS` 可填写空格分隔的反向代理主机名。
- `SHIRITAI_DATA_DIR` 可指定已有、可写的绝对目录，路径不能含逗号。Linux 普通用户使用当前 UID/GID 写入挂载目录，其他情况请确保 UID/GID 1000:1000 可写。已有实例不会切换到另一份数据。

**脚本管理的容器**请先停服并备份整个 `/data`，再用同一容器名重跑一键部署脚本。脚本拉取镜像，沿用未重新指定的端口、反向代理主机名和原挂载。镜像和参数未变时直接复用容器。需要替换时，旧容器以 `<容器名>-previous-<ID>` 保留并停止。新容器无法启动时，脚本尝试恢复原容器和原运行状态。若应用已启动但后台未就绪，会停止新容器供排查，回退前先检查数据兼容性或恢复备份。

### Linux Compose 源码构建

仅在需要源码构建时加 `--from-source`。在 Linux 主机上启动 Docker Engine，确认当前用户能运行 `docker info`。使用支持 `up --wait-timeout` 的 Compose 插件，并准备 Git、curl 和 flock。运行以下命令部署最新正式版：

```bash
curl -fsSL https://shiritaibot.dev/deploy-docker.sh | bash -s -- --from-source
```

发行版源码默认保存在 `${XDG_DATA_HOME:-$HOME/.local/share}/shiritaibot-docker`。可在运行前导出 `SHIRITAI_DOCKER_DIR` 指定目录。更新时使用同一组环境变量，再次执行上面的命令。脚本会检查本地修改、切换到最新正式标签，再重新构建容器。

如需构建手头的源码版本，在仓库根目录运行：

```bash
bash scripts/deploy-docker.sh --from-source
```

脚本会按锁文件构建 WebUI 和 Python 依赖，并等待健康检查通过。WebUI 默认监听宿主机的 `127.0.0.1:8765`，同一主机上的 NapCat 可以继续使用回环地址。数据默认保存在 `./.local/docker-data`。

```bash
SHIRITAI_PORT=8766 SHIRITAI_DATA_DIR=/srv/shiritaibot \
  SHIRITAI_ALLOWED_HOSTS="bot.example.com" bash scripts/deploy-docker.sh --from-source
```

在部署目录中运行 `docker compose exec bot shiritaibot token --home /data` 读取管理令牌，运行 `docker compose logs -f bot` 查看日志。`docker compose stop` 可停止服务并保留数据。自定义数据目录建议使用源码目录外的绝对路径。

迁移已有安装时，先停止使用该数据目录的进程，再令 `SHIRITAI_DATA_DIR` 指向该目录。镜像打包仓库内置插件，独立插件从挂载数据目录的 `plugins/` 加载。

### 镜像发布（维护者）

**在 GitHub 发布 Release 即可，无需手动推送 Docker Hub。** [Docker images 工作流](../.github/workflows/docker.yml)监听 [`release.published`](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#release)。只推代码或 Git 标签、保存草稿、编辑已发布版本都不会触发这条工作流。

1. 给包含当前工作流的提交打标签。去掉可选的前缀 `v` 后，标签必须与 `src/shiritaibot/__init__.py` 中的 `__version__` 一致。Docker 镜像标签保留原写法。
2. 发布 Release 后查看 [Actions → Docker images](https://github.com/ShiritaiBot-Devs/ShiritaiBot/actions/workflows/docker.yml)。工作流分别构建并验证 Linux AMD64 和 ARM64 镜像，再向 [Docker Hub](https://hub.docker.com/r/fallaxaura/shiritaibot/tags) 发布版本标签。只有 GitHub `releases/latest` 返回的正式版，在两个架构都通过匿名拉取后，才会更新 `latest`。预发布版和补发的旧版只更新各自的版本标签。
3. 如需用当前工作流补发，在 `main` 上选择 **Run workflow**，填写已发布的完整标签，目标选择 `docker.io`。`configured` 使用已启用的仓库，`verify` 只构建和校验。当前 `GHCR_MODE=off`，自动发布只走 Docker Hub。

如果以后改由另一个 Actions 工作流使用默认 `GITHUB_TOKEN` 创建 Release，[GitHub 会阻止这次事件继续触发发布工作流](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)。届时请显式调用 Docker 工作流的 `workflow_dispatch`。

- Docker Hub 使用 Actions Secret `DOCKERHUB_TOKEN` 和变量 `DOCKERHUB_USERNAME`。只授予读写权限。发布到不同命名空间时另设 `DOCKERHUB_NAMESPACE`。
- GHCR 自动同步已关闭。手动选择 `ghcr.io` 仍会检查包的公开读取权限。
