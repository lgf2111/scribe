#!/bin/bash
# Double-click to see whether Scribe is online. Prints ONLINE or OFFLINE for this Mac and for the public address.
CONFIG="$HOME/Library/Application Support/Scribe/config.env"
[[ -f "$CONFIG" ]] || { echo "Scribe is not installed (no $CONFIG)."; read -r -p "Press Return to close. " _; exit 1; }
get() { grep -E "^$1=" "$CONFIG" | tail -n 1 | cut -d= -f2-; }
PORT="$(get SCRIBE_PORT)"; URL="$(get SCRIBE_PUBLIC_URL)"
check() { curl -fsS --max-time 8 -H "Authorization: Bearer $(get SCRIBE_TOKEN)" "$1/health" 2>/dev/null | grep -q '"ready":[[:space:]]*true'; }
rc=0
if check "http://127.0.0.1:$PORT"; then echo "Server on this Mac:  ONLINE"; else echo "Server on this Mac:  OFFLINE (see ~/Library/Logs/Scribe/server.log)"; rc=1; fi
if check "$URL"; then echo "Public address:      ONLINE  $URL"; else echo "Public address:      OFFLINE  $URL (is Tailscale connected? try: tailscale funnel status)"; rc=1; fi
echo
echo "To add the shortcut on another device, paste these when it asks:"
echo "  Server address: $URL/transcribe"
get SCRIBE_TOKEN | tr -d '\n' | pbcopy && echo "  Access token:   copied to your clipboard (paste it into the token box)"
read -r -p "Press Return to close. " _
exit $rc
