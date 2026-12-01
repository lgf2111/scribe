#!/usr/bin/env python3
"""Scribe transcription server.

A tiny HTTP server that turns an audio recording into text with Whisper.
Contract (see PLAN.md section 3):

    GET  /health       -> {"ok":true,"engine":...,"model":...,"ready":true}
    POST /transcribe   -> {"text":...,"engine":...,"model":...,
                           "audio_seconds":...,"elapsed_seconds":...}

Every route needs "Authorization: Bearer <SCRIBE_TOKEN>".  The server listens on
127.0.0.1 only; Tailscale Funnel exposes it publicly, so the token is the lock.
Repeated wrong tokens from one client get a temporary 429.  The transcript text
and the token are never written to the log.

Configuration comes from environment variables, with values in config.env
(next to this file, or the file named by SCRIBE_CONFIG) filling in anything not
set in the environment.

replacements.json (optional, next to this file) is a JSON object of
{"regex": "replacement"} pairs applied (case-insensitive) to the transcript.
"""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import io
import collections
import json
import logging
import os
import platform
import re
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

HERE = Path(__file__).resolve().parent
PLACEHOLDER_TOKEN = "REPLACE_WITH_GENERATED_TOKEN"
SAMPLE_RATE = 16000
MAX_AUDIO_SECONDS = 600
FAIL_LIMIT = 10  # wrong tokens allowed per client ...
FAIL_WINDOW_S = 60  # ... per this many seconds
PROMPT_MAX_CHARS = 800
MLX_DEFAULT_MODEL = "mlx-community/whisper-large-v3-turbo"
FASTER_DEFAULT_MODEL = "small.en"

log = logging.getLogger("scribe")


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
def parse_env_file(path: Path) -> dict[str, str]:
    """Parse simple KEY=VALUE lines (no shell expansion)."""
    values: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return values
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        values[key.strip()] = val
    return values


@dataclass
class Settings:
    token: str
    port: int = 8765
    engine: str = "auto"
    model: str = "auto"
    language: str = "auto"  # "auto" lets Whisper detect the language per recording
    max_mb: int = 25
    vocab: str = ""
    replacements: list = field(default_factory=list)  # [(compiled_regex, replacement)]


def load_replacements(path: Path) -> list:
    rules = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return rules
    if not isinstance(data, dict):
        return rules
    for pattern, repl in data.items():
        try:
            rules.append((re.compile(pattern, re.IGNORECASE), str(repl)))
        except re.error:
            log.warning("ignoring invalid regex in replacements.json")
    return rules


def load_settings(env: Optional[dict[str, str]] = None, base_dir: Optional[Path] = None) -> Settings:
    env = dict(os.environ if env is None else env)
    base = Path(base_dir) if base_dir else HERE
    cfg_path = Path(env.get("SCRIBE_CONFIG", base / "config.env"))
    merged = parse_env_file(cfg_path)
    merged.update({k: v for k, v in env.items() if k.startswith("SCRIBE_")})

    def get(key: str, default: str) -> str:
        val = merged.get(key, default)
        return default if val == "" else val

    vocab = ""
    try:
        vocab = " ".join((base / "vocab.txt").read_text(encoding="utf-8").split())
    except OSError:
        pass
    return Settings(
        token=merged.get("SCRIBE_TOKEN", ""),
        port=int(get("SCRIBE_PORT", "8765")),
        engine=get("SCRIBE_ENGINE", "auto").lower(),
        model=get("SCRIBE_MODEL", "auto"),
        language=get("SCRIBE_LANGUAGE", "auto"),
        max_mb=int(get("SCRIBE_MAX_MB", "25")),
        vocab=vocab,
        replacements=load_replacements(base / "replacements.json"),
    )


# --------------------------------------------------------------------------
# Engines
# --------------------------------------------------------------------------
class EngineError(Exception):
    pass


