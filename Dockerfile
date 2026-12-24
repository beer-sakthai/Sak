# Published by ci.yml's `deploy-image` job as ghcr.io/beer-sakthai/sak (MCP server, Telegram bots).
# `sakthai run --sandbox` uses Dockerfile.sandbox, not this image.
#
# checkov:skip=CKV_DOCKER_2: Ephemeral task container, not a service — HEALTHCHECK is meaningless here
# Pinned by digest (Scorecard Pinned-Dependencies). The tag is kept alongside
# the digest so Dependabot's docker ecosystem can bump both together.
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

# Common CLI tools that run_command is likely to need
RUN apt-get update && apt-get install -y --no-install-recommends \
    git curl wget jq unzip bash make \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install sakthai (core only — no dashboard/e2e extras). The package sources
# live under personas/sakthai (see [tool.setuptools] in
# pyproject.toml), so mirror that layout inside the image.
COPY pyproject.toml uv.lock README.md ./
COPY personas/sakthai/ ./personas/sakthai/

# Copy standalone uv binary pinned by hash (Scorecard Pinned-Dependencies)
COPY --from=ghcr.io/astral-sh/uv:0.13.9@sha256:d3b601f0c7b118bc1753febf7c41cc80981df678445e0254284eecf84db79a7d /uv /bin/uv
# Dependencies come from uv.lock with their hashes, so the image runs the versions
# CI tested; the package itself then has nothing left to resolve.
RUN uv export --frozen --no-emit-project --no-default-groups -o /tmp/requirements.txt && \
    uv pip install --system --no-cache --require-hashes -r /tmp/requirements.txt && \
    uv pip install --system --no-cache --no-deps -e "." && \
    rm /tmp/requirements.txt

# Unprivileged user. A deployment that mounts host files runs the container as
# their owner instead (`--user`), as infra/vm-agents/ does.
RUN useradd --uid 10001 --create-home sakthai && \
    install -d -o sakthai -g sakthai -m 700 /home/sakthai/.sakthai

# run_command stays off: deployments mount host files and pass credentials in.
# Opt in per deployment with `-e SAKTHAI_SHELL_ALLOW=<programs>`.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

USER sakthai

ENTRYPOINT ["sakthai"]
