#!/bin/bash
# Scribe uninstaller for macOS.
#   bash uninstall.sh [--yes]
# Stops the server, removes the LaunchAgent, the app folder and the log folder. Asks before
# deleting any downloaded Whisper model (older installs). Does not touch uv, Python, or anything else.
set -euo pipefail

LABEL="local.scribe.server"
APP_DIR="$HOME/Library/Application Support/Scribe"
LOG_DIR="$HOME/Library/Logs/Scribe"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
HF_HUB="${HF_HOME:-$HOME/.cache/huggingface}/hub"
MODELS=("models--mlx-community--whisper-large-v3-turbo" "models--Systran--faster-whisper-small.en")
ASSUME_YES=0

for arg in "$@"; do
  case "$arg" in
    --yes|-y) ASSUME_YES=1 ;;
    --help|-h) sed -n '2,5p' "$0"; exit 0 ;;
    *) echo "unknown option: $arg" >&2; exit 1 ;;
  esac
done

ask() {  # ask "question" -> 0 for yes
  if (( ASSUME_YES )); then return 0; fi
  if [[ ! -t 0 ]]; then return 1; fi
  local reply=""
  read -r -p "$1 [y/N] " reply || reply=""
  case "$reply" in y|Y|yes|YES) return 0 ;; *) return 1 ;; esac
}

safe_rm_dir() {  # only removes directories whose last path part is Scribe
  local dir="$1"
  case "$dir" in
    */Scribe) ;;
    *) echo "refusing to delete unexpected path: $dir" >&2; return 1 ;;
  esac
  if [[ -d "$dir" ]]; then rm -rf "$dir"; echo "Removed $dir"; fi
}

echo "This removes the Scribe server from this Mac:"
echo "  - the background service ($LABEL)"
echo "  - $PLIST"
echo "  - $APP_DIR (includes your settings and access token)"
echo "  - $LOG_DIR"
echo "  - the Tailscale Funnel on https port 8443 (other Funnels are left alone)"
if ! ask "Continue?"; then echo "Cancelled. Nothing was changed."; exit 0; fi

TS="$(command -v tailscale || true)"
[[ -x "${TS:-}" ]] || TS="/Applications/Tailscale.app/Contents/MacOS/Tailscale"
if [[ -x "$TS" ]]; then
  "$TS" funnel --https=8443 off >/dev/null 2>&1 && echo "Turned off the Tailscale Funnel on port 8443" || true
fi

launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
if [[ -f "$PLIST" ]]; then rm -f "$PLIST"; echo "Removed $PLIST"; fi
safe_rm_dir "$APP_DIR"
safe_rm_dir "$LOG_DIR"

for m in "${MODELS[@]}"; do
  if [[ -d "$HF_HUB/$m" ]]; then
    size="$(du -sh "$HF_HUB/$m" 2>/dev/null | cut -f1)"
    if ask "Also delete the downloaded model $m ($size)? Other programs may use it."; then
      rm -rf "${HF_HUB:?}/$m"; echo "Removed $m"
    else
      echo "Kept $m"
    fi
  fi
done

cat <<'DONE'

Done. Two things remain, and only you can remove them:
  - In the Shortcuts app (Mac and iPad), delete the "Scribe" shortcut.
  - On the iPad: remove the Scribe shortcut from your AssistiveTouch menu.
(uv and Python were left in place. Remove them yourself if you want: ~/.local/bin/uv, ~/.local/share/uv.)
DONE
