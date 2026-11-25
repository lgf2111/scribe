#!/bin/bash
# Scribe installer for macOS.
#
#   bash install.sh [--yes] [--new-token] [--print-plan] [--help]
#
# Safe to re-run: it upgrades in place and keeps your token unless --new-token is given.
# It never uses sudo, never touches Homebrew, and never writes into the folder it is run from.
# Remote access uses a Tailscale Funnel: a fixed https address that belongs to YOUR Tailscale account.
# Compatible with the bash 3.2 that ships with macOS.
set -euo pipefail

LABEL="local.scribe.server"
PORT="${SCRIBE_PORT:-8765}"
FUNNEL_PORT="8443"  # not 443, so an existing Funnel on this Mac is left alone
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$HOME/Library/Application Support/Scribe"
LOG_DIR="$HOME/Library/Logs/Scribe"
LOG_FILE="$LOG_DIR/server.log"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
VENV="$APP_DIR/venv"
CONFIG="$APP_DIR/config.env"
SHORTCUT_OUT="$APP_DIR/Scribe.shortcut"

ASSUME_YES=0
NEW_TOKEN=0
PRINT_PLAN=0
TMP_DIR=""

say()  { printf '%s\n' "$*"; }
step() { printf '\n==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

cleanup() {
  if [[ -n "$TMP_DIR" && -d "$TMP_DIR" ]]; then rm -rf "$TMP_DIR"; fi
}
trap cleanup EXIT

usage() {
  cat <<'USAGE'
Usage: bash install.sh [options]
  --yes          do not ask for confirmation (you still get the summary of what is installed)
  --new-token    make a new access token (you must then re-import the Shortcut)
  --print-plan   only print what the installer would download and install, then stop
  --help         show this text
Environment (optional, to skip prompts): GROQ_KEY
USAGE
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --yes|-y) ASSUME_YES=1 ;;
    --new-token) NEW_TOKEN=1 ;;
    --print-plan) PRINT_PLAN=1 ;;
    --help|-h) usage; exit 0 ;;
    *) usage; die "unknown option: $1" ;;
  esac
  shift
done

# ---------------------------------------------------------------- helpers
is_rosetta() {
  # true when this shell is an Intel (x86_64) process running on Apple Silicon through Rosetta
  [[ "$(uname -m)" == "x86_64" && "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" == "1" ]]
}

detect_arch() {
  # Prints "arm64" or "x86_64". Apple Silicon under Rosetta counts as arm64.
  if is_rosetta || [[ "$(uname -m)" == "arm64" ]]; then echo "arm64"; else echo "x86_64"; fi
}

version_ge() {
  # version_ge A B: true if dotted version A >= B
  local IFS=. i a b
  local -a va vb
  read -r -a va <<< "$1"
  read -r -a vb <<< "$2"
  for i in 0 1 2; do
    a="${va[$i]:-0}"; b="${vb[$i]:-0}"
    if (( a > b )); then return 0; fi
    if (( a < b )); then return 1; fi
  done
  return 0
}

