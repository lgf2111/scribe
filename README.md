# Scribe

Dictate on your iPhone or iPad, get the text on your clipboard. Hold an AssistiveTouch button, speak, tap Stop, then paste.

The shortcut records on the device, sends the audio straight to Alibaba Cloud (Qwen3-ASR), then has a Qwen text model (`qwen-flash`) remove filler words and smooth the wording, and puts the result on your clipboard and in a notification. If the cleanup step fails you still get the raw transcript. No server and no computer to leave on. Billed per second of audio to your own key (about $0.13 per hour of speech at the time of writing). It detects the language itself, including mixed English and Chinese.

## Set it up

1. Create an API key in [Alibaba Cloud Model Studio](https://modelstudio.console.alibabacloud.com). Choose the **Singapore** region.
2. Open `docs/Scribe.shortcut` (also on the website) on your iPhone or iPad, tap **Add Shortcut**, and paste the key when it asks.
3. Settings > Shortcuts > Advanced: turn on **Allow Sharing Large Amounts of Data** (recordings are big).
4. Open Shortcuts, tap **Scribe** once, and allow the Microphone and network prompts (choose **Always Allow**).
5. Settings > Accessibility > Touch > **AssistiveTouch**: turn it on. Under Custom Actions set **Single-Tap** to **Open Menu** and **Long Press** to **Shortcut > Scribe**.

Use it: press and hold the AssistiveTouch button, speak, tap **Stop**, then paste into any text field.

If transcription fails, the alert shows the cloud's error and the recording stays in iCloud Drive > Shortcuts > `scribe_last.m4a`.

## Development

`shortcut/make_shortcut.py` builds the shortcut. Rebuild and sign the public, secret-free copy on a Mac:

```bash
python3 shortcut/make_shortcut.py --out u.shortcut
shortcuts sign -m anyone -i u.shortcut -o docs/Scribe.shortcut && rm u.shortcut
```

Setting `DASHSCOPE_KEY` in the environment bakes the key in instead of asking for it. Never share that file.

```bash
python3 -m venv .venv && .venv/bin/pip install pytest && .venv/bin/pytest tests -q
```
