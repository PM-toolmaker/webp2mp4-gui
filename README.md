![WebP to MP4 程式預覽介面](assets/preview-main.png)

# WebP to MP4 Batch Converter (H.265 / CPU)

[繁體中文](#繁體中文) | [English](#english)

---

## 繁體中文

一套專為 Windows 設計的離線動態 WebP 批次轉 MP4（H.265 / `libx265` 純 CPU 預設畫質）桌面工具，採用 Python Tkinter 打造，內建原生 VFR 影格延遲保留、多檔並行轉檔、即時單幀預覽與四語介面。

### 下載與使用（Windows 執行檔，免安裝 Python）

1. 前往 **[Releases 最新版本頁面](https://github.com/PM-toolmaker/webp2mp4-gui/releases/latest)** 下載最新壓縮檔（或執行檔）。
2. 解壓縮至任意資料夾後，直接雙擊 `WebP2MP4.exe` 即可啟動。

> **注意事項**
> * 首次執行時若 Windows Defender SmartScreen 跳出「Windows 已保護您的電腦」提示（因個人開源專案未購買商業數位簽章），點擊「**其他資訊**」→「**仍要執行**」即可；若對執行檔有疑慮，建議直接由下方原始碼執行。
> * 啟用「**完成後刪除原檔**」或目標衝突模式設為「**覆蓋**」前，請先備份重要檔案。

### 從原始碼執行（開發者）

```bash
git clone [https://github.com/PM-toolmaker/webp2mp4-gui.git](https://github.com/PM-toolmaker/webp2mp4-gui.git)
cd webp2mp4-gui
pip install -r requirements.txt
python webp2mp4_gui.py
```
### 打包為 Windows 執行檔（選用）

```powershell
pip install pyinstaller
pyinstaller --noconfirm --onedir --windowed --name WebP2MP4 webp2mp4_gui.py
```

打包產物會輸出至 `dist/WebP2MP4/` 資料夾。

### 主要功能

* **原生 VFR 與 CFR 輸出**
  * 預設啟用「和來源一樣」，自動免解碼解析 WebP RIFF 標頭取得每幀毫秒延遲，以毫秒級時間基準封裝原生 VFR MP4，完整保留原始動畫節奏。
  * 內建 `0ms` 異常影格保護：少量 `0ms` 影格會以有效幀平均延遲自動補幀；若 `0ms` 影格超過一半或為靜態圖，自動回退至手動指定的 FPS（CFR）。
* **高效率純 CPU 編解碼架構**
  * 採用 `libx265`（`yuv420p`）純 CPU 軟體編碼與預設畫質，支援 `ultrafast` / `veryfast` / `fast` / `medium` / `slow` 五種速度設定，兼顧相容性與畫質。
  * 單檔採用「解碼生產者 + 編碼消費者」雙執行緒管線，搭配 `libswscale` 一次完成縮放（10%～200%，每 10% 分段）與 `yuv420p` 色彩轉換；100% 奇數尺寸僅裁切 1px 避免不必要重採樣。
  * 支援 **1～4 檔同時並行轉檔**，待轉檔清單內各處理中項目會同步顯示獨立的進度條與即時處理速度（FPS）。
* **完整的拖放與清單管理**
  * 支援從檔案總管直接拖放 `.webp` 檔案或資料夾（含遞迴子資料夾），轉檔進行中亦可隨時拖放追加新任務。
  * 掃描時自動於背景多執行緒預讀解析度、檔案大小、估算片長（秒）與 FPS／VFR 資訊。
  * 待機時支援單選／多選動畫預覽、拖拉重新排序（自動鎖定進行中與已完成項目）、右鍵選單、清除已完成項目，以及手動儲存／讀取 JSON 清單與關閉程式時自動保存未完成清單。
* **安全寫入與檔案衝突處理**
  * 先輸出至 `.mp4.tmp` 暫存檔，待編碼與封裝完全成功後再原子取代目標檔案，避免中途取消或異常時破壞既有影片。
  * 目標檔已存在時提供三種策略：**覆蓋**、**檔名後綴(數字)遞增**（如 `name(1).mp4`）、**略過不轉檔**（於清單標示 `[已略過]` 且絕不誤刪來源原檔）。
  * 可選「完成後刪除原檔」。
  * **使用刪除原檔或覆蓋模式前請先備份重要檔案。**
* **即時預覽與四語介面**
  * 單檔轉檔時提供低負擔背景縮放的即時影格預覽，並可選「預覽固定為輸出解析度（自動調整視窗大小）」；多檔並行轉檔時自動停用預覽以釋放效能。
  * 內建 **正體中文**、**简体中文**、**English**、**日本語** 四種介面語言，首次啟動自動偵測系統語系，並可於介面即時切換免重開。

### 環境需求

* **作業系統**：Windows 10 / 11（亦可在 macOS / Linux 執行，原生拖放功能為 Windows 專屬）
* **Python**：3.10 或以上版本（需包含內建 `tkinter`）

### 產生之本機設定檔

程式執行期間會於同目錄下自動讀寫以下兩個本機檔案（已列入 `.gitignore`）：
* `webp2mp4_config.json`：記憶介面語言、視窗大小位置與各項轉檔設定。
* `webp2mp4_autosave_queue.json`：程式關閉時自動保存尚未轉檔完成的清單，下次開啟自動還原。

### 其它事項
本工具由作者主導功能規劃、實測與迭代調整，並搭配 AI 協助撰寫程式碼。
---

## English

An offline desktop GUI tool for batch-converting animated WebP files into H.265 MP4 videos (`libx265` CPU encoding with default quality), built with Python and Tkinter. Features native VFR timing preservation, multi-file parallel conversion, live frame preview, and a 4-language UI.

### Download & Usage (Windows Standalone — No Python Required)

1. Go to the **[Latest Release](https://github.com/PM-toolmaker/webp2mp4-gui/releases/latest)** page and download the latest Windows package.
2. Extract the archive and run `WebP2MP4.exe`.

> **Notes**
> * On first launch, Windows Defender SmartScreen may display a warning because this open-source build is not commercially code-signed. Click **More info** → **Run anyway**, or run directly from source below.
> * Please back up important files before enabling **Delete source after conversion** or **Overwrite** mode.

### Run from Source

```bash
git clone [https://github.com/PM-toolmaker/webp2mp4-gui.git](https://github.com/PM-toolmaker/webp2mp4-gui.git)
cd webp2mp4-gui
pip install -r requirements.txt
python webp2mp4_gui.py
```

### Key Features

* **Native VFR & CFR Timing**
  * "Same as source" mode is enabled by default: reads frame delays directly from WebP RIFF headers without decoding pixels and muxes millisecond-precision VFR MP4s.
  * Built-in `0ms` frame protection: isolated `0ms` frames are replaced with the average valid delay; if more than half of the frames are `0ms` or the image is static, it automatically falls back to the specified CFR FPS.
* **High-Efficiency Pure CPU Pipeline**
  * Uses `libx265` (`yuv420p`) with default quality and selectable presets (`ultrafast`, `veryfast`, `fast`, `medium`, `slow`) for maximum playback compatibility.
  * Producer–consumer dual-thread decode/encode pipeline with `libswscale` handling both scaling (10%–200% in 10% steps) and `yuv420p` conversion in one step. At 100% scale, odd dimensions are cropped by 1px instead of resampled.
  * Supports **1–4 parallel conversions** with per-file inline progress bars and real-time processing FPS directly inside the file queue.
* **Drag-and-Drop & Queue Management**
  * Drag and drop `.webp` files or folders (recursive) directly onto the window—even while conversion is in progress to append tasks on the fly.
  * Multi-threaded metadata pre-reading displays resolution, file size, estimated duration, and FPS/VFR info without decoding pixels.
  * Supports idle animation preview on selection, drag-to-reorder pending items, context menu actions, save/load queue JSON, and automatic restore of unfinished items on next launch.
* **Safe Output & Conflict Handling**
  * Writes to a `.mp4.tmp` file first and atomically replaces the target on completion, preventing partial files or accidental loss of existing MP4s on abort/error.
  * Configurable conflict policy when the target MP4 already exists: **Overwrite**, **Append (number)** (`name(1).mp4`, `name(2).mp4`, ...), or **Skip** (marked as `[Skipped]` in the queue and never deletes the source file).
  * Optional "Delete source after conversion".
  * Please back up important files before using the "**Delete source after conversion**" or "**Overwrite**" mode.
* **Live Preview & Multilingual UI**
  * Asynchronous background-scaled preview during single-file conversion with an optional exact-resolution auto-resize mode (automatically disabled during parallel conversion).
  * Embedded UI translations for **Traditional Chinese**, **Simplified Chinese**, **English**, and **Japanese** with live switching and OS locale auto-detection.

### Requirements

* **OS**: Windows 10 / 11 (native drag-and-drop uses Win32 APIs; core UI also runs on macOS / Linux)
* **Python**: 3.10+ (with `tkinter`)

### Building a Windows Executable (Optional)

```powershell
pip install pyinstaller
pyinstaller --noconfirm --onedir --windowed --name WebP2MP4 webp2mp4_gui.py
```

The standalone bundle will be generated in `dist/WebP2MP4/`.

### License

If you distribute binary builds bundled with `PyAV` / `libx265`, please ensure compliance with the **GPL-3.0** license terms of `x265`.

**Note**: This project was designed, tested, and iteratively refined by the author with AI-assisted coding.
