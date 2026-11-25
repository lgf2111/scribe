"""Server tests. Run from the Scribe folder:  pytest tests -q

Uses the dummy engine, so no model is needed. The real-engine test at the
bottom skips itself when the Whisper model cannot be downloaded.
"""
import logging
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import numpy as np
import pytest
from starlette.testclient import TestClient

import server as srv

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "hello.m4a"
TOKEN = "unit-test-token-0123456789abcdef"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def make_settings(**kw):
    base = dict(token=TOKEN, engine="dummy", max_mb=1, vocab="some vocab", replacements=[])
    base.update(kw)
    return srv.Settings(**base)


def client(settings=None, ip="192.168.1.50", engine=None, decoder=srv.decode_audio):
    settings = settings or make_settings()
    app = srv.create_app(settings, engine=engine or srv.DummyEngine(), decoder=decoder)
    return TestClient(app, client=(ip, 50000))


@pytest.fixture(scope="module")
def m4a():
    return FIXTURE.read_bytes()


def post_file(c, data, headers=AUTH, **form):
    return c.post("/transcribe", headers=headers, files={"file": ("scribe_last.m4a", data, "audio/mp4")}, data=form)


def test_health_requires_auth_and_reports_ready():
    with client() as c:
        assert c.get("/health").status_code == 401
        r = c.get("/health", headers=AUTH)
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True and body["ready"] is True and body["engine"] == "dummy"


def test_no_auth_and_wrong_token_401(m4a):
    with client() as c:
        r = c.post("/transcribe", files={"file": ("a.m4a", m4a)})
        assert r.status_code == 401 and r.json() == {"error": "unauthorized"}
        r = post_file(c, m4a, headers={"Authorization": "Bearer nope"})
        assert r.status_code == 401 and "text" not in r.json()
        r = post_file(c, m4a, headers={"Authorization": "Basic abc"})
        assert r.status_code == 401


def test_public_ip_with_good_token_ok(m4a):
    with client(ip="8.8.8.8") as c:
        assert post_file(c, m4a).status_code == 200


def test_repeated_wrong_tokens_get_429_then_other_client_unaffected(m4a):
    with client(ip="8.8.8.8") as c:
        bad = {"Authorization": "Bearer nope"}
        codes = [c.get("/health", headers=bad).status_code for _ in range(srv.FAIL_LIMIT + 1)]
        assert codes[:srv.FAIL_LIMIT] == [401] * srv.FAIL_LIMIT and codes[-1] == 429
        assert c.get("/health", headers=AUTH).status_code == 429  # locked out even with the right token
        # a different client (via X-Forwarded-For through loopback) is not affected
    with client(ip="127.0.0.1") as c:
        assert c.get("/health", headers={**AUTH, "X-Forwarded-For": "1.2.3.4"}).status_code == 200


def test_multipart_m4a_ok(m4a):
    with client() as c:
        r = post_file(c, m4a, prompt="extra words", language="en")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["text"] == "dummy transcript"
        assert body["engine"] == "dummy"
        assert 10.5 < body["audio_seconds"] < 11.5
        assert "elapsed_seconds" in body and "model" in body


def test_raw_body_m4a_ok(m4a):
    with client() as c:
        for ctype in ("audio/mp4", "audio/x-m4a", "application/octet-stream"):
            r = c.post("/transcribe?prompt=hi&language=en", headers={**AUTH, "Content-Type": ctype}, content=m4a)
            assert r.status_code == 200, r.text
            assert r.json()["text"] == "dummy transcript"


def test_wrong_content_type_415():
    with client() as c:
        r = c.post("/transcribe", headers={**AUTH, "Content-Type": "application/json"}, content=b"{}")
        assert r.status_code == 415 and "text" not in r.json()


def test_missing_file_400():
    with client() as c:
        r = c.post("/transcribe", headers=AUTH, data={"prompt": "x"}, files={"other": ("a.txt", b"hi")})
        assert r.status_code == 400 and "text" not in r.json()
        r = c.post("/transcribe", headers=AUTH, files={"file": (None, "just a string")})
        assert r.status_code == 400


