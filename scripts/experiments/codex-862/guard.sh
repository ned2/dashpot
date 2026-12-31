#!/bin/bash
# Run one program for run.mjs, `git` or `gh`, only where a look-up of the
# keyring can reach nothing but the fixture's. `gh` finds the session bus
# through DBUS_SESSION_BUS_ADDRESS and, where that is unset, falls back to the
# operator's own bus under /run/user, whatever XDG_RUNTIME_DIR says; and `git`
# starts `gh` as its credential helper. So the fixture's `git` and `gh`
# commands, the credential helper included, are this script, which refuses with
# exit code 97 and the variable's name, never its value, before it starts
# anything.
#
# Usage: guard.sh <fixture root> <absolute program> [argument ...]
root=$1 program=$2
shift 2
refuse() { echo "GUARD refused: $1" >&2; exit 97; }
case $root in /*/dashpot-codex-862-??????) ;; *) refuse root ;; esac
[ "${DBUS_SESSION_BUS_ADDRESS-}" = "unix:path=$root/run/bus" ] || refuse DBUS_SESSION_BUS_ADDRESS
[ "${XDG_RUNTIME_DIR-}" = "$root/run" ] || refuse XDG_RUNTIME_DIR
[ "${HOME-}" = "$root/home" ] || refuse HOME
[ "${GH_CONFIG_DIR-}" = "$root/gh" ] || refuse GH_CONFIG_DIR
# The system's Git configuration may name a credential helper of its own.
[ "${GIT_CONFIG_NOSYSTEM-}" = 1 ] || refuse GIT_CONFIG_NOSYSTEM
for name in GH_TOKEN GITHUB_TOKEN GH_ENTERPRISE_TOKEN GITHUB_ENTERPRISE_TOKEN; do
  [ -z "${!name-}" ] || refuse "$name"
done
exec "$program" "$@"
