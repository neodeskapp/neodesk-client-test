#!/bin/bash
# macOS update test (test repo only). Installs the old released Desktop and
# Companion, joins them to a NeoDesk server on this runner, updates them with
# the new NeoDesk Desktop and NeoDesk Companion builds and checks names,
# bundle ids, processes, ID, key pair and server. The old apps' names come
# from the bundles in the old release files: NeoDesk Client and NeoDesk
# Support Agent (1.5.0, 0.0.12) are renamed by the update, a release
# candidate of NeoDesk Desktop or a NeoDesk Companion is replaced in place.
# Screenshots go to $OUT, the checks to $OUT/results.txt.
#
# Env: ARCH (x86_64|aarch64), LABEL (x64|arm64), OLD (folder with the old
# release files), NEW_DESKTOP (folder with the new dmg), NEW_COMPANION (the
# new Companion's tar.gz), SERVER_BIN, OUT, HERE (this folder).
set -u
mkdir -p "$OUT"
RESULTS="$OUT/results.txt"
: > "$RESULTS"
record() { printf '%s\t%s\t%s\n' "$1" "$2" "${3:-}" | tee -a "$RESULTS"; }
check() { # name, command...
  local name="$1"; shift
  if "$@" >/dev/null 2>&1; then record PASS "$name"; else record FAIL "$name"; fi
}
info() { record INFO "$1" "${2:-}"; }
windows() { swift "$HERE/windows.swift" "$@" 2>/dev/null; }
shots() { # prefix, owner filter
  local prefix="$1" filter="$2" n=0
  screencapture -x "$OUT/$prefix-screen.png" || true
  while IFS=$'\t' read -r id pid owner title layer bounds; do
    [ "$layer" = "layer=0" ] || continue
    n=$((n + 1))
    screencapture -x -o -l "$id" "$OUT/$prefix-window-$n.png" || true
    info "$prefix window $n" "owner=$owner title=$title $bounds"
  done < <(windows "$filter")
}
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
plist() { /usr/libexec/PlistBuddy -c "Print :$2" "$1/Contents/Info.plist" 2>/dev/null; }
config_file() { # app name, file suffix
  find "$HOME/Library/Preferences" -maxdepth 2 -name "$1$2.toml" 2>/dev/null | head -n1
}
toml_value() { grep -E "^$2 = " "$1" 2>/dev/null | head -n1 | sed -E "s/^$2 = '?([^']*)'?$/\1/"; }
# The key pair of a config file as a short hash: "none" for an empty or
# missing key pair, "-" for a file that can't be read. Never the key itself;
# root's file with sudo as the second argument.
key_hash() { # config file, [sudo]
  if [ "${2:-}" = sudo ]; then
    sudo cat "$1" 2>/dev/null | key_hash /dev/stdin
    return
  fi
  python3 -c "$KEY_HASH_PY" "$1"
}
KEY_HASH_PY="$(cat <<'PY'
import hashlib, re, sys
try:
    text = open(sys.argv[1], encoding="utf-8").read()
except OSError:
    print("-")
    sys.exit()
start = re.search(r"^key_pair\s*=\s*", text, re.M)
if not start:
    print("none")
    sys.exit()
depth, end = 0, start.end()
for i in range(start.end(), len(text)):
    if text[i] == "[":
        depth += 1
    elif text[i] == "]":
        depth -= 1
        if depth == 0:
            end = i + 1
            break
numbers = re.findall(r"\d+", text[start.end():end])
print(hashlib.sha256(",".join(numbers).encode()).hexdigest()[:12] if numbers else "none")
PY
)"
set_options() { # config2 file
  python3 - "$1" "$SERVER_HOST" "$KEY" <<'PY'
import sys
path, host, key = sys.argv[1:]
text = open(path, encoding="utf-8").read() if __import__("os").path.exists(path) else ""
lines = [l for l in text.splitlines() if not l.startswith(("custom-rendezvous-server", "key =", "api-server", "rename-test-marker"))]
add = [f"custom-rendezvous-server = '{host}'", f"key = '{key}'", f"api-server = 'http://{host}:21114'", "rename-test-marker = 'kept'"]
if "[options]" in lines:
    i = lines.index("[options]") + 1
    lines[i:i] = add
else:
    lines += ["", "[options]"] + add
open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
PY
}
# A 2FA secret and an unlock PIN in an old app's settings, the way 1.5.0
# stored them; PyNaCl seals the 2FA secret with this computer's key
# (secret_box.py). TWO_FA stays empty when that can't be set up.
NACL="$RUNNER_TEMP/nacl"
secret_box() { "$NACL/bin/python3" "$HERE/secret_box.py" "$@"; }
TWO_FA=""
if python3 -m venv "$NACL" >/dev/null 2>&1 && "$NACL/bin/pip" install -q pynacl >/dev/null 2>&1; then
  TWO_FA="$(secret_box totp 2>/dev/null || true)"