def test_garbage_and_empty_audio_400():
    with client() as c:
        r = post_file(c, b"this is not audio at all" * 50)
        assert r.status_code == 400
        assert r.json()["error"].startswith("could not decode audio")
        assert "text" not in r.json()
        r = post_file(c, b"")
        assert r.status_code == 400 and "text" not in r.json()
        r = c.post("/transcribe", headers={**AUTH, "Content-Type": "audio/mp4"}, content=b"")
        assert r.status_code == 400


def test_oversize_413(m4a):
    with client() as c:  # max_mb = 1
        r = post_file(c, b"\0" * (2 * 1024 * 1024))
        assert r.status_code == 413 and "text" not in r.json()
        r = c.post("/transcribe", headers={**AUTH, "Content-Type": "audio/mp4"}, content=b"\0" * (2 * 1024 * 1024))
        assert r.status_code == 413


def test_too_long_audio_413(m4a):
    long_audio = lambda _b: np.zeros(srv.SAMPLE_RATE * 601, dtype=np.float32)
    with client(decoder=long_audio) as c:
        r = post_file(c, m4a)
        assert r.status_code == 413 and "text" not in r.json()


def test_invalid_language_400(m4a):
    with client() as c:
        assert post_file(c, m4a, language="en; drop").status_code == 400


def test_engine_failure_500_has_no_text(m4a):
    class Boom(srv.DummyEngine):
        def transcribe(self, audio, language, prompt):
            raise RuntimeError("secret internal detail")

    with client(engine=Boom()) as c:
        r = post_file(c, m4a)
        assert r.status_code == 500
        assert "text" not in r.json()
        assert "secret internal detail" not in r.text


def test_unknown_path_404_json_and_method_405():
    with client() as c:
        r = c.get("/nope", headers=AUTH)
        assert r.status_code == 404 and r.json() == {"error": "not found"}
        assert c.get("/nope").status_code == 401
        r = c.get("/transcribe", headers=AUTH)
        assert r.status_code == 405 and "error" in r.json()
        assert "access-control-allow-origin" not in r.headers


def test_replacements_and_whitespace(m4a):
    class Echo(srv.DummyEngine):
        def transcribe(self, audio, language, prompt):
            return "  move.w   R five,  R 6 \n copies "

    rules = [(__import__("re").compile(p, __import__("re").I), r) for p, r in [(r"\bmove\.w\b", "mov.w"), (r"\bR ?five\b", "R5"), (r"\bR ?(\d{1,2})\b", r"R\1")]]
    with client(make_settings(replacements=rules), engine=Echo()) as c:
        r = post_file(c, m4a)
        assert r.json()["text"] == "mov.w R5, R6 copies"


def test_shipped_replacements_file_loads():
    rules = srv.load_replacements(ROOT / "server" / "replacements.json")
    assert isinstance(rules, list)


def test_prompt_is_vocab_plus_request_and_trimmed():
    seen = {}

    class Spy(srv.DummyEngine):
        def transcribe(self, audio, language, prompt):
            seen["prompt"], seen["language"] = prompt, language
            return "ok"

    data = FIXTURE.read_bytes()
    with client(make_settings(vocab="VOCAB"), engine=Spy()) as c:
        post_file(c, data, prompt="extra")
        assert seen["prompt"] == "VOCAB extra" and seen["language"] == "auto"
        post_file(c, data, prompt="word " * 400)
        assert len(seen["prompt"]) <= srv.PROMPT_MAX_CHARS
        assert seen["prompt"].endswith("word")


def test_log_has_no_token_or_transcript(m4a, caplog):
    caplog.set_level(logging.DEBUG)
    with client() as c:
        post_file(c, m4a, prompt="my secret prompt words")
        post_file(c, m4a, headers={"Authorization": "Bearer wrong-token-value"})
        c.get("/health", headers=AUTH)
    text = caplog.text
    assert "status=200" in text and "status=401" in text
    assert TOKEN not in text and "wrong-token-value" not in text
    assert "dummy transcript" not in text and "my secret prompt words" not in text


def test_requests_serialize_through_lock(m4a):
    import threading

    active, peak = [0], [0]
    guard = threading.Lock()

    class Slow(srv.DummyEngine):
        def transcribe(self, audio, language, prompt):
            with guard:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
            time.sleep(0.15)
            with guard:
                active[0] -= 1
            return "ok"

    with client(engine=Slow()) as c:
        threads = [threading.Thread(target=lambda: post_file(c, m4a)) for _ in range(3)]
        [t.start() for t in threads]
        [t.join() for t in threads]
    assert peak[0] == 1


