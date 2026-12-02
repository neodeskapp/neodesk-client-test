#!/bin/bash
# The lock of the settings on macOS (neodeskapp/neodesk#542): the person's
# server process (the agent the service's install loads) holds it at its
# main IPC. A command line run as root still changes locked settings, they
# reach the root service and come back after the agent restarts; the
# person's own processes can't unlock a window, root can.
# Env: NEW_DMG, NEW_SRC (source checkout of the build), OUT.
set -u
mkdir -p "$OUT"
RESULTS="$OUT/results.txt"
: > "$RESULTS"
record() { printf '%s\t%s\t%s\n' "$1" "$2" "${3:-}" | tee -a "$RESULTS"; }
check() { local name="$1"; shift; if "$@" >/dev/null 2>&1; then record PASS "$name"; else record FAIL "$name"; fi; }
info() { record INFO "$1" "${2:-}"; }
APP="/Applications/NeoDesk Desktop.app"
EXE="$APP/Contents/MacOS/NeoDesk Desktop"
DAEMON=/Library/LaunchDaemons/sk.neode.neodesk_service.plist
AGENT=/Library/LaunchAgents/sk.neode.neodesk_server.plist
USER_NAME="$(id -un)"
UID_N="$(id -u)"

# The install, as macos-service.sh runs it
mnt="$(mktemp -d)"
hdiutil attach -nobrowse -readonly -mountpoint "$mnt" "$NEW_DMG" >/dev/null
ditto "$mnt/NeoDesk Desktop.app" "$APP"
hdiutil detach "$mnt" -force >/dev/null
xattr -cr "$APP" || true
filled() {
  python3 - "$1" "NeoDesk Desktop" <<'PY'
import sys
s = open(sys.argv[1], encoding="utf-8").read()
s = s.replace("com.carriez.rustdesk", "sk.neode.neodesk").replace("rustdesk", sys.argv[2].lower()).replace("RustDesk", sys.argv[2])
sys.stdout.write(s)
PY
}
scripts="$NEW_SRC/src/platform/privileges_scripts"
n="$(sed -n 's/^on run {\(.*\)}.*/\1/p' "$scripts/install.scpt" | tr ',' '\n' | wc -l | tr -d ' ')"
args=("$USER_NAME" "")
[ "$n" -ge 5 ] && args+=("$HOME/Library/Preferences/sk.neode.NeoDesk-Desktop")
sudo osascript -e "$(filled "$scripts/install.scpt")" "$(filled "$scripts/daemon.plist")" "$(filled "$scripts/agent.plist")" "${args[@]}" > "$OUT/install.log" 2>&1
info "install exit" "$?"
launchctl bootout "gui/$UID_N/sk.neode.neodesk_server" >/dev/null 2>&1 || true
launchctl load -w "$AGENT" >/dev/null 2>&1 || true
sleep 20
server_pid() { pgrep -f "NeoDesk Desktop.app/Contents/MacOS/NeoDesk Desktop --server" | head -n1; }
check "the service runs" sh -c "pgrep -fl '$APP/Contents/MacOS/service' | grep -q ."
check "the agent (--server) runs" test -n "$(server_pid)"
info "processes" "$(pgrep -fl 'NeoDesk Desktop' | tr '\n' ';')"

# A command line run as root changes a locked setting
out="$(sudo "$EXE" --option enable-keyboard N 2>&1)"
info "sudo --option enable-keyboard N" "exit $? $out"
sleep 3
check "root's --option changes a locked setting" sh -c "[ \"\$(sudo '$EXE' --option enable-keyboard 2>/dev/null | tail -n1)\" = N ]"
out="$(sudo "$EXE" --set-unlock-pin 2468 2>&1)"
check "root's --set-unlock-pin sets the PIN" test "$(printf '%s' "$out" | tail -n1)" = "Done."

# It reached the root service: the agent takes it back after a restart
old="$(server_pid)"
kill "$old" 2>/dev/null
for i in $(seq 1 30); do new="$(server_pid)"; [ -n "$new" ] && [ "$new" != "$old" ] && break; sleep 2; done
sleep 10
info "agent restarted" "$old -> $(server_pid)"
check "after the agent restarts the setting is still set" sh -c "[ \"\$(sudo '$EXE' --option enable-keyboard 2>/dev/null | tail -n1)\" = N ]"

# Unlock: the person's own process can't unlock one, root can
target="$(server_pid)"
"$EXE" --unlock-settings "$target" > "$OUT/unlock-person.log" 2>&1
code=$?
check "the person's --unlock-settings is refused" test "$code" = 1
sudo "$EXE" --unlock-settings "$target" > "$OUT/unlock-root.log" 2>&1
code=$?
check "root's --unlock-settings unlocks a window" test "$code" = 0

LOGS="$HOME/Library/Logs/NeoDesk Desktop"
cp -R "$LOGS" "$OUT/user-logs" 2>/dev/null || true
grep -rh "Refused\|Unlocked the settings" "$LOGS" 2>/dev/null | tail -n 5 | while read -r line; do info "log" "$line"; done
sudo launchctl bootout system/sk.neode.neodesk_service >/dev/null 2>&1 || true
launchctl bootout "gui/$UID_N/sk.neode.neodesk_server" >/dev/null 2>&1 || true

echo "== results"; cat "$RESULTS"
grep -q '^FAIL' "$RESULTS" && exit 1
exit 0
