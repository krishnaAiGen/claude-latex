#!/usr/bin/env bash
# Install and run Sagitra on this computer (Mac, Linux). Windows: sagitra.ps1
# Works with the old bash that ships with macOS.
set -euo pipefail
cd "$(dirname "$0")"
# Docker Compose prefers these from the shell over the ones saved in .env.
unset JWT_SECRET POSTGRES_PASSWORD ORCHESTRATOR_TOKEN SANDBOX_TOKEN_SECRET SAGITRA_PORT EXTRA_TEX_PACKAGES COMPOSE_FILE COMPOSE_PROJECT_NAME

# A fresh Docker Desktop is not on the PATH of a terminal that was already open.
[ "$(uname -s)" = Darwin ] && PATH="$PATH:/usr/local/bin:$HOME/.docker/bin:/Applications/Docker.app/Contents/Resources/bin"
all_args=("$@")

usage() {
  cat <<'TXT'
Usage: local/sagitra.sh COMMAND

  install [--with-ollama]   Set up and start. Safe to run again.
                            --with-ollama also runs Ollama inside Docker.
  start | stop              Start or stop. Your work is kept.
  open                      Open Sagitra in the browser.
  status | logs             See what is running, or what went wrong.
  update                    Back up, get the new version, restart.
  backup                    Save projects and database to local/backups.
  restore FILE              Replace everything with a backup.
  uninstall [--delete-data] Remove the app. Your work is kept unless you add
                            --delete-data, which asks first.
TXT
}

say()  { printf '%s\n' "$*"; }
fail() { printf '\nError: %s\n' "$*" >&2; exit 1; }
setting() { [ -f .env ] && sed -n "s/^$1=//p" .env | tail -1 || true; }
url() { printf 'http://localhost:%s' "$(setting SAGITRA_PORT)"; }

# Questions go to the terminal: with "curl ... | bash" the input is the script itself.
ask() {
  local answer=""
  (exec </dev/tty) 2>/dev/null || return 1
  printf '%s [y/N] ' "$1" >/dev/tty
  read -r answer </dev/tty || return 1
  case "$answer" in y|Y|yes|Yes|YES) return 0 ;; *) return 1 ;; esac
}

as_root() { if [ "$(id -u)" = 0 ]; then "$@"; else sudo "$@"; fi; }

docker_by_hand="Get Docker Desktop from https://docs.docker.com/get-docker/ and run this again."

install_docker_mac() {
  local arch=amd64 tmp disk ok=""
  # Also right when this shell itself runs under Rosetta.
  [ "$(sysctl -n hw.optional.arm64 2>/dev/null || true)" = 1 ] && arch=arm64
  say "Docker Desktop is needed and is not installed. This can install it now (about 600 MB)."
  say "  Mac will ask for your password."
  say "  By saying yes you accept Docker's terms: https://www.docker.com/legal/docker-subscription-service-agreement"
  say "  It is free for personal use, education and small companies. Larger companies need a paid plan."
  ask "Install Docker Desktop?" || fail "Docker is not installed. $docker_by_hand"

  tmp=$(mktemp -d)
  if ! curl -fL --retry 3 --progress-bar -o "$tmp/Docker.dmg" "https://desktop.docker.com/mac/main/$arch/Docker.dmg"; then
    rm -rf "$tmp"; fail "Docker Desktop could not be downloaded. Check your internet connection and run this again."
  fi
  disk=$(hdiutil attach -nobrowse -readonly "$tmp/Docker.dmg" | grep -o '/Volumes/.*' | tail -1) || disk=""
  if [ -n "$disk" ]; then
    # Runs as administrator next, so first check that it really comes from Docker Inc.
    if codesign --verify --strict -R='anchor apple generic and certificate leaf[subject.OU] = "9BNSXJN65R"' "$disk/Docker.app" 2>/dev/null; then
      say "Installing Docker Desktop. This can take a few minutes."
      sudo "$disk/Docker.app/Contents/MacOS/install" --accept-license --user="$(id -un)" && ok=yes
    else
      say "The download is not signed by Docker, so it was not installed."
    fi
    hdiutil detach -quiet "$disk" || hdiutil detach -quiet -force "$disk" || true
  fi
  rm -rf "$tmp"
  [ -n "$ok" ] || fail "Docker Desktop could not be installed. $docker_by_hand"
}

