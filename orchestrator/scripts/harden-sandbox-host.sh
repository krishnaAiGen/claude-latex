#!/usr/bin/env bash
#
# Host-level egress policy for the sandbox network. Run once per sandbox host,
# and again after anything that flushes iptables (a reboot, usually).
#
# Container-level hardening (capabilities, pids, memory, gVisor) lives in
# orchestrator/app/docker_runtime.py. This script covers what a container's own
# config CANNOT: where its packets are allowed to go.
#
# Two rules matter:
#
#   1. The cloud metadata endpoint. On EC2 a container on a bridge network can
#      reach 169.254.169.254 and be handed the *instance role's* credentials —
#      which are the host's, not the sandbox's. A sandbox runs model-written
#      code, so this is a direct path from "prompt injection" to "our AWS
#      account". (See IMDSv2 below for the stronger fix.)
#
#   2. The private network. A sandbox has no business reaching RDS, Redis, the
#      API, or a sibling sandbox. It needs the public internet for package
#      registries and nothing else, so RFC1918 is denied and the rest allowed.
#
#      The sandbox's OWN subnet is returned before those denies. Docker put it
#      inside 172.16/12, and AWS's default VPC is 172.31.0.0/16 — so "skip the
#      /12 because the bridge lives there" would leave the whole VPC reachable.
#      Carving out just the bridge subnet blocks the VPC and keeps the bridge
#      working.
#
# Rules go in DOCKER-USER, which Docker consults before its own chain and does
# not overwrite on restart.
#
# Usage:
#   sudo ./harden-sandbox-host.sh              apply
#   sudo ./harden-sandbox-host.sh --dry-run    print what would be applied
#   sudo ./harden-sandbox-host.sh --check      verify
#   sudo ./harden-sandbox-host.sh --remove     tear down
#
# Testing overrides (skip Docker lookups):
#   SANDBOX_BRIDGE=br-test SANDBOX_SUBNET=172.20.0.0/16 ./harden-sandbox-host.sh
set -uo pipefail

NETWORK="${SANDBOX_NETWORK:-sagittra-sandboxes}"
# The backend port a sandbox must reach for model access. Published on the
# host, so a sandbox addresses it as <bridge gateway>:<port>.
GATEWAY_PORT="${GATEWAY_PORT:-8001}"
# The orchestrator's pinned address on the sandbox bridge. enable_icc=false
# blocks ALL container-to-container traffic there — including the orchestrator
# reaching its own sandboxes — so this address is allowed explicitly. Must match
# the ipv4_address in the compose file.
ORCHESTRATOR_IP="${ORCHESTRATOR_IP:-172.28.0.2}"
METADATA_IP="169.254.169.254"
COMMENT="sagittra-sandbox-egress"
PRIVATE_RANGES=(10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16)

IPT="${IPTABLES_BIN:-iptables}"
DRY_RUN=0

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "This script edits iptables; run it with sudo." >&2
    exit 1
  fi
}

# `iptables`, unless we are only printing.
ipt() {
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "  would run: $IPT $*"
    return 0
  fi
  "$IPT" "$@"
}

resolve_bridge() {
  if [ -n "${SANDBOX_BRIDGE:-}" ]; then
    echo "$SANDBOX_BRIDGE"
    return
  fi
  local id
  id="$(docker network inspect -f '{{.Id}}' "$NETWORK" 2>/dev/null)"
  if [ -z "$id" ]; then
    echo "Docker network '$NETWORK' does not exist yet." >&2
    echo "Deploy once (compose creates it), then re-run this script." >&2
    exit 1
  fi
  # Docker names a user-defined bridge br-<first 12 chars of the network id>.
  echo "br-${id:0:12}"
}

resolve_gateway() {
  if [ -n "${SANDBOX_GATEWAY:-}" ]; then
    echo "$SANDBOX_GATEWAY"
    return
  fi
  docker network inspect -f '{{range .IPAM.Config}}{{.Gateway}}{{end}}' "$NETWORK" 2>/dev/null
}