class DummyEngine:
    name = "dummy"

    def __init__(self, model: str = "dummy"):
        self.model = model if model != "auto" else "dummy"

    def load(self) -> None:
        pass

    def transcribe(self, audio: np.ndarray, language: str, prompt: str) -> str:
        return "dummy transcript"


class MlxEngine:
    name = "mlx-whisper"

    def __init__(self, model: str):
        self.model = MLX_DEFAULT_MODEL if model == "auto" else model
        self._mod = None

    def load(self) -> None:
        import mlx_whisper  # type: ignore

        self._mod = mlx_whisper
        # Warm-up also downloads/loads the model into memory.
        self.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), "en", "")

    def _detect(self, audio: np.ndarray, allowed: list) -> str:
        import mlx.core as mx
        from mlx_whisper.audio import N_FRAMES, log_mel_spectrogram, pad_or_trim
        from mlx_whisper.transcribe import ModelHolder

        model = ModelHolder.get_model(self.model, mx.float16)
        mel = log_mel_spectrogram(audio[: 30 * SAMPLE_RATE], n_mels=model.dims.n_mels)
        probs = model.detect_language(pad_or_trim(mel, N_FRAMES, axis=-2).astype(mx.float16))[1]
        return max(allowed, key=lambda c: probs.get(c.split("-")[0].lower(), 0.0))

    def transcribe(self, audio: np.ndarray, language: str, prompt: str) -> str:
        language = pick_language(language, lambda codes: self._detect(audio, codes))
        result = self._mod.transcribe(
            audio,
            path_or_hf_repo=self.model,
            language=None if language == "auto" else language,
            initial_prompt=prompt or None,
            temperature=0.0,
            condition_on_previous_text=False,
            verbose=None,
        )
        return str(result.get("text", ""))


class FasterEngine:
    name = "faster-whisper"

    def __init__(self, model: str):
        self.model = FASTER_DEFAULT_MODEL if model == "auto" else model
        self._model = None

    def load(self) -> None:
        from faster_whisper import WhisperModel  # type: ignore

        self._model = WhisperModel(self.model, device="cpu", compute_type="int8")
        self.transcribe(np.zeros(SAMPLE_RATE, dtype=np.float32), "en", "")

    def _detect(self, audio: np.ndarray, allowed: list) -> str:
        probs = dict(self._model.detect_language(audio)[2])
        return max(allowed, key=lambda c: probs.get(c.split("-")[0].lower(), 0.0))

    def transcribe(self, audio: np.ndarray, language: str, prompt: str) -> str:
        language = pick_language(language, lambda codes: self._detect(audio, codes))
        segments, _info = self._model.transcribe(
            audio,
            language=None if language == "auto" else language,
            initial_prompt=prompt or None,
            temperature=0,
            condition_on_previous_text=False,
            vad_filter=True,
            beam_size=5,
        )
        return " ".join(seg.text for seg in segments)


HANDY_BIN = "/Applications/Handy.app/Contents/MacOS/handy"


