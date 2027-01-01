FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# The orchestrator talks to the Docker socket, whose group differs per host.
# That is resolved at RUNTIME by the entrypoint rather than baked in here — a
# build-time gid produces an image that only works on the machine it was built
# for, and fails with an opaque "Permission denied" everywhere else.
#
# The container therefore starts as root, and the entrypoint drops to uid 10002
# once group membership is sorted.
RUN useradd --uid 10002 --user-group --create-home --shell /usr/sbin/nologin orchestrator \
    && mkdir /snapshots && chown 10002:10002 /snapshots

COPY entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

EXPOSE 8900

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8900"]
