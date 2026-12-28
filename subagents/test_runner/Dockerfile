FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    TMPDIR=/tmp

WORKDIR /app
RUN groupadd --gid 10002 runner \
    && useradd --no-create-home --shell /usr/sbin/nologin --uid 10002 --gid 10002 runner
# Fully resolved, hash-pinned lock (regenerate: see requirements.lock header).
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY server.py .
USER 10002:10002
ENTRYPOINT ["python", "/app/server.py"]
