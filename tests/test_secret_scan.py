"""Plan section 6 step 5: no real-looking keys or tokens anywhere in the shipped folder."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PATTERNS = [re.compile(r"gs" + r"k_[A-Za-z0-9]{10,}"), re.compile(r"\b[0-9a-f]{32,}\b"),
            re.compile(r"sk-[A-Za-z0-9]{20,}"), re.compile(r"AKIA[0-9A-Z]{16}")]


def test_no_secret_lookalikes_in_text_files():
    hits = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts or ".pytest_cache" in path.parts:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # binary fixtures
        for pat in PATTERNS:
            if pat.search(text):
                hits.append((str(path.relative_to(ROOT)), pat.pattern))
    assert not hits, hits


def test_config_example_uses_placeholder_only():
    text = (ROOT / "config.env.example").read_text()
    assert "SCRIBE_TOKEN=REPLACE_WITH_GENERATED_TOKEN" in text
