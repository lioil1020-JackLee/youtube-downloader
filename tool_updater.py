"""Download, verify, and atomically replace bundled media tools."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.request import Request, urlopen


APP_DIR_NAME = "youtube-downloader"
CHECK_INTERVAL_SECONDS = 24 * 60 * 60
GITHUB_API = "https://api.github.com/repos"
FFMPEG_BASE_URL = "https://www.gyan.dev/ffmpeg/builds"
USER_AGENT = "youtube-downloader-tool-updater/1.1"


@dataclass(frozen=True)
class ToolRelease:
    name: str
    version: str
    download_url: str
    checksum_url: str
    asset_name: str
    archive_member: str | None = None
    asset_digest: str | None = None


@dataclass(frozen=True)
class UpdateResult:
    name: str
    status: str
    current_version: str | None
    latest_version: str | None
    message: str


def app_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    if base:
        return Path(base) / APP_DIR_NAME
    return Path.home() / ".local" / "share" / APP_DIR_NAME


def is_onefile_runtime(resource_dir: Path) -> bool:
    return bool(
        getattr(sys, "frozen", False)
        and hasattr(sys, "_MEIPASS")
        and resource_dir.name.upper().startswith("_MEI")
    )


def update_tool_dir(resource_dir: Path) -> Path:
    override = os.environ.get("YOUTUBE_DOWNLOADER_TOOL_DIR")
    if override:
        return Path(override).expanduser().resolve()
    if is_onefile_runtime(resource_dir):
        return app_data_dir() / "tools"
    return resource_dir / "exe"


def resolve_tool_path(resource_dir: Path, name: str) -> Path:
    persistent = update_tool_dir(resource_dir) / name
    bundled = resource_dir / "exe" / name
    if persistent.is_file():
        return persistent
    return bundled


def _request_bytes(url: str, timeout: float = 60.0) -> bytes:
    request = Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": USER_AGENT,
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urlopen(request, timeout=timeout) as response:
        return response.read()


def _request_text(url: str, timeout: float = 60.0) -> str:
    return _request_bytes(url, timeout).decode("utf-8-sig").strip()


def _github_release(repository: str) -> dict[str, object]:
    payload = _request_bytes(f"{GITHUB_API}/{repository}/releases/latest")
    return json.loads(payload.decode("utf-8"))


def _github_asset_record(release: dict[str, object], name: str) -> dict:
    for asset in release.get("assets", []):
        if isinstance(asset, dict) and asset.get("name") == name and isinstance(asset.get("browser_download_url"), str):
            return asset
    raise RuntimeError(f"GitHub Release 缺少資產: {name}")


def _github_asset(release: dict[str, object], name: str) -> str:
    return _github_asset_record(release, name)["browser_download_url"]


def _github_digest(release: dict[str, object], name: str) -> str | None:
    digest = str(_github_asset_record(release, name).get("digest") or "")
    match = re.fullmatch(r"sha256:([a-fA-F0-9]{64})", digest)
    return match.group(1).lower() if match else None


def latest_yt_dlp() -> ToolRelease:
    release = _github_release("yt-dlp/yt-dlp")
    version = str(release["tag_name"]).lstrip("v")
    return ToolRelease(
        name="yt-dlp",
        version=version,
        download_url=_github_asset(release, "yt-dlp.exe"),
        checksum_url=_github_asset(release, "SHA2-256SUMS"),
        asset_name="yt-dlp.exe",
    )


def latest_deno() -> ToolRelease:
    release = _github_release("denoland/deno")
    version = str(release["tag_name"]).lstrip("v")
    asset_name = "deno-x86_64-pc-windows-msvc.zip"
    digest = _github_digest(release, asset_name)
    checksum_url = "" if digest else _github_asset(release, f"{asset_name}.sha256sum")
    return ToolRelease(
        name="Deno",
        version=version,
        download_url=_github_asset(release, asset_name),
        checksum_url=checksum_url,
        asset_name=asset_name,
        archive_member="deno.exe",
        asset_digest=digest,
    )


def latest_ffmpeg() -> ToolRelease:
    asset_name = "ffmpeg-release-essentials.zip"
    version_text = _request_text(f"{FFMPEG_BASE_URL}/{asset_name}.ver")
    version_match = re.search(r"\d+(?:\.\d+)+(?:-[^\s]+)?", version_text)
    if not version_match:
        raise RuntimeError(f"無法解析 FFmpeg 版本: {version_text!r}")
    return ToolRelease(
        name="FFmpeg",
        version=version_match.group(0),
        download_url=f"{FFMPEG_BASE_URL}/{asset_name}",
        checksum_url=f"{FFMPEG_BASE_URL}/{asset_name}.sha256",
        asset_name=asset_name,
        archive_member="bin/ffmpeg.exe",
    )


RELEASE_LOADERS: tuple[tuple[str, Callable[[], ToolRelease], str], ...] = (
    ("yt-dlp.exe", latest_yt_dlp, "yt-dlp"),
    ("ffmpeg.exe", latest_ffmpeg, "FFmpeg"),
    ("deno.exe", latest_deno, "Deno"),
)


def parse_checksum(text: str, asset_name: str) -> str:
    expected_name = Path(asset_name).name.lower()
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in lines:
        # GNU sha256sum, BSD/OpenSSL SHA256(filename)=hash, or hash-only sidecar.
        match = re.fullmatch(r"([0-9a-fA-F]{64})(?:\s+[*]?(.+))?", line)
        if match:
            digest, filename = match.groups()
            if filename is None and len(lines) == 1:
                return digest.lower()
        else:
            bsd = re.fullmatch(r"SHA256\s*\((.+)\)\s*=\s*([0-9a-fA-F]{64})", line, re.IGNORECASE)
            if not bsd:
                continue
            filename, digest = bsd.groups()
        if filename and Path(filename.strip().replace("\\", "/")).name.lower() == expected_name:
            return digest.lower()
    raise RuntimeError(f"校驗檔中找不到 {asset_name} 的 SHA-256")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def executable_version(path: Path, display_name: str) -> str | None:
    if not path.is_file():
        return None
    command = [str(path), "--version"]
    if display_name == "FFmpeg":
        command = [str(path), "-version"]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    lines = (result.stdout or result.stderr or "").splitlines()
    if not lines:
        return None
    first_line = lines[0]
    if display_name == "FFmpeg":
        match = re.search(r"ffmpeg version\s+([^\s]+)", first_line, re.IGNORECASE)
        return match.group(1) if match else first_line.strip()
    if display_name == "Deno":
        match = re.search(r"deno\s+([^\s]+)", first_line, re.IGNORECASE)
        return match.group(1) if match else first_line.strip()
    return first_line.strip()


def versions_match(current: str | None, latest: str) -> bool:
    if not current:
        return False
    current_clean = current.lower().lstrip("v")
    latest_clean = latest.lower().lstrip("v")
    return current_clean == latest_clean or current_clean.startswith(f"{latest_clean}-")


def _extract_executable(archive: Path, member_suffix: str, destination: Path) -> None:
    normalized_suffix = member_suffix.lower().replace("\\", "/")
    with zipfile.ZipFile(archive) as package:
        matches = [
            name
            for name in package.namelist()
            if name.lower().replace("\\", "/").endswith(normalized_suffix)
        ]
        if len(matches) != 1:
            raise RuntimeError(
                f"壓縮檔內應有一個 {member_suffix}，實際找到 {len(matches)} 個"
            )
        with package.open(matches[0]) as source, destination.open("wb") as target:
            shutil.copyfileobj(source, target)


def _install_release(
    release: ToolRelease,
    destination: Path,
    on_line: Callable[[str], None],
) -> str:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="youtube-downloader-update-") as directory:
        temp_dir = Path(directory)
        download = temp_dir / release.asset_name
        expected_checksum = release.asset_digest or parse_checksum(_request_text(release.checksum_url), release.asset_name)

        on_line(f"{release.name}: 下載 {release.version}")
        download.write_bytes(_request_bytes(release.download_url, timeout=300.0))
        actual_checksum = sha256_file(download)
        if actual_checksum != expected_checksum:
            raise RuntimeError(
                f"{release.name} SHA-256 不符: "
                f"預期 {expected_checksum}，實際 {actual_checksum}"
            )

        candidate = temp_dir / destination.name
        if release.archive_member:
            _extract_executable(download, release.archive_member, candidate)
        else:
            shutil.copy2(download, candidate)

        installed_version = executable_version(candidate, release.name)
        if not installed_version:
            raise RuntimeError(f"{release.name} 新檔案無法執行版本檢查")
        if not versions_match(installed_version, release.version):
            raise RuntimeError(
                f"{release.name} 版本不符: 預期 {release.version}，實際 {installed_version}"
            )

        replacement = destination.with_suffix(destination.suffix + ".new")
        try:
            shutil.copy2(candidate, replacement)
            os.replace(replacement, destination)
        finally:
            replacement.unlink(missing_ok=True)
        return installed_version


class ToolUpdater:
    def __init__(self, resource_dir: Path) -> None:
        self.resource_dir = resource_dir
        self.tool_dir = update_tool_dir(resource_dir)
        self.state_path = app_data_dir() / "update-state.json"

    def _last_checked(self) -> float:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return float(data.get("last_checked", 0))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return 0.0

    def is_check_due(self) -> bool:
        return time.time() - self._last_checked() >= CHECK_INTERVAL_SECONDS

    def _save_checked(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.state_path.with_suffix(".tmp")
        temp_path.write_text(
            json.dumps({"last_checked": time.time()}, ensure_ascii=True),
            encoding="utf-8",
        )
        os.replace(temp_path, self.state_path)

    def update_all(
        self,
        force: bool = False,
        on_line: Callable[[str], None] = print,
    ) -> list[UpdateResult]:
        if not force and not self.is_check_due():
            on_line("工具更新：24 小時內已檢查，略過")
            return []

        results: list[UpdateResult] = []
        for filename, release_loader, display_name in RELEASE_LOADERS:
            current_path = resolve_tool_path(self.resource_dir, filename)
            current_version = executable_version(current_path, display_name)
            try:
                release = release_loader()
                if versions_match(current_version, release.version):
                    message = f"{display_name}: 已是最新版 {current_version}"
                    result = UpdateResult(
                        display_name,
                        "current",
                        current_version,
                        release.version,
                        message,
                    )
                else:
                    destination = self.tool_dir / filename
                    installed_version = _install_release(release, destination, on_line)
                    message = (
                        f"{display_name}: 已更新 "
                        f"{current_version or '未安裝'} -> {installed_version}"
                    )
                    result = UpdateResult(
                        display_name,
                        "updated",
                        current_version,
                        installed_version,
                        message,
                    )
            except Exception as exc:
                message = f"{display_name}: 更新失敗：{exc}"
                result = UpdateResult(
                    display_name,
                    "failed",
                    current_version,
                    None,
                    message,
                )
            results.append(result)
            on_line(result.message)

        # A partial failure must not suppress the next automatic retry.
        if not any(result.status == "failed" for result in results):
            self._save_checked()
        return results
