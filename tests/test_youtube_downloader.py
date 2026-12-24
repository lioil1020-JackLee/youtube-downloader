import tempfile
import json
import hashlib
import io
import zipfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from youtube_downloader import (
    DownloadOptions,
    DownloadProcess,
    build_command,
    build_playlist_probe,
    download_target,
    download_paths,
    download_profile,
    system_temp_root,
    selected_format,
    playlist_snapshot,
    parse_args,
    parse_progress,
    quality_selector,
    validate_url,
)
from tool_updater import (
    is_onefile_runtime,
    latest_deno,
    ToolRelease,
    _install_release,
    parse_checksum,
    resolve_tool_path,
    versions_match,
)


class UrlTests(unittest.TestCase):
    def test_accepts_https_url(self):
        self.assertEqual(
            validate_url(" https://www.youtube.com/watch?v=abc "),
            "https://www.youtube.com/watch?v=abc",
        )

    def test_rejects_non_http_url(self):
        with self.assertRaises(ValueError):
            validate_url("not-a-url")

    def test_default_output_and_browser(self):
        with patch("youtube_downloader.sys.argv", ["youtube_downloader.py"]):
            args = parse_args()
        self.assertEqual(args.output_dir, r"F:\tmp")
        self.assertEqual(args.cookies_from_browser, "brave")


class FormatTests(unittest.TestCase):
    def test_quality_selector_limits_height(self):
        self.assertIn("height<=1080", quality_selector("1080"))

    def test_audio_selector(self):
        self.assertEqual(quality_selector("audio"), "ba/b")


