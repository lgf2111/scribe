#!/usr/bin/env python3
"""Generate the "Scribe" Shortcut as an unsigned .shortcut file.

The file is a binary property list in the WFWorkflow format.  The action
identifiers and parameter keys come from the Cherri compiler sources (see
action_ids.md).  Nothing here is signed: on the Mac, install.sh signs the
result with `shortcuts sign`.

Usage (secrets are better passed through the environment than the command line):

    MAC_TOKEN=... DASHSCOPE_KEY=... \\
      python3 make_shortcut.py --mac-url https://my-mac.tailnet.ts.net:8443/transcribe --out "Scribe.unsigned.shortcut"

    python3 make_shortcut.py --placeholders --out test.shortcut     # for tests

Values (command line option, then environment variable):
    --mac-url   MAC_URL     full public URL of this Mac's server, ending in /transcribe (required)
    --token     MAC_TOKEN   bearer token for the Mac server (required)
    --dashscope-key  DASHSCOPE_KEY   Alibaba Cloud Model Studio key (Qwen3-ASR); empty = no cloud fallback
Placeholders (--placeholders) write __HOSTNAME__, __TOKEN__ and
__DASHSCOPE_KEY__ as plain text and keep every optional step, so tests see the full shape.
"""
from __future__ import annotations

import argparse
import os
import plistlib
import sys
import uuid
from pathlib import Path

OBJ = "￼"  # object replacement character: marks where a variable sits inside text

PREFIX = "is.workflow.actions."

# condition codes (Cherri shortcut.go, `conditions`)
C_BEFORE, C_IS, C_NOT, C_AFTER, C_HAS, C_EMPTY, C_CONTAINS = 0, 4, 5, 2, 100, 101, 99

SKIP_MINUTES = 15
RECOVER_MINUTES = 10
VAULT = {
    "pending": "scribe_pending.txt",
    "skip": "scribe_skip_until.txt",
    "last": "scribe_last.m4a",
}
# Qwen3-ASR-Flash, OpenAI-compatible chat endpoint, international (Singapore) region
QWEN_URL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"
QWEN_MODEL = "qwen3-asr-flash"
DATE_FORMAT = "yyyy-MM-dd'T'HH:mm:ssXXX"  # ISO 8601 with offset, e.g. 2026-11-25T14:30:00+08:00


# ---------------------------------------------------------------- value helpers
def v_var(name: str) -> dict:
    return {"Type": "Variable", "VariableName": name}


def v_out(uid: str, name: str) -> dict:
    return {"Type": "ActionOutput", "OutputUUID": uid, "OutputName": name}


V_CURRENT_DATE = {"Type": "CurrentDate"}


def att(value: dict) -> dict:
    return {"Value": value, "WFSerializationType": "WFTextTokenAttachment"}


def tstr(*parts) -> dict:
    """Text with inline variables. Parts are str or value dicts (variable / output)."""
    text, ranges = "", {}
    for p in parts:
        if isinstance(p, str):
            text += p
        else:
            pos = len(text.encode("utf-16-le")) // 2
            ranges["{%d, 1}" % pos] = p
            text += OBJ
    value = {"string": text}
    if ranges:
        value["attachmentsByRange"] = ranges
    return {"Value": value, "WFSerializationType": "WFTextTokenString"}


def dict_item(key: str, value) -> dict:
    if isinstance(value, dict) and value.get("__file__"):
        wf = {"Value": att(value["__file__"]), "WFSerializationType": "WFTokenAttachmentParameterState"}
        return {"WFItemType": 5, "WFKey": tstr(key), "WFValue": wf}
    parts = value if isinstance(value, (list, tuple)) else [value]
    return {"WFItemType": 0, "WFKey": tstr(key), "WFValue": tstr(*parts)}


def field_dict(items: list) -> dict:
    return {"Value": {"WFDictionaryFieldValueItems": items}, "WFSerializationType": "WFDictionaryFieldValue"}


