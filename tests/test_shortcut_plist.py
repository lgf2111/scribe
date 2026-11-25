"""Structure checks for the generated Shortcut plist. Run: pytest tests -q"""
import plistlib
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SHORTCUT_DIR = ROOT / "shortcut"
sys.path.insert(0, str(SHORTCUT_DIR))
import make_shortcut as ms  # noqa: E402

IDS_DOC = (SHORTCUT_DIR / "action_ids.md").read_text(encoding="utf-8")
VOCAB = " ".join((ROOT / "server" / "vocab.txt").read_text().split())
REAL = {"mac_url": "https://testmac.example.ts.net:8443/transcribe", "token": "tok-for-tests-0123",
        "groq_key": "groq-key-for-tests-0123"}


def load(values=None, placeholders=False):
    values = values or {"mac_url": "https://__HOSTNAME__/transcribe", "token": "__TOKEN__",
                        "groq_key": "__GROQ_KEY__"}
    return plistlib.loads(ms.to_plist(ms.build(values, VOCAB, placeholders)))


def walk(obj):
    yield obj
    if isinstance(obj, dict):
        for v in obj.values():
            yield from walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from walk(v)


def action_name(a):
    return a["WFWorkflowActionIdentifier"].removeprefix(ms.PREFIX)


VARIANTS = {
    "placeholders": lambda: load(placeholders=True),
    "real": lambda: load(REAL),
    "no_groq": lambda: load({**REAL, "groq_key": ""}),
    }


@pytest.fixture(params=list(VARIANTS))
def doc(request):
    return VARIANTS[request.param]()


def test_top_level_keys(doc):
    for key in ("WFWorkflowActions", "WFWorkflowClientVersion", "WFWorkflowMinimumClientVersion",
                "WFWorkflowIcon", "WFWorkflowImportQuestions", "WFWorkflowTypes",
                "WFWorkflowInputContentItemClasses"):
        assert key in doc, key
    assert doc["WFWorkflowImportQuestions"] == [] and doc["WFWorkflowTypes"] == []


def test_every_identifier_is_documented(doc):
    for a in doc["WFWorkflowActions"]:
        ident = a["WFWorkflowActionIdentifier"]
        assert ident.startswith(ms.PREFIX)
        assert f"`{ident}`" in IDS_DOC, f"{ident} missing from action_ids.md"


def test_every_parameter_key_is_documented(doc):
    generic = {"UUID", "CustomOutputName"}
    for a in doc["WFWorkflowActions"]:
        for key in a["WFWorkflowActionParameters"]:
            if key not in generic:
                assert f"`{key}`" in IDS_DOC, f"{key} ({a['WFWorkflowActionIdentifier']}) missing from action_ids.md"


def test_output_references_point_to_earlier_actions(doc):
    seen = set()
    for a in doc["WFWorkflowActions"]:
        p = a["WFWorkflowActionParameters"]
        for node in walk({k: v for k, v in p.items() if k not in ("UUID", "CustomOutputName")}):
            if isinstance(node, dict) and node.get("Type") == "ActionOutput":
                assert node["OutputUUID"] in seen, "reference to a later or unknown action output"
        if "UUID" in p:
            seen.add(p["UUID"])


def test_variables_are_set_before_use(doc):
    defined = set()
    for a in doc["WFWorkflowActions"]:
        p = a["WFWorkflowActionParameters"]
        for node in walk(p):
            if isinstance(node, dict) and node.get("Type") == "Variable" and "VariableName" in node:
                assert node["VariableName"] in defined, f"{node['VariableName']} used before it is set"
        if action_name(a) == "setvariable":
            defined.add(p["WFVariableName"])


def test_if_groups_balanced(doc):
    stack = []
    for a in doc["WFWorkflowActions"]:
        if action_name(a) != "conditional":
            continue
        p = a["WFWorkflowActionParameters"]
        mode, gid = p["WFControlFlowMode"], p["GroupingIdentifier"]
        if mode == 0:
            assert "WFCondition" in p and "WFInput" in p
            stack.append(gid)
        elif mode == 1:
            assert stack and stack[-1] == gid
        else:
            assert stack and stack.pop() == gid
    assert not stack


def test_text_values_and_attachment_ranges_consistent(doc):
    for node in walk(doc["WFWorkflowActions"]):
        if isinstance(node, dict) and node.get("WFSerializationType") == "WFTextTokenString":
            value = node["Value"]
            text = value["string"]
            ranges = value.get("attachmentsByRange", {})
            assert text.count(ms.OBJ) == len(ranges)
            units = text.encode("utf-16-le")
            for key in ranges:
                pos = int(re.match(r"\{(\d+), 1\}", key).group(1))
                assert units[pos * 2:pos * 2 + 2].decode("utf-16-le") == ms.OBJ


