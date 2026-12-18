"""公开 GitHub Release 更新源，完全独立于管理服务和账号配置。"""

import json
import re
import shutil
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from zipfile import BadZipFile

import httpx

from .package import MAX_DOWNLOAD, REPOSITORY, archive_name, extract, manifest, version

PAGE = f"https://github.com/{REPOSITORY}/releases"
API = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
HOSTS = {
    "github.com",
    "api.github.com",
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
    "github-releases.githubusercontent.com",
}


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Release:
    value: str
    notes: str
    size: int
    sha256: str
    limited: bool = False

    @property
    def url(self):
        return f"{PAGE}/download/v{self.value}/{archive_name(self.value)}"


def check_due(options, now=None):
    if options.get("check_updates", "1") != "1":
        return False
    try:
        last = int(options.get("update_checked", "0"))
    except ValueError:
        return True
    elapsed = (time.time() if now is None else now) - last
    return last <= 0 or elapsed < 0 or elapsed >= 86400


def require(condition, message="GitHub 发布附件与版本信息不一致。"):
    if not condition:
        raise ValueError(message)


class Source:
    def __init__(self, client, cancelled):
        self.client = client
        self.cancelled = cancelled

    def check_cancel(self):
        if self.cancelled.is_set():
            raise Cancelled()

    def stream(self, url, limit, timeout=30):
        deadline = time.monotonic() + timeout
        for _ in range(6):
            self.check_cancel()
            parts = urlsplit(url)
            require(parts.scheme == "https" and parts.netloc in HOSTS, "更新地址不可信。")
            if parts.hostname == "github.com":
                require(parts.path.startswith(f"/{REPOSITORY}/releases/"), "更新地址不属于 CM 仓库。")
            if parts.hostname == "api.github.com":
                require(url == API, "更新 API 地址异常。")
            with self.client.stream("GET", url, follow_redirects=False) as response:
                if response.has_redirect_location:
                    url = urljoin(url, response.headers["location"])
                    continue
                response.raise_for_status()
                total = 0
                for chunk in response.iter_bytes(chunk_size=128 * 1024):
                    self.check_cancel()
                    if time.monotonic() > deadline:
                        raise httpx.TimeoutException("更新请求超时。")
                    total += len(chunk)
                    require(total <= limit, "更新文件超出预期大小。")
                    yield chunk
                self.check_cancel()
                return
        raise ValueError("更新下载重定向次数过多。")

    def check(self):
        limited = False
        try:
            release = json.loads(b"".join(self.stream(API, 2 * 1024**2)))
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (403, 429):
                raise
            # 匿名 API 限流时只读取官方 Latest 附件，不重复请求 API。
            limited = True
            release = None
        if limited:
            data = json.loads(b"".join(self.stream(f"{PAGE}/latest/download/update.json", 4096)))
            require(isinstance(data, dict))
            value, notes = data.get("version"), ""
        else:
            require(
                isinstance(release, dict)
                and not release.get("draft", True)
                and not release.get("prerelease", True)
            )
            tag = release.get("tag_name")
            require(isinstance(tag, str) and tag.startswith("v"))
            value = tag[1:]
            version(value)
            notes = release.get("body") or ""
            require(isinstance(notes, str) and isinstance(release.get("assets"), list))
            assets = {item["name"]: item for item in release["assets"]}
            for name in ("update.json", archive_name(value), archive_name(value) + ".sha256"):
                require(assets.get(name, {}).get("state") == "uploaded", "正式版缺少必要附件。")
            data = json.loads(b"".join(self.stream(f"{PAGE}/download/{tag}/update.json", 4096)))
            require(isinstance(data, dict))
        name = archive_name(value)
        size, sha = data.get("bytes"), data.get("sha256")
        require(
            data.get("schemaVersion") == 1
            and data.get("platform") == "win-x64"
            and data.get("version") == value
            and data.get("archive") == name
            and type(size) is int
            and 0 < size <= MAX_DOWNLOAD
            and isinstance(sha, str)
            and re.fullmatch("[a-f0-9]{64}", sha)
        )
        if not limited:
            asset = assets[name]
            require(asset.get("size") == size and asset.get("digest") in (None, f"sha256:{sha}"))
        return Release(value, notes[:16000].strip(), size, sha, limited)

    def download(self, release: Release, cache: Path, progress):
        cache.mkdir(exist_ok=True, parents=True)
        if shutil.disk_usage(cache).free < release.size + 32 * 1024**2:
            raise OSError("更新缓存空间不足。")
        name = archive_name(release.value)
        checksum = b"".join(self.stream(release.url + ".sha256", 1024)).decode("ascii").strip()
        require(checksum == f"{release.sha256}  {name}", "SHA-256 校验文件不匹配。")
        with tempfile.TemporaryDirectory(dir=cache, prefix="download-") as tmp:
            partial = Path(tmp) / "download.part"
            with partial.open("xb") as output:
                for block in self.stream(release.url, release.size, 900):
                    output.write(block)
                    progress(output.tell(), release.size)
            validate_download(partial, release)
            extract(partial, Path(tmp) / "verified", release.value, self.check_cancel)
            self.check_cancel()
            result = cache / name
            partial.replace(result)
            return result


def validate_download(archive, release):
    data = manifest(release.value, archive)
    require(
        data["bytes"] == release.size and data["sha256"] == release.sha256,
        "安装包大小或 SHA-256 校验失败，请重试。",
    )


def describe_error(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status in (403, 429):
            return "GitHub 限流或拒绝访问，请稍后重试。"
        if status == 404:
            return "GitHub 暂无正式版或缺少发布附件。"
        return f"更新服务返回 HTTP {status}，请稍后重试。"
    if isinstance(exc, httpx.HTTPError):
        return "无法连接 GitHub，请检查网络后重试。"
    if isinstance(exc, (BadZipFile, json.JSONDecodeError, UnicodeError, KeyError, TypeError)):
        return "更新文件损坏或格式无效，请重试。"
    if isinstance(exc, (ValueError, OSError)):
        return str(exc)
    return "更新未完成，请稍后重试。"
