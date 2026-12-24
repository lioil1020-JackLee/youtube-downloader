#!/usr/bin/env python3
"""Windows YouTube downloader GUI and CLI powered by yt-dlp."""

from __future__ import annotations

import argparse
import json
import hashlib
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

from tool_updater import ToolUpdater, resolve_tool_path


APP_NAME = "YouTube Downloader"
QUALITY_CHOICES = ("best", "2160", "1440", "1080", "720", "480", "audio")
VIDEO_FORMATS = ("mp4", "mkv", "webm")
AUDIO_FORMATS = ("mp3", "m4a", "opus", "wav", "flac")
OUTPUT_FORMATS = VIDEO_FORMATS + AUDIO_FORMATS
BROWSER_CHOICES = ("none", "edge", "chrome", "firefox", "brave")
DEFAULT_PLAYLIST_LIMIT = 100
MAX_PLAYLIST_LIMIT = 500


@dataclass(frozen=True)
class DownloadOptions:
    url: str
    output_dir: str
    quality: str = "best"
    playlist: bool = False
    subtitles: bool = False
    auto_subtitles: bool = False
    subtitle_languages: str = "zh-TW,zh-Hant,zh,en"
    browser_cookies: str = "none"
    audio_format: str = "mp3"
    list_formats: bool = False
    playlist_limit: int = DEFAULT_PLAYLIST_LIMIT
    output_format: str | None = None


def resource_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def tool_path(name: str) -> Path:
    return resolve_tool_path(resource_root(), name)


