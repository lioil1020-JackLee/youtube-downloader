# YouTube Downloader

Windows YouTube 影片下載器，使用官方 `yt-dlp.exe` 作為下載核心，並提供 GUI 與 CLI。

## 功能

- 單支影片與播放清單
- 最佳畫質、2160p、1440p、1080p、720p、480p
- MP4 合併或 MP3／M4A／Opus 純音訊
- 人工字幕與自動字幕，可指定語言
- Edge、Chrome、Firefox、Brave cookies
- 下載進度、取消、續傳與下載紀錄
- GUI 與 CLI
- onedir 與 onefile PyInstaller 發布設定

只應下載自行上傳、取得授權、公共領域或平台明確允許下載的內容。

## 必要工具

工具放在 `exe/`：

- `yt-dlp.exe`
- `ffmpeg.exe`
- `deno.exe`，供目前 YouTube JavaScript 挑戰解析使用

程式會把 `exe/` 加入 PATH，並明確傳入 FFmpeg 與 Deno 路徑。

## 執行

GUI：

```powershell
python youtube_downloader.py
```

CLI：

```powershell
python youtube_downloader.py --no-ui `
  --url "https://www.youtube.com/watch?v=..." `
  --quality 1080 `
  --output-dir "E:\Videos"
```

播放清單與字幕：

```powershell
python youtube_downloader.py --no-ui `
  --url "https://www.youtube.com/playlist?list=..." `
  --playlist `
  --subtitles `
  --auto-subtitles `
  --subtitle-languages "zh-TW,zh-Hant,zh,en"
```

只下載單一影片：

```powershell
python youtube_downloader.py --no-ui --url "URL" --no-playlist
```

純音訊：

```powershell
python youtube_downloader.py --no-ui --url "URL" --quality audio --audio-format mp3
```

查看可用格式：

```powershell
python youtube_downloader.py --no-ui --url "URL" --list-formats
```

## 測試

```powershell
python -m unittest discover -s tests -v
```

測試不會連線 YouTube，主要驗證 URL、命令參數、畫質、字幕、播放清單與進度解析。

## 打包

```powershell
pyinstaller --noconfirm --clean youtube-downloader-onedir.spec
pyinstaller --noconfirm --clean youtube-downloader-onefile.spec
```

## 更新 yt-dlp

可直接以官方最新版 `yt-dlp.exe` 取代 `exe/yt-dlp.exe`，不需要修改 Python 程式。
