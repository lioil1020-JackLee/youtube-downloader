import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from youtube_downloader import (
    DownloadOptions,
    build_command,
    parse_args,
    parse_progress,
    quality_selector,
    validate_url,
)
from tool_updater import (
    is_onefile_runtime,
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
            command = build_command(options, Path("yt-dlp.exe"))
            self.assertIn("--yes-playlist", command)
            self.assertIn("--write-subs", command)
            self.assertIn("--write-auto-subs", command)
            self.assertIn("--cookies-from-browser", command)
            self.assertIn("--merge-output-format", command)

    def test_audio_command_extracts_mp3(self):
        with tempfile.TemporaryDirectory() as directory:
            options = DownloadOptions(
                url="https://youtu.be/example",
                output_dir=directory,
                quality="audio",
                playlist=False,
                audio_format="mp3",
            )
            command = build_command(options, Path("yt-dlp.exe"))
            self.assertIn("--extract-audio", command)
            self.assertIn("mp3", command)
            self.assertIn("--no-playlist", command)

    def test_list_formats_skips_download_format(self):
        with tempfile.TemporaryDirectory() as directory:
            options = DownloadOptions(
                url="https://youtu.be/example",
                output_dir=directory,
                list_formats=True,
            )
            command = build_command(options, Path("yt-dlp.exe"))
            self.assertIn("--list-formats", command)
            self.assertNotIn("--format", command)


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
