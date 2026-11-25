#!/bin/bash
# Double-click to rebuild Scribe.shortcut, e.g. to add or change your Groq backup key.
# Uses the settings from your install (address, token) and the vocabulary in vocab.txt.
APP="$HOME/Library/Application Support/Scribe"
CONFIG="$APP/config.env"
[[ -f "$CONFIG" ]] || { echo "Scribe is not installed. Run Install.command first."; read -r -p "Press Return to close. " _; exit 1; }
get() { grep -E "^$1=" "$CONFIG" | tail -n 1 | cut -d= -f2-; }
echo "Groq key (optional backup when this Mac is off; audio then goes to Groq). Enter to skip."
read -r -s -p "Groq key: " GROQ_KEY; echo
TMP="$(mktemp -d)"; chmod 700 "$TMP"; trap 'rm -rf "$TMP"' EXIT
OUT="$APP/Scribe.shortcut"
MAC_TOKEN="$(get SCRIBE_TOKEN)" GROQ_KEY="$GROQ_KEY" "$APP/venv/bin/python" "$APP/make_shortcut.py" \
  --mac-url "$(get SCRIBE_PUBLIC_URL)/transcribe" --vocab-file "$APP/vocab.txt" --out "$TMP/u.shortcut" >/dev/null || exit 1
rm -f "$OUT"
shortcuts sign -m people-who-know-me -i "$TMP/u.shortcut" -o "$OUT" >/dev/null 2>&1 \
  || shortcuts sign -m anyone -i "$TMP/u.shortcut" -o "$OUT" >/dev/null || { echo "Signing failed."; exit 1; }
chmod 600 "$OUT"
echo "Built $OUT. Delete the old Scribe shortcut, then click Add Shortcut."
open "$OUT"
read -r -p "Press Return to close. " _