class CommandTests(unittest.TestCase):
    def test_video_command_supports_playlist_and_subtitles(self):
        with tempfile.TemporaryDirectory() as directory:
            options = DownloadOptions(
                url="https://www.youtube.com/playlist?list=test",
                output_dir=directory,
                quality="1080",
                playlist=True,
                subtitles=True,
                auto_subtitles=True,
                subtitle_languages="zh-TW,en",
                browser_cookies="edge",
            )
            urls = ["https://www.youtube.com/watch?v=abcdefghijk"]
            command = build_command(options, Path("yt-dlp.exe"), snapshot=(urls, "清單"))
            self.assertIn("--no-playlist", command)
            self.assertNotIn("--yes-playlist", command)
            self.assertEqual(command[command.index("--") + 1:], urls)
            self.assertIn("--ignore-config", command)
            self.assertIn("--write-subs", command)
            self.assertIn("--write-auto-subs", command)
            self.assertIn("--cookies-from-browser", command)
            self.assertIn("--merge-output-format", command)

    def test_audio_command_extracts_mp3(self):
        with tempfile.TemporaryDirectory() as directory:
            options = DownloadOptions(
                url="https://youtu.be/abcdefghijk",
                output_dir=directory,
                quality="audio",
                playlist=False,
                audio_format="mp3",
            )
            command = build_command(options, Path("yt-dlp.exe"))
            self.assertIn("--extract-audio", command)
            self.assertIn("mp3", command)
            self.assertIn("--no-playlist", command)

    def test_video_formats_and_remux(self):
        for fmt in ("mp4", "mkv", "webm"):
            opts = DownloadOptions("https://youtu.be/abcdefghijk", ".", quality="1080", output_format=fmt)
            cmd = build_command(opts, Path("yt-dlp.exe"))
            self.assertEqual(cmd[cmd.index("--merge-output-format")+1], fmt)
            self.assertEqual(cmd[cmd.index("--remux-video")+1], fmt)
            self.assertIn("height<=1080", cmd[cmd.index("--format")+1])
            self.assertNotIn("--extract-audio", cmd)

    def test_explicit_audio_ignores_video_quality(self):
        for fmt in ("mp3","m4a","opus","wav","flac"):
            opts = DownloadOptions("https://youtu.be/abcdefghijk", ".", quality="2160", output_format=fmt)
            cmd = build_command(opts, Path("yt-dlp.exe"))
            self.assertEqual(cmd[cmd.index("--audio-format")+1], fmt)
            self.assertEqual(cmd[cmd.index("--format")+1], "ba/b")
            self.assertNotIn("--merge-output-format", cmd)

    def test_temp_and_final_paths_separate_and_stable(self):
        with tempfile.TemporaryDirectory() as root:
            opts = DownloadOptions("https://youtu.be/abcdefghijk", str(Path(root)/"final"), output_format="mp4")
            cache = Path(root) / "nested" / ".." / "cache"
            home,temp = download_paths(opts, cache)
            cmd = build_command(opts, Path("yt-dlp.exe"), temp_root=cache)
            self.assertEqual(temp.parent, Path(root).resolve()/"cache")
            self.assertEqual(download_paths(opts, cache), (home,temp))
            self.assertIn(f"home:{home}", cmd)
            self.assertIn(f"temp:{temp}", cmd)
            self.assertIn("--no-keep-video", cmd)
            self.assertIn("--continue", cmd)

    def test_default_temp_root_is_system_temp(self):
        self.assertEqual(
            system_temp_root(),
            Path(tempfile.gettempdir()).resolve() / "youtube-downloader",
        )

    def test_archive_does_not_block_different_output_formats(self):
        video = build_command(DownloadOptions("https://youtu.be/abcdefghijk", ".", output_format="mp4"), Path("yt-dlp.exe"))
        audio = build_command(DownloadOptions("https://youtu.be/abcdefghijk", ".", output_format="mp3"), Path("yt-dlp.exe"))
        self.assertNotEqual(video[video.index("--download-archive")+1], audio[audio.index("--download-archive")+1])
        self.assertIn("[MP4-BEST]", video[video.index("--output")+1])
        self.assertIn("[MP3]", audio[audio.index("--output")+1])
        self.assertEqual(selected_format(DownloadOptions("https://youtu.be/abcdefghijk", ".")), "mp4")

    def test_archive_and_filename_do_not_block_quality_upgrade(self):
        best_options = DownloadOptions("https://youtu.be/abcdefghijk", ".", quality="best", output_format="mp4")
        hd_options = DownloadOptions("https://youtu.be/abcdefghijk", ".", quality="1080", output_format="mp4")
        best = build_command(best_options, Path("yt-dlp.exe"))
        hd = build_command(hd_options, Path("yt-dlp.exe"))
        self.assertEqual(download_profile(best_options), "mp4-best")
        self.assertEqual(download_profile(hd_options), "mp4-1080")
        self.assertNotEqual(best[best.index("--download-archive")+1], hd[hd.index("--download-archive")+1])
        self.assertIn("[MP4-BEST]", best[best.index("--output")+1])
        self.assertIn("[MP4-1080]", hd[hd.index("--output")+1])

    def test_list_formats_skips_download_format(self):
        with tempfile.TemporaryDirectory() as directory:
            options = DownloadOptions(
                url="https://youtu.be/abcdefghijk",
                output_dir=directory,
                list_formats=True,
            )
            command = build_command(options, Path("yt-dlp.exe"))
            self.assertIn("--list-formats", command)
            self.assertNotIn("--format", command)


