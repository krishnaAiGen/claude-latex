#!/usr/bin/env bash
# Run Sagitra privately on this computer. See local/README.md
exec bash "$(dirname "$0")/local/sagitra.sh" install "$@"
