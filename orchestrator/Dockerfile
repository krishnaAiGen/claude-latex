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
#
# The gid may already belong to a group in the base image — Debian hands out
# low gids to system groups, and hosts commonly land on 999 or 988. Creating it
# blindly fails in that case and takes the build with it, so an existing group
# is reused by name instead.
ARG DOCKER_GID=999
RUN set -eux; \
    if ! getent group "${DOCKER_GID}" >/dev/null; then \
        groupadd --gid "${DOCKER_GID}" dockerhost; \
    fi; \
    group_name="$(getent group "${DOCKER_GID}" | cut -d: -f1)"; \
    useradd --uid 10002 --create-home --shell /usr/sbin/nologin orchestrator; \
    usermod -aG "${group_name}" orchestrator; \
    echo "orchestrator runs as uid 10002, group ${group_name} (gid ${DOCKER_GID})"

USER orchestrator

EXPOSE 8900

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8900"]
