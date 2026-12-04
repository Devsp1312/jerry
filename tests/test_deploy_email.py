from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "deploy/macos/setup-email.sh"
PASSWORD = "abcd efgh ijkl mnop"


@pytest.fixture
def sandbox(tmp_path):
    home = tmp_path / "home"
    support = home / "Library/Application Support/Jerry"
    support.mkdir(parents=True)
    env_file = support / "jerry.env"
    env_file.write_text('JERRY_API_TOKEN=keep-me\nJERRY_PORT=8787\n')
    env_file.chmod(0o600)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    launchctl = bin_dir / "launchctl"
    launchctl.write_text((ROOT / "tests/fake_launchctl_email.sh").read_text())
    launchctl.chmod(0o755)
    check = tmp_path / "check.sh"
    check.write_text('#!/bin/bash\necho "stub check args: $*"\n[[ "${STUB_CHECK_FAIL:-0}" == 1 ]] && { echo FAILED; exit 1; }\nexit 0\n')
    check.chmod(0o755)
    fake_dir = tmp_path / "fake"
    fake_dir.mkdir()
    return {
        "home": home, "env_file": env_file, "bin": bin_dir, "check": check, "fake": fake_dir,
        "agent": home / "Library/LaunchAgents/com.devpatel.jerry.email.plist",
    }


def run(sandbox, *args, stdin="", **extra_env):
    env = {
        "PATH": f"{sandbox['bin']}:/usr/bin:/bin:/usr/sbin:/sbin",
        "HOME": str(sandbox["home"]),
        "JERRY_PYTHON": str(sandbox["check"]),
        "FAKE_LAUNCHCTL_DIR": str(sandbox["fake"]),
        **extra_env,
    }
    return subprocess.run(
        ["bash", str(SCRIPT), *args], input=stdin, capture_output=True, text=True, env=env, timeout=60
    )


def mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_setup_writes_mode_600_env_installs_job_and_never_prints_the_password(sandbox):
    result = run(sandbox, stdin=f"imap.gmail.com\njerry@example.com\nReceipts\n{PASSWORD}\n")
    assert result.returncode == 0, result.stderr
    assert PASSWORD not in result.stdout + result.stderr
    assert "abcdefghijklmnop" not in result.stdout + result.stderr
    text = sandbox["env_file"].read_text()
    assert "JERRY_API_TOKEN=keep-me" in text and "JERRY_PORT=8787" in text
    assert 'JERRY_IMAP_HOST="imap.gmail.com"' in text
    assert 'JERRY_IMAP_USER="jerry@example.com"' in text
    assert 'JERRY_IMAP_FOLDER="Receipts"' in text
    assert 'JERRY_IMAP_PASSWORD="abcdefghijklmnop"' in text
    assert mode(sandbox["env_file"]) == 0o600
    assert not Path(str(sandbox["env_file"]) + ".bak").exists()
    plist = sandbox["agent"].read_text()
    assert "__JERRY_DIR__" not in plist and "run-email-worker.sh" in plist
    calls = (sandbox["fake"] / "calls.log").read_text()
    assert "bootstrap" in calls and "kickstart" in calls
    assert "com.devpatel.jerry.email" in calls and "com.devpatel.jerry " not in calls


def test_password_is_not_in_the_process_environment_of_the_check_args(sandbox):
    result = run(sandbox, stdin=f"imap.example.com\nme@example.com\n\n{PASSWORD}\n")
    assert result.returncode == 0, result.stderr
    assert "-m jerry.email_worker --check" in result.stdout
    assert 'JERRY_IMAP_FOLDER="INBOX"' in sandbox["env_file"].read_text()
    assert f'JERRY_IMAP_PASSWORD="{PASSWORD}"' in sandbox["env_file"].read_text()


def test_failed_check_restores_the_old_env_and_installs_nothing(sandbox):
    before = sandbox["env_file"].read_text()
    result = run(sandbox, stdin=f"imap.example.com\nme@example.com\nINBOX\n{PASSWORD}\n", STUB_CHECK_FAIL="1")
    assert result.returncode != 0
    assert sandbox["env_file"].read_text() == before
    assert mode(sandbox["env_file"]) == 0o600
    assert PASSWORD not in result.stdout + result.stderr
    assert not sandbox["agent"].exists()


def test_rewriting_replaces_old_mailbox_lines(sandbox):
    run(sandbox, stdin=f"imap.example.com\nold@example.com\nINBOX\n{PASSWORD}\n")
    run(sandbox, stdin="imap.example.com\nnew@example.com\nINBOX\nsecond-password\n")
    text = sandbox["env_file"].read_text()
    assert text.count("JERRY_IMAP_USER=") == 1 and "new@example.com" in text and "old@example.com" not in text
    assert text.count("JERRY_IMAP_PASSWORD=") == 1 and PASSWORD not in text


def test_values_that_would_break_the_env_file_are_refused(sandbox):
    before = sandbox["env_file"].read_text()
    result = run(sandbox, stdin='imap.example.com\nme@example.com\nINBOX\nbad$pass"word\n')
    assert result.returncode != 0
    assert sandbox["env_file"].read_text() == before


def test_install_only_needs_no_credentials(sandbox):
    result = run(sandbox, "--install-only")
    assert result.returncode == 0, result.stderr
    assert sandbox["agent"].exists()
    assert "JERRY_IMAP" not in sandbox["env_file"].read_text()


def test_remove_deletes_settings_and_job(sandbox):
    run(sandbox, stdin=f"imap.example.com\nme@example.com\nINBOX\n{PASSWORD}\n")
    result = run(sandbox, "--remove")
    assert result.returncode == 0, result.stderr
    text = sandbox["env_file"].read_text()
    assert "JERRY_IMAP" not in text and "JERRY_API_TOKEN=keep-me" in text
    assert mode(sandbox["env_file"]) == 0o600
    assert not sandbox["agent"].exists()


def test_run_script_refuses_a_loose_env_file(sandbox, tmp_path):
    os.chmod(sandbox["env_file"], 0o644)
    result = subprocess.run(
        ["bash", str(ROOT / "deploy/macos/run-email-worker.sh")],
        capture_output=True, text=True, env={"PATH": "/usr/bin:/bin", "JERRY_ENV_FILE": str(sandbox["env_file"])},
    )
    assert result.returncode == 78 and "mode 600" in result.stderr
