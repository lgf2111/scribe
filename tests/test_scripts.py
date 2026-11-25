"""Checks for the shell scripts and the LaunchAgent template (everything that can run on Linux)."""
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ["install.sh", "uninstall.sh", "Install.command", "Uninstall.command"]
TEMPLATE = ROOT / "launchd" / "local.scribe.server.plist.template"


def bash(code, home, extra_env=None):
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "SCRIBE_INSTALL_SOURCE_ONLY": "1", **(extra_env or {})}
    return subprocess.run(["bash", "-c", code], capture_output=True, text=True, env=env)


@pytest.mark.parametrize("name", SCRIPTS)
def test_bash_syntax(name):
    subprocess.run(["bash", "-n", str(ROOT / name)], check=True)


@pytest.mark.parametrize("name", SCRIPTS)
def test_shellcheck(name):
    sc = shutil.which("shellcheck")
    if not sc:
        pytest.skip("shellcheck not installed")
    r = subprocess.run([sc, "-s", "bash", str(ROOT / name)], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout


@pytest.mark.parametrize("name", SCRIPTS)
def test_scripts_start_with_shebang(name):
    # The executable bit is NOT checked: some download tools drop it, which is why the README
    # tells people to run `bash install.sh`. The scripts must work without it.
    assert (ROOT / name).read_text().startswith("#!/bin/bash")


def test_template_parses_and_fields():
    tpl = plistlib.loads(TEMPLATE.read_bytes().replace(b"__", b"x__"))  # placeholders are plain strings
    assert tpl["Label"] == "local.scribe.server"
    assert tpl["RunAtLoad"] is True and tpl["KeepAlive"] is True and tpl["ThrottleInterval"] == 10
    assert tpl["ProcessType"] == "Interactive"
    assert "EnvironmentVariables" not in tpl
    assert tpl["StandardOutPath"] == tpl["StandardErrorPath"]


def test_fill_plist_handles_spaces_and_ampersands(tmp_path):
    venv = tmp_path / "App & Support" / "venv"
    (venv / "bin").mkdir(parents=True)
    os.symlink(sys.executable, venv / "bin" / "python")
    out = tmp_path / "out.plist"
    code = f'source "{ROOT}/install.sh"; VENV="{venv}"; APP_DIR="{tmp_path}/App & Support"; LOG_FILE="{tmp_path}/Logs/server.log"; fill_plist "{TEMPLATE}" "{out}"'
    r = bash(code, tmp_path)
    assert r.returncode == 0, r.stderr
    d = plistlib.loads(out.read_bytes())
    assert d["ProgramArguments"] == ["/usr/bin/caffeinate", "-is", str(venv / "bin" / "python"), "-u", f"{tmp_path}/App & Support/server.py"]
    assert d["WorkingDirectory"].endswith("App & Support")
    assert d["StandardOutPath"].endswith("server.log")
    assert b"__" not in out.read_bytes()


def test_version_ge():
    cases = [("14.2", "13.5", 0), ("13.5", "13.5", 0), ("13.4.1", "13.5", 1), ("26.1", "13.5", 0), ("0", "13.5", 1),
             ("13.5.1", "13.5", 0)]
    for a, b, rc in cases:
        r = bash(f'source "{ROOT}/install.sh"; version_ge {a} {b}', "/tmp")
        assert r.returncode == rc, (a, b)


def test_token_config_roundtrip_and_permissions(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    code = (f'source "{ROOT}/install.sh"; APP_DIR="{app}"; CONFIG="{app}/config.env"; '
            'T="$(make_token)"; echo "TOKEN=$T"; write_config "$T" "https://h.ts.net:8443"; '
            'echo "GOT=$(config_get SCRIBE_TOKEN)"; echo "URL=$(config_get SCRIBE_PUBLIC_URL)"; echo "PORT=$(config_get SCRIBE_PORT)"')
    r = bash(code, tmp_path)
    assert r.returncode == 0, r.stderr
    kv = dict(line.split("=", 1) for line in r.stdout.strip().splitlines())
    assert len(kv["TOKEN"]) == 48 and all(c in "0123456789abcdef" for c in kv["TOKEN"])
    assert kv["GOT"] == kv["TOKEN"] and kv["URL"] == "https://h.ts.net:8443" and kv["PORT"] == "8765"
    assert (app / "config.env").stat().st_mode & 0o777 == 0o600
    # the server can read what the installer wrote
    sys.path.insert(0, str(ROOT / "server"))
    import server as srv

    s = srv.load_settings(env={"SCRIBE_CONFIG": str(app / "config.env")}, base_dir=app)
    assert s.token == kv["TOKEN"] and s.port == 8765


def test_print_plan_runs_without_changes(tmp_path):
    r = subprocess.run(["bash", str(ROOT / "install.sh"), "--print-plan"], capture_output=True, text=True,
                       env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)})
    assert r.returncode == 0
    for needle in ("astral.sh", "pypi.org", "huggingface.co", "whisper", "LaunchAgents"):
        assert needle in r.stdout
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform == "darwin", reason="would run the real installer")
def test_install_refuses_without_confirmation_and_off_mac(tmp_path):
    r = subprocess.run(["bash", str(ROOT / "install.sh"), "--yes"], capture_output=True, text=True,
                       env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)})
    if sys.platform != "darwin":
        assert r.returncode != 0 and "macOS only" in r.stderr
    assert list(tmp_path.iterdir()) == []


def test_uninstall_removes_only_its_folders(tmp_path):
    home = tmp_path
    app = home / "Library/Application Support/Scribe"
    logs = home / "Library/Logs/Scribe"
    agents = home / "Library/LaunchAgents"
    other = home / "Library/Application Support/SomethingElse"
    hf = home / ".cache/huggingface/hub/models--mlx-community--whisper-large-v3-turbo"
    for d in (app, logs, agents, other, hf):
        d.mkdir(parents=True)
    (app / "config.env").write_text("SCRIBE_TOKEN=x")
    (agents / "local.scribe.server.plist").write_text("x")
    (agents / "keep.me.plist").write_text("x")
    (other / "file").write_text("x")
    r = subprocess.run(["bash", str(ROOT / "uninstall.sh"), "--yes"], capture_output=True, text=True,
                       env={"PATH": os.environ["PATH"], "HOME": str(home)})
    assert r.returncode == 0, r.stderr
    assert not app.exists() and not logs.exists() and not (agents / "local.scribe.server.plist").exists()
    assert (agents / "keep.me.plist").exists() and (other / "file").exists()
    assert not hf.exists()  # --yes also accepts the model removal


def test_uninstall_without_terminal_or_yes_changes_nothing(tmp_path):
    app = tmp_path / "Library/Application Support/Scribe"
    app.mkdir(parents=True)
    r = subprocess.run(["bash", str(ROOT / "uninstall.sh")], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                       env={"PATH": os.environ["PATH"], "HOME": str(tmp_path)})
    assert r.returncode == 0 and app.exists()
