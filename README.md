# YouTube Downloader

Windows YouTube 影片下載器，使用官方 `yt-dlp.exe` 作為下載核心，並提供 GUI 與 CLI。

## 功能

- 單支影片與播放清單（預設單支，清單須明確勾選）
- 最佳畫質、2160p、1440p、1080p、720p、480p
- 輸出格式：MP4（預設）、MKV、WebM 影片，或 MP3／M4A／Opus／WAV／FLAC 純音訊
- 每次下載使用獨立的系統暫存工作目錄，完成、失敗或取消後自動清除
- GUI 版無黑色命令視窗；下載與更新訊息皆在圖形介面顯示
- 人工字幕與自動字幕，可指定語言
- Edge、Chrome、Firefox、Brave cookies
- 下載進度、取消與續傳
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

程式預設輸出資料夾為 `F:\tmp`，Cookies 瀏覽器預設為 `none`；也可以在 GUI
直接修改這兩個欄位。一般公開影片不需要瀏覽器 Cookies。只有年齡限制、會員限定、
私人影片或其他需要登入驗證的內容，才需要選擇已登入 YouTube 的瀏覽器。使用瀏覽器
Cookies 前請先完全關閉該瀏覽器，避免 Cookie 資料庫被鎖定而無法讀取。

播放清單與字幕：

程式先讀取清單、去除重複影片 ID，再逐一下載明確的單支影片網址。GUI 會顯示實際影片數及要求確認；預設上限 100 支，可調整至 500 支（CLI 使用 `--playlist-limit`）。超過上限時不會開始下載；YouTube Mix 自動推薦清單不支援整批下載。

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

在 GUI 選擇「輸出格式」即可切換影片與純音訊；選純音訊時畫質欄會停用。CLI 可使用 `--output-format mp4`（或 mkv、webm、mp3、m4a、opus、wav、flac）。舊版 `--quality audio --audio-format mp3` 仍相容。不同格式與影片畫質各有獨立檔名識別，避免轉成音訊時誤刪影片，也允許日後重新下載較高畫質。程式不建立 yt-dlp 下載紀錄檔，因此輸出資料夾不會產生 `.youtube-downloader-archive-*`。

程式會在作業系統暫存目錄的 `youtube-downloader` 下建立本次執行專用的 session。成功、失敗、取消或例外結束時都會自動刪除本次 session，不需要人工清理。yt-dlp 與 FFmpeg 需要可由不同程序共同存取的檔案路徑，因此這是自動管理的系統暫存，不宣稱為純記憶體暫存。

打包版為無主控台 GUI；從既有 Windows Terminal 或 PowerShell 啟動並帶入 CLI 參數時，程式會附著至該終端並切換 UTF-8 輸出。若需要可靠的管線重新導向，仍建議用 Python 執行原始碼。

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
- Deno：官方 GitHub Release Windows x64 ZIP，優先用該資產的 SHA-256 metadata，避免校驗檔格式差異

更新器會先核對發行者提供的 SHA-256，再執行版本檢查及原子替換。原始碼與
`onedir` 更新各自的 `exe/`；`onefile` 因內嵌檔案位於暫存目錄，更新版會保存
在 `%LOCALAPPDATA%\youtube-downloader\tools`，執行時會優先使用該目錄。