install_docker_linux() {
  local tmp
  if grep -qi microsoft /proc/version 2>/dev/null; then
    fail "This is Linux inside Windows. Run the Windows installer in PowerShell instead, or install Docker Desktop on Windows and run this again."
  fi
  say "Docker is needed and is not installed. This can install it now with Docker's own script (https://get.docker.com)."
  say "  It may ask for your password."
  say "  It also lets your account use Docker, which gives that account full control of this computer."
  ask "Install Docker?" || fail "Docker is not installed. See https://docs.docker.com/engine/install/ and run this again."
  tmp=$(mktemp -d)
  if ! curl -fsSL --retry 3 -o "$tmp/get-docker.sh" https://get.docker.com; then
    rm -rf "$tmp"; fail "Docker could not be downloaded. Check your internet connection and run this again."
  fi
  as_root sh "$tmp/get-docker.sh" </dev/null || { rm -rf "$tmp"; fail "Docker could not be installed. See https://docs.docker.com/engine/install/ and run this again."; }
  rm -rf "$tmp"
  [ "$(id -u)" = 0 ] || as_root usermod -aG docker "$(id -un)"
}

# After being allowed to use Docker, Linux normally wants a new login. This does without.
use_new_docker_group() {
  [ "$(uname -s)" = Linux ] && [ -z "${SAGITRA_REGROUPED:-}" ] && command -v sg >/dev/null 2>&1 || return 0
  case " $(id -nG) " in *" docker "*) return 0 ;; esac
  case " $(id -nG "$(id -un)") " in *" docker "*) ;; *) return 0 ;; esac
  export SAGITRA_REGROUPED=1
  exec sg docker -c "$(printf '%q ' bash "$PWD/sagitra.sh" "${all_args[@]}")"
}

start_docker() {
  if [ "$(uname -s)" = Darwin ]; then
    [ -d /Applications/Docker.app ] || return 0
    say "Starting Docker Desktop. The first time can take a few minutes. If it shows a window, you can skip signing in."
    open -g -a /Applications/Docker.app || return 0
    for _ in $(seq 1 100); do
      docker info >/dev/null 2>&1 && return 0
      sleep 3
    done
  elif ! docker info 2>&1 | grep -qi 'permission denied'; then
    say "Starting Docker."
    if [ -d /run/systemd/system ]; then as_root systemctl enable --now docker; else as_root service docker start; fi || true
    for _ in $(seq 1 60); do
      docker info >/dev/null 2>&1 && return 0
      sleep 1
    done
  fi
}

# For install and start: gets Docker and starts it if needed.
ready_docker() {
  if ! command -v docker >/dev/null 2>&1; then
    case "$(uname -s)" in
      Darwin) install_docker_mac ;;
      Linux)  install_docker_linux ;;
    esac
    hash -r
  fi
  use_new_docker_group
  docker info >/dev/null 2>&1 || start_docker
  need_docker
}

need_docker() {
  command -v docker >/dev/null 2>&1 || fail "Docker is not installed. $docker_by_hand"
  use_new_docker_group
  local problem
  if ! problem=$(docker info 2>&1); then
    case "$problem" in *"ermission denied"*)
      fail "Your account may not use Docker. Run: sudo usermod -aG docker $(id -un)   Then log out, log in, and run this again." ;;
    esac
    fail "Docker is installed but not running. Start Docker, wait until it says it is running, then run this again."
  fi
  docker compose version >/dev/null 2>&1 || fail "This needs Docker Compose v2. Update Docker."
}

need_install() { [ -f .env ] || fail "Sagitra is not installed yet. Run ./install.sh first."; }

