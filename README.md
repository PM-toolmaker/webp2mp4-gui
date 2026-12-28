# WebP2MP4

[English](#english) | [正體中文](#正體中文)
![WebP2MP4 Preview](assets/preview-main.png)
---

## English

A desktop batch converter for converting animated images and videos into H.265 (HEVC) MP4 videos.

### Download

For most users, pre-built executables are available on the **[Releases](../../releases/latest)** page—no Python or FFmpeg installation required.

1. Go to the **[Latest Release](../../releases/latest)** page.
2. Download the archive from the **Assets** section.
3. Extract and run `WebP2MP4.exe`.

### Key Features

- **Multi-Format Conversion**: Batch convert `.webp`, `.gif`, `.apng`, `.png`, `.mp4`, and `.webm` files into H.265 (HEVC) MP4 videos.
- **Hardware Acceleration & Parallel Processing**: Supports CPU encoding and automatic detection of available hardware encoders (NVIDIA NVENC, Intel QSV, AMD AMF, Apple VideoToolbox), with 1–4 concurrent conversion jobs.
- **Output Sizing & Auto-Cropping**: Scale by percentage (10%–200%) or target resolution (4K / 2K / 1080P / 720P / 480P, with optional aspect-ratio preservation), plus automatic black-border cropping for videos.
- **Frame Rate, Bitrate & Audio Control**: Preserve source frame rate or set a custom output FPS, specify a target average bitrate, and pass custom FFmpeg arguments. Audio modes include stream copy, AAC re-encoding (with configurable bitrate), or mute.
- **Multi-File Merging**: Merge multiple files sharing the same output resolution into a single MP4 video, with an option to automatically remove intermediate part files upon completion.
- **Flexible Stop Control**: Choose between stopping immediately or stopping after active jobs finish, with a draggable `Stop` divider in the queue that automatically skips over merge groups.
- **File Handling Policies**: Configurable output naming conflict handling (overwrite, auto-increment suffix, or skip) and optional source file deletion after conversion (Move to Recycle Bin or permanent delete).
- **Multi-Language Support**: Traditional Chinese, Simplified Chinese, English, and Japanese.

### Project Structure

- `webp2mp4_gui.py`: Main desktop application (PySide6)
- `webp2mp4_core.py`: Core conversion, merging, and media processing module
- `webp2mp4.ico`: Application icon
- `WebP2MP4.spec`: PyInstaller build specification

### Requirements & Usage

Requires Python 3.10 or higher.

```bash
pip install PySide6 av
```

Run directly:

```bash
python webp2mp4_gui.py
```

### Building with PyInstaller

```bash
pip install pyinstaller
pyinstaller --noconfirm --clean WebP2MP4.spec
```

The built executable will be located at `dist/WebP2MP4/WebP2MP4.exe`.

### Development Note

This project was developed, refactored, and debugged with AI assistance.

### License

This project is licensed under the **GNU General Public License v3.0 (GPL-3.0)**. See the `LICENSE` file for details.

**Third-Party Licenses**

- **PySide6 / Qt for Python**: LGPLv3 / GPLv3
- **PyAV**: BSD-3-Clause
- **FFmpeg / x265**: GPLv2+ / GPLv3

---

## 正體中文

批次將動態圖片與影片轉換為 H.265 (HEVC) MP4 影片的桌面轉檔工具。

### 下載

一般使用者可直接前往 **[Releases](../../releases/latest)** 頁面下載已打包好的執行檔，無需額外安裝 Python 或 FFmpeg。

1. 前往 **[最新版本 (Latest Release)](../../releases/latest)** 頁面。
2. 於 **Assets** 區塊下載壓縮檔。
3. 解壓縮後直接執行 `WebP2MP4.exe` 即可使用。

### 主要功能

- **多格式轉檔**：支援將 `.webp`、`.gif`、`.apng`、`.png`、`.mp4`、`.webm` 批次轉換為 H.265 (HEVC) MP4 影片。
- **硬體加速與並行轉檔**：支援 CPU 編碼與自動偵測可用硬體編碼器（NVIDIA NVENC、Intel QSV、AMD AMF、Apple VideoToolbox），並支援 1～4 檔同時轉檔。
- **輸出尺寸與自動裁剪**：支援依比例縮放（10%～200%）或指定目標解析度（4K / 2K / 1080P / 720P / 480P，可選維持原檔比例），並支援影片黑邊自動裁剪。
- **影格率、位元率與音訊控制**：支援沿用來源影格率或自訂輸出 FPS、指定目標平均位元率與自訂 FFmpeg 參數；音訊支援保留原音訊、轉碼 AAC（可調位元率）或移除音訊。
- **多檔合併輸出**：支援將相同輸出解析度的多個檔案合併為單一 MP4 影片，並可選擇合併完成後自動清除分段檔。
- **彈性中斷控制**：支援選擇「立即中斷」或「目前轉檔後中斷」，並於清單中提供可上下拖拉的「中斷 (Stop)」分隔線（自動越過合併群組）。
- **檔案處理策略**：支援同名輸出檔處理（覆蓋、自動編號、略過），以及轉檔完成後刪除原檔（移至資源回收筒或直接刪除）。
- **多語系**：支援正體中文、简体中文、English、日本語。

### 專案結構

- `webp2mp4_gui.py`：桌面應用程式主程式（PySide6）
- `webp2mp4_core.py`：轉檔、合併與媒體處理核心模組
- `webp2mp4.ico`：應用程式圖示
- `WebP2MP4.spec`：PyInstaller 打包設定檔

### 執行環境與安裝

需求：Python 3.10 以上

```bash
pip install PySide6 av
```

直接執行：

```bash
python webp2mp4_gui.py
```

### 自行打包（PyInstaller）

```bash
pip install pyinstaller
pyinstaller --noconfirm --clean WebP2MP4.spec
```

打包完成後的執行檔位於 `dist/WebP2MP4/WebP2MP4.exe`。

### 開發說明

本專案於開發、重構與除錯過程中採用 AI 工具輔助完成。

### 授權條款

本專案採用 **GNU General Public License v3.0 (GPL-3.0)** 授權條款，詳情請參閱 `LICENSE` 檔案。

**第三方元件授權**

- **PySide6 / Qt for Python**：LGPLv3 / GPLv3
- **PyAV**：BSD-3-Clause
- **FFmpeg / x265**：GPLv2+ / GPLv3