# ---------------------------------------------------------------- builder
class Shortcut:
    def __init__(self):
        self.actions: list[dict] = []
        self._n = 0
        self._open: list[str] = []
        self.questions: list[dict] = []  # import questions: asked when the shortcut is added

    # core ---------------------------------------------------------------
    def add(self, ident: str, params: dict | None = None, out: str | None = None) -> dict | None:
        """Append an action. If `out` is given the action gets a UUID and that custom output
        name; the returned value dict refers to its output."""
        params = dict(params or {})
        ref = None
        if out:
            uid = str(uuid.uuid4()).upper()
            params["UUID"] = uid
            params["CustomOutputName"] = out
            ref = v_out(uid, out)
        self.actions.append({"WFWorkflowActionIdentifier": PREFIX + ident, "WFWorkflowActionParameters": params})
        return ref

    def out(self, base: str) -> str:
        self._n += 1
        return f"{base} {self._n}"

    # variables ----------------------------------------------------------
    def set_var(self, name: str, value: dict) -> None:
        self.add("setvariable", {"WFVariableName": name, "WFInput": att(value),
                                 "WFSerializationType": "WFTextTokenAttachment"})

    def text(self, content, out: str | None = None) -> dict:
        parts = content if isinstance(content, (list, tuple)) else [content]
        text_value = parts[0] if (len(parts) == 1 and isinstance(parts[0], str)) else tstr(*parts)
        return self.add("gettext", {"WFTextActionText": text_value}, out or self.out("Text"))

    def text_var(self, name: str, content) -> None:
        self.set_var(name, self.text(content))

    # control flow -------------------------------------------------------
    def _if(self, params: dict) -> None:
        gid = str(uuid.uuid4()).upper()
        self._open.append(gid)
        self.add("conditional", {"GroupingIdentifier": gid, "WFControlFlowMode": 0, **params})

    def if_value(self, var_name: str, has_value: bool = True) -> None:
        self._if({"WFCondition": C_HAS if has_value else C_EMPTY,
                  "WFInput": {"Type": "Variable", "Variable": att(v_var(var_name))}})

    def if_text(self, var_name: str, text_value, is_not: bool = False) -> None:
        parts = text_value if isinstance(text_value, (list, tuple)) else [text_value]
        self._if({"WFCondition": C_NOT if is_not else C_IS,
                  "WFInput": {"Type": "Variable", "Variable": att(v_var(var_name))},
                  "WFConditionalActionString": tstr(*parts)})

    def if_contains(self, var_name: str, text_value: str) -> None:
        self._if({"WFCondition": C_CONTAINS,
                  "WFInput": {"Type": "Variable", "Variable": att(v_var(var_name))},
                  "WFConditionalActionString": tstr(text_value)})

    def if_current_date_before(self, date_var: str) -> None:
        self._if({"WFCondition": C_BEFORE,
                  "WFInput": {"Type": "Variable", "Variable": att(V_CURRENT_DATE)},
                  "WFDate": att(v_var(date_var))})

    def end_if(self) -> None:
        gid = self._open.pop()
        self.add("conditional", {"GroupingIdentifier": gid, "WFControlFlowMode": 2,
                                 "UUID": str(uuid.uuid4()).upper()})

    # actions ------------------------------------------------------------
    def get_file(self, path: str) -> dict:
        return self.add("documentpicker.open", {"WFGetFilePath": path, "WFFileErrorIfNotFound": False},
                        self.out("File"))

    def detect_text(self, value: dict) -> dict:
        return self.add("detect.text", {"WFInput": att(value)}, self.out("Text from Input"))

    def detect_date(self, value: dict) -> dict:
        return self.add("detect.date", {"WFInput": att(value)}, self.out("Dates"))

    def current_date(self) -> dict:
        return self.add("date", {"WFDateActionMode": "Current Date"}, self.out("Date"))

    def adjust_date(self, date_value: dict, minutes: int) -> dict:
        return self.add("adjustdate", {
            "WFDate": tstr(date_value),
            "WFAdjustOperation": "Add",
            "WFDuration": {"Value": {"Magnitude": str(minutes), "Unit": "min"},
                           "WFSerializationType": "WFQuantityFieldValue"},
        }, self.out("Adjusted Date"))

    def format_date(self, date_value: dict) -> dict:
        return self.add("format.date", {
            "WFDate": tstr(date_value),
            "WFDateFormatStyle": "Custom",
            "WFDateFormat": DATE_FORMAT,
            "WFTimeFormatStyle": "None",
        }, self.out("Formatted Date"))

    def set_name(self, value: dict, name: str) -> dict:
        return self.add("setitemname", {"WFInput": att(value), "WFName": name,
                                        "WFDontIncludeFileExtension": False}, self.out("Renamed Item"))

    def save_file(self, value: dict) -> None:
        # WFFileDestinationPath is deliberately left out: see action_ids.md.
        self.add("documentpicker.save", {"WFInput": att(value), "WFAskWhereToSave": False,
                                         "WFSaveFileOverwrite": True})

    def write_file(self, filename: str, content_value: dict) -> None:
        self.save_file(self.set_name(content_value, filename))

    def notify(self, title: str | None, *body_parts) -> None:
        params = {"WFNotificationActionBody": tstr(*body_parts)}
        if title:
            params["WFNotificationActionTitle"] = title
        self.add("notification", params)

    def alert(self, title: str, *body_parts) -> None:
        self.add("alert", {"WFAlertActionTitle": title, "WFAlertActionMessage": tstr(*body_parts),
                           "WFAlertActionCancelButtonShown": False})

    def stop(self) -> None:
        self.add("exit")

    def dict_value(self, source_var: str, key: str) -> dict:
        return self.add("getvalueforkey", {"WFInput": att(v_var(source_var)), "WFDictionaryKey": key,
                                           "WFGetDictionaryValueType": "Value"}, self.out("Dictionary Value"))

    def base64(self, value: dict) -> dict:
        return self.add("base64encode", {"WFInput": att(value), "WFEncodeMode": "Encode", "WFBase64LineBreakMode": "None"}, self.out("Base64 Encoded"))

    def post_json_text(self, url: str, bearer_var: str, body_var: str) -> dict:
        """POST the text in `body_var` as the raw request body, labelled as JSON."""
        headers = field_dict([dict_item("Authorization", ["Bearer ", v_var(bearer_var)]),
                              dict_item("Content-Type", "application/json")])
        return self.add("downloadurl", {
            "WFURL": tstr(url), "WFHTTPMethod": "POST", "WFHTTPBodyType": "File",
            "WFRequestVariable": att(v_var(body_var)), "WFHTTPHeaders": headers}, self.out("Contents of URL"))

    def post_form(self, url_parts: list, bearer_var: str, fields: list) -> dict:
        headers = field_dict([dict_item("Authorization", ["Bearer ", v_var(bearer_var)])])
        body = field_dict([dict_item(k, v) for k, v in fields])
        return self.add("downloadurl", {
            "WFURL": tstr(*url_parts), "WFHTTPMethod": "POST", "WFHTTPBodyType": "Form",
            "WFHTTPHeaders": headers, "WFFormValues": body}, self.out("Contents of URL"))


