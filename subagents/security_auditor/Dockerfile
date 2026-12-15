FROM python:3.15-slim@sha256:b70a7fb3e60ceaf202ec9643be7d05cfddd334840ec58c54cda64242d743e41d

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
RUN groupadd --gid 10001 auditor \
    && useradd --no-create-home --shell /usr/sbin/nologin --uid 10001 --gid 10001 auditor
# Fully resolved, hash-pinned lock (regenerate: see requirements.lock header).
COPY requirements.lock .
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY server.py .
USER 10001:10001
ENTRYPOINT ["python", "/app/server.py"]
