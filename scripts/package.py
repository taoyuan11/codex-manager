"""本地和 Actions 共用的 Windows x64 构建入口。"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

import win32api

from codex_manager.installation import copy_helper, install
from codex_manager.package import (
    APP,
    FILES,
    HELPER,
    INFO,
    app_version,
    archive_name,
    cache_for,
    digest,
    inventory,
    manifest,
    package_info,
    scan,
    version,
    write_json,
)

DIST = Path("dist")
BUILD = Path("build")
ROOT = DIST / "CodexManager"


def build_executable(filename, entry, value):
    parts = (*version(value), 0)
    resource = BUILD / f"{filename}.version"
    resource.write_text(
        f"""
VSVersionInfo(
  ffi=FixedFileInfo(filevers={parts}, prodvers={parts}, mask=0x3f, flags=0,
                    OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
  kids=[StringFileInfo([StringTable('040904B0', [
    StringStruct('FileDescription', '{filename[:-4]}'),
    StringStruct('FileVersion', '{value}'),
    StringStruct('OriginalFilename', '{filename}'),
    StringStruct('ProductName', 'Codex Manager'),
    StringStruct('ProductVersion', '{value}')])]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])])
""",
        encoding="utf-8",
    )
    options = [
        "--windowed",
        "--noupx",
        "--noconfirm",
        "--name",
        filename[:-4],
        "--log-level",
        "WARN",
        "--icon",
        str((BUILD / "manager.ico").resolve()),
        "--version-file",
        str(resource.resolve()),
        "--specpath",
        "build",
        "--workpath",
        "build/work",
        "--distpath",
        str(DIST if filename == APP else BUILD),
    ]
    if filename == APP:
        for path, target in (("codex_manager/login.js", "codex_manager"), ("build/cm-version", ".")):
            options += ["--add-data", f"{Path(path).resolve()}:{target}"]
        options += ["--onedir", "--hidden-import", "win32timezone"]
    else:
        options += ["--onefile"]
    subprocess.run([sys.executable, "-m", "PyInstaller", *options, entry], check=True, timeout=600)
    if filename == HELPER:
        shutil.copyfile(BUILD / filename, ROOT / filename)
    actual = win32api.GetFileVersionInfo(
        str(ROOT / filename), "\\StringFileInfo\\040904B0\\FileVersion"
    )
    if actual != value:
        raise ValueError(f"{filename}: invalid version {actual}")


def make_index(root, value):
    write_json(root / INFO, package_info(value))
    write_json(root / FILES, {"schemaVersion": 1, "files": scan(root)})
    return inventory(root, value)[1]


def verify_upgrade(value, archive):
    """仅在临时安装副本中运行，助手和重启后的程序均使用隔离环境。"""
    with tempfile.TemporaryDirectory(prefix="CM-upgrade-") as tmp:
        os.environ["LOCALAPPDATA"] = str(Path(tmp) / "data")
        target = Path(tmp) / "模拟 安装" / "CodexManager"
        shutil.copytree(ROOT, target)
        old = "0.0.0"
        (target / "_internal/cm-version").write_text(old, encoding="ascii")
        (target / "README.md").write_text("old package", encoding="utf-8")
        (target / "_internal/obsolete.dll").write_bytes(b"old")
        (target / APP).write_bytes(b"simulated previous executable")
        make_index(target, old)
        personal = target / "keep.txt"
        personal.write_text("user data")
        cache = cache_for(target)
        helper = copy_helper(target)
        package = cache / archive.name
        shutil.copyfile(archive, package)
        checksum = digest(archive)

        def fail_start(_):
            raise RuntimeError("simulate restart failure")

        try:
            install(target, package, value, checksum, fail_start)
        except RuntimeError as exc:
            if str(exc) != "simulate restart failure":
                raise
        else:
            raise RuntimeError("rollback test failed")
        inventory(target, old)
        print("Rollback verified, testing packaged updater and restart...", flush=True)
        result = subprocess.run(
            [helper, "--test-install", "--root", target, "--version", value, "--sha256", checksum],
            cwd=cache,
            timeout=150,
            check=False,
        )
        if result.returncode:
            error = cache / "update-error.log"
            raise RuntimeError(error.read_text("utf-8") if error.exists() else "Updater startup failed")
        inventory(target, value)
        if (target / "_internal/obsolete.dll").exists() or personal.read_text() != "user data":
            raise RuntimeError("File preservation check failed")
        if (cache / "transaction.json").exists() or list(target.glob(".cm-update-*")):
            raise RuntimeError("Update cleanup failed")
        print("Verified upgrade, restart, data preservation and cleanup.", flush=True)


def source_archive():
    # 只收录明确列出的源码、工作流和测试，绝不向上遍历部署目录。
    files = [
        Path(name)
        for name in (
            "README.md",
            "manager.py",
            "updater.py",
            "build.ps1",
            "pyproject.toml",
            "uv.lock",
            "run.cmd",
            "test.cmd",
            "push-releases.cmd",
            ".gitignore",
            ".gitattributes",
            ".python-version",
            ".github/workflows/build-release.yml",
            "codex_manager/login.js",
        )
    ]
    for pattern in (
        "codex_manager/*.py",
        "scripts/*.py",
        "scripts/release/*.py",
        "scripts/release/*.ps1",
        "tests/*.py",
        "tests/bridge/*.go",
    ):
        files.extend(sorted(Path(".").glob(pattern)))
    with ZipFile(DIST / "CodexManager-source.zip", "w", compression=ZIP_DEFLATED) as bundle:
        for path in files:
            bundle.write(path, "codex-manager/" + path.as_posix())


def main():
    if sys.platform != "win32" or sys.maxsize < 2**32:
        raise RuntimeError("Windows x64 required")
    value = app_version()
    BUILD.mkdir(exist_ok=True)
    (BUILD / "cm-version").write_text(value, encoding="ascii")
    from codex_manager.style import QApplication, icon

    app = QApplication([])
    if not icon("logo", "#ffffff", 128).pixmap(256, 256).save("build/manager.ico", "ICO"):
        raise RuntimeError("App icon generation failed")
    app.quit()
    build_executable(APP, "manager.py", value)
    build_executable(HELPER, "updater.py", value)
    shutil.copyfile("README.md", ROOT / "README.md")
    entries = make_index(ROOT, value)
    subprocess.run([ROOT / APP, "--self-test"], timeout=60, check=True)
    archive = DIST / archive_name(value)
    with ZipFile(archive, "w", compression=ZIP_DEFLATED) as bundle:
        for name in sorted(entries):
            bundle.write(ROOT / name, "CodexManager/" + name)
    verify_upgrade(value, archive)
    data = manifest(value, archive)
    write_json(DIST / "update.json", data)
    (DIST / (archive.name + ".sha256")).write_text(
        f"{data['sha256']}  {archive.name}\n", encoding="ascii", newline="\n"
    )
    shutil.copyfile(archive, DIST / "CodexManager-Windows-x64.zip")
    source_archive()


if __name__ == "__main__":
    main()