# ---------------------------------------------------------------- the workflow
def build(values: dict, placeholders: bool, template: bool = False) -> Shortcut:
    """template=True: a secret-free shortcut that asks for the cloud key, server address and token when added."""
    s = Shortcut()
    placeholders = placeholders or template
    has_cloud = placeholders or bool(values["dashscope_key"])

    # 4.1 config block ------------------------------------------------------
    def config_var(name: str, prompt: str, default: str = "") -> None:
        if template:
            s.questions.append({"ActionIndex": len(s.actions), "Category": "Parameter",
                                "ParameterKey": "WFTextActionText", "Text": prompt, "DefaultValue": default})
        key = {"MAC_URL": "mac_url", "MAC_TOKEN": "token", "DASHSCOPE_KEY": "dashscope_key"}[name]
        s.text_var(name, values.get(key, default))

    config_var("DASHSCOPE_KEY", "Alibaba Cloud Model Studio API key (Singapore region), used when your own server is off. "
               "Leave empty only if you run your own Scribe server.")
    config_var("MAC_URL", "Your own server's address, ending in /transcribe. Leave empty to use the cloud only.")
    config_var("MAC_TOKEN", "Your own server's access token. Leave empty to use the cloud only.")
    s.text_var("Recovered", "no")
    s.text_var("Result", "")  # empty start so "Result has no value" is well defined

    # A. crash recovery -----------------------------------------------------
    s.set_var("Pending", s.detect_text(s.get_file(VAULT["pending"])))
    s.if_value("Pending")
    s.if_text("Pending", "none", is_not=True)
    s.write_file(VAULT["pending"], s.text("none"))  # clear the marker: recover only once
    s.write_file(VAULT["skip"], s.format_date(s.adjust_date(s.current_date(), SKIP_MINUTES)))
    s.set_var("RecoverDeadline", s.adjust_date(s.detect_date(v_var("Pending")), RECOVER_MINUTES))
    s.set_var("LastAudio", s.get_file(VAULT["last"]))
    s.notify(None, f"Mac didn't answer last time. Using cloud for {SKIP_MINUTES} min.")
    s.if_value("LastAudio")
    s.if_current_date_before("RecoverDeadline")
    s.set_var("Audio", v_var("LastAudio"))
    s.text_var("Recovered", "yes")
    s.notify(None, "Re-sending your last recording.")
    s.end_if()
    s.end_if()
    s.end_if()
    s.end_if()

    # B. record -------------------------------------------------------------
    s.if_text("Recovered", "no")
    rec = s.add("recordaudio", {"WFRecordingCompression": "Normal", "WFRecordingStart": "Immediately"},
                "Recorded Audio")
    named = s.set_name(rec, VAULT["last"])
    s.set_var("Audio", named)
    s.save_file(named)
    s.end_if()

    # C. route decision -----------------------------------------------------
    s.text_var("UseMac", "yes")
    if has_cloud:
        s.set_var("SkipText", s.detect_text(s.get_file(VAULT["skip"])))
        s.if_value("SkipText")
        s.set_var("SkipUntil", s.detect_date(v_var("SkipText")))
        s.if_current_date_before("SkipUntil")
        s.text_var("UseMac", "no")
        s.end_if()
        s.end_if()
        if placeholders:
            s.if_value("DASHSCOPE_KEY", has_value=False)
            s.text_var("UseMac", "yes")
            s.end_if()
        if template:
            s.if_value("MAC_URL", has_value=False)
            s.text_var("UseMac", "no")
            s.end_if()

    # "does not have any value" is unreliable in Shortcuts, so track success in a plain text flag
    s.text_var("Done", "no")

    # D. Mac attempt --------------------------------------------------------
    s.if_text("UseMac", "yes")
    s.write_file(VAULT["pending"], s.format_date(s.current_date()))  # arm the marker
    resp = s.post_form([v_var("MAC_URL")], "MAC_TOKEN", [("file", {"__file__": v_var("Audio")})])
    s.set_var("MacResponse", resp)
    s.write_file(VAULT["pending"], s.text("none"))  # disarm: only reached if the call returned
    s.set_var("Result", s.dict_value("MacResponse", "text"))
    s.text_var("Source", "your Mac")
    s.if_value("Result")
    s.text_var("Done", "yes")
    s.end_if()
    s.if_text("Done", "yes", is_not=True)
    s.set_var("MacError", s.dict_value("MacResponse", "error"))
    if has_cloud:
        s.notify(None, "Mac server error: ", v_var("MacError"), ". Trying cloud...")
    s.end_if()
    s.end_if()

    # E. cloud fallback -----------------------------------------------------
    s.if_text("Done", "yes", is_not=True)
    no_cloud_msg = "Mac unavailable and no cloud key set. Recording saved as scribe_last.m4a."
    if placeholders:
        s.if_value("DASHSCOPE_KEY", has_value=False)
        s.alert("Scribe", no_cloud_msg)
        s.stop()
        s.end_if()
    if has_cloud:
        # Qwen wants JSON with the audio inline as a base64 data URL. No language is sent: it detects
        # and handles mixed languages itself.
        s.set_var("AudioB64", s.base64(v_var("Audio")))
        s.text_var("QwenBody", ['{"model":"%s","stream":false,"messages":[{"role":"user","content":[{"type":"input_audio",'
                                '"input_audio":{"data":"data:audio/mp4;base64,' % QWEN_MODEL, v_var("AudioB64"), '"}}]}]}'])
        s.set_var("QwenResponse", s.post_json_text(QWEN_URL, "DASHSCOPE_KEY", "QwenBody"))
        s.set_var("QwenChoices", s.dict_value("QwenResponse", "choices"))
        s.set_var("QwenChoice", s.add("getitemfromlist", {"WFInput": att(v_var("QwenChoices")),
                                                          "WFItemSpecifier": "First Item"}, s.out("First Item")))
        s.set_var("QwenMessage", s.dict_value("QwenChoice", "message"))
        s.set_var("Result", s.dict_value("QwenMessage", "content"))
        s.text_var("Source", "the cloud (Qwen)")
        s.if_value("Result")
        s.text_var("Done", "yes")
        s.end_if()
        s.if_text("Done", "yes", is_not=True)
        s.set_var("QwenError", s.dict_value("QwenResponse", "error"))
        s.set_var("QwenMessage2", s.dict_value("QwenError", "message"))
        s.alert("Scribe", "Transcription failed: ", v_var("QwenMessage2"),
                ". Your recording is saved in iCloud Drive > Shortcuts > scribe_last.m4a.")
        s.stop()
        s.end_if()
    else:
        s.alert("Scribe", "Mac unavailable (", v_var("MacError"), "). No cloud key set. "
                "Recording saved as scribe_last.m4a.")
        s.stop()
    s.end_if()

    # F. deliver ------------------------------------------------------------
    trimmed = s.add("text.trimwhitespace", {"WFInput": tstr(v_var("Result"))}, "Trimmed Text")
    s.set_var("Result", trimmed)
    s.add("setclipboard", {"WFInput": att(v_var("Result")), "WFLocalOnly": False})
    s.notify("Dictation copied", "Transcribed on ", v_var("Source"), ":\n", v_var("Result"))
    assert not s._open, "unbalanced If blocks"
    return s


