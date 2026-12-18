"""同卷暂存、可恢复的文件替换。仅操作两份便携包清单内的程序文件。"""

import os
import re
import shutil
import tempfile
from pathlib import Path

from .package import (
    HELPER,
    cache_for,
    checked_path,
    digest,
    extract,
    fingerprint,
    inventory,
    read_json,
    version,
    write_json,
)


def preflight(root, value, new, *, staged=False):
    current, old = inventory(root)
    if version(current) >= version(value):
        raise ValueError("只能升级到更高版本。")
    if (cache_for(root) / "transaction.json").exists():
        raise ValueError("上次更新尚未完成，请先恢复。")
    if len({name.casefold() for name in old.keys() | new.keys()}) != len(old.keys() | new.keys()):
        raise ValueError("升级路径大小写冲突。")
    for name in new.keys() - old.keys():
        path = checked_path(root, name)
        if path.exists() or any(not p.is_dir() for p in path.parents if p.exists()):
            raise ValueError(f"用户文件与更新路径冲突：{name}")
    size = 0 if staged else sum(item["bytes"] for item in new.values())
    if shutil.disk_usage(root).free < size + 32 * 1024**2:
        raise OSError("程序目录磁盘空间不足。")
    with tempfile.TemporaryFile(dir=root):
        pass
    return current, old


def copy_helper(root):
    cache = cache_for(root)
    cache.mkdir(parents=True, exist_ok=True)
    source = checked_path(root, HELPER)
    helper = cache / HELPER
    temp = cache / (HELPER + ".part")
    if temp.is_symlink() or helper.is_symlink():
        raise ValueError("更新助手缓存路径异常。")
    temp.unlink(missing_ok=True)
    with source.open("rb") as src, temp.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    if digest(temp) != digest(source):
        raise ValueError("更新助手副本校验失败。")
    temp.replace(helper)
    return helper


def save_transaction(journal, data):
    temp = journal.with_suffix(".tmp")
    temp.unlink(missing_ok=True)
    write_json(temp, data)
    with temp.open("rb+") as stream:
        os.fsync(stream.fileno())
    temp.replace(journal)


def rollback(root):
    """回滚可重复执行。未确认的文件冲突保留现场，避免覆盖用户修改。"""
    journal = cache_for(root) / "transaction.json"
    record = read_json(journal)
    if record["root"] != str(root) or not re.fullmatch(r"\.cm-update-[a-z0-9_]{8}", record["stage"]):
        raise ValueError("恢复记录与当前安装目录不一致。")
    stage = root / record["stage"]
    backup = stage / "previous"
    if any(p.is_symlink() or p.is_junction() for p in (stage, backup)):
        raise ValueError("恢复备份路径异常。")
    for name, (old, new) in reversed(list(record["changes"].items())):
        target = checked_path(root, name)
        saved = checked_path(backup, name)
        actual = fingerprint(target) if target.exists() else None
        if actual == old:
            continue
        if actual is not None and actual != new:
            raise ValueError(f"文件被其他程序修改，未覆盖：{name}")
        if old is None:
            target.unlink()
        elif saved.is_file() and fingerprint(saved) == old:
            saved.replace(target)
        else:
            raise ValueError(f"无法验证备份：{name}")
    inventory(root, record["from"])
    journal.unlink()
    shutil.rmtree(stage, ignore_errors=True)


def install(root: Path, archive: Path, value: str, sha256: str, restart):
    """调用者持有安装锁；在新版确认启动前保留备份和恢复记录。"""
    if digest(archive) != sha256:
        raise ValueError("安装包已变化，请重新下载。")
    cache = cache_for(root)
    cache.mkdir(parents=True, exist_ok=True)
    journal = cache / "transaction.json"
    if journal.exists():
        raise ValueError("存在待恢复的安装事务。")
    stage = Path(tempfile.mkdtemp(dir=root, prefix=".cm-update-"))
    try:
        incoming = stage / "new"
        new = extract(archive, incoming, value)
        current, old = preflight(root, value, new, staged=True)
        changes = {
            name: (old.get(name), new.get(name))
            for name in sorted(old.keys() | new.keys())
            if old.get(name) != new.get(name)
        }
        record = {
            "root": str(root),
            "from": current,
            "to": value,
            "stage": stage.name,
            "changes": changes,
        }
        save_transaction(journal, record)
        try:
            for name, (before, after) in changes.items():
                target = checked_path(root, name)
                if before is not None:
                    if fingerprint(target) != before:
                        raise ValueError(f"程序文件在更新期间发生变化：{name}")
                    saved = checked_path(stage / "previous", name)
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    target.rename(saved)
                if after is not None:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    checked_path(incoming, name).rename(target)
            inventory(root, value)
            restart(root)
        except Exception:
            rollback(root)
            raise
        journal.unlink()
    finally:
        if not journal.exists():
            shutil.rmtree(stage, ignore_errors=True)
