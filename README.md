# WebP2MP4

[正體中文](#正體中文) | [English](#english)

---

## 正體中文

輕量級、免外部 `ffmpeg.exe` 依賴的 **動圖 / 影片批次轉 H.265 MP4** 桌面工具（Python + Tkinter + PyAV + Pillow）。  
專為高效率批次轉檔設計，支援硬體加速編碼、多檔真並行處理、批次合併 MP4 與 Windows 原生 Direct2D / GDI 即時動畫預覽。

### 主要功能

- **多格式輸入，統一輸出 H.265 (HEVC) MP4**
  - 支援 **WebP**、**GIF**、**APNG**（含動態 PNG 自動辨識）、**MP4**、**WebM**。
  - 原生支援可變幀率 **VFR**（沿用來源影格延遲，並自動偵測／修補異常 `0ms` 影格）與固定幀率 **CFR**。
  - **原檔保護機制**：MP4 重編預設附加 `_h265`，僅在同時勾選「完成後刪除原檔」與「覆蓋」時才安全替換回原檔名。

- **硬體加速與多檔真並行**
  - 啟動後自動背景偵測系統實際可用之硬體編碼器：**NVIDIA NVENC**、**Intel QSV**、**AMD AMF**、**Apple VideoToolbox**，與軟體 **CPU (`libx265`)** 自由切換；單檔硬體編碼失敗時自動無縫回退 CPU 重試。
  - 支援 **1 ~ 4 檔同時轉檔**，依 CPU 核心數自動切分執行緒池。
  - 轉檔期間自動調降 Windows 背景行程優先權，維持系統與前景視窗操作流暢。

- **批次合併 MP4**
  - 多選「實際目標輸出解析度」一致的檔案即可建立合併群組，並支援直接拖拉檔案加入／移出群組。
  - 優先採用**無損高速串流拷貝**合併；混搭無聲動圖與有聲影片時保留無損視訊並自動補齊靜音 AAC 音軌；編碼規格不同時自動回退重編合併。

- **即時動畫預覽與高效清單操作**
  - Windows 下待機選取檔案最高 60 FPS 即時預覽，調整輸出 FPS、比例或目標解析度時不中斷預覽並可即時對應固定輸出尺寸。
  - 支援 Windows 原生拖放檔案／資料夾（**轉檔中亦可隨時拖放追加**）、拖拉重新排序、滑鼠懸停顯示完整路徑、儲存／讀取清單，關閉時自動保存未完成清單。
  - 內建 4 種介面語系即時切換：**正體中文 / 简体中文 / English / 日本語**。

### 快速開始

#### 直接執行（Windows Release）
前往 [Releases](https://github.com/PM-toolmaker/webp2mp4-gui/releases) 下載最新版本壓縮檔，解壓後直接執行 `webp2mp4-gui.exe`（無需另外安裝 Python 或 FFmpeg）。

#### 從原始碼執行
需要 Python 3.10+（建議 Python 3.13）：

```bash
pip install av pillow
python webp2mp4_gui.py
```

### 設定與存檔檔案
程式會在執行檔（或腳本）同目錄下自動讀寫以下檔案：

- `webp2mp4_config.json`：記憶視窗位置與大小、介面語系、編碼器、解析度與各項轉檔偏好。
- `webp2mp4_autosave_queue.json`：關閉程式時自動保存未完成的待轉檔清單，下次啟動自動還原。

### 授權條款
本專案採用 [GNU General Public License v3.0 (GPL-3.0)](LICENSE) 授權釋出。

---

## English

A lightweight desktop tool for **batch converting animated images and videos to H.265 MP4** without requiring an external `ffmpeg.exe` (Python + Tkinter + PyAV + Pillow).  
Designed for high-efficiency batch workflows, featuring hardware-accelerated encoding, true multi-file parallelism, batch MP4 merging, and native Windows Direct2D / GDI live animation preview.

### Features

- **Multi-Format Input, Unified H.265 (HEVC) MP4 Output**
  - Supports **WebP**, **GIF**, **APNG** (with automatic animated PNG detection), **MP4**, and **WebM**.
  - Natively supports Variable Frame Rate (**VFR**, preserving source frame delays with automatic detection and repair of abnormal `0ms` frames) and Constant Frame Rate (**CFR**).
  - **Source File Protection**: Re-encoded MP4 files automatically receive a `_h265` suffix by default, and only safely replace the original filename when both "Delete source after conversion" and "Overwrite" are enabled.

- **Hardware Acceleration & True Multi-File Parallelism**
  - Automatically probes available hardware encoders in the background on startup: **NVIDIA NVENC**, **Intel QSV**, **AMD AMF**, and **Apple VideoToolbox**, alongside software **CPU (`libx265`)**; seamlessly falls back to CPU retry if hardware encoding fails on a specific file.
  - Supports **1 to 4 concurrent conversions**, automatically partitioning thread pools based on CPU core count.
  - Automatically lowers Windows background process priority during conversion to keep the system and foreground windows responsive.

- **Batch MP4 Merging**
  - Select multiple files with matching effective target output resolutions to create a merge group, with drag-and-drop support to add or remove files directly.
  - Prioritizes **lossless high-speed stream copy** merging; when mixing silent animations with videos containing audio, preserves lossless video and automatically pads silent AAC audio tracks; falls back to re-encode merging if codec parameters differ.

- **Live Animation Preview & Efficient Queue Management**
  - Live standby preview of selected files up to 60 FPS on Windows; adjusting output FPS, scale, or target resolution updates the fixed output preview size in real time without interrupting playback.
  - Supports native Windows drag-and-drop for files and folders (**including appending files during active conversion**), drag-to-reorder, full-path hover tooltips, saving/loading queues, and auto-saving unfinished queues on exit.
  - Instant switching among 4 built-in UI languages: **正體中文 / 简体中文 / English / 日本語**.

### Quick Start

#### Pre-built Binary (Windows Release)
Download the latest release archive from [Releases](https://github.com/PM-toolmaker/webp2mp4-gui/releases), extract it, and run `webp2mp4-gui.exe` directly (no Python or FFmpeg installation required).

#### Run from Source
Requires Python 3.10+ (Python 3.13 recommended):

```bash
pip install av pillow
python webp2mp4_gui.py
```

### Configuration & Saved Files
The application automatically reads and writes the following files in the same directory as the executable (or script):

- `webp2mp4_config.json`: Stores window size and position, UI language, encoder, resolution, and conversion preferences.
- `webp2mp4_autosave_queue.json`: Automatically saves unfinished queue items on exit and restores them on the next launch.

### License
This project is licensed under the [GNU General Public License v3.0 (GPL-3.0)](LICENSE).