fi
UNLOCK_PIN=2468
plant_secrets() { # config2 file
  python3 - "$1" "$TWO_FA" "$UNLOCK_PIN" <<'PY'
import sys
path, two_fa, pin = sys.argv[1:]
lines = [l for l in open(path, encoding="utf-8").read().splitlines() if not l.startswith(("2fa =", "unlock_pin ="))]
if two_fa:
    if "[options]" not in lines:
        lines += ["", "[options]"]
    lines.insert(lines.index("[options]") + 1, f"2fa = '{two_fa}'")
lines.insert(0, f"unlock_pin = '{pin}'")
open(path, "w", encoding="utf-8").write("\n".join(lines) + "\n")
PY
}
online() { curl -fsS http://127.0.0.1:21114/api/health/detail 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("peers_online", 0))' 2>/dev/null || echo 0; }
wait_online() { # minimum
  for _ in $(seq 1 45); do
    [ "$(online)" -ge "$1" ] && return 0
    sleep 2
  done
  return 1
}
joined() { # id: the server knows the ID and saw it online in the last two minutes
  for _ in $(seq 1 30); do
    peer "$1" | python3 -c '
import datetime, json, sys
d = json.load(sys.stdin)
seen = datetime.datetime.fromisoformat(d["last_online"].replace("Z", "+00:00"))
sys.exit(0 if (datetime.datetime.now(datetime.timezone.utc) - seen).total_seconds() < 120 else 1)' 2>/dev/null && return 0
    sleep 3
  done
  return 1
}
options_of() { grep -E "^(custom-rendezvous-server|key|rename-test-marker) " "$1" 2>/dev/null | tr '\n' ' '; }
peer() { # id -> JSON of the peer
  local token
  token="$(curl -fsS -X POST -H 'Content-Type: application/json' \
    -d "{\"username\":\"admin\",\"password\":\"$ADMIN_PASS\"}" http://127.0.0.1:21114/api/auth/login 2>/dev/null \
    | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("token") or d.get("access_token") or "")' 2>/dev/null)"
  [ -n "$token" ] && curl -fsS -H "Authorization: Bearer $token" "http://127.0.0.1:21114/api/peers/$1" 2>/dev/null
}
about_menu() { # process name, screenshot prefix
  local items
  items="$(osascript -e "tell application \"System Events\" to tell process \"$1\" to get name of every menu item of menu 1 of menu bar item 2 of menu bar 1" 2>&1)"
  info "$1 app menu" "$items"
  check "the app menu offers About $1" sh -c "printf '%s' \"$items\" | grep -q 'About $1'"
  osascript -e "tell application \"System Events\" to tell process \"$1\" to click menu item \"About $1\" of menu 1 of menu bar item 2 of menu bar 1" >/dev/null 2>&1 || true
  sleep 3
  shots "$2-about" "$1"
  osascript -e "tell application \"System Events\" to key code 53" >/dev/null 2>&1 || true
}
quit_app() { osascript -e "quit app \"$1\"" >/dev/null 2>&1 || true; sleep 2; pkill -f "$1.app/Contents/MacOS" 2>/dev/null || true; sleep 1; }
start_app() { open "$1"; sleep 20; }
app_processes() { pgrep -fl "$1.app/Contents/MacOS" 2>/dev/null || true; }

# The server, from the release the console runs today.
ADMIN_PASS="Rename-Test-$(date +%s)"
SERVER_HOST=127.0.0.1
mkdir -p "$RUNNER_TEMP/server"
start_server() { # database name. Desktop and the Companion derive the same ID from
  # the machine, so each gets a server of its own (same key), as on two computers.
  pkill -f "$SERVER_BIN" 2>/dev/null || true; sleep 2
  # Servers since 4.0 start a fresh install in managed enrollment, where a
  # new device waits for approval; these tests join without one.
  (cd "$RUNNER_TEMP/server" && METRICS_PUBLIC=Y ENROLLMENT_MODE=open nohup "$SERVER_BIN" -init-admin-pass "$ADMIN_PASS" \
    -db "./$1.sqlite3" -key-file ./id_ed25519 >> server.log 2>&1 &)
  for _ in $(seq 1 30); do curl -fsS http://127.0.0.1:21114/api/health >/dev/null 2>&1 && break; sleep 1; done
}
start_server desktop
check "server answers /api/health" curl -fsS http://127.0.0.1:21114/api/health
KEY="$(cat "$RUNNER_TEMP/server/id_ed25519.pub" 2>/dev/null | tr -d '\r\n')"
info "server key" "$KEY"

