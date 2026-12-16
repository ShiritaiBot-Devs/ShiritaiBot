FROM --platform=$BUILDPLATFORM node:22-bookworm-slim AS web
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-fund --no-audit
COPY web/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:0.12.7 AS uv

FROM python:3.13-slim-bookworm
COPY --from=uv /uv /usr/local/bin/uv
RUN apt-get update && apt-get install -y --no-install-recommends git fonts-noto-cjk \
    && rm -rf /var/lib/apt/lists/* \
    && install -d -m 0700 -o 1000 -g 1000 /data
WORKDIR /app
ENV PATH="/app/.venv/bin:${PATH}" \
    UV_PYTHON_DOWNLOADS=never \
    SHIRITAI_DOCKER=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
COPY pyproject.toml uv.lock .python-version LICENSE README.md ./
COPY src/ ./src/
# Prepare the real plugin runtime as well as the launcher. Build at the
# final absolute path, then move the template outside the mounted volume.
# uv normally uses inode change times to revalidate editable installs. Pulling
# on a different host resets them. The image source is immutable and the
# runtime signature already hashes the project metadata and version.
RUN printf '\n[tool.uv]\ncache-keys = [{ env = "SHIRITAI_DOCKER" }]\n' >> pyproject.toml \
    && uv sync --locked --no-dev \
    && shiritaibot sync --home /data \
    && python -c 'from pathlib import Path; from shiritaibot.dependencies import RuntimeEnvironment; plan = RuntimeEnvironment(Path("/data")).current(); assert plan and not plan.state["errors"]' \
    && mkdir -p /opt/shiritaibot && mv /data/runtime /opt/shiritaibot/ \
    && chmod -R a+rX /opt/shiritaibot/runtime && uv cache clean
COPY --from=web /build/web/dist ./web/dist
COPY scripts/docker-entrypoint.sh /app/docker-entrypoint.sh
COPY --chmod=0755 scripts/docker-login.py /usr/local/bin/login-link
ENV HOME=/data UV_CACHE_DIR=/data/.uv-cache SHIRITAI_BIND=0.0.0.0 SHIRITAI_PORT=8765
USER 1000:1000
EXPOSE 8765
HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=4 CMD ["login-link", "--healthcheck"]
CMD ["sh", "/app/docker-entrypoint.sh"]