CONTENT_CLASSES = sorted([
    "WFAppContentItem", "WFAppStoreAppContentItem", "WFArticleContentItem", "WFContactContentItem",
    "WFDateContentItem", "WFEmailAddressContentItem", "WFFolderContentItem", "WFGenericFileContentItem",
    "WFImageContentItem", "WFiTunesProductContentItem", "WFLocationContentItem", "WFDCMapsLinkContentItem",
    "WFAVAssetContentItem", "WFPDFContentItem", "WFPhoneNumberContentItem", "WFRichTextContentItem",
    "WFSafariWebPageContentItem", "WFStringContentItem", "WFDictionaryContentItem", "WFNumberContentItem",
    "WFURLContentItem",
])


def to_plist(shortcut: Shortcut) -> bytes:
    doc = {
        "WFWorkflowActions": shortcut.actions,
        "WFWorkflowClientVersion": "4033.0.4.3",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowIcon": {"WFWorkflowIconStartColor": 946986751, "WFWorkflowIconGlyphNumber": 59780},
        "WFWorkflowImportQuestions": shortcut.questions,
        "WFWorkflowTypes": [],
        "WFWorkflowInputContentItemClasses": CONTENT_CLASSES,
        "WFWorkflowHasShortcutInputVariables": False,
    }
    return plistlib.dumps(doc, fmt=plistlib.FMT_BINARY)


