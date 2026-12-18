"""使用模拟 GitHub 及独立便携目录验证下载、安装和恢复，全程不联网。"""

import json
from threading import Event
from zipfile import ZipFile

import httpx
import pytest

from codex_manager.installation import install, rollback
from codex_manager.package import (
    APP,
    FILES,
    INFO,
    REQUIRED,
    cache_for,
    digest,
    extract,
    inventory,
    manifest,
    package_info,
    scan,
    write_json,
)
from codex_manager.update_process import start_and_wait
from codex_manager.updates import API, PAGE, Cancelled, Source, check_due


def make_package(path, value, extra):
    path.mkdir()
    for name in REQUIRED | {extra}:
        target = path / name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_text(value, encoding="ascii")
    write_json(path / INFO, package_info(value))
    write_json(path / FILES, {"schemaVersion": 1, "files": scan(path)})


@pytest.fixture
def packages(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "profile"))
    old = tmp_path / "原程序"
    new = tmp_path / "新程序"
    make_package(old, "1.9.0", "_internal/old.dll")
    make_package(new, "1.10.0", "_internal/new.dll")
    (old / "keep.txt").write_text("local")
    archive = tmp_path / "download.zip"
    with ZipFile(archive, "w") as bundle:
        for item in new.rglob("*"):
            if item.is_file():
                bundle.write(item, "CodexManager/" + item.relative_to(new).as_posix())
    return old, archive


def github(archive, failure=""):
    data = manifest("1.10.0", archive)
    name = data["archive"]
    tag = "v1.10.0"
    assets = [
        {"name": item, "state": "uploaded", "size": data["bytes"]}
        for item in ("update.json", name, name + ".sha256")
    ]
    release = {
        "tag_name": tag,
        "body": "更新说明",
        "prerelease": False,
        "draft": False,
        "assets": assets,
    }

    def send(request):
        assert "authorization" not in request.headers
        url = str(request.url)
        if url == API:
            if failure == "limited":
                return httpx.Response(429)
            if failure == "missing":
                release["assets"].pop()
            if failure in {"prerelease", "draft"}:
                release[failure] = True
            return httpx.Response(200, json=release)
        if url in (f"{PAGE}/download/{tag}/update.json", f"{PAGE}/latest/download/update.json"):
            if failure == "redirect":
                return httpx.Response(302, headers={"Location": "https://bad.invalid/update.json"})
            if failure == "mismatch":
                data["version"] = "2.0.0"
            return httpx.Response(200, json=data)
        if url == f"{PAGE}/download/{tag}/{name}.sha256":
            return httpx.Response(200, text=f"{data['sha256']}  {name}\n")
        if url == f"{PAGE}/download/{tag}/{name}":
            return httpx.Response(
                302, headers={"Location": "https://release-assets.githubusercontent.com/archive"}
            )
        assert url == "https://release-assets.githubusercontent.com/archive"
        content = archive.read_bytes()
        return httpx.Response(200, content=content[:-1] + b"x" if failure == "hash" else content)

    return httpx.Client(transport=httpx.MockTransport(send))


def test_schedule():
    assert check_due({})
    assert not check_due({"check_updates": "0"})
    assert not check_due({"update_checked": "100"}, 86499)
    assert check_due({"update_checked": "100"}, 86500)
    assert check_due({"update_checked": "bad"})
    assert check_due({"update_checked": "888"}, 1)


def test_process_startup_requires_confirmation():
    import sys
    from pathlib import Path

    cwd = Path(__file__).resolve().parents[1]
    ready = "import sys; from codex_manager.update_process import signal_ready; signal_ready(sys.argv[-1])"
    start_and_wait([sys.executable, "-c", ready], cwd, 10000, smoke=True)
    with pytest.raises(RuntimeError, match="启动"):
        start_and_wait([sys.executable, "-c", "raise SystemExit(1)"], cwd, 10000)


@pytest.mark.parametrize("failure", ["redirect", "mismatch", "missing", "prerelease", "draft"])
def test_invalid_release(packages, failure):
    with github(packages[1], failure) as client, pytest.raises(ValueError):
        Source(client, Event()).check()


@pytest.mark.parametrize("mode", ["ok", "limited", "hash", "cancel"])
def test_download(packages, mode):
    old, archive = packages
    cache = cache_for(old)
    stop = Event()
    progress = []

    def report(done, total):
        progress.append((done, total))
        if mode == "cancel":
            stop.set()

    with github(archive, mode) as client:
        source = Source(client, stop)
        release = source.check()
        assert release.limited == (mode == "limited")
        if mode in ("ok", "limited"):
            result = source.download(release, cache, report)
            assert digest(result) == digest(archive)
            assert progress[-1] == (release.size, release.size)
        else:
            with pytest.raises(Cancelled if mode == "cancel" else ValueError):
                source.download(release, cache, report)
            assert not list(cache.iterdir())
    inventory(old, "1.9.0")


@pytest.mark.parametrize(
    "name",
    [
        "../escape",
        "C:/file",
        "_internal/../../outside",
        "_internal/con.txt",
        "_internal/stream:ads",
        "_internal/OLD./x",
        "_internal/CM-VERSION",
        "_internal/unknown",
    ],
)
def test_unsafe_archive(packages, name):
    old, archive = packages
    with ZipFile(archive, "a") as bundle:
        bundle.writestr("CodexManager/" + name, b"extra")
    with pytest.raises(ValueError):
        extract(archive, old.parent / "staged", "1.10.0")
    assert not (old.parent / "outside").exists()


def test_install_preserves_userdata(packages):
    old, archive = packages
    database = cache_for(old).parents[1] / "accounts.sqlite3"
    database.parent.mkdir(parents=True)
    database.write_bytes(b"local data")
    install(old, archive, "1.10.0", digest(archive), lambda root: inventory(root, "1.10.0"))
    assert (old / "keep.txt").read_text() == "local"
    assert database.read_bytes() == b"local data"
    assert not (old / "_internal/old.dll").exists()
    assert (old / "_internal/new.dll").exists()


@pytest.mark.parametrize("mode", ["conflict", "modified", "hash", "startup", "interrupt", "locked"])
def test_recover_installation(packages, mode):
    old, archive = packages
    expected = digest(archive)
    journal = cache_for(old) / "transaction.json"
    if mode == "modified":
        (old / APP).write_text("changed")
    if mode == "conflict":
        (old / "_internal/new.dll").write_text("user file")
    if mode == "hash":
        expected = "0" * 64

    def fail(root):
        inventory(root, "1.10.0")
        if mode == "interrupt":
            raise SystemExit
        raise RuntimeError("startup failure")

    if mode == "locked":
        with (old / "README.md").open("rb"), pytest.raises(PermissionError):
            install(old, archive, "1.10.0", expected, fail)
    elif mode == "interrupt":
        with pytest.raises(SystemExit):
            install(old, archive, "1.10.0", expected, fail)
        assert json.loads(journal.read_text("utf-8"))["from"] == "1.9.0"
        rollback(old)
    else:
        with pytest.raises(RuntimeError if mode == "startup" else ValueError):
            install(old, archive, "1.10.0", expected, fail)
    if mode == "modified":
        assert (old / APP).read_text() == "changed"
    else:
        inventory(old, "1.9.0")
    if mode == "conflict":
        assert (old / "_internal/new.dll").read_text() == "user file"
    assert not journal.exists() and not list(old.glob(".cm-update-*"))
    assert (old / "keep.txt").read_text() == "local"