def validate_url(url: str) -> str:
    cleaned = (url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or parsed.hostname not in (
        "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be", "www.youtu.be"
    ) or parsed.username or parsed.password:
        raise ValueError("請輸入有效的 YouTube 影片或播放清單網址")
    return cleaned


def download_target(options: DownloadOptions) -> tuple[str, bool]:
    parsed = urlparse(validate_url(options.url))
    query = parse_qs(parsed.query)
    list_id = query.get("list", [""])[0]
    video_id = ""
    if parsed.hostname in ("youtu.be", "www.youtu.be"):
        video_id = parsed.path.strip("/")
    elif parsed.path == "/watch":
        video_id = query.get("v", [""])[0]
    elif re.fullmatch(r"/(?:shorts|live|embed)/[^/]+/?", parsed.path):
        video_id = parsed.path.strip("/").split("/")[1]
    elif parsed.path.rstrip("/") != "/playlist":
        raise ValueError("僅支援單支影片或明確的播放清單，不支援頻道、搜尋結果或首頁")
    if video_id and not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
        raise ValueError("影片 ID 格式不正確")
    if options.playlist and list_id:
        if not re.fullmatch(r"[A-Za-z0-9_-]+", list_id):
            raise ValueError("播放清單 ID 格式不正確")
        if list_id.startswith("RD"):
            raise ValueError("YouTube 自動推薦 Mix 清單可能持續延伸，請取消勾選播放清單或使用一般清單")
        if not 1 <= options.playlist_limit <= MAX_PLAYLIST_LIMIT:
            raise ValueError(f"播放清單上限須介於 1 至 {MAX_PLAYLIST_LIMIT} 支")
        return f"https://www.youtube.com/playlist?list={list_id}", True
    if video_id:
        return f"https://www.youtube.com/watch?v={video_id}", False
    if list_id:
        raise ValueError("這是播放清單網址，請勾選「下載播放清單」")
    raise ValueError("找不到有效的影片或播放清單 ID")


def playlist_snapshot(data: dict, limit: int) -> tuple[list[str], str]:
    entries = data.get("entries")
    if not isinstance(entries, list):
        raise ValueError("無法取得播放清單影片清單，已停止下載")
    count = data.get("playlist_count")
    if len(entries) > limit or (isinstance(count, int) and count > limit):
        raise ValueError(f"播放清單超過設定上限 {limit} 支，未下載任何影片；請調高上限後重試")
    urls = []
    seen = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        video_id = entry.get("id")
        if entry.get("_type") in ("playlist", "multi_video") or not isinstance(video_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
            raise ValueError("播放清單包含非單支影片項目，已停止以避免展開其他清單")
        if video_id not in seen:
            seen.add(video_id)
            urls.append(f"https://www.youtube.com/watch?v={video_id}")
    if not urls:
        raise ValueError("播放清單沒有可辨識的影片")
    title = str(data.get("title") or "播放清單")
    title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", title).strip(" .")[:100] or "播放清單"
    # Stable safe prefix also avoids Windows device names.
    title = "清單 - " + title
    return urls, title


def build_playlist_probe(options: DownloadOptions, executable: Path) -> list[str]:
    url, is_playlist = download_target(options)
    if not is_playlist:
        raise ValueError("不是播放清單")
    command = [
        str(executable), "--ignore-config", "--yes-playlist", "--flat-playlist",
        "--dump-single-json", "--skip-download", "--no-warnings",
        "--playlist-items", f"1:{options.playlist_limit + 1}",
        "--socket-timeout", "20", "--retries", "2", "--extractor-retries", "2",
    ]
    if options.browser_cookies != "none":
        if options.browser_cookies not in BROWSER_CHOICES:
            raise ValueError("不支援的瀏覽器")
        command.extend(["--cookies-from-browser", options.browser_cookies])
    return command + ["--", url]


def quality_selector(quality: str) -> str:
    if quality == "best":
        return "bv*+ba/b"
    if quality == "audio":
        return "ba/b"
    if quality not in QUALITY_CHOICES:
        raise ValueError(f"不支援的畫質選項: {quality}")
    height = int(quality)
    return f"bv*[height<={height}]+ba/b[height<={height}]"


def selected_format(options: DownloadOptions) -> str:
    fmt = options.output_format or (options.audio_format if options.quality == "audio" else "mp4")
    if fmt not in OUTPUT_FORMATS:
        raise ValueError(f"不支援的輸出格式: {fmt}")
    return fmt


def download_profile(options: DownloadOptions) -> str:
    fmt = selected_format(options)
    if fmt in AUDIO_FORMATS:
        return fmt
    quality = "best" if options.quality == "audio" else options.quality
    quality_selector(quality)
    return f"{fmt}-{quality}"


def system_temp_root() -> Path:
    return Path(tempfile.gettempdir()).resolve() / "youtube-downloader"


def download_paths(
    options: DownloadOptions,
    temp_root: Path | None = None,
) -> tuple[Path, Path]:
    if not options.output_dir.strip():
        raise ValueError("請選擇輸出資料夾")
    output = Path(options.output_dir).expanduser().resolve()
    root = Path(temp_root or system_temp_root()).expanduser().resolve()
    key = hashlib.sha256(os.path.normcase(str(output)).encode("utf-8")).hexdigest()[:12]
    profile = download_profile(options)
    return output, root / f"youtube-{key}-{profile}"


def build_command(
    options: DownloadOptions,
    executable: Path | None = None,
    *,
    snapshot: tuple[list[str], str] | None = None,
    temp_root: Path | None = None,
) -> list[str]:
    url, is_playlist = download_target(options)
    if is_playlist and snapshot is None:
        raise ValueError("請先取得有限的播放清單快照")
    urls, title = snapshot if is_playlist else ([url], "")
    yt_dlp = executable or tool_path("yt-dlp.exe")
    output_dir, temp_dir = download_paths(options, temp_root)
    fmt = selected_format(options)
    profile = download_profile(options)
    ffmpeg = tool_path("ffmpeg.exe")

    command = [
        str(yt_dlp),
        "--ignore-config",
        "--newline",
        "--socket-timeout", "30",
        "--retries", "3",
        "--fragment-retries", "3",
        "--extractor-retries", "2",
        "--no-keep-video",
        "--no-color",
        "--windows-filenames",
        "--trim-filenames",
        "180",
        "--continue",
        "--no-overwrites",
        "--no-post-overwrites",
        "--paths",
        f"home:{output_dir}",
        "--paths",
        f"temp:{temp_dir}",
        "--download-archive",
        str(output_dir / f".youtube-downloader-archive-{profile}.txt"),
        "--ffmpeg-location",
        str(ffmpeg.parent),
    ]

    deno = tool_path("deno.exe")
    if deno.is_file():
        command.extend(["--js-runtimes", f"deno:{deno}"])

    if options.browser_cookies != "none":
        if options.browser_cookies not in BROWSER_CHOICES:
            raise ValueError(f"不支援的瀏覽器: {options.browser_cookies}")
        command.extend(["--cookies-from-browser", options.browser_cookies])

    if options.list_formats:
        command.extend(["--no-playlist", "--list-formats", "--", *urls])
        return command

    # Only explicit, canonical watch URLs are passed to yt-dlp. Never allow
    # the actual download process to recursively expand playlist URLs.
    # Keep each output format in its own filename namespace. Otherwise yt-dlp
    # may reuse an existing final MP4 as an audio conversion input and delete it.
    profile_label = profile.upper()
    template = f"%(title).160B [%(id)s] [{profile_label}].%(ext)s"
    if is_playlist:
        template = title.replace("%", "%%") + "/" + template
    command.extend(["--no-playlist", "--output", template])
    # Extra defensive ceiling: the normalized input list is already finite.
    command.extend(["--max-downloads", str(len(urls))])

    if fmt in AUDIO_FORMATS:
        command.extend(["--format", "ba/b", "--extract-audio", "--audio-format", fmt,
                        "--audio-quality", "0"])
    else:
        quality = "best" if options.quality == "audio" else options.quality
        if fmt == "webm":
            height = "" if quality == "best" else f"[height<={int(quality)}]"
            # WebM requires compatible source streams; fail instead of saving a different format.
            selector = f"bv*[ext=webm]{height}+ba[ext=webm]/b[ext=webm]{height}"
        else:
            selector = quality_selector(quality)
        command.extend(["--format", selector, "--merge-output-format", fmt, "--remux-video", fmt])
        if fmt == "mp4":
            command.extend(["--format-sort", "res,vcodec:h264,lang,quality,fps,hdr:12,acodec:aac"])

    if options.subtitles:
        command.extend(
            [
                "--write-subs",
                "--sub-langs",
                options.subtitle_languages or "all",
                "--convert-subs",
                "srt",
            ]
        )
        if options.auto_subtitles:
            command.append("--write-auto-subs")

    command.extend(["--", *urls])
    return command


def parse_progress(line: str) -> float | None:
    match = re.search(r"\[download\]\s+(\d+(?:\.\d+)?)%", line)
    if not match:
        return None
    return min(100.0, max(0.0, float(match.group(1))))


class DownloadProcess:
    def __init__(self) -> None:
        self.process: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self._cancel_requested = threading.Event()

    def prepare(self) -> None:
        self._cancel_requested.clear()

    def _spawn(self, command: list[str], **kwargs) -> subprocess.Popen:
        with self._lock:
            if self._cancel_requested.is_set():
                raise InterruptedError("下載已取消")
            self.process = subprocess.Popen(command, **kwargs)
            return self.process

    def run(
        self,
        options: DownloadOptions,
        on_line: Callable[[str], None] = print,
        on_progress: Callable[[float], None] | None = None,
        confirm_playlist: Callable[[str, int], bool] | None = None,
    ) -> int:
        if options.list_formats:
            return self._run_session(
                options,
                None,
                on_line,
                on_progress,
                confirm_playlist,
            )

        temp_base = system_temp_root()
        temp_base.mkdir(parents=True, exist_ok=True)
        session_root = Path(tempfile.mkdtemp(prefix="session-", dir=temp_base))
        try:
            return self._run_session(
                options,
                session_root,
                on_line,
                on_progress,
                confirm_playlist,
            )
        finally:
            try:
                shutil.rmtree(session_root)
                try:
                    temp_base.rmdir()
                except OSError:
                    pass
                on_line("本次暫存已自動清除")
            except OSError as exc:
                on_line(f"警告：暫存自動清除失敗：{exc}")

    def _run_session(
        self,
        options: DownloadOptions,
        temp_root: Path | None,
        on_line: Callable[[str], None],
        on_progress: Callable[[float], None] | None,
        confirm_playlist: Callable[[str, int], bool] | None,
    ) -> int:
        yt_dlp = tool_path("yt-dlp.exe")
        if not yt_dlp.is_file():
            raise FileNotFoundError(f"找不到 yt-dlp: {yt_dlp}")

        output_dir, temp_dir = download_paths(options, temp_root)
        if not options.list_formats:
            output_dir.mkdir(parents=True, exist_ok=True)
            temp_dir.mkdir(parents=True, exist_ok=True)
            on_line(f"輸出格式：{selected_format(options).upper()}")
            on_line(f"暫存資料夾：{temp_dir}（執行結束自動清除）")
            on_line(f"輸出資料夾：{output_dir}")
        environment = os.environ.copy()
        environment["PATH"] = str(yt_dlp.parent) + os.pathsep + environment.get("PATH", "")
        environment["PYTHONIOENCODING"] = "utf-8"
        creation_flags = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW) if os.name == "nt" else 0
        common = dict(stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                      errors="replace", env=environment, creationflags=creation_flags)
        _, is_playlist = download_target(options)
        snapshot = None
        if is_playlist:
            on_line(f"正在取得播放清單（上限 {options.playlist_limit} 支）...")
            probe = self._spawn(build_playlist_probe(options, yt_dlp),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, **common)
            try:
                try:
                    output, error = probe.communicate(timeout=120)
                except subprocess.TimeoutExpired:
                    self.cancel()
                    probe.communicate()
                    raise ValueError("讀取播放清單逾時，未下載任何影片")
                if self._cancel_requested.is_set():
                    return 130
                if probe.returncode:
                    raise ValueError(f"無法讀取播放清單：{error.strip()[-1000:]}")
                snapshot = playlist_snapshot(json.loads(output), options.playlist_limit)
                on_line(f"播放清單：{snapshot[1]}；共 {len(snapshot[0])} 支不重複影片")
                if confirm_playlist and not confirm_playlist(snapshot[1], len(snapshot[0])):
                    return 130
            except BaseException:
                if probe.poll() is None:
                    self.cancel()
                raise
            finally:
                with self._lock:
                    self.process = None
        else:
            on_line("僅下載單支影片")
        command = build_command(
            options,
            yt_dlp,
            snapshot=snapshot,
            temp_root=temp_root,
        )
        process = self._spawn(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **common)

        try:
            assert process.stdout is not None
            for raw_line in process.stdout:
                line = raw_line.rstrip()
                on_line(line)
                progress = parse_progress(line)
                if progress is not None and on_progress:
                    on_progress(progress)
            code = process.wait()
            return 130 if self._cancel_requested.is_set() else code
        except BaseException:
            if process.poll() is None:
                self.cancel()
            raise
        finally:
            with self._lock:
                self.process = None

    def cancel(self) -> bool:
        self._cancel_requested.set()
        with self._lock:
            process = self.process
        if process is None or process.poll() is not None:
            return True

        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            process.send_signal(signal.SIGTERM)
        return True


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="YouTube 影片下載器")
    parser.add_argument("--url", help="影片或播放清單網址")
    parser.add_argument("--output-dir", default=r"F:\tmp")
    parser.add_argument("--quality", choices=QUALITY_CHOICES, default="best")
    parser.add_argument("--output-format", choices=OUTPUT_FORMATS, help="輸出格式（預設 mp4；支援影片或音訊）")
    parser.add_argument("--audio-format", choices=AUDIO_FORMATS, default="mp3")
    parser.add_argument("--playlist", action="store_true", dest="playlist")
    parser.add_argument("--no-playlist", action="store_false", dest="playlist")
    parser.add_argument("--playlist-limit", type=int, default=DEFAULT_PLAYLIST_LIMIT, help="播放清單允許的最大影片數（1-500）")
    parser.add_argument("--subtitles", action="store_true")
    parser.add_argument("--auto-subtitles", action="store_true")
    parser.add_argument("--subtitle-languages", default="zh-TW,zh-Hant,zh,en")
    parser.add_argument("--cookies-from-browser", choices=BROWSER_CHOICES, default="brave")
    parser.add_argument("--list-formats", action="store_true")
    parser.add_argument(
        "--update-tools",
        action="store_true",
        help="立即更新 yt-dlp、FFmpeg 與 Deno，完成後結束",
    )
    parser.add_argument(
        "--no-auto-update",
        action="store_true",
        help="略過每日自動工具更新檢查",
    )
    parser.add_argument("--no-ui", action="store_true")
    parser.set_defaults(playlist=False)
    return parser.parse_args()