class PlaylistSafetyTests(unittest.TestCase):
    def test_default_is_single_and_strips_mix(self):
        options = DownloadOptions("https://www.youtube.com/watch?v=abcdefghijk&list=RDabcdefghijk&index=2", ".")
        self.assertEqual(download_target(options), ("https://www.youtube.com/watch?v=abcdefghijk", False))
        with patch("youtube_downloader.sys.argv", ["youtube_downloader.py"]):
            self.assertFalse(parse_args().playlist)

    def test_explicit_mix_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Mix"):
            download_target(DownloadOptions("https://www.youtube.com/watch?v=abcdefghijk&list=RDabcdefghijk", ".", playlist=True))

    def test_channel_and_unselected_playlist_are_rejected(self):
        for url in ("https://www.youtube.com/@example/videos", "https://www.youtube.com/playlist?list=PLexample"):
            with self.assertRaises(ValueError):
                download_target(DownloadOptions(url, "."))

    def test_probe_is_bounded(self):
        opt = DownloadOptions("https://www.youtube.com/watch?v=abcdefghijk&list=PLexample", ".", playlist=True, playlist_limit=5)
        cmd = build_playlist_probe(opt, Path("yt-dlp.exe"))
        self.assertIn("1:6", cmd)
        self.assertIn("--flat-playlist", cmd)
        self.assertIn("--skip-download", cmd)
        self.assertEqual(cmd[-1], "https://www.youtube.com/playlist?list=PLexample")

    def test_snapshot_deduplicates_and_preserves_order(self):
        result, _ = playlist_snapshot({"entries":[{"id":"abcdefghijk"},{"id":"01234567890"},{"id":"abcdefghijk"}]}, 5)
        self.assertEqual(result, ["https://www.youtube.com/watch?v=abcdefghijk","https://www.youtube.com/watch?v=01234567890"])

    def test_snapshot_rejects_over_limit_and_nested_playlist(self):
        for data in ({"entries":[{"id":"abcdefghijk"}], "playlist_count": 101}, {"entries":[{"id":"abcdefghijk","_type":"playlist"}]}):
            with self.assertRaises(ValueError):
                playlist_snapshot(data, 100)

    def test_requires_snapshot_before_download(self):
        opt = DownloadOptions("https://www.youtube.com/playlist?list=PLexample", ".", playlist=True)
        with self.assertRaises(ValueError):
            build_command(opt, Path("yt-dlp.exe"))


class DownloadFlowTests(unittest.TestCase):
    def test_download_session_is_removed_after_completion(self):
        with tempfile.TemporaryDirectory() as directory:
            temp_base = Path(directory) / "temp"
            opts = DownloadOptions("https://youtu.be/abcdefghijk", directory)
            download = Mock()
            download.stdout = iter(["[download] 100% of 1MiB\n"])
            download.wait.return_value = 0
            with (
                patch("youtube_downloader.system_temp_root", return_value=temp_base),
                patch("youtube_downloader.tool_path", return_value=Path(__file__)),
                patch("youtube_downloader.subprocess.Popen", return_value=download),
            ):
                self.assertEqual(DownloadProcess().run(opts, on_line=lambda _: None), 0)
            self.assertFalse(temp_base.exists())

    def test_playlist_download_only_uses_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            opts = DownloadOptions("https://www.youtube.com/playlist?list=PLexample", directory, playlist=True)
            probe = Mock()
            probe.communicate.return_value = (json.dumps({"entries":[{"id":"abcdefghijk"},{"id":"01234567890"},{"id":"abcdefghijk"}]}), "")
            probe.returncode = 0
            download = Mock()
            download.stdout = iter(["[download] 100% of 1MiB\n"])
            download.wait.return_value = 0
            with patch("youtube_downloader.tool_path", return_value=Path(__file__)), patch("youtube_downloader.subprocess.Popen", side_effect=[probe, download]) as popen:
                self.assertEqual(DownloadProcess().run(opts, on_line=lambda _: None, confirm_playlist=lambda title, count: count == 2), 0)
            self.assertEqual(popen.call_count, 2)
            import os, subprocess
            if os.name == "nt":
                self.assertTrue(all(c.kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW for c in popen.call_args_list))
            cmd = popen.call_args_list[1].args[0]
            self.assertEqual(cmd[cmd.index("--") + 1:], ["https://www.youtube.com/watch?v=abcdefghijk", "https://www.youtube.com/watch?v=01234567890"])

    def test_cancelled_confirmation_does_not_download(self):
        with tempfile.TemporaryDirectory() as directory:
            opts = DownloadOptions("https://www.youtube.com/playlist?list=PLexample", directory, playlist=True)
            probe = Mock()
            probe.communicate.return_value = (json.dumps({"entries":[{"id":"abcdefghijk"}]}), "")
            probe.returncode = 0
            with patch("youtube_downloader.tool_path", return_value=Path(__file__)), patch("youtube_downloader.subprocess.Popen", return_value=probe) as popen:
                self.assertEqual(DownloadProcess().run(opts, on_line=lambda _: None, confirm_playlist=lambda *_: False), 130)
            self.assertEqual(popen.call_count, 1)


