# Changelog

[English](#english) | [正體中文](#正體中文)

---

## English

### [v1.3.2] - 2026-12-30

#### Changed
- Replaced the stop mode dialog with an inline expandable Stop button for quicker switching between immediate stop and stopping after current jobs finish.
- Live preview pane now automatically collapses when preview is turned off or disabled during parallel conversion, and expands back within screen bounds when re-enabled.

#### Fixed
- Fixed an issue where Intel QSV could fail on certain files and fall back to CPU encoding.
- Fixed an issue where closing the app while maximized with the preview pane collapsed could restore an abnormal window width on next launch.

---

### [v1.3.1] - 2026-12-28

#### Added
- Stop mode dialog during conversion, allowing users to choose between stopping immediately or stopping after currently active jobs finish.
- Draggable `Stop` divider in the file queue that automatically skips over merge groups and updates scheduling and ETA in real time.

#### Changed
- Updated queue context menu, double-click actions, and multi-language labels for the `Stop` divider.

---

### [v1.3] - 2026-12-22

#### Added
- Application icon (`webp2mp4.ico`) for the executable and desktop window.
- Dedicated PyInstaller build configuration (`WebP2MP4.spec`).

#### Changed
- Migrated the desktop interface framework from Tkinter to PySide6.
- Separated the codebase into the GUI entry point (`webp2mp4_gui.py`) and core processing module (`webp2mp4_core.py`).
- Updated project license to GNU General Public License v3.0 (GPL-3.0).

#### Removed
- Dropped Tkinter and `tkinterdnd2` dependencies.

---

### [v1.2b]

#### Features
- Batch conversion of `.webp`, `.gif`, `.apng`, `.png`, `.mp4`, and `.webm` files to H.265 (HEVC) MP4.
- CPU encoding and automatic detection of hardware encoders (NVIDIA NVENC, Intel QSV, AMD AMF, Apple VideoToolbox), with 1–4 concurrent jobs.
- Output percentage scaling (10%–200%), target resolution presets (4K / 2K / 1080P / 720P / 480P), and automatic black-border cropping for videos.
- Source or custom FPS, target average bitrate, custom FFmpeg arguments, and audio modes (copy, AAC, mute).
- Multi-file merging into a single MP4 with optional cleanup of intermediate files.
- Naming conflict handling (overwrite, auto-increment, skip) and optional source file deletion after conversion.
- Batch remaining-time estimation and multi-language support (Traditional Chinese, Simplified Chinese, English, Japanese).

---

## 正體中文

### [v1.3.2] - 2026-12-30

#### 變更
- 將中斷選擇視窗改為原位展開式中斷按鈕，可更直覺地選擇「立即中斷」或「目前轉檔後中斷」。
- 關閉即時預覽或多檔並行轉檔時自動收合右側預覽區，重新開啟時自動展開並維持在螢幕可視範圍內。

#### 修正
- 修正 Intel QSV 編碼部分檔案時可能失敗並自動改用 CPU 編碼的問題。
- 修正視窗最大化且預覽區收合時關閉程式，下次開啟還原視窗寬度異常的問題。

---

### [v1.3.1] - 2026-12-28

#### 新增
- 轉檔中點擊中斷時提供選擇視窗，可選擇「立即中斷」或「目前轉檔後中斷」。
- 待轉檔清單新增可上下拖拉的「中斷 (Stop)」分隔線，拖拉遇到合併群組時自動整組越過，並即時連動排程與剩餘時間估算。

#### 變更
- 補齊中斷分隔線的右鍵選單、雙擊操作與四語系介面提示文字。

---

### [v1.3] - 2026-12-22

#### 新增
- 應用程式圖示（`webp2mp4.ico`），套用於執行檔與主視窗。
- 專用 PyInstaller 打包設定檔（`WebP2MP4.spec`）。

#### 變更
- 桌面介面框架由 Tkinter 遷移至 PySide6。
- 專案拆分為介面主程式（`webp2mp4_gui.py`）與核心處理模組（`webp2mp4_core.py`）。
- 專案授權條款更新為 GNU General Public License v3.0（GPL-3.0）。

#### 移除
- 移除 Tkinter 與 `tkinterdnd2` 依賴套件。

---

### [v1.2b]

#### 功能
- 支援將 `.webp`、`.gif`、`.apng`、`.png`、`.mp4`、`.webm` 批次轉換為 H.265 (HEVC) MP4 影片。
- 支援 CPU 編碼與自動偵測硬體編碼器（NVIDIA NVENC、Intel QSV、AMD AMF、Apple VideoToolbox），並支援 1～4 檔同時轉檔。
- 支援比例縮放（10%～200%）、目標解析度設定（4K / 2K / 1080P / 720P / 480P）與影片黑邊自動裁剪。
- 支援沿用或自訂 FPS、平均位元率、自訂 FFmpeg 參數與音訊模式（保留原音訊、轉碼 AAC、移除音訊）。
- 支援多檔合併為單一 MP4 影片，並可選合併後清除分段檔。
- 支援同名檔處理（覆蓋、自動編號、略過）與轉檔完成後刪除原檔。
- 支援剩餘時間預估與多語系介面（正體中文、简体中文、English、日本語）。