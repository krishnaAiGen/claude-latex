#!/bin/sh
# Runs inside a container, so Mac, Linux and Windows share one implementation.
#   backup.sh save NAME     write /backups/NAME
#   backup.sh check NAME    make sure NAME can be restored
#   backup.sh restore NAME  replace the database and files with NAME
# API keys are not included: backups tend to get copied to other places.
set -eu

file="/backups/$2"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

unpack() {
  [ -f "$file" ] || { echo "No such backup: $2" >&2; exit 1; }
  tar -xzf "$file" -C "$work"
  pg_restore --list "$work/db.dump" >/dev/null
  [ -d "$work/files/objects" ] || { echo "This is not a Sagitra backup." >&2; exit 1; }
}

case "$1" in
  save)
    pg_dump -d sagitra --format=custom --file="$work/db.dump"
    mkdir "$work/files"
    cp -a /files/. "$work/files/"
    mkdir "$work/code"
    cp -a /code/. "$work/code/"
    # Written beside the final name first, so a full disk leaves no half backup.
    trap 'rm -rf "$work" "$file.partial"' EXIT
    tar -czf "$file.partial" -C "$work" db.dump files code
    mv "$file.partial" "$file"
    ;;
  check)
    unpack "$@"
    ;;
  restore)
    unpack "$@"
    dropdb --force --if-exists sagitra --maintenance-db=postgres
    createdb sagitra --maintenance-db=postgres
    pg_restore --exit-on-error --no-owner -d sagitra "$work/db.dump"
    find /files -mindepth 1 -maxdepth 1 -exec rm -rf {} +
    cp -a "$work/files/." /files/
    find /code -mindepth 1 -maxdepth 1 -exec rm -rf {} +
    # Backups made before code projects existed have no such folder.
    [ ! -d "$work/code" ] || cp -a "$work/code/." /code/
    ;;
  *)
    echo "usage: backup.sh save|check|restore NAME" >&2; exit 2 ;;
esac
