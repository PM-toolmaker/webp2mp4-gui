# Changelog

[正體中文](#正體中文) | [English](#english)

---

## 正體中文

### [v1.1.1] - 2026-12-13

#### Added
- **影片自動裁剪黑框（Auto Crop）**
- **影片待機預覽時間軸**

#### Improved
- **Intel QSV 高畫質編碼預設參數**
- **平均碼率控制修正**
- **Lanczos 高品質縮放插值**
- **直式影片目標解析度適配**
- **NTSC 分數幀率精確顯示與精確時基**

#### Fixed
- **來源損壞封包容錯略過**
- **修正解碼錯誤誤報硬體編碼器失敗**

### [v1.1] - 2026-12-12

#### Added
- **擴充媒體格式支援**：新增 GIF、APNG（含動態 PNG 自動偵測）、MP4、WebM 批次轉檔為 H.265 MP4。
- **硬體加速編碼自動偵測**：支援 NVIDIA NVENC、Intel QSV、AMD AMF、Apple VideoToolbox，自動灰階鎖定不可用項目，並支援單檔編碼異常自動回退 CPU。
- **多檔真並行轉檔**：支援 1 ~ 4 檔同時轉檔，導入獨立常駐子行程池（`spawn`）隔離 GIL，於待轉清單內嵌各檔即時進度與處理 FPS 條，並提供像素工作量加權整體進度與剩餘時間（ETA）估算。
- **目標解析度設定**：於輸出比例下方新增單選互斥之 `4K`、`2K`、`1080P`、`720P`、`480P` 選項（滑鼠懸停浮動框顯示對應傳統解析度），並於右側新增「維持原檔比例」勾選項（依垂直解析度縮放並自動維持原檔比例）。
- **平均碼率與音訊控制**：新增平均 bitrate（單位 `k`）與音訊處理模式（保留原音訊 / 轉碼 AAC 自訂 kbps / 移除音訊），純無聲清單時自動停用音訊選項。
- **批次合併 MP4**：支援將同目標輸出解析度檔案連結為合併群組，提供清單內視覺化彩色邊界與合併標籤、拖拉加入／移出群組、自訂輸出檔名與刪除中間單檔選項；優先無損串流拷貝，混搭無聲／有聲片段自動補齊靜音 AAC。
- **Windows 原生 Direct2D / GDI 預覽**：新增純 `ctypes` Direct2D GPU 預覽管線（自動回退 Win32 GDI 雙緩衝），支援待機選取檔案 60 FPS 預覽、固定輸出解析度預覽與允許放大模式。
- **多語系與清單體驗增強**：新增正體中文、简体中文、English、日本語 4 語系即時切換；新增清單檔名懸停浮動路徑列、拖拉排序、右鍵快捷選單、清單存取與未完成佇列自動還原。

#### Improved
- **影片解碼與轉檔效能**：影片轉檔核心啟用 FFmpeg 多執行緒解碼（`thread_type="AUTO"`），並於未縮放且來源寬高／像素格式吻合時略過多餘 `reformat()`。
- **動圖解碼記憶體效率**：非預覽影格略過多餘的 RGB 整張複製，並改由 Pillow C 層直接以 RGBA 作為遮罩合成黑底，減少記憶體配置。
- **待機預覽即時熱切換**：將輸出比例、5 個目標解析度選項與「維持原檔比例」納入不中斷預覽之熱切換控制項，切換尺寸設定時可即時更新預覽目標解析度。
- **合併相容性連動**：合併按鈕與拖拉入群檢查改依實際目標輸出解析度計算，啟用目標解析度時可跨原始解析度直接合併。
- **介面流暢度與背景友善**：批次重設大量待轉項目改為單次重繪避免卡頓；轉檔期間自動調降 Windows 行程優先權；多檔子行程跳過載入 Tkinter 以降低啟動與記憶體開銷。

#### Fixed
- 修正多行程子行程池回收槽位為 `(None, None)` 後，再次檢查或重用槽位可能觸發空指標例外的問題。
- 修正關閉視窗瞬間背景執行緒呼叫 `root.after` 可能引發 `RuntimeError` / `TclError` 的競態問題。
- 修正影片「保留原音訊」模式下，音訊起點略早於視訊時可能產生負 DTS 時間戳的問題。
- 強化 MP4 覆蓋保護與同批次來源檔防覆蓋檢查，避免覆寫原始來源影片。

---

## English

### [v1.1.1] - 2026-12-13

#### Added
- **Auto Crop Black Bars (Video)**
- **Standby Video Preview Timeline**

#### Improved
- **Intel QSV High-Quality Encoding Defaults**
- **Average Bitrate Control Refinement**
- **Lanczos High-Quality Scaling Interpolation**
- **Portrait Target Resolution Handling**
- **Accurate NTSC Fractional FPS Display & Exact Timebases**

#### Fixed
- **Corrupt Source Packet Tolerance**
- **Eliminated False Hardware Encoder Fallback on Decode Errors**

### [v1.1] - 2026-12-12

#### Added
- **Expanded Media Format Support**: Added batch conversion to H.265 MP4 for GIF, APNG (with automatic animated PNG detection), MP4, and WebM.
- **Auto-Detected Hardware Acceleration**: Added support for NVIDIA NVENC, Intel QSV, AMD AMF, and Apple VideoToolbox, automatically graying out unavailable encoders and seamlessly falling back to CPU retry if hardware encoding fails on a file.
- **True Multi-File Parallel Conversion**: Supports 1 to 4 concurrent conversions using a persistent `spawn` worker process pool to isolate the Python GIL, with inline per-file progress and FPS bars in the queue plus pixel-workload-weighted overall progress and ETA estimation.
- **Target Resolution Presets**: Added mutually exclusive radio options (`4K`, `2K`, `1080P`, `720P`, `480P`) below the output scale slider (with hover tooltips showing their traditional dimensions) and a "Keep Aspect" checkbox on the right (scales by target vertical height while preserving the original aspect ratio).
- **Average Bitrate & Audio Controls**: Added average bitrate setting (in `k`) and audio handling modes (Keep Original / Re-encode AAC with custom kbps / Mute), automatically disabling audio controls when the queue contains only silent files.
- **Batch MP4 Merging**: Link files with matching effective target output resolutions into merge groups with colored borders and merge badges in the queue, drag-and-drop group membership adjustments, custom output filenames, and optional deletion of intermediate MP4 parts; prioritizes lossless stream copy and automatically pads silent AAC tracks when mixing silent and audio clips.
- **Native Windows Direct2D / GDI Preview**: Added a pure `ctypes` Direct2D GPU preview pipeline (with automatic fallback to double-buffered Win32 GDI), supporting up to 60 FPS standby preview of selected files, fixed output-resolution preview, and an allow-upscale mode.
- **Multi-Language UI & Queue Enhancements**: Added instant switching among 4 UI languages (正體中文 / 简体中文 / English / 日本語), full-path hover tooltips on queue items, drag-to-reorder, context menu shortcuts, queue save/load, and automatic restoration of unfinished queues on launch.

#### Improved
- **Video Decoding & Conversion Performance**: Enabled FFmpeg multi-threaded decoding (`thread_type="AUTO"`) in the video conversion core and skipped redundant `reformat()` calls when unscaled source dimensions and pixel format already match encoder requirements.
- **Animation Decoding Memory Efficiency**: Avoided unnecessary full RGB frame copies on non-preview frames and switched alpha compositing to Pillow's direct C-level RGBA mask paste onto a black background to reduce memory allocations.
- **Live Standby Preview Hot-Switching**: Added Output Scale, the 5 target resolution presets, and "Keep Aspect" to hot-switch controls so changing output size settings updates the preview target resolution in real time without interrupting playback.
- **Output-Resolution-Aware Merge Compatibility**: Updated merge button eligibility and drag-to-group checks to evaluate effective target output resolutions, allowing files with different source resolutions to be merged directly when a target resolution preset is active.
- **UI Responsiveness & Background Friendliness**: Batched multi-item status resets into a single listbox redraw to prevent UI stutter; automatically lowered Windows process priority during conversion; skipped importing Tkinter in worker subprocesses to reduce startup time and memory footprint.

#### Fixed
- Fixed a potential null-reference exception in the multiprocessing worker pool when checking or reusing a slot previously reset to `(None, None)`.
- Fixed a race condition where background threads calling `root.after` during window shutdown could raise `RuntimeError` or `TclError`.
- Fixed negative audio DTS timestamps when copying original audio from videos whose audio stream starts slightly earlier than the video stream.
- Strengthened MP4 overwrite protection and same-batch source file protection to prevent overwriting original source videos.