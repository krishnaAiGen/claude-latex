FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# The orchestrator talks to the Docker socket, so it runs as a member of the
# host's docker group rather than as root. The gid is supplied at build time
# because it differs between hosts (`getent group docker | cut -d: -f3`).
ARG DOCKER_GID=999
RUN groupadd --gid "${DOCKER_GID}" dockerhost 2>/dev/null || true \
    && useradd --uid 10002 --create-home --shell /usr/sbin/nologin orchestrator \
    && usermod -aG dockerhost orchestrator

USER orchestrator

EXPOSE 8900

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8900"]
