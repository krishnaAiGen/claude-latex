#!/usr/bin/env bash
#
# Grant the orchestrator user access to the Docker socket, then drop to it.
#
# The socket's group differs per host — Debian hands low gids to system groups
# and hosts land anywhere from 988 to 999 — so baking a gid in at build time
# means the image only works on the machine it was built for. When it does not
# match, the failure is an opaque "[Errno 13] Permission denied" at startup.
#
# Reading the gid off the socket at runtime removes that whole class of problem:
# the same image works on any host, and no build argument has to be plumbed
# through compose and CI correctly.
#
# This runs as root only long enough to fix up group membership; the server
# itself runs as uid 10002.
set -euo pipefail

SOCKET="${DOCKER_SOCKET:-/var/run/docker.sock}"
RUN_USER="orchestrator"
RUN_UID=10002
RUN_GID=10002

if [ -S "$SOCKET" ]; then
  sock_gid="$(stat -c '%g' "$SOCKET")"
  if [ "$sock_gid" = "0" ]; then
    # Docker Desktop exposes the socket as root:root, so group 0 is the only
    # way in. Real Linux hosts use a docker group and take the branch below.
    usermod -aG root "$RUN_USER"
    echo "[entrypoint] socket is root-owned; added $RUN_USER to group root"
  else
    if ! getent group "$sock_gid" >/dev/null; then
      groupadd --gid "$sock_gid" dockersock
    fi
    group_name="$(getent group "$sock_gid" | cut -d: -f1)"
    usermod -aG "$group_name" "$RUN_USER"
    echo "[entrypoint] socket gid $sock_gid ($group_name); added $RUN_USER to it"
  fi
else
  echo "[entrypoint] WARNING: $SOCKET is not a socket. The orchestrator cannot" >&2
  echo "[entrypoint] create sandboxes without it — check the compose volume." >&2
fi

# --init-groups recomputes supplementary groups from /etc/group, picking up the
# membership added above.
exec setpriv --reuid="$RUN_UID" --regid="$RUN_GID" --init-groups -- "$@"
