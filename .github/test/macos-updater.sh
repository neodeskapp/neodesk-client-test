#!/bin/bash
# The in-app updater of NeoDesk Desktop on macOS (test repo only). A dev
# build (version <x.y.z>-dev.<n>) installed with its background service is
# older than the published release candidate of the same version, so on the
# Beta channel the service's own updater (running as root) must find that
# release on GitHub, check it and swap the app by itself after the service
# starts. With Install updates automatically off it must leave the app alone.
# Env: NEW_DMG (the dev build), NEW_SRC (source checkout of its commit),
# TARGET (the release version Beta should reach), OUT, HERE (this folder),
# MAC_NOTARISED (yes, or auto: check the notarisation of a signed build).
set -u
mkdir -p "$OUT"
RESULTS="$OUT/results.txt"
: > "$RESULTS"
record() { printf '%s\t%s\t%s\n' "$1" "$2" "${3:-}" | tee -a "$RESULTS"; }
check() { local name="$1"; shift; if "$@" >/dev/null 2>&1; then record PASS "$name"; else record FAIL "$name"; fi; }
info() { record INFO "$1" "${2:-}"; }
# The notarised build (MAC_NOTARISED yes, or auto when the build is Developer
# ID signed): the app left in /Applications must still be the Developer ID
# signed, notarised and stapled one of the build's team.
notarised() { # name, installed app or dmg, the build it came from
  local name="$1" target="$2" build="$3" team log
  team="$(bash "$HERE/macos-notarised.sh" team "$build")"
  if [ -z "$team" ]; then
    if [ "${MAC_NOTARISED:-auto}" = yes ]; then
      record FAIL "$name: the new build is Developer ID signed" "$(basename "$build")"
    else
      info "$name: the new build is not Developer ID signed, notarisation not checked" "$(basename "$build")"
    fi
    return 0
  fi
  log="$OUT/notarised-$(printf '%s' "$name" | tr -c 'A-Za-z0-9' '-').txt"
  if bash "$HERE/macos-notarised.sh" check "$target" "$team" > "$log" 2>&1; then
    record PASS "$name: notarised and stapled, team $team"
  else
    record FAIL "$name: notarised and stapled, team $team" "$(grep FAIL "$log" | tr '\n' ' ')"
  fi
}
APP="/Applications/NeoDesk Desktop.app"
BIN="$APP/Contents/MacOS/NeoDesk Desktop"
DAEMON=/Library/LaunchDaemons/sk.neode.neodesk_service.plist
AGENT=/Library/LaunchAgents/sk.neode.neodesk_server.plist
USER_NAME="$(id -un)"
UID_N="$(id -u)"

