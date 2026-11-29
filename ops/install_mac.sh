#!/bin/bash
# Installs the launchd agents for RUGSTAT on the Mac mini (run from the repo folder).
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$DIR/data/logs" ~/Library/LaunchAgents
for f in com.rugstat.run-all com.rugstat.maintenance; do
  sed "s#__RUGSTAT_DIR__#$DIR#g" "$DIR/ops/launchd/$f.plist" > ~/Library/LaunchAgents/$f.plist
  launchctl unload ~/Library/LaunchAgents/$f.plist 2>/dev/null || true
  launchctl load ~/Library/LaunchAgents/$f.plist
done
echo "Installed. Dashboard default http://127.0.0.1:8790 (RUGSTAT_DASHBOARD_PORT overrides config). Check: launchctl list | grep rugstat ; tail -f $DIR/data/logs/*.log"