class HandyEngine:
    """Runs Handy's own headless `--transcribe-file`, so it uses the model and language Handy is set to."""
    name = "handy"

    def __init__(self, model: str):
        self.model = model  # "auto" = whichever model is selected in Handy

    def load(self) -> None:
        if not os.access(os.environ.get("SCRIBE_HANDY_PATH", HANDY_BIN), os.X_OK):
            raise SystemExit("Handy not found. Install it, or set SCRIBE_HANDY_PATH to its 'handy' binary.")

    def transcribe(self, audio: np.ndarray, language: str, prompt: str) -> str:
        import subprocess, tempfile, wave

        with tempfile.NamedTemporaryFile(suffix=".wav") as f:
            with wave.open(f.name, "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SAMPLE_RATE)
                w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
            cmd = [os.environ.get("SCRIBE_HANDY_PATH", HANDY_BIN), "--transcribe-file", f.name, "--json"]
            if self.model != "auto":
                cmd += ["--model", self.model]
            out = subprocess.run(cmd, capture_output=True, text=True, timeout=120).stdout
        for line in reversed(out.splitlines()):
            if line.startswith("{"):
                return str(json.loads(line).get("text", ""))
        raise EngineError("Handy gave no result (is the Handy window busy or a model missing?)")


def pick_language(language: str, detect) -> str:
    """"en,zh" means: detect, but only among these. One code or "auto" passes through."""
    codes = [c for c in language.split(",") if c]
    return detect(codes) if len(codes) > 1 else language


def choose_engine(settings: Settings):
    name = settings.engine
    if name == "auto":
        is_apple_silicon = sys.platform == "darwin" and platform.machine() == "arm64"
        name = "mlx" if is_apple_silicon else "faster"
    if name == "dummy":
        return DummyEngine(settings.model)
    if name in ("mlx", "mlx-whisper"):
        return MlxEngine(settings.model)
    if name == "handy":
        return HandyEngine(settings.model)
    if name in ("faster", "faster-whisper"):
        return FasterEngine(settings.model)
    raise SystemExit(f"Unknown SCRIBE_ENGINE '{settings.engine}' (use auto, mlx, faster, handy or dummy)")


# --------------------------------------------------------------------------
# Audio and text helpers
# --------------------------------------------------------------------------
def decode_audio(data: bytes) -> np.ndarray:
    """Decode any container PyAV understands to 16 kHz mono float32."""
    import av  # imported lazily so the module can be inspected without it

    if not data:
        raise ValueError("empty audio")
    chunks: list[np.ndarray] = []
    try:
        with av.open(io.BytesIO(data)) as container:
            if not container.streams.audio:
                raise ValueError("no audio stream found")
            resampler = av.AudioResampler(format="fltp", layout="mono", rate=SAMPLE_RATE)

            def collect(frames: Any) -> None:
                if frames is None:
                    return
                if not isinstance(frames, (list, tuple)):
                    frames = [frames]
                for fr in frames:
                    arr = fr.to_ndarray()
                    chunks.append(np.asarray(arr, dtype=np.float32).reshape(-1))

            for frame in container.decode(audio=0):
                collect(resampler.resample(frame))
            collect(resampler.resample(None))
    except ValueError:
        raise
    except Exception as exc:  # av.error.* and friends
        raise ValueError(str(exc) or exc.__class__.__name__) from exc
    if not chunks:
        raise ValueError("no audio samples decoded")
    audio = np.concatenate(chunks)
    if audio.size == 0:
        raise ValueError("no audio samples decoded")
    return audio


def build_prompt(vocab: str, extra: str) -> str:
    text = " ".join(f"{vocab} {extra or ''}".split())
    if len(text) <= PROMPT_MAX_CHARS:
        return text
    tail = text[-PROMPT_MAX_CHARS:]
    # Whisper reads the end of the prompt, so keep the tail; start at a word edge.
    cut = tail.find(" ")
    return tail[cut + 1:] if cut != -1 else tail


def clean_text(text: str, replacements: list) -> str:
    out = " ".join(text.split())
    for rx, repl in replacements:
        out = rx.sub(repl, out)
    return out.strip()


_CODE = r"[A-Za-z]{2,3}(-[A-Za-z]{2,4})?"
LANG_RE = re.compile(rf"^(auto|{_CODE}(,{_CODE})*)$")


# --------------------------------------------------------------------------
# ASGI middleware: failed-token throttle, then bearer-token check, then
# one log line per request.  Runs for EVERY route, including unknown ones.
# --------------------------------------------------------------------------
class GuardMiddleware:
    def __init__(self, app, settings: Settings):
        self.app = app
        self.settings = settings
        self.fails: dict = collections.defaultdict(list)  # client -> times of recent wrong tokens

    def client_id(self, scope) -> str:
        # Funnel's proxy connects from loopback and puts the real client in X-Forwarded-For.
        host = (scope.get("client") or ("-",))[0]
        if host in ("127.0.0.1", "::1"):
            for k, v in scope.get("headers", []):
                if k == b"x-forwarded-for":
                    return v.decode("latin-1").split(",")[0].strip() or host
        return host

    def throttled(self, who: str) -> bool:
        now = time.monotonic()
        recent = [x for x in self.fails[who] if now - x < FAIL_WINDOW_S]
        self.fails[who] = recent
        if not recent:
            self.fails.pop(who, None)
        return len(recent) >= FAIL_LIMIT

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = time.monotonic()
        ip = self.client_id(scope)
        scope["scribe_log"] = {}
        status_box = {"code": 0}

        async def send_wrapper(message):
            if message["type"] == "http.response.start":
                status_box["code"] = message["status"]
            await send(message)

        denied = None
        if self.throttled(ip):
            denied = JSONResponse({"error": "too many failed attempts"}, status_code=429)
        else:
            supplied = ""
            for k, v in scope.get("headers", []):
                if k == b"authorization":
                    supplied = v.decode("latin-1")
                    break
            scheme, _, cred = supplied.partition(" ")
            ok = scheme.lower() == "bearer" and hmac.compare_digest(
                cred.strip().encode("utf-8"), self.settings.token.encode("utf-8")
            )
            if not ok:
                self.fails[ip].append(time.monotonic())
                denied = JSONResponse({"error": "unauthorized"}, status_code=401)

        try:
            if denied is not None:
                await denied(scope, receive, send_wrapper)
            else:
                await self.app(scope, receive, send_wrapper)
        finally:
            info = scope["scribe_log"]
            log.info(
                "%s %s %s status=%s audio_s=%s elapsed_s=%.2f",
                ip,
                scope.get("method", "-"),
                scope.get("path", "-"),
                status_box["code"] or "-",
                info.get("audio_seconds", "-"),
                time.monotonic() - started,
            )


# --------------------------------------------------------------------------
# Application
# --------------------------------------------------------------------------
def create_app(settings: Settings, engine=None, decoder: Callable[[bytes], np.ndarray] = decode_audio):
    engine = engine or choose_engine(settings)
    state = {"ready": False}
    lock = asyncio.Lock()
    max_bytes = settings.max_mb * 1024 * 1024

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        try:
            await asyncio.to_thread(engine.load)
        except Exception as exc:
            # Exit so launchd restarts us (throttled) instead of serving a dead engine.
            log.error("engine failed to load: %s: %s", exc.__class__.__name__, exc)
            raise
        state["ready"] = True
        log.info("engine ready: %s / %s", engine.name, engine.model)
        yield

    async def health(_request: Request):
        return JSONResponse(
            {"ok": True, "engine": engine.name, "model": engine.model, "ready": state["ready"]}
        )

    async def read_limited(request: Request) -> Optional[bytes]:
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > max_bytes + 65536:
            return None
        buf = bytearray()
        async for chunk in request.stream():
            buf.extend(chunk)
            if len(buf) > max_bytes + 65536:  # slack for multipart framing
                return None
        return bytes(buf)

    async def transcribe(request: Request):
        started = time.monotonic()
        body = await read_limited(request)
        if body is None:
            return JSONResponse({"error": f"upload larger than {settings.max_mb} MB"}, status_code=413)

        ctype = request.headers.get("content-type", "").lower()
        prompt_extra = ""
        language = settings.language
        if ctype.startswith("multipart/form-data"):
            sent = False

            async def replay():
                nonlocal sent
                if sent:
                    return {"type": "http.disconnect"}
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}

            try:
                form = await Request(request.scope, replay).form()
            except Exception:
                return JSONResponse({"error": "could not parse multipart body"}, status_code=400)
            upload = form.get("file")
            if upload is None or not hasattr(upload, "read"):
                return JSONResponse({"error": "missing 'file' field"}, status_code=400)
            audio_bytes = await upload.read()
            prompt_extra = str(form.get("prompt") or "")
            language = str(form.get("language") or language)
        elif ctype.startswith("audio/") or ctype.startswith("application/octet-stream"):
            audio_bytes = body
            prompt_extra = request.query_params.get("prompt", "")
            language = request.query_params.get("language") or language
        else:
            return JSONResponse(
                {"error": "send multipart/form-data with a 'file' field, or a raw audio body"},
                status_code=415,
            )

        if len(audio_bytes) > max_bytes:
            return JSONResponse({"error": f"upload larger than {settings.max_mb} MB"}, status_code=413)
        if not LANG_RE.match(language):
            return JSONResponse({"error": "invalid language code"}, status_code=400)

        try:
            audio = await asyncio.to_thread(decoder, audio_bytes)
        except ValueError as exc:
            return JSONResponse({"error": f"could not decode audio: {exc}"}, status_code=400)
        seconds = round(len(audio) / SAMPLE_RATE, 2)
        request.scope["scribe_log"]["audio_seconds"] = seconds
        if seconds > MAX_AUDIO_SECONDS:
            return JSONResponse(
                {"error": f"audio longer than {MAX_AUDIO_SECONDS} seconds"}, status_code=413
            )

        prompt = build_prompt(settings.vocab, prompt_extra)
        try:
            async with lock:  # one transcription at a time
                text = await asyncio.to_thread(engine.transcribe, audio, language, prompt)
        except Exception as exc:
            return JSONResponse({"error": f"transcription failed: {exc.__class__.__name__}"}, status_code=500)

        return JSONResponse(
            {
                "text": clean_text(text, settings.replacements),
                "engine": engine.name,
                "model": engine.model,
                "audio_seconds": seconds,
                "elapsed_seconds": round(time.monotonic() - started, 2),
            }
        )

    async def http_error(_request: Request, exc: HTTPException):
        msg = "not found" if exc.status_code == 404 else str(exc.detail or "error")
        return JSONResponse({"error": msg}, status_code=exc.status_code)

    app = Starlette(
        routes=[
            Route("/health", health, methods=["GET"]),
            Route("/transcribe", transcribe, methods=["POST"]),
        ],
        exception_handlers={HTTPException: http_error},
        lifespan=lifespan,
    )
    app.state.settings = settings
    return GuardMiddleware(app, settings)


