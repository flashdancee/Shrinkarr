#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "$0")"
exec systemd-run --user --collect --unit=jellyfin-transcodes-lab \
  --description="Shrinkarr local lab" --property=Restart=on-failure \
  --property=RestartSec=5s --property=UMask=0077 --working-directory="$PWD" "$PWD/run.sh"
