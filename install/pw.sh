#!/bin/sh
# Copyright 2026 Sefeo. SPDX-License-Identifier: Apache-2.0
# Installed as `pw` beside pw.cmd, for Git Bash. Bash cannot start pw.cmd from a path with a space
# when an argument is quoted. PowerShell and cmd.exe pick pw.cmd for the same name.
# A shell keeps its script open while it runs, and Windows then cannot rename the folder, which
# `pw uninstall` has to. For that command only, `exec sh -c` hands the script over and closes the file.
for a in "$@"; do
    [ "$a" = uninstall ] && [ -z "$PW_SELF" ] && PW_SELF=1 exec sh -c "$(cat "$0")" "$0" "$@"
done
cli="$(dirname "$0")/cli/pw.py"
ok='import sys; sys.exit(sys.version_info < (3, 10))'
# The Python manager on Windows would download a Python when `py -3` finds none. The search goes on instead.
export PYTHON_MANAGER_AUTOMATIC_INSTALL=false
# Git Bash turns an argument that starts with / into a Windows path. An Unreal asset path has to arrive as it is.
export MSYS2_ARG_CONV_EXCL="/Game;/Engine;/Script"
# Only discovery may fall through. A failed command may already have delivered input.
if py -3 -c "$ok" >/dev/null 2>&1; then
    exec py -3 "$cli" "$@"
fi
if python -c "$ok" >/dev/null 2>&1; then
    exec python "$cli" "$@"
fi
if command -v uv >/dev/null 2>&1; then
    exec uv run --quiet --no-project --python '>=3.10' "$cli" "$@"
fi
echo '{"status":"refused","reason":"python_missing","message":"PawnWire needs Python 3.10 or newer, or uv, and found neither on PATH. Install one, open a new terminal and try again."}' >&2
exit 127
