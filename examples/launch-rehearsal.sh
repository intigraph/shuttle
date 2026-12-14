#!/bin/sh
# Arguments are operator-reviewed local paths and identities.
set -eu
if [ "$#" -ne 6 ]; then
    echo "usage: $0 RUN AGENT SPEC SHA256 DISPOSABLE_LAB STATE_DIR" >&2
    exit 2
fi
lab=$(realpath -e -- "$5")
state=$(realpath -e -- "$6")
for dir in "$lab" "$state"; do
    case "$dir" in /|*[!a-zA-Z0-9_./-]*) exit 2 ;; esac
    test -d "$dir"
done
exec systemd-run --user --collect --property=Type=exec \
    --property=MemoryMax=16G --property=MemorySwapMax=0 \
    --property=PrivateNetwork=yes --property=ProtectSystem=strict \
    --property="ReadWritePaths=$lab $state" --property=NoNewPrivileges=yes \
    --setenv="SHUTTLE_STATE_DIR=$state" \
    "$(command -v shuttle)" --require-existing-keys tick "$1" --agent "$2" \
    --spec "$(realpath -e -- "$3")" --sha256 "$4"