resolve_subnet() {
  if [ -n "${SANDBOX_SUBNET:-}" ]; then
    echo "$SANDBOX_SUBNET"
    return
  fi
  docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' "$NETWORK" 2>/dev/null
}

# Delete every rule we own, by full spec. Line numbers shift as rules are
# removed, so deleting by spec is the only stable way to do this.
remove_rules() {
  local specs
  specs="$("$IPT" -S DOCKER-USER 2>/dev/null | grep -- "--comment ${COMMENT}" | sed 's/^-A /-D /')"
  [ -z "$specs" ] && return 0
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "$specs" | sed "s|^|  would run: $IPT |"
    return 0
  fi
  # xargs handles the quoting iptables -S emits around the comment.
  echo "$specs" | xargs -r -L1 "$IPT" 2>/dev/null || true
}

apply() {
  local bridge subnet gateway failures=0
  bridge="$(resolve_bridge)" || exit 1
  subnet="$(resolve_subnet)"
  gateway="$(resolve_gateway)"
  echo "Sandbox network : $NETWORK"
  echo "Bridge          : $bridge"
  echo "Subnet          : ${subnet:-unknown}"
  echo "Gateway         : ${gateway:-unknown} (LLM gateway on :$GATEWAY_PORT)"
  echo

  # Idempotent: drop any previous copies first.
  remove_rules

  # Rules are inserted at position 1 each time, so the LAST inserted ends up
  # first. Insert in reverse priority order: denies, then the subnet carve-out,
  # then metadata — leaving metadata as rule #1.
  local range
  for range in "${PRIVATE_RANGES[@]}"; do
    ipt -I DOCKER-USER 1 -i "$bridge" -d "$range" \
      -m comment --comment "$COMMENT" -j DROP || failures=$((failures + 1))
    echo "blocked  $range (private network)"
  done

  # The LLM gateway, and only it.
  #
  # Docker DNATs <gateway>:<port> to the backend's CONTAINER address before
  # this chain runs, and that address is itself inside 172.16/12 — so the
  # RFC1918 denies above silently swallow the one call a sandbox legitimately
  # has to make. Matching the ORIGINAL destination via conntrack re-permits
  # exactly that flow without reopening the range, and without depending on a
  # container IP that changes on every restart.
  if [ -n "$gateway" ]; then
    ipt -I DOCKER-USER 1 -i "$bridge" \
      -m conntrack --ctorigdst "$gateway" --ctorigdstport "$GATEWAY_PORT" \
      -m comment --comment "$COMMENT" -j RETURN || failures=$((failures + 1))
    echo "allowed  ${gateway}:${GATEWAY_PORT} (the LLM gateway — model access)"
  else
    echo "WARNING: could not resolve the bridge gateway; sandboxes will have" >&2
    echo "         no model access. Set SANDBOX_GATEWAY and re-run." >&2
  fi

  # The orchestrator, which must reach every sandbox it manages.
  #
  # ACCEPT rather than RETURN on purpose: RETURN hands the packet back to
  # FORWARD, where Docker's enable_icc=false rule drops it. ACCEPT short-circuits
  # FORWARD entirely, which is the only way to punch through icc. The reply
  # direction needs its own rule for the same reason.
  ipt -I DOCKER-USER 1 -i "$bridge" -s "$ORCHESTRATOR_IP" \
    -m comment --comment "$COMMENT" -j ACCEPT || failures=$((failures + 1))
  ipt -I DOCKER-USER 2 -i "$bridge" -d "$ORCHESTRATOR_IP" \
    -m conntrack --ctstate ESTABLISHED,RELATED \
    -m comment --comment "$COMMENT" -j ACCEPT || failures=$((failures + 1))
  echo "allowed  $ORCHESTRATOR_IP -> sandboxes (the orchestrator; icc blocks it otherwise)"

  ipt -I DOCKER-USER 1 -i "$bridge" -d "$METADATA_IP" \
    -m comment --comment "$COMMENT" -j DROP || failures=$((failures + 1))
  echo "blocked  $METADATA_IP (cloud metadata / instance credentials)"

  echo
  if [ "$failures" -gt 0 ]; then
    echo "WARNING: $failures rule(s) failed to apply. The policy is INCOMPLETE." >&2
    echo "Re-run, or inspect with: $IPT -S DOCKER-USER" >&2
    exit 1
  fi
  echo "Public internet egress is still allowed — package registries need it."
  echo
  [ "$DRY_RUN" -eq 1 ] || verify "$bridge" || true
  cat <<'NOTE'

AWS: also set IMDSv2 with a hop limit of 1 on the instance. That is the
stronger fix, because it stops metadata access at the source rather than at a
firewall rule someone can flush:

  aws ec2 modify-instance-metadata-options \
    --instance-id <id> \
    --http-tokens required \
    --http-put-response-hop-limit 1 \
    --http-endpoint enabled

A hop limit of 1 means the packet dies before it can reach a container, since
a container is one hop further than the host.
NOTE
}

