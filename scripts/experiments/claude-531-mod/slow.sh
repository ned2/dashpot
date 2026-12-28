#!/bin/bash
# The command the fixture's prompts ask for: it writes when it started and when
# it ended, in milliseconds, so an answer is told apart from the tool's end.
# The shell's own clock, since a `date` was found that drops a leading zero.
now() { local micro=${EPOCHREALTIME/[.,]/}; echo "${micro%???}"; }
now > "$1.start"
sleep "$2"
now > "$1.end"
