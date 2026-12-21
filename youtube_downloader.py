#!/usr/bin/env python3
"""Windows YouTube downloader GUI and CLI powered by yt-dlp."""

from __future__ import annotations

import argparse
import os
import queue
import re
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from tool_updater import ToolUpdater, resolve_tool_path


APP_NAME = "YouTube Downloader"
QUALITY_CHOICES = ("best", "2160", "1440", "1080", "720", "480", "audio")
AUDIO_FORMATS = ("mp3", "m4a", "opus")
BROWSER_CHOICES = ("none", "edge", "chrome", "firefox", "brave")


@dataclass(frozen=True)
class DownloadOptions:
    url: str
    output_dir: str
    quality: str = "best"
    playlist: bool = True
    subtitles: bool = False
    auto_subtitles: bool = False
    subtitle_languages: str = "zh-TW,zh-Hant,zh,en"
    browser_cookies: str = "none"
    audio_format: str = "mp3"
    list_formats: bool = False


def resource_root() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(__file__).resolve().parent


def tool_path(name: str) -> Path:
    return resolve_tool_path(resource_root(), name)


def validate_url(url: str) -> str:
    cleaned = (url or "").strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("請輸入有效的 http/https 網址")
    return cleaned


def quality_selector(quality: str) -> str:
    if quality == "best":
        return "bv*+ba/b"
    if quality == "audio":
        return "ba/b"
    if quality not in QUALITY_CHOICES:
        raise ValueError(f"不支援的畫質選項: {quality}")
    height = int(quality)
    return f"bv*[height<={height}]+ba/b[height<={height}]"


def build_command(options: DownloadOptions, executable: Path | None = None) -> list[str]:
    url = validate_url(options.url)
    yt_dlp = executable or tool_path("yt-dlp.exe")
    output_dir = Path(options.output_dir).expanduser().resolve()
    ffmpeg = tool_path("ffmpeg.exe")

    command = [
        str(yt_dlp),
        "--newline",
        "--no-color",
        "--windows-filenames",
        "--trim-filenames",
        "180",
        "--continue",
        "--no-overwrites",
        "--paths",
        str(output_dir),
        "--download-archive",
        str(output_dir / ".youtube-downloader-archive.txt"),
        "--ffmpeg-location",
        str(ffmpeg.parent),
    ]

    deno = tool_path("deno.exe")
    if deno.is_file():
        command.extend(["--js-runtimes", f"deno:{deno}"])

    if options.list_formats:
        command.extend(["--list-formats", url])
        return command

    if options.playlist:
        command.extend(
            [
                "--yes-playlist",
                "--output",
                "%(playlist_title,channel)s/%(playlist_index)03d - %(title).180B [%(id)s].%(ext)s",
            ]
        )
    else:
        command.extend(
            [
                "--no-playlist",
                "--output",
                "%(title).180B [%(id)s].%(ext)s",
            ]
        )

    command.extend(["--format", quality_selector(options.quality)])

    if options.quality == "audio":
        if options.audio_format not in AUDIO_FORMATS:
            raise ValueError(f"不支援的音訊格式: {options.audio_format}")
        command.extend(
            [
                "--extract-audio",
                "--audio-format",
                options.audio_format,
                "--audio-quality",
                "0",
            ]
        )
    else:
        command.extend(["--merge-output-format", "mp4"])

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

    if options.browser_cookies != "none":
        if options.browser_cookies not in BROWSER_CHOICES:
            raise ValueError(f"不支援的瀏覽器: {options.browser_cookies}")
        command.extend(["--cookies-from-browser", options.browser_cookies])

    command.append(url)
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

    def run(
        self,
        options: DownloadOptions,
        on_line: Callable[[str], None] = print,
        on_progress: Callable[[float], None] | None = None,
    ) -> int:
        yt_dlp = tool_path("yt-dlp.exe")
        if not yt_dlp.is_file():
            raise FileNotFoundError(f"找不到 yt-dlp: {yt_dlp}")

        output_dir = Path(options.output_dir).expanduser().resolve()
        output_dir.mkdir(parents=True, exist_ok=True)
        command = build_command(options, yt_dlp)
        environment = os.environ.copy()
        environment["PATH"] = str(yt_dlp.parent) + os.pathsep + environment.get("PATH", "")

        creation_flags = 0
        if os.name == "nt":
            creation_flags = subprocess.CREATE_NEW_PROCESS_GROUP

        with self._lock:
            self.process = subprocess.Popen(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=environment,
                creationflags=creation_flags,
            )
            process = self.process

        try:
            assert process.stdout is not None
            for raw_line in process.stdout:
                line = raw_line.rstrip()
                on_line(line)
                progress = parse_progress(line)
                if progress is not None and on_progress:
                    on_progress(progress)
            return process.wait()
        finally:
            with self._lock:
                self.process = None

    def cancel(self) -> bool:
        with self._lock:
            process = self.process
        if process is None or process.poll() is not None:
            return False

        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(process.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        else:
            process.send_signal(signal.SIGTERM)
        return True


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="YouTube 影片下載器")
    parser.add_argument("--url", help="影片或播放清單網址")
    parser.add_argument("--output-dir", default=str(Path.home() / "Downloads" / "YouTube"))
    parser.add_argument("--quality", choices=QUALITY_CHOICES, default="best")
    parser.add_argument("--audio-format", choices=AUDIO_FORMATS, default="mp3")
    parser.add_argument("--playlist", action="store_true", dest="playlist")
    parser.add_argument("--no-playlist", action="store_false", dest="playlist")
    parser.add_argument("--subtitles", action="store_true")
    parser.add_argument("--auto-subtitles", action="store_true")
    parser.add_argument("--subtitle-languages", default="zh-TW,zh-Hant,zh,en")
    parser.add_argument("--cookies-from-browser", choices=BROWSER_CHOICES, default="none")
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
    parser.set_defaults(playlist=True)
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
    )


