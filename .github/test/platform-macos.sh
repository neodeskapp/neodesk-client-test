#!/bin/bash
# The first start of NeoDesk Desktop on macOS and the service install as
# the app runs it (platform job). Steps:
#   1. The app from its disk image in /Applications, started as a person
#      would: its window, the permission card, its settings folder and ID.
#   2. The service through the app's install.scpt and plists (filled as
#      correct_app_name does), run as root like macos-service.sh: the
#      settings the root service starts with and the ID afterwards.
# Env: DMG, SRC (source checkout of the build), OUT, HERE.
set -u
mkdir -p "$OUT"
RESULTS="$OUT/results.txt"
: > "$RESULTS"
record() { printf '%s\t%s\t%s\n' "$1" "$2" "${3:-}" | tee -a "$RESULTS"; }
check() { local name="$1"; shift; if "$@" >/dev/null 2>&1; then record PASS "$name"; else record FAIL "$name"; fi; }
info() { record INFO "$1" "${2:-}"; }
APP_NAME="NeoDesk Desktop"
APP="/Applications/$APP_NAME.app"
BIN="$APP/Contents/MacOS/$APP_NAME"
DAEMON=/Library/LaunchDaemons/sk.neode.neodesk_service.plist
AGENT=/Library/LaunchAgents/sk.neode.neodesk_server.plist
USER_NAME="$(id -un)"
UID_N="$(id -u)"
PREFS="$HOME/Library/Preferences"

shot() { # name
  screencapture -x "$OUT/$1.png" 2>/dev/null || true
  local id
  id="$(swift "$HERE/windows.swift" neodesk 2>/dev/null | awk -F'\t' '$5 == "layer=0" {print $1; exit}')"
  if [ -n "$id" ]; then screencapture -x -o -l "$id" "$OUT/$1-window.png" 2>/dev/null || true; fi
}
# The ID in a settings file as stored (enc_id has a random nonce, so it
# changes only when the file is written), without printing anything else
id_in() { # toml
  sudo grep -E '^(enc_id|id) *=' "$1" 2>/dev/null | head -n1 | sed -E "s/^[a-z_]+ *= *//; s/[\"']//g"
}
filled() { # file
  python3 - "$1" "$APP_NAME" <<'PY'
import sys
s = open(sys.argv[1], encoding="utf-8").read()
s = s.replace("com.carriez.rustdesk", "sk.neode.neodesk").replace("rustdesk", sys.argv[2].lower()).replace("RustDesk", sys.argv[2])
sys.stdout.write(s)
PY
}

# 1. First start
mnt="$(mktemp -d)"
hdiutil attach -nobrowse -readonly -mountpoint "$mnt" "$DMG" >/dev/null
ditto "$mnt/$APP_NAME.app" "$APP"
hdiutil detach "$mnt" -force >/dev/null
xattr -cr "$APP" || true
open -a "$APP"
sleep 30
shot first-start
info "processes" "$(pgrep -fl "$APP_NAME.app/Contents/MacOS/" | tr '\n' ';')"
info "settings folders" "$(ls "$PREFS" | grep -i neode | tr '\n' ';')"
user_dir="$(find "$PREFS" -maxdepth 1 -type d -name 'sk.neode.*' | head -n1)"
user_toml="$user_dir/$APP_NAME.toml"
check "first start: the settings file is $user_toml" test -f "$user_toml"
user_id="$(id_in "$user_toml")"
info "first start: ID" "$user_id"
cli_id="$("$BIN" --get-id 2>/dev/null | tail -n1)"
info "first start: --get-id" "$cli_id"
logs="$HOME/Library/Logs/$APP_NAME"
info "first start: errors in the log" "$(grep -rhi -E 'panick|\[ERROR\]| ERROR ' "$logs" 2>/dev/null | head -n 20 | cut -c1-300 | tr '\n' ';')"

# 2. The service, as the app's install button runs it (the person's
#    settings exist now). A setting of the person's that the install
#    copies to root's folder before the service starts:
config2="$user_dir/${APP_NAME}2.toml"
python3 - "$config2" <<'PY'
import re, sys
path = sys.argv[1]
try:
    text = open(path, encoding="utf-8").read()
except FileNotFoundError:
    text = ""
line = "enable-lan-discovery = 'N'\n"
if re.search(r"^\[options\]\s*$", text, re.M):
    text = re.sub(r"^\[options\]\s*$\n?", "[options]\n" + line, text, count=1, flags=re.M)
else:
    text = text.rstrip("\n") + "\n\n[options]\n" + line
open(path, "w", encoding="utf-8").write(text)
PY
script="$(filled "$SRC/src/platform/privileges_scripts/install.scpt")"
daemon="$(filled "$SRC/src/platform/privileges_scripts/daemon.plist")"
agent="$(filled "$SRC/src/platform/privileges_scripts/agent.plist")"
# install.scpt with the prefs folder as the app passes it, where it takes one
nargs="$(sed -n 's/^on run {\(.*\)}.*/\1/p' "$SRC/src/platform/privileges_scripts/install.scpt" | tr ',' '\n' | wc -l | tr -d ' ')"
if [ "$nargs" -ge 5 ]; then
  sudo osascript -e "$script" "$daemon" "$agent" "$USER_NAME" "" "$user_dir" > "$OUT/install.log" 2>&1
else
  sudo osascript -e "$script" "$daemon" "$agent" "$USER_NAME" "" > "$OUT/install.log" 2>&1
