# Every image is pinned by digest (Scorecard Pinned-Dependencies). The tag is
# kept alongside the digest so Dependabot's docker ecosystem can bump both
# together. Dependabot reads FROM lines only, so uv is declared as a stage here
# and copied from that stage below rather than with COPY --from=<image>.
FROM ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f AS uv

FROM python:3.15-slim@sha256:614f36057c9e5cc2d5e0f537d9e6986170e27bc010d05aefe969ab3e11da9f5f

# The application is imported from source rather than pip-installed.
ENV PYTHONPATH=/app/src

# Create unprivileged system user
RUN groupadd -g 10001 appuser && \
    useradd -u 10001 -g appuser -s /sbin/nologin -d /app appuser

WORKDIR /app

# Install dependencies. They come from uv.lock with their hashes, so the build
# installs exactly what CI tested and pip refuses anything else. uv is only
# needed for the export and is deleted afterwards.
COPY --from=uv /uv /tmp/uv
COPY pyproject.toml uv.lock /app/
RUN /tmp/uv export --frozen --no-emit-project --no-default-groups -o /tmp/requirements.txt && \
    pip install --no-cache-dir --require-hashes -r /tmp/requirements.txt && \
    rm /tmp/uv /tmp/requirements.txt

# Copy application source
COPY src/ /app/src/

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" || exit 1

CMD ["uvicorn", "sak_mcp_gateway.gateway:app", "--host", "0.0.0.0", "--port", "8000"]