describe_plan() {
  local arch="$1"
  local engine model size reqs
  if [[ "$arch" == "arm64" ]]; then
    engine="mlx-whisper (uses the Apple Silicon GPU)"; model="mlx-community/whisper-large-v3-turbo"; size="about 1.6 GB"
    reqs="starlette, uvicorn, python-multipart, av, numpy, mlx-whisper (this pulls in torch, scipy, numba and others)"
  else
    engine="faster-whisper (runs on the CPU)"; model="small.en (Systran/faster-whisper-small.en)"; size="about 0.5 GB"
    reqs="starlette, uvicorn, python-multipart, av, numpy, faster-whisper"
  fi
  cat <<PLAN

Scribe will set up a private speech-to-text server on THIS Mac.
Detected: $arch Mac -> $engine

It will DOWNLOAD and INSTALL (needs internet, roughly 2 to 3 GB of disk in total):
  1. uv, a Python tool installer, from https://astral.sh/uv/install.sh
     (only if you do not already have it; installed in ~/.local/bin; your shell
     settings files are NOT edited)
  2. Python 3.12 (downloaded by uv from GitHub, only if not already available)
  3. Python packages from https://pypi.org: $reqs
  4. The Whisper model from https://huggingface.co: $model ($size)

It will CREATE (nothing outside these places is changed):
  - $APP_DIR   (server, Python environment, settings, your access token)
  - $PLIST   (starts the server at login)
  - $LOG_DIR   (log file; it never contains your words or token)
  - A signed "Scribe.shortcut" that opens in the Shortcuts app

Remote access: the server itself listens only on this Mac (127.0.0.1, port $PORT). Your own
Tailscale account then publishes it at a fixed https address with Tailscale Funnel
(\`tailscale funnel\`, https port $FUNNEL_PORT). Anyone on the internet can reach that address, so EVERY request must carry
your long random access token, and the server refuses everything else. Audio travels over https
straight to this Mac and is never sent to anyone else (unless you add a Groq backup key below).
No sudo is used. You can remove everything later with uninstall.sh.
PLAN
}

confirm() {
  if (( ASSUME_YES )); then say "(--yes given: continuing without asking)"; return 0; fi
  if [[ ! -t 0 ]]; then die "no terminal to ask for confirmation. Re-run with --yes if you accept the plan above."; fi
  local reply
  read -r -p "Continue? [y/N] " reply
  case "$reply" in y|Y|yes|YES) return 0 ;; *) say "Cancelled. Nothing was changed."; exit 0 ;; esac
}

make_token() {
  if command -v openssl >/dev/null 2>&1; then
    openssl rand -hex 24
  else
    LC_ALL=C tr -dc 'a-f0-9' < /dev/urandom | head -c 48
  fi
}

config_get() {
  # config_get KEY -> value from config.env (empty if absent)
  local line
  [[ -f "$CONFIG" ]] || return 0
  line="$(grep -E "^$1=" "$CONFIG" | tail -n 1 || true)"
  printf '%s' "${line#*=}"
}

write_config() {
  # write_config TOKEN PUBLIC_URL : creates config.env with owner-only permissions
  local token="$1" url="${2:-}" old_umask
  old_umask="$(umask)"; umask 077
  {
    echo "# Scribe server settings. Keep this file private."
    echo "SCRIBE_PORT=$PORT"
    echo "SCRIBE_TOKEN=$token"
    echo "SCRIBE_ENGINE=auto"
    echo "SCRIBE_MODEL=auto"
    echo "SCRIBE_LANGUAGE=auto"
    echo "SCRIBE_MAX_MB=25"
    echo "SCRIBE_PUBLIC_URL=$url"
  } > "$CONFIG.new"
  umask "$old_umask"
  chmod 600 "$CONFIG.new"
  mv "$CONFIG.new" "$CONFIG"
}

fill_plist() {
  # fill_plist TEMPLATE OUTPUT : substitutes the absolute paths (XML-escaped) with the venv python
  "$VENV/bin/python" - "$1" "$2" "$VENV/bin/python" "$APP_DIR/server.py" "$APP_DIR" "$LOG_FILE" <<'PY'
import sys
from xml.sax.saxutils import escape
tpl, out, python, server, workdir, logfile = sys.argv[1:7]
text = open(tpl, encoding="utf-8").read()
for key, val in (("__PYTHON__", python), ("__SERVER__", server), ("__WORKDIR__", workdir), ("__LOGFILE__", logfile)):
    text = text.replace(key, escape(val))
open(out, "w", encoding="utf-8").write(text)
PY
}

find_uv() {
  if command -v uv >/dev/null 2>&1; then command -v uv; return 0; fi
  local c
  for c in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv"; do
    if [[ -x "$c" ]]; then echo "$c"; return 0; fi
  done
  return 1
}

find_tailscale() {
  # Prints the path of the Tailscale command-line tool (the Mac app ships one), or nothing.
  local c
  for c in "$(command -v tailscale 2>/dev/null || true)" \
           "/Applications/Tailscale.app/Contents/MacOS/Tailscale" \
           "/opt/homebrew/bin/tailscale" "/usr/local/bin/tailscale"; do
    if [[ -n "$c" && -x "$c" ]]; then printf '%s' "$c"; return 0; fi
  done
  return 0
}

tailscale_running() {
  # tailscale_running TS : true when this Mac is signed in and connected
  "$1" status --json 2>/dev/null | grep -q '"BackendState":[[:space:]]*"Running"'
}

tailscale_host() {
  # tailscale_host TS PYTHON : prints this Mac's fixed Tailscale name (no trailing dot)
  "$1" status --json 2>/dev/null | "$2" -c 'import json,sys; print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))'
}

health_check() {
  # health_check URL : exit 0 if the server answers "ready":true. The token goes via a private header file.
  curl -fsS --max-time 5 -H "@$TMP_DIR/auth_header" "$1" 2>/dev/null | grep -q '"ready":[[:space:]]*true'
}

if [[ -n "${SCRIBE_INSTALL_SOURCE_ONLY:-}" ]]; then
  # shellcheck disable=SC2317
  return 0 2>/dev/null || exit 0   # lets the tests load the helpers above
fi

# ---------------------------------------------------------------- 1. checks and plan
ARCH="$(detect_arch)"
if (( PRINT_PLAN )); then describe_plan "$ARCH"; exit 0; fi

[[ "$(uname -s)" == "Darwin" ]] || die "this installer is for macOS only."

if is_rosetta && [[ -z "${SCRIBE_REEXEC:-}" ]]; then
  say "Apple Silicon detected while running under Rosetta: restarting natively."
  SCRIBE_REEXEC=1 exec arch -arm64 /bin/bash "$SRC_DIR/install.sh" "$@"
fi

MACOS_VERSION="$(sw_vers -productVersion 2>/dev/null || echo 0)"
if [[ "$ARCH" == "arm64" ]] && ! version_ge "$MACOS_VERSION" "13.5"; then
  die "Apple Silicon needs macOS 13.5 or newer for the MLX engine (you have $MACOS_VERSION)."
fi

step "Step 1 of 9: checking your Mac"
if [[ "$ARCH" == "arm64" ]]; then say "Apple Silicon (mlx-whisper, large-v3-turbo), macOS $MACOS_VERSION"
else say "Intel (faster-whisper, small.en), macOS $MACOS_VERSION"; fi

for f in server/server.py server/vocab.txt server/replacements.json shortcut/make_shortcut.py \
         launchd/local.scribe.server.plist.template tests/fixtures/hello.m4a \
         "server/requirements-$ARCH.txt"; do
  [[ -f "$SRC_DIR/$f" ]] || die "missing file in the Scribe folder: $f (was the whole folder copied?)"
done

TS=""
if true; then
  TS="$(find_tailscale)"
  if [[ -z "$TS" ]]; then
    die "Tailscale is not installed. Scribe uses it to give your Mac a fixed address you can reach from anywhere.
  1. Install the free Tailscale app from https://tailscale.com/download (Mac App Store or direct download).
  2. Open it and sign in. Then run this installer again."
  fi
  if ! tailscale_running "$TS"; then
    die "Tailscale is installed but not signed in or not connected. Open the Tailscale app, sign in, make sure it says Connected, then run this installer again."
  fi
fi

describe_plan "$ARCH"
say ""
confirm

TMP_DIR="$(mktemp -d "${TMPDIR:-/tmp}/scribe.XXXXXX")"
chmod 700 "$TMP_DIR"

# ---------------------------------------------------------------- 2. python environment
step "Step 2 of 9: Python environment (uv + Python 3.12 + packages)"
if UV="$(find_uv)"; then
  say "Using existing uv: $UV"
else
  say "Installing uv from https://astral.sh/uv/install.sh ..."
  curl -LsSf https://astral.sh/uv/install.sh | UV_NO_MODIFY_PATH=1 sh
  UV="$(find_uv)" || die "uv was installed but could not be found. Open a new Terminal window and run this again."
fi
mkdir -p "$APP_DIR" "$LOG_DIR" "$HOME/Library/LaunchAgents"
if [[ ! -x "$VENV/bin/python" ]]; then
  "$UV" venv --python 3.12 "$VENV"
fi
say "Installing Python packages (a few minutes the first time)..."
"$UV" pip install --python "$VENV/bin/python" -r "$SRC_DIR/server/requirements-$ARCH.txt"

# ---------------------------------------------------------------- 3. files and token
step "Step 3 of 9: copying the server and creating your settings"
cp "$SRC_DIR/server/server.py" "$APP_DIR/server.py"
[[ -f "$APP_DIR/vocab.txt" ]] || cp "$SRC_DIR/server/vocab.txt" "$APP_DIR/vocab.txt"
[[ -f "$APP_DIR/replacements.json" ]] || cp "$SRC_DIR/server/replacements.json" "$APP_DIR/replacements.json"
mkdir -p "$APP_DIR/fixtures"
cp "$SRC_DIR/tests/fixtures/hello.m4a" "$APP_DIR/fixtures/hello.m4a"
cp "$SRC_DIR/shortcut/make_shortcut.py" "$APP_DIR/make_shortcut.py"
cp "$SRC_DIR/launchd/local.scribe.server.plist.template" "$APP_DIR/plist.template"

TOKEN="$(config_get SCRIBE_TOKEN)"
if [[ -z "$TOKEN" || "$TOKEN" == "REPLACE_WITH_GENERATED_TOKEN" || $NEW_TOKEN -eq 1 ]]; then
  TOKEN="$(make_token)"
  say "Made a new access token."
  TOKEN_CHANGED=1
else
  say "Keeping your existing access token."
  TOKEN_CHANGED=0
fi
write_config "$TOKEN" "$(config_get SCRIBE_PUBLIC_URL)"

# ---------------------------------------------------------------- 4. model + smoke test
step "Step 4 of 9: downloading the Whisper model and testing it"
say "Progress bars below are normal. This is the slow step."
SCRIBE_CONFIG="$CONFIG" "$VENV/bin/python" "$APP_DIR/server.py" --selftest "$APP_DIR/fixtures/hello.m4a" \
  || die "the test transcription failed. See the messages above."

# ---------------------------------------------------------------- 5. launchd
step "Step 5 of 9: starting the server now and at every login"
fill_plist "$APP_DIR/plist.template" "$PLIST"
chmod 644 "$PLIST"
plutil -lint "$PLIST" >/dev/null || die "the LaunchAgent file is not valid: $PLIST"
UID_NUM="$(id -u)"
launchctl bootout "gui/$UID_NUM/$LABEL" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$UID_NUM" "$PLIST"
launchctl kickstart -k "gui/$UID_NUM/$LABEL"

printf 'Authorization: Bearer %s\n' "$TOKEN" > "$TMP_DIR/auth_header"
chmod 600 "$TMP_DIR/auth_header"
say "Waiting for the server to be ready (up to 120 s)..."
READY=0
for _ in $(seq 1 60); do
  if health_check "http://127.0.0.1:$PORT/health"; then READY=1; break; fi
  sleep 2
done
if (( ! READY )); then
  warn "the server did not answer. Last log lines:"
  tail -n 20 "$LOG_FILE" >&2 || true
  die "server not ready. Send the log lines above to whoever is helping you."
fi
say "Server is running."

# ---------------------------------------------------------------- 6. address
step "Step 6 of 9: giving your Mac a fixed address"
PUBLIC_URL=""
{
  TS_HOST="$(tailscale_host "$TS" "$VENV/bin/python")" || die "could not read this Mac's Tailscale name."
  [[ -n "$TS_HOST" ]] || die "Tailscale gave no name for this Mac. Check that MagicDNS is on at https://login.tailscale.com/admin/dns"
  PUBLIC_URL="https://$TS_HOST:$FUNNEL_PORT"
  say "Your fixed address: $PUBLIC_URL"
  say "Turning on Tailscale Funnel for port $PORT (public https port $FUNNEL_PORT)..."
  say "(If it prints a link, open it, approve Funnel / HTTPS for your account, and come back.)"
  ( "$TS" funnel --bg --https="$FUNNEL_PORT" "$PORT" > "$TMP_DIR/funnel.out" 2>&1 || true ) &
  FUNNEL_PID=$!
  READY_PUBLIC=0
  for _ in $(seq 1 90); do
    if health_check "$PUBLIC_URL/health"; then READY_PUBLIC=1; break; fi
    if ! kill -0 "$FUNNEL_PID" 2>/dev/null && [[ -s "$TMP_DIR/funnel.out" ]] && ! grep -q "http" "$TMP_DIR/funnel.out"; then :; fi
    sleep 2
  done
  if [[ -s "$TMP_DIR/funnel.out" ]]; then sed 's/^/    tailscale: /' "$TMP_DIR/funnel.out"; fi
  if (( READY_PUBLIC )); then
    say "Reached the server through $PUBLIC_URL: OK"
  else
    kill "$FUNNEL_PID" 2>/dev/null || true
    warn "could not reach $PUBLIC_URL from here yet. New Tailscale addresses can take a few minutes to start working."
    warn "The shortcut is still built for this address. See README.md, 'If it does not work'. Continuing."
  fi
  MAC_URL="$PUBLIC_URL/transcribe"
}
write_config "$TOKEN" "$PUBLIC_URL"

# ---------------------------------------------------------------- 7. question
step "Step 7 of 9: one optional question"
if [[ -t 0 && $ASSUME_YES -eq 0 && -z "${GROQ_KEY:-}" ]]; then
  say "Groq key (optional): lets dictation still work when this Mac is off or asleep."
  say "Your recording is then uploaded to Groq, a US company. Get a free key at console.groq.com > API Keys."
  say "Press Enter to skip. Nothing is shown while you type or paste."
  GROQ_KEY=""
  read -r -s -p "Groq key: " GROQ_KEY || GROQ_KEY=""
  echo
fi
GROQ_KEY="${GROQ_KEY:-}"
if [[ -z "$GROQ_KEY" ]]; then say "No Groq key: audio will never leave your devices, and there is no backup when the Mac is off."; fi

# ---------------------------------------------------------------- 8. shortcut
step "Step 8 of 9: building and signing the Shortcut"
UNSIGNED="$TMP_DIR/Scribe.unsigned.shortcut"
MAC_TOKEN="$TOKEN" GROQ_KEY="$GROQ_KEY" \
  "$VENV/bin/python" "$APP_DIR/make_shortcut.py" --mac-url "$MAC_URL" \
    --vocab-file "$APP_DIR/vocab.txt" --out "$UNSIGNED" >/dev/null
SIGNED=0
rm -f "$SHORTCUT_OUT"
if shortcuts sign -m people-who-know-me -i "$UNSIGNED" -o "$SHORTCUT_OUT" >/dev/null 2>"$TMP_DIR/sign.err"; then
  SIGNED=1
elif shortcuts sign -m anyone -i "$UNSIGNED" -o "$SHORTCUT_OUT" >/dev/null 2>>"$TMP_DIR/sign.err"; then
  SIGNED=1
fi
rm -f "$UNSIGNED"   # the unsigned file holds your secrets
if (( SIGNED )); then
  chmod 600 "$SHORTCUT_OUT"
  say "Signed: $SHORTCUT_OUT"
  say "Opening it in Shortcuts: click 'Add Shortcut'."
  open "$SHORTCUT_OUT" || warn "could not open it automatically; double-click the file above."
else
  warn "could not sign the Shortcut (is Shortcuts installed and are you signed in to iCloud?):"
  sed 's/^/    /' "$TMP_DIR/sign.err" >&2 || true
  warn "The server itself is already working; see README.md."
fi

# ---------------------------------------------------------------- 9. summary
step "Step 9 of 9: done"
cat <<SUMMARY

Server:    running, starts at login (label $LABEL)
Settings:  $CONFIG   (private; holds your token)
Log:       $LOG_FILE
Address:   $PUBLIC_URL

Next steps are in README.md (iPad part). Remember:
  - Leave this Mac on and awake while you want to dictate. In System Settings > Battery > Options,
    turn on "Prevent automatic sleeping on power adapter when the display is off" and set
    "Wake for network access" to "Only on Power Adapter" or "Always" (names vary by macOS version).
  - Never share the Shortcut file: it contains your access token${GROQ_KEY:+ and your Groq key}.
SUMMARY
if (( TOKEN_CHANGED == 0 )); then
  say "  - Your token did not change, so the Shortcut already on your iPad keeps working."
fi
