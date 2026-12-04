#!/bin/bash
# The macOS background service (launchd jobs) through the apps' own install
# script, run as root (the runner has passwordless sudo; the app asks for the
# administrator password at this point instead). Steps:
#   1. The old Desktop alone (1.5.0's NeoDesk Client or a release candidate
#      of NeoDesk Desktop): its install.scpt and plists as it fills them.
#   2. NeoDesk Desktop alone (from $NEW_SRC, the commit of the build).
#   3. The update: the old Desktop with its jobs, then NeoDesk Desktop's
#      install with the cleanup of a renamed old bundle, as the install
#      button runs it.
# The old app's name comes from the bundle in OLD_DMG, its version from the
# dmg's file name.
# Env: OLD_DMG, NEW_DMG, OLD_SRC, NEW_SRC (source checkouts), OUT, HERE.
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
DAEMON=/Library/LaunchDaemons/sk.neode.neodesk_service.plist
AGENT=/Library/LaunchAgents/sk.neode.neodesk_server.plist
USER_NAME="$(id -un)"
UID_N="$(id -u)"

install_app() { # dmg, bundle name: replaces a bundle of that name, as the Finder does
  local mnt; mnt="$(mktemp -d)"
  hdiutil attach -nobrowse -readonly -mountpoint "$mnt" "$1" >/dev/null
  sudo rm -rf "/Applications/$2.app"
  ditto "$mnt/$2.app" "/Applications/$2.app"
  hdiutil detach "$mnt" -force >/dev/null
  xattr -cr "/Applications/$2.app" || true
}
# What correct_app_name does to the embedded scripts (src/platform/macos.rs).
filled() { # file, app name
  python3 - "$1" "$2" <<'PY'
import sys
s = open(sys.argv[1], encoding="utf-8").read()
s = s.replace("com.carriez.rustdesk", "sk.neode.neodesk").replace("rustdesk", sys.argv[2].lower()).replace("RustDesk", sys.argv[2])
sys.stdout.write(s)
PY
}
# The app's install: osascript with the filled script and plists, then the
# agent loaded for the person (is_installed_daemon(prompt: true)).
run_install() { # source dir, app name, cleanup text or "-" for a 3-argument script
  local src="$1" app="$2" cleanup="$3" scripts="$1/src/platform/privileges_scripts"
  local script daemon agent
  script="$(filled "$scripts/install.scpt" "$app")"
  daemon="$(filled "$scripts/daemon.plist" "$app")"
  agent="$(filled "$scripts/agent.plist" "$app")"
  local n args=("$USER_NAME")
  n="$(sed -n 's/^on run {\(.*\)}.*/\1/p' "$scripts/install.scpt" | tr ',' '\n' | wc -l | tr -d ' ')"
  if [ "$cleanup" != "-" ]; then
    args+=("$cleanup")
  elif [ "$n" -ge 4 ]; then
    args+=("")
  fi
  # A newer script also takes the person's settings folder, as the app
  # passes it (sk.neode.NeoDesk-Desktop for NeoDesk Desktop)
  if [ "$n" -ge 5 ]; then
    args+=("$HOME/Library/Preferences/sk.neode.${app// /-}")
  fi
  sudo osascript -e "$script" "$daemon" "$agent" "${args[@]}" > "$OUT/install-$app.log" 2>&1
  info "install script of $app exit" "$? $(tr '\n' ' ' < "$OUT/install-$app.log" | head -c 300)"
  launchctl bootout "gui/$UID_N/sk.neode.neodesk_server" >/dev/null 2>&1 || true
  launchctl load -w "$AGENT" >/dev/null 2>&1 || true
  sleep 15
}
state() { # name
  info "$1: daemon plist program" "$(/usr/libexec/PlistBuddy -c 'Print :ProgramArguments' "$DAEMON" 2>&1 | tr '\n' ' ')"
  info "$1: launchctl service" "$(sudo launchctl print system/sk.neode.neodesk_service 2>&1 | grep -E 'state =|pid =|last exit code|program|runs =' | tr -s ' \n' ' ')"
  info "$1: processes" "$(pgrep -fl 'NeoDesk [A-Za-z]*[.]app/Contents/MacOS/' | tr '\n' ';')"
  for log in /var/log/*service.err; do
    [ -f "$log" ] && info "$1: $(basename "$log")" "$(sudo tail -n 5 "$log" | tr '\n' ' ')"
  done
}
uninstall_jobs() {
  sudo launchctl bootout system/sk.neode.neodesk_service >/dev/null 2>&1 || true
  launchctl bootout "gui/$UID_N/sk.neode.neodesk_server" >/dev/null 2>&1 || true
  sudo rm -f "$DAEMON" "$AGENT" /var/log/*service.err /var/log/*service.out
  sudo pkill -f 'NeoDesk [A-Za-z]*[.]app/Contents/MacOS/' 2>/dev/null || true
  sudo rm -rf "/Applications/$OLD_NAME.app" "/Applications/NeoDesk Desktop.app"
  sleep 3
}
service_runs() { # bundle
  pgrep -fl "$1/Contents/MacOS/service" | grep -q .
}

mnt="$(mktemp -d)"
hdiutil attach -nobrowse -readonly -mountpoint "$mnt" "$OLD_DMG" >/dev/null
OLD_NAME="$(basename "$(ls -d "$mnt"/*.app | head -n1)" .app)"
hdiutil detach "$mnt" -force >/dev/null
OLD_VERSION="$(basename "$OLD_DMG" | sed -E 's/^neodesk-(.*)-macos-[^-]*[.]dmg$/\1/')"
RENAMED=no; [ "$OLD_NAME" = "NeoDesk Desktop" ] || RENAMED=yes
info "old Desktop" "$OLD_NAME $OLD_VERSION (renamed by the update: $RENAMED)"

# 1. The old Desktop alone
install_app "$OLD_DMG" "$OLD_NAME"
run_install "$OLD_SRC" "$OLD_NAME" -
state "$OLD_VERSION"
# 1.5.0's daemon plist starts the service through sh -c with the path
# unquoted, so sh stops at the space in "NeoDesk Client.app". That is a bug
# of the release, fixed since; the update below is what counts.
if service_runs "/Applications/$OLD_NAME.app"; then
  record PASS "$OLD_VERSION: the service runs"
elif sudo grep -q '<string>/bin/sh</string>' "$DAEMON"; then
  info "$OLD_VERSION: the service doesn't run" "its plist starts it through sh -c with the unquoted path (bug of 1.5.0)"
else
  record FAIL "$OLD_VERSION: the service runs"
fi
check "$OLD_VERSION: the agent (--server) runs" sh -c "pgrep -fl '$OLD_NAME.app/Contents/MacOS/$OLD_NAME --server' | grep -q ."
uninstall_jobs

# 2. NeoDesk Desktop alone
install_app "$NEW_DMG" "NeoDesk Desktop"
run_install "$NEW_SRC" "NeoDesk Desktop" ""
state "NeoDesk Desktop"
check "NeoDesk Desktop: the service runs" service_runs "/Applications/NeoDesk Desktop.app"
check "NeoDesk Desktop: the agent (--server) runs" sh -c "pgrep -fl 'NeoDesk Desktop.app/Contents/MacOS/NeoDesk Desktop --server' | grep -q ."
uninstall_jobs

# 3. The update: the old Desktop with its jobs, then NeoDesk Desktop's
#    install with the cleanup text renamed_bundle.rs makes for this case
#    (none when the name stays).
install_app "$OLD_DMG" "$OLD_NAME"
run_install "$OLD_SRC" "$OLD_NAME" -
install_app "$NEW_DMG" "NeoDesk Desktop"
CLEANUP=""
if [ "$RENAMED" = yes ]; then
cat > "$RUNNER_TEMP/cleanup.rs" <<RS
#[path = "$NEW_SRC/src/platform/macos/renamed_bundle.rs"]
#[allow(dead_code)]
mod renamed_bundle;
fn main() {
    let started = Some("/Applications/$OLD_NAME.app");
    let bundles = renamed_bundle::renamed_bundles("NeoDesk Desktop", Some("$OLD_NAME"), started);
    print!("{}", renamed_bundle::root_cleanup_script(&bundles, "sk.neode.neodesk"));
}
RS
rustc --edition 2021 -o "$RUNNER_TEMP/cleanup" "$RUNNER_TEMP/cleanup.rs" > "$OUT/cleanup-build.log" 2>&1
CLEANUP="$("$RUNNER_TEMP/cleanup")"
fi
info "cleanup text" "$CLEANUP"
run_install "$NEW_SRC" "NeoDesk Desktop" "$CLEANUP"
state "update"
check "update: the plists start NeoDesk Desktop.app" sh -c "grep -q 'NeoDesk Desktop.app' '$DAEMON' && grep -q 'NeoDesk Desktop.app' '$AGENT'"
if [ "$RENAMED" = yes ]; then
  check "update: the plists don't start $OLD_NAME.app" sh -c "! grep -q '$OLD_NAME.app' '$DAEMON' '$AGENT'"
  check "update: the old bundle is removed" test ! -e "/Applications/$OLD_NAME.app"
  check "update: no process of the old bundle runs" sh -c "! pgrep -fl '$OLD_NAME.app/Contents/MacOS/' | grep -q ."
fi
check "update: the service runs from NeoDesk Desktop.app" service_runs "/Applications/NeoDesk Desktop.app"
check "update: the agent runs from NeoDesk Desktop.app" sh -c "pgrep -fl 'NeoDesk Desktop.app/Contents/MacOS/NeoDesk Desktop --server' | grep -q ."
notarised "update: NeoDesk Desktop.app" "/Applications/NeoDesk Desktop.app" "$NEW_DMG"
uninstall_jobs

echo "== results"; cat "$RESULTS"
grep -q '^FAIL' "$RESULTS" && exit 1
exit 0
