# Scribe

Dictate on your iPad, get the text on your clipboard. Hold an AssistiveTouch button, speak, tap Stop, then paste. Speech is transcribed by Whisper running on **your own Mac**; nothing goes to a third party unless you add the optional Groq backup.

How it works: a small server on your Mac runs Whisper. Tailscale Funnel gives it a public `https://<your-mac>.<your-tailnet>.ts.net:8443` address that belongs to you, so the iPad can reach it on any network. A long secret token is the lock: every request must carry it, and repeated wrong tokens get blocked.

You need a Mac (Apple Silicon recommended, macOS 13.5+), an iPad on the same Apple ID with iCloud Shortcuts on, and a free [Tailscale](https://tailscale.com) account (installed and signed in on the Mac). About 10 minutes, mostly a 1.6 GB model download.

## No server at all (Groq only)

Open `docs/Scribe.shortcut` (also on the website) on your iPhone or iPad, tap **Add Shortcut**, and paste a free [Groq](https://console.groq.com) key when it asks. Leave the server address and token empty. Audio is uploaded to Groq.

## On Windows 10/11 (new, untested)

Install Tailscale, unzip Scribe, double-click `Install.bat` (or run `windows\install.ps1`). It prints an address and token; paste them into the shortcut when you add it. `windows\Status.ps1` checks it is online; `windows\uninstall.ps1` removes it.

## 1. On the Mac

1. Install Tailscale and sign in. Make sure MagicDNS and HTTPS certificates are on at <https://login.tailscale.com/admin/dns>.
2. Download this repo (green Code button > Download ZIP, or `git clone https://github.com/lgf2111/scribe.git`) and open Terminal in the folder.
3. Run:

   ```bash
   bash install.sh
   ```

   It lists what it will download, asks `Continue? [y/N]`, then sets up the server, the Whisper model, launch at login, Tailscale Funnel and the Shortcut. If Tailscale prints a link, open it and approve Funnel for your account.
4. Optional: paste a free [Groq](https://console.groq.com) API key when asked. It gives you transcription even when the Mac is off or asleep, but then your audio is uploaded to Groq. Press Return to skip.
5. The Shortcuts app opens with **Scribe**. Click **Add Shortcut**.

`bash install.sh --print-plan` shows what would happen without doing it. Re-running the installer upgrades and keeps your token (`--new-token` rotates it; then re-add the shortcut).

## 2. On the iPad

1. Open Shortcuts, tap **Scribe** once, and allow the Microphone and network prompts (choose **Always Allow**).
2. Settings > Accessibility > Touch > **AssistiveTouch**: turn it on. Under Custom Actions set **Single-Tap** to **Open Menu** and **Long Press** to **Shortcut > Scribe**. (Use any gesture you like.)
3. Use it: press and hold the AssistiveTouch button, speak, tap **Stop**, then paste into any text field. The notification shows the text.

## Keep it working

- Leave the Mac on and awake while you want to dictate. The server runs under `caffeinate`, which stops idle sleep while on power. Also set System Settings > Battery (or Energy) > Options: prevent automatic sleeping on the power adapter, and Wake for network access.
- **Never share your Shortcut file or `config.env`.** They contain your token (and Groq key).
- Teach it your words by editing `vocab.txt` in `~/Library/Application Support/Scribe`, then `launchctl kickstart -k gui/$(id -u)/local.scribe.server`.

## If it does not work

- **Server check on the Mac.** Replace TOKEN with the value of `SCRIBE_TOKEN` in `~/Library/Application Support/Scribe/config.env`:
  `curl -H "Authorization: Bearer TOKEN" https://<your-mac>.<tailnet>.ts.net:8443/health` (should print `"ready": true`). The log is `~/Library/Logs/Scribe/server.log`.
- **New Funnel address not reachable yet.** First-time Tailscale HTTPS certificates can take a few minutes. Run `tailscale funnel status` to confirm the Funnel is on.
- **Your Funnel on port 443 is untouched.** Scribe only uses port 8443.
- **Shortcut will not import.** Open `~/Library/Application Support/Scribe/Scribe.shortcut` directly, or AirDrop it to the iPad.

## Uninstall

```bash
bash uninstall.sh
```

Then delete the shortcut in the Shortcuts app.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -r server/requirements-test.txt && .venv/bin/pytest tests -q
```
