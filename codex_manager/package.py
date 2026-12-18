"""Windows 便携包协议。构建、发布、客户端和独立助手使用相同的校验规则。"""

import hashlib
import json
import os
import re
import shutil
import stat
import sys
import tomllib
from pathlib import Path, PureWindowsPath
from zipfile import ZipFile

REPOSITORY = "taoyuan11/codex-manager"
APP = "CodexManager.exe"
HELPER = "CodexManagerUpdater.exe"
INFO = "package-info.json"
FILES = "package-files.json"
ROOT_FILES = {APP, HELPER, INFO, "README.md"}
REQUIRED = ROOT_FILES | {
    "_internal/codex_manager/login.js",
    "_internal/PySide6/plugins/platforms/qwindows.dll",
    "_internal/cm-version",
}
MAX_DOWNLOAD = 512 * 1024**2
MAX_EXTRACT = 1024**3
MAX_FILES = 8192


def version(value: str) -> tuple[int, ...]:
    if not isinstance(value, str) or not re.fullmatch(
        r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}", value
    ):
        raise ValueError("版本必须为三段数字，例如 1.1.0。")
    parts = tuple(map(int, value.split(".")))
    if max(parts) > 65535:
        raise ValueError("版本号每段不能超过 65535。")
    return parts


def app_version() -> str:
    if getattr(sys, "frozen", False):
        value = (Path(sys._MEIPASS) / "cm-version").read_text("ascii").strip()
    else:
        with (Path(__file__).resolve().parents[1] / "pyproject.toml").open("rb") as stream:
            value = tomllib.load(stream)["project"]["version"]
    version(value)
    return value


def archive_name(value):
    version(value)
    return f"CodexManager-{value}-Windows-x64.zip"


def digest(path: Path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def fingerprint(path: Path):
    return {"bytes": path.stat().st_size, "sha256": digest(path)}


def package_info(value):
    version(value)
    return {"schemaVersion": 1, "product": "CodexManager", "platform": "win-x64", "version": value}


def manifest(value, archive):
    return {
        "schemaVersion": 1,
        "platform": "win-x64",
        "version": value,
        "archive": archive_name(value),
        **fingerprint(archive),
    }


def write_json(path, data):
    path.write_text(
        json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )


def read_json(path):
    if path.stat().st_size > 4 * 1024**2:
        raise ValueError("文件清单过大。")
    result = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise TypeError("无效的文件清单。")
    return result


def safe_name(name):
    # 拒绝 Windows 设备名、NTFS 数据流、别名路径和跳出程序目录的文件。
    if name not in ROOT_FILES | {FILES} and not name.startswith("_internal/"):
        raise ValueError("更新包包含非程序文件。")
    for part in name.split("/"):
        if (
            not part
            or part.endswith((".", " "))
            or re.search(r'[\x00-\x1f<>:"\\|?*]', part)
            or PureWindowsPath(part).is_reserved()
        ):
            raise ValueError("更新包含无效路径。")


def checked_path(root, name):
    safe_name(name)
    path = root
    for part in name.split("/"):
        path = path / part
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"程序目录存在链接或联接点，请先移除：{name}")
    return path


def scan(root):
    entries = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and path != root / FILES:
            name = path.relative_to(root).as_posix()
            entries[name] = fingerprint(checked_path(root, name))
    return entries


def inventory(root, expected=None):
    info = read_json(checked_path(root, INFO))
    value = info.get("version")
    if info != package_info(value) or (expected is not None and value != expected):
        raise ValueError("程序包版本或平台不匹配。")
    index = checked_path(root, FILES)
    data = read_json(index)
    entries = data.get("files")
    if (
        data.get("schemaVersion") != 1
        or not isinstance(entries, dict)
        or not REQUIRED <= entries.keys()
        or FILES in entries
        or len(entries) > MAX_FILES
    ):
        raise ValueError("程序包文件清单不完整。")
    entries[FILES] = fingerprint(index)
    if len({name.casefold() for name in entries}) != len(entries):
        raise ValueError("文件清单存在重名路径。")
    for name, expected_hash in entries.items():
        path = checked_path(root, name)
        if not path.is_file() or fingerprint(path) != expected_hash:
            raise ValueError(f"程序文件缺失或被修改：{name}")
    if (root / "_internal/cm-version").read_text("ascii").strip() != value:
        raise ValueError("内部版本与清单不匹配。")
    return value, entries


def extract(archive, destination, value, check_cancel=lambda: None):
    """仅解压到新建的专用目录，完整核验后才允许安装。"""
    seen = set()
    with ZipFile(archive) as bundle:
        members = bundle.infolist()
        size = sum(item.file_size for item in members)
        if len(members) > MAX_FILES + 1 or not 0 < size <= MAX_EXTRACT:
            raise ValueError("安装包解压大小或文件数量异常。")
        if shutil.disk_usage(destination.parent).free < size + 32 * 1024**2:
            raise OSError("磁盘空间不足。")
        destination.mkdir()
        for item in members:
            check_cancel()
            name = item.filename.removeprefix("CodexManager/")
            if (
                name == item.filename
                or item.is_dir()
                or stat.S_ISLNK(item.external_attr >> 16)
                or item.orig_filename != item.filename
                or name.casefold() in seen
            ):
                raise ValueError("更新包目录结构异常。")
            target = checked_path(destination, name)
            seen.add(name.casefold())
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(item) as source, target.open("xb") as output:
                while block := source.read(256 * 1024):
                    check_cancel()
                    output.write(block)
    _, files = inventory(destination, value)
    if len(files) != len(seen):
        raise ValueError("安装包与清单文件数量不符。")
    return files


def cache_for(root):
    key = hashlib.sha256(os.path.normcase(str(root.resolve())).encode()).hexdigest()[:24]
    return Path(os.environ["LOCALAPPDATA"]) / "CodexManager" / "Updates" / key
