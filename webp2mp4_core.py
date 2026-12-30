"""WebP2MP4 核心轉檔、解碼、編碼、合併、掃描與系統工具模組（純邏輯層，無 Tkinter／GUI 依賴）。"""

from __future__ import annotations

import bisect
from collections import deque
import contextlib
import ctypes
from ctypes import wintypes
import errno
from fractions import Fraction
import heapq
import io
import locale
import math
import multiprocessing
import os
from pathlib import Path
import queue
import re
import shlex
import struct
import sys
import threading
import time

_LAZY_IMPORT_LOCK = threading.Lock()
_AV_LOADED = False


class _LazyModuleProxy:
  """延遲載入模組代理：視窗建立前不載入底層 DLL，首次存取屬性時載入並回寫真實模組（後續零代理損耗）"""

  __slots__ = ("_loader",)

  def __init__(self, loader):
    object.__setattr__(self, "_loader", loader)

  def __getattr__(self, name: str):
    mod = object.__getattribute__(self, "_loader")()
    return getattr(mod, name)

  def __dir__(self):
    mod = object.__getattribute__(self, "_loader")()
    return dir(mod)


def _ensure_av():
  """延遲匯入 PyAV 並直接回寫全域名稱，避免主視窗顯示前同步載入 FFmpeg DLL"""
  global av, _AV_LOADED
  if not _AV_LOADED:
    with _LAZY_IMPORT_LOCK:
      if not _AV_LOADED:
        if isinstance(av, _LazyModuleProxy):
          import importlib
          av = importlib.import_module("av")
        _AV_LOADED = True
  return av


av = _LazyModuleProxy(_ensure_av)  # type: ignore[assignment]


def is_av_loaded() -> bool:
  """查詢 PyAV 模組是否已完成延遲載入（供外部 UI 模組讀取，避免複製布林值失步）"""
  return _AV_LOADED


_IS_WORKER_PROCESS = (
    multiprocessing.current_process().name != "MainProcess"
    or "--multiprocessing-fork" in sys.argv
)

APP_VERSION = "v1.3.2"

PREVIEW_MAX_CACHE = (3840, 2160)
PREVIEW_MAX_FPS = 60  # 待機動畫預覽播放與畫面更新上限（60 FPS）
CONV_PREVIEW_MAX_FPS = 8  # 轉檔中預覽推送上限（8 Hz，兼顧監看流暢度與編碼吞吐量）
DECODE_QUEUE_MAXSIZE = 16  # 單檔解碼/編碼雙執行緒管線預設緩衝上限（依解析度與並行數動態調整）
FPS_DISPLAY_WINDOW_SEC = 2.0  # 即時轉檔 FPS 滑動視窗秒數（吸收 GOP／前瞻波動，不影響 ETA）
SCALE_INTERPOLATION = "LANCZOS"  # 轉檔縮放與色度轉換插值演算法（Lanczos 保留邊緣銳利度）
AUTO_CROP_PIXEL_THRESHOLD = 18  # 自動裁剪：RGB 最大通道值超過此值視為有效畫面像素（抗壓縮雜訊）
AUTO_CROP_MEAN_THRESHOLD = 12  # 自動裁剪：單列／單行平均亮度低於此值且有效像素比例不足時判定為黑框
AUTO_CROP_ACTIVE_BYTE_TH = 3  # 自動裁剪：BOX 降採樣有效像素遮罩門檻（3/255 ≈ 1.2%）
AUTO_CROP_MIN_BAR_PX = 4  # 自動裁剪：單邊黑框小於此像素數時忽略，避免邊緣微幅誤裁
AUTO_CROP_SAMPLE_COUNT = 8  # 自動裁剪：多時間點抽樣影格數上限
_AUTO_CROP_ACT_LUT = bytes(1 if i > AUTO_CROP_PIXEL_THRESHOLD else 0 for i in range(256))
_PREMUL_LUT: tuple[bytes, ...] | None = None
SCAN_MAX_WORKERS = min(8, max(2, os.cpu_count() or 4))
HW_INIT_STAGGER_SEC = 0.15  # 多檔硬體編碼初始化錯峰間隔（秒）
WORKER_SPAWN_STAGGER_SEC = 0.035  # 子行程並發啟動錯峰間隔（秒）
DRIVE_WAKE_FRESH_SEC = 15.0  # 磁碟活躍快取有效秒數（期內免重複喚醒探測）
DRIVE_WAKE_NOTIFY_DELAY_SEC = 0.35  # 探測超過此秒數即顯示「磁碟喚醒中」提示
DRIVE_WAKE_TIMEOUT_SEC = 25.0  # 休眠磁碟喚醒與暫態錯誤重試上限（秒）
# 大檔非同步背景預讀／落盤動態分級緩衝（總預算採雙槽乒乓配置，AVIO 端小塊無阻塞取用）
LARGE_IO_AVIO_READ_BYTES = 1 * 1024 * 1024
LARGE_IO_AVIO_WRITE_BYTES = 1 * 1024 * 1024
LARGE_IO_READ_TIERS: tuple[tuple[int, int], ...] = (
    (512 * 1024 * 1024, 64 * 1024 * 1024),
    (256 * 1024 * 1024, 32 * 1024 * 1024),
    (128 * 1024 * 1024, 16 * 1024 * 1024),
    (32 * 1024 * 1024, 8 * 1024 * 1024),
    (16 * 1024 * 1024, 4 * 1024 * 1024),
)
LARGE_IO_READ_MAX_BY_WORKERS: dict[int, int] = {
    1: 64 * 1024 * 1024,
    2: 32 * 1024 * 1024,
    3: 16 * 1024 * 1024,
    4: 16 * 1024 * 1024,
}
LARGE_IO_AUDIO_READ_MAX_BYTES = 2 * 1024 * 1024
LARGE_IO_WRITE_TIERS: tuple[tuple[int, int], ...] = (
    (1024 * 1024 * 1024, 16 * 1024 * 1024),
    (256 * 1024 * 1024, 8 * 1024 * 1024),
    (16 * 1024 * 1024, 4 * 1024 * 1024),
)
LARGE_IO_WRITE_MAX_BY_WORKERS: dict[int, int] = {
    1: 16 * 1024 * 1024,
    2: 8 * 1024 * 1024,
    3: 4 * 1024 * 1024,
    4: 4 * 1024 * 1024,
}

DEFAULT_GEOMETRY = "1220x600"
DEFAULT_QUEUE_WIDTH = 250
MIN_WINDOW_WIDTH = 1020
MIN_WINDOW_HEIGHT = 530

# 編碼器設定（CPU + 自動偵測可用硬體加速）與編碼速度選項
ENCODER_SPECS: dict[str, dict[str, object]] = {
    "cpu": {
        "codec": "libx265",
        "label": "CPU",
        "pix_fmts": ("yuv420p",),
    },
    "nvenc": {
        "codec": "hevc_nvenc",
        "label": "NVIDIA NVENC",
        "pix_fmts": ("nv12", "yuv420p"),
    },
    "qsv": {
        "codec": "hevc_qsv",
        "label": "Intel QSV",
        "pix_fmts": ("nv12", "yuv420p"),
    },
    "amf": {
        "codec": "hevc_amf",
        "label": "AMD AMF",
        "pix_fmts": ("nv12", "yuv420p"),
    },
    "videotoolbox": {
        "codec": "hevc_videotoolbox",
        "label": "Apple VideoToolbox",
        "pix_fmts": ("nv12", "yuv420p"),
    },
}
ENCODER_KEYS = (
    ("cpu", "videotoolbox")
    if sys.platform == "darwin"
    else ("cpu", "nvenc", "qsv", "amf")
)
DEFAULT_ENCODER = "cpu"

# Intel QSV (hevc_qsv) 內定高畫質編碼參數（自訂參數有同名鍵時會自動覆蓋取代）
QSV_DEFAULT_OPTS: dict[str, str] = {
    "preset": "veryslow",
    "low_power": "1",
    "global_quality": "5",
    "look_ahead": "1",
    "look_ahead_depth": "40",
    "max_qp_i": "16",
    "max_qp_p": "18",
    "max_qp_b": "21",
    "extbrc": "1",
    "mbbrc": "1",
    "adaptive_i": "1",
    "adaptive_b": "1",
    "b_strategy": "1",
    "colorspace": "bt709",
    "color_primaries": "bt709",
    "color_trc": "bt709",
}

PRESET_KEYS = ("ultrafast", "veryfast", "fast", "medium", "slow", "veryslow")
DEFAULT_PRESET = "fast"
CONCURRENCY_OPTIONS = ("1", "2", "3", "4")
DEFAULT_CONCURRENCY = 1
CONFLICT_KEYS = ("overwrite", "rename", "skip")
DEFAULT_CONFLICT_POLICY = "overwrite"
DELETE_MODE_KEYS = ("direct", "recycle_bin")
DEFAULT_DELETE_MODE = "recycle_bin"
FILE_SORT_MODE_KEYS = ("none", "logical", "natural")
DEFAULT_FILE_SORT_MODE = "logical"
COMPLETION_NOTIFY_KEYS = ("popup", "log")
DEFAULT_COMPLETION_NOTIFY = "popup"
DEFAULT_SHOW_INTERNAL_PARAMS = False
DEFAULT_AVG_BITRATE_KBPS = 2000
MAX_AVG_BITRATE_KBPS = 1000000
AVG_BITRATE_MAXRATE_RATIO = 1.8
AVG_BITRATE_BUFSIZE_RATIO = 3.6
AUDIO_MODE_KEYS = ("copy", "aac", "mute")
DEFAULT_AUDIO_MODE = "copy"
DEFAULT_AUDIO_BITRATE_KBPS = 128
MIN_AUDIO_BITRATE_KBPS = 32
MAX_AUDIO_BITRATE_KBPS = 512
MP4_COPY_AUDIO_CODECS = frozenset({"aac", "mp3", "ac3", "eac3", "alac", "mp2"})

TARGET_RESOLUTION_KEYS = ("4k", "2k", "1080p", "720p", "480p")
TARGET_RESOLUTION_SPECS: dict[str, tuple[str, int, int]] = {
    "4k": ("4K", 3840, 2160),
    "2k": ("2K", 2560, 1440),
    "1080p": ("1080P", 1920, 1080),
    "720p": ("720P", 1280, 720),
    "480p": ("480P", 854, 480),
}
DEFAULT_TARGET_RESOLUTION = "1080p"

# 本機轉檔效能基準與長短片分流常數（自動實測學習並儲存於 webp2mp4_config.json）
ETA_LONG_VIDEO_SEC = 60.0
ETA_LONG_VIDEO_FRAMES = 1800
ETA_PERF_RES_TIERS: tuple[tuple[str, int], ...] = (
    ("480p", 854 * 480),
    ("720p", 1280 * 720),
    ("1080p", 1920 * 1080),
    ("2k", 2560 * 1440),
    ("4k", 3840 * 2160),
)
ETA_PERF_RES_AREA_MAP: dict[str, int] = dict(ETA_PERF_RES_TIERS)
ETA_PERF_PROFILE_NOTE = (
    "本機轉檔效能參考基準（自動實測學習，供剩餘時間估算使用）："
    "鍵值依序為 編碼器 -> 媒體類型(video/image) -> 同時轉檔數(1=單檔, 2~4=多檔) -> "
    "長短片分組(long>=60s, short<60s) -> 5檔解析度(480p/720p/1080p/2k/4k)；"
    "mpix_per_sec=單路純編碼吞吐量(百萬像素/秒), head_sec=啟動至吐出第1幀秒數, "
    "head_crop_sec=含自動裁剪啟動秒數, tail_sec=末幀至關檔完成秒數, samples=累計樣本數。"
)

ANIM_IMAGE_EXTENSIONS = (".webp", ".gif", ".apng", ".png")
VIDEO_EXTENSIONS = (".mp4", ".webm")
SUPPORTED_MEDIA_EXTENSIONS = (".webp", ".gif", ".apng", ".png", ".mp4", ".webm")

# 內嵌多語介面設定
LANGUAGE_OPTIONS = [
    ("zh_TW", "正體中文"),
    ("zh_CN", "简体中文"),
    ("en", "English"),
    ("ja", "日本語"),
]
DEFAULT_LANGUAGE = "zh_TW"

LANG_FONT_CANDIDATES = {
    "zh_TW": ("Microsoft JhengHei UI", "Microsoft JhengHei", "Segoe UI"),
    "zh_CN": ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI"),
    "ja": ("Yu Gothic UI", "Meiryo UI", "Meiryo", "Segoe UI"),
    "en": ("Segoe UI", "Microsoft JhengHei UI", "Arial"),
}

TRANSLATIONS: dict[str, dict[str, str]] = {
    "zh_TW": {
        "app_title": "WebP2MP4 {version}",
        "preset_ultrafast": "最快 (ultrafast)",
        "preset_veryfast": "極快 (veryfast)",
        "preset_fast": "快速 (fast)",
        "preset_medium": "平衡 (medium)",
        "preset_slow": "高壓縮 (slow)",
        "preset_veryslow": "極高壓縮 (veryslow)",
        "frame_queue": "待轉檔清單",
        "frame_queue_count": "待轉檔清單 ({total}{suffix})",
        "frame_queue_done": "待轉檔清單 (完成 {done} / {total}{suffix})",
        "frame_queue_scanning": "待轉檔清單 (掃描中...)",
        "frame_queue_reading": "待轉檔清單 (讀取資訊...)",
        "queue_append_scanning": ", 加入掃描中...",
        "frame_preview": "即時動畫預覽",
        "lbl_target_path": "目標路徑:",
        "btn_browse": "瀏覽...",
        "lbl_output_fps": "輸出 FPS:",
        "chk_same_fps": "和來源一樣",
        "chk_auto_crop": "自動裁剪",
        "tip_auto_crop": "自動偵測 MP4 / WebM 影片上下左右黑框並裁切去除（僅套用於影片檔案）",
        "btn_start": "開始",
        "btn_pause": "暫停",
        "btn_resume": "繼續",
        "btn_stop": "中斷",
        "lbl_encoder": "編碼器:",
        "lbl_preset": "編碼速度:",
        "lbl_concurrency": "同時轉檔:",
        "chk_avg_bitrate": "平均bitrate",
        "lbl_ffmpeg_args": "自訂參數:",
        "tip_ffmpeg_args": "輸入自訂 FFmpeg 編碼參數（留空則使用預設值），例如：\n-crf 22 -g 60\n-x265-params crf=22:aq-mode=2\n-cq 24 -spatial-aq 1",
        "lbl_audio": "音訊:",
        "audio_copy": "保留原音訊",
        "audio_aac": "轉碼 AAC",
        "audio_mute": "移除音訊",
        "lbl_audio_bitrate": "音訊碼率:",
        "lbl_scale": "輸出比例:",
        "chk_target_res": "目標解析度:",
        "chk_keep_aspect": "維持原檔比例",
        "size_desc_scale": "比例 {scale}%",
        "size_desc_target": "目標解析度 {label}",
        "size_desc_target_keep": "目標解析度 {label} (維持原檔比例)",
        "chk_delete": "完成後刪除原檔",
        "lbl_conflict": "目標檔已存在:",
        "conflict_overwrite": "覆蓋",
        "conflict_rename": "檔名後綴(數字)遞增",
        "conflict_skip": "略過不轉檔",
        "status_skipped_tag": "[已略過] ",
        "chk_preview": "顯示即時預覽 (最新轉檔影格)",
        "lbl_language": "語言:",
        "chk_exact_preview": "↳ 預覽固定為輸出解析度 (自動調整視窗大小)",
        "chk_upscale_preview": "↳ 允許放大",
        "lbl_file_prog": "目前檔案:",
        "lbl_overall_prog": "整體進度:",
        "prog_eta_fmt": "{pct}% | 剩餘約 {eta}",
        "prog_initializing": "初始化中...",
        "prog_avg_fps_short": "均",
        "prog_done_elapsed_fmt": "100% | 總耗時 {elapsed}",
        "btn_save_queue": "💾 儲存清單",
        "btn_load_queue": "📂 讀取清單",
        "btn_clear_done": "✔ 清除已完成",
        "btn_remove_selected": "🗑 移除選取",
        "btn_merge_selected": "🔗 合併",
        "btn_unmerge_selected": "✖ 取消合併",
        "merge_badge": "合併",
        "merge_badge_running": "合併中",
        "merge_badge_done": "✔合併",
        "merge_badge_failed": "✖合併",
        "merge_badge_skipped": "⏭合併",
        "menu_open_folder": "📂 開啟所在資料夾",
        "menu_copy_paths": "📋 複製檔案路徑",
        "menu_move_top": "⬆ 移到待轉最前",
        "menu_move_bottom": "⬇ 移到清單最後",
        "menu_select_all": "☑ 全選清單 (Ctrl+A)",
        "menu_clear_sel": "⬜ 取消選取",
        "menu_reset_pending": "🔄 重設為待轉檔",
        "menu_merge_selected": "🔗 合併選取檔案...",
        "menu_edit_merge": "✏ 編輯合併設定...",
        "menu_unmerge": "✖ 取消合併",
        "menu_remove_sel": "🗑 移除選取 (Delete)",
        "menu_clear_done": "✔ 清除已完成",
        "menu_save_queue": "💾 儲存清單...",
        "menu_load_queue": "📂 讀取清單...",
        "dlg_title_info": "提示",
        "dlg_title_error": "錯誤",
        "dlg_title_done": "完成",
        "dlg_save_queue": "儲存檔案清單",
        "dlg_load_queue": "讀取檔案清單",
        "dlg_merge_title": "合併檔案設定",
        "dlg_merge_summary": "將依序合併以下 {count} 個檔案 (解析度: {w}x{h}):",
        "dlg_merge_dir": "輸出資料夾:",
        "dlg_merge_filename": "合併檔名:",
        "dlg_merge_auto_name": "自動命名",
        "dlg_merge_delete_parts": "合併完成後刪除個別單檔 MP4",
        "dlg_merge_ok": "確定",
        "dlg_merge_cancel": "取消",
        "dlg_merge_unmerge": "取消合併",
        "dlg_merge_err_empty": "請輸入有效的合併檔名.",
        "dlg_merge_err_invalid": "檔名不可包含非法字元 (< > : \" / \\ | ? *).",
        "dlg_merge_warn_exists": "注意: 目標檔已存在, 轉檔時將依設定 ({policy}) 處理.",
        "dlg_merge_warn_member": "注意: 與單檔轉檔目標同名, 合併時將依設定 ({policy}) 處理.",
        "dlg_merge_warn_other_group": "注意: 與其他合併群組同名, 合併時將依設定 ({policy}) 處理.",
        "dlg_merge_ok_path": "目標輸出: {path}",
        "merge_tip_fmt": "合併輸出: {name} ({count} 個檔案)",
        "filetype_json": "清單存檔 (*.json)",
        "filetype_all": "所有檔案 (*.*)",
        "msg_not_found_path": "找不到檔案或資料夾:\n{target}",
        "msg_open_folder_err": "無法開啟資料夾:\n{err}",
        "msg_queue_empty_save": "目前待轉檔清單是空的, 沒有可儲存的項目.",
        "msg_save_queue_err": "儲存清單失敗:\n{err}",
        "msg_invalid_queue_fmt": "清單檔案格式無效.",
        "msg_no_existing_files": "清單中沒有找到任何現存的檔案{miss_note}.",
        "msg_load_queue_err": "讀取清單失敗:\n{err}",
        "msg_queue_empty_start": "待轉檔清單是空的, 請先選擇目標路徑或拖放支援的動圖/影片檔案/資料夾.",
        "msg_all_done_reconvert": "清單中的所有檔案都已轉檔完成, 是否要全部重新轉檔?",
        "msg_invalid_fps": "輸出 FPS 必須是正整數 (例如 24, 30, 60).",
        "msg_invalid_bitrate": "平均bitrate 必須是 1 ~ 1000000 的正整數 (單位: k, 例如 1500, 2000).",
        "msg_invalid_audio_bitrate": "音訊碼率必須是 32 ~ 512 的正整數 (單位: kbps, 例如 128, 192).",
        "msg_invalid_ffmpeg_args": "自訂 FFmpeg 參數格式錯誤 ({err})。\n請使用標準格式，例如: -crf 22 -g 60 或 crf=22",
        "msg_mp4_overwrite_h265_notice": "清單中含有 {count} 個 MP4 檔案, 目前僅選擇\"覆蓋\"且未勾選\"完成後刪除原檔\".\n以保護原始檔為原則: 初次轉檔將加上 _h265 後綴, 若已存在原檔名+_h265 檔案則直接覆蓋該輸出檔.{h265_note}\n\n是否繼續開始轉檔?",
        "msg_mp4_overwrite_already_h265_note": "\n(其中 {h265_count} 個原檔名已含 _h265 後綴, 將改加上 _re 後綴輸出, 若已存在則覆蓋該 _re 輸出檔, 不覆蓋原檔.)",
        "msg_batch_done": "批次轉檔結束!\n成功: {success} / {total}\n總耗時: {elapsed}",
        "msg_batch_done_skip": "批次轉檔結束!\n成功: {success} / 略過: {skipped} / 共: {total}\n總耗時: {elapsed}",
        "msg_batch_output_summary": "此批次產出檔案數: {output} (總完成轉檔 {success} - 已刪除 {deleted} + 合併檔 {merged})",
        "dir_dropped_files": "[已拖放 {count} 個媒體檔案]",
        "dir_queue_total": "[清單共 {count} 個媒體檔案]",
        "dir_autoload": "[自動載入前次未完成清單: {count} 個檔案]",
        "dir_loaded_queue": "[已讀取清單: {name} ({count} 個檔案)]",
        "meta_read_error": "無法讀取檔案資訊",
        "meta_unknown_res": "未知解析度",
        "meta_static": "靜態圖",
        "meta_zero_over_half": "0ms過半({zero}/{total})",
        "meta_fixed_frames": " (補{count}幀)",
        "meta_no_info": "(無預讀資訊)",
        "proc_fps_fmt": "處理: {fps} FPS",
        "proc_fps_idle": "處理: -- FPS",
        "preview_idle": "無預覽中檔案",
        "preview_loading": "載入預覽中...",
        "preview_disabled": "已關閉預覽",
        "preview_parallel_disabled": "多檔並行轉檔中 (已強制關閉預覽)",
        "preview_error": "無法預覽所選檔案",
        "preview_short": "預覽中",
        "preview_fps_capped": "{fps} (預覽上限 {cap})",
        "preview_info_line": "{name}\n幀數: {frame}/{total} | 預覽: {w}x{h} | {fps}",
        "preview_info_line_conv": "{name}\n幀數: {frame}/{total} | 預覽: {w}x{h}",
        "preview_waiting": "等待編碼影格... | {fps}",
        "preview_waiting_conv": "等待編碼影格...",
        "preview_off_sub": "預覽已關閉 | {fps}",
        "preview_off_conv": "預覽已關閉",
        "state_on": "開啟",
        "state_off": "關閉",
        "log_copied_paths": "  [複製路徑] 已複製 {count} 筆檔案路徑到剪貼簿.",
        "log_cannot_move_locked": "  [提示] 所選項目正在轉檔中或已完成, 無法移動順序.",
        "log_reset_pending": "  [重設狀態] 已將 {count} 個項目重設為待轉檔.",
        "log_cannot_drag_locked": "  [提示] 正在轉檔中或已完成轉檔的項目無法拖拉重新排序.",
        "log_cannot_reorder_started": "  [提示] 所選項目已開始或完成轉檔, 無法重新排序.",
        "log_reorder_skip_note": " (已固定正在轉檔中/已完成項目)",
        "log_reordered": "  [重新排序] 已調整 {count} 個待轉檔項目順序{skip_note}",
        "log_cannot_remove_processing": "  [提示] 正在轉檔中的項目無法移除.",
        "log_remove_skip_processing_note": " (保留正在轉檔中項目)",
        "log_removed_during_run": "  [移除項目] 已自清單移除 {count} 個項目{skip_note}",
        "log_saved_queue": "  ✔ 已儲存清單 ({count} 筆): {path}",
        "log_miss_note_paren": " (略過 {count} 個不存在)",
        "log_loaded_queue": "  ✔ 已讀取清單 ({count} 筆{miss_note}): {path}",
        "log_miss_note_comma": ", 略過 {count} 個已不存在的檔案",
        "log_autoload_done": "[自動還原] 已讀入前次未完成清單 (共 {count} 個檔案{miss_note}).",
        "log_drop_dups_only": "  [提示] 拖放的 {count} 個檔案已在清單中, 略過重複項目.",
        "log_drop_no_webp": "  [提示] 拖放的項目中沒有可新增的支援檔案 (WebP/GIF/APNG/MP4/WebM).",
        "log_dup_note": " (略過 {count} 個重複檔)",
        "log_added_to_batch": "  [新增佇列] 已加入 {count} 個檔案接續轉檔{dup_note} (本次批次共 {total} 個)",
        "log_added_after_end": "  [提示] 原轉檔批次已結束或中斷, 新增的 {count} 個檔案已加入清單尾端{dup_note}, 請按\"開始\"繼續.",
        "log_added_after_done": "  [新增檔案] 已保留已完成清單, 並加入 {count} 個新檔案至清單尾端{dup_note}, 請按\"開始\"繼續轉檔.",
        "log_added_to_queue": "  [新增檔案] 已加入 {count} 個新檔案至清單尾端{dup_note} (清單共 {total} 個)",
        "log_toggle_delete": "  [設定變更] 完成後刪除原檔已{status}",
        "log_toggle_preview": "  [設定變更] 即時預覽已{status}",
        "log_toggle_exact": "  [設定變更] 預覽固定輸出解析度並調整視窗已{status}",
        "log_toggle_upscale": "  [設定變更] 允許放大已{status}",
        "log_paused": "  [已暫停] 等待使用者繼續...",
        "log_resumed": "  [繼續轉檔]",
        "log_stopping": "  [中斷中] 正在停止並清理未完成檔案...",
        "mode_vfr_fixed": "VFR (~{fps} FPS, 以平均延遲 {avg_ms}ms 取代 {zero} 個 0ms 影格)",
        "mode_vfr": "VFR (~{fps} FPS)",
        "mode_cfr_zero": "CFR {fps} FPS (0ms 影格超過一半: {zero}/{total}, 改用指定 FPS)",
        "mode_cfr_static": "CFR {fps} FPS (靜態圖, 改用指定 FPS)",
        "mode_cfr": "CFR {fps} FPS",
        "mode_video_src": "沿用來源 ({fps} FPS)",
        "log_file_spec": "  {src_w}x{src_h} → {dst_w}x{dst_h} ({size_desc}) | {mode}",
        "log_auto_crop_detected": "  裁剪 {src_w}x{src_h} → {crop_w}x{crop_h} (上:{top} 下:{bottom} 左:{left} 右:{right})",
        "log_auto_crop_none": "  裁剪: 無黑框",
        "log_audio_transcode_compat": "  [提示] 來源音訊 ({codec}) 與 MP4 不相容, 自動轉碼為 AAC {kbps} kbps.",
        "log_audio_sync_gap": "  [音訊同步] 於 {ts}s 偵測到 {gap_ms}ms 音訊缺口，已補齊靜音維持 VFR 同步.",
        "log_audio_sync_trim": "  [音訊同步] 偵測到來源音訊總長超出視訊 {drift_ms}ms，已裁切尾端維持同步.",
        "log_skipped_corrupt_packets": "  [提示] 已略過來源損壞封包 ({detail}), 其餘內容正常完成轉檔.",
        "corrupt_pkt_video": "視訊 {count} 個",
        "corrupt_pkt_audio": "音訊 {count} 個",
        "log_delete_skip_same_file": "  已覆蓋原檔 (略過刪除): {name}",
        "log_renamed_back_source": "  ✔ {path} (已覆蓋原檔名)",
        "log_rename_back_warn": "  [警告] 無法更名為原檔名 ({name}): {err}",
        "log_no_webp_batch": "找不到任何待轉檔的支援檔案.",
        "fps_desc_vfr": "自動沿用原檔延遲 VFR (備援 {fps} FPS)",
        "fps_desc_cfr": "{fps} FPS (CFR)",
        "log_hw_fallback": "  [提示] {encoder} 無法編碼此檔案 ({err}), 自動改用 CPU 編碼.",
        "log_ffmpeg_args_note": " | 自訂參數: {args}",
        "log_encoder_effective": "  -> 實際編碼參數: {codec} | {params}",
        "log_encoder_ignored_opts": "  [警告] 編碼器 ({codec}) 未套用／忽略以下參數: {ignored}",
        "log_batch_start": "▶ 開始轉檔 ({total} 檔) | {encoder} ({preset}) | 並行 {workers} | {fps_desc} | {size_desc}{ffmpeg_note}\n  刪原檔: {del_status} | 預覽: {prev_status}",
        "log_processing_file": "[{idx}/{total}] ▶ {name}",
        "log_missing_source": "  [錯誤] 找不到來源檔: {path}",
        "log_aborted_file": "  ⏹ 已中斷並清除: {name}",
        "log_done_file": "  ✔ {path}",
        "log_avg_fps_note": " | 均 {fps} FPS",
        "log_deleted_source": "  🗑 已刪除原檔: {name}",
        "log_deleted_source_recycle": "  🗑 已移至回收筒: {name}",
        "log_deleted_source_virtual": "  🗑 虛擬磁碟({reason})已刪除: {name}",
        "log_delete_warn": "  [警告] 無法刪除原檔 ({name}): {err}",
        "log_convert_err": "  [錯誤] 轉檔失敗: {err}",
        "log_skipped_exists": "  ⏭ 已略過 (目標已存在): {name}",
        "log_renamed_output": "  改存為: {name}",
        "log_overwrite_mp4_target": "  將覆蓋目標 (保留原檔): {name}",
        "log_batch_aborted": "\n轉檔已中斷! 已完成 {success} / {total} 個檔案.",
        "log_batch_aborted_skip": "\n轉檔已中斷! 成功 {success} / 略過 {skipped} / 共 {total} 個檔案.",
        "log_batch_finished": "\n全部處理完成! 成功 {success} / {total} 個檔案 (總耗時: {elapsed}).",
        "log_batch_finished_skip": "\n全部處理完成! 成功 {success} / 略過 {skipped} / 共 {total} 個檔案 (總耗時: {elapsed}).",
        "log_batch_output_summary": "此批次產出檔案數: {output} (總完成轉檔 {success} - 已刪除 {deleted} + 合併檔 {merged}).",
        "log_merge_group_set": "  [合併設定] 已將 {count} 個檔案連結為合併群組 -> {name}",
        "log_merge_group_updated": "  [合併設定] 已更新合併設定 -> {name}",
        "log_merge_group_removed": "  [取消合併] 已解除 {count} 個合併群組.",
        "log_merge_group_dissolved": "  [提示] 因檔案順序異動或移除, 已自動解除 {count} 個合併群組.",
        "log_merge_start": "  [開始合併] 依序合併 {count} 個檔案 -> {name}...",
        "log_merge_reencode": "  [提示] 來源編碼參數不一致, 自動改採重新編碼合併: {name}",
        "log_merge_done": "  ✔ 合併完成: {path}",
        "log_merge_deleted_parts": "  -> 已刪除 {count} 個合併來源單檔 MP4.",
        "log_merge_skipped_exists": "  -> 合併已略過 (目標檔已存在): {name}",
        "log_merge_renamed_output": "  -> 合併目標檔已存在, 改存為: {name}",
        "log_merge_skipped_failed": "  [警告] 合併群組 ({name}) 因部分檔案未完成轉檔, 已略過合併.",
        "log_merge_failed": "  [錯誤] 合併失敗 ({name}): {err}",
        "log_merge_drag_added": "  [合併調整] 已將 {count} 個檔案加入合併群組 -> {name}",
        "log_merge_drag_removed": "  [合併調整] 已將 {count} 個檔案移出合併群組.",
        "log_merge_drag_incompatible": "  [提示] 無法加入合併群組: 所選檔案解析度與群組 ({w}x{h}) 不一致或無法辨識.",
        "btn_preferences": "⚙ 偏好設定",
        "dlg_pref_title": "偏好設定",
        "lbl_pref_delete_mode": "刪除原檔偏好:",
        "pref_delete_direct": "直接刪除",
        "pref_delete_recycle": "資源回收筒",
        "pref_delete_hint": "(選擇資源回收筒時，虛擬磁碟上的原檔仍會直接永久刪除)",
        "lbl_pref_file_sort": "新增檔案排序方式:",
        "pref_sort_none": "不排序",
        "pref_sort_logical": "邏輯排序",
        "pref_sort_natural": "自然排序",
        "lbl_pref_completion_notify": "完成轉檔後:",
        "pref_notify_popup": "跳出訊息提示",
        "pref_notify_log": "在紀錄區顯示",
        "chk_pref_show_internal_params": "轉檔時顯示內部參數",
        "dlg_pref_ok": "確定",
        "dlg_pref_cancel": "取消",
        "log_pref_delete_mode": "  [偏好設定] 刪除原檔偏好已變更為: {mode}",
        "log_pref_file_sort": "  [偏好設定] 新增檔案排序方式已變更為: {mode}",
        "log_pref_completion_notify": "  [偏好設定] 完成轉檔後通知已變更為: {mode}",
        "log_pref_show_internal": "  [偏好設定] 轉檔時顯示內部參數已{status}",
        "menu_text_cut": "剪下",
        "menu_text_copy": "複製",
        "menu_text_paste": "貼上",
        "menu_text_delete": "刪除",
        "menu_text_select_all": "全選",
        "menu_log_open_file": "▶ 開啟檔案",
        "menu_log_copy_path": "📋 複製完整路徑",
        "menu_log_clear": "🧹 清空紀錄",
        "msg_open_file_err": "無法開啟檔案:\n{err}",
        "preview_waking_drive": "磁碟喚醒中，請稍候... ({drive})",
        "log_waking_drive": "  [提示] 磁碟 ({drive}) 正在喚醒中，等待就緒後繼續讀取...",
        "log_drive_wake_timeout": "  [警告] 磁碟 ({drive}) 喚醒逾時或目前無法存取: {path}",
        "btn_stop_scheduled": "中斷 (排程中)",
        "queue_stop_divider": "⏹ 中斷 (Stop)",
        "btn_stop_now": "立即中斷",
        "btn_stop_after_current": "目前轉檔後中斷",
        "btn_cancel_stop_after": "取消排程中斷 (繼續轉檔)",
        "log_stop_after_current": "  [排程中斷] 已插入中斷 (Stop) 分隔線，將於目前 {count} 個轉檔工作完成後中斷...",
        "log_stop_after_current_cancelled": "  [取消排程中斷] 已移除中斷 (Stop) 分隔線，繼續轉檔後續佇列.",
        "log_batch_stopped_after_current": "\n已在目前轉檔工作完成後中斷! 成功 {success} / {total} 個檔案 (總耗時: {elapsed}).",
        "log_batch_stopped_after_current_skip": "\n已在目前轉檔工作完成後中斷! 成功 {success} / 略過 {skipped} / 共 {total} 個檔案 (總耗時: {elapsed}).",
        "menu_remove_stop_divider": "✖ 移除中斷 (Stop) 分隔線",
        "log_stop_divider_moved": "  [中斷線調整] 已將中斷 (Stop) 分隔線移至 \"{name}\" 之後.",
        "log_stop_divider_removed": "  [移除中斷線] 已移除中斷 (Stop) 分隔線.",
        "log_start_with_stop_divider": "  [排程中斷] 依清單中的中斷 (Stop) 分隔線，將於 \"{name}\" 轉檔完成後中斷.",
    },
    "zh_CN": {
        "app_title": "WebP2MP4 {version}",
        "preset_ultrafast": "最快 (ultrafast)",
        "preset_veryfast": "极快 (veryfast)",
        "preset_fast": "快速 (fast)",
        "preset_medium": "平衡 (medium)",
        "preset_slow": "高压缩 (slow)",
        "preset_veryslow": "极高压缩 (veryslow)",
        "frame_queue": "待转码列表",
        "frame_queue_count": "待转码列表 ({total}{suffix})",
        "frame_queue_done": "待转码列表 (完成 {done} / {total}{suffix})",
        "frame_queue_scanning": "待转码列表 (扫描中...)",
        "frame_queue_reading": "待转码列表 (读取信息...)",
        "queue_append_scanning": ", 加入扫描中...",
        "frame_preview": "实时动画预览",
        "lbl_target_path": "目标路径:",
        "btn_browse": "浏览...",
        "lbl_output_fps": "输出 FPS:",
        "chk_same_fps": "与源一致",
        "chk_auto_crop": "自动裁剪",
        "tip_auto_crop": "自动检测 MP4 / WebM 视频上下左右黑边并裁剪去除（仅适用于视频文件）",
        "btn_start": "开始",
        "btn_pause": "暂停",
        "btn_resume": "继续",
        "btn_stop": "中断",
        "lbl_encoder": "编码器:",
        "lbl_preset": "编码速度:",
        "lbl_concurrency": "同时转码:",
        "chk_avg_bitrate": "平均bitrate",
        "lbl_ffmpeg_args": "自定义参数:",
        "tip_ffmpeg_args": "输入自定义 FFmpeg 编码参数（留空则使用默认值），例如：\n-crf 22 -g 60\n-x265-params crf=22:aq-mode=2\n-cq 24 -spatial-aq 1",
        "lbl_audio": "音频:",
        "audio_copy": "保留原音频",
        "audio_aac": "转码 AAC",
        "audio_mute": "移除音频",
        "lbl_audio_bitrate": "音频码率:",
        "lbl_scale": "输出比例:",
        "chk_target_res": "目标分辨率:",
        "chk_keep_aspect": "保持原比例",
        "size_desc_scale": "比例 {scale}%",
        "size_desc_target": "目标分辨率 {label}",
        "size_desc_target_keep": "目标分辨率 {label} (保持原比例)",
        "chk_delete": "完成后删除原文件",
        "lbl_conflict": "目标文件已存在:",
        "conflict_overwrite": "覆盖",
        "conflict_rename": "文件名后缀(数字)递增",
        "conflict_skip": "跳过不转码",
        "status_skipped_tag": "[已跳过] ",
        "chk_preview": "显示实时预览 (最新转码帧)",
        "lbl_language": "语言:",
        "chk_exact_preview": "↳ 预览固定为输出分辨率 (自动调整窗口大小)",
        "chk_upscale_preview": "↳ 允许放大",
        "lbl_file_prog": "当前文件:",
        "lbl_overall_prog": "总体进度:",
        "prog_eta_fmt": "{pct}% | 剩余约 {eta}",
        "prog_initializing": "初始化中...",
        "prog_avg_fps_short": "均",
        "prog_done_elapsed_fmt": "100% | 总耗时 {elapsed}",
        "btn_save_queue": "💾 保存列表",
        "btn_load_queue": "📂 读取列表",
        "btn_clear_done": "✔ 清除已完成",
        "btn_remove_selected": "🗑 移除选中",
        "btn_merge_selected": "🔗 合并",
        "btn_unmerge_selected": "✖ 取消合并",
        "merge_badge": "合并",
        "merge_badge_running": "合并中",
        "merge_badge_done": "✔合并",
        "merge_badge_failed": "✖合并",
        "merge_badge_skipped": "⏭合并",
        "menu_open_folder": "📂 打开所在文件夹",
        "menu_copy_paths": "📋 复制文件路径",
        "menu_move_top": "⬆ 移至待转最前",
        "menu_move_bottom": "⬇ 移至列表最后",
        "menu_select_all": "☑ 全选列表 (Ctrl+A)",
        "menu_clear_sel": "⬜ 取消选中",
        "menu_reset_pending": "🔄 重置为待转码",
        "menu_merge_selected": "🔗 合并选中文件...",
        "menu_edit_merge": "✏ 编辑合并设置...",
        "menu_unmerge": "✖ 取消合并",
        "menu_remove_sel": "🗑 移除选中 (Delete)",
        "menu_clear_done": "✔ 清除已完成",
        "menu_save_queue": "💾 保存列表...",
        "menu_load_queue": "📂 读取列表...",
        "dlg_title_info": "提示",
        "dlg_title_error": "错误",
        "dlg_title_done": "完成",
        "dlg_save_queue": "保存文件列表",
        "dlg_load_queue": "读取文件列表",
        "dlg_merge_title": "合并文件设置",
        "dlg_merge_summary": "将依序合并以下 {count} 个文件 (分辨率: {w}x{h}):",
        "dlg_merge_dir": "输出文件夹:",
        "dlg_merge_filename": "合并文件名:",
        "dlg_merge_auto_name": "自动命名",
        "dlg_merge_delete_parts": "合并完成后删除个别单文件 MP4",
        "dlg_merge_ok": "确定",
        "dlg_merge_cancel": "取消",
        "dlg_merge_unmerge": "取消合并",
        "dlg_merge_err_empty": "请输入有效的合并文件名.",
        "dlg_merge_err_invalid": "文件名不可包含非法字符 (< > : \" / \\ | ? *).",
        "dlg_merge_warn_exists": "注意: 目标文件已存在, 转码时将按设置 ({policy}) 处理.",
        "dlg_merge_warn_member": "注意: 与单文件转码目标同名, 合并时将按设置 ({policy}) 处理.",
        "dlg_merge_warn_other_group": "注意: 与其他合并分组同名, 合并时将按设置 ({policy}) 处理.",
        "dlg_merge_ok_path": "目标输出: {path}",
        "merge_tip_fmt": "合并输出: {name} ({count} 个文件)",
        "filetype_json": "列表存档 (*.json)",
        "filetype_all": "所有文件 (*.*)",
        "msg_not_found_path": "找不到文件或文件夹:\n{target}",
        "msg_open_folder_err": "无法打开文件夹:\n{err}",
        "msg_queue_empty_save": "当前待转码列表为空, 没有可保存的项目.",
        "msg_save_queue_err": "保存列表失败:\n{err}",
        "msg_invalid_queue_fmt": "列表文件格式无效.",
        "msg_no_existing_files": "列表中没有找到任何现存的文件{miss_note}.",
        "msg_load_queue_err": "读取列表失败:\n{err}",
        "msg_queue_empty_start": "待转码列表为空, 请先选择目标路径或拖放支持的动图/视频文件/文件夹.",
        "msg_all_done_reconvert": "列表中的所有文件都已转码完成, 是否要全部重新转码?",
        "msg_invalid_fps": "输出 FPS 必须是正整数 (例如 24, 30, 60).",
        "msg_invalid_bitrate": "平均bitrate 必须是 1 ~ 1000000 的正整数 (单位: k, 例如 1500, 2000).",
        "msg_invalid_audio_bitrate": "音频码率必须是 32 ~ 512 的正整数 (单位: kbps, 例如 128, 192).",
        "msg_invalid_ffmpeg_args": "自定义 FFmpeg 参数格式错误 ({err})。\n请使用标准格式，例如: -crf 22 -g 60 或 crf=22",
        "msg_mp4_overwrite_h265_notice": "列表中含有 {count} 个 MP4 文件, 当前仅选择\"覆盖\"且未勾选\"完成后删除原文件\".\n以保护原始文件为原则: 初次转码将加上 _h265 后缀, 若已存在原文件名+_h265 文件则直接覆盖该输出文件.{h265_note}\n\n是否继续开始转码?",
        "msg_mp4_overwrite_already_h265_note": "\n(其中 {h265_count} 个原文件名已含 _h265 后缀, 将改加上 _re 后缀输出, 若已存在则覆盖该 _re 输出文件, 不覆盖原文件.)",
        "msg_batch_done": "批量转码结束!\n成功: {success} / {total}\n总耗时: {elapsed}",
        "msg_batch_done_skip": "批量转码结束!\n成功: {success} / 跳过: {skipped} / 共: {total}\n总耗时: {elapsed}",
        "msg_batch_output_summary": "此批次产出文件数: {output} (总完成转码 {success} - 已删除 {deleted} + 合并文件 {merged})",
        "dir_dropped_files": "[已拖放 {count} 个媒体文件]",
        "dir_queue_total": "[列表共 {count} 个媒体文件]",
        "dir_autoload": "[自动载入上次未完成列表: {count} 个文件]",
        "dir_loaded_queue": "[已读取列表: {name} ({count} 个文件)]",
        "meta_read_error": "无法读取文件信息",
        "meta_unknown_res": "未知分辨率",
        "meta_static": "静态图",
        "meta_zero_over_half": "0ms过半({zero}/{total})",
        "meta_fixed_frames": " (补{count}帧)",
        "meta_no_info": "(无预读信息)",
        "proc_fps_fmt": "处理: {fps} FPS",
        "proc_fps_idle": "处理: -- FPS",
        "preview_idle": "无预览中文件",
        "preview_loading": "载入预览中...",
        "preview_disabled": "已关闭预览",
        "preview_parallel_disabled": "多文件并行转码中 (已强制关闭预览)",
        "preview_error": "无法预览所选文件",
        "preview_short": "预览中",
        "preview_fps_capped": "{fps} (预览上限 {cap})",
        "preview_info_line": "{name}\n帧数: {frame}/{total} | 预览: {w}x{h} | {fps}",
        "preview_info_line_conv": "{name}\n帧数: {frame}/{total} | 预览: {w}x{h}",
        "preview_waiting": "等待编码帧... | {fps}",
        "preview_waiting_conv": "等待编码帧...",
        "preview_off_sub": "预览已关闭 | {fps}",
        "preview_off_conv": "预览已关闭",
        "state_on": "开启",
        "state_off": "关闭",
        "log_copied_paths": "  [复制路径] 已复制 {count} 条文件路径到剪贴板.",
        "log_cannot_move_locked": "  [提示] 所选项目正在转码中或已完成, 无法移动顺序.",
        "log_reset_pending": "  [重置状态] 已将 {count} 个项目重置为待转码.",
        "log_cannot_drag_locked": "  [提示] 正在转码中或已完成转码的项目无法拖动重新排序.",
        "log_cannot_reorder_started": "  [提示] 所选项目已开始或完成转码, 无法重新排序.",
        "log_reorder_skip_note": " (已固定正在转码中/已完成项目)",
        "log_reordered": "  [重新排序] 已调整 {count} 个待转码项目顺序{skip_note}",
        "log_cannot_remove_processing": "  [提示] 正在转码中的项目无法移除.",
        "log_remove_skip_processing_note": " (保留正在转码中项目)",
        "log_removed_during_run": "  [移除项目] 已从列表移除 {count} 个项目{skip_note}",
        "log_saved_queue": "  ✔ 已保存列表 ({count} 项): {path}",
        "log_miss_note_paren": " (跳过 {count} 个不存在)",
        "log_loaded_queue": "  ✔ 已读取列表 ({count} 项{miss_note}): {path}",
        "log_miss_note_comma": ", 跳过 {count} 个已不存在的文件",
        "log_autoload_done": "[自动还原] 已读入上次未完成列表 (共 {count} 个文件{miss_note}).",
        "log_drop_dups_only": "  [提示] 拖放的 {count} 个文件已在列表中, 跳过重复项目.",
        "log_drop_no_webp": "  [提示] 拖放的项目中没有可新增的支持文件 (WebP/GIF/APNG/MP4/WebM).",
        "log_dup_note": " (跳过 {count} 个重复文件)",
        "log_added_to_batch": "  [新增队列] 已加入 {count} 个文件接续转码{dup_note} (本次批次共 {total} 个)",
        "log_added_after_end": "  [提示] 原转码批次已结束或中断, 新增的 {count} 个文件已加入列表尾端{dup_note}, 请按\"开始\"继续.",
        "log_added_after_done": "  [新增文件] 已保留已完成列表, 并加入 {count} 个新文件至列表尾端{dup_note}, 请按\"开始\"继续转码.",
        "log_added_to_queue": "  [新增文件] 已加入 {count} 个新文件至列表尾端{dup_note} (列表共 {total} 个)",
        "log_toggle_delete": "  [设置变更] 完成后删除原文件已{status}",
        "log_toggle_preview": "  [设置变更] 实时预览已{status}",
        "log_toggle_exact": "  [设置变更] 预览固定输出分辨率并调整窗口已{status}",
        "log_toggle_upscale": "  [设置变更] 允许放大已{status}",
        "log_paused": "  [已暂停] 等待用户继续...",
        "log_resumed": "  [继续转码]",
        "log_stopping": "  [中断中] 正在停止并清理未完成文件...",
        "mode_vfr_fixed": "VFR (~{fps} FPS, 以平均延迟 {avg_ms}ms 替代 {zero} 个 0ms 帧)",
        "mode_vfr": "VFR (~{fps} FPS)",
        "mode_cfr_zero": "CFR {fps} FPS (0ms 帧超过一半: {zero}/{total}, 改用指定 FPS)",
        "mode_cfr_static": "CFR {fps} FPS (静态图, 改用指定 FPS)",
        "mode_cfr": "CFR {fps} FPS",
        "mode_video_src": "沿用源帧率 ({fps} FPS)",
        "log_file_spec": "  {src_w}x{src_h} → {dst_w}x{dst_h} ({size_desc}) | {mode}",
        "log_auto_crop_detected": "  裁剪 {src_w}x{src_h} → {crop_w}x{crop_h} (上:{top} 下:{bottom} 左:{left} 右:{right})",
        "log_auto_crop_none": "  裁剪: 无黑边",
        "log_audio_transcode_compat": "  [提示] 源音频 ({codec}) 与 MP4 不兼容, 自动转码为 AAC {kbps} kbps.",
        "log_audio_sync_gap": "  [音频同步] 于 {ts}s 检测到 {gap_ms}ms 音频缺口，已补齐静音维持 VFR 同步.",
        "log_audio_sync_trim": "  [音频同步] 检测到源音频总长超出视频 {drift_ms}ms，已裁剪尾端维持同步.",
        "log_skipped_corrupt_packets": "  [提示] 已跳过源损坏数据包 ({detail}), 其余内容正常完成转码.",
        "corrupt_pkt_video": "视频 {count} 个",
        "corrupt_pkt_audio": "音频 {count} 个",
        "log_delete_skip_same_file": "  已覆盖原文件 (跳过删除): {name}",
        "log_renamed_back_source": "  ✔ {path} (已覆盖原文件名)",
        "log_rename_back_warn": "  [警告] 无法更名为原文件名 ({name}): {err}",
        "log_no_webp_batch": "找不到任何待转码的支持文件.",
        "fps_desc_vfr": "自动沿用原文件延迟 VFR (备用 {fps} FPS)",
        "fps_desc_cfr": "{fps} FPS (CFR)",
        "log_hw_fallback": "  [提示] {encoder} 无法编码此文件 ({err}), 自动改用 CPU 编码.",
        "log_ffmpeg_args_note": " | 自定义参数: {args}",
        "log_encoder_effective": "  -> 实际编码参数: {codec} | {params}",
        "log_encoder_ignored_opts": "  [警告] 编码器 ({codec}) 未应用／忽略以下参数: {ignored}",
        "log_batch_start": "▶ 开始转码 ({total} 个) | {encoder} ({preset}) | 并行 {workers} | {fps_desc} | {size_desc}{ffmpeg_note}\n  删原文件: {del_status} | 预览: {prev_status}",
        "log_processing_file": "[{idx}/{total}] ▶ {name}",
        "log_missing_source": "  [错误] 找不到源文件: {path}",
        "log_aborted_file": "  ⏹ 已中断并清除: {name}",
        "log_done_file": "  ✔ {path}",
        "log_avg_fps_note": " | 均 {fps} FPS",
        "log_deleted_source": "  🗑 已删除原文件: {name}",
        "log_deleted_source_recycle": "  🗑 已移至回收站: {name}",
        "log_deleted_source_virtual": "  🗑 虚拟磁盘({reason})已删除: {name}",
        "log_delete_warn": "  [警告] 无法删除原文件 ({name}): {err}",
        "log_convert_err": "  [错误] 转码失败: {err}",
        "log_skipped_exists": "  ⏭ 已跳过 (目标已存在): {name}",
        "log_renamed_output": "  改存为: {name}",
        "log_overwrite_mp4_target": "  将覆盖目标 (保留原文件): {name}",
        "log_batch_aborted": "\n转码已中断! 已完成 {success} / {total} 个文件.",
        "log_batch_aborted_skip": "\n转码已中断! 成功 {success} / 跳过 {skipped} / 共 {total} 个文件.",
        "log_batch_finished": "\n全部处理完成! 成功 {success} / {total} 个文件 (总耗时: {elapsed}).",
        "log_batch_finished_skip": "\n全部处理完成! 成功 {success} / 跳过 {skipped} / 共 {total} 个文件 (总耗时: {elapsed}).",
        "log_batch_output_summary": "此批次产出文件数: {output} (总完成转码 {success} - 已删除 {deleted} + 合并文件 {merged}).",
        "log_merge_group_set": "  [合并设置] 已将 {count} 个文件链接为合并分组 -> {name}",
        "log_merge_group_updated": "  [合并设置] 已更新合并设置 -> {name}",
        "log_merge_group_removed": "  [取消合并] 已解除 {count} 个合并分组.",
        "log_merge_group_dissolved": "  [提示] 因文件顺序变更或移除, 已自动解除 {count} 个合并分组.",
        "log_merge_start": "  [开始合并] 依序合并 {count} 个文件 -> {name}...",
        "log_merge_reencode": "  [提示] 源编码参数不一致, 自动改用重新编码合并: {name}",
        "log_merge_done": "  ✔ 合并完成: {path}",
        "log_merge_deleted_parts": "  -> 已删除 {count} 个合并来源单文件 MP4.",
        "log_merge_skipped_exists": "  -> 合并已跳过 (目标文件已存在): {name}",
        "log_merge_renamed_output": "  -> 合并目标文件已存在, 改存为: {name}",
        "log_merge_skipped_failed": "  [警告] 合并分组 ({name}) 因部分文件未完成转码, 已跳过合并.",
        "log_merge_failed": "  [错误] 合并失败 ({name}): {err}",
        "log_merge_drag_added": "  [合并调整] 已将 {count} 个文件加入合并分组 -> {name}",
        "log_merge_drag_removed": "  [合并调整] 已将 {count} 个文件移出合并分组.",
        "log_merge_drag_incompatible": "  [提示] 无法加入合并分组: 所选文件分辨率与分组 ({w}x{h}) 不一致或无法识别.",
        "btn_preferences": "⚙ 偏好设置",
        "dlg_pref_title": "偏好设置",
        "lbl_pref_delete_mode": "删除原文件偏好:",
        "pref_delete_direct": "直接删除",
        "pref_delete_recycle": "回收站",
        "pref_delete_hint": "(选择回收站时，虚拟磁盘上的原文件仍会直接永久删除)",
        "lbl_pref_file_sort": "新增文件排序方式:",
        "pref_sort_none": "不排序",
        "pref_sort_logical": "逻辑排序",
        "pref_sort_natural": "自然排序",
        "lbl_pref_completion_notify": "完成转码后:",
        "pref_notify_popup": "弹出消息提示",
        "pref_notify_log": "在记录区显示",
        "chk_pref_show_internal_params": "转码时显示内部参数",
        "dlg_pref_ok": "确定",
        "dlg_pref_cancel": "取消",
        "log_pref_delete_mode": "  [偏好设置] 删除原文件偏好已变更为: {mode}",
        "log_pref_file_sort": "  [偏好设置] 新增文件排序方式已变更为: {mode}",
        "log_pref_completion_notify": "  [偏好设置] 完成转码后通知已变更为: {mode}",
        "log_pref_show_internal": "  [偏好设置] 转码时显示内部参数已{status}",
        "menu_text_cut": "剪切",
        "menu_text_copy": "复制",
        "menu_text_paste": "粘贴",
        "menu_text_delete": "删除",
        "menu_text_select_all": "全选",
        "menu_log_open_file": "▶ 打开文件",
        "menu_log_copy_path": "📋 复制完整路径",
        "menu_log_clear": "🧹 清空记录",
        "msg_open_file_err": "无法打开文件:\n{err}",
        "preview_waking_drive": "磁盘唤醒中，请稍候... ({drive})",
        "log_waking_drive": "  [提示] 磁盘 ({drive}) 正在唤醒中，等待就绪后继续读取...",
        "log_drive_wake_timeout": "  [警告] 磁盘 ({drive}) 唤醒超时或当前无法访问: {path}",
        "btn_stop_scheduled": "中断 (排程中)",
        "queue_stop_divider": "⏹ 中断 (Stop)",
        "btn_stop_now": "立即中断",
        "btn_stop_after_current": "当前转码后中断",
        "btn_cancel_stop_after": "取消排程中断 (继续转码)",
        "log_stop_after_current": "  [排程中断] 已插入中断 (Stop) 分隔线，将于当前 {count} 个转码任务完成后中断...",
        "log_stop_after_current_cancelled": "  [取消排程中断] 已移除中断 (Stop) 分隔线，继续转码后续队列.",
        "log_batch_stopped_after_current": "\n已在当前转码任务完成后中断! 成功 {success} / {total} 个文件 (总耗时: {elapsed}).",
        "log_batch_stopped_after_current_skip": "\n已在当前转码任务完成后中断! 成功 {success} / 跳过 {skipped} / 共 {total} 个文件 (总耗时: {elapsed}).",
        "menu_remove_stop_divider": "✖ 移除中断 (Stop) 分隔线",
        "log_stop_divider_moved": "  [中断线调整] 已将中断 (Stop) 分隔线移至 \"{name}\" 之后.",
        "log_stop_divider_removed": "  [移除中断线] 已移除中断 (Stop) 分隔线.",
        "log_start_with_stop_divider": "  [排程中断] 按列表中的中断 (Stop) 分隔线，将于 \"{name}\" 转码完成后中断.",
    },
    "en": {
        "app_title": "WebP2MP4 {version}",
        "preset_ultrafast": "Ultra Fast (ultrafast)",
        "preset_veryfast": "Very Fast (veryfast)",
        "preset_fast": "Fast (fast)",
        "preset_medium": "Balanced (medium)",
        "preset_slow": "High Comp. (slow)",
        "preset_veryslow": "Highest Comp. (veryslow)",
        "frame_queue": "File Queue",
        "frame_queue_count": "File Queue ({total}{suffix})",
        "frame_queue_done": "File Queue (Done {done} / {total}{suffix})",
        "frame_queue_scanning": "File Queue (Scanning...)",
        "frame_queue_reading": "File Queue (Reading info...)",
        "queue_append_scanning": ", scanning...",
        "frame_preview": "Live Animation Preview",
        "lbl_target_path": "Target Path:",
        "btn_browse": "Browse...",
        "lbl_output_fps": "Output FPS:",
        "chk_same_fps": "Same as source",
        "chk_auto_crop": "Auto Crop",
        "tip_auto_crop": "Automatically detect and crop top/bottom/left/right black bars on MP4 & WebM videos",
        "btn_start": "Start",
        "btn_pause": "Pause",
        "btn_resume": "Resume",
        "btn_stop": "Stop",
        "lbl_encoder": "Encoder:",
        "lbl_preset": "Speed:",
        "lbl_concurrency": "Parallel:",
        "chk_avg_bitrate": "Avg bitrate",
        "lbl_ffmpeg_args": "Custom Args:",
        "tip_ffmpeg_args": "Custom FFmpeg encoder options (leave blank for default), e.g.:\n-crf 22 -g 60\n-x265-params crf=22:aq-mode=2\n-cq 24 -spatial-aq 1",
        "lbl_audio": "Audio:",
        "audio_copy": "Keep Original",
        "audio_aac": "Re-encode AAC",
        "audio_mute": "Mute (No Audio)",
        "lbl_audio_bitrate": "Bitrate:",
        "lbl_scale": "Output Scale:",
        "chk_target_res": "Target Res:",
        "chk_keep_aspect": "Keep Aspect",
        "size_desc_scale": "scale {scale}%",
        "size_desc_target": "target {label}",
        "size_desc_target_keep": "target {label} (keep aspect)",
        "chk_delete": "Delete source after conversion",
        "lbl_conflict": "If exists:",
        "conflict_overwrite": "Overwrite",
        "conflict_rename": "Append (number)",
        "conflict_skip": "Skip",
        "status_skipped_tag": "[Skipped] ",
        "chk_preview": "Live preview (latest frame)",
        "lbl_language": "Language:",
        "chk_exact_preview": "↳ Match output resolution (auto-resize window)",
        "chk_upscale_preview": "↳ Allow upscale",
        "lbl_file_prog": "Current File:",
        "lbl_overall_prog": "Overall:",
        "prog_eta_fmt": "{pct}% | ETA {eta}",
        "prog_initializing": "Initializing...",
        "prog_avg_fps_short": "Avg ",
        "prog_done_elapsed_fmt": "100% | Elapsed {elapsed}",
        "btn_save_queue": "💾 Save List",
        "btn_load_queue": "📂 Load List",
        "btn_clear_done": "✔ Clear Done",
        "btn_remove_selected": "🗑 Remove",
        "btn_merge_selected": "🔗 Merge",
        "btn_unmerge_selected": "✖ Unmerge",
        "merge_badge": "Merge",
        "merge_badge_running": "Merging",
        "merge_badge_done": "✔Done",
        "merge_badge_failed": "✖Err",
        "merge_badge_skipped": "⏭Skip",
        "menu_open_folder": "📂 Open Containing Folder",
        "menu_copy_paths": "📋 Copy File Path(s)",
        "menu_move_top": "⬆ Move to Top of Pending",
        "menu_move_bottom": "⬇ Move to Bottom",
        "menu_select_all": "☑ Select All (Ctrl+A)",
        "menu_clear_sel": "⬜ Clear Selection",
        "menu_reset_pending": "🔄 Reset to Pending",
        "menu_merge_selected": "🔗 Merge Selected...",
        "menu_edit_merge": "✏ Edit Merge Settings...",
        "menu_unmerge": "✖ Unmerge",
        "menu_remove_sel": "🗑 Remove Selected (Delete)",
        "menu_clear_done": "✔ Clear Done",
        "menu_save_queue": "💾 Save List...",
        "menu_load_queue": "📂 Load List...",
        "dlg_title_info": "Info",
        "dlg_title_error": "Error",
        "dlg_title_done": "Done",
        "dlg_save_queue": "Save File List",
        "dlg_load_queue": "Load File List",
        "dlg_merge_title": "Merge Files Settings",
        "dlg_merge_summary": "Merge these {count} files in order (Resolution: {w}x{h}):",
        "dlg_merge_dir": "Output Folder:",
        "dlg_merge_filename": "Merged Name:",
        "dlg_merge_auto_name": "Auto Name",
        "dlg_merge_delete_parts": "Delete individual MP4 files after merging",
        "dlg_merge_ok": "OK",
        "dlg_merge_cancel": "Cancel",
        "dlg_merge_unmerge": "Unmerge",
        "dlg_merge_err_empty": "Please enter a valid filename.",
        "dlg_merge_err_invalid": "Filename cannot contain invalid characters (< > : \" / \\ | ? *).",
        "dlg_merge_warn_exists": "Note: Target file exists; will follow conflict policy ({policy}).",
        "dlg_merge_warn_member": "Note: Matches a part MP4 name; will follow conflict policy ({policy}).",
        "dlg_merge_warn_other_group": "Note: Matches another merge group; will follow conflict policy ({policy}).",
        "dlg_merge_ok_path": "Output: {path}",
        "merge_tip_fmt": "Merged output: {name} ({count} files)",
        "filetype_json": "Queue File (*.json)",
        "filetype_all": "All Files (*.*)",
        "msg_not_found_path": "File or folder not found:\n{target}",
        "msg_open_folder_err": "Failed to open folder:\n{err}",
        "msg_queue_empty_save": "The file queue is empty. Nothing to save.",
        "msg_save_queue_err": "Failed to save list:\n{err}",
        "msg_invalid_queue_fmt": "Invalid queue file format.",
        "msg_no_existing_files": "No existing files found in the list{miss_note}.",
        "msg_load_queue_err": "Failed to load list:\n{err}",
        "msg_queue_empty_start": "The file queue is empty. Please choose a path or drag and drop supported media files/folders.",
        "msg_all_done_reconvert": "All files in the list are already converted. Convert all again?",
        "msg_invalid_fps": "Output FPS must be a positive integer (e.g. 24, 30, 60).",
        "msg_invalid_bitrate": "Avg bitrate must be an integer between 1 and 1000000 (unit: k, e.g. 1500, 2000).",
        "msg_invalid_audio_bitrate": "Audio bitrate must be an integer between 32 and 512 (unit: kbps, e.g. 128, 192).",
        "msg_invalid_ffmpeg_args": "Invalid custom FFmpeg parameters ({err}).\nUse standard syntax such as: -crf 22 -g 60 or crf=22",
        "msg_mp4_overwrite_h265_notice": "The queue contains {count} MP4 file(s) with \"Overwrite\" selected and \"Delete source after conversion\" unchecked.\nTo protect source files: first conversion appends _h265, and any existing _h265 output file will be overwritten.{h265_note}\n\nContinue conversion?",
        "msg_mp4_overwrite_already_h265_note": "\n({h265_count} file(s) already end with _h265 and will output with _re instead, overwriting any existing _re output while keeping the source file safe.)",
        "msg_batch_done": "Batch conversion finished!\nSucceeded: {success} / {total}\nElapsed: {elapsed}",
        "msg_batch_done_skip": "Batch conversion finished!\nSucceeded: {success} / Skipped: {skipped} / Total: {total}\nElapsed: {elapsed}",
        "msg_batch_output_summary": "Batch output files: {output} (Converted {success} - Deleted {deleted} + Merged {merged})",
        "dir_dropped_files": "[Dropped {count} media files]",
        "dir_queue_total": "[{count} media files in queue]",
        "dir_autoload": "[Auto-restored unfinished list: {count} files]",
        "dir_loaded_queue": "[Loaded list: {name} ({count} files)]",
        "meta_read_error": "Failed to read file info",
        "meta_unknown_res": "Unknown res",
        "meta_static": "Static",
        "meta_zero_over_half": ">50% 0ms({zero}/{total})",
        "meta_fixed_frames": " (fix {count})",
        "meta_no_info": "(No cached info)",
        "proc_fps_fmt": "Speed: {fps} FPS",
        "proc_fps_idle": "Speed: -- FPS",
        "preview_idle": "No active preview",
        "preview_loading": "Loading preview...",
        "preview_disabled": "Preview disabled",
        "preview_parallel_disabled": "Parallel conversion (preview disabled)",
        "preview_error": "Unable to preview selected file",
        "preview_short": "Preview",
        "preview_fps_capped": "{fps} (cap {cap})",
        "preview_info_line": "{name}\nFrame: {frame}/{total} | Preview: {w}x{h} | {fps}",
        "preview_info_line_conv": "{name}\nFrame: {frame}/{total} | Preview: {w}x{h}",
        "preview_waiting": "Waiting for frame... | {fps}",
        "preview_waiting_conv": "Waiting for frame...",
        "preview_off_sub": "Preview off | {fps}",
        "preview_off_conv": "Preview off",
        "state_on": "ON",
        "state_off": "OFF",
        "log_copied_paths": "  [Copy Path] Copied {count} file path(s) to clipboard.",
        "log_cannot_move_locked": "  [Info] Selected item(s) are processing or completed and cannot be moved.",
        "log_reset_pending": "  [Reset] Reset {count} item(s) to pending.",
        "log_cannot_drag_locked": "  [Info] Processing or completed items cannot be reordered.",
        "log_cannot_reorder_started": "  [Info] Selected item(s) already started or finished and cannot be reordered.",
        "log_reorder_skip_note": " (processing/done items kept pinned)",
        "log_reordered": "  [Reorder] Moved {count} pending item(s){skip_note}",
        "log_cannot_remove_processing": "  [Info] Item(s) currently converting cannot be removed.",
        "log_remove_skip_processing_note": " (kept currently converting item(s))",
        "log_removed_during_run": "  [Queue Removed] Removed {count} item(s) from list{skip_note}",
        "log_saved_queue": "  ✔ Saved list ({count}): {path}",
        "log_miss_note_paren": " ({count} missing)",
        "log_loaded_queue": "  ✔ Loaded list ({count}{miss_note}): {path}",
        "log_miss_note_comma": ", skipped {count} missing file(s)",
        "log_autoload_done": "[Auto-restore] Loaded previous unfinished list ({count} file(s){miss_note}).",
        "log_drop_dups_only": "  [Info] All {count} dropped file(s) are already in the list.",
        "log_drop_no_webp": "  [Info] No new supported files (WebP/GIF/APNG/MP4/WebM) found in dropped items.",
        "log_dup_note": " (skipped {count} duplicate(s))",
        "log_added_to_batch": "  [Queue Added] Appended {count} file(s) to active batch{dup_note} (batch total: {total})",
        "log_added_after_end": "  [Info] Previous batch ended or stopped. Added {count} file(s) to end of list{dup_note}; click \"Start\" to continue.",
        "log_added_after_done": "  [Files Added] Kept completed items and appended {count} new file(s){dup_note}; click \"Start\" to convert.",
        "log_added_to_queue": "  [Files Added] Appended {count} new file(s) to queue{dup_note} (total: {total})",
        "log_toggle_delete": "  [Setting] Delete source after conversion: {status}",
        "log_toggle_preview": "  [Setting] Live preview: {status}",
        "log_toggle_exact": "  [Setting] Match output resolution & resize window: {status}",
        "log_toggle_upscale": "  [Setting] Allow upscale: {status}",
        "log_paused": "  [Paused] Waiting to resume...",
        "log_resumed": "  [Resumed]",
        "log_stopping": "  [Stopping] Aborting and cleaning up incomplete file...",
        "mode_vfr_fixed": "VFR (~{fps} FPS, replaced {zero} 0ms frame(s) with avg {avg_ms}ms)",
        "mode_vfr": "VFR (~{fps} FPS)",
        "mode_cfr_zero": "CFR {fps} FPS (>50% 0ms frames: {zero}/{total}, using fallback FPS)",
        "mode_cfr_static": "CFR {fps} FPS (static image, using fallback FPS)",
        "mode_cfr": "CFR {fps} FPS",
        "mode_video_src": "Source ({fps} FPS)",
        "log_file_spec": "  {src_w}x{src_h} → {dst_w}x{dst_h} ({size_desc}) | {mode}",
        "log_auto_crop_detected": "  Crop {src_w}x{src_h} → {crop_w}x{crop_h} (T:{top} B:{bottom} L:{left} R:{right})",
        "log_auto_crop_none": "  Crop: no black bars",
        "log_audio_transcode_compat": "  [Info] Source audio ({codec}) is not MP4-compatible; transcoding to AAC {kbps} kbps.",
        "log_audio_sync_gap": "  [A/V Sync] Detected {gap_ms}ms audio gap at {ts}s; inserted silence for VFR sync.",
        "log_audio_sync_trim": "  [A/V Sync] Audio exceeded video by {drift_ms}ms; trimmed tail for sync.",
        "log_skipped_corrupt_packets": "  [Info] Skipped corrupt source packet(s) ({detail}) and completed conversion.",
        "corrupt_pkt_video": "video: {count}",
        "corrupt_pkt_audio": "audio: {count}",
        "log_delete_skip_same_file": "  Replaced source (skip delete): {name}",
        "log_renamed_back_source": "  ✔ {path} (replaced source)",
        "log_rename_back_warn": "  [Warning] Rename failed ({name}): {err}",
        "log_no_webp_batch": "No pending media files found.",
        "fps_desc_vfr": "Source VFR (fallback {fps} FPS)",
        "fps_desc_cfr": "{fps} FPS (CFR)",
        "log_hw_fallback": "  [Info] {encoder} failed for this file ({err}), falling back to CPU.",
        "log_ffmpeg_args_note": " | Custom args: {args}",
        "log_encoder_effective": "  -> Effective encoder args: {codec} | {params}",
        "log_encoder_ignored_opts": "  [Warning] Encoder ({codec}) ignored unrecognized option(s): {ignored}",
        "log_batch_start": "▶ Start ({total} files) | {encoder} ({preset}) | x{workers} | {fps_desc} | {size_desc}{ffmpeg_note}\n  Delete src: {del_status} | Preview: {prev_status}",
        "log_processing_file": "[{idx}/{total}] ▶ {name}",
        "log_missing_source": "  [Error] Missing source: {path}",
        "log_aborted_file": "  ⏹ Aborted: {name}",
        "log_done_file": "  ✔ {path}",
        "log_avg_fps_note": " | Avg {fps} FPS",
        "log_deleted_source": "  🗑 Deleted source: {name}",
        "log_deleted_source_recycle": "  🗑 Recycled source: {name}",
        "log_deleted_source_virtual": "  🗑 Virtual({reason}) deleted: {name}",
        "log_delete_warn": "  [Warning] Could not delete source ({name}): {err}",
        "log_convert_err": "  [Error] Conversion failed: {err}",
        "log_skipped_exists": "  ⏭ Skipped (exists): {name}",
        "log_renamed_output": "  Save as: {name}",
        "log_overwrite_mp4_target": "  Overwrite target (source kept): {name}",
        "log_batch_aborted": "\nConversion aborted! Completed {success} / {total} file(s).",
        "log_batch_aborted_skip": "\nConversion aborted! Succeeded: {success} / Skipped: {skipped} / Total: {total}.",
        "log_batch_finished": "\nAll done! Succeeded: {success} / {total} file(s) (Elapsed: {elapsed}).",
        "log_batch_finished_skip": "\nAll done! Succeeded: {success} / Skipped: {skipped} / Total: {total} (Elapsed: {elapsed}).",
        "log_batch_output_summary": "Batch output files: {output} (Converted {success} - Deleted {deleted} + Merged {merged}).",
        "log_merge_group_set": "  [Merge] Linked {count} file(s) as merge group -> {name}",
        "log_merge_group_updated": "  [Merge] Updated merge settings -> {name}",
        "log_merge_group_removed": "  [Unmerge] Removed {count} merge group(s).",
        "log_merge_group_dissolved": "  [Info] Auto-unmerged {count} group(s) due to item change or removal.",
        "log_merge_start": "  [Merging] Merging {count} file(s) in order -> {name}...",
        "log_merge_reencode": "  [Info] Codec parameters differ, falling back to re-encode merge: {name}",
        "log_merge_done": "  ✔ Merged: {path}",
        "log_merge_deleted_parts": "  -> Deleted {count} intermediate part MP4 file(s).",
        "log_merge_skipped_exists": "  -> Merge skipped (target already exists): {name}",
        "log_merge_renamed_output": "  -> Merge target exists, saving as: {name}",
        "log_merge_skipped_failed": "  [Warning] Merge group ({name}) skipped because some files did not finish.",
        "log_merge_failed": "  [Error] Merge failed ({name}): {err}",
        "log_merge_drag_added": "  [Merge] Added {count} file(s) to merge group -> {name}",
        "log_merge_drag_removed": "  [Merge] Removed {count} file(s) from merge group.",
        "log_merge_drag_incompatible": "  [Info] Cannot add to merge group: resolution does not match group ({w}x{h}).",
        "btn_preferences": "⚙ Preferences",
        "dlg_pref_title": "Preferences",
        "lbl_pref_delete_mode": "Delete source preference:",
        "pref_delete_direct": "Delete permanently",
        "pref_delete_recycle": "Recycle Bin",
        "pref_delete_hint": "(Files on virtual drives are still deleted permanently when Recycle Bin is selected)",
        "lbl_pref_file_sort": "Added files sort order:",
        "pref_sort_none": "No sorting",
        "pref_sort_logical": "Logical sort",
        "pref_sort_natural": "Natural sort",
        "lbl_pref_completion_notify": "After conversion:",
        "pref_notify_popup": "Show popup message",
        "pref_notify_log": "Show in log area",
        "chk_pref_show_internal_params": "Show internal parameters during conversion",
        "dlg_pref_ok": "OK",
        "dlg_pref_cancel": "Cancel",
        "log_pref_delete_mode": "  [Preferences] Delete source preference changed to: {mode}",
        "log_pref_file_sort": "  [Preferences] Added files sort order changed to: {mode}",
        "log_pref_completion_notify": "  [Preferences] Completion notice changed to: {mode}",
        "log_pref_show_internal": "  [Preferences] Show internal parameters: {status}",
        "menu_text_cut": "Cut",
        "menu_text_copy": "Copy",
        "menu_text_paste": "Paste",
        "menu_text_delete": "Delete",
        "menu_text_select_all": "Select All",
        "menu_log_open_file": "▶ Open File",
        "menu_log_copy_path": "📋 Copy Full Path",
        "menu_log_clear": "🧹 Clear Log",
        "msg_open_file_err": "Failed to open file:\n{err}",
        "preview_waking_drive": "Waking up drive ({drive}), please wait...",
        "log_waking_drive": "  [Info] Drive ({drive}) is waking up; waiting for it to become ready...",
        "log_drive_wake_timeout": "  [Warning] Timed out waiting for drive ({drive}) to wake up: {path}",
        "btn_stop_scheduled": "Stop (Queued)",
        "queue_stop_divider": "⏹ Stop",
        "btn_stop_now": "Stop Immediately",
        "btn_stop_after_current": "Stop After Current",
        "btn_cancel_stop_after": "Cancel Stop (Continue)",
        "log_stop_after_current": "  [Stop Scheduled] Inserted Stop divider; will stop after the current {count} conversion(s) finish...",
        "log_stop_after_current_cancelled": "  [Stop Cancelled] Removed Stop divider; continuing remaining queue.",
        "log_batch_stopped_after_current": "\nStopped after current conversion(s) finished! Succeeded: {success} / {total} file(s) (Elapsed: {elapsed}).",
        "log_batch_stopped_after_current_skip": "\nStopped after current conversion(s) finished! Succeeded: {success} / Skipped: {skipped} / Total: {total} (Elapsed: {elapsed}).",
        "menu_remove_stop_divider": "✖ Remove Stop Divider",
        "log_stop_divider_moved": "  [Stop Divider] Moved Stop divider to after \"{name}\".",
        "log_stop_divider_removed": "  [Stop Divider] Removed Stop divider.",
        "log_start_with_stop_divider": "  [Stop Scheduled] Will stop after \"{name}\" based on queue Stop divider.",
    },
    "ja": {
        "app_title": "WebP2MP4 {version}",
        "preset_ultrafast": "最速 (ultrafast)",
        "preset_veryfast": "超高速 (veryfast)",
        "preset_fast": "高速 (fast)",
        "preset_medium": "バランス (medium)",
        "preset_slow": "高圧縮 (slow)",
        "preset_veryslow": "最高圧縮 (veryslow)",
        "frame_queue": "変換リスト",
        "frame_queue_count": "変換リスト ({total}{suffix})",
        "frame_queue_done": "変換リスト (完了 {done} / {total}{suffix})",
        "frame_queue_scanning": "変換リスト (スキャン中...)",
        "frame_queue_reading": "変換リスト (情報読込中...)",
        "queue_append_scanning": ", 追加スキャン中...",
        "frame_preview": "リアルタイムプレビュー",
        "lbl_target_path": "対象パス:",
        "btn_browse": "参照...",
        "lbl_output_fps": "出力 FPS:",
        "chk_same_fps": "元と同じ",
        "chk_auto_crop": "自動トリミング",
        "tip_auto_crop": "MP4 / WebM 動画の上下左右の黒帯を自動検出してトリミングします（動画ファイルのみ）",
        "btn_start": "開始",
        "btn_pause": "一時停止",
        "btn_resume": "再開",
        "btn_stop": "中止",
        "lbl_encoder": "エンコーダ:",
        "lbl_preset": "変換速度:",
        "lbl_concurrency": "同時変換:",
        "chk_avg_bitrate": "平均bitrate",
        "lbl_ffmpeg_args": "カスタム引数:",
        "tip_ffmpeg_args": "カスタム FFmpeg エンコーダ引数（空欄で既定値）、例：\n-crf 22 -g 60\n-x265-params crf=22:aq-mode=2\n-cq 24 -spatial-aq 1",
        "lbl_audio": "音声:",
        "audio_copy": "元の音声を保持",
        "audio_aac": "AAC 再エンコード",
        "audio_mute": "音声なし",
        "lbl_audio_bitrate": "音声レート:",
        "lbl_scale": "出力比率:",
        "chk_target_res": "目標解像度:",
        "chk_keep_aspect": "元比率を維持",
        "size_desc_scale": "比率 {scale}%",
        "size_desc_target": "目標解像度 {label}",
        "size_desc_target_keep": "目標解像度 {label} (元比率維持)",
        "chk_delete": "完了後に元ファイルを削除",
        "lbl_conflict": "既存ファイル:",
        "conflict_overwrite": "上書き",
        "conflict_rename": "連番(数字)を追加",
        "conflict_skip": "スキップ",
        "status_skipped_tag": "[スキップ] ",
        "chk_preview": "リアルタイムプレビュー (最新フレーム)",
        "lbl_language": "言語:",
        "chk_exact_preview": "↳ 出力解像度で固定表示 (ウィンドウ自動調整)",
        "chk_upscale_preview": "↳ 拡大を許可",
        "lbl_file_prog": "現在ファイル:",
        "lbl_overall_prog": "全体の進捗:",
        "prog_eta_fmt": "{pct}% | 残り約 {eta}",
        "prog_initializing": "初期化中...",
        "prog_avg_fps_short": "平均",
        "prog_done_elapsed_fmt": "100% | 所要時間 {elapsed}",
        "btn_save_queue": "💾 リスト保存",
        "btn_load_queue": "📂 リスト読込",
        "btn_clear_done": "✔ 完了を消去",
        "btn_remove_selected": "🗑 選択を削除",
        "btn_merge_selected": "🔗 結合",
        "btn_unmerge_selected": "✖ 結合を解除",
        "merge_badge": "結合",
        "merge_badge_running": "結合中",
        "merge_badge_done": "✔結合",
        "merge_badge_failed": "✖失敗",
        "merge_badge_skipped": "⏭スキップ",
        "menu_open_folder": "📂 保存先フォルダを開く",
        "menu_copy_paths": "📋 ファイルパスをコピー",
        "menu_move_top": "⬆ 待機リストの先頭へ",
        "menu_move_bottom": "⬇ リストの最後へ",
        "menu_select_all": "☑ すべて選択 (Ctrl+A)",
        "menu_clear_sel": "⬜ 選択を解除",
        "menu_reset_pending": "🔄 待機状態にリセット",
        "menu_merge_selected": "🔗 選択ファイルを結合...",
        "menu_edit_merge": "✏ 結合設定を編集...",
        "menu_unmerge": "✖ 結合を解除",
        "menu_remove_sel": "🗑 選択を削除 (Delete)",
        "menu_clear_done": "✔ 完了を消去",
        "menu_save_queue": "💾 リストを保存...",
        "menu_load_queue": "📂 リストを読込...",
        "dlg_title_info": "情報",
        "dlg_title_error": "エラー",
        "dlg_title_done": "完了",
        "dlg_save_queue": "ファイルリストを保存",
        "dlg_load_queue": "ファイルリストを読み込む",
        "dlg_merge_title": "ファイル結合設定",
        "dlg_merge_summary": "以下の {count} 件を順番に結合します (解像度: {w}x{h}):",
        "dlg_merge_dir": "出力フォルダ:",
        "dlg_merge_filename": "結合ファイル名:",
        "dlg_merge_auto_name": "自動命名",
        "dlg_merge_delete_parts": "結合完了後に個別の単体 MP4 を削除",
        "dlg_merge_ok": "OK",
        "dlg_merge_cancel": "キャンセル",
        "dlg_merge_unmerge": "結合を解除",
        "dlg_merge_err_empty": "有効なファイル名を入力してください.",
        "dlg_merge_err_invalid": "ファイル名に使用できない文字が含まれています (< > : \" / \\ | ? *).",
        "dlg_merge_warn_exists": "注意: 出力先に同名ファイルが存在します ({policy} 設定を適用).",
        "dlg_merge_warn_member": "注意: 単体出力 MP4 と同名です ({policy} 設定を適用).",
        "dlg_merge_warn_other_group": "注意: 他の結合グループと同名です ({policy} 設定を適用).",
        "dlg_merge_ok_path": "出力先: {path}",
        "merge_tip_fmt": "結合出力: {name} ({count} 件)",
        "filetype_json": "リストファイル (*.json)",
        "filetype_all": "すべてのファイル (*.*)",
        "msg_not_found_path": "ファイルまたはフォルダが見つかりません:\n{target}",
        "msg_open_folder_err": "フォルダを開けませんでした:\n{err}",
        "msg_queue_empty_save": "リストが空のため保存できる項目がありません.",
        "msg_save_queue_err": "リストの保存に失敗しました:\n{err}",
        "msg_invalid_queue_fmt": "リストファイルの形式が無効です.",
        "msg_no_existing_files": "リスト内に存在するファイルがありません{miss_note}.",
        "msg_load_queue_err": "リストの読み込みに失敗しました:\n{err}",
        "msg_queue_empty_start": "変換リストが空です. パスを選択するか対応ファイル/フォルダをドロップしてください.",
        "msg_all_done_reconvert": "リスト内のすべてのファイルは変換済みです. すべて再変換しますか?",
        "msg_invalid_fps": "出力 FPS には正の整数を入力してください (例: 24, 30, 60).",
        "msg_invalid_bitrate": "平均bitrate は 1 ~ 1000000 の正の整数を入力してください (単位: k, 例: 1500, 2000).",
        "msg_invalid_audio_bitrate": "音声レートは 32 ~ 512 の正の整数を入力してください (単位: kbps, 例: 128, 192).",
        "msg_invalid_ffmpeg_args": "カスタム FFmpeg 引数の形式が正しくありません ({err})。\n例: -crf 22 -g 60 または crf=22",
        "msg_mp4_overwrite_h265_notice": "リストに {count} 件の MP4 ファイルが含まれていますが, \"上書き\"のみ選択され\"完了後に元ファイルを削除\"がオフです.\n元ファイル保護のため, 初回変換時は _h265 を付加し, 既存の _h265 出力ファイルがある場合はその出力ファイルを上書きします.{h265_note}\n\nこのまま変換を開始しますか?",
        "msg_mp4_overwrite_already_h265_note": "\n(うち {h265_count} 件は既に _h265 で終わるため _re を付加して出力し, 既存の _re ファイルがあれば上書きして元ファイルを保護します.)",
        "msg_batch_done": "一括変換が完了しました!\n成功: {success} / {total}\n所要時間: {elapsed}",
        "msg_batch_done_skip": "一括変換が完了しました!\n成功: {success} / スキップ: {skipped} / 計 {total} 件\n所要時間: {elapsed}",
        "msg_batch_output_summary": "出力ファイル数: {output} (変換完了 {success} - 削除済 {deleted} + 結合済 {merged})",
        "dir_dropped_files": "[{count} 件のメディアをドロップ]",
        "dir_queue_total": "[リスト計 {count} 件のメディア]",
        "dir_autoload": "[前回の未完了リストを自動復元: {count} 件]",
        "dir_loaded_queue": "[リスト読込済: {name} ({count} 件)]",
        "meta_read_error": "ファイル情報を読めません",
        "meta_unknown_res": "解像度不明",
        "meta_static": "静止画",
        "meta_zero_over_half": "0ms過半({zero}/{total})",
        "meta_fixed_frames": " (補{count}F)",
        "meta_no_info": "(事前情報なし)",
        "proc_fps_fmt": "処理: {fps} FPS",
        "proc_fps_idle": "処理: -- FPS",
        "preview_idle": "プレビューなし",
        "preview_loading": "プレビュー読込中...",
        "preview_disabled": "プレビュー無効",
        "preview_parallel_disabled": "同時変換中 (プレビュー無効)",
        "preview_error": "選択ファイルをプレビューできません",
        "preview_short": "プレビュー",
        "preview_fps_capped": "{fps} (上限 {cap})",
        "preview_info_line": "{name}\nフレーム: {frame}/{total} | プレビュー: {w}x{h} | {fps}",
        "preview_info_line_conv": "{name}\nフレーム: {frame}/{total} | プレビュー: {w}x{h}",
        "preview_waiting": "フレーム待機中... | {fps}",
        "preview_waiting_conv": "フレーム待機中...",
        "preview_off_sub": "プレビュー無効 | {fps}",
        "preview_off_conv": "プレビュー無効",
        "state_on": "オン",
        "state_off": "オフ",
        "log_copied_paths": "  [パスコピー] {count} 件のファイルパスをクリップボードにコピーしました.",
        "log_cannot_move_locked": "  [情報] 変換中または完了済みの項目は移動できません.",
        "log_reset_pending": "  [状態リセット] {count} 件を待機状態に戻しました.",
        "log_cannot_drag_locked": "  [情報] 変換中または完了済みの項目はドラッグ並び替えできません.",
        "log_cannot_reorder_started": "  [情報] 選択項目は変換開始済みまたは完了済みのため並び替えできません.",
        "log_reorder_skip_note": " (変換中/完了済みの項目は固定)",
        "log_reordered": "  [並び替え] 待機中の {count} 件の順番を変更しました{skip_note}",
        "log_cannot_remove_processing": "  [情報] 変換中の項目は削除できません.",
        "log_remove_skip_processing_note": " (変換中の項目は保持)",
        "log_removed_during_run": "  [リスト削除] リストから {count} 件を削除しました{skip_note}",
        "log_saved_queue": "  ✔ リスト保存 ({count} 件): {path}",
        "log_miss_note_paren": " (不在 {count} 件)",
        "log_loaded_queue": "  ✔ リスト読込 ({count} 件{miss_note}): {path}",
        "log_miss_note_comma": ", 存在しない {count} 件をスキップ",
        "log_autoload_done": "[自動復元] 前回の未完了リストを読み込みました (計 {count} 件{miss_note}).",
        "log_drop_dups_only": "  [情報] ドロップされた {count} 件は既にリストにあります.",
        "log_drop_no_webp": "  [情報] 追加できる対応ファイル (WebP/GIF/APNG/MP4/WebM) がありません.",
        "log_dup_note": " (重複 {count} 件をスキップ)",
        "log_added_to_batch": "  [キュー追加] {count} 件を変換キューに追加しました{dup_note} (今回計 {total} 件)",
        "log_added_after_end": "  [情報] 元の変換は終了または中止されました. {count} 件を末尾に追加しました{dup_note}, \"開始\"を押して続行してください.",
        "log_added_after_done": "  [ファイル追加] 完了済みリストを保持し {count} 件を末尾に追加しました{dup_note}, \"開始\"を押して変換してください.",
        "log_added_to_queue": "  [ファイル追加] {count} 件をリスト末尾に追加しました{dup_note} (計 {total} 件)",
        "log_toggle_delete": "  [設定変更] 完了後に元ファイルを削除: {status}",
        "log_toggle_preview": "  [設定変更] リアルタイムプレビュー: {status}",
        "log_toggle_exact": "  [設定変更] 出力解像度固定とウィンドウ調整: {status}",
        "log_toggle_upscale": "  [設定変更] 拡大を許可: {status}",
        "log_paused": "  [一時停止] 再開を待っています...",
        "log_resumed": "  [変換再開]",
        "log_stopping": "  [中止中] 停止して未完了ファイルを削除しています...",
        "mode_vfr_fixed": "VFR (~{fps} FPS, 0ms の {zero} フレームを平均 {avg_ms}ms で補完)",
        "mode_vfr": "VFR (~{fps} FPS)",
        "mode_cfr_zero": "CFR {fps} FPS (0ms フレームが過半数: {zero}/{total}, 指定 FPS を使用)",
        "mode_cfr_static": "CFR {fps} FPS (静止画のため指定 FPS を使用)",
        "mode_cfr": "CFR {fps} FPS",
        "mode_video_src": "元フレームレート維持 ({fps} FPS)",
        "log_file_spec": "  {src_w}x{src_h} → {dst_w}x{dst_h} ({size_desc}) | {mode}",
        "log_auto_crop_detected": "  トリミング {src_w}x{src_h} → {crop_w}x{crop_h} (上:{top} 下:{bottom} 左:{left} 右:{right})",
        "log_auto_crop_none": "  トリミング: 黒帯なし",
        "log_audio_transcode_compat": "  [情報] 元の音声 ({codec}) は MP4 非互換のため AAC {kbps} kbps で再エンコードします.",
        "log_audio_sync_gap": "  [音ズレ補正] {ts}s で {gap_ms}ms の音声欠落を検出し、無音を補完して VFR 同期を維持しました.",
        "log_audio_sync_trim": "  [音ズレ補正] 音声長が映像より {drift_ms}ms 超過したため末尾を調整しました.",
        "log_skipped_corrupt_packets": "  [情報] ソースの破損パケット ({detail}) をスキップして変換を完了しました.",
        "corrupt_pkt_video": "映像 {count} 件",
        "corrupt_pkt_audio": "音声 {count} 件",
        "log_delete_skip_same_file": "  元ファイル上書き (削除スキップ): {name}",
        "log_renamed_back_source": "  ✔ {path} (元ファイル名に置換)",
        "log_rename_back_warn": "  [警告] リネーム失敗 ({name}): {err}",
        "log_no_webp_batch": "変換対象の対応ファイルが見つかりません.",
        "fps_desc_vfr": "元フレーム遅延 VFR (予備 {fps} FPS)",
        "fps_desc_cfr": "{fps} FPS (CFR)",
        "log_hw_fallback": "  [情報] {encoder} でこのファイルをエンコードできませんでした ({err}), CPU に切り替えます.",
        "log_ffmpeg_args_note": " | カスタム引数: {args}",
        "log_encoder_effective": "  -> 実際のエンコード引数: {codec} | {params}",
        "log_encoder_ignored_opts": "  [警告] エンコーダ ({codec}) で無視された引数: {ignored}",
        "log_batch_start": "▶ 変換開始 ({total} 件) | {encoder} ({preset}) | 同時 {workers} | {fps_desc} | {size_desc}{ffmpeg_note}\n  元削除: {del_status} | プレビュー: {prev_status}",
        "log_processing_file": "[{idx}/{total}] ▶ {name}",
        "log_missing_source": "  [エラー] 元ファイル不在: {path}",
        "log_aborted_file": "  ⏹ 中止: {name}",
        "log_done_file": "  ✔ {path}",
        "log_avg_fps_note": " | 平均 {fps} FPS",
        "log_deleted_source": "  🗑 元削除: {name}",
        "log_deleted_source_recycle": "  🗑 ごみ箱へ移動: {name}",
        "log_deleted_source_virtual": "  🗑 仮想ドライブ({reason})削除: {name}",
        "log_delete_warn": "  [警告] 元ファイルを削除できませんでした ({name}): {err}",
        "log_convert_err": "  [エラー] 変換失敗: {err}",
        "log_skipped_exists": "  ⏭ スキップ (既存): {name}",
        "log_renamed_output": "  別名保存: {name}",
        "log_overwrite_mp4_target": "  上書き保存 (元ファイル保護): {name}",
        "log_batch_aborted": "\n変換を中止しました! 完了: {success} / {total} 件.",
        "log_batch_aborted_skip": "\n変換を中止しました! 成功: {success} / スキップ: {skipped} / 計 {total} 件.",
        "log_batch_finished": "\nすべて完了しました! 成功: {success} / {total} 件 (所要時間: {elapsed}).",
        "log_batch_finished_skip": "\nすべて完了しました! 成功: {success} / スキップ: {skipped} / 計 {total} 件 (所要時間: {elapsed}).",
        "log_batch_output_summary": "出力ファイル数: {output} (変換完了 {success} - 削除済 {deleted} + 結合済 {merged}).",
        "log_merge_group_set": "  [結合設定] {count} 件を結合グループに設定しました -> {name}",
        "log_merge_group_updated": "  [結合設定] 結合設定を更新しました -> {name}",
        "log_merge_group_removed": "  [結合解除] {count} 件の結合グループを解除しました.",
        "log_merge_group_dissolved": "  [情報] 並び替えまたは削除により {count} 件の結合グループを自動解除しました.",
        "log_merge_start": "  [結合開始] {count} 件を順番に結合中 -> {name}...",
        "log_merge_reencode": "  [情報] コーデック設定が異なるため再エンコードで結合します: {name}",
        "log_merge_done": "  ✔ 結合完了: {path}",
        "log_merge_deleted_parts": "  -> 結合元の単体 MP4 を {count} 件削除しました.",
        "log_merge_skipped_exists": "  -> 結合をスキップ (出力先が既に存在): {name}",
        "log_merge_renamed_output": "  -> 結合先が存在するため別名保存: {name}",
        "log_merge_skipped_failed": "  [警告] 一部ファイルの変換が未完了のため結合をスキップしました ({name}).",
        "log_merge_failed": "  [エラー] 結合失敗 ({name}): {err}",
        "log_merge_drag_added": "  [結合変更] {count} 件を結合グループに追加しました -> {name}",
        "log_merge_drag_removed": "  [結合変更] {count} 件を結合グループから外しました.",
        "log_merge_drag_incompatible": "  [情報] 結合グループに追加できません: 解像度がグループ ({w}x{h}) と一致しません.",
        "btn_preferences": "⚙ 環境設定",
        "dlg_pref_title": "環境設定",
        "lbl_pref_delete_mode": "元ファイル削除設定:",
        "pref_delete_direct": "直接削除",
        "pref_delete_recycle": "ごみ箱へ移動",
        "pref_delete_hint": "(ごみ箱を選択しても、仮想ドライブ上のファイルは直接削除されます)",
        "lbl_pref_file_sort": "追加ファイルの並び順:",
        "pref_sort_none": "並び替えなし",
        "pref_sort_logical": "論理ソート",
        "pref_sort_natural": "自然順ソート",
        "lbl_pref_completion_notify": "変換完了後:",
        "pref_notify_popup": "メッセージを表示",
        "pref_notify_log": "ログ欄に表示",
        "chk_pref_show_internal_params": "変換時に内部パラメータを表示",
        "dlg_pref_ok": "OK",
        "dlg_pref_cancel": "キャンセル",
        "log_pref_delete_mode": "  [環境設定] 元ファイル削除設定を変更しました: {mode}",
        "log_pref_file_sort": "  [環境設定] 追加ファイルの並び順を変更しました: {mode}",
        "log_pref_completion_notify": "  [環境設定] 変換完了後の通知を変更しました: {mode}",
        "log_pref_show_internal": "  [環境設定] 変換時の内部パラメータ表示: {status}",
        "menu_text_cut": "切り取り",
        "menu_text_copy": "コピー",
        "menu_text_paste": "貼り付け",
        "menu_text_delete": "削除",
        "menu_text_select_all": "すべて選択",
        "menu_log_open_file": "▶ ファイルを開く",
        "menu_log_copy_path": "📋 フルパスをコピー",
        "menu_log_clear": "🧹 ログをクリア",
        "msg_open_file_err": "ファイルを開けませんでした:\n{err}",
        "preview_waking_drive": "ドライブ ({drive}) を起動中、お待ちください...",
        "log_waking_drive": "  [情報] ドライブ ({drive}) がスリープ復帰中です。準備完了まで待機します...",
        "log_drive_wake_timeout": "  [警告] ドライブ ({drive}) の復帰がタイムアウトしたかアクセスできません: {path}",
        "btn_stop_scheduled": "中止 (予約中)",
        "queue_stop_divider": "⏹ 中断 (Stop)",
        "btn_stop_now": "今すぐ中止",
        "btn_stop_after_current": "現在の変換後に中止",
        "btn_cancel_stop_after": "中止予約を解除 (続行)",
        "log_stop_after_current": "  [中止予約] 中断 (Stop) 区切り線を挿入しました。現在の {count} 件の変換完了後に中止します...",
        "log_stop_after_current_cancelled": "  [中止予約解除] 中断 (Stop) 区切り線を削除し、残りの変換を続行します.",
        "log_batch_stopped_after_current": "\n現在の変換完了後に中止しました! 成功: {success} / {total} 件 (所要時間: {elapsed}).",
        "log_batch_stopped_after_current_skip": "\n現在の変換完了後に中止しました! 成功: {success} / スキップ: {skipped} / 計 {total} 件 (所要時間: {elapsed}).",
        "menu_remove_stop_divider": "✖ 中断 (Stop) 区切り線を削除",
        "log_stop_divider_moved": "  [中断位置変更] 中断 (Stop) 区切り線を \"{name}\" の後に移動しました.",
        "log_stop_divider_removed": "  [中断線削除] 中断 (Stop) 区切り線を削除しました.",
        "log_start_with_stop_divider": "  [中止予約] リストの中断 (Stop) 区切り線に従い、\"{name}\" の変換完了後に中止します.",
    },
}

def tr(lang: str, key: str, **kwargs) -> str:
  """依語系代碼取得翻譯文字並格式化參數"""
  table = TRANSLATIONS.get(lang, TRANSLATIONS[DEFAULT_LANGUAGE])
  template = table.get(key) or TRANSLATIONS[DEFAULT_LANGUAGE].get(key, key)
  if kwargs:
    try:
      return template.format(**kwargs)
    except Exception:
      return template
  return template


def detect_system_language() -> str:
  """首次啟動時偵測作業系統介面語系並對應至支援語言"""
  if sys.platform == "win32":
    try:
      lcid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
      if lcid in (0x0404, 0x0C04, 0x1404):
        return "zh_TW"
      if lcid in (0x0804, 0x1004):
        return "zh_CN"
      if lcid == 0x0411 or (lcid & 0x3FF) == 0x11:
        return "ja"
      if (lcid & 0x3FF) == 0x09:
        return "en"
    except Exception:
      pass

  try:
    loc = locale.getlocale()[0] or ""
  except Exception:
    loc = ""
  loc_l = loc.lower().replace("-", "_")
  if loc_l.startswith(("zh_tw", "zh_hk", "zh_mo")) or "traditional" in loc_l:
    return "zh_TW"
  if loc_l.startswith(("zh_cn", "zh_sg")) or "simplified" in loc_l:
    return "zh_CN"
  if loc_l.startswith("ja") or "japanese" in loc_l:
    return "ja"
  if loc_l.startswith("en") or "english" in loc_l:
    return "en"
  return DEFAULT_LANGUAGE

# 清單項目狀態顯示樣式：(前綴, 檔名文字色, 資訊列文字色)
QUEUE_STATUS_STYLE = {
    "pending": ("", "", "#666666"),
    "processing": ("▶ ", "#005fb8", "#4a78a8"),
    "done": ("✔ ", "#0f8a2c", "#3b8c4e"),
    "skipped": ("⏭ ", "#b26a00", "#9e7b47"),
    "failed": ("✖ ", "#c62828", "#b85d5d"),
}
QUEUE_ROW_BG = ("#ffffff", "#f5f7fa")  # 雙列檔案卡片交替底色
# 合併群組右側連線與標籤配色：(線條色, 標籤底色, 標籤文字色)
MERGE_GROUP_COLORS = (
    ("#1a73e8", "#e8f1fd", "#0f4fa8"),
    ("#0d8a72", "#e3f5f1", "#085c4b"),
    ("#8e44ad", "#f3e8fa", "#5d2973"),
    ("#d96b1f", "#fdf0e6", "#9a460c"),
    ("#c2185b", "#fce8ef", "#880e4f"),
)
MERGE_SPINE_SELECTED_COLOR = "#ffffff"  # 垂直合併線行經已選取(藍色)檔案列時的高對比色

# Windows 行程／執行緒優先權、電源節流 (EcoQoS) 與防休眠常數
NORMAL_PRIORITY_CLASS = 0x00000020
IDLE_PRIORITY_CLASS = 0x00000040
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
THREAD_PRIORITY_NORMAL = 0
THREAD_PRIORITY_ABOVE_NORMAL = 1
THREAD_PRIORITY_ERROR_RETURN = 0x7FFFFFFF
PROCESS_INFORMATION_CLASS_POWER_THROTTLING = 4
PROCESS_POWER_THROTTLING_CURRENT_VERSION = 1
PROCESS_POWER_THROTTLING_EXECUTION_SPEED = 0x1
PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION = 0x4
ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001


class _PROCESS_POWER_THROTTLING_STATE(ctypes.Structure):
  """Win32 PROCESS_POWER_THROTTLING_STATE（固定 12-byte 結構，供 SetProcessInformation 關閉／還原背景節流）"""

  _fields_ = [
      ("Version", ctypes.c_uint32),
      ("ControlMask", ctypes.c_uint32),
      ("StateMask", ctypes.c_uint32),
  ]

# Windows 虛擬磁碟偵測與資源回收筒常數
DRIVE_REMOTE = 4
DRIVE_CDROM = 5
DRIVE_RAMDISK = 6
IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400
BUS_TYPE_VIRTUAL = 14
BUS_TYPE_FILE_BACKED_VIRTUAL = 15
_PHYSICAL_LOCAL_FS_NAMES = frozenset({"ntfs", "fat32", "fat", "exfat", "refs", "udf"})
_RAMDISK_VENDOR_PRODUCT_HINTS = (
    "ramdisk",
    "ram disk",
    "imdisk",
    "softperfect",
    "primo ramdisk",
    "dataram",
    "radeon ramdisk",
    "arsenal ramdisk",
    "romex",
)
FO_DELETE = 0x0003
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400
COINIT_APARTMENTTHREADED = 0x2


def get_config_path() -> Path:
  """取得設定檔路徑（相容直接執行 .py 與 PyInstaller 打包後的 .exe）"""
  if getattr(sys, "frozen", False):
    base_dir = Path(sys.executable).resolve().parent
  else:
    base_dir = Path(__file__).resolve().parent
  return base_dir / "webp2mp4_config.json"


def get_autosave_queue_path() -> Path:
  """取得程式關閉自動存檔清單路徑"""
  return get_config_path().parent / "webp2mp4_autosave_queue.json"


def enable_windows_dpi_awareness():
  """啟用 Windows 高 DPI 感知，讓畫面以 1:1 實際螢幕像素繪製"""
  if sys.platform != "win32":
    return
  try:
    ctypes.windll.shcore.SetProcessDpiAwareness(1)
  except Exception:
    try:
      ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
      pass


def enable_windows_error_mode():
  """停用 Windows 系統級硬體未就緒彈窗（避免休眠磁碟或光碟／外接盒喚醒時阻塞或當機）"""
  if sys.platform != "win32":
    return
  try:
    # SEM_FAILCRITICALERRORS (0x0001) | SEM_NOOPENFILEERRORBOX (0x8000)
    ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x8000)
  except Exception:
    pass


_WIN32_K32_CACHE = None
_WIN32_K32_INIT_DONE = False
_WIN32_K32_LOCK = threading.Lock()


def _get_win32_kernel32_power_api():
  """取得並快取 Windows kernel32 優先權／電源節流／防休眠 API 綁定（非 Windows 回傳 None）"""
  global _WIN32_K32_CACHE, _WIN32_K32_INIT_DONE
  if sys.platform != "win32":
    return None
  if _WIN32_K32_INIT_DONE:
    return _WIN32_K32_CACHE
  with _WIN32_K32_LOCK:
    if _WIN32_K32_INIT_DONE:
      return _WIN32_K32_CACHE
    try:
      k32 = ctypes.WinDLL("kernel32", use_last_error=True)
      k32.GetCurrentProcess.argtypes = []
      k32.GetCurrentProcess.restype = wintypes.HANDLE
      k32.GetPriorityClass.argtypes = [wintypes.HANDLE]
      k32.GetPriorityClass.restype = wintypes.DWORD
      k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
      k32.SetPriorityClass.restype = wintypes.BOOL
      k32.GetCurrentThread.argtypes = []
      k32.GetCurrentThread.restype = wintypes.HANDLE
      k32.GetThreadPriority.argtypes = [wintypes.HANDLE]
      k32.GetThreadPriority.restype = ctypes.c_int
      k32.SetThreadPriority.argtypes = [wintypes.HANDLE, ctypes.c_int]
      k32.SetThreadPriority.restype = wintypes.BOOL
      set_proc_info = getattr(k32, "SetProcessInformation", None)
      if set_proc_info is not None:
        set_proc_info.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
        ]
        set_proc_info.restype = wintypes.BOOL
      set_exec_state = getattr(k32, "SetThreadExecutionState", None)
      if set_exec_state is not None:
        set_exec_state.argtypes = [ctypes.c_uint32]
        set_exec_state.restype = ctypes.c_uint32
      _WIN32_K32_CACHE = k32
    except (OSError, AttributeError, ValueError):
      _WIN32_K32_CACHE = None
    _WIN32_K32_INIT_DONE = True
    return _WIN32_K32_CACHE


def _set_process_power_throttling_win32(k32, h_proc, disable: bool) -> bool:
  """透過 SetProcessInformation 控制 Windows 背景電源節流 (EcoQoS) 與計時器合併：
  - disable=True：退出自動背景節流與計時器合併（Windows 10 不支援 0x4 旗標時自動降級僅關閉 0x1）
  - disable=False：歸還由作業系統自動管理電源節流（ControlMask=0, StateMask=0）
  """
  if k32 is None:
    return False
  set_proc_info = getattr(k32, "SetProcessInformation", None)
  if set_proc_info is None:
    return False
  try:
    if disable:
      full_mask = (
          PROCESS_POWER_THROTTLING_EXECUTION_SPEED
          | PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION
      )
      state = _PROCESS_POWER_THROTTLING_STATE(
          PROCESS_POWER_THROTTLING_CURRENT_VERSION, full_mask, 0
      )
      if set_proc_info(
          h_proc,
          PROCESS_INFORMATION_CLASS_POWER_THROTTLING,
          ctypes.byref(state),
          ctypes.sizeof(state),
      ):
        return True
      fallback_state = _PROCESS_POWER_THROTTLING_STATE(
          PROCESS_POWER_THROTTLING_CURRENT_VERSION,
          PROCESS_POWER_THROTTLING_EXECUTION_SPEED,
          0,
      )
      return bool(
          set_proc_info(
              h_proc,
              PROCESS_INFORMATION_CLASS_POWER_THROTTLING,
              ctypes.byref(fallback_state),
              ctypes.sizeof(fallback_state),
          )
      )
    reset_state = _PROCESS_POWER_THROTTLING_STATE(
        PROCESS_POWER_THROTTLING_CURRENT_VERSION, 0, 0
    )
    return bool(
        set_proc_info(
            h_proc,
            PROCESS_INFORMATION_CLASS_POWER_THROTTLING,
            ctypes.byref(reset_state),
            ctypes.sizeof(reset_state),
        )
    )
  except (OSError, AttributeError, ValueError, TypeError):
    return False


def _set_current_process_power_throttling_win32(disable: bool) -> bool:
  """調整目前行程的 Windows Power Throttling 狀態（供多檔子行程按任務啟停使用）"""
  k32 = _get_win32_kernel32_power_api()
  if k32 is None:
    return False
  try:
    return _set_process_power_throttling_win32(
        k32, k32.GetCurrentProcess(), disable=disable
    )
  except (OSError, AttributeError, ValueError):
    return False


class WindowsPriorityGuard:
  """轉檔期間降低行程優先權禮讓前景，同時關閉 Windows 背景電源節流 (EcoQoS) 並防止系統自動睡眠（不阻止關閉螢幕），暫停或結束時自動還原"""

  def __init__(self, kernel32_override=None):
    self._active = False
    self._paused = False
    self._lock = threading.Lock()
    self._kernel32 = (
        kernel32_override
        if kernel32_override is not None
        else _get_win32_kernel32_power_api()
    )
    self._saved_proc_class: int | None = None
    self._saved_ui_thread_prio: int | None = None
    self._throttling_disabled = False
    self._sleep_prevented_tid: int | None = None

  def _set_prevent_sleep_locked(self, enable: bool) -> None:
    k32 = self._kernel32
    if k32 is None:
      return
    set_exec_state = getattr(k32, "SetThreadExecutionState", None)
    if set_exec_state is None:
      return
    cur_tid = threading.get_ident()
    try:
      if enable:
        if self._sleep_prevented_tid is None:
          if set_exec_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED):
            self._sleep_prevented_tid = cur_tid
      else:
        # SetThreadExecutionState 為執行緒專屬狀態，必須由設定時的同一執行緒清除
        if self._sleep_prevented_tid is not None and cur_tid == self._sleep_prevented_tid:
          set_exec_state(ES_CONTINUOUS)
          self._sleep_prevented_tid = None
    except (OSError, AttributeError, ValueError, TypeError):
      pass

  def enter_conversion(self):
    """主執行緒呼叫：設定 BELOW_NORMAL 禮讓前景、略提 UI 執行緒、關閉背景電源節流並防止系統睡眠"""
    k32 = self._kernel32
    if k32 is None:
      return
    with self._lock:
      if self._active:
        return
      try:
        h_proc = k32.GetCurrentProcess()
        cur_class = int(k32.GetPriorityClass(h_proc))
        if cur_class and cur_class not in (
            IDLE_PRIORITY_CLASS,
            BELOW_NORMAL_PRIORITY_CLASS,
        ):
          if k32.SetPriorityClass(h_proc, BELOW_NORMAL_PRIORITY_CLASS):
            self._saved_proc_class = cur_class

        if threading.current_thread() is threading.main_thread():
          h_thread = k32.GetCurrentThread()
          cur_prio = int(k32.GetThreadPriority(h_thread))
          if (
              cur_prio != THREAD_PRIORITY_ERROR_RETURN
              and cur_prio < THREAD_PRIORITY_ABOVE_NORMAL
          ):
            if k32.SetThreadPriority(h_thread, THREAD_PRIORITY_ABOVE_NORMAL):
              self._saved_ui_thread_prio = cur_prio

        if _set_process_power_throttling_win32(k32, h_proc, disable=True):
          self._throttling_disabled = True

        self._set_prevent_sleep_locked(True)
        self._active = True
        self._paused = False
      except (OSError, AttributeError, ValueError, TypeError):
        pass

  def pause_conversion(self):
    """暫停轉檔時呼叫（主執行緒）：暫時歸還電源節流控制並允許系統正常睡眠"""
    k32 = self._kernel32
    if k32 is None:
      return
    with self._lock:
      if not self._active or self._paused:
        return
      try:
        if self._throttling_disabled:
          _set_process_power_throttling_win32(
              k32, k32.GetCurrentProcess(), disable=False
          )
          self._throttling_disabled = False
        self._set_prevent_sleep_locked(False)
        self._paused = True
      except (OSError, AttributeError, ValueError, TypeError):
        pass

  def resume_conversion(self):
    """繼續轉檔時呼叫（主執行緒）：重新關閉背景電源節流並啟用防系統睡眠"""
    k32 = self._kernel32
    if k32 is None:
      return
    with self._lock:
      if not self._active or not self._paused:
        return
      try:
        if _set_process_power_throttling_win32(
            k32, k32.GetCurrentProcess(), disable=True
        ):
          self._throttling_disabled = True
        self._set_prevent_sleep_locked(True)
        self._paused = False
      except (OSError, AttributeError, ValueError, TypeError):
        pass

  def leave_conversion(self):
    """還原行程優先權與電源節流（於主執行緒呼叫時同步還原 UI 執行緒優先權與系統睡眠設定）"""
    k32 = self._kernel32
    if k32 is None:
      return
    with self._lock:
      if not self._active:
        return
      try:
        h_proc = k32.GetCurrentProcess()
        if self._saved_proc_class is not None:
          k32.SetPriorityClass(h_proc, self._saved_proc_class)
          self._saved_proc_class = None

        if self._throttling_disabled:
          _set_process_power_throttling_win32(k32, h_proc, disable=False)
          self._throttling_disabled = False

        if (
            self._saved_ui_thread_prio is not None
            and threading.current_thread() is threading.main_thread()
        ):
          h_thread = k32.GetCurrentThread()
          k32.SetThreadPriority(h_thread, self._saved_ui_thread_prio)
          self._saved_ui_thread_prio = None

        self._set_prevent_sleep_locked(False)

        if (
            self._saved_proc_class is None
            and self._saved_ui_thread_prio is None
            and not self._throttling_disabled
            and self._sleep_prevented_tid is None
        ):
          self._active = False
          self._paused = False
      except (OSError, AttributeError, ValueError, TypeError):
        pass


def _set_current_process_below_normal_win32():
  """子轉檔行程於 Windows 下確保維持 BELOW_NORMAL 優先權，避免影響前景程式"""
  k32 = _get_win32_kernel32_power_api()
  if k32 is None:
    return
  try:
    h_proc = k32.GetCurrentProcess()
    cur_class = int(k32.GetPriorityClass(h_proc))
    if cur_class and cur_class not in (
        IDLE_PRIORITY_CLASS,
        BELOW_NORMAL_PRIORITY_CLASS,
    ):
      k32.SetPriorityClass(h_proc, BELOW_NORMAL_PRIORITY_CLASS)
  except (OSError, AttributeError, ValueError):
    pass


def truncate_filename_middle(name: str, max_chars: int = 44) -> str:
  """將過長檔名做中段省略，確保資訊列固定單行不折行"""
  if len(name) <= max_chars:
    return name
  keep_tail = 14
  keep_head = max(8, max_chars - keep_tail - 3)
  return f"{name[:keep_head]}...{name[-keep_tail:]}"


_WIN32_STR_CMP_LOGICAL_W = None
if sys.platform == "win32" and not _IS_WORKER_PROCESS:
  try:
    _shlwapi = ctypes.WinDLL("shlwapi", use_last_error=False)
    _shlwapi.StrCmpLogicalW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    _shlwapi.StrCmpLogicalW.restype = ctypes.c_int
    _WIN32_STR_CMP_LOGICAL_W = _shlwapi.StrCmpLogicalW
  except Exception:
    _WIN32_STR_CMP_LOGICAL_W = None


def _compare_logical_fallback(a: str, b: str) -> int:
  """跨平台自然／邏輯排序比較（與 Windows StrCmpLogicalW 行為一致）"""
  ia = ib = 0
  la, lb = len(a), len(b)
  zero_tie = 0
  case_tie = 0
  while ia < la and ib < lb:
    ca, cb = a[ia], b[ib]
    if ca.isascii() and ca.isdigit() and cb.isascii() and cb.isdigit():
      ja = ia
      while ja < la and a[ja].isascii() and a[ja].isdigit():
        ja += 1
      jb = ib
      while jb < lb and b[jb].isascii() and b[jb].isdigit():
        jb += 1
      na = int(a[ia:ja])
      nb = int(b[ib:jb])
      if na != nb:
        return -1 if na < nb else 1
      if zero_tie == 0 and (ja - ia) != (jb - ib):
        zero_tie = -1 if (ja - ia) > (jb - ib) else 1
      ia, ib = ja, jb
    else:
      fa, fb = ca.casefold(), cb.casefold()
      if fa != fb:
        return -1 if fa < fb else 1
      if case_tie == 0 and ca != cb:
        case_tie = -1 if ca < cb else 1
      ia += 1
      ib += 1
  if ia != la or ib != lb:
    return -1 if ia == la else 1
  if zero_tie != 0:
    return zero_tie
  return case_tie


def compare_logical_strings(a: str, b: str) -> int:
  """邏輯排序字串比較（Windows 優先呼叫原生 shlwapi.StrCmpLogicalW，其餘平台自動回退）"""
  if a == b:
    return 0
  if _WIN32_STR_CMP_LOGICAL_W is not None:
    try:
      res = int(_WIN32_STR_CMP_LOGICAL_W(a, b))
      if res != 0:
        return -1 if res < 0 else 1
    except Exception:
      pass
  return _compare_logical_fallback(a, b)


def compare_logical_path_parts(
    parts_a: tuple[str, ...], parts_b: tuple[str, ...]
) -> int:
  """逐層以邏輯排序比較路徑區段（子資料夾與檔名皆依自然數值順序排列）"""
  for seg_a, seg_b in zip(parts_a, parts_b):
    cmp_val = compare_logical_strings(seg_a, seg_b)
    if cmp_val != 0:
      return cmp_val
  if len(parts_a) != len(parts_b):
    return -1 if len(parts_a) < len(parts_b) else 1
  return 0


class _LogicalPathKey:
  """供 list.sort(key=...) 使用的邏輯排序鍵值（支援 tuple 組合排序）"""

  __slots__ = ("parts", "raw")

  def __init__(self, path_or_text: Path | str):
    if isinstance(path_or_text, Path):
      self.parts = path_or_text.parts
      self.raw = str(path_or_text)
    else:
      self.parts = Path(path_or_text).parts
      self.raw = path_or_text

  def _cmp(self, other: "_LogicalPathKey") -> int:
    c = compare_logical_path_parts(self.parts, other.parts)
    if c != 0:
      return c
    return compare_logical_strings(self.raw, other.raw)

  def __lt__(self, other: "_LogicalPathKey") -> bool:
    return self._cmp(other) < 0

  def __le__(self, other: "_LogicalPathKey") -> bool:
    return self._cmp(other) <= 0

  def __gt__(self, other: "_LogicalPathKey") -> bool:
    return self._cmp(other) > 0

  def __ge__(self, other: "_LogicalPathKey") -> bool:
    return self._cmp(other) >= 0

  def __eq__(self, other: object) -> bool:
    if not isinstance(other, _LogicalPathKey):
      return NotImplemented
    return self._cmp(other) == 0


_NATURAL_SPLIT_RE = re.compile(r"(\d+)")


def _natural_segment_key(seg: str) -> tuple:
  """將單一路徑區段拆分為純自然排序鍵值（ASCII 數字依整數值比較，其餘文字依不分大小寫 Unicode 編碼比較）"""
  tokens = []
  for part in _NATURAL_SPLIT_RE.split(seg):
    if not part:
      continue
    if part.isascii() and part.isdigit():
      tokens.append((0, int(part), len(part), part))
    else:
      tokens.append((1, part.casefold(), part))
  return tuple(tokens)


def natural_path_key(path_or_text: Path | str) -> tuple:
  """逐層計算路徑之自然排序鍵值（子資料夾與檔名皆依標準自然數值順序排列）"""
  if isinstance(path_or_text, Path):
    parts = path_or_text.parts
    raw = str(path_or_text)
  else:
    parts = Path(path_or_text).parts
    raw = path_or_text
  return (
      tuple(_natural_segment_key(seg) for seg in parts),
      _natural_segment_key(raw),
      raw,
  )


def sort_paths_by_mode(paths: list[Path], sort_mode: str) -> list[Path]:
  """依偏好設定排序路徑清單（none=不排序、logical=邏輯排序、natural=自然排序）"""
  if sort_mode == "none":
    return list(paths)
  if sort_mode == "natural":
    return sorted(
        paths,
        key=lambda p: (natural_path_key(p.name), natural_path_key(p)),
    )
  return sorted(
      paths,
      key=lambda p: (_LogicalPathKey(p.name), _LogicalPathKey(p)),
  )


def sort_path_pairs_by_mode(
    pairs: list[tuple[Path, str]], sort_mode: str
) -> list[tuple[Path, str]]:
  """依偏好設定排序 (實體路徑, 顯示名稱／相對路徑) 清單"""
  if sort_mode == "none":
    return list(pairs)
  if sort_mode == "natural":
    return sorted(
        pairs,
        key=lambda item: (natural_path_key(item[1]), natural_path_key(item[0])),
    )
  return sorted(
      pairs,
      key=lambda item: (_LogicalPathKey(item[1]), _LogicalPathKey(item[0])),
  )


def compute_preview_display_size(
    src_w: int,
    src_h: int,
    canvas_w: int,
    canvas_h: int,
    exact: bool,
    exact_target: tuple[int, int] | None,
    allow_upscale: bool,
) -> tuple[int, int]:
  """依預覽模式計算最終顯示像素尺寸（等比例縮放，不變形、不裁切）"""
  if exact:
    if exact_target is not None:
      return max(1, int(exact_target[0])), max(1, int(exact_target[1]))
    return max(1, int(src_w)), max(1, int(src_h))

  if src_w <= 0 or src_h <= 0:
    return 1, 1

  max_w = min(PREVIEW_MAX_CACHE[0], max(1, int(canvas_w)))
  max_h = min(PREVIEW_MAX_CACHE[1], max(1, int(canvas_h)))

  if allow_upscale or src_w > max_w or src_h > max_h:
    scale = min(max_w / src_w, max_h / src_h)
    return max(1, int(round(src_w * scale))), max(1, int(round(src_h * scale)))

  return int(src_w), int(src_h)


def compute_hover_tip_position(
    x_root: int,
    y_root: int,
    tip_w: int,
    tip_h: int,
    screen_w: int,
    screen_h: int,
) -> tuple[int, int]:
  """計算跟隨游標的浮動路徑列座標（避開游標本身，並於主螢幕範圍內防溢出邊界）"""
  tx = x_root + 14
  ty = y_root + 18

  if screen_w > 0 and 0 <= x_root < screen_w:
    if tx + tip_w > screen_w - 6:
      tx = max(4, screen_w - tip_w - 6)

  if screen_h > 0 and 0 <= y_root < screen_h:
    if ty + tip_h > screen_h - 6:
      ty = max(4, y_root - tip_h - 12)

  return int(tx), int(ty)


def compute_drag_autoscroll(
    y: int, lb_height: int, edge_zone: int = 24
) -> tuple[int, int]:
  """依拖拉游標相對清單 Y 座標計算自動捲動量與間隔：(step_units, delay_ms)。
  - 接近邊界內側時以單列緩慢微調捲動
  - 超出清單邊界越遠，捲動步進與更新頻率越快
  """
  if lb_height <= 0:
    return 0, 0

  eff_zone = max(8, min(int(edge_zone), lb_height // 4))
  if y < eff_zone:
    direction = -1
    dist_from_inner = eff_zone - y
  elif y > lb_height - eff_zone:
    direction = 1
    dist_from_inner = y - (lb_height - eff_zone)
  else:
    return 0, 0

  overshoot = max(0, dist_from_inner - eff_zone)
  if overshoot == 0:
    ratio = min(1.0, max(0.0, dist_from_inner / float(eff_zone)))
    delay_ms = int(round(90 - 45 * ratio))
    return direction * 1, delay_ms

  if overshoot <= 20:
    return direction * 2, 38
  if overshoot <= 50:
    return direction * 4, 32
  if overshoot <= 95:
    return direction * 6, 26
  if overshoot <= 150:
    return direction * 10, 22
  return direction * 16, 20


def compute_marquee_file_indices(
    file_to_lb_rows: list[tuple[int, int]],
    total_rows: int,
    row_h: float,
    box_x0: float,
    box_x1: float,
    lb_x0: float,
    lb_x1: float,
    vy_a: float,
    vy_b: float,
    vertical_intersects: bool = True,
) -> set[int]:
  """以虛擬內容像素區間計算滑鼠框選接觸到的所有檔案索引（高速滾動時涵蓋完整連續範圍，絕不漏選）"""
  if (
      not vertical_intersects
      or not file_to_lb_rows
      or total_rows <= 0
      or row_h <= 0.0
  ):
    return set()
  if box_x1 < lb_x0 or box_x0 > lb_x1:
    return set()

  vy_lo = min(float(vy_a), float(vy_b))
  vy_hi = max(float(vy_a), float(vy_b))
  content_h = float(total_rows) * float(row_h)
  if vy_hi < 0.0 or vy_lo >= content_h:
    return set()

  min_row = max(0, int(math.floor(vy_lo / row_h)))
  max_row = min(total_rows - 1, int(math.floor(vy_hi / row_h)))
  if min_row > max_row:
    return set()

  lo_idx = bisect.bisect_left(
      file_to_lb_rows, min_row, key=lambda pair: pair[1]
  )
  hi_idx = (
      bisect.bisect_right(file_to_lb_rows, max_row, key=lambda pair: pair[0])
      - 1
  )
  if lo_idx > hi_idx:
    return set()
  return set(range(lo_idx, hi_idx + 1))


_NTSC_FPS_SPECS: tuple[tuple[Fraction, str], ...] = (
    (Fraction(12000, 1001), "11.988"),
    (Fraction(15000, 1001), "14.985"),
    (Fraction(24000, 1001), "23.976"),
    (Fraction(30000, 1001), "29.97"),
    (Fraction(48000, 1001), "47.952"),
    (Fraction(60000, 1001), "59.94"),
    (Fraction(120000, 1001), "119.88"),
)


def _match_ntsc_fps(val: float) -> tuple[Fraction, str] | None:
  """辨識標準 NTSC 分數幀率（23.976 / 29.97 / 59.94 等），避免被誤吸附為整數"""
  for frac, label in _NTSC_FPS_SPECS:
    target = float(frac)
    tol = max(0.004, target * 0.0002)
    if abs(val - target) <= tol:
      return frac, label
  return None


def format_fps(fps: float | int | Fraction) -> str:
  """將 FPS 格式化為精確簡潔字串（正確顯示 23.976 / 29.97 / 59.94 等 NTSC 小數，不誤四捨五入成整數）"""
  val = float(fps)
  ntsc = _match_ntsc_fps(val)
  if ntsc is not None:
    return ntsc[1]
  if abs(val - round(val)) < 0.005 and round(val) >= 1:
    return str(int(round(val)))
  if abs(val - round(val)) < 0.055:
    if abs(val - round(val, 2)) < 0.002:
      return f"{val:.2f}".rstrip("0").rstrip(".")
    return f"{val:.3f}".rstrip("0").rstrip(".")
  return f"{val:.1f}"


def format_proc_fps(fps: float, lang: str = DEFAULT_LANGUAGE) -> str:
  """將轉檔處理速度格式化為目前每秒處理張數（FPS）標籤"""
  val = max(0.0, float(fps))
  fps_num = f"{val:.2f}" if val < 0.1 else f"{val:.1f}"
  return tr(lang, "proc_fps_fmt", fps=fps_num)


def format_eta(seconds: float | None) -> str:
  """將估算剩餘秒數格式化為 MM:SS 或 HH:MM:SS（未穩定或無效時回傳 --:--）"""
  if seconds is None or seconds < 0:
    return "--:--"
  total_sec = max(0, int(round(seconds)))
  hours, rem = divmod(total_sec, 3600)
  minutes, secs = divmod(rem, 60)
  if hours > 0:
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"
  return f"{minutes:02d}:{secs:02d}"


def format_elapsed(seconds: float | None) -> str:
  """將實際總耗時格式化為 0.Xs（未滿 1 秒）、MM:SS 或 HH:MM:SS"""
  if seconds is None or seconds < 0:
    return "0.0s"
  val = float(seconds)
  if val < 0.95:
    return f"{val:.1f}s"
  return format_eta(val)


def estimate_parallel_makespan(
    active_rem_secs: list[float],
    queued_durations: list[float],
    worker_count: int = 1,
) -> float:
  """以最小堆模擬多檔並行 FIFO 排程之實際最晚完工秒數（消除尾端長檔瓶頸造成的餘時暴衝）"""
  if not active_rem_secs and not queued_durations:
    return 0.0
  w = max(1, int(worker_count))
  slots = [max(0.0, float(r)) for r in active_rem_secs]
  if not queued_durations:
    return max(slots) if slots else 0.0
  if len(slots) < w:
    slots.extend([0.0] * (w - len(slots)))
  heapq.heapify(slots)
  for dur in queued_durations:
    t_free = heapq.heappop(slots)
    heapq.heappush(slots, t_free + max(0.0, float(dur)))
  return max(slots) if slots else 0.0


def smooth_eta_display(
    prev_eta: float | None,
    raw_eta: float | None,
    dt_sec: float,
    snap: bool = False,
) -> float | None:
  """顯示端非對稱時間阻尼防抖：穩定自然倒數、抑制瞬時抽搐，於加減檔或略過時可立即解除阻尼"""
  if raw_eta is None:
    return None
  raw = max(0.0, float(raw_eta))
  if prev_eta is None or snap or dt_sec <= 0.0:
    return raw

  dt = min(10.0, float(dt_sec))
  expected = max(0.0, float(prev_eta) - dt)
  diff = raw - expected

  # 接近尾聲時加速收斂，避免即將完工卻仍停留在較大秒數
  if raw <= 4.0 and expected > raw:
    alpha_end = 1.0 - math.exp(-dt / 1.5)
    return max(0.0, expected + alpha_end * diff)

  # 小幅波動死區：維持平滑自然倒數並以極輕微權重緩慢貼近
  if abs(diff) <= 1.2 and raw > 4.0:
    return max(0.0, expected + 0.15 * diff)

  # 非對稱時間常數：變快（下降）略靈敏、變慢（上升）較強阻尼以防場景複雜度突變跳動
  tau = 3.5 if diff < 0.0 else 5.5
  alpha = 1.0 - math.exp(-dt / tau)
  return max(0.0, expected + alpha * diff)


def classify_resolution_tier(width: int, height: int) -> str:
  """依實際輸出像素面積對應至最接近的 5 檔解析度基準（相容直式影片與自訂縮放比例）"""
  area = max(1, int(width) * int(height))
  log_a = math.log(float(area))
  best_tier = "1080p"
  best_dist = float("inf")
  for tier_key, ref_area in ETA_PERF_RES_TIERS:
    d = abs(log_a - math.log(float(ref_area)))
    if d < best_dist:
      best_dist = d
      best_tier = tier_key
  return best_tier


def get_perf_encoder_bucket(encoder_key: str, preset_key: str) -> str:
  """取得效能基準表之編碼器鍵值（VideoToolbox 不受速度下拉選單影響，不額外拆桶）"""
  ek = encoder_key if encoder_key in ENCODER_SPECS else DEFAULT_ENCODER
  if ek == "videotoolbox":
    return ek
  pk = preset_key if preset_key in PRESET_KEYS else DEFAULT_PRESET
  return f"{ek}:{pk}"


def create_empty_eta_perf_profile() -> dict:
  """建立含欄位說明註記之空本機效能基準結構（供寫入 webp2mp4_config.json）"""
  return {
      "_note": ETA_PERF_PROFILE_NOTE,
      "version": 1,
      "profiles": {},
  }


def parse_eta_perf_profile(raw: object) -> dict:
  """安全解析並驗證設定檔內既有之本機轉檔效能基準，損壞或舊格式時自動忽略無效欄位"""
  out = create_empty_eta_perf_profile()
  if not isinstance(raw, dict):
    return out
  raw_profiles = raw.get("profiles")
  if not isinstance(raw_profiles, dict):
    return out

  valid_tiers = set(ETA_PERF_RES_AREA_MAP.keys())
  clean_profiles: dict = {}
  for enc_k, media_map in raw_profiles.items():
    if not isinstance(enc_k, str) or not enc_k.strip() or not isinstance(media_map, dict):
      continue
    clean_media: dict = {}
    for mk, conc_map in media_map.items():
      if mk not in ("video", "image") or not isinstance(conc_map, dict):
        continue
      clean_conc: dict = {}
      for ck, len_map in conc_map.items():
        if str(ck) not in ("1", "2", "3", "4") or not isinstance(len_map, dict):
          continue
        clean_len: dict = {}
        for lk, tier_map in len_map.items():
          if lk not in ("long", "short") or not isinstance(tier_map, dict):
            continue
          clean_tiers: dict = {}
          for tk_res, entry in tier_map.items():
            if tk_res not in valid_tiers or not isinstance(entry, dict):
              continue
            ce: dict[str, float | int] = {}
            mpix = entry.get("mpix_per_sec")
            if isinstance(mpix, (int, float)) and 0.05 <= float(mpix) <= 5000.0:
              ce["mpix_per_sec"] = round(float(mpix), 3)
            for t_field, t_max in (
                ("head_sec", 30.0),
                ("head_crop_sec", 30.0),
                ("tail_sec", 15.0),
            ):
              tv = entry.get(t_field)
              if isinstance(tv, (int, float)) and 0.0 <= float(tv) <= t_max:
                ce[t_field] = round(float(tv), 3)
            samp = entry.get("samples", 0)
            if isinstance(samp, (int, float)) and int(samp) > 0 and ce:
              ce["samples"] = int(samp)
              clean_tiers[tk_res] = ce
          if clean_tiers:
            clean_len[lk] = clean_tiers
        if clean_len:
          clean_conc[str(ck)] = clean_len
      if clean_conc:
        clean_media[mk] = clean_conc
    if clean_media:
      clean_profiles[enc_k.strip()] = clean_media

  out["profiles"] = clean_profiles
  return out


def update_eta_perf_profile(
    profile: dict,
    enc_bucket: str,
    media_kind: str,
    concurrency: int,
    dst_w: int,
    dst_h: int,
    is_long: bool,
    mpix_per_sec: float | None,
    head_sec: float | None,
    tail_sec: float | None,
    auto_crop: bool = False,
) -> bool:
  """以實測轉檔數據滾動更新本機效能基準表（含前 4 筆快速收斂與離群值防汙染）"""
  if not isinstance(profile, dict):
    return False
  mk = "video" if media_kind == "video" else "image"
  ck = str(max(1, min(4, int(concurrency))))
  lk = "long" if is_long else "short"
  res_tier = classify_resolution_tier(dst_w, dst_h)

  valid_mpix = (
      float(mpix_per_sec)
      if (mpix_per_sec is not None and 0.05 <= float(mpix_per_sec) <= 5000.0)
      else None
  )
  valid_head = (
      float(head_sec)
      if (head_sec is not None and 0.0 <= float(head_sec) <= 30.0)
      else None
  )
  valid_tail = (
      float(tail_sec)
      if (tail_sec is not None and 0.0 <= float(tail_sec) <= 15.0)
      else None
  )
  if valid_mpix is None and valid_head is None and valid_tail is None:
    return False

  profiles = profile.setdefault("profiles", {})
  tier_map = (
      profiles.setdefault(enc_bucket, {})
      .setdefault(mk, {})
      .setdefault(ck, {})
      .setdefault(lk, {})
  )
  entry = tier_map.get(res_tier)
  if not isinstance(entry, dict):
    entry = {"samples": 0}
    tier_map[res_tier] = entry

  prev_n = int(entry.get("samples", 0) or 0)
  new_n = prev_n + 1
  alpha = (1.0 / new_n) if new_n <= 4 else 0.22

  def _blend(key: str, val: float, clamp_outlier: bool = True):
    prev = entry.get(key)
    if isinstance(prev, (int, float)) and float(prev) > 0.0:
      pv = float(prev)
      eff_v = (
          max(pv * 0.35, min(pv * 2.8, val))
          if (clamp_outlier and prev_n >= 3)
          else val
      )
      entry[key] = round(alpha * eff_v + (1.0 - alpha) * pv, 3)
    else:
      entry[key] = round(val, 3)

  if valid_mpix is not None:
    _blend("mpix_per_sec", valid_mpix, clamp_outlier=True)
  if valid_head is not None:
    h_key = "head_crop_sec" if (auto_crop and mk == "video") else "head_sec"
    _blend(h_key, valid_head, clamp_outlier=True)
  if valid_tail is not None:
    _blend("tail_sec", valid_tail, clamp_outlier=True)

  entry["samples"] = new_n
  profile["_note"] = ETA_PERF_PROFILE_NOTE
  profile["version"] = 1
  return True


def _interp_tier_metric(
    tier_map: dict,
    dst_area: int,
    field: str,
    allow_log_interp: bool = True,
) -> float | None:
  """依輸出像素面積在 5 檔解析度基準間做對數內插或取最近已測檔位"""
  if not isinstance(tier_map, dict) or not tier_map:
    return None
  pts: list[tuple[int, float]] = []
  for tk_res, ref_area in ETA_PERF_RES_TIERS:
    entry = tier_map.get(tk_res)
    if not isinstance(entry, dict):
      continue
    val = entry.get(field)
    if isinstance(val, (int, float)) and float(val) >= 0.0:
      if field == "mpix_per_sec" and float(val) <= 0.0:
        continue
      pts.append((ref_area, float(val)))
  if not pts:
    return None
  if len(pts) == 1:
    return pts[0][1]

  area = max(1, int(dst_area))
  log_a = math.log(float(area))
  if not allow_log_interp:
    best = min(pts, key=lambda p: abs(math.log(float(p[0])) - log_a))
    return best[1]

  if area <= pts[0][0]:
    return pts[0][1]
  if area >= pts[-1][0]:
    return pts[-1][1]

  for idx in range(len(pts) - 1):
    a0, v0 = pts[idx]
    a1, v1 = pts[idx + 1]
    if a0 <= area <= a1:
      la0 = math.log(float(a0))
      la1 = math.log(float(a1))
      t = (log_a - la0) / max(1e-9, la1 - la0)
      return v0 + t * (v1 - v0)
  return pts[-1][1]


def lookup_eta_perf_benchmark(
    profile: dict | None,
    enc_bucket: str,
    media_kind: str,
    concurrency: int,
    dst_area: int,
    is_long: bool,
    auto_crop: bool = False,
) -> tuple[float | None, float | None, float | None]:
  """查詢本機效能基準，回傳 (rate_px_per_sec, head_sec, tail_sec)；尚未累積樣本時回傳 None"""
  if not isinstance(profile, dict):
    return None, None, None
  profiles = profile.get("profiles")
  if not isinstance(profiles, dict):
    return None, None, None
  enc_map = profiles.get(enc_bucket)
  if not isinstance(enc_map, dict):
    return None, None, None
  mk = "video" if media_kind == "video" else "image"
  conc_map = enc_map.get(mk)
  if not isinstance(conc_map, dict) or not conc_map:
    return None, None, None

  target_c = max(1, min(4, int(concurrency)))

  def _lookup_in_conc(
      c_int: int,
  ) -> tuple[float | None, float | None, float | None]:
    len_map = conc_map.get(str(c_int))
    if not isinstance(len_map, dict):
      return None, None, None
    long_tiers = len_map.get("long") or {}
    short_tiers = len_map.get("short") or {}

    # 吞吐量查詢：長片優先 long、不足回退 short；短片優先 short（有 long 時混合加權）或回退 long
    mpix_long = _interp_tier_metric(long_tiers, dst_area, "mpix_per_sec", True)
    mpix_short = _interp_tier_metric(short_tiers, dst_area, "mpix_per_sec", True)
    if is_long:
      mpix = mpix_long if mpix_long is not None else mpix_short
    else:
      if mpix_short is not None and mpix_long is not None:
        mpix = 0.65 * mpix_short + 0.35 * mpix_long
      else:
        mpix = mpix_short if mpix_short is not None else mpix_long

    h_primary = "head_crop_sec" if (auto_crop and mk == "video") else "head_sec"
    head_order = (
        (short_tiers, long_tiers) if not is_long else (long_tiers, short_tiers)
    )
    head_val = None
    for tm in head_order:
      head_val = _interp_tier_metric(tm, dst_area, h_primary, False)
      if head_val is not None:
        break
    if head_val is None and h_primary == "head_crop_sec":
      # 尚無自動裁剪實測紀錄時，以一般啟動時間加上保守抽樣估算 0.6s
      for tm in head_order:
        base_h = _interp_tier_metric(tm, dst_area, "head_sec", False)
        if base_h is not None:
          head_val = base_h + 0.6
          break

    tail_val = None
    for tm in head_order:
      tail_val = _interp_tier_metric(tm, dst_area, "tail_sec", False)
      if tail_val is not None:
        break

    rate_px = (mpix * 1_000_000.0) if (mpix is not None and mpix > 0.0) else None
    return rate_px, head_val, tail_val

  # 1. 優先精確匹配目標並行數
  rate_px, head_sec, tail_sec = _lookup_in_conc(target_c)

  # 2. 若目標並行數缺漏部分欄位，依相近並行數內插或保守換算補齊（多檔優先互借多檔、再回退單檔）
  if rate_px is None or head_sec is None or tail_sec is None:
    if target_c > 1:
      cand_order = sorted(
          [c for c in (2, 3, 4) if c != target_c],
          key=lambda c: abs(c - target_c),
      ) + [1]
    else:
      cand_order = [2, 3, 4]

    if rate_px is None and target_c in (2, 3):
      lo_r = _lookup_in_conc(target_c - 1)[0]
      hi_r = _lookup_in_conc(target_c + 1)[0]
      if lo_r is not None and hi_r is not None:
        rate_px = 0.5 * (lo_r + hi_r)

    for cand_c in cand_order:
      cr, ch, ct = _lookup_in_conc(cand_c)
      if rate_px is None and cr is not None:
        scale = (float(cand_c) / float(target_c)) ** 0.50
        rate_px = cr * scale
      if head_sec is None and ch is not None:
        head_sec = ch
      if tail_sec is None and ct is not None:
        tail_sec = ct
      if rate_px is not None and head_sec is not None and tail_sec is not None:
        break

  return rate_px, head_sec, tail_sec


def build_eta_item_meta(
    file_path: Path,
    meta_raw: tuple[int | None, int | None, int] | None,
    frame_durations: list[int] | None,
    info_text: str,
    scale_pct: int,
    media_extra: dict | None,
    target_res: str | None,
    keep_aspect: bool,
    auto_crop: bool,
) -> dict:
  """建立單一待轉檔案之 ETA 估算特徵（媒體類型、輸出解析度檔位、長短片標記）"""
  is_vid = is_video_media_path(file_path) or (
      isinstance(media_extra, dict) and media_extra.get("kind") == "video"
  )
  media_kind = "video" if is_vid else "image"

  src_w: int | None = None
  src_h: int | None = None
  if meta_raw is not None and meta_raw[0] and meta_raw[1]:
    src_w = int(meta_raw[0])
    src_h = int(meta_raw[1])
  elif info_text:
    first_part = info_text.split(" | ", 1)[0].strip()
    if "x" in first_part:
      parts = first_part.split("x", 1)
      if parts[0].isdigit() and parts[1].isdigit():
        w_val, h_val = int(parts[0]), int(parts[1])
        if w_val > 0 and h_val > 0:
          src_w, src_h = w_val, h_val

  if src_w and src_h:
    dst_w, dst_h = compute_output_dimensions(
        src_w,
        src_h,
        scale_pct=scale_pct,
        target_res=target_res,
        keep_aspect=keep_aspect,
    )
  elif target_res and target_res in TARGET_RESOLUTION_SPECS:
    _, dst_w, dst_h = TARGET_RESOLUTION_SPECS[target_res]
  else:
    dst_w, dst_h = 1920, 1080

  dur_sec: float | None = None
  est_frames = 1
  if isinstance(media_extra, dict) and is_vid:
    dv = media_extra.get("duration_sec")
    if isinstance(dv, (int, float)) and dv > 0:
      dur_sec = float(dv)
    ef = media_extra.get("est_frames")
    if isinstance(ef, (int, float)) and ef > 0:
      est_frames = int(ef)
  elif frame_durations and len(frame_durations) > 1:
    est_frames = len(frame_durations)
    tot_ms = sum(int(d) for d in frame_durations if d > 0)
    if tot_ms > 0:
      dur_sec = tot_ms / 1000.0

  is_long = (
      (dur_sec is not None and dur_sec >= ETA_LONG_VIDEO_SEC)
      or est_frames >= ETA_LONG_VIDEO_FRAMES
  )
  return {
      "media_kind": media_kind,
      "dst_w": int(dst_w),
      "dst_h": int(dst_h),
      "dst_area": max(1, int(dst_w) * int(dst_h)),
      "res_tier": classify_resolution_tier(dst_w, dst_h),
      "dur_sec": dur_sec,
      "est_frames": int(est_frames),
      "is_long": bool(is_long),
      "auto_crop": bool(auto_crop and media_kind == "video"),
  }


def format_timeline_time(cur_sec: float, dur_sec: float) -> str:
  """格式化影片預覽時間軸之目前時間／總長度（<60s 顯示 0.1s 精度，其餘顯示 MM:SS 或 HH:MM:SS）"""
  d = max(0.0, float(dur_sec))
  c = max(0.0, min(d, float(cur_sec)))
  if d < 60.0:
    d_tenths = int(round(d * 10.0))
    c_tenths = min(d_tenths, int(round(c * 10.0)))
    cm, cs_t = divmod(c_tenths, 600)
    dm, ds_t = divmod(d_tenths, 600)
    return f"{cm:02d}:{cs_t / 10.0:04.1f} / {dm:02d}:{ds_t / 10.0:04.1f}"
  di = int(round(d))
  ci = min(di, int(round(c)))
  if di < 3600:
    return f"{ci // 60:02d}:{ci % 60:02d} / {di // 60:02d}:{di % 60:02d}"
  ch, crem = divmod(ci, 3600)
  cm, cs = divmod(crem, 60)
  dh, drem = divmod(di, 3600)
  dm, ds = divmod(drem, 60)
  return f"{ch:02d}:{cm:02d}:{cs:02d} / {dh:02d}:{dm:02d}:{ds:02d}"


def is_video_media_path(path: Path) -> bool:
  """判斷檔案副檔名是否為影片容器（MP4 / WebM）"""
  return path.suffix.lower() in VIDEO_EXTENSIONS


def is_apng_file(path: Path) -> bool:
  """免解碼像素快速檢查 PNG 標頭是否含多幀 acTL 區塊（動態 APNG）"""
  try:
    with open(path, "rb") as f:
      if f.read(8) != b"\x89PNG\r\n\x1a\n":
        return False
      while True:
        hdr = f.read(8)
        if len(hdr) < 8:
          return False
        length, ctype = struct.unpack(">I4s", hdr)
        if ctype == b"acTL":
          if length >= 4:
            num_frames = struct.unpack(">I", f.read(4))[0]
            return num_frames > 1
          return False
        if ctype in (b"IDAT", b"IEND"):
          return False
        f.seek(length + 4, os.SEEK_CUR)
  except Exception:
    return False


def is_supported_media_file(path: Path) -> bool:
  """判斷是否為支援的現存媒體檔：WebP / GIF / APNG (含動態 PNG) / MP4 / WebM"""
  if not path.is_file():
    return False
  ext = path.suffix.lower()
  if ext not in SUPPORTED_MEDIA_EXTENSIONS:
    return False
  if ext == ".png":
    return is_apng_file(path)
  return True


def iter_supported_media_in_dir(root_dir: Path):
  """遞迴列舉資料夾內所有支援媒體檔（.png 僅納入動態 APNG，排除一般靜態截圖）"""
  for sub in root_dir.rglob("*"):
    ext = sub.suffix.lower()
    if ext not in SUPPORTED_MEDIA_EXTENSIONS:
      continue
    if not sub.is_file():
      continue
    if ext == ".png" and not is_apng_file(sub):
      continue
    yield sub


_MP4_RE_SUFFIX_RE = re.compile(
    r"^(?P<base>.+?_h265)_re(?P<num>\d*)$", re.IGNORECASE
)


def is_h265_suffixed_mp4_stem(stem: str) -> bool:
  """判斷 MP4 原檔主幹是否本身已含 _h265 或 _h265_re* 後綴"""
  if stem.casefold().endswith("_h265"):
    return True
  return bool(_MP4_RE_SUFFIX_RE.match(stem))


def get_default_output_mp4_path(src_path: Path) -> Path:
  """計算來源檔預設輸出 .mp4 路徑（以保護原始檔為原則）：
  - 一般 MP4：加上 _h265（如 clip.mp4 -> clip_h265.mp4）
  - 原檔名已含 _h265 後綴：加上 _re（如 clip_h265.mp4 -> clip_h265_re.mp4）
  - 原檔名已含 _h265_re* 後綴：遞增 _re 編號（如 clip_h265_re.mp4 -> clip_h265_re2.mp4），避免產生 _h265_re_h265
  """
  if src_path.suffix.lower() == ".mp4":
    stem = src_path.stem
    m = _MP4_RE_SUFFIX_RE.match(stem)
    if m is not None:
      next_num = (int(m.group("num")) + 1) if m.group("num") else 2
      return src_path.with_name(f"{m.group('base')}_re{next_num}.mp4")
    if stem.casefold().endswith("_h265"):
      return src_path.with_name(f"{stem}_re.mp4")
    return src_path.with_name(f"{stem}_h265.mp4")
  return src_path.with_suffix(".mp4")


def _norm_path_key(p: Path) -> str:
  """純記憶體正規化路徑鍵值（零磁碟 I/O，不觸發休眠磁碟喚醒），供同路徑比對與保護使用"""
  try:
    return os.path.normcase(os.path.abspath(str(p)))
  except OSError:
    return os.path.normcase(str(p))


def _is_same_file_path(p1: Path, p2: Path) -> bool:
  """安全比對兩個路徑是否指向同一實體檔案"""
  return _norm_path_key(p1) == _norm_path_key(p2)


_TRANSIENT_DISK_WINERRORS = frozenset({
    2,     # ERROR_FILE_NOT_FOUND (USB re-enum spin-up)
    3,     # ERROR_PATH_NOT_FOUND
    15,    # ERROR_INVALID_DRIVE
    21,    # ERROR_NOT_READY (HDD spinning up)
    31,    # ERROR_GEN_FAILURE
    53,    # ERROR_BAD_NETPATH
    55,    # ERROR_DEV_NOT_EXIST
    59,    # ERROR_UNEXP_NET_ERR
    64,    # ERROR_NETNAME_DELETED
    121,   # ERROR_SEM_TIMEOUT
    170,   # ERROR_BUSY
    433,   # ERROR_NO_SUCH_DEVICE
    1117,  # ERROR_IO_DEVICE
    1167,  # ERROR_DEVICE_NOT_CONNECTED
    1203,  # ERROR_NO_NET_OR_BAD_PATH
    1222,  # ERROR_NO_NETWORK
    1231,  # ERROR_NETWORK_UNREACHABLE
    1232,  # ERROR_HOST_UNREACHABLE
    1385,  # ERROR_LOGON_TYPE_NOT_GRANTED / network reconnect
    1920,  # ERROR_CANT_ACCESS_FILE
})
_TRANSIENT_DISK_ERRNOS = frozenset(
    e
    for e in (
        errno.EAGAIN,
        errno.EBUSY,
        errno.EIO,
        errno.ENODEV,
        errno.ENXIO,
        errno.ETIMEDOUT,
        getattr(errno, "EHOSTUNREACH", None),
        getattr(errno, "ENETUNREACH", None),
    )
    if e is not None
)
_TRANSIENT_DISK_MSG_HINTS = (
    "device is not ready",
    "not ready",
    "i/o device error",
    "input/output error",
    "i/o error",
    "semaphore timeout",
    "network path was not found",
    "network name is no longer available",
    "device which does not exist",
    "timed out",
    "裝置未就緒",
    "i/o 裝置錯誤",
)


class _DriveWakeState:
  __slots__ = ("last_ready_ts", "in_flight_event", "is_slow_waking")

  def __init__(self):
    self.last_ready_ts: float = 0.0
    self.in_flight_event: threading.Event | None = None
    self.is_slow_waking: bool = False


_DRIVE_WAKE_LOCK = threading.Lock()
_DRIVE_WAKE_STATES: dict[str, _DriveWakeState] = {}


def get_volume_key(path: Path) -> tuple[str, str]:
  """純字串解析路徑所屬磁碟／網路分享根鍵值，回傳 (norm_vol_root, display_label)"""
  try:
    raw = os.path.abspath(str(path))
  except OSError:
    raw = str(path)
  if raw.startswith("\\\\?\\UNC\\"):
    raw = "\\\\" + raw[8:]
  elif raw.startswith("\\\\?\\"):
    raw = raw[4:]

  if sys.platform == "win32" or (len(raw) >= 2 and raw[1] == ":" and raw[0].isalpha()):
    drv, _ = os.path.splitdrive(raw)
    if drv:
      if drv.startswith("\\\\"):
        return os.path.normcase(drv.rstrip("\\") + "\\"), drv.rstrip("\\")
      vol_root = drv.upper() + "\\"
      return os.path.normcase(vol_root), drv.upper()
    return os.path.normcase(raw[:3] or "/"), raw[:2] or "/"

  parts = Path(raw).parts
  if len(parts) >= 3 and parts[0] == "/" and parts[1] in ("mnt", "media", "Volumes"):
    root = "/" + "/".join(parts[1:3])
    return root, root
  return "/", "/"


def is_volume_warm(
    path: Path, fresh_sec: float = DRIVE_WAKE_FRESH_SEC
) -> bool:
  """檢查該路徑所屬磁碟近期是否已正常回應（免做磁碟 I/O，可安全於 UI 主執行緒呼叫）"""
  vol_key, _ = get_volume_key(path)
  now = time.monotonic()
  with _DRIVE_WAKE_LOCK:
    st = _DRIVE_WAKE_STATES.get(vol_key)
    return st is not None and st.last_ready_ts > 0.0 and (now - st.last_ready_ts) < fresh_sec


def mark_volume_awake(path: Path) -> None:
  """記錄磁碟目前處於清醒就緒狀態"""
  vol_key, _ = get_volume_key(path)
  now = time.monotonic()
  with _DRIVE_WAKE_LOCK:
    st = _DRIVE_WAKE_STATES.get(vol_key)
    if st is None:
      st = _DriveWakeState()
      _DRIVE_WAKE_STATES[vol_key] = st
    st.last_ready_ts = now


def invalidate_volume_awake(path: Path) -> None:
  """發生暫態磁碟錯誤時清除該磁碟的活躍快取，促使下次存取重新喚醒驗證"""
  vol_key, _ = get_volume_key(path)
  with _DRIVE_WAKE_LOCK:
    st = _DRIVE_WAKE_STATES.get(vol_key)
    if st is not None:
      st.last_ready_ts = 0.0


def is_transient_disk_error(exc: BaseException) -> bool:
  """判斷例外是否屬於磁碟休眠喚醒中、USB 外接碟重連或網路磁碟暫態 I/O 錯誤"""
  winerr = getattr(exc, "winerror", None)
  if isinstance(winerr, int) and winerr in _TRANSIENT_DISK_WINERRORS:
    return True
  err_no = getattr(exc, "errno", None)
  if isinstance(err_no, int) and err_no in _TRANSIENT_DISK_ERRNOS:
    return True
  msg_l = str(exc).lower()
  if any(h in msg_l for h in _TRANSIENT_DISK_MSG_HINTS):
    return True
  cause = getattr(exc, "__cause__", None) or getattr(exc, "__context__", None)
  if cause is not None and cause is not exc:
    return is_transient_disk_error(cause)
  return False


def _probe_path_once(
    path: Path, vol_root: str, require_file: bool
) -> tuple[str, Exception | None]:
  """單次實體檔案／磁區探測（必要時讀入首 1 byte 確保碟片馬達真正喚醒且可讀取）"""
  try:
    st = os.stat(path)
    if require_file:
      import stat as _stat_mod
      if not _stat_mod.S_ISREG(st.st_mode):
        return "missing", None
      with open(path, "rb") as f:
        f.read(1)
    return "ready", None
  except FileNotFoundError as exc:
    # 若磁區根目錄本身瞬間可達，代表磁碟已清醒、檔案確實不存在，無須白等喚醒
    try:
      t0 = time.monotonic()
      vol_ok = os.path.exists(vol_root)
      dt = time.monotonic() - t0
      if vol_ok and dt < 0.25:
        return "missing", exc
    except OSError:
      pass
    return "retry", exc
  except OSError as exc:
    if is_transient_disk_error(exc):
      return "retry", exc
    return "error", exc
  except Exception as exc:
    return "error", exc


def ensure_path_ready_for_io(
    path: Path,
    require_file: bool = True,
    timeout_sec: float = DRIVE_WAKE_TIMEOUT_SEC,
    notify_delay_sec: float = DRIVE_WAKE_NOTIFY_DELAY_SEC,
    cancel_check=None,
    on_waking=None,
    force_probe: bool = False,
) -> tuple[str, bool]:
  """磁區級單飛喚醒閘門：
  - 磁碟剛活躍過（DRIVE_WAKE_FRESH_SEC 內）且非 force_probe 時直接通過，零額外延遲
  - 多執行緒同時存取同一休眠磁碟時合併為單一喚醒探測，避免同時轟炸硬碟造成當機
  - 探測置於獨立守護執行緒中，呼叫端每 50ms 檢查 cancel_check，切換預覽或按下中斷可立即返回
  回傳 (status, notified_waking)，status 為 'ready' | 'missing' | 'cancelled' | 'timeout'
  """
  vol_key, vol_label = get_volume_key(path)
  if cancel_check is not None and cancel_check():
    return "cancelled", False

  if not force_probe and is_volume_warm(path):
    return "ready", False

  notified = False

  def _notify_once():
    nonlocal notified
    if not notified:
      notified = True
      if on_waking is not None:
        try:
          on_waking(vol_label)
        except Exception:
          pass

  deadline = time.monotonic() + max(1.0, float(timeout_sec))

  while True:
    if cancel_check is not None and cancel_check():
      return "cancelled", notified

    wait_event: threading.Event | None = None
    is_leader = False
    with _DRIVE_WAKE_LOCK:
      st = _DRIVE_WAKE_STATES.get(vol_key)
      if st is None:
        st = _DriveWakeState()
        _DRIVE_WAKE_STATES[vol_key] = st
      now = time.monotonic()
      if (
          not force_probe
          and st.last_ready_ts > 0.0
          and (now - st.last_ready_ts) < DRIVE_WAKE_FRESH_SEC
      ):
        return "ready", notified
      if st.in_flight_event is not None:
        wait_event = st.in_flight_event
        if st.is_slow_waking:
          _notify_once()
      else:
        st.in_flight_event = threading.Event()
        st.is_slow_waking = False
        is_leader = True

    if not is_leader and wait_event is not None:
      wait_start = time.monotonic()
      while not wait_event.is_set():
        if cancel_check is not None and cancel_check():
          return "cancelled", notified
        now_w = time.monotonic()
        if now_w >= deadline:
          return "timeout", notified
        if (now_w - wait_start) >= notify_delay_sec:
          _notify_once()
        wait_event.wait(timeout=0.08)
      # 領頭執行緒結束後重新判斷磁區是否已就緒（若仍未就緒則接手重試）
      force_probe = False
      continue

    # 目前執行緒為此磁區的唯一喚醒領頭
    backoff_seq = (0.35, 0.5, 0.75, 1.0)
    attempt = 0
    leader_result = "timeout"
    try:
      while True:
        if cancel_check is not None and cancel_check():
          leader_result = "cancelled"
          break

        probe_done = threading.Event()
        probe_out: list[tuple[str, Exception | None]] = []

        def _probe_runner():
          try:
            res = _probe_path_once(path, vol_key, require_file)
          except Exception as exc:
            res = ("error", exc)
          probe_out.append(res)
          if res[0] in ("ready", "missing"):
            mark_volume_awake(path)
          probe_done.set()

        t_start = time.monotonic()
        threading.Thread(target=_probe_runner, daemon=True).start()

        while not probe_done.is_set():
          if cancel_check is not None and cancel_check():
            leader_result = "cancelled"
            break
          now_p = time.monotonic()
          if (now_p - t_start) >= notify_delay_sec:
            with _DRIVE_WAKE_LOCK:
              st_cur = _DRIVE_WAKE_STATES.get(vol_key)
              if st_cur is not None:
                st_cur.is_slow_waking = True
            _notify_once()
          if now_p >= deadline:
            leader_result = "timeout"
            break
          probe_done.wait(timeout=0.05)

        if not probe_done.is_set():
          break

        p_status, _p_exc = probe_out[0] if probe_out else ("error", None)
        if p_status == "ready":
          mark_volume_awake(path)
          leader_result = "ready"
          break
        if p_status == "missing":
          mark_volume_awake(path)
          leader_result = "missing"
          break
        if p_status == "retry":
          with _DRIVE_WAKE_LOCK:
            st_cur = _DRIVE_WAKE_STATES.get(vol_key)
            if st_cur is not None:
              st_cur.is_slow_waking = True
          _notify_once()
          now_r = time.monotonic()
          if now_r >= deadline:
            leader_result = "timeout"
            break
          sleep_dur = min(
              backoff_seq[min(attempt, len(backoff_seq) - 1)],
              max(0.05, deadline - now_r),
          )
          attempt += 1
          sleep_end = time.monotonic() + sleep_dur
          while time.monotonic() < sleep_end:
            if cancel_check is not None and cancel_check():
              leader_result = "cancelled"
              break
            time.sleep(min(0.08, max(0.01, sleep_end - time.monotonic())))
          if leader_result == "cancelled":
            break
          continue

        leader_result = "timeout"
        break
    finally:
      with _DRIVE_WAKE_LOCK:
        st_fin = _DRIVE_WAKE_STATES.get(vol_key)
        if st_fin is not None and st_fin.in_flight_event is not None:
          ev_to_set = st_fin.in_flight_event
          st_fin.in_flight_event = None
          st_fin.is_slow_waking = False
          ev_to_set.set()

    return leader_result, notified


def ensure_volumes_ready_for_paths(
    paths: list[Path],
    timeout_sec: float = DRIVE_WAKE_TIMEOUT_SEC,
    notify_delay_sec: float = DRIVE_WAKE_NOTIFY_DELAY_SEC,
    cancel_check=None,
    on_waking=None,
) -> bool:
  """對一組路徑涉及的每個不重複磁區先喚醒一次（免多執行緒同時衝擊休眠磁碟）；若被取消回傳 False"""
  seen_vols: set[str] = set()
  for p in paths:
    if cancel_check is not None and cancel_check():
      return False
    vol_key, _ = get_volume_key(p)
    if vol_key in seen_vols:
      continue
    seen_vols.add(vol_key)
    status, _ = ensure_path_ready_for_io(
        p,
        require_file=False,
        timeout_sec=timeout_sec,
        notify_delay_sec=notify_delay_sec,
        cancel_check=cancel_check,
        on_waking=on_waking,
    )
    if status == "cancelled":
      return False
  return True


def _normalize_win32_path_str(file_path: Path) -> tuple[str, bool]:
  """正規化 Windows 絕對路徑並判斷是否為 UNC 網路路徑"""
  raw = os.path.abspath(str(file_path))
  if raw.startswith("\\\\?\\UNC\\"):
    return "\\\\" + raw[8:], True
  if raw.startswith("\\\\?\\"):
    return raw[4:], False
  if raw.startswith("\\\\"):
    return raw, True
  return raw, False


def _extract_cstr_from_descriptor(buf: bytes, offset: int, limit: int) -> str:
  """從 STORAGE_DEVICE_DESCRIPTOR 偏移位置安全擷取 NUL 結尾 ASCII 字串"""
  if offset <= 0 or offset >= limit or offset >= len(buf):
    return ""
  end = buf.find(b"\x00", offset, min(limit, len(buf)))
  if end < 0:
    end = min(limit, len(buf))
  try:
    return buf[offset:end].decode("ascii", errors="ignore").strip()
  except Exception:
    return ""


def detect_virtual_drive(file_path: Path) -> tuple[bool, str]:
  """免系統管理員權限偵測檔案是否位於虛擬磁碟（SUBST / RAMDisk / VHD(X) / 雲端 FUSE / 加密磁區 / 網路磁碟）"""
  if sys.platform != "win32":
    return False, ""

  clean_path, is_unc = _normalize_win32_path_str(file_path)
  if is_unc:
    return True, "UNC"

  try:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetVolumePathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    k32.GetVolumePathNameW.restype = wintypes.BOOL
    k32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
    k32.GetDriveTypeW.restype = wintypes.UINT
    k32.QueryDosDeviceW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
    k32.QueryDosDeviceW.restype = wintypes.DWORD
    k32.GetVolumeInformationW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.DWORD),
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]
    k32.GetVolumeInformationW.restype = wintypes.BOOL
    k32.GetVolumeNameForVolumeMountPointW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.DWORD,
    ]
    k32.GetVolumeNameForVolumeMountPointW.restype = wintypes.BOOL
    k32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    k32.CreateFileW.restype = wintypes.HANDLE
    k32.DeviceIoControl.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.c_void_p,
    ]
    k32.DeviceIoControl.restype = wintypes.BOOL
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    k32.CloseHandle.restype = wintypes.BOOL

    # 1. 取得實際磁區掛載根目錄（相容磁碟代號與資料夾掛載點）
    vol_root_buf = ctypes.create_unicode_buffer(1024)
    if k32.GetVolumePathNameW(clean_path, vol_root_buf, len(vol_root_buf)):
      vol_root = vol_root_buf.value
    else:
      drv, _ = os.path.splitdrive(clean_path)
      if not drv:
        return False, ""
      vol_root = drv + "\\"

    # 2. 檢查 DriveType（RAMDisk / 網路磁碟 / 光碟機）
    dtype = int(k32.GetDriveTypeW(vol_root))
    if dtype == DRIVE_RAMDISK:
      return True, "RAMDisk"
    if dtype == DRIVE_REMOTE:
      return True, "NetworkDrive"
    if dtype == DRIVE_CDROM:
      return True, "CDROM"

    # 3. 檢查 DOS 裝置名稱（偵測 SUBST、ImDisk、Direct-IO RAMDisk、VeraCrypt、Dokan、WinFsp 等）
    drive_dos = vol_root.rstrip("\\")
    if len(drive_dos) == 2 and drive_dos[1] == ":":
      dev_buf = ctypes.create_unicode_buffer(1024)
      if k32.QueryDosDeviceW(drive_dos, dev_buf, len(dev_buf)):
        dev_name = dev_buf.value
        if dev_name.startswith("\\??\\"):
          return True, "SUBST"
        if dev_name and not dev_name.lower().startswith("\\device\\harddiskvolume"):
          short_dev = dev_name.rsplit("\\", 1)[-1] or dev_name
          return True, f"VirtualDevice:{short_dev}"

    # 4. 檢查檔案系統名稱（偵測雲端掛載 / FUSE / Dokan / WinFsp / VM 共享資料夾）
    fs_buf = ctypes.create_unicode_buffer(260)
    if k32.GetVolumeInformationW(
        vol_root, None, 0, None, None, None, fs_buf, len(fs_buf)
    ):
      fs_name = fs_buf.value.strip()
      if fs_name and fs_name.lower() not in _PHYSICAL_LOCAL_FS_NAMES:
        return True, f"VirtualFS:{fs_name}"

    # 5. 查詢底層儲存匯流排與裝置描述（偵測 VHD / VHDX 與 SCSI 模式 RAMDisk）
    vol_dev = ""
    if len(drive_dos) == 2 and drive_dos[1] == ":":
      vol_dev = f"\\\\.\\{drive_dos}"
    else:
      guid_buf = ctypes.create_unicode_buffer(260)
      if k32.GetVolumeNameForVolumeMountPointW(vol_root, guid_buf, len(guid_buf)):
        vol_dev = guid_buf.value.rstrip("\\")

    if vol_dev:
      invalid_handle = ctypes.c_void_p(-1).value
      handle = k32.CreateFileW(
          vol_dev,
          0,  # 零存取旗標，一般使用者權限即可查詢屬性
          0x3,  # FILE_SHARE_READ | FILE_SHARE_WRITE
          None,
          3,  # OPEN_EXISTING
          0,
          None,
      )
      if handle and handle != invalid_handle:
        try:
          query = struct.pack("<II4B", 0, 0, 0, 0, 0, 0)
          out_buf = ctypes.create_string_buffer(1024)
          returned = wintypes.DWORD(0)
          ok = k32.DeviceIoControl(
              handle,
              IOCTL_STORAGE_QUERY_PROPERTY,
              query,
              len(query),
              out_buf,
              len(out_buf),
              ctypes.byref(returned),
              None,
          )
          if ok and returned.value >= 32:
            raw_desc = out_buf.raw
            bus_type = struct.unpack_from("<I", raw_desc, 28)[0]
            if bus_type in (BUS_TYPE_VIRTUAL, BUS_TYPE_FILE_BACKED_VIRTUAL):
              return True, "VHD/VirtualDisk"
            vendor_off = struct.unpack_from("<I", raw_desc, 12)[0]
            product_off = struct.unpack_from("<I", raw_desc, 16)[0]
            vendor_s = _extract_cstr_from_descriptor(raw_desc, vendor_off, returned.value)
            product_s = _extract_cstr_from_descriptor(raw_desc, product_off, returned.value)
            combined_l = f"{vendor_s} {product_s}".lower()
            if any(h in combined_l for h in _RAMDISK_VENDOR_PRODUCT_HINTS):
              return True, f"RAMDisk:{product_s or vendor_s}"
        finally:
          k32.CloseHandle(handle)
  except Exception:
    return False, ""

  return False, ""


if sys.maxsize > 2**32:
  class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("wFunc", ctypes.c_uint),
        ("pFrom", ctypes.c_void_p),
        ("pTo", ctypes.c_void_p),
        ("fFlags", ctypes.c_uint16),
        ("fAnyOperationsAborted", ctypes.c_int),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_void_p),
    ]
else:
  class _SHFILEOPSTRUCTW(ctypes.Structure):
    _pack_ = 1
    _fields_ = [
        ("hwnd", ctypes.c_uint32),
        ("wFunc", ctypes.c_uint32),
        ("pFrom", ctypes.c_uint32),
        ("pTo", ctypes.c_uint32),
        ("fFlags", ctypes.c_uint16),
        ("fAnyOperationsAborted", ctypes.c_int32),
        ("hNameMappings", ctypes.c_uint32),
        ("lpszProgressTitle", ctypes.c_uint32),
    ]


def _send_to_recycle_bin_win32(file_path: Path) -> None:
  """透過 Windows 原生 SHFileOperationW 將檔案靜默移至資源回收筒（免額外套件、不彈窗提示）"""
  abs_path, _ = _normalize_win32_path_str(file_path)
  if len(abs_path) >= 255:
    try:
      k32 = ctypes.WinDLL("kernel32", use_last_error=True)
      k32.GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
      k32.GetShortPathNameW.restype = wintypes.DWORD
      short_buf = ctypes.create_unicode_buffer(1024)
      n_short = k32.GetShortPathNameW(abs_path, short_buf, len(short_buf))
      if 0 < n_short < len(short_buf):
        abs_path = short_buf.value
    except Exception:
      pass

  ole32 = None
  need_co_uninit = False
  try:
    ole32 = ctypes.WinDLL("ole32", use_last_error=True)
    ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    ole32.CoInitializeEx.restype = ctypes.c_int32
    ole32.CoUninitialize.argtypes = []
    ole32.CoUninitialize.restype = None
    hr = int(ole32.CoInitializeEx(None, COINIT_APARTMENTTHREADED))
    need_co_uninit = hr in (0, 1)
  except Exception:
    need_co_uninit = False

  try:
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    shell32.SHFileOperationW.argtypes = [ctypes.POINTER(_SHFILEOPSTRUCTW)]
    shell32.SHFileOperationW.restype = ctypes.c_int

    p_from_buf = ctypes.create_unicode_buffer(abs_path + "\0\0")
    op = _SHFILEOPSTRUCTW()
    op.hwnd = 0
    op.wFunc = FO_DELETE
    op.pFrom = ctypes.cast(p_from_buf, ctypes.c_void_p).value
    op.pTo = 0
    op.fFlags = (
        FOF_ALLOWUNDO
        | FOF_NOCONFIRMATION
        | FOF_NOERRORUI
        | FOF_SILENT
    )
    op.fAnyOperationsAborted = 0
    op.hNameMappings = 0
    op.lpszProgressTitle = 0

    res = int(shell32.SHFileOperationW(ctypes.byref(op)))
    if res != 0 or op.fAnyOperationsAborted:
      raise OSError(f"SHFileOperationW failed (code={res})")
    if file_path.exists():
      raise OSError("Source file still exists after recycle bin operation")
  finally:
    if need_co_uninit and ole32 is not None:
      try:
        ole32.CoUninitialize()
      except Exception:
        pass


def _send_to_trash_posix(file_path: Path) -> None:
  """非 Windows 平台移至系統垃圾桶（同磁區原子搬移，無垃圾桶支援時回退直接移除）"""
  if sys.platform == "darwin":
    trash_dir = Path.home() / ".Trash"
    if trash_dir.is_dir():
      dest = trash_dir / file_path.name
      idx = 1
      while dest.exists():
        dest = trash_dir / f"{file_path.stem} ({idx}){file_path.suffix}"
        idx += 1
      try:
        os.replace(file_path, dest)
        return
      except OSError:
        pass
  else:
    xdg_data = os.environ.get("XDG_DATA_HOME")
    trash_base = (
        Path(xdg_data) / "Trash"
        if xdg_data
        else (Path.home() / ".local" / "share" / "Trash")
    )
    files_dir = trash_base / "files"
    info_dir = trash_base / "info"
    try:
      files_dir.mkdir(parents=True, exist_ok=True)
      info_dir.mkdir(parents=True, exist_ok=True)
      if os.stat(file_path).st_dev == os.stat(files_dir).st_dev:
        dest = files_dir / file_path.name
        idx = 1
        while dest.exists():
          dest = files_dir / f"{file_path.stem} ({idx}){file_path.suffix}"
          idx += 1
        info_file = info_dir / f"{dest.name}.trashinfo"
        del_ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        info_file.write_text(
            f"[Trash Info]\nPath={file_path.resolve()}\nDeletionDate={del_ts}\n",
            encoding="utf-8",
        )
        os.replace(file_path, dest)
        return
    except OSError:
      pass
  file_path.unlink()


def delete_source_file(
    file_path: Path, delete_mode: str = DEFAULT_DELETE_MODE
) -> tuple[str, str]:
  """刪除已轉檔原檔：
  - delete_mode == 'direct'：直接永久刪除（回傳 ('direct', '')）
  - delete_mode == 'recycle_bin'：
    * 虛擬磁碟上的原檔：直接永久刪除（回傳 ('permanent', reason)）
    * 實體磁碟上的原檔：無提示移至系統資源回收筒（回傳 ('recycle_bin', '')）
  內含短暫重試以應對 Windows 剛釋放檔案控制代碼的瞬間鎖定。
  """
  use_direct = delete_mode == "direct"
  is_virtual, reason = (
      (False, "") if use_direct else detect_virtual_drive(file_path)
  )
  retry_delays = (0.08, 0.15, 0.25, 0.40)
  last_err: OSError | None = None
  done_result = (
      ("direct", "")
      if use_direct
      else (("permanent", reason) if is_virtual else ("recycle_bin", ""))
  )

  for attempt in range(len(retry_delays) + 1):
    try:
      if use_direct or is_virtual:
        file_path.unlink()
        return done_result
      if sys.platform == "win32":
        _send_to_recycle_bin_win32(file_path)
      else:
        _send_to_trash_posix(file_path)
      return done_result
    except FileNotFoundError:
      if attempt > 0:
        return done_result
      raise
    except OSError as exc:
      last_err = exc
      if not file_path.exists():
        return done_result
      if attempt < len(retry_delays):
        time.sleep(retry_delays[attempt])
        continue
      raise

  if last_err is not None:
    raise last_err
  return done_result


class _ManagedAVContainer:
  """綁定 PyAV 容器與底層大緩衝檔案物件，確保無論 context manager 或手動 close() 皆先關容器再完整沖刷關閉檔案句柄"""

  __slots__ = ("_container", "_file_obj", "_closed")

  def __init__(self, container, file_obj):
    self._container = container
    self._file_obj = file_obj
    self._closed = False

  def __enter__(self):
    return self

  def __exit__(self, exc_type, exc_val, exc_tb):
    self.close()
    return False

  def close(self) -> None:
    if self._closed:
      return
    self._closed = True
    container_exc: BaseException | None = None
    try:
      if self._container is not None:
        self._container.close()
    except BaseException as exc:
      container_exc = exc
    finally:
      fh = self._file_obj
      self._file_obj = None
      self._container = None
      if fh is not None:
        fh_exc: BaseException | None = None
        try:
          if hasattr(fh, "writable") and fh.writable():
            fh.flush()
        except BaseException as exc:
          fh_exc = exc
        finally:
          try:
            fh.close()
          except BaseException as exc:
            if fh_exc is None:
              fh_exc = exc
        if container_exc is None and fh_exc is not None:
          raise fh_exc
    if container_exc is not None:
      raise container_exc

  def __getattr__(self, name: str):
    return getattr(self._container, name)


def _safe_file_size(file_path: Path) -> int | None:
  """安全取得檔案位元組大小（失敗回傳 None）"""
  try:
    return int(file_path.stat().st_size)
  except OSError:
    return None


def _write_all_raw(raw_fh, data) -> int:
  """保證無緩衝 RawIO 將所有位元組完整寫出（處理作業系統偶發短寫入）"""
  mv = memoryview(data)
  total = len(mv)
  written = 0
  while written < total:
    n = raw_fh.write(mv[written:])
    if n is None or n <= 0:
      raise OSError("Short write on unbuffered output stream")
    written += n
  return written


def _compute_decode_queue_size(
    width: int, height: int, worker_count: int = 1
) -> int:
  """依輸出解析度與並行數動態調整解碼／編碼管線佇列深度，兼顧平順吞吐與記憶體上限"""
  area = max(1, int(width) * int(height))
  w = max(1, int(worker_count))
  if area <= 1920 * 1080:
    return 24 if w <= 2 else 16
  if area <= 2560 * 1440:
    return 16 if w <= 2 else 12
  return 12 if w <= 2 else 8


class _AsyncPrefetchReader:
  """背景非同步大塊預讀檔案包裝器：
  - 開檔與隨機跳轉（如 MP4 讀取檔尾 moov）期間採輕量小塊直讀，零浪費預讀
  - 進入順序解封裝後自動啟用背景執行緒雙槽乒乓預讀（單檔最高 2×32MB=64MB、4 檔併行 2×8MB=16MB）
  - FFmpeg AVIO 以 1MB 小塊從記憶體切片取用，縮短 GIL 持有時間並消除同步補讀造成的 FPS 腰斬抖動
  """

  def __init__(
      self,
      raw_fh,
      chunk_size: int,
      avio_buf_size: int = LARGE_IO_AVIO_READ_BYTES,
      file_size: int | None = None,
      max_chunks: int = 2,
  ):
    self._raw = raw_fh
    self._chunk_size = max(256 * 1024, int(chunk_size))
    self._avio_buf_size = max(64 * 1024, min(int(avio_buf_size), self._chunk_size))
    self._max_chunks = max(2, int(max_chunks))
    if file_size is not None and file_size >= 0:
      self._file_size = int(file_size)
    else:
      try:
        self._file_size = int(os.fstat(raw_fh.fileno()).st_size)
      except (OSError, AttributeError, ValueError):
        cur = raw_fh.tell()
        self._file_size = int(raw_fh.seek(0, os.SEEK_END))
        raw_fh.seek(cur, os.SEEK_SET)

    self._io_lock = threading.Lock()
    self._state_lock = threading.Lock()
    self._cond = threading.Condition(self._state_lock)

    self._pos: int = 0
    self._raw_pos: int = 0
    self._gen: int = 0
    self._chunks: deque[tuple[int, bytes]] = deque()
    self._prev_chunk: tuple[int, bytes] | None = None
    self._seq_bytes: int = 0
    self._seq_trigger_bytes: int = self._avio_buf_size * 2
    self._prefetch_enabled: bool = False
    self._prefetch_step: int = 0
    self._seek_miss_count: int = 0
    self._prefetch_disabled_by_seeks: bool = False
    self._next_fetch_pos: int = 0
    self._eof_reached: bool = False
    self._eof_offset: int = self._file_size
    self._err: BaseException | None = None
    self._closed: bool = False
    self._thread: threading.Thread | None = None

  def _ensure_thread_locked(self) -> None:
    if self._thread is None and not self._closed:
      t = threading.Thread(
          target=self._prefetch_worker,
          name="webp2mp4-async-reader",
          daemon=True,
      )
      self._thread = t
      t.start()

  def _next_prefetch_chunk_size_locked(self) -> int:
    """漸進放大預讀塊（首塊 4MB -> 16MB -> 目標塊大小），降低起步延遲且避免誤判短讀浪費"""
    step = self._prefetch_step
    self._prefetch_step = step + 1
    if step == 0:
      return min(self._chunk_size, 4 * 1024 * 1024)
    if step == 1:
      return min(self._chunk_size, 16 * 1024 * 1024)
    return self._chunk_size

  def _prefetch_worker(self) -> None:
    while True:
      with self._cond:
        while not self._closed:
          if (
              self._prefetch_enabled
              and not self._eof_reached
              and self._err is None
              and len(self._chunks) < self._max_chunks
          ):
            break
          self._cond.wait(timeout=0.1)
        if self._closed:
          return
        my_gen = self._gen
        fetch_pos = self._next_fetch_pos
        read_len = self._next_prefetch_chunk_size_locked()

      data = b""
      read_err: BaseException | None = None
      with self._io_lock:
        with self._state_lock:
          if self._closed or self._gen != my_gen or not self._prefetch_enabled:
            continue
        try:
          if self._raw_pos != fetch_pos:
            self._raw.seek(fetch_pos, os.SEEK_SET)
            self._raw_pos = fetch_pos
          raw_data = self._raw.read(read_len)
          data = raw_data if raw_data else b""
          self._raw_pos = fetch_pos + len(data)
        except BaseException as exc:
          read_err = exc

      with self._cond:
        if self._closed:
          return
        if self._gen != my_gen:
          continue
        if read_err is not None:
          self._err = read_err
          self._eof_reached = True
        elif not data:
          self._eof_reached = True
          self._eof_offset = fetch_pos
        else:
          self._chunks.append((fetch_pos, data))
          self._next_fetch_pos = fetch_pos + len(data)
        self._cond.notify_all()

  def _read_some(self, max_bytes: int) -> bytes:
    if max_bytes == 0:
      return b""
    while True:
      direct_pos: int | None = None
      direct_len: int = 0
      direct_gen: int = 0
      with self._cond:
        if self._closed:
          raise ValueError("I/O operation on closed file.")
        if self._err is not None:
          raise self._err

        # 若剛微幅往回跳至上一塊快取，直接命中避免清空預讀管線
        if self._prev_chunk is not None:
          p_start, p_data = self._prev_chunk
          if p_start <= self._pos < p_start + len(p_data):
            off = self._pos - p_start
            take = min(max_bytes, len(p_data) - off)
            out = p_data[off : off + take]
            self._pos += take
            self._seq_bytes += take
            return out

        # 清理已被越過的前段快取塊（保留最後 1 塊供輕微回跳命中）
        while self._chunks:
          c_start, c_data = self._chunks[0]
          if self._pos >= c_start + len(c_data):
            self._prev_chunk = self._chunks.popleft()
            self._cond.notify_all()
          else:
            break

        # 命中記憶體快取：直接切片回傳，零磁碟等待
        if self._chunks:
          c_start, c_data = self._chunks[0]
          if c_start <= self._pos < c_start + len(c_data):
            off = self._pos - c_start
            take = min(max_bytes, len(c_data) - off)
            out = c_data[off : off + take]
            self._pos += take
            self._seq_bytes += take
            if self._pos >= c_start + len(c_data):
              self._prev_chunk = self._chunks.popleft()
              self._cond.notify_all()
            return out

        if self._eof_reached and self._pos >= self._eof_offset:
          return b""

        if self._prefetch_enabled:
          if not self._chunks and self._next_fetch_pos != self._pos:
            self._gen += 1
            self._next_fetch_pos = self._pos
            self._eof_reached = False
            self._cond.notify_all()
          self._ensure_thread_locked()
          self._cond.wait(timeout=0.05)
          continue

        # 尚未確認進入連續解封裝前，以小塊同步直讀避免對檔尾 moov 探測造成預讀浪費
        direct_pos = self._pos
        direct_len = max(1, min(max_bytes, self._avio_buf_size))
        direct_gen = self._gen

      with self._io_lock:
        with self._state_lock:
          if self._closed:
            raise ValueError("I/O operation on closed file.")
          if self._gen != direct_gen or self._pos != direct_pos:
            continue
        if self._raw_pos != direct_pos:
          self._raw.seek(direct_pos, os.SEEK_SET)
          self._raw_pos = direct_pos
        raw_data = self._raw.read(direct_len)
        data = raw_data if raw_data else b""
        self._raw_pos = direct_pos + len(data)

      with self._cond:
        if self._closed:
          raise ValueError("I/O operation on closed file.")
        if self._gen != direct_gen or self._pos != direct_pos:
          continue
        if not data:
          self._eof_reached = True
          self._eof_offset = direct_pos
          return b""
        self._pos += len(data)
        self._seq_bytes += len(data)
        if (
            not self._prefetch_disabled_by_seeks
            and self._seq_bytes >= self._seq_trigger_bytes
            and self._pos < self._file_size
        ):
          self._prefetch_enabled = True
          self._prefetch_step = 0
          self._next_fetch_pos = self._pos
          self._eof_reached = False
          self._ensure_thread_locked()
          self._cond.notify_all()
        return data

  def read(self, size: int | None = -1) -> bytes:
    if size is None or size < 0:
      parts: list[bytes] = []
      while True:
        chunk = self._read_some(self._avio_buf_size)
        if not chunk:
          break
        parts.append(chunk)
      return b"".join(parts)
    if size == 0:
      return b""
    return self._read_some(int(size))

  def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
    off = int(offset)
    with self._cond:
      if self._closed:
        raise ValueError("I/O operation on closed file.")
      if whence == os.SEEK_SET:
        target = off
      elif whence == os.SEEK_CUR:
        if off == 0:
          return self._pos
        target = self._pos + off
      elif whence == os.SEEK_END:
        target = self._file_size + off
      else:
        raise ValueError(f"Invalid whence: {whence}")
      if target < 0:
        raise OSError(errno.EINVAL, "Invalid seek offset")
      if target == self._pos:
        return self._pos

      # 若跳轉目標仍在已預讀的記憶體視窗（含前 1 塊）內，直接重用快取不中斷預讀管線
      hit_cache = False
      if self._prev_chunk is not None:
        p_start, p_data = self._prev_chunk
        if p_start <= target < p_start + len(p_data):
          hit_cache = True
      if not hit_cache:
        for idx, (c_start, c_data) in enumerate(self._chunks):
          if c_start <= target < c_start + len(c_data):
            for _ in range(idx):
              self._prev_chunk = self._chunks.popleft()
            hit_cache = True
            break

      self._pos = target
      if hit_cache:
        self._cond.notify_all()
        return self._pos

      # 跳出快取視窗：若已啟用預讀後反覆發生大跨距隨機跳轉（非交錯 MP4），停用大塊預讀防止磁碟抖動
      if self._prefetch_enabled:
        self._seek_miss_count += 1
        if self._seek_miss_count >= 4:
          self._prefetch_disabled_by_seeks = True
      self._gen += 1
      self._chunks.clear()
      self._prev_chunk = None
      self._seq_bytes = 0
      self._prefetch_enabled = False
      self._prefetch_step = 0
      self._next_fetch_pos = target
      self._eof_reached = False
      self._cond.notify_all()
      return self._pos

  def tell(self) -> int:
    with self._state_lock:
      if self._closed:
        raise ValueError("I/O operation on closed file.")
      return self._pos

  def readable(self) -> bool:
    return True

  def writable(self) -> bool:
    return False

  def seekable(self) -> bool:
    return True

  def flush(self) -> None:
    pass

  @property
  def closed(self) -> bool:
    return self._closed

  def close(self) -> None:
    with self._cond:
      if self._closed:
        return
      self._closed = True
      self._gen += 1
      self._chunks.clear()
      self._prev_chunk = None
      self._cond.notify_all()
      thread = self._thread
      self._thread = None

    if thread is not None and thread.is_alive():
      thread.join(timeout=10.0)

    if self._io_lock.acquire(timeout=2.0):
      try:
        self._raw.close()
      finally:
        self._io_lock.release()
    else:
      try:
        self._raw.close()
      except OSError:
        pass


class _AsyncBufferedWriter:
  """背景非同步批次落盤檔案包裝器：
  - 順序寫入累積至 chunk_size 後交由獨立背景執行緒完整寫出，編碼迴圈不等待磁碟落盤
  - tell() 與無位移 seek(0, SEEK_CUR) 採 O(1) 邏輯位址回傳，絕不打斷 MP4 movenc 的批次聚合
  - 發生實際跳轉（如 MP4 結尾回寫 mdat 大小）、讀取、flush() 或 close() 時先完整排空佇列確保資料一致
  """

  def __init__(
      self,
      raw_fh,
      chunk_size: int,
      max_pending: int = 2,
  ):
    self._raw = raw_fh
    self._chunk_size = max(256 * 1024, int(chunk_size))
    self._max_pending = max(1, int(max_pending))

    self._io_lock = threading.Lock()
    self._state_lock = threading.Lock()
    self._cond = threading.Condition(self._state_lock)

    self._cur_buf = bytearray()
    self._pending: deque[bytes] = deque()
    self._writer_busy: bool = False
    self._logical_pos: int = 0
    self._logical_end: int = 0
    self._err: BaseException | None = None
    self._closed: bool = False
    self._thread: threading.Thread | None = None

  def _ensure_thread_locked(self) -> None:
    if self._thread is None and not self._closed:
      t = threading.Thread(
          target=self._writer_worker,
          name="webp2mp4-async-writer",
          daemon=True,
      )
      self._thread = t
      t.start()

  def _writer_worker(self) -> None:
    while True:
      with self._cond:
        while not self._pending and not self._closed:
          self._cond.wait(timeout=0.1)
        if not self._pending:
          if self._closed:
            return
          continue
        chunk = self._pending.popleft()
        self._writer_busy = True
        self._cond.notify_all()

      write_err: BaseException | None = None
      try:
        with self._io_lock:
          _write_all_raw(self._raw, chunk)
      except BaseException as exc:
        write_err = exc

      with self._cond:
        self._writer_busy = False
        if write_err is not None:
          if self._err is None:
            self._err = write_err
          self._pending.clear()
          self._cond.notify_all()
          return
        self._cond.notify_all()

  def _drain_sync(self) -> None:
    """將目前暫存與背景待寫佇列完整排空至實體檔案（跳轉、讀取、flush、close 前呼叫）"""
    with self._cond:
      if self._err is not None:
        raise self._err
      if self._cur_buf:
        if self._thread is None and not self._pending and not self._writer_busy:
          # 尚未啟用背景寫入執行緒的短尾段，直接同步寫出避免額外開執行緒
          tail = bytes(self._cur_buf)
          self._cur_buf.clear()
          self._state_lock.release()
          try:
            with self._io_lock:
              _write_all_raw(self._raw, tail)
          finally:
            self._state_lock.acquire()
          return
        self._pending.append(bytes(self._cur_buf))
        self._cur_buf.clear()
        self._ensure_thread_locked()
        self._cond.notify_all()
      while (self._pending or self._writer_busy) and self._err is None:
        self._cond.wait(timeout=0.05)
      if self._err is not None:
        raise self._err

  def write(self, data) -> int:
    mv = memoryview(data)
    n = len(mv)
    if n == 0:
      return 0

    in_place = False
    with self._cond:
      if self._closed:
        raise ValueError("I/O operation on closed file.")
      if self._err is not None:
        raise self._err
      if self._logical_pos < self._logical_end:
        in_place = True
      else:
        self._cur_buf.extend(mv)
        self._logical_pos += n
        self._logical_end = self._logical_pos
        if len(self._cur_buf) >= self._chunk_size:
          while len(self._pending) >= self._max_pending and self._err is None:
            self._cond.wait(timeout=0.05)
          if self._err is not None:
            raise self._err
          self._pending.append(bytes(self._cur_buf))
          self._cur_buf.clear()
          self._ensure_thread_locked()
          self._cond.notify_all()
        return n

    if in_place:
      self._drain_sync()
      with self._io_lock:
        written = _write_all_raw(self._raw, mv)
      with self._state_lock:
        self._logical_pos += written
        if self._logical_pos > self._logical_end:
          self._logical_end = self._logical_pos
      return written
    return n

  def read(self, size: int = -1) -> bytes:
    if self._closed:
      raise ValueError("I/O operation on closed file.")
    self._drain_sync()
    with self._io_lock:
      raw_data = self._raw.read(size)
      data = raw_data if raw_data else b""
    with self._state_lock:
      self._logical_pos += len(data)
    return data

  def seek(self, offset: int, whence: int = os.SEEK_SET) -> int:
    off = int(offset)
    with self._state_lock:
      if self._closed:
        raise ValueError("I/O operation on closed file.")
      if self._err is not None:
        raise self._err
      if whence == os.SEEK_CUR and off == 0:
        return self._logical_pos
      if whence == os.SEEK_SET and off == self._logical_pos:
        return self._logical_pos
      if (
          whence == os.SEEK_END
          and off == 0
          and self._logical_pos == self._logical_end
      ):
        return self._logical_pos

    self._drain_sync()
    with self._io_lock:
      new_pos = int(self._raw.seek(off, whence))
    with self._state_lock:
      self._logical_pos = new_pos
      if new_pos > self._logical_end:
        self._logical_end = new_pos
    return new_pos

  def tell(self) -> int:
    with self._state_lock:
      if self._closed:
        raise ValueError("I/O operation on closed file.")
      if self._err is not None:
        raise self._err
      return self._logical_pos

  def flush(self) -> None:
    if self._closed:
      return
    self._drain_sync()
    with self._io_lock:
      self._raw.flush()

  def writable(self) -> bool:
    return True

  def readable(self) -> bool:
    return True

  def seekable(self) -> bool:
    return True

  @property
  def closed(self) -> bool:
    return self._closed

  def close(self) -> None:
    drain_err: BaseException | None = None
    with self._state_lock:
      if self._closed:
        return
    try:
      self._drain_sync()
    except BaseException as exc:
      drain_err = exc
    with self._cond:
      self._closed = True
      self._cond.notify_all()
      thread = self._thread
      self._thread = None
    if thread is not None and thread.is_alive():
      thread.join(timeout=15.0)
    raw_err: BaseException | None = None
    try:
      with self._io_lock:
        try:
          self._raw.flush()
        finally:
          self._raw.close()
    except BaseException as exc:
      raw_err = exc
    if drain_err is not None:
      raise drain_err
    if self._err is not None:
      raise self._err
    if raw_err is not None:
      raise raw_err


def _compute_read_io_buffer_size(
    file_path: Path,
    file_size: int | None = None,
    worker_count: int = 1,
    max_bytes: int | None = None,
) -> int:
  """依來源檔案大小與並行數決定非同步預讀總記憶體預算（單檔最高 64MB、2 檔 32MB、3～4 檔 16MB）；小於門檻回傳 0"""
  sz = _safe_file_size(file_path) if file_size is None else int(file_size)
  if sz is None or sz <= 0:
    return 0
  buf_bytes = 0
  for threshold, tier_bytes in LARGE_IO_READ_TIERS:
    if sz >= threshold:
      buf_bytes = tier_bytes
      break
  if buf_bytes <= 0:
    return 0
  w_key = max(1, min(4, int(worker_count)))
  cap = LARGE_IO_READ_MAX_BY_WORKERS.get(w_key, 16 * 1024 * 1024)
  if max_bytes is not None and max_bytes > 0:
    cap = min(cap, int(max_bytes))
  return min(buf_bytes, cap)


def _compute_write_io_buffer_size(
    ref_source_bytes: int | None,
    worker_count: int = 1,
    max_bytes: int | None = None,
) -> int:
  """依參考來源總容量與並行數決定非同步落盤總緩衝預算（單檔最高 16MB、2 檔 8MB、3～4 檔 4MB）；小於門檻回傳 0"""
  if ref_source_bytes is None or ref_source_bytes <= 0:
    return 0
  buf_bytes = 0
  for threshold, tier_bytes in LARGE_IO_WRITE_TIERS:
    if ref_source_bytes >= threshold:
      buf_bytes = tier_bytes
      break
  if buf_bytes <= 0:
    return 0
  w_key = max(1, min(4, int(worker_count)))
  cap = LARGE_IO_WRITE_MAX_BY_WORKERS.get(w_key, 4 * 1024 * 1024)
  if max_bytes is not None and max_bytes > 0:
    cap = min(cap, int(max_bytes))
  return min(buf_bytes, cap)


def _container_opts_has_faststart(options: dict[str, str] | None) -> bool:
  """檢查輸出容器選項是否啟用 faststart（movenc shift_data 需實體路徑二次開檔，不可走自訂 PyIO）"""
  if not options:
    return False
  for k, v in options.items():
    if str(k).lower() == "movflags" and "faststart" in str(v).lower():
      return True
  return False


def _open_av_input_buffered(
    file_path: Path,
    format: str | None = None,
    options: dict[str, str] | None = None,
    file_size: int | None = None,
    worker_count: int = 1,
    max_bytes: int | None = None,
):
  """大檔非同步背景大塊預讀：雙槽乒乓總預算不變（單檔 2×32MB、4 檔 2×8MB），AVIO 端以 1MB 無阻塞切片取用，失敗回退字串路徑"""
  open_kwargs: dict[str, object] = {"mode": "r"}
  if format is not None:
    open_kwargs["format"] = format
  if options:
    open_kwargs["options"] = options

  total_budget = _compute_read_io_buffer_size(
      file_path,
      file_size=file_size,
      worker_count=worker_count,
      max_bytes=max_bytes,
  )
  if total_budget <= 0:
    return av.open(str(file_path), **open_kwargs)

  chunk_size = max(512 * 1024, total_budget // 2)
  avio_buf = min(LARGE_IO_AVIO_READ_BYTES, chunk_size)
  raw_fh = open(file_path, "rb", buffering=0)
  reader = _AsyncPrefetchReader(
      raw_fh,
      chunk_size=chunk_size,
      avio_buf_size=avio_buf,
      file_size=file_size,
      max_chunks=2,
  )
  try:
    container = av.open(reader, buffer_size=avio_buf, **open_kwargs)
    return _ManagedAVContainer(container, reader)
  except (FileNotFoundError, PermissionError, IsADirectoryError):
    try:
      reader.close()
    except OSError:
      pass
    raise
  except Exception:
    try:
      reader.close()
    except OSError:
      pass
    return av.open(str(file_path), **open_kwargs)


def _open_av_output_buffered(
    output_path: Path,
    format: str = "mp4",
    options: dict[str, str] | None = None,
    ref_source_bytes: int | None = None,
    worker_count: int = 1,
    max_bytes: int | None = None,
):
  """大檔非同步背景批次落盤：非 faststart 且達門檻時由背景執行緒分批寫出（單檔 2×8MB、4 檔 2×2MB），失敗回退字串路徑"""
  open_kwargs: dict[str, object] = {"mode": "w", "format": format}
  if options:
    open_kwargs["options"] = options

  total_budget = (
      0
      if _container_opts_has_faststart(options)
      else _compute_write_io_buffer_size(
          ref_source_bytes,
          worker_count=worker_count,
          max_bytes=max_bytes,
      )
  )
  if total_budget <= 0:
    return av.open(str(output_path), **open_kwargs)

  chunk_size = max(512 * 1024, total_budget // 2)
  avio_buf = min(LARGE_IO_AVIO_WRITE_BYTES, chunk_size)
  raw_fh = open(output_path, "w+b", buffering=0)
  writer = _AsyncBufferedWriter(raw_fh, chunk_size=chunk_size, max_pending=2)
  try:
    container = av.open(writer, buffer_size=avio_buf, **open_kwargs)
    return _ManagedAVContainer(container, writer)
  except (PermissionError, IsADirectoryError):
    try:
      writer.close()
    except OSError:
      pass
    raise
  except Exception:
    try:
      writer.close()
    except OSError:
      pass
    return av.open(str(output_path), **open_kwargs)


def _extract_packed_plane_bytes(av_frame, bpp: int) -> bytes:
  """從 packed 格式 VideoFrame (rgb24 / bgr0 / rgba) 擷取無 padding 之緊湊像素位元組"""
  w = int(av_frame.width)
  h = int(av_frame.height)
  plane = av_frame.planes[0]
  row_bytes = w * bpp
  expected = row_bytes * h
  stride = int(getattr(plane, "line_size", row_bytes) or row_bytes)
  raw = bytes(plane)
  if stride == row_bytes:
    return raw if len(raw) == expected else raw[:expected]
  mv = memoryview(raw)
  return b"".join(mv[y * stride : y * stride + row_bytes] for y in range(h))


def _extract_packed_plane_raw(av_frame, bpp: int) -> tuple[bytes, int]:
  """單次 C 層拷貝取出 packed plane 原始位元組並保留 SIMD stride，避免持有 GIL 逐列去填充"""
  w = int(av_frame.width)
  h = int(av_frame.height)
  plane = av_frame.planes[0]
  row_bytes = w * bpp
  stride = int(getattr(plane, "line_size", row_bytes) or row_bytes)
  raw = bytes(plane)
  if stride >= row_bytes and len(raw) >= stride * h:
    return raw, stride
  return _extract_packed_plane_bytes(av_frame, bpp), row_bytes


def _make_video_reformatter():
  """建立可跨影格複用的 PyAV VideoReformatter（避免每幀重複建構／銷毀 SwsContext）"""
  try:
    av_video = getattr(av, "video", None)
    av_ref_mod = getattr(av_video, "reformatter", None)
    ref_cls = getattr(av_ref_mod, "VideoReformatter", None)
    if ref_cls is not None:
      return ref_cls()
  except Exception:
    return None
  return None


def _write_packed_bytes_to_av_frame(
    av_frame,
    raw_bytes: bytes | memoryview,
    src_w: int,
    src_h: int,
    bpp: int,
    dst_w: int | None = None,
    dst_h: int | None = None,
    src_stride: int | None = None,
) -> None:
  """將 packed 像素緩衝寫入 av.VideoFrame（自動支援裁切、來源 stride 與 SIMD line_size 對齊）"""
  copy_w = src_w if dst_w is None else min(src_w, dst_w)
  copy_h = src_h if dst_h is None else min(src_h, dst_h)
  plane = av_frame.planes[0]
  row_tight = src_w * bpp
  src_row = (
      int(src_stride)
      if (src_stride is not None and int(src_stride) >= row_tight)
      else row_tight
  )
  copy_row = copy_w * bpp
  stride = int(getattr(plane, "line_size", copy_row) or copy_row)
  buf_size = int(getattr(plane, "buffer_size", stride * copy_h) or (stride * copy_h))
  if (
      src_row == stride
      and copy_row == row_tight
      and copy_h == src_h
      and len(raw_bytes) == buf_size
  ):
    plane.update(raw_bytes)
    return
  try:
    mv_dst = memoryview(plane)
    mv_src = memoryview(raw_bytes)
    for y in range(copy_h):
      s0 = y * src_row
      d0 = y * stride
      mv_dst[d0 : d0 + copy_row] = mv_src[s0 : s0 + copy_row]
  except Exception:
    pad = b"\x00" * max(0, stride - copy_row)
    mv_src = memoryview(raw_bytes)
    rows = [
        bytes(mv_src[y * src_row : y * src_row + copy_row]) + pad
        for y in range(copy_h)
    ]
    padded = b"".join(rows)
    if len(padded) < buf_size:
      padded += b"\x00" * (buf_size - len(padded))
    plane.update(padded[:buf_size])


class _RawFrameImage:
  """純 PyAV 輕量影格容器（支援原生 stride 零拷貝與原始解析度記錄，零 Pillow 依賴）"""

  __slots__ = ("width", "height", "fmt", "bpp", "data", "stride", "orig_size")

  def __init__(
      self,
      width: int,
      height: int,
      fmt: str,
      data: bytes,
      stride: int | None = None,
      orig_size: tuple[int, int] | None = None,
  ):
    self.width = int(width)
    self.height = int(height)
    self.fmt = "bgr0" if fmt == "bgr0" else "rgb24"
    self.bpp = 4 if self.fmt == "bgr0" else 3
    self.data = data
    row_bytes = self.width * self.bpp
    self.stride = (
        int(stride)
        if (stride is not None and int(stride) >= row_bytes)
        else row_bytes
    )
    self.orig_size = (
        (int(orig_size[0]), int(orig_size[1]))
        if orig_size is not None
        else (self.width, self.height)
    )

  @property
  def size(self) -> tuple[int, int]:
    return (self.width, self.height)

  def packed_bytes(self) -> bytes:
    """取得無行尾填充的緊湊像素位元組（僅於需要 tight buffer 的冷路徑呼叫）"""
    row_bytes = self.width * self.bpp
    expected = row_bytes * self.height
    if self.stride == row_bytes:
      return self.data if len(self.data) == expected else self.data[:expected]
    mv = memoryview(self.data)
    return b"".join(
        mv[y * self.stride : y * self.stride + row_bytes]
        for y in range(self.height)
    )

  def crop(self, box: tuple[int, int, int, int]) -> "_RawFrameImage":
    x0, y0, x1, y1 = box
    x0 = max(0, min(self.width, int(x0)))
    y0 = max(0, min(self.height, int(y0)))
    x1 = max(x0, min(self.width, int(x1)))
    y1 = max(y0, min(self.height, int(y1)))
    if x0 == 0 and y0 == 0 and x1 == self.width and y1 == self.height:
      return self
    cw = max(1, x1 - x0)
    ch = max(1, y1 - y0)
    row_stride = self.stride
    b0 = x0 * self.bpp
    b1 = x1 * self.bpp
    mv = memoryview(self.data)
    out = b"".join(
        mv[y * row_stride + b0 : y * row_stride + b1]
        for y in range(y0, y0 + ch)
    )
    return _RawFrameImage(cw, ch, self.fmt, out)

  def to_av_frame(self):
    frm = av.VideoFrame(self.width, self.height, self.fmt)
    _write_packed_bytes_to_av_frame(
        frm,
        self.data,
        self.width,
        self.height,
        self.bpp,
        src_stride=self.stride,
    )
    return frm

  def to_ppm_bytes(self) -> bytes:
    """轉為二進位 PPM (P6) 格式，供非 Windows 平台 tk.PhotoImage 原生顯示"""
    rgb_img = (
        self
        if self.fmt == "rgb24"
        else _resize_raw_image(self, self.width, self.height, "rgb24", fast=True)
    )
    hdr = f"P6\n{rgb_img.width} {rgb_img.height}\n255\n".encode("ascii")
    return hdr + rgb_img.packed_bytes()


def _av_frame_to_raw_image(
    av_frame,
    target_fmt: str = "rgb24",
    max_size: tuple[int, int] | None = None,
    interpolation: str = "BILINEAR",
    reformatter=None,
    preserve_stride: bool = False,
) -> _RawFrameImage:
  """透過 PyAV libswscale 將 VideoFrame 轉為獨立 _RawFrameImage（支援複用 VideoReformatter 與保留原生 stride）"""
  fmt = "bgr0" if target_fmt == "bgr0" else "rgb24"
  bpp = 4 if fmt == "bgr0" else 3
  fw = int(av_frame.width)
  fh = int(av_frame.height)
  tw, th = fw, fh
  if (
      max_size is not None
      and max_size[0] > 0
      and max_size[1] > 0
      and (fw > max_size[0] or fh > max_size[1])
  ):
    sc = min(max_size[0] / fw, max_size[1] / fh)
    tw = min(fw, max(2, int(round(fw * sc))))
    th = min(fh, max(2, int(round(fh * sc))))
  cur_fmt = str(getattr(getattr(av_frame, "format", None), "name", "") or "").lower()

  def _do_reformat(interp_name: str):
    if tw != fw or th != fh:
      if reformatter is not None:
        return reformatter.reformat(
            av_frame,
            width=tw,
            height=th,
            format=fmt,
            interpolation=interp_name,
        )
      return av_frame.reformat(
          width=tw, height=th, format=fmt, interpolation=interp_name
      )
    if cur_fmt != fmt:
      if reformatter is not None:
        return reformatter.reformat(
            av_frame, format=fmt, interpolation=interp_name
        )
      return av_frame.reformat(format=fmt, interpolation=interp_name)
    return av_frame

  try:
    conv = _do_reformat(interpolation)
  except (KeyError, ValueError):
    conv = _do_reformat("BILINEAR")

  if preserve_stride:
    raw_bytes, stride = _extract_packed_plane_raw(conv, bpp)
    return _RawFrameImage(
        tw, th, fmt, raw_bytes, stride=stride, orig_size=(fw, fh)
    )
  return _RawFrameImage(
      tw, th, fmt, _extract_packed_plane_bytes(conv, bpp), orig_size=(fw, fh)
  )


def _resize_raw_image(
    raw_img: _RawFrameImage,
    tw: int,
    th: int,
    target_fmt: str | None = None,
    fast: bool = False,
) -> _RawFrameImage:
  """透過 PyAV libswscale 縮放與轉換 _RawFrameImage（免依賴 Pillow）"""
  fmt = ("bgr0" if target_fmt == "bgr0" else "rgb24") if target_fmt else raw_img.fmt
  tw = max(1, int(tw))
  th = max(1, int(th))
  if raw_img.width == tw and raw_img.height == th and raw_img.fmt == fmt:
    return raw_img
  interp = "POINT" if fast else "BILINEAR"
  av_frm = raw_img.to_av_frame()
  if raw_img.width != tw or raw_img.height != th:
    conv = av_frm.reformat(width=tw, height=th, format=fmt, interpolation=interp)
  else:
    conv = av_frm.reformat(format=fmt, interpolation=interp)
  bpp = 4 if fmt == "bgr0" else 3
  return _RawFrameImage(tw, th, fmt, _extract_packed_plane_bytes(conv, bpp))


def compute_output_dimensions(
    src_w: int,
    src_h: int,
    scale_pct: int = 100,
    target_res: str | None = None,
    keep_aspect: bool = True,
    allow_upscale: bool = False,
) -> tuple[int, int]:
  """依「輸出比例」或「目標解析度（可選維持原檔比例）」計算偶數輸出寬高：
  - 啟用目標解析度時（於影片自動裁剪後以裁切結果尺寸判斷）：
    * 橫式／方形畫面 (src_w >= src_h)：目標解析度為傳統寬x高 (long_side x short_side)。
    * 直式畫面 (src_h > src_w)：目標解析度為高x寬 (short_side x long_side，例如 720P 為 720x1280)。
    * 未勾選「維持原檔比例」(keep_aspect=False)：依指定目標解析度強制縮放至 (target_w, target_h)，且封裝時不指定檔案比例。
    * 勾選「維持原檔比例」(keep_aspect=True)：內定不做放大 (allow_upscale=False)，若來源兩邊皆小於等於目標解析度則維持不縮放；
      若任一邊超過目標解析度，則等比例縮放至目標框內（雙邊皆不放大）。
  - 未啟用目標解析度：依原本輸出比例 (scale_pct) 計算偶數寬高。
  """
  if src_w <= 0 or src_h <= 0:
    return 2, 2

  base_w = max(2, (src_w // 2) * 2)
  base_h = max(2, (src_h // 2) * 2)

  if target_res and target_res in TARGET_RESOLUTION_SPECS:
    _, tw, th = TARGET_RESOLUTION_SPECS[target_res]
    short_side = max(2, (th // 2) * 2)
    long_side = max(2, (tw // 2) * 2)
    if src_h > src_w:
      target_w, target_h = short_side, long_side
    else:
      target_w, target_h = long_side, short_side

    # 未勾選「維持原檔比例」：依指定目標解析度強制縮放
    if not keep_aspect:
      return target_w, target_h

    # 勾選「維持原檔比例」且內定不做放大：來源兩邊皆小於等於目標解析度時，維持不縮放
    if not allow_upscale and base_w <= target_w and base_h <= target_h:
      return base_w, base_h

    if target_w * src_h <= target_h * src_w:
      dst_w = target_w
      raw_h = float(src_h) * (dst_w / float(src_w))
      dst_h = max(2, int(round(raw_h / 2.0)) * 2)
      if not allow_upscale:
        dst_h = min(dst_h, target_h, base_h)
      return dst_w, dst_h
    dst_h = target_h
    raw_w = float(src_w) * (dst_h / float(src_h))
    dst_w = max(2, int(round(raw_w / 2.0)) * 2)
    if not allow_upscale:
      dst_w = min(dst_w, target_w, base_w)
    return dst_w, dst_h

  if scale_pct == 100:
    return base_w, base_h
  sf = scale_pct / 100.0
  return (
      max(2, (int(round(base_w * sf)) // 2) * 2),
      max(2, (int(round(base_h * sf)) // 2) * 2),
  )


def format_output_size_spec(
    scale_pct: int,
    target_res: str | None,
    keep_aspect: bool,
    lang: str = DEFAULT_LANGUAGE,
    for_batch: bool = False,
) -> str:
  """格式化單檔與批次執行紀錄中的輸出尺寸設定描述"""
  if target_res and target_res in TARGET_RESOLUTION_SPECS:
    label = TARGET_RESOLUTION_SPECS[target_res][0]
    if for_batch:
      return tr(
          lang,
          "size_desc_target_keep" if keep_aspect else "size_desc_target",
          label=label,
      )
    return (
        f"{label}, {tr(lang, 'chk_keep_aspect')}" if keep_aspect else label
    )
  if for_batch:
    return tr(lang, "size_desc_scale", scale=scale_pct)
  return f"{scale_pct}%"


def estimate_webp_pixel_work(
    meta_raw: tuple[int | None, int | None, int] | None,
    frame_durations: list[int] | None,
    info_text: str = "",
    scale_pct: int = 100,
    media_extra: dict | None = None,
    target_res: str | None = None,
    keep_aspect: bool = True,
) -> float | None:
  """依預讀解析度、縮放比例／目標解析度與總幀數估算單檔轉檔像素工作量（寬 x 高 x 總幀數）"""
  src_w: int | None = None
  src_h: int | None = None
  if meta_raw is not None and meta_raw[0] and meta_raw[1]:
    src_w = int(meta_raw[0])
    src_h = int(meta_raw[1])
  elif info_text:
    first_part = info_text.split(" | ", 1)[0].strip()
    if "x" in first_part:
      parts = first_part.split("x", 1)
      if parts[0].isdigit() and parts[1].isdigit():
        w_val, h_val = int(parts[0]), int(parts[1])
        if w_val > 0 and h_val > 0:
          src_w, src_h = w_val, h_val

  if not src_w or not src_h:
    return None

  dst_w, dst_h = compute_output_dimensions(
      src_w,
      src_h,
      scale_pct=scale_pct,
      target_res=target_res,
      keep_aspect=keep_aspect,
  )

  est_v_frames = None
  if isinstance(media_extra, dict):
    ef = media_extra.get("est_frames")
    if isinstance(ef, (int, float)) and ef > 0:
      est_v_frames = int(ef)
  if est_v_frames is not None:
    n_frames = max(1, est_v_frames)
  else:
    n_frames = (
        len(frame_durations)
        if (frame_durations and len(frame_durations) > 1)
        else 1
    )
  return float(dst_w * dst_h * n_frames)


def fps_to_rate(fps: float | int | Fraction) -> Fraction:
  """將 FPS 轉為 PyAV 編碼器相容的精確 Fraction（完整保留 24000/1001、30000/1001、60000/1001 等標準分數）"""
  if isinstance(fps, Fraction):
    fv = float(fps)
    if 0.1 <= fv <= 240.0:
      ntsc = _match_ntsc_fps(fv)
      if ntsc is not None and (fps == ntsc[0] or fps.denominator > 1001):
        return ntsc[0]
      return fps
  val = max(0.1, min(240.0, float(fps)))
  ntsc = _match_ntsc_fps(val)
  if ntsc is not None:
    return ntsc[0]
  if abs(val - round(val)) < 0.005 and round(val) >= 1:
    return Fraction(int(round(val)), 1)
  return Fraction(max(1, int(round(val * 1000))), 1000)


def compute_libx265_thread_params(
    worker_count: int = 1, total_cores: int | None = None
) -> tuple[int, int]:
  """依 CPU 邏輯核心數與同時轉檔數切分 libx265 執行緒池，並保留系統核心避免多檔並行過度訂閱"""
  cores = max(
      1, int(total_cores if total_cores is not None else (os.cpu_count() or 4))
  )
  workers = max(1, int(worker_count))
  reserve = 2 if cores >= 6 else (1 if cores >= 3 else 0)
  usable_cores = max(1, cores - reserve)
  pool_threads = max(1, usable_cores // workers)
  frame_threads = 1 if pool_threads <= 2 else min(3, pool_threads)
  return pool_threads, frame_threads


def compute_avg_bitrate_params(avg_bitrate_kbps: int) -> tuple[int, int, int]:
  """依平均 bitrate (kbps) 計算內定 1 : 1.8 : 3.6 之 (b:v, maxrate, bufsize) bps 數值"""
  base_bps = int(avg_bitrate_kbps) * 1000
  maxrate_bps = int(round(base_bps * AVG_BITRATE_MAXRATE_RATIO))
  bufsize_bps = int(round(base_bps * AVG_BITRATE_BUFSIZE_RATIO))
  return base_bps, maxrate_bps, bufsize_bps


def build_libx265_rate_control(
    preset_key: str,
    avg_bitrate_kbps: int | None,
    worker_count: int = 1,
    total_cores: int | None = None,
) -> tuple[int | None, dict[str, str]]:
  """組裝 libx265 編碼選項；依同時轉檔數切分執行緒池（其餘沿用 libx265 原生預設），啟用平均 bitrate 時套用 1 : 1.8 : 3.6 (-b:v / -maxrate / -bufsize)"""
  pool_threads, frame_threads = compute_libx265_thread_params(
      worker_count=worker_count, total_cores=total_cores
  )
  opts: dict[str, str] = {
      "preset": preset_key,
      "x265-params": f"pools={pool_threads}:frame-threads={frame_threads}",
  }
  if avg_bitrate_kbps is not None and avg_bitrate_kbps > 0:
    bitrate_bps, maxrate_bps, bufsize_bps = compute_avg_bitrate_params(
        avg_bitrate_kbps
    )
    opts["maxrate"] = str(maxrate_bps)
    opts["bufsize"] = str(bufsize_bps)
    return bitrate_bps, opts
  return None, opts


_FFMPEG_CONTAINER_OPT_KEYS = frozenset({
    "movflags",
    "frag_duration",
    "frag_size",
    "min_frag_duration",
    "brand",
    "use_editlist",
})
_FFMPEG_IGNORED_CLI_KEYS = frozenset({
    "i",
    "y",
    "n",
    "f",
    "c",
    "codec",
    "vcodec",
    "acodec",
    "vn",
    "an",
    "sn",
    "dn",
    "map",
    "ss",
    "t",
    "to",
    "vf",
    "af",
    "filter_complex",
})
_BITRATE_VALUE_RE = re.compile(
    r"^(?P<num>\d+(?:\.\d+)?)\s*(?P<unit>[kKmMgG]?)(?:b(?:it)?/?s?)?$"
)


def _parse_ffmpeg_bitrate_bps(raw_val: str) -> int | None:
  m = _BITRATE_VALUE_RE.match(raw_val.strip())
  if not m:
    return None
  num = float(m.group("num"))
  unit = m.group("unit").lower()
  mult = 1
  if unit == "k":
    mult = 1000
  elif unit == "m":
    mult = 1_000_000
  elif unit == "g":
    mult = 1_000_000_000
  bps = int(round(num * mult))
  return bps if bps >= 0 else None


def parse_custom_ffmpeg_args(
    raw_args: str,
) -> tuple[dict[str, str], dict[str, str], dict[str, object]]:
  """解析使用者輸入的自訂 FFmpeg 參數（支援 -key val、--key val、key=val、-x265-params 等格式）"""
  stripped = (raw_args or "").strip()
  if not stripped:
    return {}, {}, {}

  tokens = shlex.split(stripped, posix=True)

  def _is_flag(tok: str) -> bool:
    return (
        len(tok) >= 2
        and tok.startswith("-")
        and not tok[1].isdigit()
        and tok[1] != "."
    )

  _CANONICAL_LOWER_KEYS = frozenset({
      "preset",
      "quality",
      "rc",
      "cq",
      "qp",
      "global_quality",
      "qp_i",
      "qp_p",
      "qvbr_quality_level",
      "maxrate",
      "bufsize",
      "x265-params",
      "pix_fmt",
      "b",
      "b:a",
      "faststart",
      *QSV_DEFAULT_OPTS.keys(),
  }) | _FFMPEG_CONTAINER_OPT_KEYS | _FFMPEG_IGNORED_CLI_KEYS

  def _norm_key(raw_k: str) -> str:
    k = raw_k.lstrip("-").strip()
    kl = k.lower()
    if kl.endswith(":v:0"):
      k = k[:-4]
      kl = kl[:-4]
    elif kl.endswith(":v"):
      k = k[:-2]
      kl = kl[:-2]
    if kl in ("vb", "bit_rate"):
      return "b"
    if kl == "ab":
      return "b:a"
    if kl == "rc_max_rate":
      return "maxrate"
    if kl == "rc_buffer_size":
      return "bufsize"
    if kl in _CANONICAL_LOWER_KEYS:
      return kl
    return k

  pairs: list[tuple[str, str]] = []
  idx = 0
  n = len(tokens)
  while idx < n:
    tok = tokens[idx]
    if "=" in tok and (
        _is_flag(tok) or (not tok.startswith("-") and tok.split("=", 1)[0])
    ):
      raw_k, val = tok.split("=", 1)
      key = _norm_key(raw_k)
      if not key:
        raise ValueError(f"Empty option key in '{tok}'")
      pairs.append((key, val))
      idx += 1
    elif _is_flag(tok):
      key = _norm_key(tok)
      if not key:
        raise ValueError(f"Empty option flag '{tok}'")
      if idx + 1 < n and not _is_flag(tokens[idx + 1]):
        val = tokens[idx + 1]
        idx += 2
      else:
        val = "1"
        idx += 1
      pairs.append((key, val))
    else:
      raise ValueError(f"Unexpected token '{tok}' (expected -option value or option=value)")

  codec_opts: dict[str, str] = {}
  container_opts: dict[str, str] = {}
  special: dict[str, object] = {}

  for key, val in pairs:
    if key in _FFMPEG_IGNORED_CLI_KEYS or key.startswith(("c:", "codec:")):
      continue
    if key == "pix_fmt":
      if val:
        special["pix_fmt"] = val
      continue
    if key == "b":
      bps = _parse_ffmpeg_bitrate_bps(val)
      if bps is not None:
        special["bit_rate"] = bps
      else:
        codec_opts["b"] = val
      continue
    if key == "faststart":
      container_opts["movflags"] = "+faststart"
      continue
    if key in _FFMPEG_CONTAINER_OPT_KEYS:
      container_opts[key] = val
      continue
    if key == "x265-params":
      prev = codec_opts.get("x265-params")
      codec_opts["x265-params"] = f"{prev}:{val}" if prev else val
    else:
      codec_opts[key] = val

  return codec_opts, container_opts, special


def extract_custom_container_options(custom_ffmpeg_args: str) -> dict[str, str]:
  """從自訂 FFmpeg 參數中擷取 MP4 容器封裝選項（如 -movflags +faststart）"""
  if not custom_ffmpeg_args or not custom_ffmpeg_args.strip():
    return {}
  _, container_opts, _ = parse_custom_ffmpeg_args(custom_ffmpeg_args)
  return container_opts


def _merge_x265_params(base_params: str, user_params: str) -> str:
  """合併內建 libx265 執行緒池參數與使用者自訂 x265-params；同名的子參數以自訂值取代"""
  u = user_params.strip(":")
  if not u:
    return base_params
  user_subkeys = {
      part.split("=", 1)[0].strip().lower()
      for part in u.split(":")
      if part.strip()
  }
  kept_base = []
  for part in base_params.split(":"):
    p = part.strip()
    if not p:
      continue
    subkey = p.split("=", 1)[0].strip().lower()
    if subkey in user_subkeys:
      continue
    kept_base.append(p)
  return ":".join(kept_base + [u]) if kept_base else u


def build_encoder_config(
    encoder_key: str,
    preset_key: str,
    avg_bitrate_kbps: int | None,
    worker_count: int = 1,
    total_cores: int | None = None,
    hw_caps: dict[str, dict[str, object]] | None = None,
    custom_ffmpeg_args: str = "",
    expected_frames: int | None = None,
) -> tuple[str, str, int | None, dict[str, str]]:
  """組裝編碼器名稱、像素格式、目標碼率與編碼參數（支援 CPU、硬體加速與自訂 FFmpeg 參數）"""
  key = encoder_key if encoder_key in ENCODER_SPECS else DEFAULT_ENCODER
  spec = ENCODER_SPECS[key]
  codec_name = str(spec["codec"])
  cap = (hw_caps or {}).get(key, {})
  pix_fmt = str(cap.get("pix_fmt") or spec["pix_fmts"][0])
  minimal_opts = bool(cap.get("minimal_opts", False))

  if key == "cpu":
    bitrate_bps, opts = build_libx265_rate_control(
        preset_key,
        avg_bitrate_kbps,
        worker_count=worker_count,
        total_cores=total_cores,
    )
  else:
    has_bitrate = avg_bitrate_kbps is not None and avg_bitrate_kbps > 0
    if has_bitrate and avg_bitrate_kbps is not None:
      bitrate_bps, maxrate_bps, bufsize_bps = compute_avg_bitrate_params(
          avg_bitrate_kbps
      )
    else:
      bitrate_bps = None
      maxrate_bps = None
      bufsize_bps = None
    opts = {}

    if key == "nvenc":
      if not minimal_opts:
        nvenc_presets = {
            "ultrafast": "p1",
            "veryfast": "p2",
            "fast": "p3",
            "medium": "p4",
            "slow": "p6",
            "veryslow": "p7",
        }
        opts["preset"] = nvenc_presets.get(preset_key, "p3")
      if has_bitrate and maxrate_bps is not None and bufsize_bps is not None:
        if not minimal_opts:
          opts["rc"] = "vbr"
        opts["maxrate"] = str(maxrate_bps)
        opts["bufsize"] = str(bufsize_bps)
      elif not minimal_opts:
        opts["rc"] = "vbr"
        opts["cq"] = "26"
    elif key == "qsv":
      if not minimal_opts:
        opts.update(QSV_DEFAULT_OPTS)
        qsv_presets = {
            "ultrafast": "veryfast",
            "veryfast": "veryfast",
            "fast": "fast",
            "medium": "medium",
            "slow": "slow",
            "veryslow": "veryslow",
        }
        opts["preset"] = qsv_presets.get(preset_key, "fast")
      if has_bitrate and maxrate_bps is not None and bufsize_bps is not None:
        opts["maxrate"] = str(maxrate_bps)
        opts["bufsize"] = str(bufsize_bps)
    elif key == "amf":
      if not minimal_opts:
        amf_qualities = {
            "ultrafast": "speed",
            "veryfast": "speed",
            "fast": "balanced",
            "medium": "balanced",
            "slow": "quality",
            "veryslow": "quality",
        }
        opts["quality"] = amf_qualities.get(preset_key, "balanced")
      if has_bitrate and maxrate_bps is not None and bufsize_bps is not None:
        if not minimal_opts:
          opts["rc"] = "vbr_peak"
        opts["maxrate"] = str(maxrate_bps)
        opts["bufsize"] = str(bufsize_bps)
      elif not minimal_opts:
        opts["rc"] = "cqp"
        opts["qp_i"] = "26"
        opts["qp_p"] = "26"
    elif key == "videotoolbox":
      if has_bitrate and maxrate_bps is not None and bufsize_bps is not None:
        opts["maxrate"] = str(maxrate_bps)
        opts["bufsize"] = str(bufsize_bps)

  user_specified_bv = False
  user_specified_la = False
  if custom_ffmpeg_args and custom_ffmpeg_args.strip():
    custom_codec_opts, _container_opts, special = parse_custom_ffmpeg_args(
        custom_ffmpeg_args
    )
    user_keys_lower = {k.lower() for k in custom_codec_opts}
    if "b" in user_keys_lower:
      user_specified_bv = True
    if "look_ahead" in user_keys_lower or "look_ahead_depth" in user_keys_lower:
      user_specified_la = True
    if "pix_fmt" in special:
      pix_fmt = str(special["pix_fmt"])
    if "bit_rate" in special:
      user_specified_bv = True
      bitrate_bps = int(special["bit_rate"])
      # 若手動指定之 -b:v 高於介面內定 maxrate 且未手動指定 maxrate/bufsize，移除過低的舊上限以免衝突
      if "maxrate" not in user_keys_lower and "maxrate" in opts:
        prev_maxrate_bps = _parse_ffmpeg_bitrate_bps(str(opts["maxrate"]))
        if prev_maxrate_bps is not None and bitrate_bps > prev_maxrate_bps:
          opts.pop("maxrate", None)
          if "bufsize" not in user_keys_lower:
            opts.pop("bufsize", None)

    if "x265-params" in custom_codec_opts:
      user_x265 = custom_codec_opts.pop("x265-params")
      if "x265-params" in opts:
        opts["x265-params"] = _merge_x265_params(opts["x265-params"], user_x265)
      else:
        opts["x265-params"] = user_x265

    # 自訂參數若含有與內定參數同名之鍵（不分大小寫），以自訂參數直接取代內定參數
    for ck, cv in custom_codec_opts.items():
      ck_l = ck.lower()
      for existing_k in [ek for ek in opts if ek.lower() == ck_l]:
        opts.pop(existing_k, None)
      opts[ck] = cv

    # NVENC 衝突排除：避免內定 cq=26 覆蓋自訂 -b:v、-rc cbr/constqp 或 -qp
    if key == "nvenc":
      user_set_rc = "rc" in user_keys_lower
      user_set_cq = "cq" in user_keys_lower
      user_set_qp = any(
          k in user_keys_lower
          for k in ("qp", "init_qpp", "init_qpi", "init_qpb")
      )
      if user_set_qp and not user_set_rc and not user_set_cq:
        opts["rc"] = "constqp"
      eff_rc = str(opts.get("rc", "")).lower()
      if not user_set_cq:
        if eff_rc and eff_rc not in ("vbr", "vbr_hq"):
          opts.pop("cq", None)
        elif user_specified_bv and bitrate_bps is not None and bitrate_bps > 0:
          opts.pop("cq", None)
      if user_set_rc and eff_rc == "constqp":
        if not user_specified_bv:
          bitrate_bps = None
        if "maxrate" not in user_keys_lower:
          opts.pop("maxrate", None)
        if "bufsize" not in user_keys_lower:
          opts.pop("bufsize", None)

    # AMD AMF 衝突排除：避免內定 rc=cqp + qp_i/qp_p=26 覆蓋自訂 -b:v、-rc qvbr/hqvbr/vbr_peak/cbr 或 -preset
    elif key == "amf":
      user_set_rc = "rc" in user_keys_lower
      user_set_qp = any(
          k in user_keys_lower for k in ("qp_i", "qp_p", "qp_b")
      )
      user_set_qvbr = "qvbr_quality_level" in user_keys_lower
      if "preset" in user_keys_lower and "quality" not in user_keys_lower:
        opts.pop("quality", None)
      if not user_set_rc and str(opts.get("rc", "")).lower() == "cqp":
        if user_set_qvbr and not user_set_qp:
          opts["rc"] = "qvbr"
        elif (
            user_specified_bv
            and bitrate_bps is not None
            and bitrate_bps > 0
            and not user_set_qp
        ):
          opts["rc"] = "vbr_peak"
      eff_rc = str(opts.get("rc", "")).lower()
      if eff_rc and eff_rc != "cqp":
        if "qp_i" not in user_keys_lower:
          opts.pop("qp_i", None)
        if "qp_p" not in user_keys_lower:
          opts.pop("qp_p", None)
      elif user_set_rc and eff_rc == "cqp":
        if not user_specified_bv:
          bitrate_bps = None
        if "maxrate" not in user_keys_lower:
          opts.pop("maxrate", None)
        if "bufsize" not in user_keys_lower:
          opts.pop("bufsize", None)

  # Intel QSV 短檔最佳化：未手動指定 look_ahead 時，依總幀數動態縮減 look_ahead_depth（<10 幀關閉 lookahead），降低顯存表面配置耗時
  if (
      key == "qsv"
      and not user_specified_la
      and expected_frames is not None
      and expected_frames > 0
      and "look_ahead_depth" in opts
  ):
    try:
      def_la_depth = int(opts["look_ahead_depth"])
    except ValueError:
      def_la_depth = 40
    if expected_frames < 10:
      opts.pop("look_ahead_depth", None)
      opts.pop("look_ahead", None)
    elif expected_frames < def_la_depth:
      opts["look_ahead_depth"] = str(max(10, int(expected_frames)))

  # Intel QSV 模式下同時存在 global_quality 與 maxrate 且未手動指定 -b:v 時：
  # 若 b:v 已嚴格小於 maxrate（如內定 1:1.8:3.6）則原樣保留；若缺漏或 >= maxrate，
  # 則依 1:1.8 比例推算 b:v（確保 b:v < maxrate 穩定進入 QVBR，避免誤切 CBR）
  if key == "qsv" and not user_specified_bv:
    has_global_quality = any(k.lower() == "global_quality" for k in opts)
    maxrate_val = next(
        (v for k, v in opts.items() if k.lower() == "maxrate"), None
    )
    if has_global_quality and maxrate_val is not None:
      eff_maxrate_bps = _parse_ffmpeg_bitrate_bps(str(maxrate_val))
      if (
          eff_maxrate_bps is not None
          and eff_maxrate_bps > 1
          and (bitrate_bps is None or bitrate_bps >= eff_maxrate_bps)
      ):
        bitrate_bps = max(
            1,
            min(
                eff_maxrate_bps - 1,
                int(round(eff_maxrate_bps / AVG_BITRATE_MAXRATE_RATIO)),
            ),
        )

  return codec_name, pix_fmt, bitrate_bps, opts


def _clear_aspect_ratio(obj) -> None:
  """清除串流／編碼器／影格上的 sample_aspect_ratio（設為 0/1），使 MP4 封裝時不指定檔案比例"""
  if obj is None or not hasattr(obj, "sample_aspect_ratio"):
    return
  for val in (Fraction(0, 1), None):
    try:
      obj.sample_aspect_ratio = val
      return
    except Exception:
      pass


def _reset_frame_pict_type(frame) -> None:
  """清除來源解碼影格殘留之 pict_type（設為 AV_PICTURE_TYPE_NONE=0），避免 Intel QSV (hevc_qsv) 誤判 FrameType 報錯"""
  if frame is None:
    return
  try:
    if getattr(frame, "pict_type", 0):
      frame.pict_type = 0
  except (AttributeError, TypeError, ValueError):
    pass


def _add_configured_video_stream(
    container,
    codec_name: str,
    rate,
    width: int,
    height: int,
    pix_fmt: str,
    bitrate_bps: int | None,
    stream_opts: dict[str, str],
    omit_aspect_ratio: bool = False,
):
  """建立視訊輸出串流並相容新舊版 PyAV 完整套用編碼器參數（bitrate_bps 為 None 時完全不傳遞 -b:v；omit_aspect_ratio=True 時不指定封裝檔案比例）"""
  opts_copy = dict(stream_opts) if stream_opts else {}
  try:
    stream = container.add_stream(codec_name, rate=rate, options=opts_copy)
  except TypeError:
    stream = container.add_stream(codec_name, rate=rate)
  stream.width = width
  stream.height = height
  stream.pix_fmt = pix_fmt
  if bitrate_bps is not None:
    try:
      stream.bit_rate = int(bitrate_bps)
    except Exception:
      pass
  cc = getattr(stream, "codec_context", None)
  if cc is not None and bitrate_bps is not None:
    try:
      cc.bit_rate = int(bitrate_bps)
    except Exception:
      pass
  if omit_aspect_ratio:
    _clear_aspect_ratio(stream)
    _clear_aspect_ratio(cc)
  if opts_copy:
    try:
      stream.options = dict(opts_copy)
    except Exception:
      pass
    if cc is not None:
      try:
        cc_opts = getattr(cc, "options", None)
        if isinstance(cc_opts, dict):
          cc_opts.update(opts_copy)
        else:
          cc.options = dict(opts_copy)
      except Exception:
        pass
  return stream


def _format_effective_encoder_log(
    lang: str,
    codec_name: str,
    bitrate_bps: int | None,
    stream_opts: dict[str, str],
) -> str:
  parts: list[str] = []
  if bitrate_bps is not None:
    parts.append(f"b:v={bitrate_bps}")
  parts.extend(f"{k}={v}" for k, v in stream_opts.items())
  params_text = ", ".join(parts) or "(none)"
  return tr(
      lang,
      "log_encoder_effective",
      codec=codec_name,
      params=params_text,
  )


def _check_unconsumed_encoder_options(
    stream,
    codec_name: str,
    lang: str,
    on_log,
) -> None:
  """編碼首幀開啟編碼器後，檢查是否有被 FFmpeg 忽略的未知參數並於紀錄視窗警告"""
  cc = getattr(stream, "codec_context", None)
  leftover = getattr(cc, "options", None) if cc is not None else None
  if isinstance(leftover, dict) and leftover:
    ignored_str = ", ".join(f"{k}={v}" for k, v in leftover.items())
    on_log(
        tr(
            lang,
            "log_encoder_ignored_opts",
            codec=codec_name,
            ignored=ignored_str,
        )
    )


def _parse_cached_hw_encoders(
    raw_cache: object,
) -> tuple[dict[str, dict[str, object]], str] | None:
  """驗證並還原設定檔內快取的硬體編碼器偵測結果（啟動零延遲解鎖編碼器按鈕）"""
  if not isinstance(raw_cache, dict):
    return None
  if raw_cache.get("platform") != sys.platform:
    return None
  raw_encs = raw_cache.get("encoders")
  if not isinstance(raw_encs, dict):
    return None
  parsed: dict[str, dict[str, object]] = {}
  valid_hw_keys = {k for k in ENCODER_KEYS if k != "cpu"}
  for k, v in raw_encs.items():
    if k not in valid_hw_keys or not isinstance(v, dict):
      continue
    pix_fmt = v.get("pix_fmt")
    if not isinstance(pix_fmt, str) or not pix_fmt.strip():
      continue
    parsed[k] = {
        "pix_fmt": pix_fmt.strip(),
        "minimal_opts": bool(v.get("minimal_opts", False)),
    }
  av_ver = raw_cache.get("av_version")
  return parsed, (av_ver if isinstance(av_ver, str) else "")


def _has_win32_system_dll(dll_name: str) -> bool:
  """僅以 SearchPathW 檢查系統路徑是否存在指定 DLL（不載入模組，缺漏時 0ms 跳過無效硬體探測）"""
  if sys.platform != "win32":
    return True
  try:
    k32 = ctypes.WinDLL("kernel32", use_last_error=False)
    k32.SearchPathW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.LPWSTR),
    ]
    k32.SearchPathW.restype = wintypes.DWORD
    return bool(k32.SearchPathW(None, dll_name, None, 0, None, None))
  except (OSError, AttributeError, ValueError):
    return True


def _probe_single_hw_encoder(encoder_key: str) -> dict[str, object] | None:
  """實際開啟硬體編碼器並試編 2 幀測試畫面，確認系統硬體與驅動真正可用"""
  spec = ENCODER_SPECS.get(encoder_key)
  if not spec:
    return None
  if sys.platform == "win32":
    is_64 = sys.maxsize > 2**32
    if encoder_key == "nvenc" and not _has_win32_system_dll(
        "nvEncodeAPI64.dll" if is_64 else "nvEncodeAPI.dll"
    ):
      return None
    if encoder_key == "amf" and not _has_win32_system_dll(
        "amfrt64.dll" if is_64 else "amfrt32.dll"
    ):
      return None
  _ensure_av()
  codec_name = str(spec["codec"])

  try:
    available_codecs = getattr(av, "codecs_available", None)
    if available_codecs is not None and codec_name not in available_codecs:
      return None
  except Exception:
    pass

  try:
    base_frame = av.VideoFrame(256, 256, "rgb24")
    _write_packed_bytes_to_av_frame(
        base_frame, b"\x00" * (256 * 256 * 3), 256, 256, 3
    )
  except Exception:
    return None

  rate = Fraction(30, 1)
  tb = Fraction(1, 30)
  pix_fmts = tuple(spec["pix_fmts"])
  primary_fmt = pix_fmts[0]
  attempts: list[tuple[str, bool]] = [(primary_fmt, False), (primary_fmt, True)]
  for alt_fmt in pix_fmts[1:]:
    attempts.append((alt_fmt, True))

  no_hw_hints = (
      "cannot load",
      "no capable",
      "not available",
      "no device",
      "not found",
      "not initialized",
      "function not implemented",
      "generic error in an external library",
      "operation not permitted",
      "unknown error",
      "failed to create",
  )

  for pix_fmt, minimal_opts in attempts:
    try:
      test_frame = base_frame.reformat(format=pix_fmt)
      _, _, bitrate_bps, opts = build_encoder_config(
          encoder_key,
          DEFAULT_PRESET,
          avg_bitrate_kbps=None,
          worker_count=1,
          hw_caps={
              encoder_key: {
                  "pix_fmt": pix_fmt,
                  "minimal_opts": minimal_opts,
              }
          },
          expected_frames=2,
      )
      buf = io.BytesIO()
      with av.open(buf, mode="w", format="mp4") as container:
        stream = _add_configured_video_stream(
            container,
            codec_name,
            rate=rate,
            width=256,
            height=256,
            pix_fmt=pix_fmt,
            bitrate_bps=bitrate_bps,
            stream_opts=opts,
        )

        pkts = []
        for pts in (0, 1):
          test_frame.pts = pts
          test_frame.time_base = tb
          pkts.extend(stream.encode(test_frame))
        pkts.extend(stream.encode(None))
        if not pkts:
          continue
        for pkt in pkts:
          container.mux(pkt)
      if buf.tell() > 0:
        return {"pix_fmt": pix_fmt, "minimal_opts": minimal_opts}
    except Exception as exc:
      err_l = str(exc).lower()
      if any(h in err_l for h in no_hw_hints):
        return None
      continue
  return None


def probe_hardware_encoders(
    keys: tuple[str, ...] = ENCODER_KEYS,
) -> dict[str, dict[str, object]]:
  """靜默偵測系統實際可用的硬體加速編碼器，回傳可用編碼器與最佳相容參數"""
  detected: dict[str, dict[str, object]] = {}
  hw_keys = [k for k in keys if k != "cpu"]
  if not hw_keys:
    return detected

  av_logging = getattr(av, "logging", None)
  prev_level = None
  if av_logging is not None:
    try:
      prev_level = av_logging.get_level()
      av_logging.set_level(getattr(av_logging, "PANIC", 0))
    except Exception:
      prev_level = None

  _ensure_av()
  try:
    for key in hw_keys:
      info = _probe_single_hw_encoder(key)
      if info is not None:
        detected[key] = info
  finally:
    if av_logging is not None and prev_level is not None:
      try:
        av_logging.set_level(prev_level)
      except Exception:
        pass

  return detected


def _mux_vfr_packet_core(
    container,
    packet,
    ms_tb: Fraction,
    pts_to_duration: dict[int, int],
    last_mux_dts: int | None,
) -> int | None:
  """於 VFR 模式下補齊精確影格停留時間 (duration) 並保護 DTS 單調遞增後寫入封裝"""
  if packet.time_base is None:
    packet.time_base = ms_tb

  if packet.pts is not None and packet.time_base == ms_tb:
    dur = pts_to_duration.pop(packet.pts, None)
    if dur is not None:
      packet.duration = dur

  if packet.dts is not None:
    if last_mux_dts is not None and packet.dts <= last_mux_dts:
      packet.dts = last_mux_dts + 1
      if packet.pts is not None and packet.pts < packet.dts:
        packet.pts = packet.dts
    last_mux_dts = packet.dts

  container.mux(packet)
  return last_mux_dts


_AAC_FAST_OPT_LOCK = threading.Lock()
_AAC_FAST_OPT_PROBED = False
_AAC_FAST_OPT_CACHED: tuple[str, str] | None = None


def _get_fast_aac_encoder_opt() -> tuple[str, str] | None:
  """免開啟編碼器、每行程僅查表一次，偵測原生 AAC 支援之高速編碼參數（FFmpeg 9.1: aac_nmr_speed=2；舊版: aac_coder=fast）"""
  global _AAC_FAST_OPT_PROBED, _AAC_FAST_OPT_CACHED
  if _AAC_FAST_OPT_PROBED:
    return _AAC_FAST_OPT_CACHED
  with _AAC_FAST_OPT_LOCK:
    if _AAC_FAST_OPT_PROBED:
      return _AAC_FAST_OPT_CACHED
    opt_pair: tuple[str, str] | None = None
    try:
      codec_cls = getattr(av, "Codec", None)
      if codec_cls is not None:
        aac_codec = codec_cls("aac", "w")
        opt_names = {
            str(getattr(o, "name", "") or "").lower()
            for o in (getattr(aac_codec, "options", None) or ())
        }
        if "aac_nmr_speed" in opt_names:
          opt_pair = ("aac_nmr_speed", "2")
        elif "aac_coder" in opt_names:
          opt_pair = ("aac_coder", "fast")
    except (AttributeError, TypeError, ValueError, RuntimeError):
      opt_pair = None
    _AAC_FAST_OPT_CACHED = opt_pair
    _AAC_FAST_OPT_PROBED = True
    return _AAC_FAST_OPT_CACHED


def _create_aac_output_stream(
    container,
    sample_rate: int,
    layout: str,
    audio_bitrate_kbps: int,
):
  """於 MP4 容器建立相容的原生 AAC 音訊串流並自動套用支援的高速參數（相容 PyAV 10~19+）"""
  valid_rates = (
      8000,
      11025,
      12000,
      16000,
      22050,
      24000,
      32000,
      44100,
      48000,
      64000,
      88200,
      96000,
  )
  sr = int(sample_rate) if int(sample_rate) in valid_rates else 48000
  lay = "mono" if layout == "mono" else "stereo"
  fast_opt = _get_fast_aac_encoder_opt()
  aac_opts = {fast_opt[0]: fast_opt[1]} if fast_opt is not None else {}
  try:
    if aac_opts:
      astream = container.add_stream(
          "aac", rate=sr, layout=lay, options=dict(aac_opts)
      )
    else:
      astream = container.add_stream("aac", rate=sr, layout=lay)
  except TypeError:
    try:
      astream = container.add_stream("aac", rate=sr, layout=lay)
    except TypeError:
      astream = container.add_stream("aac", rate=sr)
      try:
        astream.layout = lay
      except (AttributeError, TypeError, ValueError):
        pass
  astream.bit_rate = max(MIN_AUDIO_BITRATE_KBPS, int(audio_bitrate_kbps)) * 1000
  if aac_opts:
    try:
      astream.options = dict(aac_opts)
    except (AttributeError, TypeError, ValueError):
      pass
    a_cc = getattr(astream, "codec_context", None)
    if a_cc is not None:
      try:
        cc_opts = getattr(a_cc, "options", None)
        if isinstance(cc_opts, dict):
          cc_opts.update(aac_opts)
        else:
          a_cc.options = dict(aac_opts)
      except (AttributeError, TypeError, ValueError):
        pass
  return astream, sr, lay


def _create_aac_audio_resampler(
    layout: str, sample_rate: int, frame_size: int = 1024
):
  """建立對齊 AAC 幀長 (預設 1024 samples) 之音訊重採樣器，舊版 PyAV 不支援 frame_size 時自動回退"""
  fs = int(frame_size) if (frame_size and int(frame_size) > 0) else 1024
  try:
    return av.AudioResampler(
        format="fltp", layout=layout, rate=sample_rate, frame_size=fs
    )
  except TypeError:
    return av.AudioResampler(format="fltp", layout=layout, rate=sample_rate)


def _create_silent_audio_frame(
    num_samples: int, sample_rate: int, layout: str = "stereo"
):
  """建立指定取樣數的數位靜音 fltp 音訊影格（免 numpy）"""
  frame = av.AudioFrame(format="fltp", layout=layout, samples=int(num_samples))
  frame.sample_rate = int(sample_rate)
  zero_buf = b"\x00" * (int(num_samples) * 4)
  for plane in frame.planes:
    plane.update(zero_buf)
  return frame


def _normalize_resampled_frames(res) -> list:
  if res is None:
    return []
  if isinstance(res, list):
    return res
  return [res]


class _SourceDecodeError(RuntimeError):
  """標記來源解碼／解封裝階段發生的錯誤，避免誤判為硬體編碼器失敗而無效回退 CPU"""


def _is_corrupt_packet_error(exc: BaseException) -> bool:
  """判斷 PyAV 例外是否屬於單一損壞封包／無效輸入資料（AVERROR_INVALIDDATA，可安全略過繼續解碼）"""
  inv_cls = getattr(av, "InvalidDataError", None)
  if inv_cls is None:
    err_mod = getattr(av, "error", None)
    if err_mod is not None:
      inv_cls = getattr(err_mod, "InvalidDataError", None)
  if isinstance(inv_cls, type) and isinstance(exc, inv_cls):
    return True
  if getattr(exc, "errno", None) == 1094995529:
    return True
  msg = str(exc).lower()
  if "1094995529" in msg or "invalid data found when processing input" in msg:
    return True
  return False


def _decode_packet_safe(pkt) -> tuple[list, bool]:
  """容錯解碼單一封包：正常回傳 (frames, False)；遇損壞封包回傳 ([], True)"""
  try:
    return list(pkt.decode()), False
  except Exception as exc:
    if _is_corrupt_packet_error(exc):
      return [], True
    raise


def _iter_decoded_frames_safe(container, stream, stop_event=None):
  """以 demux + 單封包容錯解碼取代 container.decode()，遇損壞封包自動略過不中斷整支影片"""
  for pkt in container.demux(stream):
    if stop_event is not None and stop_event.is_set():
      return
    frames, _corrupt = _decode_packet_safe(pkt)
    for frm in frames:
      yield frm


def _extract_video_stream_rate(vs, container=None) -> Fraction | None:
  """從影片容器標頭讀取原生幀率（不掃描全檔影格；精確保留 24000/1001 等分數，標頭缺漏時由總幀數/時長推算）"""
  def _normalize_rate(val) -> Fraction | None:
    if val is None:
      return None
    try:
      fv = float(val)
      if not (0.1 <= fv <= 240.0):
        return None
      if isinstance(val, Fraction):
        return fps_to_rate(val)
      return fps_to_rate(fv)
    except Exception:
      return None

  for attr in ("average_rate", "base_rate", "guessed_rate"):
    rate = _normalize_rate(getattr(vs, attr, None))
    if rate is not None:
      return rate
  cc = getattr(vs, "codec_context", None)
  if cc is not None:
    rate = _normalize_rate(getattr(cc, "framerate", None))
    if rate is not None:
      return rate
  # 部分 VFR MP4 / WebM 的 base_rate 為時基 (如 1000 或 90000)，改由標頭 frames / duration 推算
  try:
    hdr_frames = int(getattr(vs, "frames", 0) or 0)
    if hdr_frames > 1:
      dur_sec: float | None = None
      if getattr(vs, "duration", None) and getattr(vs, "time_base", None):
        dv = float(vs.duration * vs.time_base)
        if dv > 0:
          dur_sec = dv
      if dur_sec is None and container is not None and getattr(container, "duration", None):
        dv = float(container.duration) / 1_000_000.0
        if dv > 0:
          dur_sec = dv
      if dur_sec is not None and dur_sec > 0:
        fv = hdr_frames / dur_sec
        if 0.1 <= fv <= 240.0:
          return fps_to_rate(fv)
  except Exception:
    pass
  return None


def _select_exact_video_timebase(
    src_vtb: Fraction | None,
    nominal_rate: Fraction | None,
) -> Fraction:
  """為「沿用來源幀率」選擇精確的 MP4 輸出視訊時基 (1/timescale)：
  - 確保 23.976 (24000/1001 -> 1/24000)、29.97 (1/30000)、59.94 (1/60000) 等每幀間隔皆為精確整數 ticks，
    避免 90 kHz 量化抖動造成 MediaInfo 誤判 VFR；同時維持 <= 90000（119.88 例外為 120000）以相容 Intel QSV 等硬體編碼器。
  """
  src_ts: int | None = None
  if src_vtb is not None:
    try:
      tb_f = Fraction(src_vtb)
      if tb_f.numerator == 1 and tb_f.denominator > 0:
        src_ts = tb_f.denominator
    except Exception:
      src_ts = None

  def _scale_ts_into_mp4_range(base_ts: int, max_ts: int = 90000) -> int:
    if base_ts >= 10000:
      return base_ts
    if base_ts * 1000 <= max_ts and base_ts * 1000 >= 10000:
      return base_ts * 1000
    if base_ts * 10 <= max_ts and base_ts * 10 >= 10000:
      return base_ts * 10
    ts = base_ts
    while ts < 10000:
      ts *= 2
    return ts

  if nominal_rate is not None and nominal_rate > 0:
    rate_f = Fraction(nominal_rate)
    num = rate_f.numerator
    den = rate_f.denominator

    # 1. 來源時基若已在 MP4 標準範圍 [10000, 90000] 且能整除幀率分子，直接 1:1 沿用
    if src_ts is not None and 10000 <= src_ts <= 90000 and (src_ts % num == 0):
      return Fraction(1, src_ts)

    # 2. 標準 NTSC 或整數／常見分數幀率：選擇同時能整除來源時基與幀率分子的精確時基
    is_clean_rate = (
        den == 1
        or (den == 1001 and num % 1000 == 0)
        or _match_ntsc_fps(float(rate_f)) is not None
        or (den <= 10 and num <= 2400)
    )
    if is_clean_rate:
      if src_ts is not None and src_ts <= 90000:
        combined = math.lcm(src_ts, num)
        if 10000 <= combined <= 90000:
          return Fraction(1, combined)
        if combined < 10000:
          scaled = _scale_ts_into_mp4_range(combined, max_ts=90000)
          if scaled <= 90000:
            return Fraction(1, scaled)
      if num <= 90000:
        return Fraction(1, _scale_ts_into_mp4_range(num, max_ts=90000))
      return Fraction(1, num)

  # 3. 非標準 VFR 或缺少幀率資訊：保留合理來源時基或回退 1/90000
  if src_ts is not None:
    if 10000 <= src_ts <= 90000:
      return Fraction(1, src_ts)
    if 0 < src_ts < 10000:
      scaled = _scale_ts_into_mp4_range(src_ts, max_ts=90000)
      if scaled <= 90000:
        return Fraction(1, scaled)
  return Fraction(1, 90000)


def _scan_border_bounds(
    means: bytes,
    acts: bytes,
    mean_th: int = AUTO_CROP_MEAN_THRESHOLD,
    act_th: int = AUTO_CROP_ACTIVE_BYTE_TH,
) -> tuple[int, int] | None:
  """沿單軸（列或行）由兩端向內掃描非黑框內容範圍，回傳 (lo, hi_exclusive)；全黑時回傳 None"""
  n = len(means)
  lo = 0
  while lo < n and means[lo] < mean_th and acts[lo] < act_th:
    lo += 1
  if lo >= n:
    return None
  hi = n - 1
  while hi >= lo and means[hi] < mean_th and acts[hi] < act_th:
    hi -= 1
  return lo, hi + 1


def _detect_rgb24_black_borders(
    rgb: bytes,
    w: int,
    h: int,
    mean_th: int = AUTO_CROP_MEAN_THRESHOLD,
    act_ratio: float = AUTO_CROP_ACTIVE_BYTE_TH / 255.0,
) -> tuple[int, int, int, int] | None:
  """免 Pillow / 免 NumPy 快速偵測緊湊 rgb24 影格有效畫面邊界 (x0, y0, x1, y1)；純黑影格回傳 None"""
  if w < 16 or h < 16:
    return 0, 0, w, h

  row_stride = w * 3
  act_lut = _AUTO_CROP_ACT_LUT

  def _row_is_black(y: int, x0: int, x1: int) -> bool:
    span = x1 - x0
    if span <= 0:
      return True
    x_step = max(1, span // 480)
    if x_step == 1:
      seg = rgb[y * row_stride + x0 * 3 : y * row_stride + x1 * 3]
      tr = seg.translate(act_lut)
      act_ch = tr.count(1)
      n_samp = span
      th_px = n_samp * act_ratio
      if act_ch >= max(1, int(th_px * 3)):
        return False
      if act_ch >= max(1, int(th_px)):
        if sum(seg) >= n_samp * 3 * (mean_th * 0.5):
          return False
        act_px = sum(1 for a, b, c in zip(tr[0::3], tr[1::3], tr[2::3]) if a or b or c)
        if act_px >= th_px:
          return False
      return sum(seg) < n_samp * 3 * mean_th
    step_b = 3 * x_step
    base = y * row_stride + x0 * 3
    end = y * row_stride + x1 * 3
    r = rgb[base:end:step_b]
    g = rgb[base + 1 : end + 1 : step_b]
    b = rgb[base + 2 : end + 2 : step_b]
    n_samp = len(r)
    if n_samp <= 0:
      return True
    rt = r.translate(act_lut)
    gt = g.translate(act_lut)
    bt = b.translate(act_lut)
    act_r, act_g, act_b = rt.count(1), gt.count(1), bt.count(1)
    th_px = n_samp * act_ratio
    if max(act_r, act_g, act_b) >= th_px:
      return False
    if act_r + act_g + act_b >= th_px:
      act_px = sum(1 for a, bb, c in zip(rt, gt, bt) if a or bb or c)
      if act_px >= th_px:
        return False
    return (sum(r) + sum(g) + sum(b)) < n_samp * 3 * mean_th

  def _col_is_black(x: int, y0: int, y1: int) -> bool:
    span = y1 - y0
    if span <= 0:
      return True
    y_step = max(1, span // 360)
    step_b = row_stride * y_step
    base = y0 * row_stride + x * 3
    end = y1 * row_stride + x * 3
    r = rgb[base:end:step_b]
    g = rgb[base + 1 : end + 1 : step_b]
    b = rgb[base + 2 : end + 2 : step_b]
    n_samp = len(r)
    if n_samp <= 0:
      return True
    rt = r.translate(act_lut)
    gt = g.translate(act_lut)
    bt = b.translate(act_lut)
    act_r, act_g, act_b = rt.count(1), gt.count(1), bt.count(1)
    th_px = n_samp * act_ratio
    if max(act_r, act_g, act_b) >= th_px:
      return False
    if act_r + act_g + act_b >= th_px:
      act_px = sum(1 for a, bb, c in zip(rt, gt, bt) if a or bb or c)
      if act_px >= th_px:
        return False
    return (sum(r) + sum(g) + sum(b)) < n_samp * 3 * mean_th

  def _scan_inward(limit: int, is_black_fn, step: int = 4) -> tuple[int, int] | None:
    lo = 0
    while lo < limit and is_black_fn(lo):
      lo += step
    if lo >= limit:
      for pos in range(max(0, limit - step), limit):
        if not is_black_fn(pos):
          lo = pos
          break
      else:
        return None
    elif lo > 0:
      back = max(0, lo - step + 1)
      while back < lo and is_black_fn(back):
        back += 1
      lo = back

    hi = limit - 1
    while hi >= lo and is_black_fn(hi):
      hi -= step
    if hi < lo:
      hi = lo
    else:
      fwd = min(limit - 1, hi + step - 1)
      while fwd > hi and is_black_fn(fwd):
        fwd -= 1
      hi = fwd
    return lo, hi + 1

  yb = _scan_inward(h, lambda y: _row_is_black(y, 0, w), step=4)
  if yb is None:
    return None
  y0, y1 = yb

  xb = _scan_inward(w, lambda x: _col_is_black(x, y0, y1), step=4)
  if xb is None:
    return None
  x0, x1 = xb

  if (x0 > 0 or x1 < w) and (x1 - x0) >= 16:
    yb2 = _scan_inward(y1 - y0, lambda dy: _row_is_black(y0 + dy, x0, x1), step=4)
    if yb2 is not None:
      y0, y1 = y0 + yb2[0], y0 + yb2[1]

  return x0, y0, x1, y1


_AUTO_CROP_LIMITED_Y_PIX_TH = 16 + int(round(AUTO_CROP_PIXEL_THRESHOLD * 219.0 / 255.0))
_AUTO_CROP_LIMITED_Y_MEAN_TH = 16 + int(round(AUTO_CROP_MEAN_THRESHOLD * 219.0 / 255.0))
_AUTO_CROP_LIMITED_Y_LUT = bytes(
    1 if i > _AUTO_CROP_LIMITED_Y_PIX_TH else 0 for i in range(256)
)
_PLANAR_8BIT_Y_FMTS = frozenset({
    "yuv420p",
    "nv12",
    "nv21",
    "yuv422p",
    "yuv444p",
    "yuvj420p",
    "yuvj422p",
    "yuvj444p",
    "gray",
})


def _detect_y_plane_black_borders(
    y_buf: bytes,
    w: int,
    h: int,
    stride: int,
    full_range: bool = False,
    act_ratio: float = AUTO_CROP_ACTIVE_BYTE_TH / 255.0,
) -> tuple[int, int, int, int] | None:
  """直接於 8-bit YUV 亮度平面偵測有效畫面邊界（免轉全尺寸 RGB24），純黑影格回傳 None"""
  if w < 16 or h < 16:
    return 0, 0, w, h

  mean_th = AUTO_CROP_MEAN_THRESHOLD if full_range else _AUTO_CROP_LIMITED_Y_MEAN_TH
  act_lut = _AUTO_CROP_ACT_LUT if full_range else _AUTO_CROP_LIMITED_Y_LUT

  def _row_is_black(y: int, x0: int, x1: int) -> bool:
    span = x1 - x0
    if span <= 0:
      return True
    x_step = max(1, span // 480)
    base = y * stride + x0
    end = y * stride + x1
    seg = y_buf[base:end:x_step] if x_step > 1 else y_buf[base:end]
    n_samp = len(seg)
    if n_samp <= 0:
      return True
    if seg.translate(act_lut).count(1) >= n_samp * act_ratio:
      return False
    return sum(seg) < n_samp * mean_th

  def _col_is_black(x: int, y0: int, y1: int) -> bool:
    span = y1 - y0
    if span <= 0:
      return True
    y_step = max(1, span // 360)
    seg = y_buf[y0 * stride + x : y1 * stride + x : stride * y_step]
    n_samp = len(seg)
    if n_samp <= 0:
      return True
    if seg.translate(act_lut).count(1) >= n_samp * act_ratio:
      return False
    return sum(seg) < n_samp * mean_th

  def _scan_inward(limit: int, is_black_fn, step: int = 4) -> tuple[int, int] | None:
    lo = 0
    while lo < limit and is_black_fn(lo):
      lo += step
    if lo >= limit:
      for pos in range(max(0, limit - step), limit):
        if not is_black_fn(pos):
          lo = pos
          break
      else:
        return None
    elif lo > 0:
      back = max(0, lo - step + 1)
      while back < lo and is_black_fn(back):
        back += 1
      lo = back

    hi = limit - 1
    while hi >= lo and is_black_fn(hi):
      hi -= step
    if hi < lo:
      hi = lo
    else:
      fwd = min(limit - 1, hi + step - 1)
      while fwd > hi and is_black_fn(fwd):
        fwd -= 1
      hi = fwd
    return lo, hi + 1

  yb = _scan_inward(h, lambda y: _row_is_black(y, 0, w), step=4)
  if yb is None:
    return None
  y0, y1 = yb

  xb = _scan_inward(w, lambda x: _col_is_black(x, y0, y1), step=4)
  if xb is None:
    return None
  x0, x1 = xb

  if (x0 > 0 or x1 < w) and (x1 - x0) >= 16:
    yb2 = _scan_inward(y1 - y0, lambda dy: _row_is_black(y0 + dy, x0, x1), step=4)
    if yb2 is not None:
      y0, y1 = y0 + yb2[0], y0 + yb2[1]

  return x0, y0, x1, y1


def detect_image_black_borders(
    frame_or_img,
) -> tuple[int, int, int, int] | None:
  """免 Pillow / 免 NumPy 偵測單張影格（優先直讀 8-bit YUV 亮度平面，其餘格式回退 RGB24）有效畫面邊界"""
  if isinstance(frame_or_img, _RawFrameImage):
    rgb_raw = (
        frame_or_img
        if frame_or_img.fmt == "rgb24"
        else _resize_raw_image(
            frame_or_img, frame_or_img.width, frame_or_img.height, "rgb24", fast=True
        )
    )
    return _detect_rgb24_black_borders(rgb_raw.packed_bytes(), rgb_raw.width, rgb_raw.height)
  fmt_name = str(
      getattr(getattr(frame_or_img, "format", None), "name", "") or ""
  ).lower()
  if fmt_name in _PLANAR_8BIT_Y_FMTS:
    try:
      w = int(frame_or_img.width)
      h = int(frame_or_img.height)
      plane0 = frame_or_img.planes[0]
      stride = int(getattr(plane0, "line_size", w) or w)
      raw_y = bytes(plane0)
      if stride >= w and len(raw_y) >= stride * h:
        cr = getattr(frame_or_img, "color_range", 0)
        is_full = fmt_name.startswith("yuvj") or fmt_name == "gray" or cr == 2
        return _detect_y_plane_black_borders(
            raw_y, w, h, stride, full_range=is_full
        )
    except Exception:
      pass
  raw_rgb = _av_frame_to_raw_image(frame_or_img, target_fmt="rgb24")
  return _detect_rgb24_black_borders(raw_rgb.data, raw_rgb.width, raw_rgb.height)


def finalize_auto_crop_box(
    src_w: int,
    src_h: int,
    union_box: tuple[int, int, int, int] | None,
) -> tuple[int, int, int, int] | None:
  """將多幀聯集邊界正規化為偶數裁切框 (x, y, crop_w, crop_h)；無黑框或異常過小時回傳 None"""
  if union_box is None or src_w < 16 or src_h < 16:
    return None

  ux0, uy0, ux1, uy1 = union_box
  ux0 = max(0, min(src_w, int(ux0)))
  uy0 = max(0, min(src_h, int(uy0)))
  ux1 = max(ux0, min(src_w, int(ux1)))
  uy1 = max(uy0, min(src_h, int(uy1)))

  if ux0 < AUTO_CROP_MIN_BAR_PX:
    ux0 = 0
  if (src_w - ux1) < AUTO_CROP_MIN_BAR_PX:
    ux1 = src_w
  if uy0 < AUTO_CROP_MIN_BAR_PX:
    uy0 = 0
  if (src_h - uy1) < AUTO_CROP_MIN_BAR_PX:
    uy1 = src_h

  # 向外對齊偶數像素，符合 YUV420p/NV12 色度取樣並避免吃掉有效畫面邊緣
  x = (ux0 // 2) * 2
  y = (uy0 // 2) * 2
  x_end = min(src_w, ((ux1 + 1) // 2) * 2)
  y_end = min(src_h, ((uy1 + 1) // 2) * 2)
  crop_w = ((x_end - x) // 2) * 2
  crop_h = ((y_end - y) // 2) * 2

  min_w = max(16, int(src_w * 0.15))
  min_h = max(16, int(src_h * 0.15))
  if crop_w < min_w or crop_h < min_h:
    return None

  even_src_w = (src_w // 2) * 2
  even_src_h = (src_h // 2) * 2
  if x == 0 and y == 0 and crop_w >= even_src_w and crop_h >= even_src_h:
    return None

  return x, y, crop_w, crop_h


def detect_video_black_borders(
    video_path: Path,
    src_w: int,
    src_h: int,
    dur_sec: float | None = None,
    stop_event=None,
    use_multithread: bool = True,
    container=None,
) -> tuple[int, int, int, int] | None:
  """對 MP4 / WebM 影片進行多時間點關鍵影格抽樣，偵測上下左右黑框並回傳 (x, y, crop_w, crop_h)"""
  if src_w < 16 or src_h < 16:
    return None

  union_box: tuple[int, int, int, int] | None = None
  sampled = 0

  def _consume_frame(frm) -> bool:
    """分析單張影格並更新聯集邊界；若四邊皆確定無黑框則回傳 True 提早結束"""
    nonlocal union_box, sampled
    if frm.width != src_w or frm.height != src_h:
      return False
    sampled += 1
    box = detect_image_black_borders(frm)
    if box is None:
      return False
    x0, y0, x1, y1 = box
    if union_box is None:
      union_box = (x0, y0, x1, y1)
    else:
      union_box = (
          min(union_box[0], x0),
          min(union_box[1], y0),
          max(union_box[2], x1),
          max(union_box[3], y1),
      )
    ux0, uy0, ux1, uy1 = union_box
    return (
        ux0 < AUTO_CROP_MIN_BAR_PX
        and (src_w - ux1) < AUTO_CROP_MIN_BAR_PX
        and uy0 < AUTO_CROP_MIN_BAR_PX
        and (src_h - uy1) < AUTO_CROP_MIN_BAR_PX
    )

  try:
    ctx_cm = (
        contextlib.nullcontext(container)
        if container is not None
        else av.open(str(video_path), mode="r")
    )
    with ctx_cm as container:
      if not container.streams.video:
        return None
      vs = container.streams.video[0]
      try:
        if use_multithread:
          vs.thread_type = "AUTO"
        else:
          vs.codec_context.thread_count = 1
      except Exception:
        pass
      v_tb = vs.time_base or Fraction(1, 90000)

      if dur_sec is not None and dur_sec >= 0.8:
        n_pts = AUTO_CROP_SAMPLE_COUNT
        if dur_sec < 3.0:
          n_pts = 4
        elif dur_sec < 8.0:
          n_pts = 6
        timestamps = [
            dur_sec * (0.10 + (0.80 * i / max(1, n_pts - 1)))
            for i in range(n_pts)
        ]
        seen_pts: set[int] = set()
        for ts_sec in timestamps:
          if stop_event is not None and stop_event.is_set():
            return None
          offset = int(round(ts_sec / float(v_tb)))
          try:
            container.seek(offset, backward=True, any_frame=False, stream=vs)
          except Exception:
            try:
              container.seek(int(round(ts_sec * 1_000_000)), backward=True)
            except Exception:
              continue
          with contextlib.closing(
              _iter_decoded_frames_safe(container, vs, stop_event=stop_event)
          ) as frm_iter:
            for frm in frm_iter:
              if stop_event is not None and stop_event.is_set():
                return None
              if frm.pts is not None:
                if frm.pts in seen_pts:
                  break
                seen_pts.add(frm.pts)
              if _consume_frame(frm):
                return None
              break

      # 若影片過短、無時長標頭或關鍵幀跳轉未取得足夠有效幀，從頭順序抽樣補齊
      if sampled < 2 and (stop_event is None or not stop_event.is_set()):
        try:
          container.seek(0)
        except Exception:
          pass
        frame_idx = 0
        with contextlib.closing(
            _iter_decoded_frames_safe(container, vs, stop_event=stop_event)
        ) as frm_iter:
          for frm in frm_iter:
            if stop_event is not None and stop_event.is_set():
              return None
            if frame_idx % 8 == 0:
              if _consume_frame(frm):
                return None
              if sampled >= AUTO_CROP_SAMPLE_COUNT:
                break
            frame_idx += 1
            if frame_idx >= 120:
              break
  except Exception:
    return None

  return finalize_auto_crop_box(src_w, src_h, union_box)


def _create_video_crop_graph(
    in_vs,
    src_frame,
    crop_box: tuple[int, int, int, int],
    clear_sar: bool = False,
):
  """建立 FFmpeg 原生 YUV 裁切濾鏡圖（免轉 RGB 直接高速裁剪；clear_sar=True 時同步清除影格 SAR）"""
  cx, cy, cw, ch = crop_box
  graph = av.filter.Graph()
  try:
    buf = graph.add_buffer(template=in_vs)
  except Exception:
    fmt = getattr(src_frame, "format", None)
    fmt_name = getattr(fmt, "name", str(fmt or "yuv420p"))
    tb = getattr(src_frame, "time_base", None) or getattr(in_vs, "time_base", None) or Fraction(1, 90000)
    buf = graph.add_buffer(
        width=src_frame.width,
        height=src_frame.height,
        format=fmt_name,
        time_base=tb,
    )
  crop_f = graph.add("crop", f"{cw}:{ch}:{cx}:{cy}")
  sink = graph.add("buffersink")
  buf.link_to(crop_f)
  if clear_sar:
    sar_f = graph.add("setsar", "0")
    crop_f.link_to(sar_f)
    sar_f.link_to(sink)
  else:
    crop_f.link_to(sink)
  graph.configure()
  return graph


def _compute_filter_threads(worker_count: int = 1) -> int:
  """依邏輯核心數與並行數計算 FFmpeg 濾鏡圖縮放執行緒數，避免多檔並行過度訂閱"""
  cores = max(1, int(os.cpu_count() or 4))
  workers = max(1, int(worker_count))
  if workers <= 1:
    return max(1, min(6, cores))
  return max(1, min(3, cores // workers))


def _create_video_preprocess_graph(
    in_vs,
    src_frame,
    crop_box: tuple[int, int, int, int] | None,
    dst_w: int,
    dst_h: int,
    target_pix_fmt: str,
    clear_sar: bool = False,
    worker_count: int = 1,
):
  """建立單趟多執行緒 FFmpeg 前處理濾鏡圖（視需要串接裁切 + Lanczos 縮放 + 像素格式轉換 + 去 SAR）"""
  graph = av.filter.Graph()
  try:
    graph.threads = _compute_filter_threads(worker_count)
  except Exception:
    pass

  fmt = getattr(src_frame, "format", None)
  fmt_name = str(getattr(fmt, "name", fmt or "yuv420p"))
  tb = (
      getattr(src_frame, "time_base", None)
      or getattr(in_vs, "time_base", None)
      or Fraction(1, 90000)
  )
  buf = graph.add_buffer(
      width=int(src_frame.width),
      height=int(src_frame.height),
      format=fmt_name,
      time_base=tb,
  )
  cur = buf
  cur_w = int(src_frame.width)
  cur_h = int(src_frame.height)

  if crop_box is not None:
    cx, cy, cw, ch = crop_box
    crop_f = graph.add("crop", f"{cw}:{ch}:{cx}:{cy}")
    cur.link_to(crop_f)
    cur = crop_f
    cur_w, cur_h = int(cw), int(ch)

  if cur_w != dst_w or cur_h != dst_h:
    scale_f = graph.add(
        "scale", f"{dst_w}:{dst_h}:flags={SCALE_INTERPOLATION.lower()}"
    )
    cur.link_to(scale_f)
    cur = scale_f

  if clear_sar:
    sar_f = graph.add("setsar", "0")
    cur.link_to(sar_f)
    cur = sar_f

  if fmt_name != target_pix_fmt:
    fmt_f = graph.add("format", target_pix_fmt)
    cur.link_to(fmt_f)
    cur = fmt_f

  sink = graph.add("buffersink")
  cur.link_to(sink)
  graph.configure()
  return graph


def _crop_video_frame_pyav(
    frm,
    crop_box: tuple[int, int, int, int],
    preview_fmt: str | None = None,
):
  """純 PyAV 備援裁切（當濾鏡圖不支援特定像素格式或解析度變動時自動接手）"""
  cx, cy, cw, ch = crop_box
  raw_rgb = _av_frame_to_raw_image(frm, target_fmt="rgb24")
  w_img, h_img = raw_rgb.width, raw_rgb.height
  x0 = max(0, min(max(0, w_img - 2), cx))
  y0 = max(0, min(max(0, h_img - 2), cy))
  x1 = max(min(w_img, x0 + 2), min(w_img, x0 + cw))
  y1 = max(min(h_img, y0 + 2), min(h_img, y0 + ch))
  cropped_rgb = raw_rgb.crop((x0, y0, x1, y1))
  out_frm = cropped_rgb.to_av_frame()
  if preview_fmt is None:
    return out_frm, None
  if preview_fmt == "rgb24" and (
      cropped_rgb.width <= PREVIEW_MAX_CACHE[0]
      and cropped_rgb.height <= PREVIEW_MAX_CACHE[1]
  ):
    return out_frm, cropped_rgb
  return out_frm, _av_frame_to_raw_image(
      out_frm,
      target_fmt=preview_fmt,
      max_size=PREVIEW_MAX_CACHE,
      interpolation="BILINEAR",
  )


def apply_preview_crop_image(
    rgb_img: _RawFrameImage,
    crop_box: tuple[int, int, int, int] | None,
    orig_w: int,
    orig_h: int,
) -> _RawFrameImage:
  """依自動裁剪框裁切待機預覽影格（支援原尺寸與超 4K 預覽快取縮放後之等比例座標映射）"""
  if crop_box is None:
    return rgb_img
  img_w, img_h = rgb_img.size
  if img_w < 4 or img_h < 4 or orig_w <= 0 or orig_h <= 0:
    return rgb_img
  cx, cy, cw, ch = crop_box
  if img_w == orig_w and img_h == orig_h:
    x0 = cx
    y0 = cy
    x1 = cx + cw
    y1 = cy + ch
  else:
    sx = img_w / float(orig_w)
    sy = img_h / float(orig_h)
    x0 = int(round(cx * sx))
    y0 = int(round(cy * sy))
    x1 = int(round((cx + cw) * sx))
    y1 = int(round((cy + ch) * sy))
  x0 = max(0, min(max(0, img_w - 2), x0))
  y0 = max(0, min(max(0, img_h - 2), y0))
  x1 = max(min(img_w, x0 + 2), min(img_w, x1))
  y1 = max(min(img_h, y0 + 2), min(img_h, y1))
  if x0 == 0 and y0 == 0 and x1 == img_w and y1 == img_h:
    return rgb_img
  return rgb_img.crop((x0, y0, x1, y1))


def _convert_single_video_core(
    video_path: Path,
    output_mp4: Path,
    fallback_fps: int,
    auto_source_fps: bool,
    scale_pct: int,
    preset_key: str,
    allow_preview: bool,
    avg_bitrate_kbps: int | None,
    worker_count: int,
    encoder_key: str,
    hw_caps: dict[str, dict[str, object]] | None,
    lang: str,
    resume_event,
    stop_event,
    on_log,
    on_actual_work,
    on_progress,
    is_preview_enabled=None,
    on_claim_preview=None,
    on_push_preview=None,
    on_release_preview=None,
    hw_init_lock=None,
    hw_last_init=None,
    audio_mode: str = DEFAULT_AUDIO_MODE,
    audio_bitrate_kbps: int = DEFAULT_AUDIO_BITRATE_KBPS,
    target_res: str | None = None,
    keep_aspect: bool = True,
    custom_ffmpeg_args: str = "",
    auto_crop: bool = False,
    show_internal_params: bool = DEFAULT_SHOW_INTERNAL_PARAMS,
    _precomputed_crop: tuple[int, int, int, int] | None | object = ...,
    on_metrics=None,
    get_preview_max_size=None,
) -> bool:
  """單檔影片 (MP4 / WebM) 重編 H.265 核心：不重掃 FPS，依標頭延用來源幀率並同步處理音訊軌"""
  t_task_start = time.monotonic()
  had_pause = False
  paused_total_sec = 0.0
  t_first_frame: float | None = None
  t_last_frame: float | None = None
  encoded_frame_count = 0
  aborted = False
  temp_mp4 = output_mp4.with_name(f"{output_mp4.name}.tmp")
  session_id: int | None = None
  container_opts = extract_custom_container_options(custom_ffmpeg_args)
  entered_encoder = False
  src_file_size = _safe_file_size(video_path)

  try:
    # 僅讀取容器標頭資訊（不掃描全檔影格）
    with av.open(str(video_path), mode="r") as probe_in:
      if not probe_in.streams.video:
        raise RuntimeError(f"No video stream in {video_path.name}")
      p_vs = probe_in.streams.video[0]
      src_w = int(getattr(p_vs, "width", 0) or getattr(p_vs.codec_context, "width", 0))
      src_h = int(getattr(p_vs, "height", 0) or getattr(p_vs.codec_context, "height", 0))
      if src_w <= 0 or src_h <= 0:
        raise RuntimeError(f"Invalid video dimensions in {video_path.name}")

      src_rate = _extract_video_stream_rate(p_vs, container=probe_in)
      src_vtb_raw = getattr(p_vs, "time_base", None)
      src_vtb = Fraction(src_vtb_raw) if src_vtb_raw is not None else None
      dur_sec: float | None = None
      if getattr(p_vs, "duration", None) and getattr(p_vs, "time_base", None):
        try:
          d_val = float(p_vs.duration * p_vs.time_base)
          if d_val > 0:
            dur_sec = d_val
        except Exception:
          pass
      if dur_sec is None and getattr(probe_in, "duration", None):
        try:
          d_val = float(probe_in.duration) / 1_000_000.0
          if d_val > 0:
            dur_sec = d_val
        except Exception:
          pass

      hdr_frames = int(getattr(p_vs, "frames", 0) or 0)
      if hdr_frames > 0:
        est_frames = hdr_frames
      elif dur_sec is not None and src_rate is not None:
        est_frames = max(1, int(round(dur_sec * float(src_rate))))
      elif dur_sec is not None:
        est_frames = max(1, int(round(dur_sec * max(1, fallback_fps))))
      else:
        est_frames = 1

      has_audio = bool(probe_in.streams.audio)
      in_audio_codec = ""
      in_audio_sr = 48000
      in_audio_channels = 2
      probe_v_start_sec: float | None = None
      probe_a_start_sec: float | None = None
      try:
        if getattr(p_vs, "start_time", None) is not None and getattr(p_vs, "time_base", None):
          probe_v_start_sec = float(p_vs.start_time * p_vs.time_base)
      except Exception:
        probe_v_start_sec = None
      if has_audio:
        p_as = probe_in.streams.audio[0]
        acc = p_as.codec_context
        in_audio_codec = str(getattr(acc, "name", "") or "").lower()
        in_audio_sr = int(getattr(acc, "sample_rate", 48000) or 48000)
        in_audio_channels = int(getattr(acc, "channels", 2) or 2)
        try:
          if getattr(p_as, "start_time", None) is not None and getattr(p_as, "time_base", None):
            probe_a_start_sec = float(p_as.start_time * p_as.time_base)
        except Exception:
          probe_a_start_sec = None

      crop_box: tuple[int, int, int, int] | None = None
      eff_src_w, eff_src_h = src_w, src_h
      if auto_crop:
        if _precomputed_crop is not ...:
          crop_box = _precomputed_crop  # type: ignore[assignment]
        else:
          crop_box = detect_video_black_borders(
              video_path,
              src_w,
              src_h,
              dur_sec=dur_sec,
              stop_event=stop_event,
              container=probe_in,
          )
    if auto_crop:
      if stop_event.is_set():
        return False
      if _precomputed_crop is ...:
        if crop_box is not None:
          cx, cy, cw, ch = crop_box
          on_log(
              tr(
                  lang,
                  "log_auto_crop_detected",
                  src_w=src_w,
                  src_h=src_h,
                  crop_w=cw,
                  crop_h=ch,
                  top=cy,
                  bottom=max(0, src_h - (cy + ch)),
                  left=cx,
                  right=max(0, src_w - (cx + cw)),
              )
          )
        else:
          on_log(tr(lang, "log_auto_crop_none"))
      if crop_box is not None:
        eff_src_w, eff_src_h = crop_box[2], crop_box[3]

    if not auto_source_fps and dur_sec is not None:
      eff_expected_frames: int | None = max(
          1, int(round(dur_sec * max(1, fallback_fps)))
      )
    elif hdr_frames > 0 or dur_sec is not None:
      eff_expected_frames = est_frames
    else:
      eff_expected_frames = None
    codec_name, target_pix_fmt, bitrate_bps, stream_opts = build_encoder_config(
        encoder_key,
        preset_key,
        avg_bitrate_kbps,
        worker_count=worker_count,
        hw_caps=hw_caps,
        custom_ffmpeg_args=custom_ffmpeg_args,
        expected_frames=eff_expected_frames,
    )

    # 縮放判斷於裁切後執行（勾選維持原檔比例時內定不做放大；未勾選時強制縮放至指定解析度且封裝不指定比例）
    omit_aspect_ratio = bool(target_res) and not keep_aspect
    width, height = compute_output_dimensions(
        eff_src_w,
        eff_src_h,
        scale_pct=scale_pct,
        target_res=target_res,
        keep_aspect=keep_aspect,
    )

    eff_audio_mode = "mute"
    if has_audio and audio_mode != "mute":
      if audio_mode == "copy" and in_audio_codec in MP4_COPY_AUDIO_CODECS:
        eff_audio_mode = "copy"
      else:
        eff_audio_mode = "aac"
        if audio_mode == "copy":
          on_log(
              tr(
                  lang,
                  "log_audio_transcode_compat",
                  codec=in_audio_codec or "unknown",
                  kbps=audio_bitrate_kbps,
              )
          )

    if auto_source_fps:
      if src_rate is not None:
        nominal_rate = src_rate
        mode_desc = tr(lang, "mode_video_src", fps=format_fps(float(src_rate)))
      else:
        nominal_rate = Fraction(max(1, fallback_fps), 1)
        mode_desc = tr(lang, "mode_video_src", fps=format_fps(fallback_fps))
      preserve_source_pts = True
    else:
      nominal_rate = Fraction(max(1, fallback_fps), 1)
      mode_desc = tr(lang, "mode_cfr", fps=fallback_fps)
      preserve_source_pts = False

    size_desc = format_output_size_spec(
        scale_pct, target_res, keep_aspect, lang=lang, for_batch=False
    )
    on_log(
        tr(
            lang,
            "log_file_spec",
            src_w=eff_src_w,
            src_h=eff_src_h,
            dst_w=width,
            dst_h=height,
            size_desc=size_desc,
            mode=mode_desc,
        )
    )
    if show_internal_params:
      on_log(
          _format_effective_encoder_log(
              lang, codec_name, bitrate_bps, stream_opts
          )
      )
    if allow_preview and on_claim_preview is not None:
      session_id = on_claim_preview(video_path.name, (width, height))

    frame_pixels = float(max(1, width * height))
    actual_item_work = frame_pixels * float(max(1, est_frames))
    on_actual_work(actual_item_work)

    # 雙佇列生產者－消費者管線：視訊與音訊分離緩衝，依解析度與並行數動態加深解碼佇列吸收瞬時波動
    decode_q_size = _compute_decode_queue_size(width, height, worker_count=worker_count)
    video_queue: queue.Queue = queue.Queue(maxsize=decode_q_size)
    audio_queue: queue.Queue = queue.Queue(maxsize=512)
    producer_stop = threading.Event()
    shared_origin_lock = threading.Lock()
    shared_origin_state: list[tuple[float, int, int] | None] = [None]
    min_preview_interval = 1.0 / CONV_PREVIEW_MAX_FPS
    need_resize = (eff_src_w != width) or (eff_src_h != height)
    out_vtb = (
        _select_exact_video_timebase(src_vtb, nominal_rate)
        if preserve_source_pts
        else Fraction(1, max(1, fallback_fps))
    )
    out_vtb_num = out_vtb.numerator
    out_vtb_den = out_vtb.denominator
    default_v_dur = max(
        1, int(round(Fraction(1, 1) / nominal_rate / out_vtb))
    )
    cfr_step_sec = 1.0 / max(1, fallback_fps)
    cfr_half_step = cfr_step_sec * 0.5

    def _put_video(item) -> bool:
      while True:
        if stop_event.is_set() or producer_stop.is_set():
          return False
        try:
          video_queue.put(item, timeout=0.05)
          return True
        except queue.Full:
          continue

    def _put_audio(item) -> bool:
      while True:
        if stop_event.is_set() or producer_stop.is_set():
          return False
        try:
          audio_queue.put(item, timeout=0.05)
          return True
        except queue.Full:
          continue

    def _video_producer():
      last_prev_ts = 0.0
      v_frame_idx = 0
      skipped_v_pkts = 0
      skipped_a_pkts = 0
      enc_reformatter = _make_video_reformatter()
      prev_reformatter = _make_video_reformatter() if allow_preview else None
      _prev_fmt = "bgr0" if sys.platform == "win32" else "rgb24"
      try:
        emitted_any_v = False
        with _open_av_input_buffered(
            video_path, file_size=src_file_size, worker_count=worker_count
        ) as in_c:
          in_vs = in_c.streams.video[0]
          try:
            in_vs.thread_type = "AUTO"
          except (AttributeError, ValueError, RuntimeError):
            pass
          # AAC 轉碼由獨立音訊背景執行緒自行開啟解封裝與解碼，避免音訊封包打斷視訊解碼與縮放管線
          in_as = (
              in_c.streams.audio[0]
              if (eff_audio_mode == "copy" and in_c.streams.audio)
              else None
          )
          demux_streams = [in_vs] + ([in_as] if in_as is not None else [])
          v_tb = in_vs.time_base or out_vtb
          a_tb = (in_as.time_base or Fraction(1, 48000)) if in_as is not None else None
          cached_ftb_obj = None
          cached_ftb_num = v_tb.numerator
          cached_ftb_den = v_tb.denominator
          origin_sec: float | None = None
          origin_num = 0
          origin_den = 1
          prod_cfr_idx = 0
          prep_graph = None
          prep_graph_sig: tuple[int, int, str] | None = None
          prep_graph_failed = False
          crop_graph = None
          crop_graph_sig: tuple[int, int, str] | None = None
          crop_graph_failed = False

          for pkt in in_c.demux(demux_streams):
            while not resume_event.is_set():
              if stop_event.is_set() or producer_stop.is_set():
                return
              time.sleep(0.05)
            if stop_event.is_set() or producer_stop.is_set():
              return

            if pkt.stream == in_vs:
              v_frames, v_corrupt = _decode_packet_safe(pkt)
              if v_corrupt:
                if getattr(pkt, "size", 1) != 0:
                  skipped_v_pkts += 1
                continue
              for frm in v_frames:
                if stop_event.is_set() or producer_stop.is_set():
                  return
                v_frame_idx += 1
                ftb = frm.time_base or v_tb
                if ftb is not cached_ftb_obj and ftb is not None:
                  cached_ftb_obj = ftb
                  cached_ftb_num = ftb.numerator
                  cached_ftb_den = ftb.denominator
                frm_pts = frm.pts
                if frm_pts is not None and cached_ftb_den > 0:
                  raw_sec = (frm_pts * cached_ftb_num) / cached_ftb_den
                  if origin_sec is None:
                    with shared_origin_lock:
                      shared_val = shared_origin_state[0]
                      if shared_val is not None:
                        origin_sec, origin_num, origin_den = shared_val
                      else:
                        if abs(raw_sec) > 0.5:
                          origin_sec = raw_sec
                          origin_num = frm_pts * cached_ftb_num
                          origin_den = cached_ftb_den
                        else:
                          origin_sec = 0.0
                          origin_num = 0
                          origin_den = 1
                        shared_origin_state[0] = (origin_sec, origin_num, origin_den)
                  rel_sec = raw_sec - origin_sec
                  if rel_sec < 0.0:
                    rel_sec = 0.0
                  if preserve_source_pts:
                    if origin_num == 0:
                      if frm_pts <= 0:
                        pts_ticks: int | None = 0
                      else:
                        t_num = frm_pts * cached_ftb_num * out_vtb_den
                        t_den = cached_ftb_den * out_vtb_num
                        pts_ticks = (t_num * 2 + t_den) // (t_den * 2)
                    else:
                      r_num = (
                          frm_pts * cached_ftb_num * origin_den
                          - origin_num * cached_ftb_den
                      )
                      if r_num <= 0:
                        pts_ticks = 0
                      else:
                        t_num = r_num * out_vtb_den
                        t_den = cached_ftb_den * origin_den * out_vtb_num
                        pts_ticks = (t_num * 2 + t_den) // (t_den * 2)
                  else:
                    pts_ticks = None
                else:
                  rel_sec = None
                  pts_ticks = None

                # CFR 降幀前置過濾：會被丟棄的影格直接跳過裁切、縮放與色域轉換
                cfr_emit_count = 1
                if not preserve_source_pts and rel_sec is not None:
                  if rel_sec + cfr_half_step < prod_cfr_idx * cfr_step_sec:
                    continue
                  emitted_here = 0
                  while (
                      rel_sec + cfr_half_step >= prod_cfr_idx * cfr_step_sec
                      and emitted_here < 1800
                  ):
                    prod_cfr_idx += 1
                    emitted_here += 1
                  cfr_emit_count = max(1, emitted_here)

                raw_fmt = getattr(frm, "format", None)
                raw_fmt_name = str(getattr(raw_fmt, "name", raw_fmt) or "")
                need_crop_this = (
                    crop_box is not None
                    and frm.width == src_w
                    and frm.height == src_h
                )
                need_scale_this = (
                    need_resize
                    or (
                        (crop_box[2] if need_crop_this else frm.width) != width
                    )
                    or (
                        (crop_box[3] if need_crop_this else frm.height) != height
                    )
                )
                yuv_frame = None
                work_frm = frm

                # 優先走單趟多執行緒 FFmpeg 濾鏡圖（裁切 + Lanczos 縮放 + 格式轉換一次完成）
                if (
                    not prep_graph_failed
                    and (need_crop_this or need_scale_this)
                ):
                  cur_sig = (frm.width, frm.height, raw_fmt_name)
                  try:
                    if prep_graph is None or prep_graph_sig != cur_sig:
                      prep_graph = _create_video_preprocess_graph(
                          in_vs,
                          frm,
                          crop_box if need_crop_this else None,
                          width,
                          height,
                          target_pix_fmt,
                          clear_sar=omit_aspect_ratio,
                          worker_count=worker_count,
                      )
                      prep_graph_sig = cur_sig
                    prep_graph.push(frm)
                    yuv_frame = prep_graph.pull()
                  except Exception:
                    prep_graph = None
                    prep_graph_failed = True
                    yuv_frame = None

                if yuv_frame is None:
                  if crop_box is not None:
                    if not crop_graph_failed and need_crop_this:
                      cur_sig = (frm.width, frm.height, raw_fmt_name)
                      try:
                        if crop_graph is None or crop_graph_sig != cur_sig:
                          crop_graph = _create_video_crop_graph(
                              in_vs, frm, crop_box, clear_sar=omit_aspect_ratio
                          )
                          crop_graph_sig = cur_sig
                        crop_graph.push(frm)
                        work_frm = crop_graph.pull()
                      except Exception:
                        crop_graph = None
                        crop_graph_failed = True
                        work_frm, _ = _crop_video_frame_pyav(frm, crop_box)
                    else:
                      work_frm, _ = _crop_video_frame_pyav(frm, crop_box)

                  frm_fmt = getattr(work_frm, "format", None)
                  frm_fmt_name = getattr(frm_fmt, "name", frm_fmt)
                  if (
                      not need_resize
                      and work_frm.width == width
                      and work_frm.height == height
                      and frm_fmt_name == target_pix_fmt
                  ):
                    yuv_frame = work_frm
                  elif (
                      need_resize
                      or work_frm.width != width
                      or work_frm.height != height
                  ):
                    if enc_reformatter is not None:
                      yuv_frame = enc_reformatter.reformat(
                          work_frm,
                          width=width,
                          height=height,
                          format=target_pix_fmt,
                          interpolation=SCALE_INTERPOLATION,
                      )
                    else:
                      yuv_frame = work_frm.reformat(
                          width=width,
                          height=height,
                          format=target_pix_fmt,
                          interpolation=SCALE_INTERPOLATION,
                      )
                  else:
                    # 無縮放純像素格式轉換（如 yuv420p -> nv12）免走 Lanczos 高階濾波
                    if enc_reformatter is not None:
                      yuv_frame = enc_reformatter.reformat(
                          work_frm,
                          format=target_pix_fmt,
                          interpolation="FAST_BILINEAR",
                      )
                    else:
                      yuv_frame = work_frm.reformat(
                          format=target_pix_fmt,
                          interpolation="FAST_BILINEAR",
                      )

                if omit_aspect_ratio:
                  _clear_aspect_ratio(yuv_frame)

                preview_img = None
                if (
                    allow_preview
                    and is_preview_enabled is not None
                    and is_preview_enabled()
                ):
                  now_dec = time.monotonic()
                  if (
                      not emitted_any_v
                      or (now_dec - last_prev_ts) >= min_preview_interval
                  ):
                    last_prev_ts = now_dec
                    try:
                      prev_max = (
                          get_preview_max_size()
                          if get_preview_max_size is not None
                          else PREVIEW_MAX_CACHE
                      )
                      if (
                          not isinstance(prev_max, tuple)
                          or len(prev_max) != 2
                          or prev_max[0] <= 0
                          or prev_max[1] <= 0
                      ):
                        prev_max = PREVIEW_MAX_CACHE
                      preview_img = _av_frame_to_raw_image(
                          yuv_frame,
                          target_fmt=_prev_fmt,
                          max_size=prev_max,
                          interpolation="FAST_BILINEAR",
                          reformatter=prev_reformatter,
                          preserve_stride=True,
                      )
                    except Exception:
                      preview_img = None

                emitted_any_v = True
                if not _put_video(
                    ("vframe", v_frame_idx, yuv_frame, pts_ticks, cfr_emit_count, preview_img)
                ):
                  return
            elif in_as is not None and pkt.stream == in_as:
              if eff_audio_mode == "copy":
                if pkt.dts is None and pkt.pts is None:
                  continue
                ptb = pkt.time_base or a_tb
                raw_dts = pkt.dts if pkt.dts is not None else pkt.pts
                raw_pts = pkt.pts if pkt.pts is not None else raw_dts
                if origin_sec is None and raw_dts is not None and ptb is not None:
                  raw_a_sec = (raw_dts * ptb.numerator) / ptb.denominator
                  with shared_origin_lock:
                    shared_val = shared_origin_state[0]
                    if shared_val is not None:
                      origin_sec, origin_num, origin_den = shared_val
                    else:
                      if abs(raw_a_sec) > 0.5:
                        origin_sec = raw_a_sec
                        origin_num = raw_dts * ptb.numerator
                        origin_den = ptb.denominator
                      else:
                        origin_sec = 0.0
                        origin_num = 0
                        origin_den = 1
                      shared_origin_state[0] = (origin_sec, origin_num, origin_den)
                shift_ticks = (
                    int(round((origin_sec or 0.0) * ptb.denominator / ptb.numerator))
                    if (ptb is not None and origin_sec)
                    else 0
                )
                adj_dts = raw_dts - shift_ticks if raw_dts is not None else None
                adj_pts = raw_pts - shift_ticks if raw_pts is not None else None
                if adj_dts is not None and adj_dts < 0:
                  if adj_pts is not None:
                    adj_pts -= adj_dts
                  adj_dts = 0
                elif adj_dts is None and adj_pts is not None and adj_pts < 0:
                  adj_pts = 0
                if not _put_audio(
                    ("apkt", bytes(pkt), adj_pts, adj_dts, pkt.duration, ptb)
                ):
                  return
        _put_video(("eof", skipped_v_pkts, skipped_a_pkts, None, 0, None))
      except Exception as exc:
        wrapped_exc = (
            exc
            if isinstance(exc, _SourceDecodeError)
            else _SourceDecodeError(str(exc))
        )
        while not producer_stop.is_set():
          try:
            video_queue.put(("error", wrapped_exc, None, None, 0, None), timeout=0.1)
            break
          except queue.Full:
            try:
              video_queue.get_nowait()
            except queue.Empty:
              pass

    decode_thread = threading.Thread(target=_video_producer, daemon=True)
    decode_thread.start()

    last_pct_int = -1
    last_pct_float = -1.0

    skipped_v_total = 0
    skipped_a_total = 0
    try:
      first_v_item = None
      prefetched_audio: list[tuple] = []
      while first_v_item is None:
        if not resume_event.is_set():
          had_pause = True
          while not resume_event.is_set():
            if stop_event.is_set():
              aborted = True
              break
            time.sleep(0.05)
        if stop_event.is_set() or aborted:
          aborted = True
          break
        while True:
          try:
            prefetched_audio.append(audio_queue.get_nowait())
          except queue.Empty:
            break
        try:
          it = video_queue.get(timeout=0.05)
        except queue.Empty:
          continue
        if it[0] == "error":
          raise it[1]
        if it[0] == "eof":
          skipped_v_total = int(it[1] or 0)
          skipped_a_total = int(it[2] or 0)
          break
        if it[0] == "vframe":
          first_v_item = it

      if not aborted and first_v_item is None:
        raise _SourceDecodeError(
            f"No decodable video frames found in {video_path.name}"
        )

      if not aborted and first_v_item is not None:
        entered_encoder = True
        template_in = (
            av.open(str(video_path), mode="r")
            if eff_audio_mode == "copy"
            else None
        )
        try:
          with _open_av_output_buffered(
              temp_mp4,
              format="mp4",
              options=container_opts,
              ref_source_bytes=src_file_size,
              worker_count=worker_count,
          ) as container:
            v_stream = _add_configured_video_stream(
                container,
                codec_name,
                rate=nominal_rate,
                width=width,
                height=height,
                pix_fmt=target_pix_fmt,
                bitrate_bps=bitrate_bps,
                stream_opts=stream_opts,
                omit_aspect_ratio=omit_aspect_ratio,
            )
            if preserve_source_pts:
              v_stream.time_base = out_vtb
              v_stream.codec_context.time_base = out_vtb

            out_astream = None
            audio_resampler = None
            encoded_audio_queue: queue.Queue | None = None
            audio_enc_stop = threading.Event()
            audio_enc_thread: threading.Thread | None = None
            audio_enc_done = True
            audio_started = False
            mux_init_lock = threading.Lock()
            mux_header_written = False

            if (
                eff_audio_mode == "copy"
                and template_in is not None
                and template_in.streams.audio
            ):
              out_astream = _add_remux_stream(
                  container, template_in.streams.audio[0]
              )
            elif eff_audio_mode == "aac":
              a_layout = "mono" if in_audio_channels == 1 else "stereo"
              out_astream, out_sr, out_lay = _create_aac_output_stream(
                  container, in_audio_sr, a_layout, audio_bitrate_kbps
              )
              a_cc = getattr(out_astream, "codec_context", None)
              if a_cc is not None:
                try:
                  if not getattr(a_cc, "is_open", False):
                    a_cc.open()
                except (AttributeError, ValueError, RuntimeError):
                  pass
              aac_frame_size = (
                  int(getattr(a_cc, "frame_size", 0) or 0)
                  if a_cc is not None
                  else 0
              )
              audio_resampler = _create_aac_audio_resampler(
                  out_lay, out_sr, frame_size=(aac_frame_size or 1024)
              )
              encoded_audio_queue = queue.Queue(maxsize=512)
              audio_enc_done = False

            encode_start_ts: float | None = None
            fps_samples: deque[tuple[float, int]] = deque()
            last_fps_push_ts = 0.0
            fps_push_interval = 0.25

            last_v_pts: int | None = None
            last_v_mux_dts: int | None = None
            last_a_mux_dts: int | None = None
            v_timeline_lock = threading.Lock()
            v_timeline_end_sec: float = 0.0
            v_timeline_eof: bool = False
            local_v_end_sec: float = 0.0
            v_timeline_sync_cnt: int = 0
            cfr_out_idx = 0
            cfr_tb = Fraction(1, max(1, fallback_fps))
            pending_v = first_v_item
            mux_sar_cleared = False

            def _mux_container_pkt(pkt):
              nonlocal mux_header_written
              if not mux_header_written:
                with mux_init_lock:
                  container.mux(pkt)
                  mux_header_written = True
              else:
                container.mux(pkt)

            def _mux_encoded_audio_pkt(apkt):
              nonlocal last_a_mux_dts
              if apkt.dts is not None:
                if last_a_mux_dts is not None and apkt.dts <= last_a_mux_dts:
                  apkt.dts = last_a_mux_dts + 1
                  if apkt.pts is not None and apkt.pts < apkt.dts:
                    apkt.pts = apkt.dts
                last_a_mux_dts = apkt.dts
              _mux_container_pkt(apkt)

            def _audio_encoder_worker():
              assert out_astream is not None
              assert audio_resampler is not None
              assert encoded_audio_queue is not None
              worker_skipped_a = 0
              emitted_samples = 0
              a_origin_sec: float | None = None
              gap_logged = False
              trimmed_early = False
              a_out_tb = Fraction(1, out_sr)
              eff_aac_frame_size = aac_frame_size or 1024
              cur_resampler = audio_resampler
              resampler_in_sig: tuple[str, int, str, int] | None = None

              def _audio_frame_sig(afrm) -> tuple[str, int, str, int]:
                fmt_obj = getattr(afrm, "format", None)
                fmt_n = str(getattr(fmt_obj, "name", fmt_obj) or "")
                sr_n = int(getattr(afrm, "sample_rate", 0) or 0)
                lay_obj = getattr(afrm, "layout", None)
                lay_n = str(getattr(lay_obj, "name", lay_obj) or "")
                nb_ch = getattr(lay_obj, "nb_channels", None)
                if isinstance(nb_ch, int):
                  ch_n = nb_ch
                else:
                  raw_ch = getattr(lay_obj, "channels", None)
                  if isinstance(raw_ch, (tuple, list)):
                    ch_n = len(raw_ch)
                  elif isinstance(raw_ch, int):
                    ch_n = raw_ch
                  else:
                    af_ch = getattr(afrm, "channels", 0)
                    ch_n = len(af_ch) if isinstance(af_ch, (tuple, list)) else int(af_ch or 0)
                return (fmt_n, sr_n, lay_n, ch_n)

              def _put_enc_audio(aitem) -> bool:
                while True:
                  if stop_event.is_set() or audio_enc_stop.is_set():
                    return False
                  try:
                    encoded_audio_queue.put(aitem, timeout=0.05)
                    return True
                  except queue.Full:
                    continue

              def _encode_audio_frame_safe(rfrm):
                if not mux_header_written:
                  with mux_init_lock:
                    return out_astream.encode(rfrm)
                return out_astream.encode(rfrm)

              def _flush_audio_encoder_safe():
                if not mux_header_written:
                  with mux_init_lock:
                    return out_astream.encode()
                return out_astream.encode()

              def _emit_silence_samples(num_samples: int) -> bool:
                nonlocal emitted_samples
                rem = int(num_samples)
                while rem > 0:
                  if stop_event.is_set() or audio_enc_stop.is_set():
                    return False
                  chunk = min(eff_aac_frame_size, rem)
                  sfrm = _create_silent_audio_frame(chunk, out_sr, out_lay)
                  sfrm.pts = emitted_samples
                  sfrm.time_base = a_out_tb
                  emitted_samples += chunk
                  rem -= chunk
                  for apkt in _encode_audio_frame_safe(sfrm):
                    if not _put_enc_audio(("aenc", apkt)):
                      return False
                return True

              def _emit_resampled(rfrms, max_samples_limit: int | None = None) -> bool:
                nonlocal emitted_samples
                for rfrm in rfrms:
                  if stop_event.is_set() or audio_enc_stop.is_set():
                    return False
                  ns = int(getattr(rfrm, "samples", 0) or 0)
                  if max_samples_limit is not None:
                    if emitted_samples >= max_samples_limit:
                      return True
                    if ns > 0 and emitted_samples + ns > max_samples_limit:
                      keep = max(0, max_samples_limit - emitted_samples)
                      if keep <= 0:
                        return True
                      trimmed = _create_silent_audio_frame(keep, out_sr, out_lay)
                      for pi, p_src in enumerate(rfrm.planes):
                        if pi < len(trimmed.planes):
                          trimmed.planes[pi].update(bytes(p_src)[: keep * 4])
                      rfrm = trimmed
                      ns = keep
                  rfrm.pts = emitted_samples
                  rfrm.time_base = a_out_tb
                  emitted_samples += max(0, ns)
                  for apkt in _encode_audio_frame_safe(rfrm):
                    if not _put_enc_audio(("aenc", apkt)):
                      return False
                return True

              def _flush_and_reset_resampler() -> bool:
                nonlocal cur_resampler, resampler_in_sig
                if resampler_in_sig is not None:
                  try:
                    flushed = _normalize_resampled_frames(cur_resampler.resample(None))
                  except ValueError:
                    flushed = []
                  if flushed and not _emit_resampled(flushed):
                    return False
                  cur_resampler = _create_aac_audio_resampler(
                      out_lay, out_sr, frame_size=eff_aac_frame_size
                  )
                  resampler_in_sig = None
                return True

              try:
                with _open_av_input_buffered(
                    video_path,
                    file_size=src_file_size,
                    worker_count=worker_count,
                    max_bytes=LARGE_IO_AUDIO_READ_MAX_BYTES,
                ) as a_in:
                  if a_in.streams.audio:
                    a_in_stream = a_in.streams.audio[0]
                    a_tb_s = a_in_stream.time_base or Fraction(1, out_sr)
                    for apkt_in in a_in.demux(a_in_stream):
                      while not resume_event.is_set():
                        if stop_event.is_set() or audio_enc_stop.is_set():
                          return
                        time.sleep(0.05)
                      if stop_event.is_set() or audio_enc_stop.is_set():
                        return
                      a_frames, a_corrupt = _decode_packet_safe(apkt_in)
                      if a_corrupt:
                        if getattr(apkt_in, "size", 1) != 0:
                          worker_skipped_a += 1
                        continue
                      for afrm in a_frames:
                        if stop_event.is_set() or audio_enc_stop.is_set():
                          return
                        ftb_a = afrm.time_base or a_tb_s
                        pts_a = afrm.pts
                        if pts_a is not None and ftb_a is not None:
                          frm_sec = float(pts_a * ftb_a)
                          if a_origin_sec is None:
                            with shared_origin_lock:
                              shared_origin_val = shared_origin_state[0]
                              if shared_origin_val is not None:
                                a_origin_sec = shared_origin_val[0]
                              else:
                                if probe_v_start_sec is not None and probe_a_start_sec is not None:
                                  a_origin_sec = min(probe_v_start_sec, probe_a_start_sec)
                                else:
                                  a_origin_sec = frm_sec if abs(frm_sec) > 0.5 else 0.0
                                shared_origin_state[0] = (a_origin_sec, 0, 1)
                          rel_a_sec = frm_sec - a_origin_sec
                          if rel_a_sec > 0.0:
                            expected_samples = int(round(rel_a_sec * out_sr))
                            gap_samples = expected_samples - emitted_samples
                            # 僅在缺口超過 30ms（避免 AAC priming 誤差）且小於 30s（防異常跳號）時先沖刷 FIFO 再補靜音
                            if int(out_sr * 0.03) < gap_samples < out_sr * 30:
                              if not _flush_and_reset_resampler():
                                return
                              gap_samples = expected_samples - emitted_samples
                              if int(out_sr * 0.03) < gap_samples < out_sr * 30:
                                if not gap_logged:
                                  gap_logged = True
                                  on_log(
                                      tr(
                                          lang,
                                          "log_audio_sync_gap",
                                          ts=f"{rel_a_sec:.1f}",
                                          gap_ms=int(round(gap_samples * 1000.0 / out_sr)),
                                      )
                                  )
                                if not _emit_silence_samples(gap_samples):
                                  return
                        cur_sig = _audio_frame_sig(afrm)
                        if resampler_in_sig is not None and cur_sig != resampler_in_sig:
                          if not _flush_and_reset_resampler():
                            return
                        try:
                          res_list = _normalize_resampled_frames(
                              cur_resampler.resample(afrm)
                          )
                        except ValueError:
                          if not _flush_and_reset_resampler():
                            return
                          res_list = _normalize_resampled_frames(
                              cur_resampler.resample(afrm)
                          )
                        resampler_in_sig = cur_sig
                        # 接近影片尾端時檢查視訊時間軸，避免超長音訊在送入編碼器前未及裁切
                        cur_cap: int | None = None
                        a_sec_now = emitted_samples / float(out_sr)
                        near_tail = (
                            dur_sec is None
                            or dur_sec <= 0.0
                            or a_sec_now >= max(0.0, dur_sec - 1.0)
                        )
                        if near_tail:
                          while not stop_event.is_set() and not audio_enc_stop.is_set():
                            with v_timeline_lock:
                              v_eof_chk = v_timeline_eof
                              v_end_chk = v_timeline_end_sec
                            if v_eof_chk:
                              if v_end_chk > 0.0:
                                cur_cap = int(round((v_end_chk + 0.08) * out_sr))
                              break
                            if a_sec_now <= (v_end_chk + 0.5):
                              break
                            time.sleep(0.03)
                          if stop_event.is_set() or audio_enc_stop.is_set():
                            return
                        if not _emit_resampled(res_list, max_samples_limit=cur_cap):
                          return
                        if cur_cap is not None and emitted_samples >= cur_cap:
                          trimmed_early = True
                          break
                      if trimmed_early:
                        break

                if stop_event.is_set() or audio_enc_stop.is_set():
                  return
                # 等待視訊時間軸走完，避免長 VFR / CFR 影片在尾端因音訊多出數秒而漸進失步
                while not stop_event.is_set() and not audio_enc_stop.is_set():
                  with v_timeline_lock:
                    v_eof_now = v_timeline_eof
                    v_end_now = v_timeline_end_sec
                  if v_eof_now or (emitted_samples / float(out_sr)) <= (v_end_now + 0.5):
                    break
                  time.sleep(0.05)
                with v_timeline_lock:
                  v_end_final = v_timeline_end_sec
                max_samples_cap: int | None = None
                if v_end_final > 0.0:
                  est_tail_sec = emitted_samples / float(out_sr)
                  if trimmed_early or (est_tail_sec - v_end_final) > 0.08:
                    max_samples_cap = int(round(v_end_final * out_sr))
                    drift_ms_val = max(
                        80,
                        int(round(max(0.0, est_tail_sec - v_end_final) * 1000.0)),
                    )
                    on_log(
                        tr(
                            lang,
                            "log_audio_sync_trim",
                            drift_ms=drift_ms_val,
                        )
                    )
                if resampler_in_sig is not None and not trimmed_early:
                  try:
                    tail_res = _normalize_resampled_frames(cur_resampler.resample(None))
                  except ValueError:
                    tail_res = []
                  if not _emit_resampled(
                      tail_res,
                      max_samples_limit=max_samples_cap,
                  ):
                    return
                for apkt in _flush_audio_encoder_safe():
                  if not _put_enc_audio(("aenc", apkt)):
                    return
                _put_enc_audio(("aeof", worker_skipped_a))
              except Exception as aexc:
                wrapped_aexc = (
                    aexc
                    if isinstance(aexc, _SourceDecodeError)
                    else _SourceDecodeError(f"Audio transcode error: {aexc}")
                )
                while not audio_enc_stop.is_set() and not stop_event.is_set():
                  try:
                    encoded_audio_queue.put(("aerror", wrapped_aexc), timeout=0.05)
                    break
                  except queue.Full:
                    try:
                      encoded_audio_queue.get_nowait()
                    except queue.Empty:
                      pass

            def _process_copy_audio_item(aitem):
              nonlocal last_a_mux_dts
              if aitem[0] == "apkt" and out_astream is not None:
                _, raw_bytes, a_pts, a_dts, a_dur, a_tb_pkt = aitem
                npkt = av.Packet(raw_bytes)
                npkt.stream = out_astream
                if a_tb_pkt is not None:
                  npkt.time_base = a_tb_pkt
                if a_dts is not None:
                  if last_a_mux_dts is not None and a_dts <= last_a_mux_dts:
                    bump = (last_a_mux_dts + 1) - a_dts
                    a_dts += bump
                    if a_pts is not None:
                      a_pts += bump
                  last_a_mux_dts = a_dts
                npkt.dts = a_dts
                npkt.pts = a_pts if a_pts is not None else a_dts
                if a_dur is not None and a_dur > 0:
                  npkt.duration = a_dur
                _mux_container_pkt(npkt)

            def _start_audio_after_first_video():
              nonlocal audio_started, audio_enc_thread
              if audio_started:
                return
              audio_started = True
              if encoded_audio_queue is not None:
                prefetched_audio.clear()
                audio_enc_thread = threading.Thread(
                    target=_audio_encoder_worker,
                    daemon=True,
                )
                audio_enc_thread.start()
              else:
                for aitem in prefetched_audio:
                  _process_copy_audio_item(aitem)
                prefetched_audio.clear()

            def _drain_audio_queue():
              nonlocal audio_enc_done, skipped_a_total
              if not audio_started:
                return
              if encoded_audio_queue is not None:
                while not stop_event.is_set():
                  try:
                    eitem = encoded_audio_queue.get_nowait()
                  except queue.Empty:
                    break
                  ekind = eitem[0]
                  if ekind == "aenc":
                    _mux_encoded_audio_pkt(eitem[1])
                  elif ekind == "aeof":
                    skipped_a_total += int(eitem[1] or 0)
                    audio_enc_done = True
                  elif ekind == "aerror":
                    audio_enc_done = True
                    raise eitem[1]
              else:
                while not stop_event.is_set():
                  try:
                    aitem = audio_queue.get_nowait()
                  except queue.Empty:
                    break
                  _process_copy_audio_item(aitem)

            def _mux_video_packets(pkts):
              nonlocal last_v_mux_dts, mux_sar_cleared
              if omit_aspect_ratio and not mux_sar_cleared and pkts:
                _clear_aspect_ratio(v_stream)
                _clear_aspect_ratio(getattr(v_stream, "codec_context", None))
                mux_sar_cleared = True
              for pkt in pkts:
                if preserve_source_pts:
                  if pkt.time_base is None:
                    pkt.time_base = out_vtb
                  if (
                      (pkt.duration is None or pkt.duration <= 0)
                      and pkt.time_base == out_vtb
                  ):
                    pkt.duration = default_v_dur
                  if pkt.dts is not None:
                    if last_v_mux_dts is not None and pkt.dts <= last_v_mux_dts:
                      pkt.dts = last_v_mux_dts + 1
                      if pkt.pts is not None and pkt.pts < pkt.dts:
                        pkt.pts = pkt.dts
                    last_v_mux_dts = pkt.dts
                _mux_container_pkt(pkt)

            try:
              while True:
                if audio_started:
                  _drain_audio_queue()
                if pending_v is not None:
                  item = pending_v
                  pending_v = None
                else:
                  if not resume_event.is_set():
                    had_pause = True
                    pause_started = time.monotonic()
                    while not resume_event.is_set():
                      if stop_event.is_set():
                        aborted = True
                        break
                      time.sleep(0.05)
                    if encode_start_ts is not None:
                      paused_total_sec += time.monotonic() - pause_started
                  if stop_event.is_set():
                    aborted = True
                    break
                  try:
                    item = video_queue.get(timeout=0.02)
                  except queue.Empty:
                    continue

                kind = item[0]
                if kind == "eof":
                  skipped_v_total = int(item[1] or 0)
                  skipped_a_total += int(item[2] or 0)
                  _drain_audio_queue()
                  break
                if kind == "error":
                  raise item[1]

                # kind == "vframe"
                _, frame_idx, yuv_frame, pts_ticks, cfr_emit_count, preview_img = item
                _reset_frame_pict_type(yuv_frame)
                if preserve_source_pts:
                  if pts_ticks is None:
                    pts_ticks = (
                        0
                        if last_v_pts is None
                        else (last_v_pts + default_v_dur)
                    )
                  if last_v_pts is not None and pts_ticks <= last_v_pts:
                    pts_ticks = last_v_pts + 1
                  last_v_pts = pts_ticks
                  yuv_frame.pts = pts_ticks
                  yuv_frame.time_base = out_vtb
                  cur_v_end = float((pts_ticks + default_v_dur) * out_vtb)
                  if cur_v_end > local_v_end_sec:
                    local_v_end_sec = cur_v_end
                  _mux_video_packets(v_stream.encode(yuv_frame))
                else:
                  # 目標 CFR 模式：依解碼端預先算好的槽位數輸出影格
                  for _ in range(max(1, cfr_emit_count)):
                    yuv_frame.pts = cfr_out_idx
                    yuv_frame.time_base = cfr_tb
                    cfr_out_idx += 1
                    _mux_video_packets(v_stream.encode(yuv_frame))
                  cur_v_end = float(cfr_out_idx * cfr_tb)
                  if cur_v_end > local_v_end_sec:
                    local_v_end_sec = cur_v_end
                v_timeline_sync_cnt += 1
                if v_timeline_sync_cnt >= 16:
                  v_timeline_sync_cnt = 0
                  with v_timeline_lock:
                    if local_v_end_sec > v_timeline_end_sec:
                      v_timeline_end_sec = local_v_end_sec

                # 確保視訊編碼器於首幀完成開啟並產生參數後，才啟動背景音訊執行緒或封裝預讀音訊，避免搶開標頭競態
                if not audio_started:
                  _start_audio_after_first_video()

                now = time.monotonic()
                encoded_frame_count = frame_idx
                t_last_frame = now
                if t_first_frame is None:
                  if custom_ffmpeg_args and custom_ffmpeg_args.strip():
                    _check_unconsumed_encoder_options(
                        v_stream, codec_name, lang, on_log
                    )
                  t_first_frame = now
                  encode_start_ts = now
                  fps_samples.append((0.0, frame_idx))
                  fps_update = None
                  avg_fps_update = None
                else:
                  if encode_start_ts is None:
                    encode_start_ts = now
                    fps_samples.append((0.0, frame_idx))
                  active_elapsed = max(
                      0.0, (now - encode_start_ts) - paused_total_sec
                  )
                  fps_samples.append((active_elapsed, frame_idx))
                  while (
                      len(fps_samples) > 2
                      and (active_elapsed - fps_samples[1][0]) >= FPS_DISPLAY_WINDOW_SEC
                  ):
                    fps_samples.popleft()
                  fps_update = None
                  avg_fps_update = None
                  if (
                      frame_idx == 2
                      or frame_idx >= est_frames
                      or (now - last_fps_push_ts) >= fps_push_interval
                  ):
                    win_dt = active_elapsed - fps_samples[0][0]
                    win_df = frame_idx - fps_samples[0][1]
                    if win_dt >= 0.001 and win_df > 0:
                      last_fps_push_ts = now
                      fps_update = win_df / win_dt
                    if active_elapsed >= 0.001:
                      avg_fps_update = frame_idx / active_elapsed

                denom = max(est_frames, frame_idx + 1)
                pct_val = min(99.0, max(1.0, frame_idx * 100.0 / max(1, denom)))
                pct_int = min(99, max(1, int(pct_val)))
                pct_update: float | None = None
                if pct_int != last_pct_int or (pct_val - last_pct_float) >= 0.5:
                  last_pct_int = pct_int
                  last_pct_float = pct_val
                  pct_update = pct_val

                if pct_update is not None or fps_update is not None:
                  on_progress(
                      pct_update,
                      fps_update,
                      min(actual_item_work, float(frame_idx) * frame_pixels),
                      avg_fps_update,
                  )

                if (
                    allow_preview
                    and session_id is not None
                    and is_preview_enabled is not None
                    and is_preview_enabled()
                    and on_push_preview is not None
                    and preview_img is not None
                ):
                  on_push_preview(
                      preview_img,
                      frame_idx,
                      max(est_frames, frame_idx),
                      session_id,
                      (width, height),
                  )

              if not aborted:
                if not audio_started:
                  _start_audio_after_first_video()
                _drain_audio_queue()
                _mux_video_packets(v_stream.encode())
                with v_timeline_lock:
                  if local_v_end_sec > v_timeline_end_sec:
                    v_timeline_end_sec = local_v_end_sec
                  v_timeline_eof = True
                if encoded_audio_queue is not None:
                  while not audio_enc_done and not stop_event.is_set():
                    try:
                      eitem = encoded_audio_queue.get(timeout=0.05)
                    except queue.Empty:
                      if (
                          audio_enc_thread is not None
                          and not audio_enc_thread.is_alive()
                      ):
                        _drain_audio_queue()
                        break
                      continue
                    ekind = eitem[0]
                    if ekind == "aenc":
                      _mux_encoded_audio_pkt(eitem[1])
                    elif ekind == "aeof":
                      skipped_a_total += int(eitem[1] or 0)
                      audio_enc_done = True
                    elif ekind == "aerror":
                      audio_enc_done = True
                      raise eitem[1]
                else:
                  _drain_audio_queue()
                if skipped_v_total > 0 or skipped_a_total > 0:
                  skip_parts: list[str] = []
                  if skipped_v_total > 0:
                    skip_parts.append(
                        tr(lang, "corrupt_pkt_video", count=skipped_v_total)
                    )
                  if skipped_a_total > 0:
                    skip_parts.append(
                        tr(lang, "corrupt_pkt_audio", count=skipped_a_total)
                    )
                  on_log(
                      tr(
                          lang,
                          "log_skipped_corrupt_packets",
                          detail=", ".join(skip_parts),
                      )
                  )
                on_progress(100.0, None, actual_item_work)
            finally:
              audio_enc_stop.set()
              if encoded_audio_queue is not None:
                while True:
                  try:
                    encoded_audio_queue.get_nowait()
                  except queue.Empty:
                    break
              if audio_enc_thread is not None:
                audio_enc_thread.join(timeout=5.0)
        finally:
          if template_in is not None:
            try:
              template_in.close()
            except Exception:
              pass
    finally:
      producer_stop.set()
      for _q in (video_queue, audio_queue):
        while True:
          try:
            _q.get_nowait()
          except queue.Empty:
            break
      decode_thread.join(timeout=5.0)
  except Exception as exc:
    temp_mp4.unlink(missing_ok=True)
    if (
        entered_encoder
        and not isinstance(exc, _SourceDecodeError)
        and encoder_key != "cpu"
        and not stop_event.is_set()
    ):
      enc_label = str(
          ENCODER_SPECS.get(encoder_key, {}).get("label", encoder_key)
      )
      on_log(tr(lang, "log_hw_fallback", encoder=enc_label, err=exc))
      if on_release_preview is not None:
        on_release_preview()
      return _convert_single_video_core(
          video_path=video_path,
          output_mp4=output_mp4,
          fallback_fps=fallback_fps,
          auto_source_fps=auto_source_fps,
          scale_pct=scale_pct,
          preset_key=preset_key,
          allow_preview=allow_preview,
          avg_bitrate_kbps=avg_bitrate_kbps,
          worker_count=worker_count,
          encoder_key="cpu",
          hw_caps=None,
          lang=lang,
          resume_event=resume_event,
          stop_event=stop_event,
          on_log=on_log,
          on_actual_work=on_actual_work,
          on_progress=on_progress,
          is_preview_enabled=is_preview_enabled,
          on_claim_preview=on_claim_preview,
          on_push_preview=on_push_preview,
          on_release_preview=on_release_preview,
          audio_mode=audio_mode,
          audio_bitrate_kbps=audio_bitrate_kbps,
          target_res=target_res,
          keep_aspect=keep_aspect,
          custom_ffmpeg_args=custom_ffmpeg_args,
          auto_crop=auto_crop,
          show_internal_params=show_internal_params,
          _precomputed_crop=crop_box,
          on_metrics=on_metrics,
          get_preview_max_size=get_preview_max_size,
      )
    raise
  finally:
    if on_release_preview is not None:
      on_release_preview()

  if aborted:
    temp_mp4.unlink(missing_ok=True)
    return False

  os.replace(temp_mp4, output_mp4)
  if on_metrics is not None and t_first_frame is not None and t_last_frame is not None:
    t_task_end = time.monotonic()
    head_s = max(0.0, t_first_frame - t_task_start)
    enc_s = max(0.0, (t_last_frame - t_first_frame) - paused_total_sec)
    tail_s = max(0.0, t_task_end - t_last_frame)
    total_active_s = max(0.001, (t_task_end - t_task_start) - paused_total_sec)
    avg_fps_val = (
        (encoded_frame_count / enc_s)
        if (encoded_frame_count >= 2 and enc_s >= 0.001)
        else (encoded_frame_count / total_active_s)
    )
    is_long_v = (
        (dur_sec is not None and dur_sec >= ETA_LONG_VIDEO_SEC)
        or encoded_frame_count >= ETA_LONG_VIDEO_FRAMES
    )
    try:
      on_metrics({
          "encoder_key": encoder_key,
          "preset_key": preset_key,
          "media_kind": "video",
          "dst_w": int(width),
          "dst_h": int(height),
          "frames": int(encoded_frame_count),
          "dur_sec": dur_sec,
          "is_long": bool(is_long_v),
          "head_sec": head_s,
          "encode_sec": enc_s,
          "tail_sec": tail_s,
          "avg_fps": avg_fps_val,
          "auto_crop": bool(auto_crop),
          "had_custom_args": bool(custom_ffmpeg_args and custom_ffmpeg_args.strip()),
          "had_pause": bool(had_pause),
      })
    except Exception:
      pass
  return True


_PYAV_WEBP_ANIM_SUPPORTED: bool | None = None
_ALPHA_PIX_FMT_EXACT = frozenset({
    "rgba",
    "argb",
    "bgra",
    "abgr",
    "ya8",
    "pal8",
})
_ALPHA_PIX_FMT_PREFIXES = (
    "rgba64",
    "bgra64",
    "yuva",
    "gbrap",
    "ya16",
)


def _is_alpha_pix_fmt(fmt_name: str) -> bool:
  """判斷 FFmpeg 像素格式是否帶有透明通道"""
  fl = (fmt_name or "").lower()
  return fl in _ALPHA_PIX_FMT_EXACT or fl.startswith(_ALPHA_PIX_FMT_PREFIXES)


def _is_pyav_webp_anim_supported() -> bool:
  """偵測當前 PyAV / FFmpeg 是否內建原生 webp_anim 解封裝與解碼器（每行程快取一次）"""
  global _PYAV_WEBP_ANIM_SUPPORTED
  if _PYAV_WEBP_ANIM_SUPPORTED is not None:
    return _PYAV_WEBP_ANIM_SUPPORTED
  try:
    fmts = getattr(av, "formats_available", None)
    codecs = getattr(av, "codecs_available", None)
    supported = (
        fmts is not None
        and codecs is not None
        and ("webp_anim" in fmts)
        and ("webp_anim" in codecs)
    )
  except Exception:
    supported = False
  _PYAV_WEBP_ANIM_SUPPORTED = bool(supported)
  return _PYAV_WEBP_ANIM_SUPPORTED


def _open_pyav_webp_anim(
    webp_path: Path,
    large_buffer: bool = False,
    file_size: int | None = None,
    worker_count: int = 1,
):
  """以 FFmpeg 原生 webp_anim 開啟動態 WebP（停用循環且保留透明通道以利統一合成純黑底）"""
  opts = {"ignore_loop": "1", "usebgcolor": "0"}
  if large_buffer:
    try:
      return _open_av_input_buffered(
          webp_path,
          format="webp_anim",
          options=opts,
          file_size=file_size,
          worker_count=worker_count,
      )
    except TypeError:
      return _open_av_input_buffered(
          webp_path,
          format="webp_anim",
          file_size=file_size,
          worker_count=worker_count,
      )
  try:
    return av.open(
        str(webp_path),
        mode="r",
        format="webp_anim",
        options=opts,
    )
  except TypeError:
    return av.open(str(webp_path), mode="r", format="webp_anim")


def _open_pyav_image_container(
    img_path: Path,
    is_anim_hint: bool | None = None,
    large_buffer: bool = False,
    file_size: int | None = None,
    worker_count: int = 1,
):
  """純 PyAV 開啟靜態或動態圖片容器（webp_anim / 靜態 webp / gif / apng / png），停用自動循環"""
  def _open_in(fmt: str | None = None, opts: dict[str, str] | None = None):
    if large_buffer:
      return _open_av_input_buffered(
          img_path,
          format=fmt,
          options=opts,
          file_size=file_size,
          worker_count=worker_count,
      )
    kw: dict[str, object] = {"mode": "r"}
    if fmt is not None:
      kw["format"] = fmt
    if opts:
      kw["options"] = opts
    return av.open(str(img_path), **kw)

  ext = img_path.suffix.lower()
  if ext == ".webp":
    try_anim = (
        bool(is_anim_hint)
        if is_anim_hint is not None
        else len(parse_webp_riff_info(img_path)[2]) > 1
    )
    if try_anim and _is_pyav_webp_anim_supported():
      try:
        return _open_pyav_webp_anim(
            img_path,
            large_buffer=large_buffer,
            file_size=file_size,
            worker_count=worker_count,
        )
      except Exception:
        pass
    return _open_in()

  if ext == ".gif":
    try:
      return _open_in(fmt="gif", opts={"ignore_loop": "1"})
    except Exception:
      return _open_in()

  if ext == ".apng" or (ext == ".png" and (is_anim_hint or is_apng_file(img_path))):
    try:
      return _open_in(fmt="apng", opts={"ignore_loop": "1"})
    except Exception:
      return _open_in()

  return _open_in()


def _probe_image_with_pyav(
    img_path: Path, need_durations: bool = False
) -> tuple[int | None, int | None, list[int]]:
  """純 PyAV 備援探測圖片解析度與非標準容器之每幀延遲 (ms)"""
  width: int | None = None
  height: int | None = None
  durations: list[int] = []
  try:
    with _open_pyav_image_container(img_path) as container:
      if not container.streams.video:
        return None, None, []
      vs = container.streams.video[0]
      vcc = getattr(vs, "codec_context", None)
      w_val = getattr(vs, "width", None) or (
          getattr(vcc, "width", None) if vcc is not None else None
      )
      h_val = getattr(vs, "height", None) or (
          getattr(vcc, "height", None) if vcc is not None else None
      )
      width = int(w_val) if w_val else None
      height = int(h_val) if h_val else None
      if width and height and not need_durations:
        return width, height, []

      tb = getattr(vs, "time_base", None)
      pts_ms_list: list[int] = []
      dur_ms_list: list[int] = []
      for frm in _iter_decoded_frames_safe(container, vs):
        if not width or not height:
          width = int(frm.width)
          height = int(frm.height)
        if not need_durations:
          break
        ftb = getattr(frm, "time_base", None) or tb
        pts_ms = (
            int(round(float(frm.pts * ftb) * 1000.0))
            if (getattr(frm, "pts", None) is not None and ftb is not None)
            else None
        )
        fdur = getattr(frm, "duration", None)
        d_ms = (
            int(round(float(fdur * ftb) * 1000.0))
            if (fdur is not None and fdur > 0 and ftb is not None)
            else 0
        )
        if pts_ms is not None:
          pts_ms_list.append(pts_ms)
        dur_ms_list.append(max(0, d_ms))

      if need_durations and len(dur_ms_list) > 1:
        if len(pts_ms_list) == len(dur_ms_list):
          deltas: list[int] = []
          for i in range(len(pts_ms_list) - 1):
            dt = pts_ms_list[i + 1] - pts_ms_list[i]
            deltas.append(dt if dt > 0 else dur_ms_list[i])
          last_d = dur_ms_list[-1] if dur_ms_list[-1] > 0 else (
              deltas[-1] if deltas else 0
          )
          deltas.append(last_d)
          durations = deltas
        else:
          durations = dur_ms_list
  except Exception:
    pass
  return width, height, durations


def parse_webp_riff_info_and_alpha(
    webp_path: Path,
    file_size: int | None = None,
) -> tuple[int | None, int | None, list[int], bool, bool]:
  """單次掃描 WebP RIFF 與 ANMF 區塊，同步取得 (width, height, 幀延遲清單, parsed_riff, may_have_alpha)"""
  width: int | None = None
  height: int | None = None
  frame_durations: list[int] = []
  parsed_riff = False
  may_have_alpha = True

  try:
    if file_size is None:
      file_size = webp_path.stat().st_size
    with open(webp_path, "rb") as f:
      header = f.read(12)
      if (
          len(header) != 12
          or header[:4] != b"RIFF"
          or header[8:12] != b"WEBP"
      ):
        return None, None, [], False, True

      parsed_riff = True
      canvas_w: int | None = None
      canvas_h: int | None = None
      is_anim = False
      saw_vp8x = False
      has_alpha_flag = False
      alpha_undetermined = False
      alpha_needed = False
      static_vp8_opaque = False
      anmf_count = 0
      canvas_opaque = False

      while f.tell() + 8 <= file_size:
        chunk_hdr = f.read(8)
        if len(chunk_hdr) < 8:
          break
        fourcc = chunk_hdr[:4]
        chunk_size = struct.unpack("<I", chunk_hdr[4:8])[0]
        data_start = f.tell()
        next_pos = data_start + chunk_size + (chunk_size & 1)
        if next_pos < data_start or next_pos > file_size:
          alpha_undetermined = True
          break

        if fourcc == b"VP8X" and chunk_size >= 10:
          payload = f.read(10)
          if len(payload) == 10:
            saw_vp8x = True
            flags = payload[0]
            is_anim = bool(flags & 0x02)
            has_alpha_flag = bool(flags & 0x10)
            canvas_w = int.from_bytes(payload[4:7], "little") + 1
            canvas_h = int.from_bytes(payload[7:10], "little") + 1
            width = canvas_w
            height = canvas_h
          else:
            alpha_undetermined = True
        elif fourcc == b"VP8 " and chunk_size >= 10:
          payload = f.read(10)
          if width is None and len(payload) == 10 and payload[3:6] == b"\x9d\x01\x2a":
            width = struct.unpack_from("<H", payload, 6)[0] & 0x3FFF
            height = struct.unpack_from("<H", payload, 8)[0] & 0x3FFF
          if not saw_vp8x:
            static_vp8_opaque = True
        elif fourcc == b"VP8L" and chunk_size >= 5:
          payload = f.read(5)
          if width is None and len(payload) == 5 and payload[0] == 0x2F:
            bits = struct.unpack_from("<I", payload, 1)[0]
            width = (bits & 0x3FFF) + 1
            height = ((bits >> 14) & 0x3FFF) + 1
          alpha_needed = True
        elif fourcc == b"ANMF" and chunk_size >= 16:
          anmf_hdr = f.read(16)
          if len(anmf_hdr) == 16:
            dur = int.from_bytes(anmf_hdr[12:15], "little")
            frame_durations.append(dur)
            fx = int.from_bytes(anmf_hdr[0:3], "little") * 2
            fy = int.from_bytes(anmf_hdr[3:6], "little") * 2
            fw = int.from_bytes(anmf_hdr[6:9], "little") + 1
            fh = int.from_bytes(anmf_hdr[9:12], "little") + 1
            if width is None:
              width = fw
              height = fh
            if not alpha_needed and not alpha_undetermined:
              if chunk_size < 24:
                alpha_needed = True
              else:
                disposal = anmf_hdr[15] & 0x01
                covers_full = (
                    canvas_w is not None
                    and canvas_h is not None
                    and fx == 0
                    and fy == 0
                    and fw >= canvas_w
                    and fh >= canvas_h
                )
                sub_end = data_start + chunk_size
                saw_vp8 = False
                while f.tell() + 8 <= sub_end:
                  sub_hdr = f.read(8)
                  if len(sub_hdr) < 8:
                    alpha_needed = True
                    break
                  sub_fcc = sub_hdr[:4]
                  sub_sz = struct.unpack("<I", sub_hdr[4:8])[0]
                  sub_next = f.tell() + sub_sz + (sub_sz & 1)
                  if sub_next < f.tell() or sub_next > sub_end + 1:
                    alpha_needed = True
                    break
                  if sub_fcc in (b"ALPH", b"VP8L"):
                    alpha_needed = True
                    break
                  if sub_fcc == b"VP8 ":
                    saw_vp8 = True
                  f.seek(min(sub_next, sub_end))
                if not saw_vp8 or (not canvas_opaque and not covers_full):
                  alpha_needed = True
                else:
                  if covers_full:
                    canvas_opaque = True
                  if disposal == 1:
                    canvas_opaque = False
            anmf_count += 1
          else:
            alpha_undetermined = True

        f.seek(next_pos)

      if alpha_undetermined or alpha_needed:
        may_have_alpha = True
      elif saw_vp8x and not is_anim:
        may_have_alpha = has_alpha_flag
      elif static_vp8_opaque and not saw_vp8x:
        may_have_alpha = False
      elif is_anim and anmf_count > 0:
        may_have_alpha = False
      else:
        may_have_alpha = True
  except Exception:
    parsed_riff = False
    may_have_alpha = True

  return width, height, frame_durations, parsed_riff, may_have_alpha


def inspect_webp_alpha_needed(webp_path: Path) -> bool:
  """快速掃描 WebP RIFF 與 ANMF 子區塊，僅在數學上能保證全影格 100% 不透明時回傳 False（免做透明合成）"""
  return parse_webp_riff_info_and_alpha(webp_path)[4]


def _write_rgba_to_av_frame(
    av_frame,
    raw_bytes: bytes | memoryview,
    src_w: int,
    src_h: int,
    dst_w: int | None = None,
    dst_h: int | None = None,
) -> None:
  """將緊湊 RGBA/RGBX 緩衝寫入 av.VideoFrame（委派 _write_packed_bytes_to_av_frame）"""
  _write_packed_bytes_to_av_frame(
      av_frame, raw_bytes, src_w, src_h, 4, dst_w=dst_w, dst_h=dst_h
  )


def _get_premul_lut() -> tuple[bytes, ...]:
  """延遲建立 alpha 預乘查找表（256x256 位元組，供純 PyAV 透明黑底合成備援使用）"""
  global _PREMUL_LUT
  if _PREMUL_LUT is None:
    _PREMUL_LUT = tuple(
        bytes((c * a + 127) // 255 for c in range(256))
        for a in range(256)
    )
  return _PREMUL_LUT


def _create_alpha_black_filter_graph(
    in_vs,
    src_frame,
    crop_box: tuple[int, int, int, int] | None = None,
    dst_size: tuple[int, int] | None = None,
    target_pix_fmt: str | None = None,
    clear_sar: bool = False,
    worker_count: int = 1,
):
  """建立 FFmpeg 原生 C 層純黑底合成濾鏡圖（可選一併串接裁切、多執行緒 Lanczos 縮放、去 SAR 與像素格式轉換）"""
  graph = av.filter.Graph()
  try:
    graph.threads = _compute_filter_threads(worker_count)
  except Exception:
    pass
  fmt = getattr(src_frame, "format", None)
  fmt_name = str(getattr(fmt, "name", fmt or "argb"))
  tb = (
      getattr(src_frame, "time_base", None)
      or getattr(in_vs, "time_base", None)
      or Fraction(1, 1000)
  )
  buf = graph.add_buffer(
      width=int(src_frame.width),
      height=int(src_frame.height),
      format=fmt_name,
      time_base=tb,
  )
  cur = buf
  cur_w = int(src_frame.width)
  cur_h = int(src_frame.height)
  if crop_box is not None:
    cx, cy, cw, ch = crop_box
    crop_f = graph.add("crop", f"{cw}:{ch}:{cx}:{cy}")
    cur.link_to(crop_f)
    cur = crop_f
    cur_w, cur_h = int(cw), int(ch)
  fmt_f = graph.add("format", "gbrap")
  premul_f = graph.add("premultiply", "inplace=1")
  cur.link_to(fmt_f)
  fmt_f.link_to(premul_f)
  cur = premul_f
  if dst_size is not None and (cur_w != dst_size[0] or cur_h != dst_size[1]):
    scale_f = graph.add(
        "scale",
        f"{dst_size[0]}:{dst_size[1]}:flags={SCALE_INTERPOLATION.lower()}",
    )
    cur.link_to(scale_f)
    cur = scale_f
  if clear_sar:
    sar_f = graph.add("setsar", "0")
    cur.link_to(sar_f)
    cur = sar_f
  if target_pix_fmt:
    out_fmt_f = graph.add("format", target_pix_fmt)
    cur.link_to(out_fmt_f)
    cur = out_fmt_f
  sink = graph.add("buffersink")
  cur.link_to(sink)
  graph.configure()
  return graph


def _composite_av_frame_over_black(
    frm,
    crop_w: int | None = None,
    crop_h: int | None = None,
    want_rgb: bool = False,
    preview_fmt: str = "rgb24",
):
  """純 PyAV 備援：將含透明通道之 VideoFrame 預乘合成於純黑底並輸出不透明 rgb24 VideoFrame"""
  cur_fmt = str(getattr(getattr(frm, "format", None), "name", "") or "").lower()
  rgba_frm = frm if cur_fmt == "rgba" else frm.reformat(format="rgba")
  src_w = int(rgba_frm.width)
  src_h = int(rgba_frm.height)
  raw_rgba = _extract_packed_plane_bytes(rgba_frm, 4)

  out_w = src_w if crop_w is None else max(1, min(src_w, int(crop_w)))
  out_h = src_h if crop_h is None else max(1, min(src_h, int(crop_h)))
  if out_w != src_w or out_h != src_h:
    row_stride = src_w * 4
    copy_row = out_w * 4
    mv_in = memoryview(raw_rgba)
    raw_rgba = b"".join(
        mv_in[y * row_stride : y * row_stride + copy_row] for y in range(out_h)
    )

  n_px = out_w * out_h
  alpha_plane = raw_rgba[3::4]
  if alpha_plane == b"\xff" * n_px:
    rgb_out = bytearray(n_px * 3)
    rgb_out[0::3] = raw_rgba[0::4]
    rgb_out[1::3] = raw_rgba[1::4]
    rgb_out[2::3] = raw_rgba[2::4]
    rgb_bytes = bytes(rgb_out)
  else:
    lut = _get_premul_lut()
    rgb_out = bytearray(n_px * 3)
    r_src = raw_rgba[0::4]
    g_src = raw_rgba[1::4]
    b_src = raw_rgba[2::4]
    oi = 0
    for r, g, b, a in zip(r_src, g_src, b_src, alpha_plane):
      if a == 255:
        rgb_out[oi] = r
        rgb_out[oi + 1] = g
        rgb_out[oi + 2] = b
      elif a != 0:
        row_lut = lut[a]
        rgb_out[oi] = row_lut[r]
        rgb_out[oi + 1] = row_lut[g]
        rgb_out[oi + 2] = row_lut[b]
      oi += 3
    rgb_bytes = bytes(rgb_out)

  out_frm = av.VideoFrame(out_w, out_h, "rgb24")
  _write_packed_bytes_to_av_frame(out_frm, rgb_bytes, out_w, out_h, 3)
  if not want_rgb:
    return out_frm, None
  if preview_fmt == "rgb24" and (
      out_w <= PREVIEW_MAX_CACHE[0] and out_h <= PREVIEW_MAX_CACHE[1]
  ):
    return out_frm, _RawFrameImage(out_w, out_h, "rgb24", rgb_bytes)
  return out_frm, _av_frame_to_raw_image(
      out_frm,
      target_fmt=preview_fmt,
      max_size=PREVIEW_MAX_CACHE,
      interpolation="BILINEAR",
  )


def _convert_single_webp_core(
    webp_path: Path,
    output_mp4: Path,
    fallback_fps: int,
    auto_source_fps: bool,
    scale_pct: int,
    preset_key: str,
    cached_durations: list[int] | None,
    allow_preview: bool,
    avg_bitrate_kbps: int | None,
    worker_count: int,
    encoder_key: str,
    hw_caps: dict[str, dict[str, object]] | None,
    lang: str,
    resume_event,
    stop_event,
    on_log,
    on_actual_work,
    on_progress,
    is_preview_enabled=None,
    on_claim_preview=None,
    on_push_preview=None,
    on_release_preview=None,
    hw_init_lock=None,
    hw_last_init=None,
    audio_mode: str = DEFAULT_AUDIO_MODE,
    audio_bitrate_kbps: int = DEFAULT_AUDIO_BITRATE_KBPS,
    target_res: str | None = None,
    keep_aspect: bool = True,
    custom_ffmpeg_args: str = "",
    auto_crop: bool = False,
    show_internal_params: bool = DEFAULT_SHOW_INTERNAL_PARAMS,
    on_metrics=None,
    get_preview_max_size=None,
) -> bool:
  """單檔轉檔核心（支援 WebP/GIF/APNG 與 MP4/WebM，同時供單檔執行緒與多檔子行程共用）"""
  if is_video_media_path(webp_path):
    return _convert_single_video_core(
        video_path=webp_path,
        output_mp4=output_mp4,
        fallback_fps=fallback_fps,
        auto_source_fps=auto_source_fps,
        scale_pct=scale_pct,
        preset_key=preset_key,
        allow_preview=allow_preview,
        avg_bitrate_kbps=avg_bitrate_kbps,
        worker_count=worker_count,
        encoder_key=encoder_key,
        hw_caps=hw_caps,
        lang=lang,
        resume_event=resume_event,
        stop_event=stop_event,
        on_log=on_log,
        on_actual_work=on_actual_work,
        on_progress=on_progress,
        is_preview_enabled=is_preview_enabled,
        on_claim_preview=on_claim_preview,
        on_push_preview=on_push_preview,
        on_release_preview=on_release_preview,
        hw_init_lock=hw_init_lock,
        hw_last_init=hw_last_init,
        audio_mode=audio_mode,
        audio_bitrate_kbps=audio_bitrate_kbps,
        target_res=target_res,
        keep_aspect=keep_aspect,
        custom_ffmpeg_args=custom_ffmpeg_args,
        auto_crop=auto_crop,
        show_internal_params=show_internal_params,
        on_metrics=on_metrics,
        get_preview_max_size=get_preview_max_size,
    )
  t_task_start = time.monotonic()
  had_pause = False
  paused_total_sec = 0.0
  t_first_frame: float | None = None
  t_last_frame: float | None = None
  encoded_frame_count = 0
  aborted = False
  temp_mp4 = output_mp4.with_name(f"{output_mp4.name}.tmp")
  session_id: int | None = None
  container_opts = extract_custom_container_options(custom_ffmpeg_args)
  entered_encoder = False
  src_file_size = _safe_file_size(webp_path)

  pyav_img_in = None
  try:
    img_ext = webp_path.suffix.lower()
    if img_ext == ".gif":
      img_may_have_alpha = True
      hdr_w, hdr_h, hdr_durs, parsed_hdr = parse_gif_info(webp_path)
    elif img_ext in (".apng", ".png"):
      img_may_have_alpha = True
      hdr_w, hdr_h, hdr_durs, parsed_hdr = parse_apng_info(webp_path)
    else:
      hdr_w, hdr_h, hdr_durs, parsed_hdr, img_may_have_alpha = (
          parse_webp_riff_info_and_alpha(webp_path)
      )

    if not hdr_w or not hdr_h or (not parsed_hdr and not cached_durations):
      pb_w, pb_h, pb_durs = _probe_image_with_pyav(
          webp_path, need_durations=(not parsed_hdr and not cached_durations)
      )
      if not hdr_w or not hdr_h:
        hdr_w, hdr_h = pb_w, pb_h
      if not parsed_hdr and pb_durs:
        hdr_durs = pb_durs
        parsed_hdr = True

    is_anim_hint = (
        len(hdr_durs) > 1
        or (cached_durations is not None and len(cached_durations) > 1)
    )
    pyav_img_in = _open_pyav_image_container(
        webp_path,
        is_anim_hint=is_anim_hint,
        large_buffer=True,
        file_size=src_file_size,
        worker_count=worker_count,
    )
    if not pyav_img_in.streams.video:
      raise _SourceDecodeError(f"No video/image stream in {webp_path.name}")
    init_vs = pyav_img_in.streams.video[0]
    src_w = int(hdr_w or getattr(init_vs, "width", 0) or 0)
    src_h = int(hdr_h or getattr(init_vs, "height", 0) or 0)
    if src_w <= 0 or src_h <= 0:
      pb_w, pb_h, _ = _probe_image_with_pyav(webp_path, need_durations=False)
      src_w = int(pb_w or 0)
      src_h = int(pb_h or 0)
    if src_w <= 0 or src_h <= 0:
      raise _SourceDecodeError(f"Invalid image dimensions in {webp_path.name}")

    if cached_durations and len(cached_durations) > 1:
      total_frames = len(cached_durations)
      strict_frame_limit = True
    elif len(hdr_durs) > 1:
      total_frames = len(hdr_durs)
      strict_frame_limit = True
    else:
      vs_frames = int(getattr(init_vs, "frames", 0) or 0)
      total_frames = max(1, vs_frames)
      strict_frame_limit = False

    try:
      codec_name, target_pix_fmt, bitrate_bps, stream_opts = (
          build_encoder_config(
              encoder_key,
              preset_key,
              avg_bitrate_kbps,
              worker_count=worker_count,
              hw_caps=hw_caps,
              custom_ffmpeg_args=custom_ffmpeg_args,
              expected_frames=total_frames,
          )
      )
      omit_aspect_ratio = bool(target_res) and not keep_aspect
      width, height = compute_output_dimensions(
          src_w,
          src_h,
          scale_pct=scale_pct,
          target_res=target_res,
          keep_aspect=keep_aspect,
      )

      use_vfr = False
      vfr_durations: list[int] = []
      vfr_default_ms = max(1, int(round(1000.0 / max(1, fallback_fps))))
      cfr_rate = Fraction(fallback_fps, 1)

      if auto_source_fps:
        if cached_durations and len(cached_durations) == total_frames:
          raw_durs = cached_durations
        elif len(hdr_durs) == total_frames:
          raw_durs = hdr_durs
        else:
          raw_durs = extract_webp_frame_durations(webp_path)
        analysis = analyze_vfr_durations(raw_durs, total_frames=total_frames)
        if analysis["use_vfr"]:
          use_vfr = True
          vfr_durations = analysis["durations"]
          vfr_default_ms = analysis["avg_ms"]
          nominal_rate = fps_to_rate(analysis["avg_fps"])
          avg_fps_str = format_fps(analysis["avg_fps"])
          if analysis["zero_count"] > 0:
            mode_desc = tr(
                lang,
                "mode_vfr_fixed",
                fps=avg_fps_str,
                avg_ms=analysis["avg_ms"],
                zero=analysis["zero_count"],
            )
          else:
            mode_desc = tr(lang, "mode_vfr", fps=avg_fps_str)
        elif analysis["reason"] == "too_many_zero":
          nominal_rate = cfr_rate
          mode_desc = tr(
              lang,
              "mode_cfr_zero",
              fps=fallback_fps,
              zero=analysis["zero_count"],
              total=total_frames,
          )
        else:
          nominal_rate = cfr_rate
          mode_desc = tr(lang, "mode_cfr_static", fps=fallback_fps)
      else:
        nominal_rate = cfr_rate
        mode_desc = tr(lang, "mode_cfr", fps=fallback_fps)

      size_desc = format_output_size_spec(
          scale_pct, target_res, keep_aspect, lang=lang, for_batch=False
      )
      on_log(
          tr(
              lang,
              "log_file_spec",
              src_w=src_w,
              src_h=src_h,
              dst_w=width,
              dst_h=height,
              size_desc=size_desc,
              mode=mode_desc,
          )
      )
      if show_internal_params:
        on_log(
            _format_effective_encoder_log(
                lang, codec_name, bitrate_bps, stream_opts
            )
        )
      if allow_preview and on_claim_preview is not None:
        session_id = on_claim_preview(webp_path.name, (width, height))
      frame_pixels = float(max(1, width * height))
      actual_item_work = frame_pixels * float(total_frames)
      on_actual_work(actual_item_work)

      # 生產者－消費者雙執行緒管線：全程使用 PyAV / FFmpeg C 層管線解碼（WebP / GIF / APNG / PNG）
      frame_queue: queue.Queue = queue.Queue(
          maxsize=_compute_decode_queue_size(width, height, worker_count=worker_count)
      )
      producer_stop = threading.Event()
      min_preview_interval = 1.0 / CONV_PREVIEW_MAX_FPS
      base_img_w = max(2, (src_w // 2) * 2)
      base_img_h = max(2, (src_h // 2) * 2)
      need_swscale_resize = (width != base_img_w) or (height != base_img_h)
      need_odd_crop = (not need_swscale_resize) and (
          src_w != width or src_h != height
      )
      odd_crop_box = (0, 0, width, height) if need_odd_crop else None
      _prev_fmt = "bgr0" if sys.platform == "win32" else "rgb24"

      def _decode_producer():
        nonlocal pyav_img_in
        last_prev_ts = 0.0
        reformatter = _make_video_reformatter()
        prev_reformatter = _make_video_reformatter() if allow_preview else None

        def _wait_if_paused() -> bool:
          while not resume_event.is_set():
            if stop_event.is_set() or producer_stop.is_set():
              return False
            time.sleep(0.05)
          return not (stop_event.is_set() or producer_stop.is_set())

        def _check_want_preview(frame_idx: int) -> bool:
          nonlocal last_prev_ts
          if (
              allow_preview
              and is_preview_enabled is not None
              and is_preview_enabled()
          ):
            now_dec = time.monotonic()
            if (
                frame_idx == 1
                or (now_dec - last_prev_ts) >= min_preview_interval
            ):
              last_prev_ts = now_dec
              return True
          return False

        def _put_item(item) -> bool:
          while True:
            if stop_event.is_set() or producer_stop.is_set():
              return False
            try:
              frame_queue.put(item, timeout=0.1)
              return True
            except queue.Full:
              continue

        def _reformat_to_yuv(av_frame):
          if need_swscale_resize and (
              av_frame.width != width or av_frame.height != height
          ):
            if reformatter is not None:
              return reformatter.reformat(
                  av_frame,
                  width=width,
                  height=height,
                  format=target_pix_fmt,
                  interpolation=SCALE_INTERPOLATION,
              )
            return av_frame.reformat(
                width=width,
                height=height,
                format=target_pix_fmt,
                interpolation=SCALE_INTERPOLATION,
            )
          if reformatter is not None:
            return reformatter.reformat(
                av_frame,
                format=target_pix_fmt,
                interpolation="FAST_BILINEAR",
            )
          return av_frame.reformat(
              format=target_pix_fmt,
              interpolation="FAST_BILINEAR",
          )

        try:
          decoded_count = 0

          # 統一純 PyAV 解碼路徑（支援 webp_anim、靜態 webp、gif、apng、png）
          if pyav_img_in is not None:
            try:
              in_vs = pyav_img_in.streams.video[0]
              try:
                in_vs.thread_type = "AUTO"
              except Exception:
                pass
              alpha_graph = None
              alpha_graph_sig = None
              alpha_graph_failed = False
              prep_graph = None
              prep_graph_sig = None
              prep_graph_failed = False
              crop_graph = None
              crop_graph_sig = None
              crop_graph_failed = False

              for frm in _iter_decoded_frames_safe(
                  pyav_img_in, in_vs, stop_event=stop_event
              ):
                if not _wait_if_paused():
                  return
                frame_idx = decoded_count + 1
                if strict_frame_limit and frame_idx > total_frames:
                  break

                want_preview = _check_want_preview(frame_idx)
                raw_fmt = getattr(frm, "format", None)
                raw_fmt_name = str(
                    getattr(raw_fmt, "name", raw_fmt) or ""
                ).lower()
                work_frm = frm
                yuv_frame = None
                preview_raw_override = None

                if img_may_have_alpha and _is_alpha_pix_fmt(raw_fmt_name):
                  if not alpha_graph_failed:
                    cur_sig = (frm.width, frm.height, raw_fmt_name, odd_crop_box)
                    try:
                      if alpha_graph is None or alpha_graph_sig != cur_sig:
                        alpha_graph = _create_alpha_black_filter_graph(
                            in_vs,
                            frm,
                            crop_box=odd_crop_box,
                            dst_size=(width, height) if need_swscale_resize else None,
                            target_pix_fmt=target_pix_fmt,
                            clear_sar=omit_aspect_ratio,
                            worker_count=worker_count,
                        )
                        alpha_graph_sig = cur_sig
                      alpha_graph.push(frm)
                      yuv_frame = alpha_graph.pull()
                      work_frm = yuv_frame
                    except Exception:
                      alpha_graph = None
                      alpha_graph_failed = True
                      work_frm, preview_raw_override = (
                          _composite_av_frame_over_black(
                              frm,
                              crop_w=width if need_odd_crop else None,
                              crop_h=height if need_odd_crop else None,
                              want_rgb=want_preview,
                              preview_fmt=_prev_fmt,
                          )
                      )
                  else:
                    work_frm, preview_raw_override = (
                        _composite_av_frame_over_black(
                            frm,
                            crop_w=width if need_odd_crop else None,
                            crop_h=height if need_odd_crop else None,
                            want_rgb=want_preview,
                            preview_fmt=_prev_fmt,
                        )
                    )
                else:
                  need_odd_this = (
                      need_odd_crop
                      and odd_crop_box is not None
                      and (frm.width != width or frm.height != height)
                  )
                  need_scale_this = need_swscale_resize and (
                      frm.width != width or frm.height != height
                  )
                  if not prep_graph_failed and (need_odd_this or need_scale_this):
                    cur_sig = (frm.width, frm.height, raw_fmt_name)
                    try:
                      if prep_graph is None or prep_graph_sig != cur_sig:
                        prep_graph = _create_video_preprocess_graph(
                            in_vs,
                            frm,
                            odd_crop_box if need_odd_this else None,
                            width,
                            height,
                            target_pix_fmt,
                            clear_sar=omit_aspect_ratio,
                            worker_count=worker_count,
                        )
                        prep_graph_sig = cur_sig
                      prep_graph.push(frm)
                      yuv_frame = prep_graph.pull()
                      work_frm = yuv_frame
                    except Exception:
                      prep_graph = None
                      prep_graph_failed = True
                      yuv_frame = None

                  if yuv_frame is None and need_odd_this and odd_crop_box is not None:
                    if not crop_graph_failed:
                      cur_sig = (frm.width, frm.height, raw_fmt_name)
                      try:
                        if crop_graph is None or crop_graph_sig != cur_sig:
                          crop_graph = _create_video_crop_graph(
                              in_vs, frm, odd_crop_box
                          )
                          crop_graph_sig = cur_sig
                        crop_graph.push(frm)
                        work_frm = crop_graph.pull()
                      except Exception:
                        crop_graph = None
                        crop_graph_failed = True
                        work_frm, preview_raw_override = _crop_video_frame_pyav(
                            frm,
                            odd_crop_box,
                            preview_fmt=(_prev_fmt if want_preview else None),
                        )
                    else:
                      work_frm, preview_raw_override = _crop_video_frame_pyav(
                          frm,
                          odd_crop_box,
                          preview_fmt=(_prev_fmt if want_preview else None),
                      )

                if yuv_frame is None:
                  yuv_frame = _reformat_to_yuv(work_frm)
                preview_img = None
                if want_preview:
                  if preview_raw_override is not None:
                    preview_img = preview_raw_override
                  else:
                    try:
                      prev_max = (
                          get_preview_max_size()
                          if get_preview_max_size is not None
                          else PREVIEW_MAX_CACHE
                      )
                      if (
                          not isinstance(prev_max, tuple)
                          or len(prev_max) != 2
                          or prev_max[0] <= 0
                          or prev_max[1] <= 0
                      ):
                        prev_max = PREVIEW_MAX_CACHE
                      prev_src = (
                          yuv_frame
                          if (
                              (yuv_frame.width * yuv_frame.height)
                              <= (work_frm.width * work_frm.height)
                              or omit_aspect_ratio
                          )
                          else work_frm
                      )
                      preview_img = _av_frame_to_raw_image(
                          prev_src,
                          target_fmt=_prev_fmt,
                          max_size=prev_max,
                          interpolation="FAST_BILINEAR",
                          reformatter=prev_reformatter,
                          preserve_stride=True,
                      )
                    except Exception:
                      preview_img = None

                if not _put_item(("frame", frame_idx, yuv_frame, preview_img)):
                  return
                decoded_count += 1
            finally:
              try:
                pyav_img_in.close()
              except Exception:
                pass
              pyav_img_in = None

          _put_item(("eof", None, None, None))
        except Exception as exc:
          wrapped_exc = (
              exc
              if isinstance(exc, _SourceDecodeError)
              else _SourceDecodeError(str(exc))
          )
          while not producer_stop.is_set():
            try:
              frame_queue.put(("error", wrapped_exc, None, None), timeout=0.1)
              break
            except queue.Full:
              try:
                frame_queue.get_nowait()
              except queue.Empty:
                pass

      decode_thread = threading.Thread(target=_decode_producer, daemon=True)
      decode_thread.start()

      last_pct_int = -1
      last_pct_float = -1.0
      ms_tb = Fraction(1, 1000)
      pts_ms = 0
      pts_to_duration: dict[int, int] = {}
      last_mux_dts: int | None = None

      try:
        # 等待第 1 幀解碼完成再開啟輸出容器（不鎖定硬體初始化，讓多行程／多檔真正並發建立編碼工作階段）
        first_item = None
        while True:
          if not resume_event.is_set():
            had_pause = True
            while not resume_event.is_set():
              if stop_event.is_set():
                aborted = True
                break
              time.sleep(0.05)
          if stop_event.is_set() or aborted:
            aborted = True
            break
          try:
            first_item = frame_queue.get(timeout=0.1)
            break
          except queue.Empty:
            continue

        if not aborted and first_item is not None:
          if first_item[0] == "error":
            raise first_item[1]

        if not aborted and first_item is not None and first_item[0] == "frame":
          entered_encoder = True
          # 先寫入 .mp4.tmp 暫存檔並明確指定 format="mp4"，完成後再原子取代目標檔
          with _open_av_output_buffered(
              temp_mp4,
              format="mp4",
              options=container_opts,
              ref_source_bytes=src_file_size,
              worker_count=worker_count,
          ) as container:
            stream = _add_configured_video_stream(
                container,
                codec_name,
                rate=nominal_rate,
                width=width,
                height=height,
                pix_fmt=target_pix_fmt,
                bitrate_bps=bitrate_bps,
                stream_opts=stream_opts,
                omit_aspect_ratio=omit_aspect_ratio,
            )
            mux_sar_cleared = False

            if use_vfr:
              stream.time_base = ms_tb
              stream.codec_context.time_base = ms_tb

            encode_start_ts: float | None = None
            fps_samples: deque[tuple[float, int]] = deque()
            last_fps_push_ts = 0.0
            fps_push_interval = 0.25
            pending_item = first_item

            while True:
              if pending_item is not None:
                kind, payload_a, yuv_frame, preview_img = pending_item
                pending_item = None
              else:
                if not resume_event.is_set():
                  had_pause = True
                  pause_started = time.monotonic()
                  while not resume_event.is_set():
                    if stop_event.is_set():
                      aborted = True
                      break
                    time.sleep(0.05)
                  if encode_start_ts is not None:
                    paused_total_sec += time.monotonic() - pause_started

                if stop_event.is_set():
                  aborted = True
                  break

                try:
                  kind, payload_a, yuv_frame, preview_img = frame_queue.get(
                      timeout=0.1
                  )
                except queue.Empty:
                  continue

              if kind == "eof":
                break
              if kind == "error":
                raise payload_a

              frame_idx = payload_a
              if use_vfr:
                dur_ms = (
                    vfr_durations[frame_idx - 1]
                    if frame_idx - 1 < len(vfr_durations)
                    else vfr_default_ms
                )
                dur_ms = max(1, int(dur_ms))
                yuv_frame.pts = pts_ms
                yuv_frame.time_base = ms_tb
                pts_to_duration[pts_ms] = dur_ms
                pts_ms += dur_ms
              else:
                # 清除 webp_anim 來源解封裝殘留之毫秒 PTS，維持標準 CFR 連續幀序
                yuv_frame.pts = None

              _reset_frame_pict_type(yuv_frame)
              if omit_aspect_ratio:
                _clear_aspect_ratio(yuv_frame)
              enc_pkts = stream.encode(yuv_frame)
              if omit_aspect_ratio and not mux_sar_cleared and enc_pkts:
                _clear_aspect_ratio(stream)
                _clear_aspect_ratio(getattr(stream, "codec_context", None))
                mux_sar_cleared = True
              for packet in enc_pkts:
                if use_vfr:
                  last_mux_dts = _mux_vfr_packet_core(
                      container, packet, ms_tb, pts_to_duration, last_mux_dts
                  )
                else:
                  container.mux(packet)

              now = time.monotonic()
              encoded_frame_count = frame_idx
              t_last_frame = now
              if frame_idx == 1:
                if custom_ffmpeg_args and custom_ffmpeg_args.strip():
                  _check_unconsumed_encoder_options(
                      stream, codec_name, lang, on_log
                  )
                t_first_frame = now
                encode_start_ts = now
                fps_samples.append((0.0, 1))
                fps_update = None
                avg_fps_update = None
              else:
                if encode_start_ts is None:
                  encode_start_ts = now
                  fps_samples.append((0.0, frame_idx))
                active_elapsed = max(
                    0.0, (now - encode_start_ts) - paused_total_sec
                )
                fps_samples.append((active_elapsed, frame_idx))
                while (
                    len(fps_samples) > 2
                    and (active_elapsed - fps_samples[1][0]) >= FPS_DISPLAY_WINDOW_SEC
                ):
                  fps_samples.popleft()

                fps_update = None
                avg_fps_update = None
                if (
                    frame_idx == 2
                    or frame_idx == total_frames
                    or (now - last_fps_push_ts) >= fps_push_interval
                ):
                  win_dt = active_elapsed - fps_samples[0][0]
                  win_df = frame_idx - fps_samples[0][1]
                  if win_dt >= 0.001 and win_df > 0:
                    last_fps_push_ts = now
                    fps_update = win_df / win_dt
                  if active_elapsed >= 0.001:
                    avg_fps_update = frame_idx / active_elapsed

              # 第 1 幀起即至少顯示 1%（不再卡在 0%），長動畫依精確比例平滑推進
              if total_frames <= 1:
                pct_val = 99.0
              else:
                pct_val = min(99.9, max(1.0, frame_idx * 100.0 / total_frames))
              pct_int = min(99, max(1, int(pct_val)))
              pct_update: float | None = None
              if pct_int != last_pct_int or (pct_val - last_pct_float) >= 0.5:
                last_pct_int = pct_int
                last_pct_float = pct_val
                pct_update = pct_val

              if pct_update is not None or fps_update is not None:
                on_progress(
                    pct_update,
                    fps_update,
                    min(actual_item_work, float(frame_idx) * frame_pixels),
                    avg_fps_update,
                )

              if (
                  allow_preview
                  and session_id is not None
                  and is_preview_enabled is not None
                  and is_preview_enabled()
                  and on_push_preview is not None
                  and preview_img is not None
              ):
                on_push_preview(
                    preview_img,
                    frame_idx,
                    total_frames,
                    session_id,
                    (width, height),
                )

            if not aborted:
              flush_pkts = stream.encode()
              if omit_aspect_ratio and not mux_sar_cleared and flush_pkts:
                _clear_aspect_ratio(stream)
                _clear_aspect_ratio(getattr(stream, "codec_context", None))
                mux_sar_cleared = True
              for packet in flush_pkts:
                if use_vfr:
                  last_mux_dts = _mux_vfr_packet_core(
                      container, packet, ms_tb, pts_to_duration, last_mux_dts
                  )
                else:
                  container.mux(packet)
              on_progress(100.0, None, actual_item_work)
      finally:
        producer_stop.set()
        while True:
          try:
            frame_queue.get_nowait()
          except queue.Empty:
            break
        decode_thread.join(timeout=5.0)
    finally:
      if pyav_img_in is not None:
        try:
          pyav_img_in.close()
        except Exception:
          pass
  except Exception as exc:
    temp_mp4.unlink(missing_ok=True)
    # 若硬體編碼無法處理特定檔案（例如過小解析度或並行階段上限），自動改用 CPU 重試該檔（排除來源解碼錯誤）
    if (
        entered_encoder
        and not isinstance(exc, _SourceDecodeError)
        and encoder_key != "cpu"
        and not stop_event.is_set()
    ):
      enc_label = str(
          ENCODER_SPECS.get(encoder_key, {}).get("label", encoder_key)
      )
      on_log(tr(lang, "log_hw_fallback", encoder=enc_label, err=exc))
      if on_release_preview is not None:
        on_release_preview()
      return _convert_single_webp_core(
          webp_path=webp_path,
          output_mp4=output_mp4,
          fallback_fps=fallback_fps,
          auto_source_fps=auto_source_fps,
          scale_pct=scale_pct,
          preset_key=preset_key,
          cached_durations=cached_durations,
          allow_preview=allow_preview,
          avg_bitrate_kbps=avg_bitrate_kbps,
          worker_count=worker_count,
          encoder_key="cpu",
          hw_caps=None,
          lang=lang,
          resume_event=resume_event,
          stop_event=stop_event,
          on_log=on_log,
          on_actual_work=on_actual_work,
          on_progress=on_progress,
          is_preview_enabled=is_preview_enabled,
          on_claim_preview=on_claim_preview,
          on_push_preview=on_push_preview,
          on_release_preview=on_release_preview,
          target_res=target_res,
          keep_aspect=keep_aspect,
          custom_ffmpeg_args=custom_ffmpeg_args,
          show_internal_params=show_internal_params,
          on_metrics=on_metrics,
          get_preview_max_size=get_preview_max_size,
      )
    raise
  finally:
    if on_release_preview is not None:
      on_release_preview()

  if aborted:
    temp_mp4.unlink(missing_ok=True)
    return False

  os.replace(temp_mp4, output_mp4)
  if on_metrics is not None and t_first_frame is not None and t_last_frame is not None:
    t_task_end = time.monotonic()
    head_s = max(0.0, t_first_frame - t_task_start)
    enc_s = max(0.0, (t_last_frame - t_first_frame) - paused_total_sec)
    tail_s = max(0.0, t_task_end - t_last_frame)
    total_active_s = max(0.001, (t_task_end - t_task_start) - paused_total_sec)
    avg_fps_val = (
        (encoded_frame_count / enc_s)
        if (encoded_frame_count >= 2 and enc_s >= 0.001)
        else (encoded_frame_count / total_active_s)
    )
    est_dur_s = (
        (sum(vfr_durations) / 1000.0)
        if (use_vfr and vfr_durations)
        else (encoded_frame_count / float(max(1, fallback_fps)))
    )
    is_long_img = (
        est_dur_s >= ETA_LONG_VIDEO_SEC
        or encoded_frame_count >= ETA_LONG_VIDEO_FRAMES
    )
    try:
      on_metrics({
          "encoder_key": encoder_key,
          "preset_key": preset_key,
          "media_kind": "image",
          "dst_w": int(width),
          "dst_h": int(height),
          "frames": int(encoded_frame_count),
          "dur_sec": est_dur_s,
          "is_long": bool(is_long_img),
          "head_sec": head_s,
          "encode_sec": enc_s,
          "tail_sec": tail_s,
          "avg_fps": avg_fps_val,
          "auto_crop": False,
          "had_custom_args": bool(custom_ffmpeg_args and custom_ffmpeg_args.strip()),
          "had_pause": bool(had_pause),
      })
    except Exception:
      pass
  return True


def _mp_conversion_worker_main(
    conn,
    mp_resume_event,
    mp_stop_event,
    mp_hw_init_lock=None,
    mp_hw_last_init=None,
):
  """多檔並行專用獨立子行程主迴圈：每個並行任務擁有獨立 GIL 與 PyAV 封裝環境，互不阻塞"""
  enable_windows_error_mode()
  _set_current_process_below_normal_win32()
  try:
    _ensure_av()
  except Exception:
    pass
  try:
    while True:
      if mp_stop_event.is_set():
        break
      try:
        if not conn.poll(0.1):
          continue
        msg = conn.recv()
      except (EOFError, OSError, BrokenPipeError):
        break

      if not msg or msg[0] == "shutdown":
        break
      if msg[0] != "task":
        continue

      task = msg[1]
      _set_current_process_power_throttling_win32(disable=True)
      try:
        completed = _convert_single_webp_core(
            webp_path=Path(task["webp_path"]),
            output_mp4=Path(task["output_mp4"]),
            fallback_fps=task["fallback_fps"],
            auto_source_fps=task["auto_source_fps"],
            scale_pct=task["scale_pct"],
            preset_key=task["preset_key"],
            cached_durations=task["cached_durations"],
            allow_preview=False,
            avg_bitrate_kbps=task["avg_bitrate_kbps"],
            worker_count=task["worker_count"],
            encoder_key=task["encoder_key"],
            hw_caps=task["hw_caps"],
            lang=task["lang"],
            resume_event=mp_resume_event,
            stop_event=mp_stop_event,
            on_log=lambda text: conn.send(("log", text)),
            on_actual_work=lambda w: conn.send(("actual_work", w)),
            on_progress=lambda pct, fps, work, avg_fps=None: conn.send(
                ("progress", pct, fps, work, avg_fps)
            ),
            hw_init_lock=mp_hw_init_lock,
            hw_last_init=mp_hw_last_init,
            audio_mode=task.get("audio_mode", DEFAULT_AUDIO_MODE),
            audio_bitrate_kbps=task.get(
                "audio_bitrate_kbps", DEFAULT_AUDIO_BITRATE_KBPS
            ),
            target_res=task.get("target_res"),
            keep_aspect=bool(task.get("keep_aspect", True)),
            custom_ffmpeg_args=str(task.get("custom_ffmpeg_args", "")),
            auto_crop=bool(task.get("auto_crop", False)),
            show_internal_params=bool(
                task.get("show_internal_params", DEFAULT_SHOW_INTERNAL_PARAMS)
            ),
            on_metrics=lambda m: conn.send(("metrics", m)),
        )
        conn.send(("result", bool(completed), None))
      except Exception as exc:
        try:
          conn.send(("result", False, str(exc)))
        except Exception:
          break
      finally:
        _set_current_process_power_throttling_win32(disable=False)
  finally:
    _set_current_process_power_throttling_win32(disable=False)
    try:
      conn.close()
    except Exception:
      pass


_INVALID_FILENAME_CHARS = set('<>:"/\\|?*')
_WINDOWS_RESERVED_STEMS = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def has_invalid_filename_chars(raw_name: str) -> bool:
  """檢查檔名是否包含 Windows/跨平台非法字元或控制字元"""
  for ch in raw_name:
    if ord(ch) < 32 or ch in _INVALID_FILENAME_CHARS:
      return True
  return False


def sanitize_mp4_filename(raw_name: str, fallback_stem: str = "merged") -> str:
  """清理使用者輸入或自動生成的合併檔名，確保合法且具備 .mp4 副檔名"""
  cleaned = "".join(
      "_" if (ord(ch) < 32 or ch in _INVALID_FILENAME_CHARS) else ch
      for ch in raw_name.strip()
  )
  cleaned = cleaned.rstrip(" .")
  if cleaned.lower().endswith(".mp4"):
    stem = cleaned[:-4].rstrip(" .")
  else:
    stem = cleaned
  if not stem:
    stem = fallback_stem
  if stem.upper() in _WINDOWS_RESERVED_STEMS:
    stem = f"{stem}_merged"
  return f"{stem}.mp4"


def suggest_merged_filename(
    paths: list[Path],
    output_dir: Path,
    reserved_paths: set[Path] | None = None,
    check_disk: bool = True,
) -> str:
  """以第一個檔案檔名加上 _merged 作為預設合併檔名，並自動避開現存檔、單檔輸出與其他合併群組衝突"""
  stems = [p.stem for p in paths if p.stem]
  if stems:
    first_stem = stems[0]
    base_stem = (
        first_stem
        if first_stem.casefold().endswith("_merged")
        else f"{first_stem}_merged"
    )
  else:
    base_stem = "merged"

  sanitized = sanitize_mp4_filename(base_stem)
  stem = sanitized[:-4]

  avoid_keys: set[str] = set()
  for p in paths:
    for cand_p in (p, get_default_output_mp4_path(p)):
      avoid_keys.add(_norm_path_key(cand_p))
  if reserved_paths:
    for rp in reserved_paths:
      avoid_keys.add(_norm_path_key(rp))

  def _is_taken(cand_name: str) -> bool:
    cand_path = output_dir / cand_name
    if check_disk:
      try:
        if cand_path.exists():
          return True
      except OSError:
        pass
    return _norm_path_key(cand_path) in avoid_keys

  if not _is_taken(sanitized):
    return sanitized

  num = 1
  while True:
    cand = f"{stem}({num}).mp4"
    if not _is_taken(cand):
      return cand
    num += 1


def _add_remux_stream(out_container, in_stream):
  """相容 PyAV 14+ (add_stream_from_template) 與舊版 (add_stream(template=...)) 建立無損拷貝串流"""
  if hasattr(out_container, "add_stream_from_template"):
    return out_container.add_stream_from_template(in_stream)
  return out_container.add_stream(template=in_stream)


def _analyze_merge_inputs(
    mp4_paths: list[Path], audio_mode: str = DEFAULT_AUDIO_MODE
) -> dict:
  """檢查所有待合併 MP4 的視訊／音訊參數相容性，決定無損串流拷貝或混合音訊補靜音策略"""
  info = {
      "video_copy_ok": False,
      "any_audio": False,
      "all_audio_copy_ok": False,
      "target_sr": 48000,
      "target_layout": "stereo",
  }
  if len(mp4_paths) < 2:
    return info

  ref_vsig = None
  video_ok = True
  ref_asig = None
  audio_copy_ok = audio_mode == "copy"
  has_audio_flags: list[bool] = []
  first_sr: int | None = None
  any_stereo = False

  for p in mp4_paths:
    try:
      with av.open(str(p), mode="r") as container:
        if not container.streams.video:
          return info
        vs = container.streams.video[0]
        vcc = vs.codec_context
        v_extra = bytes(vcc.extradata) if getattr(vcc, "extradata", None) else b""
        vsig = (
            getattr(vcc, "name", None),
            getattr(vcc, "width", None),
            getattr(vcc, "height", None),
            getattr(vcc, "pix_fmt", None),
            v_extra,
        )
        if not vsig[1] or not vsig[2]:
          return info
        if ref_vsig is None:
          ref_vsig = vsig
        elif vsig != ref_vsig:
          video_ok = False

        if audio_mode != "mute" and container.streams.audio:
          has_audio_flags.append(True)
          as_s = container.streams.audio[0]
          acc = as_s.codec_context
          a_name = str(getattr(acc, "name", "") or "").lower()
          a_sr = int(getattr(acc, "sample_rate", 48000) or 48000)
          a_ch = int(getattr(acc, "channels", 2) or 2)
          a_extra = bytes(acc.extradata) if getattr(acc, "extradata", None) else b""
          if first_sr is None:
            first_sr = a_sr
          if a_ch >= 2:
            any_stereo = True
          asig = (a_name, a_sr, a_ch, a_extra)
          if a_name not in MP4_COPY_AUDIO_CODECS:
            audio_copy_ok = False
          elif ref_asig is None:
            ref_asig = asig
          elif asig != ref_asig:
            audio_copy_ok = False
        else:
          has_audio_flags.append(False)
          audio_copy_ok = False
    except Exception:
      return info

  any_audio = any(has_audio_flags) and (audio_mode != "mute")
  info["video_copy_ok"] = video_ok and (ref_vsig is not None)
  info["any_audio"] = any_audio
  info["all_audio_copy_ok"] = any_audio and all(has_audio_flags) and audio_copy_ok
  info["target_sr"] = first_sr or 48000
  info["target_layout"] = "stereo" if any_stereo else "mono"
  return info


def _can_stream_copy_merge(mp4_paths: list[Path]) -> bool:
  """相容舊介面：檢查所有待合併 MP4 視訊是否可無損高速串流拷貝"""
  return bool(_analyze_merge_inputs(mp4_paths)["video_copy_ok"])


def _emit_clip_aac_audio_aligned(
    in_container,
    out_container,
    out_astream,
    target_sr: int,
    target_layout: str,
    clip_dur_sec: float,
    last_a_mux_dts: int | None,
    stop_event,
) -> tuple[int | None, float]:
  """將單支片段音訊統一重採樣為 AAC，無聲片段或尾端不足時自動補齊精確長度靜音"""
  emitted_samples = 0

  def _encode_audio_frame(afrm) -> int | None:
    nonlocal last_a_mux_dts
    afrm.pts = None
    for apkt in out_astream.encode(afrm):
      if apkt.dts is not None:
        if last_a_mux_dts is not None and apkt.dts <= last_a_mux_dts:
          apkt.dts = last_a_mux_dts + 1
          if apkt.pts is not None and apkt.pts < apkt.dts:
            apkt.pts = apkt.dts
        last_a_mux_dts = apkt.dts
      out_container.mux(apkt)
    return last_a_mux_dts

  if in_container.streams.audio:
    in_as = in_container.streams.audio[0]
    resampler = av.AudioResampler(
        format="fltp", layout=target_layout, rate=target_sr
    )
    for afrm in _iter_decoded_frames_safe(in_container, in_as, stop_event=stop_event):
      if stop_event.is_set():
        return last_a_mux_dts, emitted_samples / float(target_sr)
      for rfrm in _normalize_resampled_frames(resampler.resample(afrm)):
        emitted_samples += int(getattr(rfrm, "samples", 0) or 0)
        _encode_audio_frame(rfrm)
    for rfrm in _normalize_resampled_frames(resampler.resample(None)):
      emitted_samples += int(getattr(rfrm, "samples", 0) or 0)
      _encode_audio_frame(rfrm)

  target_samples = max(0, int(round(max(0.0, clip_dur_sec) * target_sr)))
  deficit = target_samples - emitted_samples
  # 無聲片段（WebP/GIF/APNG）全段補靜音；有聲片段短於畫面逾 20ms 時補齊尾端靜音維持下段同步
  if deficit > (0 if not in_container.streams.audio else int(target_sr * 0.02)):
    rem = deficit
    while rem > 0 and not stop_event.is_set():
      chunk = min(1024, rem)
      sfrm = _create_silent_audio_frame(chunk, target_sr, target_layout)
      _encode_audio_frame(sfrm)
      emitted_samples += chunk
      rem -= chunk

  return last_a_mux_dts, emitted_samples / float(target_sr)


def _merge_mp4_stream_copy(
    mp4_paths: list[Path],
    temp_mp4: Path,
    stop_event,
    copy_audio: bool = False,
    aac_audio_merge: bool = False,
    audio_bitrate_kbps: int = DEFAULT_AUDIO_BITRATE_KBPS,
    target_sr: int = 48000,
    target_layout: str = "stereo",
    omit_aspect_ratio: bool = False,
    worker_count: int = 1,
) -> bool:
  """無損高速串流拷貝合併多支相容 MP4（支援純視訊、同規格音訊無損拷貝，或混搭 WebP+MP4 時無損視訊＋補靜音 AAC 合併）"""
  a_common_tb = Fraction(1, 90000)
  next_clip_start_dts = 0
  last_mux_dts: int | None = None
  last_a_mux_dts: int | None = None
  total_merge_bytes = sum((_safe_file_size(p) or 0) for p in mp4_paths)

  with av.open(str(mp4_paths[0]), mode="r") as first_in:
    if not first_in.streams.video:
      raise RuntimeError("No video stream in first clip")
    first_vs = first_in.streams.video[0]
    first_as = (
        first_in.streams.audio[0]
        if (copy_audio and first_in.streams.audio)
        else None
    )
    first_vtb_raw = getattr(first_vs, "time_base", None)
    first_vtb = Fraction(first_vtb_raw) if first_vtb_raw is not None else None
    first_vrate = _extract_video_stream_rate(first_vs, container=first_in)
    common_tb = _select_exact_video_timebase(first_vtb, first_vrate)
    with _open_av_output_buffered(
        temp_mp4,
        format="mp4",
        ref_source_bytes=total_merge_bytes,
        worker_count=worker_count,
    ) as out_container:
      out_stream = _add_remux_stream(out_container, first_vs)
      if omit_aspect_ratio:
        _clear_aspect_ratio(out_stream)
        _clear_aspect_ratio(getattr(out_stream, "codec_context", None))
      try:
        out_stream.time_base = common_tb
      except Exception:
        pass
      out_astream = None
      eff_sr = target_sr
      eff_lay = target_layout
      if copy_audio and first_as is not None:
        out_astream = _add_remux_stream(out_container, first_as)
      elif aac_audio_merge:
        out_astream, eff_sr, eff_lay = _create_aac_output_stream(
            out_container, target_sr, target_layout, audio_bitrate_kbps
        )

      for clip_idx, clip_path in enumerate(mp4_paths):
        if stop_event.is_set():
          return False

        clip_size = _safe_file_size(clip_path)
        with _open_av_input_buffered(
            clip_path, file_size=clip_size, worker_count=worker_count
        ) as in_container:
          if not in_container.streams.video:
            continue
          in_vs = in_container.streams.video[0]
          stream_tb = in_vs.time_base or Fraction(1, 1000)
          avg_rate = getattr(in_vs, "average_rate", None) or Fraction(30, 1)
          default_dur_ticks = max(
              1, int(round(Fraction(1, 1) / avg_rate / common_tb))
          )

          # 先收集該支影片視訊封包以準確計算最小 DTS 與 B-frame 重排偏移
          raw_packets: list[tuple[object, int, int, int]] = []
          for pkt in in_container.demux(in_vs):
            if stop_event.is_set():
              return False
            if pkt.dts is None and pkt.pts is None:
              continue
            pkt_tb = pkt.time_base or stream_tb
            raw_dts = pkt.dts if pkt.dts is not None else pkt.pts
            raw_pts = pkt.pts if pkt.pts is not None else raw_dts
            dts_90k = int(round(raw_dts * pkt_tb / common_tb))
            pts_90k = int(round(raw_pts * pkt_tb / common_tb))
            if pkt.duration is not None and pkt.duration > 0:
              dur_90k = max(1, int(round(pkt.duration * pkt_tb / common_tb)))
            else:
              dur_90k = 0
            raw_packets.append((pkt, dts_90k, pts_90k, dur_90k))

          if not raw_packets:
            continue

          inferred_step = default_dur_ticks
          for k in range(len(raw_packets) - 1):
            diff = raw_packets[k + 1][1] - raw_packets[k][1]
            if diff > 0:
              inferred_step = diff
              break

          clip_min_dts = min(item[1] for item in raw_packets)
          clip_offset = next_clip_start_dts - clip_min_dts
          if last_mux_dts is not None and (clip_min_dts + clip_offset) <= last_mux_dts:
            clip_offset = (last_mux_dts + 1) - clip_min_dts

          clip_end_ts = next_clip_start_dts
          for pkt, dts_90k, pts_90k, dur_90k in raw_packets:
            if stop_event.is_set():
              return False
            new_dts = dts_90k + clip_offset
            new_pts = pts_90k + clip_offset
            eff_dur = dur_90k if dur_90k > 0 else inferred_step
            if last_mux_dts is not None and new_dts <= last_mux_dts:
              bump = (last_mux_dts + 1) - new_dts
              new_dts += bump
              new_pts += bump
            if new_pts < new_dts:
              new_pts = new_dts

            pkt.stream = out_stream
            pkt.time_base = common_tb
            pkt.dts = new_dts
            pkt.pts = new_pts
            pkt.duration = eff_dur
            out_container.mux(pkt)

            last_mux_dts = new_dts
            clip_end_ts = max(clip_end_ts, new_pts + eff_dur, new_dts + eff_dur)

          if getattr(in_vs, "duration", None) and in_vs.duration > 0:
            stream_dur_90k = int(round(in_vs.duration * stream_tb / common_tb))
            clip_end_ts = max(clip_end_ts, next_clip_start_dts + stream_dur_90k)

        # 另開讀取處理該支片段音訊（確保從時間點 0 完整讀取音訊軌）
        clip_dur_sec = max(0.0, float((clip_end_ts - next_clip_start_dts) * common_tb))
        if copy_audio and out_astream is not None:
          with _open_av_input_buffered(
              clip_path,
              file_size=clip_size,
              worker_count=worker_count,
              max_bytes=LARGE_IO_AUDIO_READ_MAX_BYTES,
          ) as a_in:
            if a_in.streams.audio:
              in_as = a_in.streams.audio[0]
              a_stream_tb = in_as.time_base or Fraction(1, 48000)
              a_raw: list[tuple[object, int, int, int]] = []
              for apkt in a_in.demux(in_as):
                if stop_event.is_set():
                  return False
                if apkt.dts is None and apkt.pts is None:
                  continue
                ptb = apkt.time_base or a_stream_tb
                rdts = apkt.dts if apkt.dts is not None else apkt.pts
                rpts = apkt.pts if apkt.pts is not None else rdts
                dts_90k = int(round(rdts * ptb / a_common_tb))
                pts_90k = int(round(rpts * ptb / a_common_tb))
                dur_90k = (
                    max(1, int(round(apkt.duration * ptb / a_common_tb)))
                    if (apkt.duration is not None and apkt.duration > 0)
                    else 0
                )
                a_raw.append((apkt, dts_90k, pts_90k, dur_90k))
              if a_raw:
                a_min_dts = min(x[1] for x in a_raw)
                a_clip_start = int(round(next_clip_start_dts * common_tb / a_common_tb))
                a_offset = a_clip_start - a_min_dts
                if last_a_mux_dts is not None and (a_min_dts + a_offset) <= last_a_mux_dts:
                  a_offset = (last_a_mux_dts + 1) - a_min_dts
                a_end_90k = a_clip_start
                for apkt, dts_90k, pts_90k, dur_90k in a_raw:
                  if stop_event.is_set():
                    return False
                  ndts = dts_90k + a_offset
                  npts = pts_90k + a_offset
                  if last_a_mux_dts is not None and ndts <= last_a_mux_dts:
                    bump = (last_a_mux_dts + 1) - ndts
                    ndts += bump
                    npts += bump
                  if npts < ndts:
                    npts = ndts
                  apkt.stream = out_astream
                  apkt.time_base = a_common_tb
                  apkt.dts = ndts
                  apkt.pts = npts
                  if dur_90k > 0:
                    apkt.duration = dur_90k
                  out_container.mux(apkt)
                  last_a_mux_dts = ndts
                  a_end_90k = max(a_end_90k, npts + dur_90k, ndts + dur_90k)
                clip_end_ts = max(
                    clip_end_ts,
                    int(round(a_end_90k * a_common_tb / common_tb)),
                )
        elif aac_audio_merge and out_astream is not None:
          with _open_av_input_buffered(
              clip_path,
              file_size=clip_size,
              worker_count=worker_count,
              max_bytes=LARGE_IO_AUDIO_READ_MAX_BYTES,
          ) as a_in:
            last_a_mux_dts, a_dur_sec = _emit_clip_aac_audio_aligned(
                a_in,
                out_container,
                out_astream,
                eff_sr,
                eff_lay,
                clip_dur_sec,
                last_a_mux_dts,
                stop_event,
            )
            clip_end_ts = max(
                clip_end_ts,
                next_clip_start_dts + int(round(a_dur_sec / float(common_tb))),
            )

        next_clip_start_dts = max(
            clip_end_ts, (last_mux_dts + 1) if last_mux_dts is not None else 0
        )

      if aac_audio_merge and out_astream is not None and not stop_event.is_set():
        for apkt in out_astream.encode():
          if apkt.dts is not None:
            if last_a_mux_dts is not None and apkt.dts <= last_a_mux_dts:
              apkt.dts = last_a_mux_dts + 1
              if apkt.pts is not None and apkt.pts < apkt.dts:
                apkt.pts = apkt.dts
            last_a_mux_dts = apkt.dts
          out_container.mux(apkt)

  return not stop_event.is_set()


def _merge_mp4_reencode(
    mp4_paths: list[Path],
    temp_mp4: Path,
    fallback_fps: int,
    preset_key: str,
    avg_bitrate_kbps: int | None,
    worker_count: int,
    encoder_key: str,
    hw_caps: dict[str, dict[str, object]] | None,
    stop_event,
    include_audio: bool = False,
    audio_bitrate_kbps: int = DEFAULT_AUDIO_BITRATE_KBPS,
    target_sr: int = 48000,
    target_layout: str = "stereo",
    custom_ffmpeg_args: str = "",
    omit_aspect_ratio: bool = False,
) -> bool:
  """解碼後重新編碼合併多支 MP4（當各片段編碼器參數或像素格式不同時的萬用備援，含音訊同步與無聲補靜音）"""
  with av.open(str(mp4_paths[0]), mode="r") as first_in:
    if not first_in.streams.video:
      raise RuntimeError("No video stream in first clip")
    vs0 = first_in.streams.video[0]
    width = max(2, (int(vs0.width) // 2) * 2)
    height = max(2, (int(vs0.height) // 2) * 2)

  codec_name, target_pix_fmt, bitrate_bps, stream_opts = build_encoder_config(
      encoder_key,
      preset_key,
      avg_bitrate_kbps,
      worker_count=worker_count,
      hw_caps=hw_caps,
      custom_ffmpeg_args=custom_ffmpeg_args,
  )
  container_opts = extract_custom_container_options(custom_ffmpeg_args)
  ms_tb = Fraction(1, 1000)
  nominal_rate = fps_to_rate(fallback_fps)
  pts_ms = 0
  pts_to_duration: dict[int, int] = {}
  last_mux_dts: int | None = None
  last_a_mux_dts: int | None = None

  total_merge_bytes = sum((_safe_file_size(p) or 0) for p in mp4_paths)
  with _open_av_output_buffered(
      temp_mp4,
      format="mp4",
      options=container_opts,
      ref_source_bytes=total_merge_bytes,
      worker_count=worker_count,
  ) as out_container:
    stream = _add_configured_video_stream(
        out_container,
        codec_name,
        rate=nominal_rate,
        width=width,
        height=height,
        pix_fmt=target_pix_fmt,
        bitrate_bps=bitrate_bps,
        stream_opts=stream_opts,
        omit_aspect_ratio=omit_aspect_ratio,
    )
    merge_sar_cleared = False
    stream.time_base = ms_tb
    stream.codec_context.time_base = ms_tb

    out_astream = None
    eff_sr = target_sr
    eff_lay = target_layout
    if include_audio:
      out_astream, eff_sr, eff_lay = _create_aac_output_stream(
          out_container, target_sr, target_layout, audio_bitrate_kbps
      )

    for clip_path in mp4_paths:
      if stop_event.is_set():
        return False
      clip_start_ms = pts_ms
      clip_size = _safe_file_size(clip_path)
      with _open_av_input_buffered(
          clip_path, file_size=clip_size, worker_count=worker_count
      ) as in_container:
        if not in_container.streams.video:
          continue
        in_vs = in_container.streams.video[0]
        in_tb = in_vs.time_base or ms_tb
        avg_rate = getattr(in_vs, "average_rate", None)
        default_ms = (
            max(1, int(round(1000.0 / float(avg_rate))))
            if (avg_rate and float(avg_rate) > 0)
            else max(1, int(round(1000.0 / max(1, fallback_fps))))
        )

        prev_frame = None
        prev_pts_ms: int | None = None

        def _emit_frame(frm, dur_ms_val: int):
          nonlocal pts_ms, last_mux_dts, merge_sar_cleared
          dur_ms_val = max(1, int(dur_ms_val))
          reformatted = frm.reformat(
              width=width,
              height=height,
              format=target_pix_fmt,
              interpolation=SCALE_INTERPOLATION,
          )
          _reset_frame_pict_type(reformatted)
          if omit_aspect_ratio:
            _clear_aspect_ratio(reformatted)
          reformatted.pts = pts_ms
          reformatted.time_base = ms_tb
          pts_to_duration[pts_ms] = dur_ms_val
          pts_ms += dur_ms_val
          enc_pkts = stream.encode(reformatted)
          if omit_aspect_ratio and not merge_sar_cleared and enc_pkts:
            _clear_aspect_ratio(stream)
            _clear_aspect_ratio(getattr(stream, "codec_context", None))
            merge_sar_cleared = True
          for pkt in enc_pkts:
            last_mux_dts = _mux_vfr_packet_core(
                out_container, pkt, ms_tb, pts_to_duration, last_mux_dts
            )

        for frame in _iter_decoded_frames_safe(in_container, in_vs, stop_event=stop_event):
          if stop_event.is_set():
            return False
          cur_pts_ms = (
              int(round(frame.pts * (frame.time_base or in_tb) * 1000))
              if frame.pts is not None
              else None
          )
          if prev_frame is not None:
            if (
                prev_pts_ms is not None
                and cur_pts_ms is not None
                and cur_pts_ms > prev_pts_ms
            ):
              dur_ms_val = cur_pts_ms - prev_pts_ms
            else:
              dur_ms_val = default_ms
            _emit_frame(prev_frame, dur_ms_val)
          prev_frame = frame
          prev_pts_ms = cur_pts_ms

        if prev_frame is not None:
          _emit_frame(prev_frame, default_ms)

      if include_audio and out_astream is not None and not stop_event.is_set():
        clip_dur_sec = max(0.0, (pts_ms - clip_start_ms) / 1000.0)
        with _open_av_input_buffered(
            clip_path,
            file_size=clip_size,
            worker_count=worker_count,
            max_bytes=LARGE_IO_AUDIO_READ_MAX_BYTES,
        ) as a_in:
          last_a_mux_dts, a_dur_sec = _emit_clip_aac_audio_aligned(
              a_in,
              out_container,
              out_astream,
              eff_sr,
              eff_lay,
              clip_dur_sec,
              last_a_mux_dts,
              stop_event,
          )
          pts_ms = max(pts_ms, clip_start_ms + int(round(a_dur_sec * 1000.0)))

    if not stop_event.is_set():
      for pkt in stream.encode():
        last_mux_dts = _mux_vfr_packet_core(
            out_container, pkt, ms_tb, pts_to_duration, last_mux_dts
        )
      if include_audio and out_astream is not None:
        for apkt in out_astream.encode():
          if apkt.dts is not None:
            if last_a_mux_dts is not None and apkt.dts <= last_a_mux_dts:
              apkt.dts = last_a_mux_dts + 1
              if apkt.pts is not None and apkt.pts < apkt.dts:
                apkt.pts = apkt.dts
            last_a_mux_dts = apkt.dts
          out_container.mux(apkt)

  return not stop_event.is_set()


def merge_mp4_files_core(
    mp4_paths: list[Path],
    output_mp4: Path,
    fallback_fps: int,
    preset_key: str,
    avg_bitrate_kbps: int | None,
    worker_count: int,
    encoder_key: str,
    hw_caps: dict[str, dict[str, object]] | None,
    lang: str,
    stop_event,
    on_log,
    audio_mode: str = DEFAULT_AUDIO_MODE,
    audio_bitrate_kbps: int = DEFAULT_AUDIO_BITRATE_KBPS,
    custom_ffmpeg_args: str = "",
    omit_aspect_ratio: bool = False,
) -> bool:
  """將多支已轉檔 MP4 依序合併為單一 MP4（優先無損高速串流拷貝；混搭有聲/無聲片段時保留無損視訊並自動補齊靜音 AAC）"""
  if len(mp4_paths) < 2:
    raise ValueError("Need at least 2 MP4 files to merge")

  output_mp4.parent.mkdir(parents=True, exist_ok=True)
  temp_mp4 = output_mp4.with_name(
      f".{output_mp4.stem}.merge_{os.getpid()}_{threading.get_ident()}.tmp"
  )
  completed = False
  try:
    merge_plan = _analyze_merge_inputs(mp4_paths, audio_mode=audio_mode)
    used_stream_copy = False
    if merge_plan["video_copy_ok"]:
      try:
        completed = _merge_mp4_stream_copy(
            mp4_paths,
            temp_mp4,
            stop_event,
            copy_audio=merge_plan["all_audio_copy_ok"],
            aac_audio_merge=(
                merge_plan["any_audio"] and not merge_plan["all_audio_copy_ok"]
            ),
            audio_bitrate_kbps=audio_bitrate_kbps,
            target_sr=merge_plan["target_sr"],
            target_layout=merge_plan["target_layout"],
            omit_aspect_ratio=omit_aspect_ratio,
            worker_count=worker_count,
        )
        used_stream_copy = True
      except Exception:
        temp_mp4.unlink(missing_ok=True)
        used_stream_copy = False

    if not used_stream_copy and not stop_event.is_set():
      on_log(tr(lang, "log_merge_reencode", name=output_mp4.name))
      try:
        completed = _merge_mp4_reencode(
            mp4_paths,
            temp_mp4,
            fallback_fps,
            preset_key,
            avg_bitrate_kbps,
            worker_count,
            encoder_key,
            hw_caps,
            stop_event,
            include_audio=merge_plan["any_audio"],
            audio_bitrate_kbps=audio_bitrate_kbps,
            target_sr=merge_plan["target_sr"],
            target_layout=merge_plan["target_layout"],
            custom_ffmpeg_args=custom_ffmpeg_args,
            omit_aspect_ratio=omit_aspect_ratio,
        )
      except Exception:
        if encoder_key != "cpu" and not stop_event.is_set():
          temp_mp4.unlink(missing_ok=True)
          completed = _merge_mp4_reencode(
              mp4_paths,
              temp_mp4,
              fallback_fps,
              preset_key,
              avg_bitrate_kbps,
              worker_count,
              "cpu",
              None,
              stop_event,
              include_audio=merge_plan["any_audio"],
              audio_bitrate_kbps=audio_bitrate_kbps,
              target_sr=merge_plan["target_sr"],
              target_layout=merge_plan["target_layout"],
              custom_ffmpeg_args=custom_ffmpeg_args,
              omit_aspect_ratio=omit_aspect_ratio,
          )
        else:
          raise

    if not completed or stop_event.is_set():
      temp_mp4.unlink(missing_ok=True)
      return False

    os.replace(temp_mp4, output_mp4)
    return True
  except Exception:
    temp_mp4.unlink(missing_ok=True)
    raise


def parse_webp_riff_info(
    webp_path: Path,
    file_size: int | None = None,
) -> tuple[int | None, int | None, list[int], bool]:
  """免解碼像素直接解析 WebP RIFF 標頭，取得 (width, height, 各幀毫秒延遲清單, 是否成功解析)"""
  width = None
  height = None
  frame_durations: list[int] = []
  parsed_riff = False

  try:
    if file_size is None:
      file_size = webp_path.stat().st_size
    with open(webp_path, "rb") as f:
      header = f.read(12)
      if (
          len(header) == 12
          and header[:4] == b"RIFF"
          and header[8:12] == b"WEBP"
      ):
        parsed_riff = True
        while f.tell() + 8 <= file_size:
          chunk_hdr = f.read(8)
          if len(chunk_hdr) < 8:
            break
          fourcc = chunk_hdr[:4]
          chunk_size = struct.unpack("<I", chunk_hdr[4:8])[0]
          data_start = f.tell()
          next_pos = data_start + chunk_size + (chunk_size & 1)

          if fourcc == b"VP8X" and chunk_size >= 10:
            payload = f.read(10)
            if len(payload) == 10:
              width = int.from_bytes(payload[4:7], "little") + 1
              height = int.from_bytes(payload[7:10], "little") + 1
          elif fourcc == b"VP8 " and chunk_size >= 10 and width is None:
            payload = f.read(10)
            if len(payload) == 10 and payload[3:6] == b"\x9d\x01\x2a":
              width = struct.unpack_from("<H", payload, 6)[0] & 0x3FFF
              height = struct.unpack_from("<H", payload, 8)[0] & 0x3FFF
          elif fourcc == b"VP8L" and chunk_size >= 5 and width is None:
            payload = f.read(5)
            if len(payload) == 5 and payload[0] == 0x2F:
              bits = struct.unpack_from("<I", payload, 1)[0]
              width = (bits & 0x3FFF) + 1
              height = ((bits >> 14) & 0x3FFF) + 1
          elif fourcc == b"ANMF" and chunk_size >= 16:
            anmf_hdr = f.read(16)
            if len(anmf_hdr) == 16:
              dur = int.from_bytes(anmf_hdr[12:15], "little")
              frame_durations.append(dur)
              if width is None:
                width = int.from_bytes(anmf_hdr[6:9], "little") + 1
                height = int.from_bytes(anmf_hdr[9:12], "little") + 1

          if next_pos < data_start or next_pos > file_size:
            break
          f.seek(next_pos)
  except Exception:
    parsed_riff = False

  return width, height, frame_durations, parsed_riff


def parse_gif_info(
    gif_path: Path,
    file_size: int | None = None,
) -> tuple[int | None, int | None, list[int], bool]:
  """免解碼 LZW 像素直接解析 GIF 標頭與每幀延遲 (ms)"""
  width = None
  height = None
  frame_durations: list[int] = []
  parsed_ok = False
  try:
    if file_size is None:
      file_size = gif_path.stat().st_size
    with open(gif_path, "rb") as f:
      hdr = f.read(13)
      if len(hdr) < 13 or hdr[:6] not in (b"GIF87a", b"GIF89a"):
        return None, None, [], False
      width, height, packed, _bg, _aspect = struct.unpack("<HHBBB", hdr[6:13])
      if packed & 0x80:
        gct_size = 3 * (1 << ((packed & 0x07) + 1))
        f.seek(gct_size, os.SEEK_CUR)
      pending_delay_ms = 0
      parsed_ok = True

      def _skip_sub_blocks():
        while True:
          b = f.read(1)
          if not b or b[0] == 0:
            break
          f.seek(b[0], os.SEEK_CUR)

      while f.tell() < file_size:
        intro = f.read(1)
        if not intro:
          break
        tag = intro[0]
        if tag == 0x3B:  # Trailer
          break
        if tag == 0x21:  # Extension
          label_b = f.read(1)
          if not label_b:
            break
          if label_b[0] == 0xF9:  # Graphic Control Extension
            blk_sz_b = f.read(1)
            if not blk_sz_b:
              break
            blk_sz = blk_sz_b[0]
            gce = f.read(blk_sz)
            if len(gce) >= 3:
              delay_cs = struct.unpack("<H", gce[1:3])[0]
              pending_delay_ms = int(delay_cs) * 10
            _skip_sub_blocks()
          else:
            _skip_sub_blocks()
        elif tag == 0x2C:  # Image Descriptor
          desc = f.read(9)
          if len(desc) < 9:
            break
          ipacked = desc[8]
          if ipacked & 0x80:
            lct_size = 3 * (1 << ((ipacked & 0x07) + 1))
            f.seek(lct_size, os.SEEK_CUR)
          if not f.read(1):  # LZW minimum code size
            break
          _skip_sub_blocks()
          frame_durations.append(pending_delay_ms)
          pending_delay_ms = 0
        else:
          parsed_ok = False
          break
  except Exception:
    parsed_ok = False
  return width, height, frame_durations, parsed_ok


def parse_apng_info(
    apng_path: Path,
    file_size: int | None = None,
) -> tuple[int | None, int | None, list[int], bool]:
  """免解碼像素直接解析 APNG (IHDR / acTL / fcTL) 標頭與每幀延遲 (ms)"""
  width = None
  height = None
  frame_durations: list[int] = []
  parsed_ok = False
  try:
    if file_size is None:
      file_size = apng_path.stat().st_size
    with open(apng_path, "rb") as f:
      if f.read(8) != b"\x89PNG\r\n\x1a\n":
        return None, None, [], False
      parsed_ok = True
      while f.tell() + 8 <= file_size:
        ch_hdr = f.read(8)
        if len(ch_hdr) < 8:
          break
        length, ctype = struct.unpack(">I4s", ch_hdr)
        data_start = f.tell()
        next_pos = data_start + length + 4
        if ctype == b"IHDR" and length >= 8:
          ihdr = f.read(8)
          if len(ihdr) == 8:
            width, height = struct.unpack(">II", ihdr)
        elif ctype == b"fcTL" and length >= 26:
          fctl = f.read(26)
          if len(fctl) == 26:
            delay_num, delay_den = struct.unpack(">HH", fctl[20:24])
            if delay_den == 0:
              delay_den = 100
            dur_ms = (
                int(round(delay_num * 1000.0 / delay_den))
                if delay_num > 0
                else 0
            )
            frame_durations.append(dur_ms)
        elif ctype == b"IEND":
          break
        if next_pos < data_start or next_pos > file_size:
          break
        f.seek(next_pos)
  except Exception:
    parsed_ok = False
  return width, height, frame_durations, parsed_ok


def extract_webp_frame_durations(webp_path: Path) -> list[int]:
  """取得動態圖 (WebP / GIF / APNG) 每一幀的原始延遲毫秒；優先免解碼讀標頭，異常時回退 PyAV"""
  ext = webp_path.suffix.lower()
  if ext == ".gif":
    _, _, frame_durations, parsed_hdr = parse_gif_info(webp_path)
  elif ext in (".apng", ".png"):
    _, _, frame_durations, parsed_hdr = parse_apng_info(webp_path)
  else:
    _, _, frame_durations, parsed_hdr = parse_webp_riff_info(webp_path)

  if parsed_hdr:
    return frame_durations

  _, _, av_durations = _probe_image_with_pyav(webp_path, need_durations=True)
  return av_durations if av_durations else frame_durations


def analyze_vfr_durations(
    raw_durations: list[int], total_frames: int | None = None
) -> dict:
  """分析各幀延遲並套用異常 0ms 保護：
  - 若為靜態圖，回退指定 FPS (CFR)
  - 若 <=0ms 影格超過總影格數一半，回退指定 FPS (CFR)
  - 其餘情況以有效影格(>0ms)平均延遲取代 0ms 影格並啟用 VFR
  """
  n = total_frames if total_frames is not None else len(raw_durations)
  if n <= 1 or len(raw_durations) <= 1:
    return {
        "use_vfr": False,
        "reason": "static",
        "durations": [],
        "zero_count": 0,
        "total_frames": max(1, n),
        "avg_ms": 0,
        "total_ms": 0,
        "duration_sec": None,
        "avg_fps": None,
        "is_variable": False,
    }

  # 若解析長度與實際總幀數略有落差，補齊 0ms 或裁切對齊
  aligned = list(raw_durations[:n])
  if len(aligned) < n:
    aligned.extend([0] * (n - len(aligned)))

  zero_count = sum(1 for d in aligned if d <= 0)
  if zero_count * 2 > n:
    return {
        "use_vfr": False,
        "reason": "too_many_zero",
        "durations": [],
        "zero_count": zero_count,
        "total_frames": n,
        "avg_ms": 0,
        "total_ms": 0,
        "duration_sec": None,
        "avg_fps": None,
        "is_variable": False,
    }

  valid_durs = [d for d in aligned if d > 0]
  avg_ms = max(1, int(round(sum(valid_durs) / len(valid_durs))))
  fixed_durations = [int(d) if d > 0 else avg_ms for d in aligned]
  total_ms = sum(fixed_durations)
  mean_ms = total_ms / len(fixed_durations)
  avg_fps = max(0.1, min(240.0, 1000.0 / mean_ms))

  return {
      "use_vfr": True,
      "reason": "vfr",
      "durations": fixed_durations,
      "zero_count": zero_count,
      "total_frames": n,
      "avg_ms": avg_ms,
      "total_ms": total_ms,
      "duration_sec": total_ms / 1000.0,
      "avg_fps": avg_fps,
      "is_variable": len(set(fixed_durations)) > 1,
  }


def format_webp_info_line(
    width: int | None,
    height: int | None,
    file_size: int | None,
    frame_durations: list[int],
    lang: str = DEFAULT_LANGUAGE,
    media_extra: dict | None = None,
) -> tuple[str, float | None]:
  """依原始預讀數值與目前語系動態格式化清單第二列檔案資訊（支援動圖與 MP4/WebM 影片）"""
  if file_size is None:
    return tr(lang, "meta_read_error"), None

  size_mb = file_size / (1024 * 1024)
  if 0 < size_mb < 0.01:
    size_str = f"{size_mb:.3f} MB"
  else:
    size_str = f"{size_mb:.2f} MB"

  res_str = (
      f"{width}x{height}"
      if (width and height)
      else tr(lang, "meta_unknown_res")
  )

  if isinstance(media_extra, dict) and media_extra.get("kind") == "video":
    det_fps = media_extra.get("detected_fps")
    det_fps_f = (
        float(det_fps)
        if isinstance(det_fps, (int, float)) and det_fps > 0
        else None
    )
    dur_val = media_extra.get("duration_sec")
    dur_str = (
        f"{float(dur_val):.1f}s"
        if isinstance(dur_val, (int, float)) and dur_val > 0
        else None
    )
    parts = [res_str, size_str]
    if dur_str is not None:
      parts.append(dur_str)
    if det_fps_f is not None:
      parts.append(f"{format_fps(det_fps_f)} FPS")
    if media_extra.get("has_audio"):
      parts.append("🔊")
    return " | ".join(parts), det_fps_f

  analysis = analyze_vfr_durations(frame_durations)
  detected_fps: float | None = None

  dur_str: str | None = None
  if analysis["reason"] == "static":
    fps_str = tr(lang, "meta_static")
  elif analysis["reason"] == "too_many_zero":
    fps_str = tr(
        lang,
        "meta_zero_over_half",
        zero=analysis["zero_count"],
        total=analysis["total_frames"],
    )
  else:
    detected_fps = float(fps_to_rate(analysis["avg_fps"]))
    dur_str = f"{analysis['duration_sec']:.1f}s"
    prefix = "VFR " if analysis["is_variable"] else ""
    fix_note = (
        tr(lang, "meta_fixed_frames", count=analysis["zero_count"])
        if analysis["zero_count"] > 0
        else ""
    )
    fps_str = f"{prefix}~{format_fps(detected_fps)} FPS{fix_note}"

  if dur_str is not None:
    info_line = f"{res_str} | {size_str} | {dur_str} | {fps_str}"
  else:
    info_line = f"{res_str} | {size_str} | {fps_str}"
  return info_line, detected_fps


def resolve_standby_preview_timing(
    n_frames: int,
    auto_source_fps: bool,
    output_fps: int,
    pre_durs: list[int] | None,
    pre_fps: float | None,
    max_fps: int = PREVIEW_MAX_FPS,
    lang: str = DEFAULT_LANGUAGE,
) -> dict:
  """依「輸出 FPS / 和來源一樣」設定與預覽 FPS 上限，計算待機預覽每幀停留秒數與資訊列標籤"""
  cap_fps = max(1, int(max_fps))
  min_delay_sec = 1.0 / cap_fps
  safe_output_fps = max(1, int(output_fps))

  if n_frames <= 1:
    return {
        "is_static": True,
        "frame_delays_sec": [],
        "default_delay_sec": max(min_delay_sec, 1.0 / safe_output_fps),
        "effective_fps": 0.0,
        "is_capped": False,
        "cap_fps": cap_fps,
        "base_fps_label": "",
        "fps_label": tr(lang, "meta_static"),
    }

  def _cfr_output_result() -> dict:
    is_capped = safe_output_fps > cap_fps
    eff_fps = float(min(safe_output_fps, cap_fps))
    base_lbl = f"{format_fps(safe_output_fps)} FPS"
    lbl = (
        tr(lang, "preview_fps_capped", fps=base_lbl, cap=cap_fps)
        if is_capped
        else base_lbl
    )
    return {
        "is_static": False,
        "frame_delays_sec": [],
        "default_delay_sec": 1.0 / eff_fps,
        "effective_fps": eff_fps,
        "is_capped": is_capped,
        "cap_fps": cap_fps,
        "base_fps_label": base_lbl,
        "fps_label": lbl,
    }

  if not auto_source_fps:
    return _cfr_output_result()

  if pre_durs:
    analysis = analyze_vfr_durations(pre_durs, total_frames=n_frames)
    if analysis["use_vfr"]:
      avg_fps = float(analysis["avg_fps"])
      # 容許 60 FPS WebP 以整數 16ms (=62.5 FPS) 儲存時不誤觸「上限」提示；超過 5% 才標示上限
      is_capped = avg_fps > (cap_fps * 1.05)
      eff_fps = min(avg_fps, float(cap_fps))
      delays_sec = [
          max(min_delay_sec, d / 1000.0) for d in analysis["durations"]
      ]
      default_sec = max(min_delay_sec, analysis["avg_ms"] / 1000.0)
      avg_str = format_fps(avg_fps)
      base_lbl = (
          f"VFR ~{avg_str} FPS"
          if analysis["is_variable"]
          else f"~{avg_str} FPS"
      )
      lbl = (
          tr(lang, "preview_fps_capped", fps=base_lbl, cap=cap_fps)
          if is_capped
          else base_lbl
      )
      return {
          "is_static": False,
          "frame_delays_sec": delays_sec,
          "default_delay_sec": default_sec,
          "effective_fps": eff_fps,
          "is_capped": is_capped,
          "cap_fps": cap_fps,
          "base_fps_label": base_lbl,
          "fps_label": lbl,
      }
    # 0ms 影格過半等異常情況與實際轉檔一致，回退使用指定輸出 FPS
    return _cfr_output_result()

  if pre_fps is not None and pre_fps > 0:
    src_fps = float(pre_fps)
    is_capped = src_fps > (cap_fps * 1.05)
    eff_fps = min(src_fps, float(cap_fps))
    base_lbl = f"~{format_fps(src_fps)} FPS"
    lbl = (
        tr(lang, "preview_fps_capped", fps=base_lbl, cap=cap_fps)
        if is_capped
        else base_lbl
    )
    return {
        "is_static": False,
        "frame_delays_sec": [],
        "default_delay_sec": 1.0 / eff_fps,
        "effective_fps": eff_fps,
        "is_capped": is_capped,
        "cap_fps": cap_fps,
        "base_fps_label": base_lbl,
        "fps_label": lbl,
    }

  return _cfr_output_result()


def read_media_metadata(
    media_path: Path, lang: str = DEFAULT_LANGUAGE
) -> tuple[
    str,
    float | None,
    list[int],
    tuple[int | None, int | None, int] | None,
    dict | None,
]:
  """快速讀取媒體標頭資訊（WebP/GIF/APNG 讀標頭延遲；MP4/WebM 僅讀容器標頭 FPS 與音訊有無，不重掃影格）"""
  try:
    file_size = media_path.stat().st_size
  except OSError:
    return tr(lang, "meta_read_error"), None, [], None, None

  ext = media_path.suffix.lower()
  if ext in VIDEO_EXTENSIONS:
    width = None
    height = None
    det_fps: float | None = None
    dur_sec: float | None = None
    est_frames = 1
    has_audio = False
    audio_codec = ""
    try:
      with av.open(str(media_path), mode="r") as container:
        if container.streams.video:
          vs = container.streams.video[0]
          vcc = getattr(vs, "codec_context", None)
          w_val = getattr(vs, "width", None) or (
              getattr(vcc, "width", None) if vcc is not None else None
          )
          h_val = getattr(vs, "height", None) or (
              getattr(vcc, "height", None) if vcc is not None else None
          )
          width = int(w_val) if w_val else None
          height = int(h_val) if h_val else None
          rate = _extract_video_stream_rate(vs, container=container)
          if rate is not None:
            det_fps = float(rate)
          if getattr(vs, "duration", None) and getattr(vs, "time_base", None):
            try:
              dv = float(vs.duration * vs.time_base)
              if dv > 0:
                dur_sec = dv
            except Exception:
              pass
          if dur_sec is None and getattr(container, "duration", None):
            try:
              dv = float(container.duration) / 1_000_000.0
              if dv > 0:
                dur_sec = dv
            except Exception:
              pass
          hdr_f = int(getattr(vs, "frames", 0) or 0)
          if hdr_f > 0:
            est_frames = hdr_f
          elif dur_sec is not None and det_fps is not None:
            est_frames = max(1, int(round(dur_sec * det_fps)))
          elif dur_sec is not None:
            est_frames = max(1, int(round(dur_sec * 30.0)))
        if container.streams.audio:
          has_audio = True
          acc = getattr(container.streams.audio[0], "codec_context", None)
          audio_codec = (
              str(getattr(acc, "name", "") or "").lower()
              if acc is not None
              else ""
          )
    except Exception:
      pass

    media_extra = {
        "kind": "video",
        "duration_sec": dur_sec,
        "est_frames": est_frames,
        "detected_fps": det_fps,
        "has_audio": has_audio,
        "audio_codec": audio_codec,
    }
    info_line, detected_fps = format_webp_info_line(
        width,
        height,
        file_size,
        [],
        lang=lang,
        media_extra=media_extra,
    )
    return info_line, detected_fps, [], (width, height, file_size), media_extra

  if ext == ".gif":
    width, height, frame_durations, parsed_hdr = parse_gif_info(
        media_path, file_size=file_size
    )
  elif ext in (".apng", ".png"):
    width, height, frame_durations, parsed_hdr = parse_apng_info(
        media_path, file_size=file_size
    )
  else:
    width, height, frame_durations, parsed_hdr = parse_webp_riff_info(
        media_path, file_size=file_size
    )

  # 靜態檔或非標準容器時，改由 PyAV 補讀首幀解析度與延遲
  if width is None or height is None or not parsed_hdr:
    pb_w, pb_h, pb_durs = _probe_image_with_pyav(
        media_path, need_durations=(not parsed_hdr)
    )
    if width is None or height is None:
      width, height = pb_w, pb_h
    if not parsed_hdr and pb_durs:
      frame_durations = pb_durs

  saved_durations = list(frame_durations) if len(frame_durations) > 1 else []
  media_extra = {"kind": "image", "has_audio": False}
  info_line, detected_fps = format_webp_info_line(
      width,
      height,
      file_size,
      saved_durations,
      lang=lang,
      media_extra=media_extra,
  )
  return (
      info_line,
      detected_fps,
      saved_durations,
      (width, height, file_size),
      media_extra,
  )


def read_webp_metadata(
    webp_path: Path, lang: str = DEFAULT_LANGUAGE
) -> tuple[str, float | None, list[int], tuple[int | None, int | None, int] | None]:
  """相容舊介面：快速讀取媒體資訊並回傳 4 元組"""
  info_line, detected_fps, saved_durations, meta_raw, _ = read_media_metadata(
      webp_path, lang=lang
  )
  return info_line, detected_fps, saved_durations, meta_raw