def options_from_args(args: argparse.Namespace) -> DownloadOptions:
    if not args.url:
        raise ValueError("CLI 模式必須提供 --url")
    return DownloadOptions(
        url=args.url,
        output_dir=args.output_dir,
        quality=args.quality,
        playlist=args.playlist,
        subtitles=args.subtitles,
        auto_subtitles=args.auto_subtitles,
        subtitle_languages=args.subtitle_languages,
        browser_cookies=args.cookies_from_browser,
        audio_format=args.audio_format,
        list_formats=args.list_formats,
        playlist_limit=args.playlist_limit,
        output_format=args.output_format,
    )


def run_gui(defaults: argparse.Namespace) -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title(APP_NAME)
    root.geometry("760x680")
    root.minsize(680, 580)

    icon = resource_root() / "youtube-downloader.ico"
    if icon.is_file():
        try:
            root.iconbitmap(icon)
        except Exception:
            pass

    main = ttk.Frame(root, padding=12)
    main.pack(fill="both", expand=True)
    main.columnconfigure(1, weight=1)
    main.rowconfigure(9, weight=1)

    url_var = tk.StringVar(value=defaults.url or "")
    output_var = tk.StringVar(value=defaults.output_dir)
    quality_var = tk.StringVar(value=defaults.quality if defaults.quality != "audio" else "best")
    format_var = tk.StringVar(value=defaults.output_format or (defaults.audio_format if defaults.quality == "audio" else "mp4"))
    playlist_var = tk.BooleanVar(value=defaults.playlist)
    playlist_limit_var = tk.StringVar(value=str(defaults.playlist_limit))
    subtitles_var = tk.BooleanVar(value=defaults.subtitles)
    auto_subtitles_var = tk.BooleanVar(value=defaults.auto_subtitles)
    languages_var = tk.StringVar(value=defaults.subtitle_languages)
    browser_var = tk.StringVar(value=defaults.cookies_from_browser)
    status_var = tk.StringVar(value="就緒")
    event_queue: queue.Queue[tuple[str, object]] = queue.Queue()
    runner = DownloadProcess()
    updater = ToolUpdater(resource_root())
    update_running = False
    download_running = False

    ttk.Label(main, text="影片或播放清單網址").grid(row=0, column=0, sticky="w", pady=4)
    url_entry = ttk.Entry(main, textvariable=url_var)
    url_entry.grid(row=0, column=1, columnspan=2, sticky="ew", pady=4)

    ttk.Label(main, text="輸出資料夾").grid(row=1, column=0, sticky="w", pady=4)
    ttk.Entry(main, textvariable=output_var).grid(row=1, column=1, sticky="ew", pady=4)

    def browse_output() -> None:
        selected = filedialog.askdirectory(title="選擇輸出資料夾")
        if selected:
            output_var.set(selected)

    ttk.Button(main, text="瀏覽", command=browse_output).grid(row=1, column=2, padx=(6, 0))

    options_frame = ttk.LabelFrame(main, text="下載選項", padding=10)
    options_frame.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(10, 6))
    for column in range(4):
        options_frame.columnconfigure(column, weight=1)

    ttk.Label(options_frame, text="畫質").grid(row=0, column=0, sticky="w")
    quality_box = ttk.Combobox(
        options_frame,
        textvariable=quality_var,
        values=tuple(q for q in QUALITY_CHOICES if q != "audio"),
        state="readonly",
        width=12,
    )
    quality_box.grid(row=1, column=0, sticky="ew", padx=(0, 6))

    ttk.Label(options_frame, text="輸出格式").grid(row=0, column=1, sticky="w")
    ttk.Combobox(
        options_frame,
        textvariable=format_var,
        values=OUTPUT_FORMATS,
        state="readonly",
        width=12,
    ).grid(row=1, column=1, sticky="ew", padx=6)

    def refresh_format(*_args) -> None:
        quality_box.configure(state="disabled" if format_var.get() in AUDIO_FORMATS else "readonly")
    format_var.trace_add("write", refresh_format)
    refresh_format()

    ttk.Label(options_frame, text="Cookies 瀏覽器").grid(row=0, column=2, sticky="w")
    ttk.Combobox(
        options_frame,
        textvariable=browser_var,
        values=BROWSER_CHOICES,
        state="readonly",
        width=12,
    ).grid(row=1, column=2, sticky="ew", padx=6)

    ttk.Checkbutton(options_frame, text="下載播放清單", variable=playlist_var).grid(
        row=1, column=3, sticky="w", padx=(6, 0)
    )

    ttk.Label(options_frame, text="清單影片上限（1–500）").grid(row=2, column=2, sticky="e", pady=(6, 0))
    ttk.Spinbox(options_frame, from_=1, to=MAX_PLAYLIST_LIMIT, textvariable=playlist_limit_var, width=8).grid(row=2, column=3, sticky="w", pady=(6, 0))

    subtitle_frame = ttk.LabelFrame(main, text="字幕", padding=10)
    subtitle_frame.grid(row=3, column=0, columnspan=3, sticky="ew", pady=6)
    subtitle_frame.columnconfigure(2, weight=1)
    ttk.Checkbutton(subtitle_frame, text="下載字幕", variable=subtitles_var).grid(
        row=0, column=0, sticky="w"
    )
    ttk.Checkbutton(subtitle_frame, text="包含自動字幕", variable=auto_subtitles_var).grid(
        row=0, column=1, sticky="w", padx=12
    )
    ttk.Entry(subtitle_frame, textvariable=languages_var).grid(row=0, column=2, sticky="ew")

    progress = ttk.Progressbar(main, mode="determinate", maximum=100)
    progress.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(10, 4))
    ttk.Label(main, textvariable=status_var).grid(row=5, column=0, columnspan=3, sticky="w")

    button_frame = ttk.Frame(main)
    button_frame.grid(row=6, column=0, columnspan=3, sticky="ew", pady=8)
    button_frame.columnconfigure(0, weight=1)

    log = tk.Text(main, height=16, wrap="word", state="disabled")
    log.grid(row=9, column=0, columnspan=3, sticky="nsew", pady=(4, 0))
    scrollbar = ttk.Scrollbar(main, orient="vertical", command=log.yview)
    scrollbar.grid(row=9, column=3, sticky="ns")
    log.configure(yscrollcommand=scrollbar.set)

    def append_log(message: str) -> None:
        log.configure(state="normal")
        log.insert("end", message + "\n")
        log.see("end")
        log.configure(state="disabled")

    def collect_options() -> DownloadOptions:
        return DownloadOptions(
            url=url_var.get(),
            output_dir=output_var.get(),
            quality=quality_var.get(),
            playlist=playlist_var.get(),
            playlist_limit=int(playlist_limit_var.get()),
            subtitles=subtitles_var.get(),
            auto_subtitles=auto_subtitles_var.get(),
            subtitle_languages=languages_var.get(),
            browser_cookies=browser_var.get(),
            output_format=format_var.get(),
        )

    def confirm_playlist(title: str, count: int) -> bool:
        response = {"accepted": False}
        ready = threading.Event()
        event_queue.put(("confirm_playlist", (title, count, response, ready)))
        while not ready.wait(0.2):
            if runner._cancel_requested.is_set():
                return False
        return response["accepted"] and not runner._cancel_requested.is_set()

    def download_worker(options: DownloadOptions) -> None:
        try:
            exit_code = runner.run(
                options,
                on_line=lambda line: event_queue.put(("line", line)),
                on_progress=lambda value: event_queue.put(("progress", value)),
                confirm_playlist=confirm_playlist,
            )
            event_queue.put(("done", exit_code))
        except InterruptedError:
            event_queue.put(("done", 130))
        except Exception as exc:
            event_queue.put(("error", str(exc)))

    def update_worker(force: bool) -> None:
        try:
            results = updater.update_all(
                force=force,
                on_line=lambda line: event_queue.put(("line", line)),
            )
            event_queue.put(("update_done", results))
        except Exception as exc:
            event_queue.put(("update_error", str(exc)))

    def start_update(force: bool = True) -> None:
        nonlocal update_running
        if update_running or download_running:
            return
        update_running = True
        status_var.set("正在檢查工具更新")
        start_button.configure(state="disabled")
        update_button.configure(state="disabled")
        threading.Thread(target=update_worker, args=(force,), daemon=True).start()

    def start_download() -> None:
        nonlocal download_running
        if update_running or download_running:
            return
        try:
            options = collect_options()
            download_target(options)
            download_paths(options)
            if not options.output_dir.strip():
                raise ValueError("請選擇輸出資料夾")
            if not tool_path("yt-dlp.exe").is_file():
                raise FileNotFoundError("缺少 exe/yt-dlp.exe")
            if not tool_path("ffmpeg.exe").is_file():
                raise FileNotFoundError("缺少 exe/ffmpeg.exe")
        except Exception as exc:
            messagebox.showerror(APP_NAME, str(exc))
            return

        download_running = True
        runner.prepare()
        progress["value"] = 0
        status_var.set("下載中")
        start_button.configure(state="disabled")
        cancel_button.configure(state="normal")
        update_button.configure(state="disabled")
        append_log("=" * 64)
        threading.Thread(target=download_worker, args=(options,), daemon=True).start()

    def cancel_download() -> None:
        if runner.cancel():
            status_var.set("正在取消")
            append_log("已送出取消要求")

    start_button = ttk.Button(button_frame, text="開始下載", command=start_download)
    start_button.grid(row=0, column=1, padx=4)
    update_button = ttk.Button(button_frame, text="更新工具", command=start_update)
    update_button.grid(row=0, column=2, padx=4)
    cancel_button = ttk.Button(
        button_frame,
        text="取消",
        command=cancel_download,
        state="disabled",
    )
    cancel_button.grid(row=0, column=3, padx=4)

    def poll_events() -> None:
        nonlocal update_running, download_running
        try:
            while True:
                kind, value = event_queue.get_nowait()
                if kind == "line":
                    append_log(str(value))
                elif kind == "confirm_playlist":
                    title, count, response, ready = value
                    try:
                        if not runner._cancel_requested.is_set():
                            response["accepted"] = messagebox.askyesno(APP_NAME, f"{title}\n共 {count} 支不重複影片。確定下載？")
                    finally:
                        ready.set()
                elif kind == "progress":
                    progress["value"] = float(value)
                    status_var.set(f"下載中 {float(value):.1f}%")
                elif kind == "done":
                    download_running = False
                    exit_code = int(value)
                    status_var.set("完成" if exit_code == 0 else "已取消" if exit_code == 130 else f"失敗，代碼 {exit_code}")
                    start_button.configure(state="normal")
                    cancel_button.configure(state="disabled")
                    update_button.configure(state="normal")
                    if exit_code == 0:
                        progress["value"] = 100
                elif kind == "error":
                    download_running = False
                    status_var.set("執行失敗")
                    append_log(f"錯誤: {value}")
                    start_button.configure(state="normal")
                    cancel_button.configure(state="disabled")
                    update_button.configure(state="normal")
                elif kind == "update_done":
                    update_running = False
                    results = list(value)
                    failures = sum(result.status == "failed" for result in results)
                    updates = sum(result.status == "updated" for result in results)
                    if not results:
                        status_var.set("工具近期已檢查，略過")
                    elif failures:
                        status_var.set(f"工具更新完成，{failures} 項失敗")
                    elif updates:
                        status_var.set(f"工具更新完成，已更新 {updates} 項")
                    else:
                        status_var.set("工具已是最新版")
                    start_button.configure(state="normal")
                    update_button.configure(state="normal")
                elif kind == "update_error":
                    update_running = False
                    status_var.set("工具更新失敗")
                    append_log(f"更新錯誤: {value}")
                    start_button.configure(state="normal")
                    update_button.configure(state="normal")
        except queue.Empty:
            pass
        root.after(100, poll_events)

    def on_close() -> None:
        runner.cancel()
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", on_close)
    root.after(100, poll_events)
    if not defaults.no_auto_update:
        root.after(250, lambda: start_update(False))
    url_entry.focus_set()
    root.mainloop()
    return 0


def attach_cli_console() -> None:
    if os.name != "nt" or sys.stdout is not None:
        return
    # Never allocate a console. When launched from an existing terminal, CLI
    # arguments can still write there; double-click GUI startup remains silent.
    import ctypes
    try:
        if ctypes.windll.kernel32.AttachConsole(0xFFFFFFFF):
            ctypes.windll.kernel32.SetConsoleCP(65001)
            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace")
            sys.stderr = sys.stdout
    except OSError:
        pass


def main() -> int:
    if len(sys.argv) > 1:
        attach_cli_console()
    args = parse_args()
    updater = ToolUpdater(resource_root())
    if args.update_tools:
        results = updater.update_all(force=True)
        return 1 if any(result.status == "failed" for result in results) else 0
    if not args.no_ui and not args.url:
        return run_gui(args)

    try:
        options = options_from_args(args)
        download_target(options)
        if not args.no_auto_update:
            updater.update_all(force=False)
        runner = DownloadProcess()
        return runner.run(options)
    except (ValueError, FileNotFoundError) as exc:
        print(f"錯誤: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        if "runner" in locals():
            runner.cancel()
        print("已取消", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