def test_load_settings_reads_config_env_and_env_overrides(tmp_path):
    (tmp_path / "config.env").write_text("SCRIBE_TOKEN=fromfile\nSCRIBE_PORT=9999\nSCRIBE_LANGUAGE='fr'\n# c\nSCRIBE_MAX_MB=3\n")
    (tmp_path / "vocab.txt").write_text("a\n b   c\n")
    s = srv.load_settings(env={"SCRIBE_PORT": "1234"}, base_dir=tmp_path)
    assert (s.token, s.port, s.language, s.max_mb, s.vocab) == ("fromfile", 1234, "fr", 3, "a b c")
    assert s.engine == "auto"


def test_main_refuses_placeholder_token(monkeypatch, tmp_path):
    (tmp_path / "config.env").write_text("SCRIBE_TOKEN=REPLACE_WITH_GENERATED_TOKEN\n")
    monkeypatch.setenv("SCRIBE_CONFIG", str(tmp_path / "config.env"))
    monkeypatch.delenv("SCRIBE_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        srv.main()


def test_selftest_command_with_dummy_engine(monkeypatch, capsys):
    monkeypatch.setenv("SCRIBE_ENGINE", "dummy")
    monkeypatch.setenv("SCRIBE_CONFIG", "/nonexistent/config.env")
    monkeypatch.setattr(sys, "argv", ["server.py", "--selftest", str(FIXTURE)])
    with pytest.raises(SystemExit) as exc:
        srv.main()
    assert exc.value.code == 0
    assert "dummy transcript" in capsys.readouterr().out


def test_decode_real_audio_shape(m4a):
    audio = srv.decode_audio(m4a)
    assert audio.dtype == np.float32 and audio.ndim == 1
    assert abs(len(audio) / srv.SAMPLE_RATE - 11.0) < 0.5


# ---------------------------------------------------------------- real engine
def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(os.environ.get("SCRIBE_SKIP_REAL") == "1", reason="SCRIBE_SKIP_REAL=1")
def test_real_engine_faster_whisper_tiny(m4a, tmp_path):
    """Starts the real server with faster-whisper tiny.en and transcribes the JFK clip."""
    pytest.importorskip("faster_whisper")
    port = 18765 if os.environ.get("SCRIBE_REAL_PORT") is None else int(os.environ["SCRIBE_REAL_PORT"])
    env = dict(os.environ, SCRIBE_ENGINE="faster", SCRIBE_MODEL=os.environ.get("SCRIBE_REAL_MODEL", "tiny.en"),
               SCRIBE_TOKEN=TOKEN, SCRIBE_PORT=str(port), SCRIBE_CONFIG=str(tmp_path / "none.env"))
    proc = subprocess.Popen([sys.executable, str(ROOT / "server" / "server.py")], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.time() + 120
        ready = False
        while time.time() < deadline:
            if proc.poll() is not None:
                break
            try:
                if httpx.get(base + "/health", headers=AUTH, timeout=2).json().get("ready"):
                    ready = True
                    break
            except Exception:
                time.sleep(1)
        if not ready:
            out = proc.stdout.read() if proc.poll() is not None else ""
            pytest.skip(f"real model could not be loaded (offline?): {out[-300:]}")
        r = httpx.post(base + "/transcribe", headers=AUTH, files={"file": ("scribe_last.m4a", m4a, "audio/mp4")}, timeout=120)
        assert r.status_code == 200, r.text
        assert "country" in r.json()["text"].lower()
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except Exception:
            proc.kill()


def test_faster_whisper_api_accepts_the_arguments_we_pass():
    """Cheap guard: the keyword arguments in FasterEngine exist in the installed library."""
    import inspect

    fw = pytest.importorskip("faster_whisper")
    params = inspect.signature(fw.WhisperModel.transcribe).parameters
    for name in ("language", "initial_prompt", "temperature", "condition_on_previous_text", "vad_filter", "beam_size"):
        assert name in params, name
    init = inspect.signature(fw.WhisperModel.__init__).parameters
    assert "device" in init and "compute_type" in init


def test_auto_language_accepted(m4a):
    with client() as c:
        assert post_file(c, m4a, language="auto").status_code == 200
