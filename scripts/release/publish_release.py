"""校验并发布正式便携包；附件全部上传后才公开，已公开的版本禁止覆盖。"""

import argparse
import hashlib
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from codex_manager.package import REPOSITORY, app_version, archive_name, manifest, version


def validate(directory, tag, expected):
    if tag != "v" + expected:
        raise ValueError("Tag does not match project version")
    archive = directory / archive_name(expected)
    details = manifest(expected, archive)
    if json.loads((directory / "update.json").read_text(encoding="utf-8")) != details:
        raise ValueError("Release manifest does not match the archive")
    checksum = directory / (archive.name + ".sha256")
    if checksum.read_text(encoding="ascii").strip() != f"{details['sha256']}  {archive.name}":
        raise ValueError("SHA-256 file does not match")
    return [archive, checksum, directory / "update.json"]


class GitHub:
    def __init__(self, token):
        self.token = token

    def request(self, method, path, body=None, binary=False):
        url = path if path.startswith("https://") else "https://api.github.com" + path
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or parsed.hostname not in {"api.github.com", "uploads.github.com"}:
            raise ValueError("Unexpected GitHub API host")
        headers = {
            "Authorization": "Bearer " + self.token,
            "User-Agent": "CodexManager-release",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2026-03-10",
        }
        if body is not None:
            headers["Content-Type"] = "application/octet-stream" if binary else "application/json"
            body = body if binary else json.dumps(body).encode()
        request = urllib.request.Request(url, data=body, method=method, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=180) as response:
                data = response.read()
                return json.loads(data) if data else None
        except urllib.error.HTTPError as error:
            if method == "GET" and error.code == 404:
                return None
            raise RuntimeError(f"GitHub {method} failed: HTTP {error.code}") from error


def matches(assets, files):
    by_name = {asset["name"]: asset for asset in assets}
    for file in files:
        asset = by_name.get(file.name)
        with file.open("rb") as stream:
            digest = "sha256:" + hashlib.file_digest(stream, "sha256").hexdigest()
        if (
            not asset
            or asset.get("state") != "uploaded"
            or asset.get("size") != file.stat().st_size
            or asset.get("digest") != digest
        ):
            return False
    return True


def publish(api, files, tag, commit):
    base = f"/repos/{REPOSITORY}/releases"
    release = api.request("GET", base + "/tags/" + urllib.parse.quote(tag, safe=""))
    # 按标签查询只返回正式发布，重试时还需要找回未发布的草稿。
    if not release:
        page = 1
        while True:
            releases = api.request("GET", f"{base}?per_page=100&page={page}")
            release = next((item for item in releases if item["tag_name"] == tag), None)
            if release or len(releases) < 100:
                break
            page += 1
    if release and not release["draft"]:
        if release.get("prerelease") or not matches(release["assets"], files):
            raise RuntimeError(
                "Published version differs; publish a new version instead of overwriting"
            )
        return release["html_url"]
    if not release:
        release = api.request(
            "POST",
            base,
            {
                "tag_name": tag,
                "target_commitish": commit,
                "name": tag,
                "body": (
                    f"Windows x64 便携版 · [下载 {tag}](https://github.com/{REPOSITORY}/"
                    f"releases/download/{tag}/{files[0].name})\n\n"
                    "首次使用请完整解压 ZIP 后运行 CodexManager.exe。"
                    "已安装支持更新的版本时，可在「系统设置 → 程序更新」中升级。"
                ),
                "draft": True,
                "prerelease": False,
                "generate_release_notes": True,
            },
        )
    if any(asset["name"] not in {f.name for f in files} for asset in release.get("assets", [])):
        raise RuntimeError("Unexpected draft attachments")
    for file in files:
        previous = next(
            (asset for asset in release.get("assets", []) if asset["name"] == file.name), None
        )
        if previous and matches([previous], [file]):
            continue
        if previous:
            api.request("DELETE", base + "/assets/" + str(previous["id"]))
        upload = (
            release["upload_url"].split("{", 1)[0] + "?" + urllib.parse.urlencode({"name": file.name})
        )
        result = api.request("POST", upload, file.read_bytes(), binary=True)
        if not matches([result], [file]):
            raise RuntimeError("Uploaded asset failed verification; release remains a draft")
    checked = api.request("GET", base + "/" + str(release["id"]))
    if not matches(checked["assets"], files):
        raise RuntimeError("Release assets incomplete; release remains a draft")
    latest = api.request("GET", base + "/latest")
    make_latest = latest is None or version(tag[1:]) > version(latest["tag_name"].removeprefix("v"))
    result = api.request(
        "PATCH",
        base + "/" + str(release["id"]),
        {"draft": False, "prerelease": False, "make_latest": "true" if make_latest else "false"},
    )
    return result["html_url"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    expected = app_version()
    if os.environ["GITHUB_REPOSITORY"] != REPOSITORY:
        raise RuntimeError("Unexpected release repository")
    files = validate(args.directory, args.tag, expected)
    print(publish(GitHub(os.environ["GH_TOKEN"]), files, args.tag, args.commit))
