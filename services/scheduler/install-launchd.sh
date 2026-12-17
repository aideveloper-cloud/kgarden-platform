#!/usr/bin/env bash
# Install (or update) the macOS launch agent that runs kg_bridges.py every minute for this user.
#   services/scheduler/install-launchd.sh            install / update and start
#   services/scheduler/install-launchd.sh remove     stop and remove
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
label=th.co.kgarden.bridges
plist="$HOME/Library/LaunchAgents/$label.plist"
if [ "${1:-}" = remove ]; then
	launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
	rm -f "$plist"
	echo "removed $label"
	exit 0
fi
py=$(command -v python3)
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/.local/state/kgarden/logs"
cat > "$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key><string>$label</string>
	<key>ProgramArguments</key>
	<array><string>$py</string><string>$here/kg_bridges.py</string></array>
	<key>StartInterval</key><integer>60</integer>
	<key>RunAtLoad</key><true/>
	<key>StandardOutPath</key><string>$HOME/.local/state/kgarden/logs/bridges.launchd.log</string>
	<key>StandardErrorPath</key><string>$HOME/.local/state/kgarden/logs/bridges.launchd.log</string>
</dict>
</plist>
PLIST
launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$plist"
echo "installed $label: kg_bridges.py every minute, log ~/.local/state/kgarden/logs/bridges.log"