def run_gui(defaults: argparse.Namespace) -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    root = tk.Tk()
    root.title(APP_NAME)
    root.geometry("760x640")
    root.minsize(680, 520)

    icon = resource_root() / "youtube-downloader.ico"
    if icon.is_file():
        try:
            root.iconbitmap(icon)
        except Exception:
            pass

    main = ttk.Frame(root, padding=12)
    main.pack(fill="both", expand=True)
    main.columnconfigure(1, weight=1)
    main.rowconfigure(8, weight=1)

    url_var = tk.StringVar(value=defaults.url or "")
    output_var = tk.StringVar(value=defaults.output_dir)
    quality_var = tk.StringVar(value=defaults.quality)
    audio_var = tk.StringVar(value=defaults.audio_format)
    playlist_var = tk.BooleanVar(value=defaults.playlist)
    subtitles_var = tk.BooleanVar(value=defaults.subtitles)
    auto_subtitles_var = tk.BooleanVar(value=defaults.auto_subtitles)
    languages_var = tk.StringVar(value=defaults.subtitle_languages)
    browser_var = tk.StringVar(value=defaults.cookies_from_browser)
    status_var = tk.StringVar(value="就緒")
    event_queue: queue.Queue[tuple[str, object]] = queue.Queue()
    runner = DownloadProcess()
    updater = ToolUpdater(resource_root())
    update_running = False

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
    ttk.Combobox(
        options_frame,
        textvariable=quality_var,
        values=QUALITY_CHOICES,
        state="readonly",
        width=12,
    ).grid(row=1, column=0, sticky="ew", padx=(0, 6))

    ttk.Label(options_frame, text="音訊格式").grid(row=0, column=1, sticky="w")
    ttk.Combobox(
        options_frame,
        textvariable=audio_var,
        values=AUDIO_FORMATS,
        state="readonly",
        width=12,
    ).grid(row=1, column=1, sticky="ew", padx=6)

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
    log.grid(row=8, column=0, columnspan=3, sticky="nsew", pady=(4, 0))
    scrollbar = ttk.Scrollbar(main, orient="vertical", command=log.yview)
    scrollbar.grid(row=8, column=3, sticky="ns")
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
            subtitles=subtitles_var.get(),
            auto_subtitles=auto_subtitles_var.get(),
            subtitle_languages=languages_var.get(),
            browser_cookies=browser_var.get(),
            audio_format=audio_var.get(),
        )

    def download_worker(options: DownloadOptions) -> None:
        try:
            exit_code = runner.run(
                options,
                on_line=lambda line: event_queue.put(("line", line)),
                on_progress=lambda value: event_queue.put(("progress", value)),
            )
            event_queue.put(("done", exit_code))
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
        if update_running or runner.process is not None:
            return
        update_running = True
        status_var.set("正在檢查工具更新")
        start_button.configure(state="disabled")
        update_button.configure(state="disabled")
        threading.Thread(target=update_worker, args=(force,), daemon=True).start()

    def start_download() -> None:
        try:
            options = collect_options()
            validate_url(options.url)
            if not options.output_dir.strip():
                raise ValueError("請選擇輸出資料夾")
            if not tool_path("yt-dlp.exe").is_file():
                raise FileNotFoundError("缺少 exe/yt-dlp.exe")
            if not tool_path("ffmpeg.exe").is_file():
                raise FileNotFoundError("缺少 exe/ffmpeg.exe")
        except Exception as exc:
            messagebox.showerror(APP_NAME, str(exc))
            return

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
        nonlocal update_running
        try:
            while True:
                kind, value = event_queue.get_nowait()
                if kind == "line":
                    append_log(str(value))
                elif kind == "progress":
                    progress["value"] = float(value)
                    status_var.set(f"下載中 {float(value):.1f}%")
                elif kind == "done":
                    exit_code = int(value)
                    status_var.set("完成" if exit_code == 0 else f"失敗，代碼 {exit_code}")
                    start_button.configure(state="normal")
                    cancel_button.configure(state="disabled")
                    update_button.configure(state="normal")
                    if exit_code == 0:
                        progress["value"] = 100
                elif kind == "error":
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
                    if failures:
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


def main() -> int:
    args = parse_args()
    updater = ToolUpdater(resource_root())
    if args.update_tools:
        results = updater.update_all(force=True)
        return 1 if any(result.status == "failed" for result in results) else 0
    if not args.no_ui and not args.url:
        return run_gui(args)

    try:
        if not args.no_auto_update:
            updater.update_all(force=False)
        options = options_from_args(args)
        runner = DownloadProcess()
        return runner.run(options)
    except (ValueError, FileNotFoundError) as exc:
        print(f"錯誤: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("已取消", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