port_free() { ! (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

# Sandboxes are started by Sagitra, not by compose, so compose does not remove them.
remove_sandboxes() {
  docker ps -aq --filter name=sagitra-local-sbx- | xargs -n 20 docker rm -f >/dev/null 2>&1 || true
  docker network ls -q --filter name=sagitra-local-sbx-net- | while read -r net; do
    # A stopped container that still belongs to a removed network cannot start again.
    for name in gate orchestrator; do
      docker network disconnect -f "$net" "sagitra-local-$name-1" >/dev/null 2>&1 || true
    done
    docker network rm -f "$net" >/dev/null 2>&1 || true
  done
}

remove_sandbox_volumes() {
  docker volume ls -q --filter name=sagitra-local-sbx- | xargs -n 20 docker volume rm -f >/dev/null 2>&1 || true
}

# Adds a password the settings file does not have yet (installs from before a feature).
ensure_secret() { [ -n "$(setting "$1")" ] || printf '%s=%s\n' "$1" "$(random_hex)" >> .env; }

random_hex() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }

wait_until_ready() {
  printf 'Starting'
  for _ in $(seq 1 90); do
    if curl -fsS -m 3 "$(url)/health" >/dev/null 2>&1 && curl -fsS -m 3 -o /dev/null "$(url)/settings" 2>/dev/null; then
      printf ' ready.\n'
      return
    fi
    # Restarting again and again means it crashes on start. Waiting will not help.
    if [ "$(docker inspect -f '{{.RestartCount}}' sagitra-local-backend-1 2>/dev/null || echo 0)" -ge 3 ]; then break; fi
    printf '.'
    sleep 2
  done
  printf '\n'
  docker compose ps
  fail "Sagitra did not start. Run 'local/sagitra.sh logs' to see why."
}

open_browser() {
  if command -v open >/dev/null 2>&1; then open "$(url)"
  elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$(url)" >/dev/null 2>&1 || true
  fi
  say "Sagitra is at $(url)"
}

# Without --interactive=false it reads the answers meant for our own questions.
# Docker refuses to start a container whose network is gone, for example after
# `docker network prune`. Making the containers again fixes that; the data is in volumes.
bring_up() {
  docker compose up -d --remove-orphans || docker compose up -d --remove-orphans --force-recreate
}

build() { docker compose --profile build build; }

run_backup_tool() { docker compose run --rm -T --interactive=false backup "$@"; }

backups_folder() { mkdir -p backups && chmod 700 backups; }

backup_to() {
  backups_folder
  # Code projects live in their sandboxes until they are saved.
  if [ -n "$(docker compose ps -q --status running orchestrator)" ]; then
    docker compose exec -T orchestrator python -m app.snapshot_all </dev/null || fail "Could not save the running code projects. Nothing was changed."
  fi
  # The app is stopped so the database and the files are from the same moment.
  docker compose stop backend >/dev/null 2>&1
  local ok=0
  run_backup_tool save "$1" || ok=$?
  docker compose start backend >/dev/null 2>&1 || true
  [ "$ok" = 0 ] || fail "The backup failed. Nothing was changed."
  say "Saved local/backups/$1"
}

cmd_install() {
  local with_ollama=""
  [ "${1:-}" = "--with-ollama" ] && with_ollama=yes
  ready_docker

  local memory_gb
  memory_gb=$(( $(docker info --format '{{.MemTotal}}') / 1000000000 ))
  [ "$memory_gb" -ge 6 ] || say "Warning: Docker may use only ${memory_gb} GB of memory. Give it 6 GB or more in Docker Desktop, under Settings, Resources."

  if [ ! -f .env ]; then
    # These passwords are baked into the data. New ones would lock the old data out.
    if docker volume inspect sagitra-local_db >/dev/null 2>&1; then
      fail "Found Sagitra data from an earlier install, but its settings file (local/.env) is gone. Put that file back. If you do not need the old data, run: local/sagitra.sh uninstall --delete-data"
    fi
    local port=""
    for p in 4680 4681 4682 4683 4684 4685 4686 4687 4688 4689; do
      if port_free "$p"; then port=$p; break; fi
    done
    [ -n "$port" ] || fail "Ports 4680 to 4689 are all in use."
    (
      umask 077
      cat > .env <<ENV
# Written by the installer. Keep this file: your data cannot be opened without it.
SAGITRA_PORT=$port
POSTGRES_PASSWORD=$(random_hex)
JWT_SECRET=$(random_hex)
ENV
    )
  fi
  if [ -n "$with_ollama" ] && [ -z "$(setting COMPOSE_PROFILES)" ]; then
    printf 'COMPOSE_PROFILES=ollama\nOLLAMA_URL=http://ollama:11434\n' >> .env
  fi

  ensure_secret ORCHESTRATOR_TOKEN
  ensure_secret SANDBOX_TOKEN_SECRET

  say "Building Sagitra. The first time downloads about 5 GB and can take 15 to 30 minutes."
  build || fail "The build failed. Check your internet connection and free disk space, then run this again."
  bring_up
  wait_until_ready
  open_browser
}

cmd_stop() {
  if [ -n "$(docker compose ps -q --status running orchestrator)" ]; then
    docker compose exec -T orchestrator python -m app.snapshot_all </dev/null || say "Carrying on. The work itself is still in Docker."
  fi
  docker compose stop
  remove_sandboxes
}

cmd_update() {
  need_docker; need_install
  command -v git >/dev/null 2>&1 && git rev-parse --git-dir >/dev/null 2>&1 || fail "This copy was not made with git clone, so it cannot update itself. Download the new version over it, then run ./install.sh"
  docker compose up -d db >/dev/null
  backup_to "before-update-$(date +%Y%m%d-%H%M%S).tar.gz"
  git pull --ff-only || fail "Could not get the new version. Sagitra is unchanged and still running."
  ensure_secret ORCHESTRATOR_TOKEN
  ensure_secret SANDBOX_TOKEN_SECRET
  build || fail "The new version did not build. The old one is still running."
  bring_up
  wait_until_ready
  say "Updated."
}

cmd_restore() {
  need_docker; need_install
  [ -n "${1:-}" ] || fail "Say which backup: local/sagitra.sh restore FILE"
  local name; name=$(basename "$1")
  backups_folder
  if [ ! -f "backups/$name" ]; then
    [ -f "$1" ] || fail "No such file: $1"
    cp "$1" "backups/$name"
  fi
  docker compose up -d db >/dev/null
  run_backup_tool check "$name" || fail "That file cannot be restored. Nothing was changed."
  printf 'This replaces all current projects with %s. Type yes to go on: ' "$name"
  local answer; read -r answer || answer=""
  [ "$answer" = yes ] || fail "Cancelled. Nothing was changed."
  backup_to "before-restore-$(date +%Y%m%d-%H%M%S).tar.gz"
  docker compose stop backend orchestrator >/dev/null 2>&1
  # Their folders would win over the restored ones.
  remove_sandboxes
  remove_sandbox_volumes
  run_backup_tool restore "$name" || fail "The restore did not finish. Your previous data is in local/backups/before-restore-*.tar.gz; restore that file."
  bring_up
  wait_until_ready
  say "Restored $name. API keys are never in backups, so check Settings."
}

remove_images() {
  for name in backend web orchestrator sandbox voice; do
    docker image rm "sagitra-local-$name:latest" >/dev/null 2>&1 || true
  done
}

cmd_uninstall() {
  need_docker
  if [ "${1:-}" != "--delete-data" ]; then
    need_install
    docker compose stop orchestrator >/dev/null 2>&1 || true
    remove_sandboxes
    docker compose --profile ollama --profile tools down --remove-orphans
    remove_images
    say "Removed. Your projects are still stored in Docker. Run ./install.sh to use them again."
    return
  fi
  printf 'This permanently deletes every project, the database and your saved keys.\nBackups in local/backups are kept. Type delete to go on: '
  local answer; read -r answer || answer=""
  [ "$answer" = delete ] || fail "Cancelled. Nothing was deleted."
  # The values are only there because compose will not run without them.
  export SAGITRA_PORT=4680 POSTGRES_PASSWORD=x JWT_SECRET=x ORCHESTRATOR_TOKEN=x SANDBOX_TOKEN_SECRET=x
  docker compose stop orchestrator >/dev/null 2>&1 || true
  remove_sandboxes
  docker compose --profile ollama --profile tools down --volumes --remove-orphans
  remove_sandbox_volumes
  remove_images
  rm -f .env
  say "Everything was deleted."
}

command=${1:-help}
[ $# -gt 0 ] && shift
case "$command" in
  install)   cmd_install "$@" ;;
  start)     need_install; ready_docker; bring_up; wait_until_ready; open_browser ;;
  stop)      need_docker; need_install; cmd_stop ;;
  open)      need_install; open_browser ;;
  status)    need_docker; need_install; docker compose ps; say "Address: $(url)" ;;
  logs)      need_docker; need_install; docker compose logs --tail=200 "$@" ;;
  update)    cmd_update ;;
  backup)    need_docker; need_install; docker compose up -d db >/dev/null; backup_to "sagitra-$(date +%Y%m%d-%H%M%S).tar.gz" ;;
  restore)   cmd_restore "$@" ;;
  uninstall) cmd_uninstall "$@" ;;
  help|-h|--help) usage ;;
  *) usage; exit 2 ;;
esac