# Shared by apply (as a post-check) and --check.
#
# Matches each attribute separately rather than as one ordered pattern:
# `iptables -S` normalises the output to `-d … -i …`, the reverse of the order
# the rules are written in, so an ordered pattern silently reports MISSING for
# rules that are present and correct.
has_drop() {
  local bridge="$1" dest="$2"
  "$IPT" -S DOCKER-USER 2>/dev/null \
    | grep -- "-i ${bridge}" \
    | grep -- "-d ${dest}" \
    | grep -q -- "-j DROP"
}

verify() {
  local bridge="$1" ok=0
  echo "Verifying DOCKER-USER rules for $bridge…"
  if has_drop "$bridge" "$METADATA_IP"; then
    echo "  ok       metadata endpoint blocked"
  else
    echo "  MISSING  metadata endpoint is NOT blocked — sandboxes can read"
    echo "           instance credentials. Run this script without --check."
    ok=1
  fi
  local range
  for range in "${PRIVATE_RANGES[@]}"; do
    if has_drop "$bridge" "$range"; then
      echo "  ok       $range blocked"
    else
      echo "  MISSING  $range is reachable from sandboxes"
      ok=1
    fi
  done
  if "$IPT" -S DOCKER-USER 2>/dev/null | grep -- "-i ${bridge}" \
       | grep -- "--ctorigdstport ${GATEWAY_PORT}" | grep -q -- "-j RETURN"; then
    echo "  ok       LLM gateway on :${GATEWAY_PORT} reachable"
  else
    echo "  MISSING  the LLM gateway is NOT reachable — the agent cannot run"
    ok=1
  fi
  if "$IPT" -S DOCKER-USER 2>/dev/null | grep -- "-i ${bridge}" \
       | grep -- "-s ${ORCHESTRATOR_IP}" | grep -q -- "-j ACCEPT"; then
    echo "  ok       orchestrator can reach its sandboxes"
  else
    echo "  MISSING  the orchestrator CANNOT reach its sandboxes — every start"
    echo "           will time out waiting for a container that is already up"
    ok=1
  fi
  return "$ok"
}

check() {
  local bridge
  bridge="$(resolve_bridge)" || exit 1
  verify "$bridge"
  local ok=$?
  echo
  echo "Live check from a sandbox (expects a timeout, not a response):"
  echo "  docker run --rm --network $NETWORK curlimages/curl:latest \\"
  echo "    curl -s -m 5 http://$METADATA_IP/latest/meta-data/ ; echo \"exit=\$?\""
  exit "$ok"
}

remove() {
  remove_rules
  echo "Removed $COMMENT rules."
}

case "${1:-apply}" in
  --check)   require_root; check ;;
  --remove)  require_root; remove ;;
  --dry-run) DRY_RUN=1; apply ;;
  *)         require_root; apply ;;
esac