# --- Desktop: the old Desktop (NeoDesk Client 1.5.0 or a NeoDesk Desktop) -> NeoDesk Desktop ---
NEW_APP="/Applications/NeoDesk Desktop.app"
dmg="$(ls "$OLD"/neodesk-*-macos-"$ARCH".dmg | head -n1)"
mnt="$(mktemp -d)"
hdiutil attach -nobrowse -readonly -mountpoint "$mnt" "$dmg" >/dev/null
OLD_NAME="$(basename "$(ls -d "$mnt"/*.app | head -n1)" .app)"
OLD_APP="/Applications/$OLD_NAME.app"
RENAMED=no; [ "$OLD_APP" = "$NEW_APP" ] || RENAMED=yes
info "old Desktop name" "$OLD_NAME (renamed by the update: $RENAMED)"
ditto "$mnt/$OLD_NAME.app" "$OLD_APP"
hdiutil detach "$mnt" -force >/dev/null
xattr -cr "$OLD_APP" || true
check "old Desktop installed as $OLD_NAME.app" test -d "$OLD_APP"
start_app "$OLD_APP"
quit_app "$OLD_NAME"
old2="$(config_file "$OLD_NAME" 2)"
[ -n "$old2" ] || old2="$(dirname "$(config_file "$OLD_NAME" "")")/${OLD_NAME}2.toml"
info "old Desktop config" "$old2"
set_options "$old2"
check "a 2FA secret sealed with this computer's key for the old Desktop" test -n "$TWO_FA"
plant_secrets "$old2"
start_app "$OLD_APP"
OLD_ID="$("$OLD_APP/Contents/MacOS/$OLD_NAME" --get-id 2>/dev/null | tail -n1)"
info "old Desktop ID" "$OLD_ID"
check "old Desktop joins the server" joined "$OLD_ID"
old1="$(config_file "$OLD_NAME" "")"
OLD_KEYPAIR="$(key_hash "$old1")"
shots old-desktop "NeoDesk"
quit_app "$OLD_NAME"

dmg="$(ls "$NEW_DESKTOP"/neodesk-*-"$ARCH".dmg | head -n1)"
info "new Desktop dmg" "$(basename "$dmg")"
mnt="$(mktemp -d)"
hdiutil attach -nobrowse -readonly -mountpoint "$mnt" "$dmg" >/dev/null
info "new dmg holds" "$(ls "$mnt" | tr '\n' ' ')"
check "the new dmg holds NeoDesk Desktop.app" test -d "$mnt/NeoDesk Desktop.app"
# Under the same name the new bundle replaces the old one, as the Finder does.
[ "$RENAMED" = yes ] || rm -rf "$NEW_APP"
ditto "$mnt/NeoDesk Desktop.app" "$NEW_APP"
hdiutil detach "$mnt" -force >/dev/null
xattr -cr "$NEW_APP" || true
start_app "$NEW_APP"
check "bundle id stays sk.neode.neodesk" test "$(plist "$NEW_APP" CFBundleIdentifier)" = "sk.neode.neodesk"
check "bundle name is NeoDesk Desktop" test "$(plist "$NEW_APP" CFBundleName)" = "NeoDesk Desktop"
check "executable is NeoDesk Desktop" test -x "$NEW_APP/Contents/MacOS/NeoDesk Desktop"
info "version" "$(plist "$NEW_APP" CFBundleShortVersionString)"
# Privacy grants follow the code requirement: the bundle id and the signing
# identity. An ad-hoc signature's requirement is its cdhash, which changes
# with every build.
info "old bundle signature" "$(codesign -dv "$OLD_APP" 2>&1 | grep -E 'Identifier|Signature|TeamIdentifier|Authority' | tr '
' ' ')"
info "new bundle signature" "$(codesign -dv "$NEW_APP" 2>&1 | grep -E 'Identifier|Signature|TeamIdentifier|Authority' | tr '
' ' ')"
info "new bundle requirement" "$(codesign -d -r- "$NEW_APP" 2>&1 | tail -n1)"
owners="$(windows "NeoDesk" | cut -f3 | sort -u | tr '\n' ',')"
info "window owners (menu bar names)" "$owners"
check "menu bar name is NeoDesk Desktop" sh -c "printf '%s' '$owners' | grep -q 'NeoDesk Desktop'"
titles="$(windows "NeoDesk Desktop" | cut -f4 | tr '\n' ',')"
info "window titles" "$titles"
NEW_ID="$("$NEW_APP/Contents/MacOS/NeoDesk Desktop" --get-id 2>/dev/null | tail -n1)"
info "new Desktop ID" "$NEW_ID"
check "same ID after the update" test -n "$NEW_ID" -a "$NEW_ID" = "$OLD_ID"
new1="$(config_file "NeoDesk Desktop" "")"
new2="$(config_file "NeoDesk Desktop" 2)"
info "new Desktop config" "$new1 | $new2"
check "the old Desktop has a key pair" test "${#OLD_KEYPAIR}" = 12
check "the config folder was carried over (key pair)" test "$(key_hash "$new1")" = "$OLD_KEYPAIR"
check "same server after the update" grep -q "custom-rendezvous-server = '$SERVER_HOST'" "$new2"
check "same server key after the update" grep -q "$KEY" "$new2"
check "a setting of the old app is kept (rename-test-marker)" grep -q "rename-test-marker = 'kept'" "$new2"
check "NeoDesk Desktop joins the server" joined "$NEW_ID"
info "server's peer record" "$(peer "$NEW_ID" | head -c 400)"
if [ "$RENAMED" = yes ]; then
  info "processes of the old bundle" "$(app_processes "$OLD_NAME" | tr '\n' ';')"
  check "no process of $OLD_NAME.app runs" test -z "$(app_processes "$OLD_NAME")"
  check "the old bundle $OLD_NAME.app is gone" test ! -e "$OLD_APP"
fi
shots new-desktop "NeoDesk"
# The app menu and its About panel, through System Events (needs the
# runner's accessibility grant for osascript).
about_menu "NeoDesk Desktop" new-desktop
quit_app "NeoDesk Desktop"

# --- Desktop with its background service (launchd jobs) installed ---
# The old Desktop with its jobs, then NeoDesk Desktop dragged in. The app's
# own install asks for the administrator password, which a runner can't
# type; the job does as root what that install does for the plists
# (service --write-plists, bootout, bootstrap), then starts the app again,
# which retires a renamed old bundle once no job runs from it.
DAEMON=/Library/LaunchDaemons/sk.neode.neodesk_service.plist
AGENT=/Library/LaunchAgents/sk.neode.neodesk_server.plist
uid="$(id -u)"
jobs_load() {
  sudo launchctl bootout system "$DAEMON" >/dev/null 2>&1 || true
  launchctl bootout "gui/$uid" "$AGENT" >/dev/null 2>&1 || sudo launchctl bootout "gui/$uid" "$AGENT" >/dev/null 2>&1 || true
  sudo launchctl bootstrap system "$DAEMON"
  sudo launchctl bootstrap "gui/$uid" "$AGENT" || true
}
rm -rf "$NEW_APP"
mnt="$(mktemp -d)"
hdiutil attach -nobrowse -readonly -mountpoint "$mnt" "$(ls "$OLD"/neodesk-*-macos-"$ARCH".dmg | head -n1)" >/dev/null
ditto "$mnt/$OLD_NAME.app" "$OLD_APP"
hdiutil detach "$mnt" -force >/dev/null
xattr -cr "$OLD_APP" || true
sudo "$OLD_APP/Contents/MacOS/service" --write-plists > "$OUT/old-write-plists.log" 2>&1
jobs_load
sleep 10
info "plists of the old Desktop" "$(grep -h -o '/Applications/[^<]*' "$DAEMON" "$AGENT" 2>/dev/null | sort -u | tr '\n' ' ')"
check "the old Desktop's jobs run from $OLD_NAME.app" sh -c "pgrep -fl '$OLD_NAME.app/Contents/MacOS' | grep -q ."
# Since 1.6.0 the root service keeps the unlock PIN, and the person's
# processes drop a copy in their own settings without handing it over (the
# PIN 1.5.0 stored there is lost with a release candidate's jobs, #680). On
# such a Mac the PIN was set in the app and lives with root, so it is set
# there through the old Desktop, and the update must keep it.
OLD_VERSION="$(plist "$OLD_APP" CFBundleShortVersionString)"
info "old Desktop version" "$OLD_VERSION"
case "$OLD_VERSION" in
  1.5.*) ;;
  *)
    info "old Desktop: set the unlock PIN" "$(sudo "$OLD_APP/Contents/MacOS/$OLD_NAME" --set-unlock-pin "$UNLOCK_PIN" 2>&1 | tail -n 3 | tr '\n' ' ')"
    old_root2="$RUNNER_TEMP/old-root2.toml"
    for _ in $(seq 1 15); do
      sudo cat "/var/root/Library/Preferences/sk.neode.NeoDesk-Desktop/NeoDesk Desktop2.toml" > "$old_root2" 2>/dev/null || true
      secret_box pin "$old_root2" "$UNLOCK_PIN" && break
      sleep 2
    done
    check "the old Desktop's root service holds the unlock PIN" secret_box pin "$old_root2" "$UNLOCK_PIN"
    rm -f "$old_root2"
    ;;
esac
mnt="$(mktemp -d)"
hdiutil attach -nobrowse -readonly -mountpoint "$mnt" "$(ls "$NEW_DESKTOP"/neodesk-*-"$ARCH".dmg | head -n1)" >/dev/null
[ "$RENAMED" = yes ] || rm -rf "$NEW_APP"
ditto "$mnt/NeoDesk Desktop.app" "$NEW_APP"
hdiutil detach "$mnt" -force >/dev/null
xattr -cr "$NEW_APP" || true
start_app "$NEW_APP"
if [ "$RENAMED" = yes ]; then
  check "with the old Desktop's jobs running, the old bundle stays at the first start" test -d "$OLD_APP"
fi
shots daemon-before-install "NeoDesk"
quit_app "NeoDesk Desktop"
sudo "$NEW_APP/Contents/MacOS/service" --write-plists > "$OUT/new-write-plists.log" 2>&1
jobs_load
sleep 10
info "plists after the install" "$(grep -h -o '/Applications/[^<]*' "$DAEMON" "$AGENT" 2>/dev/null | sort -u | tr '\n' ' ')"
check "the plists start NeoDesk Desktop.app" sh -c "grep -q 'NeoDesk Desktop.app' '$DAEMON' && grep -q 'NeoDesk Desktop.app' '$AGENT'"
if [ "$RENAMED" = yes ]; then
  check "the plists don't start $OLD_NAME.app" sh -c "! grep -q '$OLD_NAME.app' '$DAEMON' '$AGENT'"
fi
start_app "$NEW_APP"
sleep 10
if [ "$RENAMED" = yes ]; then
  check "with the jobs on the new bundle, the old bundle is removed" test ! -e "$OLD_APP"
fi
if [ "$RENAMED" = yes ] && [ -e "$OLD_APP" ]; then
  info "old bundle left: files not the person's" "$(find "$OLD_APP" ! -user "$(id -un)" 2>/dev/null | head -n 10 | tr '\n' ' ')"
  info "old bundle left: its id" "$(plist "$OLD_APP" CFBundleIdentifier) / new $(plist "$NEW_APP" CFBundleIdentifier)"
  info "old bundle left: the app's log" "$(grep -rh -i "bundle\|retire\|stays\|Removed" "$HOME/Library/Logs/NeoDesk Desktop" 2>/dev/null | tail -n 10 | tr '\n' ' ')"
  info "old bundle left: processes" "$(pgrep -fl "$OLD_NAME.app" | tr '\n' ';')"
  info "old bundle left: now" "$(date -u '+%F %T')"
  info "old bundle left: NeoDesk Desktop processes" "$(ps -axo pid,lstart,args | grep 'NeoDesk Desktop.app/Contents/MacOS' | grep -v grep | tr -s ' ' | tr '\n' ';')"
  # The log reaches the file when the app ends
  osascript -e 'quit app "NeoDesk Desktop"' >/dev/null 2>&1 || true
  sleep 8
  info "old bundle left: log lines naming it" "$(grep -rh "$OLD_NAME.app\|retire\|bundle" "$HOME/Library/Logs/NeoDesk Desktop" 2>/dev/null | tail -n 12 | tr '\n' ' ')"
  info "old bundle left: log files" "$(ls -la "$HOME/Library/Logs/NeoDesk Desktop" 2>&1 | tr '\n' ' ')"
  for log in "$HOME/Library/Logs/NeoDesk Desktop"/*.log; do
    info "old bundle left: $(basename "$log")" "$(tr '\n' ' ' < "$log" | cut -c1-3000)"
  done
  start_app "$NEW_APP"
fi
if [ "$RENAMED" = yes ]; then
  check "no process of $OLD_NAME.app runs after the install" test -z "$(app_processes "$OLD_NAME")"
fi
check "the service runs from NeoDesk Desktop.app" sh -c "pgrep -fl 'NeoDesk Desktop.app/Contents/MacOS/service' | grep -q ."
check "NeoDesk Desktop with its service joins the server" joined "$NEW_ID"
new_dmg="$(ls "$NEW_DESKTOP"/neodesk-*-"$ARCH".dmg | head -n1)"
notarised "the new Desktop dmg" "$new_dmg" "$new_dmg"
notarised "Desktop after the update, with its service" "$NEW_APP" "$new_dmg"
# With the jobs running, the root service holds the device's key pair and
# stored password and the person's files no longer do
# (neodeskapp/neodesk#557). The person's settings keep the server through
# that hand-over: 1.5.0's root service never ran, so the new one starts
# without a config (neodeskapp/neodesk#642). A release candidate's root
# service did run, and the update keeps what it holds.
ROOT_PREFS="/var/root/Library/Preferences/sk.neode.NeoDesk-Desktop"
for _ in $(seq 1 30); do [ "$(key_hash "$new1")" = "none" ] && break; sleep 2; done
check "service: the person's file no longer holds the key pair" test "$(key_hash "$new1")" = "none"
check "service: the person's file holds no stored password" test -z "$(toml_value "$new1" password)"
if [ "$RENAMED" = yes ]; then
  check "service: the old name's file no longer holds the key pair" test "$(key_hash "$old1")" = "none"
fi
check "service: the root service holds the key pair the computer had" test "$(key_hash "$ROOT_PREFS/NeoDesk Desktop.toml" sudo)" = "$OLD_KEYPAIR"
check "service: the person's settings keep the server" grep -q "custom-rendezvous-server = '$SERVER_HOST'" "$new2"
check "service: the person's settings keep the server key" grep -q "$KEY" "$new2"
check "service: the root service has the server" sudo grep -q "custom-rendezvous-server = '$SERVER_HOST'" "$ROOT_PREFS/NeoDesk Desktop2.toml"
check "service: a setting of the old app is kept (rename-test-marker)" grep -q "rename-test-marker = 'kept'" "$new2"
# The 2FA secret and the unlock PIN of 1.5.0 go the same way: they leave the
# person's files, and the root service holds them (neodeskapp/neodesk#557,
# neodeskapp/neodesk#680). From a release candidate root keeps the PIN it
# had (set above).
ROOT2="$ROOT_PREFS/NeoDesk Desktop2.toml"
root2_copy="$RUNNER_TEMP/root2.toml"
sudo cat "$ROOT2" > "$root2_copy" 2>/dev/null || true
check "service: the person's settings no longer hold the 2FA secret" sh -c "! grep -qE '^2fa = ' '$new2'"
check "service: the old name's settings no longer hold the 2FA secret" sh -c "! grep -qE '^2fa = ' '$old2'"
check "service: the root service holds the 2FA secret the computer had" secret_box same-2fa "$TWO_FA" "$(grep -E "^2fa = " "$root2_copy" | head -n1 | sed -E "s/^2fa = '(.*)'$/\1/")"
check "service: the person's settings no longer hold the unlock PIN" sh -c "! grep -qE \"^unlock_pin = '.+'\" '$new2'"
check "service: the old name's settings no longer hold the unlock PIN" sh -c "! grep -qE \"^unlock_pin = '.+'\" '$old2'"
check "service: the root service holds the unlock PIN the computer had" secret_box pin "$root2_copy" "$UNLOCK_PIN"
info "service: root's settings hold" "$(grep -oE '^(2fa|unlock_pin) = ' "$root2_copy" | tr '\n' ' ')"
rm -f "$root2_copy"
SERVICE_ID="$("$NEW_APP/Contents/MacOS/NeoDesk Desktop" --get-id 2>/dev/null | tail -n1)"
info "service: ID" "$SERVICE_ID"
check "service: same ID with the service" test -n "$SERVICE_ID" -a "$SERVICE_ID" = "$OLD_ID"
# The tray of the agent (--server): "Stop accepting connections" on macOS
# too, through System Events like the app menu above. The server's
# live_online says whether the computer is registered with it; last_online
# also moves on the app's HTTP calls, which a pause keeps.
live_online() { peer "$1" | python3 -c 'import json,sys; print(str(json.load(sys.stdin).get("live_online")).lower())' 2>/dev/null; }
live_becomes() { # id, true|false: within 90 seconds
  for _ in $(seq 1 30); do [ "$(live_online "$1")" = "$2" ] && return 0; sleep 3; done
  return 1
}
tray() { # agent pid, AppleScript lines run with the tray's menu open
  local pid="$1"; shift
  local args=(-e "tell application \"System Events\" to tell (first process whose unix id is $pid)" -e "click menu bar item 1 of menu bar 2" -e "delay 1")
  for line in "$@"; do args+=(-e "$line"); done
  args+=(-e "end tell")
  osascript "${args[@]}" 2>&1
}
agent_pid="$(pgrep -f 'NeoDesk Desktop.app/Contents/MacOS/NeoDesk Desktop --server' | head -n1)"
info "tray: agent process" "$agent_pid"
check "tray: before the pause, the server sees the computer" live_becomes "$NEW_ID" true
items="$(tray "$agent_pid" "set names to name of every menu item of menu 1 of menu bar item 1 of menu bar 2" "delay 1" "return names")"
screencapture -x "$OUT/tray-screen.png" || true
osascript -e 'tell application "System Events" to key code 53' >/dev/null 2>&1 || true
info "tray: menu" "$items"
check "tray: the menu doesn't say Not set up yet" sh -c "! printf '%s' \"$items\" | grep -q 'Not set up yet'"
check "tray: the menu offers Stop accepting connections" sh -c "printf '%s' \"$items\" | grep -q 'Stop accepting connections'"
tray "$agent_pid" "click menu item \"Stop accepting connections\" of menu 1 of menu bar item 1 of menu bar 2" > "$OUT/tray-stop.log"
check "tray: paused, the server no longer sees the computer" live_becomes "$NEW_ID" false
info "tray: stop-service in the person's and root's settings" "$(grep -h stop-service "$HOME/Library/Preferences/sk.neode.NeoDesk-Desktop/NeoDesk Desktop2.toml" 2>&1) / $(sudo grep -h stop-service "/var/root/Library/Preferences/sk.neode.NeoDesk-Desktop/NeoDesk Desktop2.toml" 2>&1)"
items="$(tray "$agent_pid" "set names to name of every menu item of menu 1 of menu bar item 1 of menu bar 2" "delay 1" "return names")"
screencapture -x "$OUT/tray-paused-screen.png" || true
osascript -e 'tell application "System Events" to key code 53' >/dev/null 2>&1 || true
info "tray: menu, paused" "$items"
check "tray: paused, the menu offers Accept connections" sh -c "printf '%s' \"$items\" | grep -q 'Accept connections'"
tray "$agent_pid" "click menu item \"Accept connections\" of menu 1 of menu bar item 1 of menu bar 2" > "$OUT/tray-accept.log"
check "tray: Accept connections, the server sees the computer again" live_becomes "$NEW_ID" true
# The apps' logs of the pause and the resume, the person's and root's
mkdir -p "$OUT/tray-logs"
cp -R "$HOME/Library/Logs/NeoDesk Desktop" "$OUT/tray-logs/person" 2>/dev/null || true
sudo cp -R "/var/root/Library/Logs/NeoDesk Desktop" "$OUT/tray-logs/root" 2>/dev/null || true
sudo chown -R "$(id -u)" "$OUT/tray-logs" 2>/dev/null || true
info "tray: stop-service after Accept connections, person's and root's" "$(grep -h stop-service "$HOME/Library/Preferences/sk.neode.NeoDesk-Desktop/NeoDesk Desktop2.toml" 2>&1) / $(sudo grep -h stop-service "/var/root/Library/Preferences/sk.neode.NeoDesk-Desktop/NeoDesk Desktop2.toml" 2>&1)"
shots daemon-after-install "NeoDesk"
quit_app "NeoDesk Desktop"
sudo launchctl bootout system "$DAEMON" >/dev/null 2>&1 || true
sudo launchctl bootout "gui/$uid" "$AGENT" >/dev/null 2>&1 || true
sudo rm -f "$DAEMON" "$AGENT"
sudo pkill -f 'NeoDesk Desktop.app/Contents/MacOS' 2>/dev/null || true

# --- Companion: the old Companion (NeoDesk Support Agent 0.0.12 or a NeoDesk Companion) -> NeoDesk Companion ---
# The way the console's install script put it on a Mac: the bundle of the
# tarball in /Applications under the app's name, NeoDesk Support Agent for
# 0.0.12 (whose tarball holds NeoDesk Client.app) and NeoDesk Companion since.
rm -rf "$OLD_APP" "$NEW_APP"
start_server companion
NEW_C="/Applications/NeoDesk Companion.app"
tgz="$(ls "$OLD"/NeoDesk-*-macOS-"$LABEL".tar.gz | head -n1)"
x="$(mktemp -d)"; tar -xzf "$tgz" -C "$x"
old_bundle="$(find "$x" -maxdepth 3 -name '*.app' -type d | head -n1)"
info "old Companion tarball holds" "${old_bundle#$x/}"
case "$(basename "$tgz")" in
  NeoDesk-Support-*) OLD_C_NAME="NeoDesk Support Agent" ;;
  *) OLD_C_NAME="$(basename "$old_bundle" .app)" ;;
esac
OLD_C="/Applications/$OLD_C_NAME.app"
RENAMED_C=no; [ "$OLD_C" = "$NEW_C" ] || RENAMED_C=yes
info "old Companion name" "$OLD_C_NAME (renamed by the update: $RENAMED_C)"
ditto "$old_bundle" "$OLD_C"
xattr -cr "$OLD_C" || true
start_app "$OLD_C"
oldexe="$(find "$OLD_C/Contents/MacOS" -maxdepth 1 -type f -perm -u+x ! -name service | head -n1)"
quit_app "$(basename "$oldexe")"
oc2="$(config_file "$OLD_C_NAME" 2)"
[ -n "$oc2" ] || oc2="$(dirname "$(config_file "$OLD_C_NAME" "")")/${OLD_C_NAME}2.toml"
info "old Companion config" "$oc2"
set_options "$oc2"
start_app "$OLD_C"
OLDC_ID="$("$oldexe" --get-id 2>/dev/null | tail -n1)"
info "old Companion ID" "$OLDC_ID"
info "old Companion settings" "$(options_of "$oc2")"
OLDC_KEYPAIR="$(key_hash "$(config_file "$OLD_C_NAME" "")")"
shots old-companion "NeoDesk"
quit_app "$(basename "$oldexe")"

x="$(mktemp -d)"; tar -xzf "$NEW_COMPANION" -C "$x"
new_bundle="$(find "$x" -maxdepth 3 -name '*.app' -type d | head -n1)"
info "new Companion tarball holds" "${new_bundle#$x/}"
check "the new tarball holds NeoDesk Companion.app" test "$(basename "$new_bundle")" = "NeoDesk Companion.app"
xattr -cr "$new_bundle" || true

# Started from the download, not installed, without a link.
open "$new_bundle"; sleep 20
info "Companion from the download, no link: windows" "$(windows "NeoDesk" | cut -f3,4 | tr '\t\n' ': ')"
info "Companion settings after the start from the download" "$(options_of "$(config_file "NeoDesk Companion" 2)")"
shots companion-uninstalled "NeoDesk"
quit_app "NeoDesk Companion"

[ "$RENAMED_C" = yes ] || rm -rf "$NEW_C"
ditto "$new_bundle" "$NEW_C"
xattr -cr "$NEW_C" || true
start_app "$NEW_C"
check "Companion bundle id stays sk.neode.neodesk" test "$(plist "$NEW_C" CFBundleIdentifier)" = "sk.neode.neodesk"
check "Companion bundle name is NeoDesk Companion" test "$(plist "$NEW_C" CFBundleName)" = "NeoDesk Companion"
owners="$(windows "NeoDesk" | cut -f3 | sort -u | tr '\n' ',')"
info "Companion window owners" "$owners"
check "Companion menu bar name is NeoDesk Companion" sh -c "printf '%s' '$owners' | grep -q 'NeoDesk Companion'"
NEWC_ID="$("$NEW_C/Contents/MacOS/NeoDesk Companion" --get-id 2>/dev/null | tail -n1)"
info "new Companion ID" "$NEWC_ID"
check "Companion keeps its ID" test -n "$NEWC_ID" -a "$NEWC_ID" = "$OLDC_ID"
nc1="$(config_file "NeoDesk Companion" "")"
nc2="$(config_file "NeoDesk Companion" 2)"
check "Companion config carried over (key pair)" test "${#OLDC_KEYPAIR}" = 12 -a "$(key_hash "$nc1")" = "$OLDC_KEYPAIR"
check "Companion keeps its server" grep -q "custom-rendezvous-server = '$SERVER_HOST'" "$nc2"
check "NeoDesk Companion joins the server" joined "$NEWC_ID"
notarised "Companion after the update" "$NEW_C" "$NEW_COMPANION"
if [ "$RENAMED_C" = yes ]; then
  check "no process of the old Companion bundle runs" test -z "$(app_processes "$OLD_C_NAME")"
  check "the old bundle $OLD_C_NAME.app is gone" test ! -e "$OLD_C"
fi
info "installed Companion settings" "$(options_of "$nc2")"
info "Companion config folder before quick support" "$(ls -la "$(dirname "$nc2")" 2>&1 | tr '\n' ';')"
shots new-companion "NeoDesk"
about_menu "NeoDesk Companion" new-companion
quit_app "NeoDesk Companion"

# A quick support start of the downloaded app, with a support link, on the
# computer with the installed Companion: its own session, and the installed
# Companion's settings stay.
"$new_bundle/Contents/MacOS/NeoDesk Companion" "neodesk://support/$SERVER_HOST:21114/ABCDEFGH?http=1" > "$OUT/quick-support.log" 2>&1 &
sleep 20
qs="$(windows "NeoDesk" | cut -f3,4 | tr '\t\n' ': ')"
info "Companion with a support link: windows" "$qs"
check "a support link opens a window that says NeoDesk Companion" sh -c "printf '%s' '$qs' | grep -q 'NeoDesk Companion'"
shots companion-quick-support "NeoDesk"
quit_app "NeoDesk Companion"
info "installed Companion settings after quick support" "$(options_of "$nc2")"
info "Companion config folder after quick support" "$(ls -la "$(dirname "$nc2")" 2>&1 | tr '\n' ';')"
info "Companion2.toml after quick support" "$(head -c 600 "$nc2" 2>&1 | tr '\n' ';')"
info "Quick Support config folder" "$(ls -la "$HOME/Library/Preferences/sk.neode.NeoDesk-Quick-Support" 2>&1 | tr '\n' ';')"
cp -R "$(dirname "$nc2")" "$OUT/companion-config-after-quick-support" 2>/dev/null || true
check "quick support leaves the installed Companion's server alone" grep -q "custom-rendezvous-server = '$SERVER_HOST'" "$nc2"
info "quick support config folders" "$(ls "$HOME/Library/Preferences" | grep -i neodesk | tr '\n' ' ')"

cp "$RUNNER_TEMP/server/server.log" "$OUT/server.log" 2>/dev/null || true
echo
echo "== results"
cat "$RESULTS"
grep -q '^FAIL' "$RESULTS" && exit 1
exit 0
