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
KEY = "qwen-key-for-tests-0123"


def load(key=""):
    return plistlib.loads(ms.to_plist(ms.build(key)))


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


@pytest.fixture(params=["", KEY], ids=["template", "baked_key"])
def doc(request):
    return load(request.param)


def test_top_level_keys(doc):
    for key in ("WFWorkflowActions", "WFWorkflowClientVersion", "WFWorkflowMinimumClientVersion",
                "WFWorkflowIcon", "WFWorkflowImportQuestions", "WFWorkflowTypes",
                "WFWorkflowInputContentItemClasses"):
        assert key in doc, key
    assert doc["WFWorkflowTypes"] == []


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


def test_flow_is_record_cloud_clipboard_notify():
    names = [action_name(a) for a in load()["WFWorkflowActions"]]
    for needed in ("recordaudio", "documentpicker.save", "base64encode", "downloadurl", "setclipboard", "notification"):
        assert needed in names, needed
    assert names.index("recordaudio") < names.index("downloadurl") < names.index("setclipboard")
    assert names.count("downloadurl") == 2  # transcribe, then clean up
    # the raw text is on the clipboard before the cleanup call, so a failed cleanup loses nothing
    second_call = len(names) - 1 - names[::-1].index("downloadurl")
    assert names.index("setclipboard") < second_call


def test_cleanup_body_is_valid_json_for_awkward_transcripts():
    import json
    actions = load()["WFWorkflowActions"]
    replaces = [a["WFWorkflowActionParameters"] for a in actions if action_name(a) == "text.replace"]
    (body,) = [a["WFWorkflowActionParameters"]["WFTextActionText"]["Value"]["string"] for a in actions
               if action_name(a) == "gettext" and isinstance(a["WFWorkflowActionParameters"]["WFTextActionText"], dict)
               and ms.CLEAN_MODEL in a["WFWorkflowActionParameters"]["WFTextActionText"]["Value"]["string"]]
    raw = 'He said "um, ok" \\ path C:\\x\n新的一行\tend'
    text = raw
    for r in replaces:  # replay the Replace Text actions in order
        if r["WFReplaceTextRegularExpression"]:
            text = re.sub(r["WFReplaceTextFind"], r["WFReplaceTextReplace"], text)
        else:
            text = text.replace(r["WFReplaceTextFind"], r["WFReplaceTextReplace"])
    msg = json.loads(body.replace(ms.OBJ, text))
    assert msg["model"] == ms.CLEAN_MODEL
    assert msg["messages"][1]["content"] == "<transcript>" + re.sub(r"[\r\n\t]", " ", raw) + "</transcript>"


def test_cloud_request_shape():
    d = load(KEY)
    reqs = [a["WFWorkflowActionParameters"] for a in d["WFWorkflowActions"] if action_name(a) == "downloadurl"]
    for req in reqs:
        assert req["WFURL"]["Value"]["string"] == ms.QWEN_URL
        assert req["WFHTTPMethod"] == "POST" and req["WFHTTPBodyType"] == "File"
        hdr = req["WFHTTPHeaders"]["Value"]["WFDictionaryFieldValueItems"][0]
        assert hdr["WFKey"]["Value"]["string"] == "Authorization"
        assert hdr["WFValue"]["Value"]["string"].startswith("Bearer ")


def test_template_asks_for_key_and_holds_no_secrets():
    d = load()
    (q,) = d["WFWorkflowImportQuestions"]
    a = d["WFWorkflowActions"][q["ActionIndex"]]
    assert a["WFWorkflowActionIdentifier"].endswith("gettext")
    assert a["WFWorkflowActionParameters"]["WFTextActionText"] == ""


def test_baked_key_skips_question():
    d = load(KEY)
    assert d["WFWorkflowImportQuestions"] == []
    assert KEY.encode() in ms.to_plist(ms.build(KEY))


def test_cli(tmp_path):
    out = tmp_path / "t.shortcut"
    subprocess.run([sys.executable, str(SHORTCUT_DIR / "make_shortcut.py"), "--out", str(out)],
                   check=True, capture_output=True, env={"PATH": "/usr/bin:/bin"})
    assert plistlib.loads(out.read_bytes())["WFWorkflowImportQuestions"]
    assert (out.stat().st_mode & 0o777) == 0o600
