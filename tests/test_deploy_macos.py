from __future__ import annotations

import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
FAKE_LAUNCHCTL = Path(__file__).resolve().parent / "fake_launchctl.sh"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("curl") is None, reason="needs bash and curl"
)


class _Health(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200 if self.path == "/healthz" else 404)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def log_message(self, *args):
        pass


@pytest.fixture
def health_port():
    server = HTTPServer(("127.0.0.1", 0), _Health)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server.server_port
    server.shutdown()


@pytest.fixture
def closed_port():
    server = HTTPServer(("127.0.0.1", 0), _Health)
    port = server.server_port
    server.server_close()
    return port


@pytest.fixture
def sandbox(tmp_path):
    """A copy of the deploy files with a fake HOME and fake .venv, so nothing real is touched."""
    root = tmp_path / "jerry"
    (root / "deploy" / "macos").mkdir(parents=True)
    for name in ("install.sh", "com.devpatel.jerry.plist"):
        shutil.copy(REPO / "deploy" / "macos" / name, root / "deploy" / "macos" / name)
    python = root / ".venv" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("#!/bin/sh\n")
    python.chmod(0o755)
    home = tmp_path / "home"
    support = home / "Library" / "Application Support" / "Jerry"
    support.mkdir(parents=True)
    state = tmp_path / "state"
    state.mkdir()
    return root, home, support, state


def run_install(sandbox, port, *args, linger=0, bootstrap_fails=0, health_tries=3):
    root, home, support, state = sandbox
    env_file = support / "jerry.env"
    env_file.write_text(f"JERRY_API_TOKEN=not-a-real-token\nJERRY_PORT={port}\n")
    env_file.chmod(0o600)
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(home),
        "JERRY_LAUNCHCTL": str(FAKE_LAUNCHCTL),
        "FAKE_LAUNCHCTL_DIR": str(state),
        "FAKE_LINGER": str(linger),
        "FAKE_BOOTSTRAP_FAILS": str(bootstrap_fails),
        "JERRY_INSTALL_PAUSE": "0",
        "JERRY_INSTALL_GONE_TRIES": "10",
        "JERRY_INSTALL_BOOTSTRAP_TRIES": "5",
        "JERRY_INSTALL_HEALTH_TRIES": str(health_tries),
    }
    return subprocess.run(
        ["bash", str(root / "deploy" / "macos" / "install.sh"), *args],
        env=env, capture_output=True, text=True, timeout=60,
    )


def calls(state: Path) -> list[str]:
    log = state / "calls.log"
    return log.read_text().split() if log.exists() else []


def test_script_has_valid_bash_syntax():
    subprocess.run(["bash", "-n", str(REPO / "deploy/macos/install.sh")], check=True)


def test_fresh_install_loads_kickstarts_and_confirms_health(sandbox, health_port):
    result = run_install(sandbox, health_port)
    assert result.returncode == 0, result.stderr
    assert "Healthy: http://127.0.0.1:%d/healthz" % health_port in result.stdout
    assert "Installed" in result.stdout
    assert "kickstart" in calls(sandbox[3])
    assert (sandbox[3] / "loaded").exists()


def test_reinstall_waits_for_the_old_job_to_go_before_bootstrap(sandbox, health_port):
    (sandbox[3] / "loaded").touch()
    result = run_install(sandbox, health_port, linger=3)
    assert result.returncode == 0, result.stderr
    sequence = calls(sandbox[3])
    first_bootstrap = sequence.index("bootstrap")
    assert sequence[:first_bootstrap].count("print") >= 4
    assert (sandbox[3] / "attempts").read_text().strip() == "1"
    assert "kickstart" in sequence


def test_bootstrap_is_retried_after_a_transient_failure(sandbox, health_port):
    result = run_install(sandbox, health_port, bootstrap_fails=2)
    assert result.returncode == 0, result.stderr
    assert (sandbox[3] / "attempts").read_text().strip() == "3"
    assert result.stderr.count("bootstrap attempt") == 2


def test_persistent_bootstrap_failure_exits_with_a_clear_message(sandbox, health_port):
    result = run_install(sandbox, health_port, bootstrap_fails=99)
    assert result.returncode != 0
    assert "could not load com.devpatel.jerry after 5 attempts" in result.stderr
    assert "Input/output error" in result.stderr
    assert "kickstart" not in calls(sandbox[3])
    assert "Installed" not in result.stdout


def test_missing_health_response_is_reported_as_failure_not_success(sandbox, closed_port):
    result = run_install(sandbox, closed_port)
    assert result.returncode != 0
    assert "did not answer http://127.0.0.1:%d/healthz" % closed_port in result.stderr
    assert "Installed" not in result.stdout
    assert "kickstart" in calls(sandbox[3])


def test_uninstall_waits_for_the_job_and_removes_the_plist(sandbox, health_port):
    assert run_install(sandbox, health_port).returncode == 0
    plist = sandbox[1] / "Library" / "LaunchAgents" / "com.devpatel.jerry.plist"
    assert plist.exists()
    result = run_install(sandbox, health_port, "uninstall", linger=3)
    assert result.returncode == 0, result.stderr
    assert not plist.exists()
    assert not (sandbox[3] / "loaded").exists()
    assert (sandbox[2] / "jerry.env").exists()
