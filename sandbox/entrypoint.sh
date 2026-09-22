#!/usr/bin/env bash
# Boot the sandbox: opencode's headless server plus the supervisor API.
#
# Both bind to 0.0.0.0 *inside the container's own network namespace*; the
# container itself is only reachable from the orchestrator (see the runtime
# profile — no published ports, private bridge network).
set -euo pipefail

WORKSPACE="${SANDBOX_WORKSPACE:-/workspace}"
mkdir -p "$WORKSPACE"
cd "$WORKSPACE"

# A repo makes the agent's diff/undo behaviour meaningful and gives us a cheap
# changed-files signal for the UI. Safe to run repeatedly.
if [ ! -d "$WORKSPACE/.git" ]; then
  git init --quiet --initial-branch=main "$WORKSPACE" || true
  git config --global user.email "agent@sandbox.local" || true
  git config --global user.name "Sandbox Agent" || true
  git config --global --add safe.directory "$WORKSPACE" || true
fi

opencode serve --hostname 0.0.0.0 --port "${OPENCODE_PORT:-4096}" &
OPENCODE_PID=$!

python3 /opt/sandbox/supervisor.py &
SUPERVISOR_PID=$!

term() {
  kill -TERM "$OPENCODE_PID" "$SUPERVISOR_PID" 2>/dev/null || true
  wait || true
}
trap term TERM INT

# If either half dies the sandbox is useless — exit so the orchestrator can
# observe the container stopping rather than serving a half-dead sandbox.
wait -n "$OPENCODE_PID" "$SUPERVISOR_PID"
term
exit 1
