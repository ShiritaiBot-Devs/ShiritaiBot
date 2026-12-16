#!/usr/bin/env bash
set -euo pipefail

if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    cat <<'HELP'
Usage: bash scripts/deploy-docker.sh [--from-source]
       curl -fsSL https://shiritaibot.dev/deploy-docker.sh | bash

Default: pull fallaxaura/shiritaibot:latest from Docker Hub and start the WebUI.
Requires Bash and a running Docker Engine with Linux containers. Rerun to
update an installation created by this script. Back up /data before updates.

  SHIRITAI_CONTAINER_NAME  Container name (default: shiritaibot)
  SHIRITAI_PORT            Local WebUI port (default: 8765)
  SHIRITAI_DATA_DIR        Existing writable absolute directory instead of <name>-data
  SHIRITAI_ALLOWED_HOSTS   Space-separated reverse-proxy hosts

--from-source keeps the Linux Compose build workflow. Use bash -s -- --from-source
when piping. Requires Compose with up --wait-timeout support and, outside the
source tree, curl, Git and flock. SHIRITAI_DOCKER_DIR selects the checkout
(default: ${XDG_DATA_HOME:-~/.local/share}/shiritaibot-docker). Compose stores
data in ./.local/docker-data unless SHIRITAI_DATA_DIR is set.
HELP
    exit 0
