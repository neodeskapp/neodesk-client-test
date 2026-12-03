#!/bin/bash
# Linux update test of the rename (test repo only): the deb on this runner
# with its service, the rpm in Fedora and the SUSE rpm in openSUSE
# containers, and the Companion's tarball. Env: OLD, NEW_DESKTOP,
# NEW_COMPANION (the Companion's Linux tarball), SERVER_BIN, OUT.
set -u
mkdir -p "$OUT"
RESULTS="$OUT/results.txt"
: > "$RESULTS"
record() { printf '%s\t%s\t%s\n' "$1" "$2" "${3:-}" | tee -a "$RESULTS"; }
check() { local name="$1"; shift; if "$@" >/dev/null 2>&1; then record PASS "$name"; else record FAIL "$name"; fi; }
info() { record INFO "$1" "${2:-}"; }
online() { curl -fsS http://127.0.0.1:21114/api/health/detail 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("peers_online", 0))' 2>/dev/null || echo 0; }
wait_online() { for _ in $(seq 1 45); do [ "$(online)" -ge "$1" ] && return 0; sleep 2; done; return 1; }
# The runner has no desktop session, so the service starts no --server; one
# under Xvfb with the service's (root's) config joins instead.
peer() {
  local token
  token="$(curl -fsS -X POST -H 'Content-Type: application/json' -d "{\"username\":\"admin\",\"password\":\"$ADMIN_PASS\"}" \
    http://127.0.0.1:21114/api/auth/login 2>/dev/null | python3 -c 'import json,sys; d=json.load(sys.stdin); print(d.get("token") or d.get("access_token") or "")' 2>/dev/null)"
  [ -n "$token" ] && curl -fsS -H "Authorization: Bearer $token" "http://127.0.0.1:21114/api/peers/$1" 2>/dev/null
}
joined() { # id: the server saw it online in the last two minutes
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
join_once() { # name, id
  # With nobody signed in, the service kills every --server it didn't start
  # (force_stop_server in the client's src/platform/linux.rs), so this one
  # lived only as long as the next turn of the service's loop and the join
  # passed only when it beat that. The service stops while it runs.
  sudo systemctl stop neodesk
  sudo pkill -f 'neodesk --server' 2>/dev/null || true
  sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root nohup xvfb-run -a neodesk --server > "$OUT/server-$1.log" 2>&1 &
  if joined "$2"; then record PASS "$1 joins the server"; else record FAIL "$1 joins the server"; fi
  check "$1: the test's --server is still running after the join" pgrep -f '^/usr/share/neodesk/neodesk --server|^neodesk --server'
  sudo pkill -f 'neodesk --server' 2>/dev/null || true
  sleep 3
  sudo systemctl start neodesk
}

mkdir -p "$RUNNER_TEMP/server"
ADMIN_PASS="Rename-Test-$RANDOM"
# Servers since 4.0 start a fresh install in managed enrollment, where a
# new device waits for approval; these tests join without one.
(cd "$RUNNER_TEMP/server" && METRICS_PUBLIC=Y ENROLLMENT_MODE=open nohup "$SERVER_BIN" -init-admin-pass "$ADMIN_PASS" \
  -db ./db.sqlite3 -key-file ./id_ed25519 > server.log 2>&1 &)
for _ in $(seq 1 30); do curl -fsS http://127.0.0.1:21114/api/health >/dev/null 2>&1 && break; sleep 1; done
check "server answers /api/health" curl -fsS http://127.0.0.1:21114/api/health
KEY="$(tr -d '\r\n' < "$RUNNER_TEMP/server/id_ed25519.pub")"

# --- deb on the runner, with its service ---
old_deb="$(ls "$OLD"/neodesk-*-linux-x86_64.deb | head -n1)"
new_deb="$(ls "$NEW_DESKTOP"/neodesk-*x86_64.deb | head -n1)"
info "old/new deb" "$(basename "$old_deb") / $(basename "$new_deb")"
info "new deb control" "$(dpkg-deb -f "$new_deb" Package Version Replaces Conflicts Provides | tr '\n' ' ')"
check "the new deb is still the package neodesk" test "$(dpkg-deb -f "$new_deb" Package)" = neodesk
sudo apt-get update -qq >/dev/null
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq xvfb "$old_deb" > "$OUT/apt-old.log" 2>&1
check "old deb installed" dpkg -s neodesk
check "neodesk.service runs" systemctl is-active --quiet neodesk
sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root neodesk --option custom-rendezvous-server 127.0.0.1
sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root neodesk --option key "$KEY"
sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root neodesk --option rename-test-marker kept
sleep 5
OLD_ID="$(sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root neodesk --get-id | tail -n1)"
info "old ID" "$OLD_ID"
info "root config folders before" "$(sudo ls /root/.config | tr '\n' ' ')"
join_once "old Desktop" "$OLD_ID"

# An artifact-only build is versioned <version>~dev.<run>, which sorts below
# a release candidate of the same version (1.6.0~dev.264 < 1.6.0~rc.1), so
# apt refuses it as a downgrade. The release it stands in for sorts above,
# so the update from a candidate installs it over the old one anyway.
downgrade=""
old_version="$(dpkg -s neodesk 2>/dev/null | sed -n 's/^Version: //p')"
if dpkg --compare-versions "$(dpkg-deb -f "$new_deb" Version)" lt "$old_version"; then
  info "the build sorts below the installed $old_version (artifact-only build), installed with --allow-downgrades"
  downgrade="--allow-downgrades"
fi
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq $downgrade "$new_deb" > "$OUT/apt-new.log" 2>&1
check "apt updates neodesk in place" sh -c "dpkg -s neodesk | grep -q '^Version: $(dpkg-deb -f "$new_deb" Version)'"
check "one neodesk package installed" test "$(dpkg -l | awk '$2 ~ /^neodesk/ {print $2}' | wc -l)" -eq 1
check "neodesk.service runs after the update" systemctl is-active --quiet neodesk
check "launcher entry says NeoDesk Desktop" grep -q '^Name=NeoDesk Desktop$' /usr/share/applications/neodesk.desktop
check "the link handler entry says NeoDesk Desktop" grep -q '^Name=NeoDesk Desktop$' /usr/share/applications/neodesk-link.desktop
check "the unit says NeoDesk Desktop" sh -c "systemctl cat neodesk | grep -q '^Description=NeoDesk Desktop'"
NEW_ID="$(sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root neodesk --get-id | tail -n1)"
info "new ID" "$NEW_ID"
check "same ID after the update" test -n "$NEW_ID" -a "$NEW_ID" = "$OLD_ID"
check "same server after the update" test "$(sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root neodesk --option custom-rendezvous-server | tail -n1)" = 127.0.0.1
check "a setting is kept (rename-test-marker)" test "$(sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root neodesk --option rename-test-marker | tail -n1)" = kept
info "root config folders after" "$(sudo ls /root/.config | tr '\n' ' ')"
check "the service's config moved to /root/.config/neodeskdesktop" sudo test -f "/root/.config/neodeskdesktop/NeoDesk Desktop2.toml"
join_once "NeoDesk Desktop" "$NEW_ID"
# The settings commands end with 1 when they change nothing, so a deployment
# script sees it; with 0 when they do
as_root() { sudo env -i PATH=/usr/sbin:/usr/bin:/sbin:/bin HOME=/root neodesk "$@"; }
exit_code() { "$@" > /dev/null 2>&1; echo $?; }
check "--set-unlock-pin with a PIN too short ends with 1" test "$(exit_code as_root --set-unlock-pin 12)" = 1
check "--set-unlock-pin without the PIN ends with 1" test "$(exit_code as_root --set-unlock-pin)" = 1
check "--option without a name ends with 1" test "$(exit_code as_root --option)" = 1
check "--option without administrator rights ends with 1" test "$(exit_code neodesk --option enable-keyboard N)" = 1
check "--set-id with an ID it can't take ends with 1" test "$(exit_code as_root --set-id 12)" = 1
check "--config with a string it can't read ends with 1" test "$(exit_code as_root --config not-a-config)" = 1
# join_once stopped the server process, so nothing takes the PIN here
check "--set-unlock-pin with no server process to take it ends with 1" test "$(exit_code as_root --set-unlock-pin 482913)" = 1
check "--option setting a value ends with 0" test "$(exit_code as_root --option rename-test-marker kept)" = 0
sudo DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq neodesk > "$OUT/apt-purge.log" 2>&1
check "purge removes the old and new config folders" sudo sh -c '! test -e /root/.config/neodeskclient && ! test -e /root/.config/neodeskdesktop'

# --- rpm (Fedora) and SUSE rpm (openSUSE) in containers ---
rpm_test() { # image, old rpm, new rpm, installer
  local image="$1" old="$2" new="$3" tool="$4" tag
  tag="$(echo "$image" | tr ':/' '__')"
  docker run --rm -v "$OLD:/old:ro" -v "$NEW_DESKTOP:/new:ro" "$image" bash -c "
    set -u
    $tool /old/$(basename "$old") >/dev/null 2>&1 || echo 'old install failed'
    neodesk --option custom-rendezvous-server 127.0.0.1 >/dev/null 2>&1
    neodesk --option rename-test-marker kept >/dev/null 2>&1
    old_id=\$(neodesk --get-id 2>/dev/null | tail -n1)
    $tool /new/$(basename "$new") >/dev/null 2>&1 || echo 'new install failed'
    echo \"packages=\$(rpm -qa 'neodesk*' | tr '\n' ' ')\"
    echo \"new_package=\$(rpm -qp /new/$(basename "$new") 2>/dev/null)\"
    echo \"name=\$(grep '^Name=' /usr/share/applications/neodesk.desktop)\"
    echo \"old_id=\$old_id new_id=\$(neodesk --get-id 2>/dev/null | tail -n1)\"
    echo \"server=\$(neodesk --option custom-rendezvous-server 2>/dev/null | tail -n1)\"
    echo \"marker=\$(neodesk --option rename-test-marker 2>/dev/null | tail -n1)\"
    echo \"folders=\$(ls /root/.config | tr '\n' ' ')\"
  " > "$OUT/rpm-$tag.log" 2>&1
  local log="$OUT/rpm-$tag.log"
  info "$image" "$(tr '\n' ';' < "$log")"
  check "$image: one neodesk package after the update" sh -c "grep -q '^packages=neodesk-[^ ]* \$' '$log'"
  check "$image: the new package is the one installed" sh -c "p=\$(sed -n 's/^new_package=//p' '$log'); [ -n \"\$p\" ] && grep -qx \"packages=\$p \" '$log'"
  check "$image: launcher entry says NeoDesk Desktop" grep -q '^name=Name=NeoDesk Desktop$' "$log"
  check "$image: same ID" sh -c "grep -Eq '^old_id=([0-9]+) new_id=\\1\$' '$log'"
  check "$image: same server" grep -q '^server=127.0.0.1$' "$log"
  check "$image: setting kept" grep -q '^marker=kept$' "$log"
}
rpm_test fedora:40 "$(ls "$OLD"/neodesk-*-linux-x86_64.rpm | head -n1)" "$(ls "$NEW_DESKTOP"/neodesk-*x86_64.rpm | grep -v suse | head -n1)" "dnf install -y -q"
rpm_test opensuse/leap:15.6 "$(ls "$OLD"/neodesk-*-linux-x86_64-suse.rpm | head -n1)" "$(ls "$NEW_DESKTOP"/neodesk-*x86_64-suse.rpm | head -n1)" "zypper --non-interactive --no-gpg-checks install --allow-unsigned-rpm --oldpackage"

# --- The Companion's tarball: its deb, unpacked as the release does ---
x="$(mktemp -d)"; mkdir -p "$x/root"; dpkg-deb -x "$NEW_COMPANION_DEB" "$x/root"
info "Companion package" "$(dpkg-deb -f "$NEW_COMPANION_DEB" Package Version | tr '\n' ' ')"
check "the Companion's launcher entry says NeoDesk Companion" grep -rq '^Name=NeoDesk Companion$' "$x/root/usr/share/applications/neodesk.desktop"
check "the Companion's unit says NeoDesk Companion" grep -rq '^Description=NeoDesk Companion' "$x/root/usr/share/neodesk/files/systemd/neodesk.service" "$x/root/usr/share/neodesk/files/neodesk.service"

cp "$RUNNER_TEMP/server/server.log" "$OUT/" 2>/dev/null || true
echo "== results"; cat "$RESULTS"
grep -q '^FAIL' "$RESULTS" && exit 1
exit 0
