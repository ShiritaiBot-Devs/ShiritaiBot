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

Start Docker and paste this one line into Bash, zsh or PowerShell 7. Docker pulls the latest stable image from [Docker Hub](https://hub.docker.com/r/fallaxaura/shiritaibot), creates the volume and container, starts the WebUI and prints a sign-in link.

```bash
docker create --name shiritaibot --pull=always --init --restart unless-stopped -p 127.0.0.1:8765:8765 -v shiritaibot-data:/data fallaxaura/shiritaibot:latest && docker start shiritaibot && docker exec shiritaibot login-link
```

The image includes the WebUI and default plugin runtime for Linux AMD64 and ARM64. Select Linux containers in Docker Desktop. The command runs `docker start` only if `docker create` succeeds. Use it once per container name.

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

For `docker create` or `docker run`, use the [Docker update and rollback guide](https://shiritaibot.dev/en/docs/docker-update). A new `latest` tag does not change a running container. Restarting also keeps the original image.

1. Run `docker pull fallaxaura/shiritaibot:latest` while the service is running. Compare `docker inspect -f '{{.Image}}' shiritaibot` with `docker image inspect -f '{{.Id}}' fallaxaura/shiritaibot:latest`. If the IDs match, no downtime is needed.
2. [Stop the old container and back up all of `/data`](https://shiritaibot.dev/en/docs/docker-update#backup). Keep the old container as `shiritaibot-old`. Protect the archive because it contains keys and chat history.
3. [Recreate the container](https://shiritaibot.dev/en/docs/docker-update#replace) with `--pull=never --volumes-from shiritaibot-old` to use the downloaded image and reuse existing mounts. Supply the original port, network, user and environment options. Verify the version, chats and connections before removing the old container.
4. Both containers share the data. Never start both at once. If the new application has started, [restore the backup into a fresh volume](https://shiritaibot.dev/en/docs/docker-update#rollback) before switching back to the previous image.

To switch from Compose, run `docker compose stop` in the deployment directory and back up `./.local/docker-data` or your custom data directory. Bind its absolute path as described above. Check write permissions and the NapCat connection first. To keep using Compose, follow [Build from source with Compose on Linux](#build-from-source-with-compose-on-linux).

### Existing script-managed containers

Only use [deploy-docker.sh](https://shiritaibot.dev/deploy-docker.sh) for instances managed by the Bash installer. It leaves manually created containers alone and will not replace containers with custom networks. From a current checkout, run `bash scripts/deploy-docker.sh`. To reuse a custom name and port, run the following from the repository root.

```bash
SHIRITAI_CONTAINER_NAME=mybot SHIRITAI_PORT=9876 bash scripts/deploy-docker.sh
```

- `SHIRITAI_CONTAINER_NAME` defaults to `shiritaibot`, with a volume named `<container-name>-data`. Use the same name when updating.
- `SHIRITAI_PORT` defaults to `8765` and binds to `127.0.0.1` only. Use `SHIRITAI_ALLOWED_HOSTS` for space-separated reverse proxy hostnames.
- `SHIRITAI_DATA_DIR` accepts an existing writable absolute path without commas. Non-root Linux users write to bind mounts with their own UID/GID. Otherwise allow UID/GID 1000:1000 to write. The script will not switch an existing instance to a different data location.

**For a script-managed container**, stop the service, back up all of `/data` and rerun the script with the same container name. It pulls the image and reuses the mount, port and allowed hosts unless you specify a new port or hosts. If the image and settings match, it reuses the container. On replacement, it keeps the previous container stopped as `<name>-previous-<ID>`. If Docker cannot start the replacement, the script attempts to restore the original container and its previous running state. If the app starts but fails its readiness check, the script stops it for inspection. Check data compatibility or restore your backup before reverting.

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

**Publish the release on GitHub. No manual Docker Hub push is needed.** The [Docker images workflow](../.github/workflows/docker.yml) runs on [`release.published`](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#release). Pushing a commit or a tag alone, saving a draft or editing an existing release does not trigger this workflow.

1. Tag a commit that contains the current workflow. The tag must match `__version__` in `src/shiritaibot/__init__.py` after removing an optional leading `v`. The Docker tag keeps the original spelling.
2. Publish the release and check [Actions → Docker images](https://github.com/ShiritaiBot-Devs/ShiritaiBot/actions/workflows/docker.yml). The workflow builds and verifies native Linux AMD64 and ARM64 images, then publishes the version tag on [Docker Hub](https://hub.docker.com/r/fallaxaura/shiritaibot/tags). Only the release returned by GitHub's `releases/latest` can update `latest` after both architectures pass anonymous pulls. Prereleases and backfills of older releases retain their version tags.
3. To retry or backfill with the current workflow, choose **Run workflow** on `main`, enter the exact published tag and select `docker.io`. Choose `configured` for enabled registries or `verify` to build and verify only. With `GHCR_MODE=off`, automatic publishing targets Docker Hub only.

If another Actions workflow creates a release with its default `GITHUB_TOKEN`, [GitHub suppresses the downstream release trigger](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow). In that case, invoke `workflow_dispatch` on the Docker workflow explicitly.

- Docker Hub uses the `DOCKERHUB_TOKEN` Actions secret and the `DOCKERHUB_USERNAME` variable. Grant read and write access only. Set `DOCKERHUB_NAMESPACE` for a different namespace.
- Automatic GHCR mirroring is off. A manual `ghcr.io` run still checks that the package is publicly readable.
