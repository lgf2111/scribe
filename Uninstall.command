#!/bin/bash
# Double-click wrapper for uninstall.sh (or run `bash uninstall.sh` in Terminal).
cd "$(dirname "$0")" || exit 1
bash uninstall.sh "$@"
status=$?
echo
read -r -p "Press Return to close this window. " _
exit $status
