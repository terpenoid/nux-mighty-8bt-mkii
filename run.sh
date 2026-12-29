#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
app=$root/.venv-app
if [[ -L $app || ! -f $app/.mighty-controller || -L $app/.mighty-controller ||
      $(<"$app/.mighty-controller") != "$root" || ! -x $app/bin/nux-gui ]]; then
    echo "Mighty Controller is not installed here. Run ./install.sh first." >&2
    exit 1
fi
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV
export PYTHONNOUSERSITE=1
exec "$app/bin/nux-gui" "$@"
