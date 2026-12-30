#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
exec 9<"$root"
flock -n 9 || { echo "Another installation is in progress." >&2; exit 1; }
exec python3 -I -B "$root/tools/desktop_integration.py" "$@"
