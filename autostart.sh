#!/usr/bin/env bash
# Start the app automatically when you log in to your Mac.
#   ./autostart.sh on         turn it on (from your next login)
#   ./autostart.sh on --now   turn it on and start it now too
#   ./autostart.sh off        turn it off
#   ./autostart.sh status     is it on? is the app running?
#
# macOS doesn't let background programs read files on your Desktop, so at login a Terminal window opens and runs
# the app (Terminal is allowed to, once you've said yes to its Desktop prompt). Minimize that window; closing it
# stops the app.
set -euo pipefail
cd "$(dirname "$0")"
ROOT="$(pwd)"
LABEL="local.jobapplications.app"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
SUPPORT="$HOME/Library/Application Support/JobApplications"
STARTER="$SUPPORT/Start Job Applications.command"
DOMAIN="gui/$(id -u)"

xml() { sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g' <<<"$1"; }

case "${1:-status}" in
  on)
    mkdir -p "$SUPPORT" "$HOME/Library/LaunchAgents"
    # Give it the folders where uv, npm and node live (a login item starts with a bare PATH).
    TOOL_PATH="/usr/bin:/bin:/usr/sbin:/sbin"
    for t in uv npm node; do
      d="$(dirname "$(command -v "$t")")" || { echo "Can't find $t"; exit 1; }
      [[ ":$TOOL_PATH:" == *":$d:"* ]] || TOOL_PATH="$d:$TOOL_PATH"
    done
    {
      echo '#!/bin/bash'
      echo "# Opened in Terminal at login by $PLIST (./autostart.sh)."
      echo '# Keep this window open (minimize it): closing it stops the app.'
      echo "printf '\\033]0;Job Applications (keep open)\\007'"
      printf 'export PATH=%q JOBAPP_NO_BROWSER=1\n' "$TOOL_PATH"
      printf 'cd %q || exit 1\n' "$ROOT"
      # Close windows left over from earlier runs ("[Process completed]" after a restart). Only windows with
      # nothing running are closed, so this one (and a running app) never is.
      echo '(sleep 3; osascript -e '"'"'tell application "Terminal" to close (every window whose name contains "Job Applications (keep open)" and busy of selected tab is false)'"'"') >/dev/null 2>&1 &'
      echo 'exec ./run.sh'
    } >"$STARTER"
    chmod +x "$STARTER"
    cat >"$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array><string>/usr/bin/open</string><string>-a</string><string>Terminal</string><string>$(xml "$STARTER")</string></array>
  <key>RunAtLoad</key><true/>
</dict>
</plist>
EOF
    plutil -lint "$PLIST" >/dev/null
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    if [[ "${2:-}" == "--now" ]]; then
      launchctl bootstrap "$DOMAIN" "$PLIST"  # opens the Terminal window now as well
    fi
    echo "On: when you log in, a Terminal window opens and starts the app. Dashboard: http://localhost:8000"
    ;;
  off)
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    rm -f "$PLIST" "$STARTER"
    echo "Off: the app no longer starts at login. Run ./run.sh to use it."
    ;;
  status)
    if [[ -f "$PLIST" ]]; then echo "Start at login: on"; else echo "Start at login: off"; fi
    if curl -fsS -m 2 http://127.0.0.1:8000/api/assist/ping >/dev/null 2>&1; then
      echo "App: running at http://localhost:8000"
    else
      echo "App: not running"
    fi
    ;;
  *) echo "Usage: ./autostart.sh on [--now] | off | status"; exit 1 ;;
esac
