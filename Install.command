#!/bin/bash
# Double-click wrapper for install.sh. (If the "executable" flag was lost, run
# `bash install.sh` in Terminal instead; see README.md.)
cd "$(dirname "$0")" || exit 1
bash install.sh "$@"
status=$?
echo
read -r -p "Press Return to close this window. " _
exit $status