filled() { # file, app name: what correct_app_name does (src/platform/macos.rs)
  python3 - "$1" "$2" <<'PY'
import sys
s = open(sys.argv[1], encoding="utf-8").read()
s = s.replace("com.carriez.rustdesk", "sk.neode.neodesk").replace("rustdesk", sys.argv[2].lower()).replace("RustDesk", sys.argv[2])
sys.stdout.write(s)
PY
}
# The number of arguments of an install.scpt (on run {a, b, ...}).
nargs() { sed -n 's/^on run {\(.*\)}.*/\1/p' "$1" | tr ',' '\n' | wc -l | tr -d ' '; }
bundle_version() { /usr/libexec/PlistBuddy -c 'Print :CFBundleShortVersionString' "$APP/Contents/Info.plist" 2>/dev/null; }
# Dev build and release candidate have the same bundle version: tell them
# apart by the binary.
bundle_build() { shasum -a 256 "$BIN" 2>/dev/null | cut -c1-16; }
app_version() { sudo -H "$BIN" --version 2>/dev/null | tail -n1; }
restart_service() {
  sudo launchctl kickstart -k system/sk.neode.neodesk_service >/dev/null 2>&1 || true
  sleep 5
  info "service after the restart" "$(sudo launchctl print system/sk.neode.neodesk_service 2>&1 | grep -E 'state =|pid =' | tr -s ' \n' ' ')"
}
# sudo -H: with the person's HOME, a root CLI writes the person's config
# file as root and the agent can no longer read it (see the report of
# the sweep of 1 Dec 2026).
opt() { sudo -H "$BIN" --option "$1" 2>/dev/null | tail -n1; }
set_opt() { sudo -H "$BIN" --option "$1" "$2" >/dev/null 2>&1; }
save_logs() { # stage
  mkdir -p "$OUT/logs-$1"
  sudo cp -R /var/root/Library/Logs/"NeoDesk Desktop" "$OUT/logs-$1/root" 2>/dev/null || true
  cp -R "$HOME/Library/Logs/NeoDesk Desktop" "$OUT/logs-$1/user" 2>/dev/null || true
  sudo cp /var/log/*service.err /var/log/*service.out "$OUT/logs-$1/" 2>/dev/null || true
  sudo chown -R "$USER_NAME" "$OUT/logs-$1" 2>/dev/null || true
}
config_state() { # stage: who owns the config files and which update options they hold
  for dir in "$HOME/Library/Preferences/sk.neode.NeoDesk-Desktop" /var/root/Library/Preferences/sk.neode.NeoDesk-Desktop; do
    info "$1: $dir" "$(sudo ls -la "$dir" 2>&1 | tr '\n' ' ')"
    for f in "$dir/NeoDesk Desktop2.toml"; do
      info "$1: $f options" "$(sudo grep -E '^(update-channel|allow-auto-update|updater-test-marker) ' "$f" 2>&1 | tr '\n' ' ')"
    done
  done
}
update_lines() { sudo grep -rh "root-update" /var/root/Library/Logs/"NeoDesk Desktop" 2>/dev/null | tail -n 30 | tr '\n' ' '; }

# Install the dev build with its service, as the app's install button does.
mnt="$(mktemp -d)"
hdiutil attach -nobrowse -readonly -mountpoint "$mnt" "$NEW_DMG" >/dev/null
ditto "$mnt/NeoDesk Desktop.app" "$APP"
hdiutil detach "$mnt" -force >/dev/null
xattr -cr "$APP" || true
scripts="$NEW_SRC/src/platform/privileges_scripts"
# install.scpt takes the person's settings folder as a fifth argument, as
# the app passes it; without it osascript refuses the call and installs
# nothing.
args=("$USER_NAME" "")
if [ "$(nargs "$scripts/install.scpt")" -ge 5 ]; then
  args+=("$HOME/Library/Preferences/sk.neode.NeoDesk-Desktop")
fi
sudo osascript -e "$(filled "$scripts/install.scpt" "NeoDesk Desktop")" \
  "$(filled "$scripts/daemon.plist" "NeoDesk Desktop")" "$(filled "$scripts/agent.plist" "NeoDesk Desktop")" \
  "${args[@]}" > "$OUT/install.log" 2>&1
info "install exit" "$? $(tr '\n' ' ' < "$OUT/install.log" | head -c 300)"
launchctl bootout "gui/$UID_N/sk.neode.neodesk_server" >/dev/null 2>&1 || true
launchctl load -w "$AGENT" >/dev/null 2>&1 || true
sleep 15
START="$(bundle_build)"
info "installed bundle version / binary / app version" "$(bundle_version) / $START / $(app_version)"
check "the service runs" sh -c "pgrep -fl '$APP/Contents/MacOS/service' | grep -q ."
notarised "the dev build installed with its service" "$APP" "$NEW_DMG"
set_opt updater-test-marker kept

# Beta with Install updates automatically off: no update.
set_opt update-channel beta
set_opt allow-auto-update N
info "channel / auto update" "$(opt update-channel) / $(opt allow-auto-update)"
config_state "before the update"
restart_service
sleep 120
check "Beta with automatic updates off keeps the dev build" test "$(bundle_build)" = "$START"
save_logs off

# Beta, on: the service installs the release candidate by itself.
set_opt allow-auto-update Y
restart_service
updated=0
for _ in $(seq 1 60); do
  if [ "$(bundle_build)" != "$START" ] && [ -n "$(bundle_build)" ]; then updated=1; break; fi
  sleep 10
done
sleep 20
save_logs beta
info "root-update lines" "$(update_lines)"
config_state "after the update"
info "bundle after the wait" "$(bundle_version) / $(bundle_build) / $(app_version)"
check "Beta installs $TARGET by itself" test "$updated" = 1
if [ "$updated" = 1 ]; then
  check "the app reports $TARGET" test "$(app_version)" = "$TARGET"
  check "the service runs after the update" sh -c "pgrep -fl '$APP/Contents/MacOS/service' | grep -q ."
  check "the agent runs after the update" sh -c "pgrep -fl '$APP/Contents/MacOS/NeoDesk Desktop --server' | grep -q ."
  check "the channel stays Beta" test "$(opt update-channel)" = beta
  check "a setting is kept" test "$(opt updater-test-marker)" = kept
  check "no backup bundle is left" test ! -e "$APP.bak"
  # The release it reached may be signed differently from the dev build.
  info "signature after the update" "$(codesign -dvv "$APP" 2>&1 | grep -E '^(Authority|TeamIdentifier|Signature)=' | head -n 3 | tr '\n' ' ')"
  check "the updated app's signature verifies" codesign --verify --deep --strict "$APP"
fi
info "temp folders left" "$(ls -d /tmp/.rustdesk* /tmp/.neodesk* 2>/dev/null | tr '\n' ' ')"

echo "== results"; cat "$RESULTS"
grep -q '^FAIL' "$RESULTS" && exit 1
exit 0
