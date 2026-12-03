#!/bin/bash
# Whether a macOS build is the Developer ID signed, notarised and stapled
# one (test repo only).
#
#   macos-notarised.sh team <app|dmg|tar.gz>
#       Prints the team ID of a Developer ID signature, or nothing for an
#       ad-hoc or unsigned build. A tar.gz is unpacked, its first app read.
#   macos-notarised.sh check <app|dmg> [team]
#       Prints the evidence and exits 1 unless the signature verifies
#       (deep, strict), is a Developer ID Application one of the team,
#       Gatekeeper's source is "Notarized Developer ID" and a ticket is
#       stapled.
#
# Prints only what every signed file carries in public: the identity's
# name and the team ID.
set -u

team_of() { # app or dmg
  local details
  details="$(codesign -dvv "$1" 2>&1)" || return 0
  grep -q '^Authority=Developer ID Application: ' <<<"$details" || return 0
  sed -n 's/^TeamIdentifier=//p' <<<"$details"
}

team() {
  local target="${1%/}" x app
  case "$target" in
    *.tar.gz | *.tgz)
      x="$(mktemp -d)"
      tar -xzf "$target" -C "$x"
      app="$(find "$x" -maxdepth 3 -name '*.app' -type d | head -n1)"
      [ -n "$app" ] && team_of "$app"
      rm -rf "$x"
      ;;
    *) team_of "$target" ;;
  esac
}

# Gatekeeper's verdict needs assessments on, which a runner may have off.
gatekeeper_on() {
  [[ "$(spctl --status 2>&1)" == *"assessments enabled"* ]] && return 0
  sudo spctl --global-enable >/dev/null 2>&1 || sudo spctl --master-enable >/dev/null 2>&1 || true
  [[ "$(spctl --status 2>&1)" == *"assessments enabled"* ]]
}

check() {
  local target="${1%/}" want="${2:-}" details got verdict ok=0
  echo "== $target"
  if ! codesign --verify --deep --strict "$target" 2>&1; then
    echo "FAIL the signature does not verify"
    ok=1
  fi
  details="$(codesign -dvv "$target" 2>&1)"
  grep -E '^(Identifier|Authority|TeamIdentifier|Timestamp)=' <<<"$details"
  got="$(sed -n 's/^TeamIdentifier=//p' <<<"$details")"
  if ! grep -q '^Authority=Developer ID Application: ' <<<"$details"; then
    echo "FAIL not signed with a Developer ID Application certificate"
    ok=1
  fi
  if [ -n "$want" ] && [ "$got" != "$want" ]; then
    echo "FAIL team $got, expected $want"
    ok=1
  fi
  if ! gatekeeper_on; then
    echo "FAIL Gatekeeper assessments are off and could not be turned on"
    ok=1
  fi
  case "$target" in
    *.dmg) verdict="$(spctl -a -t open --context context:primary-signature -vv "$target" 2>&1)" ;;
    *) verdict="$(spctl -a -t exec -vv "$target" 2>&1)" ;;
  esac
  echo "$verdict"
  if ! grep -q '^source=Notarized Developer ID' <<<"$verdict"; then
    echo "FAIL Gatekeeper's source is not Notarized Developer ID"
    ok=1
  fi
  if ! xcrun stapler validate "$target" 2>&1; then
    echo "FAIL no stapled ticket"
    ok=1
  fi
  return "$ok"
}

case "${1:-}" in
  team) team "$2" ;;
  check) check "$2" "${3:-}" ;;
  *) sed -n '2,16p' "$0" >&2; exit 2 ;;
esac
