#!/usr/bin/env bash
# Refresh the observing tool install, whose Dashpot runs every session's hooks
# and skills, to the commit at origin/main, then refresh the named harnesses
# from it (README.md#development-setup).
#
# Every run does every step, so rerunning after a failure finishes the job.
set -euo pipefail

if [ $# -eq 0 ]; then
    echo "usage: scripts/refresh_tool.sh HARNESS..." >&2
    echo "Name each harness to refresh: claude-code, codex, opencode." >&2
    exit 2
fi
for harness in "$@"; do
    case $harness in
    claude-code | codex | opencode) ;;
    # Refused before the tool is swapped. Passed on, an option such as --remove
    # would also change what integrate does.
    *)
        echo "refresh_tool.sh: takes claude-code, codex and opencode, not $harness" >&2
        exit 2
        ;;
    esac
done

echo "Run this only between Arcs: a hook that fires while the tool is swapped can be lost."

# uv records the Repository it installed from, so name the main working tree,
# which outlasts any linked Worktree this script is run from.
here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
checkout=$(git -C "$here" worktree list --porcelain | sed -n '1s/^worktree //p')
git -C "$checkout" fetch origin
new=$(git -C "$checkout" rev-parse --verify 'refs/remotes/origin/main^{commit}')

tool=$(uv tool dir)/dashpot
# An install from a directory or an index records no commit.
old=$(cat "$tool"/lib/python*/site-packages/dashpot-*.dist-info/direct_url.json 2>/dev/null |
    sed -n 's/.*"commit_id" *: *"\([0-9a-f]*\)".*/\1/p' || true)

echo "Installed commit: ${old:-unknown}"
echo "New commit:       $new"
if [ -z "$old" ]; then
    echo "No log: the installed commit is unknown."
elif [ "$old" = "$new" ]; then
    echo "No log: that commit is already installed. Installing it again."
elif ! log=$(git -C "$checkout" log --oneline "$old..$new"); then
    echo "No log: this Repository does not hold the installed commit."
else
    echo "${log:-No log: the installed commit already contains the new one.}"
fi

# Constrain the dependencies to what the new commit locks, whatever this
# checkout holds.
locked=$(mktemp -d)
trap 'rm -rf "$locked"' EXIT
git -C "$checkout" show "$new:pyproject.toml" >"$locked/pyproject.toml"
git -C "$checkout" show "$new:uv.lock" >"$locked/uv.lock"
uv export --quiet --project "$locked" --python 3.14 --frozen --no-dev \
    --no-emit-project --no-hashes --output-file "$locked/constraints.txt"

# An install cut short can leave executables uv no longer knows as its own, and
# only --force lets the rerun replace them.
uv tool install --force --reinstall --python 3.14 \
    --constraints "$locked/constraints.txt" "git+file://$checkout@$new"

# One harness's failure does not stop the others, so report them all.
result=0
"$tool/bin/dashpot" integrate "$@" || result=$?
"$tool/bin/dashpot" integrate --status || result=$?

echo
if [ "$result" -ne 0 ]; then
    echo "The tool is installed, but its integrate command failed. Fix the cause above and rerun."
fi
echo "Next: approve any changed hooks in Codex's /hooks, and restart the dashboard."
exit "$result"
