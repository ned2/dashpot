#!/bin/sh
# PROTOTYPE for Issue #770: have a tmux server remember which process wrote the
# Codex thread id in each pane's title. Not part of Dashpot.
#
#   title-writer.sh install <tmux socket>      set the hook, on a private server
#   title-writer.sh record <socket> <pane> <tty> <cut id>      what the hook runs
#
# tmux runs `pane-title-changed` when a program changes a title. When the
# title's last 32 characters change, the hook first forgets the writer, then, if
# they can be a cut thread id, records the terminal's foreground process group,
# its leader's start time and that id in the pane option `@title_writer`. A
# recording that fails leaves no writer, so `locate.py --writer` names no pane.
# Only hexadecimal digits, `-` and `.` ever reach the shell from a title.
set -eu
command=$1
socket=$2
case $command in
install)
	self=$(CDPATH='' cd "$(dirname "$0")" && pwd)/$(basename "$0")
	tail='#{=-32:pane_title}'
	tmux -S "$socket" set-hook -g pane-title-changed "if-shell -F '#{!=:#{@title_tail},$tail}' {
		set-option -pF @title_tail '$tail'
		set-option -p @title_writer ''
		if-shell -F '#{m/r:^[0-9a-f-]+[.][.][.]\$,$tail}' {
			run-shell -b '\"$self\" record \"#{socket_path}\" #{pane_id} #{pane_tty} $tail'
		}
	}"
	;;
record)
	group=$(ps -o tpgid= -t "${4#/dev/}" | head -n 1 | tr -d ' ')
	started=$(LC_ALL=C.UTF-8 TZ=UTC ps -o lstart= -p "$group" | tr -s ' ' '_')
	tmux -S "$socket" set-option -p -t "$3" @title_writer "$group $started $5"
	;;
esac