fi
info "install script exit" "$? $(tr '\n' ' ' < "$OUT/install.log" | head -c 300)"
root_config2="/var/root/Library/Preferences/$(basename "$user_dir")/${APP_NAME}2.toml"
check "service: the install copied the person's settings to root's" sudo grep -q "^enable-lan-discovery = 'N'" "$root_config2"
launchctl bootout "gui/$UID_N/sk.neode.neodesk_server" >/dev/null 2>&1 || true
launchctl load -w "$AGENT" >/dev/null 2>&1 || true
sleep 30
info "root settings folders" "$(sudo ls /var/root/Library/Preferences 2>&1 | grep -i neode | tr '\n' ';')"
root_toml="/var/root/Library/Preferences/$(basename "$user_dir")/$APP_NAME.toml"
check "service: root's settings file is $root_toml" sudo test -f "$root_toml"
root_id="$(id_in "$root_toml")"
after_id="$(id_in "$user_toml")"
info "service: --get-id now" "$("$BIN" --get-id 2>/dev/null | tail -n1)"
info "service: the person's ID now" "$after_id"
check "service: the person's ID stays" test -n "$user_id" -a "$after_id" = "$user_id"
info "service processes" "$(pgrep -fl "$APP_NAME.app/Contents/MacOS/" | tr '\n' ';')"
for log in /var/log/*service.err; do
  [ -f "$log" ] && info "$(basename "$log")" "$(sudo tail -n 5 "$log" | tr '\n' ' ')"
done
info "root log errors" "$(sudo grep -rhi -E 'panick|\[ERROR\]' "/var/root/Library/Logs/$APP_NAME" 2>/dev/null | head -n 20 | cut -c1-300 | tr '\n' ';')"
shot after-service

# 2b. An administrator's sudo neodesk --option: sudo keeps the person's
#     HOME, so the root command line stores the person's settings files.
#     They stay the person's, and the setting survives the agent's restart.
sudo "$BIN" --option update-channel beta > "$OUT/sudo-option.log" 2>&1
info "sudo --option exit" "$? $(tr '\n' ' ' < "$OUT/sudo-option.log" | head -c 200)"
sleep 5
info "sudo --option: the person's settings files" "$(ls -l "$user_dir" 2>&1 | tail -n +2 | awk '{print $1, $3, $NF}' | tr '\n' ';')"
check "sudo --option: the person's settings files stay theirs" test -z "$(find "$user_dir" -maxdepth 1 -type f ! -user "$USER_NAME" 2>/dev/null)"
launchctl bootout "gui/$UID_N/sk.neode.neodesk_server" >/dev/null 2>&1 || true
sleep 3
launchctl load -w "$AGENT" >/dev/null 2>&1 || true
sleep 20
info "sudo --option: update-channel after the agent's restart" "person: $(grep -h update-channel "$user_dir/${APP_NAME}2.toml" 2>&1) root: $(sudo grep -h update-channel "/var/root/Library/Preferences/$(basename "$user_dir")/${APP_NAME}2.toml" 2>&1)"
check "sudo --option: the setting survives the agent's restart" sh -c "grep -q \"^update-channel = 'beta'\" \"$user_dir/${APP_NAME}2.toml\" && test \"\$(sudo -H \"$BIN\" --option update-channel 2>/dev/null | tail -n1)\" = beta"

# 3. Home with a server set (none answers): the permission cards the
#    runner's Mac shows, as root sets options for the person's server
pkill -f "$APP_NAME.app/Contents/MacOS/$APP_NAME\$" || true
launchctl bootout "gui/$UID_N/sk.neode.neodesk_server" >/dev/null 2>&1 || true
sleep 3
config2="$user_dir/${APP_NAME}2.toml"
python3 - "$config2" <<'PY'
import re, sys
path = sys.argv[1]
try:
    text = open(path, encoding="utf-8").read()
except FileNotFoundError:
    text = ""
line = "custom-rendezvous-server = '127.0.0.1:9'\n"
if re.search(r"^\[options\]\s*$", text, re.M):
    text = re.sub(r"^\[options\]\s*$\n?", "[options]\n" + line, text, count=1, flags=re.M)
else:
    text = text.rstrip("\n") + "\n\n[options]\n" + line
open(path, "w", encoding="utf-8").write(text)
PY
info "server option in the settings" "$(grep -c custom-rendezvous-server "$config2")"
launchctl load -w "$AGENT" >/dev/null 2>&1 || true
sleep 10
open -a "$APP"
sleep 25
shot home
# 4. With screen recording and accessibility allowed (the runner's TCC
#    database takes them), the card that comes next: input monitoring
pkill -f "$APP_NAME.app/Contents/MacOS/$APP_NAME\$" || true
bundle_id="$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$APP/Contents/Info.plist")"
now="$(date +%s)"
for service in kTCCServiceScreenCapture kTCCServiceAccessibility; do
  sudo sqlite3 "/Library/Application Support/com.apple.TCC/TCC.db" \
    "INSERT OR REPLACE INTO access VALUES('$service','$bundle_id',0,2,4,1,NULL,NULL,0,'UNUSED',NULL,0,$now,NULL,NULL,'UNUSED',$now);" \
    > "$OUT/tcc-$service.log" 2>&1
  info "allowed $service for $bundle_id" "$? $(head -c 200 "$OUT/tcc-$service.log")"
done
sleep 3
open -a "$APP"
sleep 25
shot home-permissions-allowed

echo "== results"; cat "$RESULTS"
grep -q '^FAIL' "$RESULTS" && exit 1
exit 0
