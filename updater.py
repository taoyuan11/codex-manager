"""独立更新助手。由当前版本从本地缓存启动，支持中断后的手动恢复。"""

import argparse
import ctypes
import sys
from contextlib import suppress
from pathlib import Path

from codex_manager.installation import install, rollback
from codex_manager.package import APP, HELPER, archive_name, cache_for, inventory
from codex_manager.update_process import installation_lock, launch, restart, wait_parent


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--parent", type=int)
    parser.add_argument("--version")
    parser.add_argument("--sha256")
    parser.add_argument("--update-ready")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--recover", action="store_true")
    mode.add_argument("--test-install", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve(strict=True)
    cache = cache_for(root)
    journal = cache / "transaction.json"
    exited = False
    try:
        if Path(sys.executable).resolve() != (cache / HELPER).resolve():
            raise ValueError("请从当前安装的更新缓存目录运行助手。")
        if not (args.recover or args.test_install):
            wait_parent(args.parent, args.update_ready)
            exited = True
        with installation_lock(root):
            if args.recover:
                rollback(root)
            else:
                archive = cache / archive_name(args.version)
                install(
                    root,
                    archive,
                    args.version,
                    args.sha256,
                    lambda target: restart(target, args.test_install),
                )
                with suppress(OSError):
                    archive.unlink(missing_ok=True)
        if args.recover:
            launch([root / APP], root)
        return 0
    except Exception as exc:  # noqa: BLE001 - 无控制台助手需要保留失败原因和恢复入口
        cache.mkdir(parents=True, exist_ok=True)
        detail = str(exc)
        if journal.exists():
            detail += f'\n请保留备份并运行恢复命令：\n"{cache / HELPER}" --recover --root "{root}"'
        (cache / "update-error.log").write_text(detail, encoding="utf-8")
        if not args.test_install:
            ctypes.windll.user32.MessageBoxW(None, detail, "Codex Manager · 更新未完成", 0x10)
            if exited and not journal.exists():
                inventory(root)
                launch([root / APP], root)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
