# One-click install

**English** · [简体中文](README.md)

For a fresh deployment, copy your platform’s command from the [quick start](../README.en.md#one-click-stable-release-install). The entry script is maintained in the repository. It installs the Bot version tagged as the Latest stable GitHub Release. The native installer prints the selected tag, prepares the runtime, installs dependencies, builds the WebUI, and starts the service in the current terminal.

If you already have the source, run:

```sh
bash scripts/install.sh
```

On Windows, double-click `install.cmd` in the repository root or run this in PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/install.ps1
```

`install.sh` messages follow the terminal's language: English when `LC_ALL` / `LANG` is English (for example `en_US.UTF-8`), Chinese otherwise. `install.ps1` messages are in English.

## Options

| Purpose | macOS / Linux | Windows |
|---|---|---|
| Install folder | `--dir PATH` | `-InstallDir PATH` |
| Port (default 8765) | `--port 8765` | `-Port 8765` |
| Python package mirror | `--index URL` | `-PypiIndex URL` |
| Don't start after installing | `--no-start` | `-NoStart` |

`--index` / `-PypiIndex` only affects this install and is exported as `uv`'s `UV_DEFAULT_INDEX`. Without it, any value already in the environment is used. If PyPI is slow from your network, use it to pick a mirror, for example `--index https://pypi.tuna.tsinghua.edu.cn/simple`.

The default folder is `~/Library/Application Support/ShiritaiBot` on macOS, `${XDG_DATA_HOME:-~/.local/share}/shiritaibot` on Linux, and `%LOCALAPPDATA%\ShiritaiBot` on Windows. Inside it, `app/` holds the source, `data/` holds chats and configuration, and `runtime/` holds the runtime environment and caches. Running the script again reuses the existing source and data.

`app/.venv/` is for starting and development. The combined lock file and Python environment the bot and plugins actually use are in `data/runtime/projects/<generation>/`, chosen by `data/runtime/current.json`. The install script prepares this environment ahead of time, even with "don't start". You can also sync it on its own later by running `uv run shiritaibot sync --home ../data` in `app/`. See [Plugin dependency management](../docs/PLUGINS.en.md#managing-plugin-dependencies).

The install output shows the admin page address, the restart command, and the command to get the token. On Bash, start with `start.sh` in the install folder and get the token with `start.sh token`. On Windows, start with the PowerShell command shown in the output, and add `-Token` to get the token. The token command works even before the first start: it generates and saves a token on the spot. Add models and connect QQ on the admin page; press Ctrl+C to stop the foreground service.

On macOS / Linux, a `shiritaibot` shortcut is also added to `~/.local/bin`. If that folder is on your PATH, `shiritaibot token` from any folder always gets the installed instance's token, and `shiritaibot` starts the same instance again. An existing command with the same name is never overwritten. Use `SHIRITAI_COMMAND_DIR` to choose the shortcut folder. On Windows, keep using `start.ps1 -Token`.

A fresh install downloads the tagged release source, prepares Python through uv following that release's `.python-version`, and reuses a compatible Node.js or downloads the official Node.js 24 with its SHA256 checked. New environments go in the install folder; system packages, shell configuration, and the global PowerShell execution policy are left alone. Detection actually runs Node.js and its npm, trying each candidate on PATH in turn. On Windows, the native `node.exe` runs `npm-cli.js` directly, which works with the built-in PowerShell 5.1. A working existing environment is reused; a broken installer-private Node is kept in `runtime/.node-backup-*` before being replaced.

The implementation follows the [uv installation docs](https://docs.astral.sh/uv/getting-started/installation/), [uv Python management](https://docs.astral.sh/uv/concepts/python-versions/), and [official Node.js releases](https://nodejs.org/download/release/latest-v24.x/). No third-party installer source was copied.

## Check

```sh
bash -n scripts/install.sh
```

## Docker deployment

### One-command deployment

Start Docker and run this in a macOS or Linux terminal. The script pulls `fallaxaura/shiritaibot:latest` from [Docker Hub](https://hub.docker.com/r/fallaxaura/shiritaibot), creates the container, publishes a local port and prints the sign-in link when the WebUI is ready. The Linux AMD64 and ARM64 images include the WebUI and default plugin runtime. You need Bash and curl. No Git, Compose or local build is required.

```bash
curl -fsSL https://shiritaibot.dev/deploy-docker.sh | bash
```

Running `bash scripts/deploy-docker.sh` in the repository also pulls the image. To use host port 9876 and a separate volume, set the variables on the Bash side of the pipe.

```bash
curl -fsSL https://shiritaibot.dev/deploy-docker.sh | SHIRITAI_CONTAINER_NAME=mybot SHIRITAI_PORT=9876 bash
```

- `SHIRITAI_CONTAINER_NAME` defaults to `shiritaibot`, with a volume named `<container-name>-data`. Use the same name when updating.
- `SHIRITAI_PORT` defaults to `8765` and binds to `127.0.0.1` only. Use `SHIRITAI_ALLOWED_HOSTS` for space-separated reverse proxy hostnames.
- `SHIRITAI_DATA_DIR` accepts an existing writable absolute path without commas. Non-root Linux users write to bind mounts with their own UID/GID. Otherwise allow UID/GID 1000:1000 to write. The script will not switch an existing instance to a different data location.

### Run Docker directly

Use this command instead for PowerShell 7 or if you prefer managing containers directly. It also works in Bash and zsh. On macOS and Windows, select Linux containers in Docker Desktop.

```bash
docker run -d --name shiritaibot --init --restart unless-stopped -p 127.0.0.1:8765:8765 -v shiritaibot-data:/data fallaxaura/shiritaibot:latest && docker exec shiritaibot login-link
```

Once the WebUI is ready, open the link printed in your terminal. Keep the link private because it includes your admin token. By default, only the Docker host can reach <http://127.0.0.1:8765>. You can close the terminal.

| Task | Command or setting |
| --- | --- |
| Get the sign-in link again | `docker exec shiritaibot login-link` |
| Follow the logs | `docker logs --tail 100 -f shiritaibot` |
| Stop or start the existing container | `docker stop shiritaibot` or `docker start shiritaibot` |
| Use host port 9876 | Change the mapping to `-p 127.0.0.1:9876:8765` and end with `login-link --port 9876` |
| Access a remote server | Keep `ssh -N -L 8765:127.0.0.1:8765 user@server` running locally. Substitute your SSH username, host and both port numbers. |

[Customize the command on the website](https://shiritaibot.dev/en/docs/quickstart#docker). The `shiritaibot-data` volume at `/data` stores settings, chats, keys and plugins. To use a host directory, replace `-v shiritaibot-data:/data` with `--mount 'type=bind,source=/srv/shiritaibot,target=/data'`. Create the directory first and make sure UID/GID 1000:1000 can write to it. To use a domain, configure an HTTPS reverse proxy and add `-e SHIRITAI_ALLOWED_HOSTS=bot.example.com` before the image name.

If NapCat runs in Docker, put both containers on the same user-defined network and use the service name in OneBot, for example `ws://napcat:3001`. If NapCat listens only on the Linux host's loopback interface, replace the entire `-p 127.0.0.1:8765:8765` option with `--network host -e SHIRITAI_BIND=127.0.0.1`.

### Upgrades and migration

**For a script-managed container**, stop the service, back up all of `/data` and rerun the script with the same container name. It pulls the image and reuses the mount, port and allowed hosts unless you specify a new port or hosts. If the image and settings match, it reuses the container. On replacement, it keeps the previous container stopped as `<name>-previous-<ID>`. If Docker cannot start the replacement, the script attempts to restore the original container and its previous running state. If the app starts but fails its readiness check, the script stops it for inspection. Check data compatibility or restore your backup before reverting.

The script leaves containers created by hand alone and will not rebuild containers with custom networks. **For a manual install or a custom network**, use these steps.

1. Run `docker pull fallaxaura/shiritaibot:latest` and record the original image version and options.
2. Run `docker stop shiritaibot` and back up all of `/data`. Keep the old container with `docker rename shiritaibot shiritaibot-old`. If you chose a custom name, substitute it throughout.
3. Run the installation command with the same volume, port and network. Check sign-in, chat history and channel connections. To roll back, stop the new container, restore a matching backup if needed, and start the old container. Never let two instances write to the same data.

To switch from Compose, run `docker compose stop` in the deployment directory and back up `./.local/docker-data` or your custom data directory. Bind its absolute path as described above. Check write permissions and the NapCat connection first. To retain the original installation, follow the next section.

### Build from source with Compose on Linux

Use `--from-source` only to build from source. Start Docker Engine on Linux and check that your user can run `docker info`. You'll need Compose with `up --wait-timeout` support, Git, curl, and flock. To deploy the latest stable release, run:

```bash
curl -fsSL https://shiritaibot.dev/deploy-docker.sh | bash -s -- --from-source
```

The checkout defaults to `${XDG_DATA_HOME:-$HOME/.local/share}/shiritaibot-docker`. Set `SHIRITAI_DOCKER_DIR` before running to choose another location. To update, rerun the same command with the same environment variables. The script checks for local changes and switches to the latest stable tag before rebuilding the container.

To build a particular source checkout, run this from its root:

```bash
bash scripts/deploy-docker.sh --from-source
```

The script builds the WebUI and Python dependencies from the lock files and waits for the health check to pass. The WebUI listens on the host's `127.0.0.1:8765` by default, so NapCat on the same host can keep using the loopback address. Data is stored in `./.local/docker-data` by default.

```bash
SHIRITAI_PORT=8766 SHIRITAI_DATA_DIR=/srv/shiritaibot \
  SHIRITAI_ALLOWED_HOSTS="bot.example.com" bash scripts/deploy-docker.sh --from-source
```

In the deployment directory, read the admin token with `docker compose exec bot shiritaibot token --home /data` and view logs with `docker compose logs -f bot`. Run `docker compose stop` to stop the service and keep its data. For a custom data directory, use an absolute path outside the checkout.

To migrate an existing install, first stop any process using that data folder, then point `SHIRITAI_DATA_DIR` at it. The image includes the repository's built-in plugins; standalone plugins load from `plugins/` in the mounted data folder.

### Publishing images (maintainers)

[Docker images](../.github/workflows/docker.yml) builds and tests both architectures from a published release tag. This project currently publishes automatically to Docker Hub only (`GHCR_MODE=off`). Each enabled registry receives the same pair of images and independently verifies anonymous pulls for both platforms. Only the current stable GitHub release can update `latest`. For manual runs, choose `configured` for all enabled registries, `docker.io` or `ghcr.io` for a single destination, or `verify` to build and check without publishing.

- Docker Hub uses the `DOCKERHUB_TOKEN` Actions secret and the `DOCKERHUB_USERNAME` variable. Grant read and write access only. Set `DOCKERHUB_NAMESPACE` for a different namespace.
- Automatic GHCR mirroring is off. A manual `ghcr.io` run still checks that the package is publicly readable.