fi
if (( $# > 1 )) || [[ $# == 1 && $1 != --from-source ]]; then
    printf 'Expected no arguments or --from-source. See --help.\n' >&2
    exit 2
fi

fail() {
    printf '%s\n' "$*" >&2
    exit 1
}

check_port() {
    if [[ ! $1 =~ ^[1-9][0-9]{0,4}$ ]] || (( $1 > 65535 )); then
        printf 'SHIRITAI_PORT must be between 1 and 65535.\n' >&2
        exit 2
    fi
}

docker info >/dev/null 2>&1 ||
    fail 'Cannot connect to Docker Engine. Start Docker and check your Docker permissions.'

script=${BASH_SOURCE[0]:-}
source_root=$PWD
if [[ -n $script ]]; then
    source_root=$(cd -- "$(dirname -- "$script")/.." && pwd -P)
fi

# The old Linux installer ran Compose with a bind mount and host networking.
# Never silently start a second bot with a new, empty volume in its place.
check_legacy_install() {
    local checkout=${SHIRITAI_DOCKER_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/shiritaibot-docker}
    local compose
    compose=$(docker container ls -aq --filter label=com.docker.compose.project=shiritaibot \
        --filter label=com.docker.compose.service=bot)
    if [[ -n $compose || -d "$checkout/.local/docker-data" || -n ${SHIRITAI_DOCKER_DIR:-} ||
          -d "$source_root/.local/docker-data" || -d .local/docker-data ]]; then
        fail 'Existing Compose installation or SHIRITAI_DOCKER_DIR detected. To keep it, rerun with --from-source (pipe to bash -s -- --from-source). For migration, see https://shiritaibot.dev/docs/quickstart#docker-compose'
    fi
}

# Use the actual mount, even after a user renames the container. Docker's
# volume filter accepts a mount destination but not a host bind source.
data_mount() {
    docker container inspect --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{if eq .Type "volume"}}{{.Name}}{{else if eq .Type "bind"}}{{.Source}}{{end}}{{end}}{{end}}' "$1"
}

check_data_free() {
    local ids other used
    ids=$(docker container ls -q --no-trunc --filter volume=/data)
    for other in $ids; do
        if [[ $other == "$current" ]]; then continue; fi
        used=$(data_mount "$other")
        if [[ $used == "$storage" || ( $storage == /* && $used -ef $storage ) ]]; then
            fail "Data is already mounted at /data by running container ${other:0:12}. Stop it before deploying."
        fi
    done
}

# This trap only targets the exact IDs owned by the current invocation.
rollback() {
    trap - EXIT
    printf 'Deployment failed. Keeping the data in %s.\n' "$storage" >&2
    if ! docker container rm "$created" >/dev/null; then
        printf 'Inspect container %s before restarting any earlier instance.\n' "$created" >&2
        return
    fi
    if [[ -n $previous ]]; then
        docker rename "$current" "$name" || return
        if [[ $running == true ]]; then docker start "$current" >/dev/null; fi
        printf 'Restored the previous container.\n' >&2
    fi
}

deploy_image() (
    image=fallaxaura/shiritaibot:latest
    name=${SHIRITAI_CONTAINER_NAME:-shiritaibot}
    [[ $name =~ ^[a-zA-Z0-9][a-zA-Z0-9_.-]+$ ]] || fail 'Invalid SHIRITAI_CONTAINER_NAME.'
    current=''
    previous=''
    saved_port=8765
    saved_mount="${name}-data"
    saved_hosts=''
    if current=$(docker container inspect --format '{{.Id}}' "$name" 2>/dev/null); then
        owner=$(docker inspect --format '{{.Name}} {{index .Config.Labels "dev.shiritaibot.installer"}}' "$current")
        [[ $owner == "/$name hub-v1" ]] ||
            fail "Container $name already exists and is not managed by this script. It was left unchanged. Choose another SHIRITAI_CONTAINER_NAME and SHIRITAI_PORT for a separate instance."
        saved_port=$(docker inspect --format '{{index .Config.Labels "dev.shiritaibot.port"}}' "$current")
        saved_mount=$(data_mount "$current")
        [[ -n $saved_mount ]] || fail "Missing persistent /data mount on $name."
        saved_hosts=$(docker inspect --format '{{index .Config.Labels "dev.shiritaibot.hosts"}}' "$current")
    elif [[ $name == shiritaibot && -z ${SHIRITAI_DATA_DIR:-} ]]; then
        check_legacy_install
    fi

    port=${SHIRITAI_PORT:-$saved_port}
    check_port "$port"
    hosts=${SHIRITAI_ALLOWED_HOSTS-$saved_hosts}
    storage=$saved_mount
    mount="type=volume,source=$storage,target=/data"
    run_as=1000:1000
    if [[ -n ${SHIRITAI_DATA_DIR:-} || $storage == /* ]]; then
        directory=${SHIRITAI_DATA_DIR:-$storage}
        [[ $directory == /* && -d $directory && $directory != *$'\n'* ]] ||
            fail 'SHIRITAI_DATA_DIR must be an existing absolute directory.'
        directory=$(cd -P -- "$directory" && pwd -P)
        [[ $directory != / && $directory != *,* && -w $directory ]] ||
            fail 'Use a writable data directory other than /, with no commas in its path.'
        storage=$directory
        mount="type=bind,source=$directory,target=/data"
        if [[ $OSTYPE == linux* && $EUID != 0 ]]; then run_as="$(id -u):$(id -g)"; fi
    fi
    if [[ -n $current ]]; then
        [[ $storage == "$saved_mount" || ( $storage == /* && $storage -ef $saved_mount ) ]] ||
            fail 'Data directory changed. Use the original mount or a different container name.'
        run_as=$(docker inspect --format '{{.Config.User}}' "$current")
    fi

    check_data_free
    printf 'Pulling %s from Docker Hub ...\n' "$image"
    docker pull "$image"
    check_data_free
    if [[ -n $current ]]; then
        [[ $(docker container inspect --format '{{.Id}}' "$name") == "$current" ]] ||
            fail "Container $name changed during the pull. Retry."
        running=$(docker inspect --format '{{.State.Running}}' "$current")
        if [[ $(docker inspect --format '{{.Image}}' "$current") == "$(docker image inspect --format '{{.Id}}' "$image")" &&
              $port == "$saved_port" && $hosts == "$saved_hosts" ]]; then
            if [[ $running != true ]]; then docker start "$current" >/dev/null; fi
            docker exec "$current" login-link --port "$port"
            exit 0
        fi
        networks=$(docker inspect --format '{{range $network, $_ := .NetworkSettings.Networks}}{{$network}}{{end}}' "$current")
        [[ $networks == bridge ]] ||
            fail "Container $name has custom networking. Update manually to preserve it: https://shiritaibot.dev/docs/quickstart#docker-network"
    fi

    # Stage the replacement before stopping the old container. A conflicting
    # name, invalid mount or failed pull leaves the running instance untouched.
    created=$(docker create --name "$name-next" --init --restart unless-stopped \
        --label dev.shiritaibot.installer=hub-v1 --label "dev.shiritaibot.port=$port" \
        --label "dev.shiritaibot.hosts=$hosts" \
        --user "$run_as" --env "SHIRITAI_ALLOWED_HOSTS=$hosts" \
        -p "127.0.0.1:$port:8765" --mount "$mount" "$image")
    trap rollback EXIT
    if [[ -n $current ]]; then
        backup="$name-previous-${current:0:12}"
        docker rename "$current" "$backup"
        previous=$backup
        if [[ $running == true ]]; then docker stop "$current" >/dev/null; fi
    fi
    docker rename "$created" "$name"
    docker start "$created" >/dev/null
    # Once the app has run it may already have migrated /data. Never let an
    # older image reopen those files automatically if readiness fails.
    trap - EXIT
    if [[ -n $previous ]]; then
        printf 'Previous container: %s (stopped). Both use %s. Do not start both.\n' "$previous" "$storage"
    fi
    printf 'Waiting for the WebUI. Keep the admin sign-in link private.\n'
    if ! docker exec "$created" login-link --port "$port"; then
        docker stop "$created" >/dev/null
        fail "WebUI did not become ready. Inspect docker logs $name. Check the data or restore a backup before reverting."
    fi
)

if (( $# == 0 )); then
    # Serialize local deployments, including the brief gap between renames.
    lock="${TMPDIR:-/tmp}/shiritaibot-deploy-$UID.lock"
    mkdir -m 700 "$lock" 2>/dev/null || fail "Could not lock $lock. Check for another deployment."
    trap 'rmdir "$lock"' EXIT
    deploy_image
    exit 0
fi

# Explicit source builds retain the original Linux Compose workflow.
if [[ $(uname -s) != Linux ]]; then
    printf 'This Docker deployment requires Linux host networking.\n' >&2
    exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
    printf 'Docker and the Docker Compose plugin are required.\n' >&2
    exit 1
fi
if [[ $(docker compose up --help) != *--wait-timeout* ]]; then
    printf 'Update Docker Compose to a version supporting up --wait-timeout.\n' >&2
    exit 1
fi

deploy_checkout() {
    local checkout=${SHIRITAI_DOCKER_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/shiritaibot-docker}
    local project=https://github.com/ShiritaiBot-Devs/ShiritaiBot
    local tool origin release_url tag release_commit status file
    for tool in git curl flock; do
        if ! command -v "$tool" >/dev/null; then
            printf 'Standalone deployment requires %s.\n' "$tool" >&2
            exit 1
        fi
    done
    release_url=$(curl --fail --silent --show-error --head --location --retry 2 \
        --output /dev/null --write-out '%{url_effective}' "$project/releases/latest")
    tag=${release_url#"$project/releases/tag/"}
    tag=${tag//%2[Bb]/+}
    if [[ $tag == "$release_url" || ! $tag =~ ^[a-zA-Z0-9][a-zA-Z0-9._+-]{0,99}$ ]]; then
        printf 'Could not identify a published release at %s/releases/latest.\n' "$project" >&2
        exit 1
    fi
    mkdir -p -- "$checkout"
    cd -P -- "$checkout"
    # Lock the directory itself so it remains empty for a first git clone.
    exec 9<.
    if ! flock -n 9; then
        printf 'Another deployment is using %s. Retry when it finishes.\n' "$PWD" >&2
        exit 1
    fi
    if [[ -z $(ls -A) ]]; then
        git clone --depth 1 --branch "$tag" -- "$project.git" .
    else
        origin=$(git config --local --get remote.origin.url 2>/dev/null || true)
        if [[ $(git rev-parse --show-toplevel 2>/dev/null) != "$PWD" ]] ||
           [[ ${origin%.git} != "$project" && ${origin%.git} != git@github.com:ShiritaiBot-Devs/ShiritaiBot ]]; then
            printf 'Choose an empty SHIRITAI_DOCKER_DIR or an existing ShiritaiBot checkout: %s\n' "$PWD" >&2
            exit 1
        fi
        if git symbolic-ref -q HEAD >/dev/null || ! git describe --exact-match --tags HEAD >/dev/null 2>&1; then
            printf 'Expected a detached release tag in %s. Choose an empty SHIRITAI_DOCKER_DIR for a release installation.\n' "$PWD" >&2
            exit 1
        fi
        status=$(git status --porcelain --untracked-files=normal)
        if [[ -n $status ]]; then
            printf 'The release checkout has local changes. Save them before deploying: %s\n' "$PWD" >&2
            exit 1
        fi
        git fetch --depth 1 --no-tags origin "refs/tags/$tag:refs/tags/$tag"
    fi
    release_commit=$(git rev-parse --verify "refs/tags/$tag^{commit}")
    for file in Dockerfile compose.yaml scripts/docker-entrypoint.sh scripts/deploy-docker.sh; do
        if ! git cat-file -e "$release_commit:$file"; then
            printf 'Release %s lacks %s and cannot be deployed with Docker.\n' "$tag" "$file" >&2
            exit 1
        fi
    done
    git checkout --detach --no-overwrite-ignore "$release_commit"
    printf 'Deploying release %s from %s\n' "$tag" "$PWD"
}

if [[ -n $script && $script -ef "$source_root/scripts/deploy-docker.sh" &&
      -f "$source_root/compose.yaml" && -f "$source_root/src/shiritaibot/cli.py" ]]; then
    cd -- "$source_root"
else
    deploy_checkout
fi

SHIRITAI_UID=$(id -u)
SHIRITAI_GID=$(id -g)
export SHIRITAI_UID SHIRITAI_GID
export SHIRITAI_DATA_DIR="${SHIRITAI_DATA_DIR:-./.local/docker-data}"
export SHIRITAI_PORT="${SHIRITAI_PORT:-8765}"
check_port "$SHIRITAI_PORT"
umask 077
mkdir -p -- "$SHIRITAI_DATA_DIR"
if [[ ! -w "$SHIRITAI_DATA_DIR" ]]; then
    printf 'The data directory must be writable: %s\n' "$SHIRITAI_DATA_DIR" >&2
    exit 1
fi
printf 'Deployment directory: %s\n' "$PWD"
if ! docker compose up --detach --build --wait --wait-timeout 300; then
    printf 'Deployment did not become healthy. Inspect it with docker compose logs bot.\n' >&2
    exit 1
fi
printf 'WebUI: http://127.0.0.1:%s\n' "$SHIRITAI_PORT"
printf 'Admin token: docker compose exec bot shiritaibot token --home /data\n'