class ProgressTests(unittest.TestCase):
    def test_parses_download_progress(self):
        self.assertEqual(parse_progress("[download]  42.5% of 10MiB"), 42.5)

    def test_ignores_non_progress_line(self):
        self.assertIsNone(parse_progress("[Merger] Merging formats"))


class ToolUpdaterTests(unittest.TestCase):
    def test_parses_named_checksum(self):
        checksum = "a" * 64
        text = f"{'b' * 64}  other.exe\n{checksum} *yt-dlp.exe\n"
        self.assertEqual(parse_checksum(text, "yt-dlp.exe"), checksum)

    def test_deno_official_release_digest(self):
        name = "deno-x86_64-pc-windows-msvc.zip"
        with patch("tool_updater._github_release", return_value={"tag_name":"v2.9.10","assets":[{"name":name,"browser_download_url":"https://example.invalid/deno.zip","digest":"sha256:"+"a"*64}]}):
            release = latest_deno()
        self.assertEqual(release.asset_digest, "a"*64)

    def test_checksum_bsd_and_blank_lines(self):
        digest = "a"*64
        self.assertEqual(parse_checksum(f"\nSHA256 (deno.zip) = {digest}\n", "deno.zip"), digest)
        self.assertEqual(parse_checksum(f"\n{digest}\n\n", "deno.zip"), digest)
        with self.assertRaises(RuntimeError):
            parse_checksum(f"{digest}  other.zip", "deno.zip")

    def test_deno_install_validates_official_digest_and_replaces(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("deno.exe", b"new-deno")
        payload = buffer.getvalue()
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "deno.exe"
            target.write_bytes(b"old-deno")
            release = ToolRelease("Deno","2.9.10","https://example.invalid/deno.zip","","deno.zip","deno.exe",hashlib.sha256(payload).hexdigest())
            with patch("tool_updater._request_bytes", return_value=payload), patch("tool_updater.executable_version", return_value="2.9.10"):
                self.assertEqual(_install_release(release, target, lambda _: None), "2.9.10")
            self.assertEqual(target.read_bytes(), b"new-deno")

    def test_bad_digest_leaves_old_tool(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "deno.exe"
            target.write_bytes(b"old-deno")
            release = ToolRelease("Deno","2.9.10","https://example.invalid/deno.zip","","deno.zip","deno.exe","a"*64)
            with patch("tool_updater._request_bytes", return_value=b"corrupt"):
                with self.assertRaises(RuntimeError):
                    _install_release(release, target, lambda _: None)
            self.assertEqual(target.read_bytes(), b"old-deno")

    def test_versions_match_release_suffix(self):
        self.assertTrue(versions_match("8.0.1-essentials_build", "8.0.1"))
        self.assertTrue(versions_match("v2.9.9", "2.9.9"))
        self.assertFalse(versions_match("2.9.8", "2.9.9"))

    def test_resolve_tool_prefers_persistent_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bundled = root / "exe" / "yt-dlp.exe"
            bundled.parent.mkdir()
            bundled.touch()
            self.assertEqual(resolve_tool_path(root, "yt-dlp.exe"), bundled)

    def test_normal_runtime_is_not_onefile(self):
        self.assertFalse(is_onefile_runtime(Path(__file__).parent))

    def test_mei_runtime_is_onefile(self):
        resource_dir = Path(tempfile.gettempdir()) / "_MEI12345"
        with (
            patch("tool_updater.sys.frozen", True, create=True),
            patch("tool_updater.sys._MEIPASS", str(resource_dir), create=True),
        ):
            self.assertTrue(is_onefile_runtime(resource_dir))


if __name__ == "__main__":
    unittest.main()