# ---------------------------------------------------------------- CLI
def resolve_values(ns: argparse.Namespace) -> dict:
    if ns.placeholders:
        return {"mac_url": "https://__HOSTNAME__/transcribe", "token": "__TOKEN__",
                "dashscope_key": "__DASHSCOPE_KEY__"}

    def pick(opt, env):
        return opt if opt is not None else os.environ.get(env, "")

    token = pick(ns.token, "MAC_TOKEN")
    mac_url = pick(ns.mac_url, "MAC_URL")
    if not mac_url:
        sys.exit("error: give --mac-url (or MAC_URL)")
    if not token or token.startswith("REPLACE_WITH") or "__TOKEN__" in token:
        sys.exit("error: a real MAC_TOKEN is required")
    if not mac_url.startswith("https://"):
        sys.exit("error: MAC_URL must start with https:// (the address is public)")
    return {"mac_url": mac_url, "token": token,
            "dashscope_key": pick(ns.dashscope_key, "DASHSCOPE_KEY")}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="Scribe.unsigned.shortcut")
    ap.add_argument("--placeholders", action="store_true")
    ap.add_argument("--template", action="store_true", help="secret-free shortcut that asks for the keys when added")
    ap.add_argument("--mac-url")
    ap.add_argument("--token")
    ap.add_argument("--dashscope-key")
    ns = ap.parse_args(argv)

    values = {"mac_url": "", "token": "", "dashscope_key": ""} if ns.template else resolve_values(ns)
    data = to_plist(build(values, ns.placeholders, ns.template))
    out = Path(ns.out)
    out.write_bytes(data)
    os.chmod(out, 0o600)  # real builds contain secrets
    print(f"wrote {out} ({len(data)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
