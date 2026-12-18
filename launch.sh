#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
base=http://127.0.0.1:8765
ready() {
    curl --noproxy '*' -fsS --max-time 2 "$base/api/state" >/dev/null 2>&1
}
if ! ready && ! systemctl --user is-active --quiet jellyfin-transcodes-lab; then
    ./start-lab.sh
fi
for attempt in {1..120}; do
    if ready; then
        echo "$base/#dashboard"
        if [[ ${1:-} != --no-open ]]; then
            xdg-open "$base/#dashboard"
        fi
        exit 0
    fi
    sleep 0.5
done
echo 'Dashboard unavailable. Check systemctl --user status jellyfin-transcodes-lab' >&2
exit 1
