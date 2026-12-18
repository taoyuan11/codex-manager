"""Opt-in test against a separate CPA checkout. The Go fixture owns the loopback server."""

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from codex_manager.api import CPA, Problem
from codex_manager.directory import Account
from codex_manager.oauth import verify_result

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(not os.environ.get("CODEX_MANAGER_CPA_TEST"), reason="opt-in CPA integration")
def test_cpa_integration(tmp_path):
    go = shutil.which("go")
    checkout = os.environ.get("CODEX_MANAGER_CPA_DIR")
    cpa_dir = Path(checkout).resolve() if checkout else ROOT.parent / "CLIProxyAPI"
    assert go, "The CPA integration test requires Go"
    assert (cpa_dir / "go.mod").is_file(), "Set CODEX_MANAGER_CPA_DIR to a CPA checkout"
    package = "internal/api/handlers/management"
    substitute = {
        str(cpa_dir / package / "desktop_bridge_test.go"): str(ROOT / "tests/bridge/desktop_test.go")
    }
    overlay = tmp_path / "overlay.json"
    overlay.write_text(json.dumps({"Replace": substitute}), encoding="utf-8")
    env = dict(
        os.environ,
        MANAGER_PYTHON=sys.executable,
        MANAGER_ROOT=str(ROOT),
        PYTHONPATH=str(ROOT),
        PYTHONUTF8="1",
    )
    subprocess.run(
        [
            go,
            "test",
            "-count=1",
            "-overlay",
            str(overlay),
            "-run",
            "^TestDesktopClientRoundTrip$",
            "./" + package,
        ],
        cwd=cpa_dir,
        env=env,
        check=True,
    )


def wait_status(client, login):
    for _ in range(60):
        result = client.status(login.state)
        if result is not None:
            return result
        time.sleep(0.1)
    raise AssertionError("Timed out waiting for fixture")


def roundtrip(url):
    assert url.startswith("http://127.0.0.1:")
    account = Account(1, "codex-demo@example.test", "", "", "", "", "new", "", "", "")
    with CPA(url, "local-test") as client:
        assert client.detect() == [] and client.version == "v8"
        login = client.start(account.email, None)
        assert login.guarded
        client.callback(login.state, "wrong")
        with pytest.raises(Problem, match="拒绝保存"):
            wait_status(client, login)
        assert client.list_credentials() == []
        login = client.start(account.email, None)
        assert login.guarded
        client.callback(login.state, "demo")
        outcome = wait_status(client, login)
        saved = client.list_credentials()
        assert len(saved) == 1
        verified = verify_result(account, [], saved, outcome, None)
        assert verified.email == account.email
        another = client.start(account.email, None)
        assert client.cancel(another.state)


if __name__ == "__main__":
    roundtrip(sys.argv[1])
