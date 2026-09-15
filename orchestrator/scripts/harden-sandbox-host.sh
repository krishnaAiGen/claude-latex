#!/usr/bin/env bash
#
# Host-level egress policy for the sandbox network. Run once per sandbox host,
# and again after any Docker or host reboot that flushes iptables.
#
# Container-level hardening (capabilities, pids, memory, gVisor) lives in
# orchestrator/app/docker_runtime.py. This script covers what a container's own
# config CANNOT: where its packets are allowed to go.
#
# The two rules that matter:
#
#   1. The cloud metadata endpoint. On EC2 a container on a bridge network can
#      reach 169.254.169.254 and be handed the *instance role's* credentials —
#      which are the host's, not the sandbox's. A sandbox runs model-written
#      code, so this is a direct path from "prompt injection" to "our AWS
#      account". Blocking it is not optional. (Also see IMDSv2 below, which is
#      the stronger AWS-native fix.)
#
#   2. The private network. A sandbox has no business reaching RDS, Redis, the
#      API, or a sibling sandbox. It needs the public internet for package
#      registries and nothing else, so we deny RFC1918 and allow the rest.
#
# Rules go in DOCKER-USER, which Docker consults before its own chain and does
# not overwrite on restart.
#
# Usage:
#   sudo ./harden-sandbox-host.sh            apply the rules
#   sudo ./harden-sandbox-host.sh --check    verify they are in place
#   sudo ./harden-sandbox-host.sh --remove   tear them down
set -euo pipefail

NETWORK="${SANDBOX_NETWORK:-sagittra-sandboxes}"
METADATA_IP="169.254.169.254"
COMMENT="sagittra-sandbox-egress"

require_root() {
  if [ "$(id -u)" -ne 0 ]; then
    echo "This script edits iptables; run it with sudo." >&2
    exit 1
  fi
}

bridge_for_network() {
  # Docker names the bridge br-<first 12 chars of the network id>.
  local id
  id="$(docker network inspect -f '{{.Id}}' "$NETWORK" 2>/dev/null || true)"
  if [ -z "$id" ]; then
    echo "Docker network '$NETWORK' does not exist yet." >&2
    echo "Start the orchestrator once (it creates the network), then re-run." >&2
    exit 1
  fi
  echo "br-${id:0:12}"
}

SUBNET_OF_NETWORK() {
  docker network inspect -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}' "$NETWORK"
}

apply() {
  local bridge subnet
  bridge="$(bridge_for_network)"
  subnet="$(SUBNET_OF_NETWORK)"
  echo "Sandbox network : $NETWORK"
  echo "Bridge          : $bridge"
  echo "Subnet          : $subnet"
  echo

  # Idempotent: drop any previous copies first.
  remove_quiet

  # 1. Cloud metadata — the credential-theft path.
  iptables -I DOCKER-USER 1 -i "$bridge" -d "$METADATA_IP" \
    -m comment --comment "$COMMENT" -j DROP
  echo "blocked  $METADATA_IP (cloud metadata / instance credentials)"

  # 2. Private ranges — our own infrastructure.
  #    Order matters: established replies are allowed back in before the
  #    blanket denies, so a sandbox's own outbound connections still work.
  iptables -I DOCKER-USER 2 -i "$bridge" -m state --state ESTABLISHED,RELATED \
    -m comment --comment "$COMMENT" -j RETURN
  local range
  for range in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 169.254.0.0/16; do
    # Never block the sandbox subnet's own gateway traffic wholesale — the
    # subnet itself is inside one of these ranges.
    if [ "$range" = "172.16.0.0/12" ] && [[ "$subnet" == 172.* ]]; then
      echo "skipped  $range (the sandbox subnet $subnet lives here;"
      echo "         inter-container traffic is already off via enable_icc=false)"
      continue
    fi
    iptables -I DOCKER-USER 3 -i "$bridge" -d "$range" \
      -m comment --comment "$COMMENT" -j DROP
    echo "blocked  $range (private network)"
  done

  echo
  echo "Public internet egress is still allowed — package registries need it."
  echo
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

check() {
  local bridge ok=0
  bridge="$(bridge_for_network)"
  echo "Checking DOCKER-USER rules for $bridge…"
  if iptables -S DOCKER-USER | grep -q -- "-i $bridge -d $METADATA_IP.*DROP"; then
    echo "  ok       metadata endpoint blocked"
  else
    echo "  MISSING  metadata endpoint is NOT blocked — sandboxes can read"
    echo "           instance credentials. Run this script without --check."
    ok=1
  fi
  local range
  for range in 10.0.0.0/8 192.168.0.0/16; do
    if iptables -S DOCKER-USER | grep -q -- "-i $bridge -d $range.*DROP"; then
      echo "  ok       $range blocked"
    else
      echo "  MISSING  $range is reachable from sandboxes"
      ok=1
    fi
  done
  echo
  echo "Live check from a sandbox (expects a timeout, not a response):"
  echo "  docker run --rm --network $NETWORK curlimages/curl:latest \\"
  echo "    curl -s -m 5 http://$METADATA_IP/latest/meta-data/ ; echo \"exit=\$?\""
  exit "$ok"
}

remove_quiet() {
  while iptables -S DOCKER-USER 2>/dev/null | grep -q -- "--comment $COMMENT"; do
    local line
    line="$(iptables -S DOCKER-USER | grep -n -- "--comment $COMMENT" | head -1 | cut -d: -f1)"
    # -S prints the chain policy first, so rule N is line N-1... except
    # DOCKER-USER has no policy line in -S output for a user chain; recompute
    # by deleting the matching rule spec directly.
    iptables -D DOCKER-USER $(iptables -S DOCKER-USER | sed -n "${line}p" | sed 's/^-A DOCKER-USER //') 2>/dev/null || break
  done
}

remove() {
  remove_quiet
  echo "Removed $COMMENT rules."
}

require_root
case "${1:-apply}" in
  --check)  check ;;
  --remove) remove ;;
  *)        apply ;;
esac
