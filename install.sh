#!/usr/bin/env bash
set -euo pipefail
die() { echo "Error: $*" >&2; exit 1; }
[[ $(uname -s) == Linux ]] || die "Linux is required."
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
args=("$@")
python=python3
while (($#)); do
    if [[ $1 == --python ]]; then
        [[ $# -ge 2 && -n $2 ]] || die "Supply a Python executable."
        python=$2
        shift
    fi
    shift
done
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV PIP_TARGET PIP_PREFIX PIP_USER
export PYTHONNOUSERSITE=1 PIP_CONFIG_FILE=/dev/null
exec 9<"$root"
flock -n 9 || die "Check util-linux (flock) or wait for another installation to finish."
python=$("$python" -I -B -S -c 'import sys; assert sys.version_info >= (3,10); print(sys._base_executable)' 2>/dev/null) ||
    die "Python 3.10+ required. Try --python /usr/bin/python3."
exec "$python" -I -B -u "$root/tools/installer.py" "${args[@]}"