def test_config_block_and_required_actions():
    d = load(placeholders=True)
    texts = [a["WFWorkflowActionParameters"].get("WFTextActionText") for a in d["WFWorkflowActions"]]
    joined = " ".join(t for t in texts if isinstance(t, str))
    for needle in ("__HOSTNAME__", "__TOKEN__", "__GROQ_KEY__", "whisper-large-v3-turbo"):
        assert needle in joined, needle
    names = [action_name(a) for a in d["WFWorkflowActions"]]
    for needed in ("recordaudio", "downloadurl", "setclipboard", "notification", "alert", "exit",
                   "documentpicker.open", "documentpicker.save", "adjustdate", "format.date", "detect.date"):
        assert needed in names, needed
    assert names.count("downloadurl") == 2


def test_mac_request_shape():
    d = load(REAL)
    reqs = [a["WFWorkflowActionParameters"] for a in d["WFWorkflowActions"] if action_name(a) == "downloadurl"]
    mac, groq = reqs
    assert mac["WFHTTPMethod"] == "POST" and mac["WFHTTPBodyType"] == "Form"
    hdr = mac["WFHTTPHeaders"]["Value"]["WFDictionaryFieldValueItems"][0]
    assert hdr["WFKey"]["Value"]["string"] == "Authorization"
    assert hdr["WFValue"]["Value"]["string"].startswith("Bearer ")
    form = mac["WFFormValues"]["Value"]["WFDictionaryFieldValueItems"]
    assert [i["WFItemType"] for i in form] == [5]
    assert form[0]["WFKey"]["Value"]["string"] == "file"
    gform = groq["WFFormValues"]["Value"]["WFDictionaryFieldValueItems"]
    keys = [i["WFKey"]["Value"]["string"] for i in gform]
    assert keys == ["file", "model", "prompt", "response_format", "temperature"]
    assert groq["WFURL"]["Value"]["string"] == "https://api.groq.com/openai/v1/audio/transcriptions"


def test_optional_steps_dropped_when_values_empty():
    def idents(d):
        return [action_name(a) for a in d["WFWorkflowActions"]]

    assert idents(VARIANTS["no_groq"]()).count("downloadurl") == 1
    assert idents(VARIANTS["no_groq"]()).count("downloadurl") == 1
    blob = ms.to_plist(ms.build({**REAL, "groq_key": ""}, VOCAB, False))
    assert b"api.groq.com" not in blob


def test_no_secret_lookalikes_in_placeholder_build():
    values = {"mac_url": "https://__HOSTNAME__/transcribe", "token": "__TOKEN__",
              "groq_key": "__GROQ_KEY__"}
    blob = ms.to_plist(ms.build(values, VOCAB, True))
    assert not re.search(rb"gs" + rb"k_[A-Za-z0-9]{20,}", blob)
    assert not re.search(rb"[0-9a-f]{40,}", blob)


def test_cli_placeholder_and_real_modes(tmp_path):
    out = tmp_path / "ph.shortcut"
    subprocess.run([sys.executable, str(SHORTCUT_DIR / "make_shortcut.py"), "--placeholders", "--out", str(out)],
                   check=True, capture_output=True)
    assert plistlib.loads(out.read_bytes())["WFWorkflowActions"]
    out2 = tmp_path / "real.shortcut"
    env = {"MAC_TOKEN": "env-token-xyz", "GROQ_KEY": "", "PATH": "/usr/bin:/bin"}
    subprocess.run([sys.executable, str(SHORTCUT_DIR / "make_shortcut.py"), "--mac-url", "https://macbook.example.ts.net:8443/transcribe", "--out", str(out2)],
                   check=True, capture_output=True, env=env)
    blob = out2.read_bytes()
    assert b"env-token-xyz" in blob and b"macbook.example.ts.net:8443" in blob
    assert (out2.stat().st_mode & 0o777) == 0o600
    bad = subprocess.run([sys.executable, str(SHORTCUT_DIR / "make_shortcut.py"), "--mac-url", "http://m/transcribe",
                          "--out", str(tmp_path / "x")], capture_output=True, env={"PATH": "/usr/bin:/bin"})
    assert bad.returncode != 0 and not (tmp_path / "x").exists()


def test_template_asks_for_keys_and_holds_no_secrets():
    d = plistlib.loads(ms.to_plist(ms.build({"mac_url": "", "token": "", "groq_key": ""}, VOCAB, False, True)))
    qs = d["WFWorkflowImportQuestions"]
    assert len(qs) == 3
    for q in qs:
        a = d["WFWorkflowActions"][q["ActionIndex"]]
        assert a["WFWorkflowActionIdentifier"].endswith("gettext")
        assert a["WFWorkflowActionParameters"]["WFTextActionText"] == ""
