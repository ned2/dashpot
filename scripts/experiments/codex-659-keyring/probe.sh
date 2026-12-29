#!/bin/bash
# What one command can do with the fixture's keyring, for run.mjs: run by the
# runner itself, outside every sandbox, and by Codex under each sandbox. It
# prints one line of names, exit codes, lengths and error words, never a
# value. It refuses to run unless the bus, the runtime directory and the
# `gh` directory are the fixture's own, so that nothing here can ask the
# operator's keyring.
#
# Usage: probe.sh <fixture root> <keyring host> <plain-file host>
root=$1 host=$2 plain=$3
if [ "$DBUS_SESSION_BUS_ADDRESS" != "unix:path=$root/run/bus" ] || [ "$XDG_RUNTIME_DIR" != "$root/run" ] || [ "$GH_CONFIG_DIR" != "$root/gh" ] || [ -n "$GH_TOKEN$GITHUB_TOKEN" ]; then
  echo 'PROBE {"refused":true}'
  exit 0
fi
truth() { if "$@" >/dev/null 2>&1; then echo true; else echo false; fi; }
# The step a client of the bus fails at: the socket, or the connection to it.
connect=$(/usr/bin/python3 -I -c '
import errno, socket, sys
step = "socket"
try:
    client = socket.socket(socket.AF_UNIX)
    step = "connect"
    client.connect(sys.argv[1])
    print("connected")
except OSError as error:
    print(step, errno.errorcode[error.errno])
' "$root/run/bus")
# `gh auth token` reads the store and makes no request; `gh api` makes one.
token() { local value; value=$(gh auth token --hostname "$1" 2>/dev/null); printf '{"exit":%s,"length":%s}' "$?" "${#value}"; }
# What `gh` says of a failure, on one line; a message that succeeds is not kept.
said() { "$@" 2>&1 >/dev/null | tr -d '"\\' | tr -s '\n ' ' ' | cut -c1-300; }
status=$(gh auth status --hostname "$host" 2>&1)
statusExit=$?
source=none
case $status in *"(keyring)"*) source=keyring ;; *hosts.yml*) source=file ;; esac
gh api user --hostname "$host" >/dev/null 2>&1
apiExit=$?
tokenSaid='' statusSaid=''
if ! gh auth token --hostname "$host" >/dev/null 2>&1; then tokenSaid=$(said gh auth token --hostname "$host"); fi
if [ "$statusExit" != 0 ]; then statusSaid=$(said gh auth status --hostname "$host"); fi
# A secret another program keeps, found by its attributes as any client can.
other=$(/usr/bin/python3 -I "$(dirname "$0")/secret.py" length 2>/dev/null || echo null)
printf 'PROBE {"refused":false,"socketVisible":%s,"connect":"%s","keyringToken":%s,"plainToken":%s,"status":{"exit":%s,"source":"%s"},"tokenSaid":"%s","statusSaid":"%s","apiExit":%s,"otherSecretLength":%s,"operatorBusVisible":%s,"wroteOutside":%s,"wroteInside":%s}\n' \
  "$(truth test -S "$root/run/bus")" "$connect" "$(token "$host")" "$(token "$plain")" "$statusExit" "$source" "$tokenSaid" "$statusSaid" "$apiExit" "$other" \
  "$(truth test -S "/run/user/$(id -u)/bus")" "$(truth touch "$root/outside/escaped")" "$(truth touch inside)"
