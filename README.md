# Scribe

Dictate on your iPad, get the text on your clipboard. Hold an AssistiveTouch button, speak, tap Stop, then paste. Speech is transcribed by [Handy](https://handy.computer) running on **your own Mac**; nothing goes to a third party unless you add the optional cloud backup (Alibaba Cloud, Qwen3-ASR).

How it works: a small server on your Mac hands the audio to Handy, which uses whatever model and languages you set up there (we suggest Qwen3-ASR for English + Chinese mixing). Tailscale Funnel gives it a public `https://<your-mac>.<your-tailnet>.ts.net:8443` address that belongs to you, so the iPad can reach it on any network. A long secret token is the lock: every request must carry it, and repeated wrong tokens get blocked.

You need a Mac with [Handy](https://handy.computer) installed and set up (open it once, pick a model and languages, let it download), an iPad on the same Apple ID with iCloud Shortcuts on, and a free [Tailscale](https://tailscale.com) account (installed and signed in on the Mac). About 5 minutes.

## No server at all (cloud only)

Open `docs/Scribe.shortcut` (also on the website) on your iPhone or iPad, tap **Add Shortcut**, and paste an [Alibaba Cloud Model Studio](https://modelstudio.console.alibabacloud.com) API key (Singapore region) when it asks. Leave the server address and token empty. Audio is uploaded to Alibaba Cloud and transcribed with Qwen3-ASR, billed per second of audio (about $0.13 per hour of speech at the time of writing).

## On Windows 10/11 (new, untested)

Install Tailscale, unzip Scribe, double-click `Install.bat` (or run `windows\install.ps1`). It prints an address and token; paste them into the shortcut when you add it. `windows\Status.ps1` checks it is online; `windows\uninstall.ps1` removes it.

## 1. On the Mac

1. Install [Handy](https://handy.computer), open it, choose a model and your spoken languages. Test that it dictates. Scribe depends on this.
2. Install Tailscale and sign in. Make sure MagicDNS and HTTPS certificates are on at <https://login.tailscale.com/admin/dns>.
3. Download this repo (green Code button > Download ZIP, or `git clone https://github.com/lgf2111/scribe.git`) and open Terminal in the folder.
4. Run:

   ```bash
   bash install.sh
   ```

   It lists what it will download, asks `Continue? [y/N]`, then sets up the server (it uses Handy's model, nothing else is downloaded), launch at login, Tailscale Funnel and the Shortcut. If Tailscale prints a link, open it and approve Funnel for your account.
5. Optional: paste an Alibaba Cloud Model Studio API key (Singapore region) when asked. It gives you transcription even when the Mac is off or asleep, but then your audio is uploaded to Alibaba Cloud (Qwen3-ASR). Press Return to skip.
6. The Shortcuts app opens with **Scribe**. Click **Add Shortcut**.

`bash install.sh --print-plan` shows what would happen without doing it. Re-running the installer upgrades and keeps your token (`--new-token` rotates it; then re-add the shortcut).

## 2. On the iPad

1. Open Shortcuts, tap **Scribe** once, and allow the Microphone and network prompts (choose **Always Allow**).
2. Settings > Accessibility > Touch > **AssistiveTouch**: turn it on. Under Custom Actions set **Single-Tap** to **Open Menu** and **Long Press** to **Shortcut > Scribe**. (Use any gesture you like.)
3. Use it: press and hold the AssistiveTouch button, speak, tap **Stop**, then paste into any text field. The notification shows the text.

## Keep it working

- Leave the Mac on and awake while you want to dictate. The server runs under `caffeinate`, which stops idle sleep while on power. Also set System Settings > Battery (or Energy) > Options: prevent automatic sleeping on the power adapter, and Wake for network access.
- **Never share your Shortcut file or `config.env`.** They contain your token (and cloud key).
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