# --------------------------------------------------------------------------
def selftest(audio_path: str) -> int:
    """Load the engine (downloads the model on first use), transcribe one file, print the result.

    Used by install.sh. The text is printed to the terminal only, never to the log.
    """
    settings = load_settings()
    engine = choose_engine(settings)
    print(f"Loading {engine.name} / {engine.model} (the first run downloads the model)...", flush=True)
    engine.load()
    audio = decode_audio(Path(audio_path).read_bytes())
    started = time.monotonic()
    prompt = build_prompt(settings.vocab, "")
    text = clean_text(engine.transcribe(audio, settings.language, prompt), settings.replacements)
    print(f"Test clip ({len(audio) / SAMPLE_RATE:.1f} s) transcribed in {time.monotonic() - started:.1f} s:")
    print(f"  {text}")
    return 0 if text else 1


def main() -> None:
    if len(sys.argv) == 3 and sys.argv[1] == "--selftest":
        raise SystemExit(selftest(sys.argv[2]))
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stderr,
    )
    settings = load_settings()
    if not settings.token or settings.token == PLACEHOLDER_TOKEN:
        raise SystemExit("SCRIBE_TOKEN is not set. Put a generated token in config.env (install.sh does this).")
    import uvicorn

    app = create_app(settings)
    uvicorn.run(app, host="127.0.0.1", port=settings.port, access_log=False, log_level="warning")


if __name__ == "__main__":
    main()
