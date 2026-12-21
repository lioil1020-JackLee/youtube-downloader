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
- 啟動時每日自動檢查並更新 yt-dlp、FFmpeg 與 Deno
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
  --output-dir "F:\tmp" `
  --cookies-from-browser brave
```

程式預設輸出資料夾為 `F:\tmp`，Cookies 瀏覽器預設為 Brave；也可以在 GUI
直接修改這兩個欄位。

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

下載 MP4 影片：

```powershell
python youtube_downloader.py --no-ui `
  --url "URL" `
  --quality 1080 `
  --output-dir "F:\tmp" `
  --cookies-from-browser brave
```

選擇 `best`、`2160`、`1440`、`1080`、`720` 或 `480` 時，程式會下載影音並
使用 FFmpeg 合併成 MP4；只有選擇 `audio` 時才會轉成 MP3、M4A 或 Opus。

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

## 工具自動更新

GUI 啟動後會在背景檢查更新，也可以按「更新工具」立即更新。CLI 可強制更新：

```powershell
python youtube_downloader.py --update-tools
```

一般 CLI 下載也會每日檢查一次；需要略過時使用 `--no-auto-update`。

- yt-dlp：官方 GitHub Release `yt-dlp.exe`
- FFmpeg：Gyan release essentials Windows build
- Deno：官方 GitHub Release Windows x64 ZIP

更新器會先核對發行者提供的 SHA-256，再執行版本檢查及原子替換。原始碼與
`onedir` 更新各自的 `exe/`；`onefile` 因內嵌檔案位於暫存目錄，更新版會保存
在 `%LOCALAPPDATA%\youtube-downloader\tools`，執行時會優先使用該目錄。
