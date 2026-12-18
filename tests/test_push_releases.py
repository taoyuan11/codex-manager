"""隔离用户 Git 配置和网络，在临时裸仓库验证一键发布命令。"""

import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_push_release(tmp_path):
    local = tmp_path / "发布 仓库"
    remote = tmp_path / "本地 远端.git"
    local.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GIT_", "UV_"))}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="file",
        UV_OFFLINE="1",
        UV_PYTHON_DOWNLOADS="never",
    )

    def run(*args, ok=True):
        result = subprocess.run(
            args,
            cwd=local,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=45,
            check=False,
        )
        assert (result.returncode == 0) is ok, result.stdout + result.stderr
        return result.stdout.strip()

    def git(*args):
        return run("git", *args)

    def push(value, ok=True):
        run("cmd.exe", "/d", "/c", "push-releases.cmd", value, ok=ok)

    for name in ("push-releases.cmd", "scripts/release/Push-Releases.ps1", ".gitignore"):
        (local / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, local / name)
    (local / "pyproject.toml").write_text(
        '[project]\nname="fixture"\nversion="1.0.0"\nrequires-python=">=3.12"\n'
    )
    git("init", "-b", "main")
    git("init", "--bare", "-b", "main", str(remote))
    git("config", "user.name", "Release Test")
    git("config", "user.email", "release@example.invalid")
    git("remote", "add", "origin", str(remote))
    run("uv", "lock")
    git("add", "-A")
    git("commit", "-m", "Initial")
    git("push", "origin", "main")
    git("tag", "-a", "unrelated", "-m", "extra")
    git("config", "push.followTags", "true")
    (local / "ignored.txt").write_text("private")
    (local / "change.md").write_text("tracked")
    for value in ("v1.03.1", "v1.1", "65536.0.0"):
        push(value, ok=False)
    assert run("uv", "version", "--short") == "1.0.0"
    push("v1.1.0")
    assert run("uv", "version", "--short") == "1.1.0"
    run("uv", "lock", "--check")
    assert git("status", "--porcelain") == ""
    assert git("show", "HEAD:change.md") == "tracked"
    assert git("log", "-1", "--format=%s") == "chore(release): v1.1.0"
    assert git("cat-file", "-t", "v1.1.0") == "tag"
    assert git("-C", str(remote), "tag") == "v1.1.0"
    assert git("-C", str(remote), "rev-parse", "v1.1.0^{}") == git("rev-parse", "main")
    push("1.1.0", ok=False)
    git("switch", "-c", "work")
    push("1.1.1", ok=False)
    git("switch", "main")
    # 禁用原子推送，确保失败不产生半发布，并能从本地原样恢复。
    git("-C", str(remote), "config", "receive.advertiseAtomic", "false")
    push("1.1.1", ok=False)
    assert git("tag", "-l", "v1.1.1") == "v1.1.1"
    assert git("-C", str(remote), "rev-parse", "main") == git("rev-parse", "v1.1.0^{}")
    git("-C", str(remote), "config", "receive.advertiseAtomic", "true")
    git("push", "--atomic", "--no-follow-tags", "origin", "main", "refs/tags/v1.1.1")
    assert git("-C", str(remote), "rev-parse", "v1.1.1^{}") == git("rev-parse", "main")
