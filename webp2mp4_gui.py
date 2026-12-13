from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
from fractions import Fraction
import io
import json
import locale
import math
import multiprocessing
import os
from pathlib import Path
import queue
import re
import struct
import subprocess
import sys
import threading
import time
import types
import av
from PIL import Image, ImageChops, ImageSequence

_IS_WORKER_PROCESS = multiprocessing.current_process().name != "MainProcess"
if not _IS_WORKER_PROCESS:
  import tkinter as tk
  from tkinter import filedialog, font as tkfont, messagebox, scrolledtext, ttk
  from PIL import ImageTk
  _TK_CANVAS_BASE = tk.Canvas
  _TK_FRAME_BASE = ttk.Frame
else:
  tk = None  # type: ignore[assignment]
  filedialog = None  # type: ignore[assignment]
  tkfont = None  # type: ignore[assignment]
  messagebox = None  # type: ignore[assignment]
  scrolledtext = None  # type: ignore[assignment]
  ttk = None  # type: ignore[assignment]
  ImageTk = None  # type: ignore[assignment]
  _TK_CANVAS_BASE = object
  _TK_FRAME_BASE = object

APP_VERSION = "v1.1.1"

PREVIEW_MAX_CACHE = (3840, 2160)
PREVIEW_MAX_FPS = 60  # 待機動畫預覽播放與畫面更新上限（60 FPS）
CONV_PREVIEW_MAX_FPS = 12  # 轉檔中預覽推送上限（12 Hz，降低對編碼效能的影響）
DECODE_QUEUE_MAXSIZE = 4  # 單檔解碼/編碼雙執行緒管線緩衝上限
SCALE_INTERPOLATION = "LANCZOS"  # 轉檔縮放與色度轉換插值演算法（Lanczos 保留邊緣銳利度）
AUTO_CROP_PIXEL_THRESHOLD = 18  # 自動裁剪：RGB 最大通道值超過此值視為有效畫面像素（抗壓縮雜訊）
AUTO_CROP_MEAN_THRESHOLD = 12  # 自動裁剪：單列／單行平均亮度低於此值且有效像素比例不足時判定為黑框
AUTO_CROP_ACTIVE_BYTE_TH = 3  # 自動裁剪：BOX 降採樣有效像素遮罩門檻（3/255 ≈ 1.2%）
AUTO_CROP_MIN_BAR_PX = 4  # 自動裁剪：單邊黑框小於此像素數時忽略，避免邊緣微幅誤裁
AUTO_CROP_SAMPLE_COUNT = 8  # 自動裁剪：多時間點抽樣影格數上限
_AUTO_CROP_MASK_LUT = [255 if i > AUTO_CROP_PIXEL_THRESHOLD else 0 for i in range(256)]
SCAN_MAX_WORKERS = min(8, max(2, os.cpu_count() or 4))
HW_INIT_STAGGER_SEC = 0.15  # 多檔硬體編碼初始化錯峰間隔（秒）
WORKER_SPAWN_STAGGER_SEC = 0.035  # 子行程並發啟動錯峰間隔（秒）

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

# Intel QSV (hevc_qsv) 內定高畫質編碼參數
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

PRESET_KEYS = ("ultrafast", "veryfast", "fast", "medium", "slow")
DEFAULT_PRESET = "fast"
CONCURRENCY_OPTIONS = ("1", "2", "3", "4")
DEFAULT_CONCURRENCY = 1
CONFLICT_KEYS = ("overwrite", "rename", "skip")
DEFAULT_CONFLICT_POLICY = "overwrite"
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
        "log_saved_queue": "  [儲存清單] 已儲存 {count} 個檔案與預讀資訊至: {path}",
        "log_miss_note_paren": " (略過 {count} 個不存在的檔案)",
        "log_loaded_queue": "  [讀取清單] 已載入 {count} 個檔案{miss_note}: {path}",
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
        "log_file_spec": "  -> 解析度: {src_w}x{src_h} -> {dst_w}x{dst_h} ({size_desc}) | 輸出模式: {mode}",
        "log_auto_crop_detected": "  -> 自動裁剪: {src_w}x{src_h} -> {crop_w}x{crop_h} (上:{top} 下:{bottom} 左:{left} 右:{right})",
        "log_auto_crop_none": "  -> 自動裁剪: 未偵測到黑框, 維持原畫面",
        "log_audio_transcode_compat": "  [提示] 來源音訊 ({codec}) 與 MP4 不相容, 自動轉碼為 AAC {kbps} kbps.",
        "log_skipped_corrupt_packets": "  [提示] 已略過來源損壞封包 ({detail}), 其餘內容正常完成轉檔.",
        "corrupt_pkt_video": "視訊 {count} 個",
        "corrupt_pkt_audio": "音訊 {count} 個",
        "log_delete_skip_same_file": "  -> 目標檔已覆蓋原檔, 略過刪除原檔: {name}",
        "log_renamed_back_source": "  -> 完成檔已更名為原檔名: {path}",
        "log_rename_back_warn": "  [警告] 無法將完成檔更名為原檔名 ({name}): {err}",
        "log_no_webp_batch": "找不到任何待轉檔的支援檔案.",
        "fps_desc_vfr": "自動沿用原檔延遲 VFR (備援 {fps} FPS)",
        "fps_desc_cfr": "{fps} FPS (CFR)",
        "log_hw_fallback": "  [提示] {encoder} 無法編碼此檔案 ({err}), 自動改用 CPU 編碼.",
        "log_encoder_effective": "  -> 實際編碼參數: {codec} | {params}",
        "log_batch_start": "共 {total} 個檔案, 編碼器 {encoder} / preset={preset} / 同時轉檔 {workers} / {fps_desc} / {size_desc} 開始轉檔 (刪原檔: {del_status} / 預覽: {prev_status}; 轉檔中可隨時拖放新增檔案)...\n",
        "log_processing_file": "[{idx}/{total}] 處理中: {name}",
        "log_missing_source": "  [錯誤] 找不到來源檔案 (可能已被移動或刪除): {path}",
        "log_aborted_file": "  -> 已中斷並清除未完成檔案: {name}",
        "log_done_file": "  -> 完成: {path}",
        "log_deleted_source": "  -> 已刪除原檔: {name}",
        "log_deleted_source_recycle": "  -> 已將原檔移至資源回收筒: {name}",
        "log_deleted_source_virtual": "  -> 原檔位於虛擬磁碟 ({reason}), 已永久刪除原檔: {name}",
        "log_delete_warn": "  [警告] 無法刪除原檔 ({name}): {err}",
        "log_convert_err": "  [錯誤] 轉檔失敗: {err}",
        "log_skipped_exists": "  -> 已略過 (目標檔已存在): {name}",
        "log_renamed_output": "  -> 目標檔已存在, 改存為: {name}",
        "log_overwrite_mp4_target": "  -> 目標檔已存在, 將覆蓋 (保留原檔): {name}",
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
        "log_merge_done": "  -> 合併完成: {path}",
        "log_merge_deleted_parts": "  -> 已刪除 {count} 個合併來源單檔 MP4.",
        "log_merge_skipped_exists": "  -> 合併已略過 (目標檔已存在): {name}",
        "log_merge_renamed_output": "  -> 合併目標檔已存在, 改存為: {name}",
        "log_merge_skipped_failed": "  [警告] 合併群組 ({name}) 因部分檔案未完成轉檔, 已略過合併.",
        "log_merge_failed": "  [錯誤] 合併失敗 ({name}): {err}",
        "log_merge_drag_added": "  [合併調整] 已將 {count} 個檔案加入合併群組 -> {name}",
        "log_merge_drag_removed": "  [合併調整] 已將 {count} 個檔案移出合併群組.",
        "log_merge_drag_incompatible": "  [提示] 無法加入合併群組: 所選檔案解析度與群組 ({w}x{h}) 不一致或無法辨識.",
    },
    "zh_CN": {
        "app_title": "WebP2MP4 {version}",
        "preset_ultrafast": "最快 (ultrafast)",
        "preset_veryfast": "极快 (veryfast)",
        "preset_fast": "快速 (fast)",
        "preset_medium": "平衡 (medium)",
        "preset_slow": "高压缩 (slow)",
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
        "log_saved_queue": "  [保存列表] 已保存 {count} 个文件与预读信息至: {path}",
        "log_miss_note_paren": " (跳过 {count} 个不存在的文件)",
        "log_loaded_queue": "  [读取列表] 已载入 {count} 个文件{miss_note}: {path}",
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
        "log_file_spec": "  -> 分辨率: {src_w}x{src_h} -> {dst_w}x{dst_h} ({size_desc}) | 输出模式: {mode}",
        "log_auto_crop_detected": "  -> 自动裁剪: {src_w}x{src_h} -> {crop_w}x{crop_h} (上:{top} 下:{bottom} 左:{left} 右:{right})",
        "log_auto_crop_none": "  -> 自动裁剪: 未检测到黑边, 保持原画面",
        "log_audio_transcode_compat": "  [提示] 源音频 ({codec}) 与 MP4 不兼容, 自动转码为 AAC {kbps} kbps.",
        "log_skipped_corrupt_packets": "  [提示] 已跳过源损坏数据包 ({detail}), 其余内容正常完成转码.",
        "corrupt_pkt_video": "视频 {count} 个",
        "corrupt_pkt_audio": "音频 {count} 个",
        "log_delete_skip_same_file": "  -> 目标文件已覆盖原文件, 跳过删除原文件: {name}",
        "log_renamed_back_source": "  -> 完成文件已更名为原文件名: {path}",
        "log_rename_back_warn": "  [警告] 无法将完成文件更名为原文件名 ({name}): {err}",
        "log_no_webp_batch": "找不到任何待转码的支持文件.",
        "fps_desc_vfr": "自动沿用原文件延迟 VFR (备用 {fps} FPS)",
        "fps_desc_cfr": "{fps} FPS (CFR)",
        "log_hw_fallback": "  [提示] {encoder} 无法编码此文件 ({err}), 自动改用 CPU 编码.",
        "log_encoder_effective": "  -> 实际编码参数: {codec} | {params}",
        "log_batch_start": "共 {total} 个文件, 编码器 {encoder} / preset={preset} / 同时转码 {workers} / {fps_desc} / {size_desc} 开始转码 (删原文件: {del_status} / 预览: {prev_status}; 转码中可随时拖放新增文件)...\n",
        "log_processing_file": "[{idx}/{total}] 处理中: {name}",
        "log_missing_source": "  [错误] 找不到源文件 (可能已被移动或删除): {path}",
        "log_aborted_file": "  -> 已中断并清除未完成文件: {name}",
        "log_done_file": "  -> 完成: {path}",
        "log_deleted_source": "  -> 已删除原文件: {name}",
        "log_deleted_source_recycle": "  -> 已将原文件移至回收站: {name}",
        "log_deleted_source_virtual": "  -> 原文件位于虚拟磁盘 ({reason}), 已永久删除原文件: {name}",
        "log_delete_warn": "  [警告] 无法删除原文件 ({name}): {err}",
        "log_convert_err": "  [错误] 转码失败: {err}",
        "log_skipped_exists": "  -> 已跳过 (目标文件已存在): {name}",
        "log_renamed_output": "  -> 目标文件已存在, 改存为: {name}",
        "log_overwrite_mp4_target": "  -> 目标文件已存在, 将覆盖 (保留原文件): {name}",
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
        "log_merge_done": "  -> 合并完成: {path}",
        "log_merge_deleted_parts": "  -> 已删除 {count} 个合并来源单文件 MP4.",
        "log_merge_skipped_exists": "  -> 合并已跳过 (目标文件已存在): {name}",
        "log_merge_renamed_output": "  -> 合并目标文件已存在, 改存为: {name}",
        "log_merge_skipped_failed": "  [警告] 合并分组 ({name}) 因部分文件未完成转码, 已跳过合并.",
        "log_merge_failed": "  [错误] 合并失败 ({name}): {err}",
        "log_merge_drag_added": "  [合并调整] 已将 {count} 个文件加入合并分组 -> {name}",
        "log_merge_drag_removed": "  [合并调整] 已将 {count} 个文件移出合并分组.",
        "log_merge_drag_incompatible": "  [提示] 无法加入合并分组: 所选文件分辨率与分组 ({w}x{h}) 不一致或无法识别.",
    },
    "en": {
        "app_title": "WebP2MP4 {version}",
        "preset_ultrafast": "Ultra Fast (ultrafast)",
        "preset_veryfast": "Very Fast (veryfast)",
        "preset_fast": "Fast (fast)",
        "preset_medium": "Balanced (medium)",
        "preset_slow": "High Comp. (slow)",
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
        "log_saved_queue": "  [Save List] Saved {count} item(s) with metadata to: {path}",
        "log_miss_note_paren": " (skipped {count} missing file(s))",
        "log_loaded_queue": "  [Load List] Loaded {count} file(s){miss_note}: {path}",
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
        "log_file_spec": "  -> Resolution: {src_w}x{src_h} -> {dst_w}x{dst_h} ({size_desc}) | Mode: {mode}",
        "log_auto_crop_detected": "  -> Auto Crop: {src_w}x{src_h} -> {crop_w}x{crop_h} (T:{top} B:{bottom} L:{left} R:{right})",
        "log_auto_crop_none": "  -> Auto Crop: No black bars detected, keeping full frame",
        "log_audio_transcode_compat": "  [Info] Source audio ({codec}) is not MP4-compatible; transcoding to AAC {kbps} kbps.",
        "log_skipped_corrupt_packets": "  [Info] Skipped corrupt source packet(s) ({detail}) and completed conversion.",
        "corrupt_pkt_video": "video: {count}",
        "corrupt_pkt_audio": "audio: {count}",
        "log_delete_skip_same_file": "  -> Output replaced source file; skipping source deletion: {name}",
        "log_renamed_back_source": "  -> Renamed output file to original name: {path}",
        "log_rename_back_warn": "  [Warning] Could not rename output to original name ({name}): {err}",
        "log_no_webp_batch": "No pending media files found.",
        "fps_desc_vfr": "Source VFR (fallback {fps} FPS)",
        "fps_desc_cfr": "{fps} FPS (CFR)",
        "log_hw_fallback": "  [Info] {encoder} failed for this file ({err}), falling back to CPU.",
        "log_encoder_effective": "  -> Effective encoder args: {codec} | {params}",
        "log_batch_start": "Starting conversion of {total} file(s), encoder={encoder} / preset={preset} / parallel {workers} / {fps_desc} / {size_desc} (delete source: {del_status} / preview: {prev_status}; drop files anytime to append)...\n",
        "log_processing_file": "[{idx}/{total}] Processing: {name}",
        "log_missing_source": "  [Error] Source file not found (moved or deleted): {path}",
        "log_aborted_file": "  -> Aborted and removed incomplete file: {name}",
        "log_done_file": "  -> Done: {path}",
        "log_deleted_source": "  -> Deleted source: {name}",
        "log_deleted_source_recycle": "  -> Moved source to Recycle Bin: {name}",
        "log_deleted_source_virtual": "  -> Source on virtual drive ({reason}), permanently deleted: {name}",
        "log_delete_warn": "  [Warning] Could not delete source ({name}): {err}",
        "log_convert_err": "  [Error] Conversion failed: {err}",
        "log_skipped_exists": "  -> Skipped (target already exists): {name}",
        "log_renamed_output": "  -> Target exists, saving as: {name}",
        "log_overwrite_mp4_target": "  -> Target exists, overwriting (source protected): {name}",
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
        "log_merge_done": "  -> Merged: {path}",
        "log_merge_deleted_parts": "  -> Deleted {count} intermediate part MP4 file(s).",
        "log_merge_skipped_exists": "  -> Merge skipped (target already exists): {name}",
        "log_merge_renamed_output": "  -> Merge target exists, saving as: {name}",
        "log_merge_skipped_failed": "  [Warning] Merge group ({name}) skipped because some files did not finish.",
        "log_merge_failed": "  [Error] Merge failed ({name}): {err}",
        "log_merge_drag_added": "  [Merge] Added {count} file(s) to merge group -> {name}",
        "log_merge_drag_removed": "  [Merge] Removed {count} file(s) from merge group.",
        "log_merge_drag_incompatible": "  [Info] Cannot add to merge group: resolution does not match group ({w}x{h}).",
    },
    "ja": {
        "app_title": "WebP2MP4 {version}",
        "preset_ultrafast": "最速 (ultrafast)",
        "preset_veryfast": "超高速 (veryfast)",
        "preset_fast": "高速 (fast)",
        "preset_medium": "バランス (medium)",
        "preset_slow": "高圧縮 (slow)",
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
        "log_saved_queue": "  [リスト保存] {count} 件と事前情報を保存しました: {path}",
        "log_miss_note_paren": " (存在しない {count} 件をスキップ)",
        "log_loaded_queue": "  [リスト読込] {count} 件を読み込みました{miss_note}: {path}",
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
        "log_file_spec": "  -> 解像度: {src_w}x{src_h} -> {dst_w}x{dst_h} ({size_desc}) | 出力モード: {mode}",
        "log_auto_crop_detected": "  -> 自動トリミング: {src_w}x{src_h} -> {crop_w}x{crop_h} (上:{top} 下:{bottom} 左:{left} 右:{right})",
        "log_auto_crop_none": "  -> 自動トリミング: 黒帯なし、元のサイズを維持",
        "log_audio_transcode_compat": "  [情報] 元の音声 ({codec}) は MP4 非互換のため AAC {kbps} kbps で再エンコードします.",
        "log_skipped_corrupt_packets": "  [情報] ソースの破損パケット ({detail}) をスキップして変換を完了しました.",
        "corrupt_pkt_video": "映像 {count} 件",
        "corrupt_pkt_audio": "音声 {count} 件",
        "log_delete_skip_same_file": "  -> 元ファイルを上書きしたため削除をスキップしました: {name}",
        "log_renamed_back_source": "  -> 変換後ファイルを元のファイル名に変更しました: {path}",
        "log_rename_back_warn": "  [警告] 変換後ファイルを元のファイル名に変更できませんでした ({name}): {err}",
        "log_no_webp_batch": "変換対象の対応ファイルが見つかりません.",
        "fps_desc_vfr": "元フレーム遅延 VFR (予備 {fps} FPS)",
        "fps_desc_cfr": "{fps} FPS (CFR)",
        "log_hw_fallback": "  [情報] {encoder} でこのファイルをエンコードできませんでした ({err}), CPU に切り替えます.",
        "log_encoder_effective": "  -> 実際のエンコード引数: {codec} | {params}",
        "log_batch_start": "計 {total} 件のファイルを変換開始, エンコーダ={encoder} / preset={preset} / 同時変換 {workers} / {fps_desc} / {size_desc} (元削除: {del_status} / プレビュー: {prev_status}; 変換中もファイル追加可能)...\n",
        "log_processing_file": "[{idx}/{total}] 処理中: {name}",
        "log_missing_source": "  [エラー] 元ファイルが見つかりません (移動または削除済みの可能性): {path}",
        "log_aborted_file": "  -> 中止して未完了ファイルを削除しました: {name}",
        "log_done_file": "  -> 完了: {path}",
        "log_deleted_source": "  -> 元ファイルを削除しました: {name}",
        "log_deleted_source_recycle": "  -> 元ファイルをゴミ箱へ移動しました: {name}",
        "log_deleted_source_virtual": "  -> 仮想ドライブ上の元ファイル ({reason}) を完全に削除しました: {name}",
        "log_delete_warn": "  [警告] 元ファイルを削除できませんでした ({name}): {err}",
        "log_convert_err": "  [エラー] 変換失敗: {err}",
        "log_skipped_exists": "  -> スキップ (出力先が既に存在): {name}",
        "log_renamed_output": "  -> 出力先が存在するため別名保存: {name}",
        "log_overwrite_mp4_target": "  -> 出力先が存在するため上書きします (元ファイル保護): {name}",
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
        "log_merge_done": "  -> 結合完了: {path}",
        "log_merge_deleted_parts": "  -> 結合元の単体 MP4 を {count} 件削除しました.",
        "log_merge_skipped_exists": "  -> 結合をスキップ (出力先が既に存在): {name}",
        "log_merge_renamed_output": "  -> 結合先が存在するため別名保存: {name}",
        "log_merge_skipped_failed": "  [警告] 一部ファイルの変換が未完了のため結合をスキップしました ({name}).",
        "log_merge_failed": "  [エラー] 結合失敗 ({name}): {err}",
        "log_merge_drag_added": "  [結合変更] {count} 件を結合グループに追加しました -> {name}",
        "log_merge_drag_removed": "  [結合変更] {count} 件を結合グループから外しました.",
        "log_merge_drag_incompatible": "  [情報] 結合グループに追加できません: 解像度がグループ ({w}x{h}) と一致しません.",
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

# Windows 原生拖放與 GDI 預覽常數
WM_SIZE = 0x0005
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_NCHITTEST = 0x0084
WM_ENTERSIZEMOVE = 0x0231
WM_EXITSIZEMOVE = 0x0232
WM_DROPFILES = 0x0233
GWLP_WNDPROC = -4
GWL_STYLE = -16
WS_CHILD = 0x40000000
WS_CLIPSIBLINGS = 0x04000000
WS_CLIPCHILDREN = 0x02000000
SW_HIDE = 0
SW_SHOWNOACTIVATE = 4
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_NOCOPYBITS = 0x0100
HTTRANSPARENT = -1
BI_RGB = 0
DIB_RGB_COLORS = 0
SRCCOPY = 0x00CC0020
COLORONCOLOR = 3
HALFTONE = 4

# Direct2D 1.0 原生 GPU 預覽常數（純 ctypes COM，免額外套件）
DXGI_FORMAT_UNKNOWN = 0
DXGI_FORMAT_B8G8R8A8_UNORM = 87
D2D1_FACTORY_TYPE_SINGLE_THREADED = 0
D2D1_ALPHA_MODE_UNKNOWN = 0
D2D1_ALPHA_MODE_IGNORE = 3
D2D1_RENDER_TARGET_TYPE_DEFAULT = 0
D2D1_RENDER_TARGET_USAGE_NONE = 0
D2D1_FEATURE_LEVEL_DEFAULT = 0
D2D1_PRESENT_OPTIONS_NONE = 0
D2D1_PRESENT_OPTIONS_IMMEDIATELY = 2
D2D1_BITMAP_INTERPOLATION_MODE_NEAREST_NEIGHBOR = 0
D2D1_BITMAP_INTERPOLATION_MODE_LINEAR = 1
D2DERR_RECREATE_TARGET = 0x8899000C

# Windows 行程／執行緒優先權常數（轉檔期間自動讓路給前景與背景程式）
NORMAL_PRIORITY_CLASS = 0x00000020
IDLE_PRIORITY_CLASS = 0x00000040
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
THREAD_PRIORITY_NORMAL = 0
THREAD_PRIORITY_ABOVE_NORMAL = 1
THREAD_PRIORITY_ERROR_RETURN = 0x7FFFFFFF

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


class WindowsPriorityGuard:
  """轉檔期間自動降低 Windows 行程優先權並維持 UI 主執行緒順暢，結束後自動還原"""

  def __init__(self):
    self._active = False
    self._lock = threading.Lock()
    self._kernel32 = None
    self._saved_proc_class: int | None = None
    self._saved_ui_thread_prio: int | None = None

    if sys.platform != "win32":
      return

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
      self._kernel32 = k32
    except Exception:
      self._kernel32 = None

  def enter_conversion(self):
    """主執行緒呼叫：降低行程優先權至 BELOW_NORMAL，同時略微提升 UI 主執行緒避免介面卡頓"""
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

        self._active = True
      except Exception:
        pass

  def leave_conversion(self):
    """還原行程優先權（於主執行緒呼叫時同步還原 UI 主執行緒優先權）"""
    k32 = self._kernel32
    if k32 is None:
      return
    with self._lock:
      if not self._active:
        return
      try:
        if self._saved_proc_class is not None:
          h_proc = k32.GetCurrentProcess()
          k32.SetPriorityClass(h_proc, self._saved_proc_class)
          self._saved_proc_class = None

        if (
            self._saved_ui_thread_prio is not None
            and threading.current_thread() is threading.main_thread()
        ):
          h_thread = k32.GetCurrentThread()
          k32.SetThreadPriority(h_thread, self._saved_ui_thread_prio)
          self._saved_ui_thread_prio = None

        if (
            self._saved_proc_class is None
            and self._saved_ui_thread_prio is None
        ):
          self._active = False
      except Exception:
        pass


def _set_current_process_below_normal_win32():
  """子轉檔行程於 Windows 下確保維持 BELOW_NORMAL 優先權，避免背景卡頓"""
  if sys.platform != "win32":
    return
  try:
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.GetCurrentProcess.argtypes = []
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    k32.GetPriorityClass.argtypes = [wintypes.HANDLE]
    k32.GetPriorityClass.restype = wintypes.DWORD
    k32.SetPriorityClass.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.SetPriorityClass.restype = wintypes.BOOL
    h_proc = k32.GetCurrentProcess()
    cur_class = int(k32.GetPriorityClass(h_proc))
    if cur_class and cur_class not in (
        IDLE_PRIORITY_CLASS,
        BELOW_NORMAL_PRIORITY_CLASS,
    ):
      k32.SetPriorityClass(h_proc, BELOW_NORMAL_PRIORITY_CLASS)
  except Exception:
    pass


def resolve_ui_font_family(root: tk.Misc, lang: str = DEFAULT_LANGUAGE) -> str:
  """依語系選擇系統統一的介面字型，確保所有元件與資訊視窗字型一致"""
  candidates = LANG_FONT_CANDIDATES.get(
      lang, LANG_FONT_CANDIDATES[DEFAULT_LANGUAGE]
  )
  try:
    available = set(tkfont.families(root))
    for candidate in candidates:
      if candidate in available:
        return candidate
  except Exception:
    pass
  try:
    return tkfont.nametofont("TkDefaultFont").cget("family")
  except Exception:
    return "TkDefaultFont"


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
  """將檔案路徑轉為大小寫正規化字串鍵值，供同路徑比對與來源檔保護使用"""
  try:
    return os.path.normcase(str(p.resolve()))
  except OSError:
    return os.path.normcase(str(p))


def _is_same_file_path(p1: Path, p2: Path) -> bool:
  """安全比對兩個路徑是否指向同一實體檔案"""
  return _norm_path_key(p1) == _norm_path_key(p2)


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


def delete_source_file(file_path: Path) -> tuple[str, str]:
  """刪除已轉檔原檔：
  - 虛擬磁碟上的原檔：直接永久刪除（回傳 ('permanent', reason)）
  - 實體磁碟上的原檔：無提示移至系統資源回收筒（回傳 ('recycle_bin', '')）
  內含短暫重試以應對 Windows 剛釋放檔案控制代碼的瞬間鎖定。
  """
  is_virtual, reason = detect_virtual_drive(file_path)
  retry_delays = (0.08, 0.15, 0.25, 0.40)
  last_err: OSError | None = None

  for attempt in range(len(retry_delays) + 1):
    try:
      if is_virtual:
        file_path.unlink()
        return "permanent", reason
      if sys.platform == "win32":
        _send_to_recycle_bin_win32(file_path)
      else:
        _send_to_trash_posix(file_path)
      return "recycle_bin", ""
    except FileNotFoundError:
      if attempt > 0:
        return ("permanent", reason) if is_virtual else ("recycle_bin", "")
      raise
    except OSError as exc:
      last_err = exc
      if not file_path.exists():
        return ("permanent", reason) if is_virtual else ("recycle_bin", "")
      if attempt < len(retry_delays):
        time.sleep(retry_delays[attempt])
        continue
      raise

  if last_err is not None:
    raise last_err
  return ("permanent", reason) if is_virtual else ("recycle_bin", "")


def _pil_frame_to_rgb(
    frame: Image.Image, copy_rgb: bool = True
) -> Image.Image:
  """將 Pillow 影格轉為乾淨的 RGB（處理 GIF/APNG/WebP 透明通道，合成於純黑底避免雜訊）"""
  if frame.mode == "RGB":
    return frame.copy() if copy_rgb else frame
  if frame.mode in ("RGBA", "LA", "PA") or (
      frame.mode == "P" and "transparency" in frame.info
  ):
    rgba = frame if frame.mode == "RGBA" else frame.convert("RGBA")
    bg = Image.new("RGB", rgba.size, (0, 0, 0))
    bg.paste(rgba, mask=rgba)
    return bg
  return frame.convert("RGB")


def compute_output_dimensions(
    src_w: int,
    src_h: int,
    scale_pct: int = 100,
    target_res: str | None = None,
    keep_aspect: bool = True,
) -> tuple[int, int]:
  """依「輸出比例」或「目標解析度（可選維持原檔比例）」計算偶數輸出寬高：
  - 啟用目標解析度時：
    * 橫式／方形畫面 (src_w >= src_h)：以該選項之垂直解析度鎖定目標高度（維持原檔比例時依原寬高比計算偶數寬度；否則取傳統寬x高）。
    * 直式畫面 (src_h > src_w)：改以該選項之短邊（垂直解析度數值）鎖定水平寬度（維持原檔比例時依原寬高比計算偶數高度；否則取高x寬，例如 720P 為 720x1280）。
  - 未啟用目標解析度：依原本輸出比例 (scale_pct) 計算偶數寬高。
  """
  if src_w <= 0 or src_h <= 0:
    return 2, 2

  if target_res and target_res in TARGET_RESOLUTION_SPECS:
    _, tw, th = TARGET_RESOLUTION_SPECS[target_res]
    short_side = max(2, (th // 2) * 2)
    long_side = max(2, (tw // 2) * 2)
    if src_h > src_w:
      dst_w = short_side
      if keep_aspect:
        raw_h = float(src_h) * (dst_w / float(src_w))
        dst_h = max(2, int(round(raw_h / 2.0)) * 2)
        return dst_w, dst_h
      return dst_w, long_side
    dst_h = short_side
    if keep_aspect:
      raw_w = float(src_w) * (dst_h / float(src_h))
      dst_w = max(2, int(round(raw_w / 2.0)) * 2)
      return dst_w, dst_h
    return long_side, dst_h

  base_w = max(2, (src_w // 2) * 2)
  base_h = max(2, (src_h // 2) * 2)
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
  """組裝 libx265 編碼選項；自動切分執行緒池並保留系統核心，啟用平均 bitrate 時套用 1 : 1.8 : 3.6 (-b:v / -maxrate / -bufsize)"""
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


def build_encoder_config(
    encoder_key: str,
    preset_key: str,
    avg_bitrate_kbps: int | None,
    worker_count: int = 1,
    total_cores: int | None = None,
    hw_caps: dict[str, dict[str, object]] | None = None,
) -> tuple[str, str, int | None, dict[str, str]]:
  """組裝編碼器名稱、像素格式、目標碼率與編碼參數（支援 CPU 與硬體加速）"""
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

  return codec_name, pix_fmt, bitrate_bps, opts


def _add_configured_video_stream(
    container,
    codec_name: str,
    rate,
    width: int,
    height: int,
    pix_fmt: str,
    bitrate_bps: int | None,
    stream_opts: dict[str, str],
):
  """建立視訊輸出串流並相容新舊版 PyAV 完整套用編碼器參數（bitrate_bps 為 None 時完全不傳遞 -b:v）"""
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


def _probe_single_hw_encoder(encoder_key: str) -> dict[str, object] | None:
  """實際開啟硬體編碼器並試編 2 幀測試畫面，確認系統硬體與驅動真正可用"""
  spec = ENCODER_SPECS.get(encoder_key)
  if not spec:
    return None
  codec_name = str(spec["codec"])

  try:
    available_codecs = getattr(av, "codecs_available", None)
    if available_codecs is not None and codec_name not in available_codecs:
      return None
  except Exception:
    pass

  try:
    test_img = Image.new("RGB", (256, 256), (0, 0, 0))
    base_frame = av.VideoFrame.from_image(test_img)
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

  try:
    for idx, key in enumerate(hw_keys):
      if idx > 0:
        time.sleep(0.02)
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


def _create_aac_output_stream(
    container,
    sample_rate: int,
    layout: str,
    audio_bitrate_kbps: int,
):
  """於 MP4 容器建立相容的 AAC 音訊串流（相容 PyAV 10~14+）"""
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
  try:
    astream = container.add_stream("aac", rate=sr, layout=lay)
  except TypeError:
    astream = container.add_stream("aac", rate=sr)
    try:
      astream.layout = lay
    except Exception:
      pass
  astream.bit_rate = max(MIN_AUDIO_BITRATE_KBPS, int(audio_bitrate_kbps)) * 1000
  return astream, sr, lay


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


def detect_image_black_borders(
    rgb_img: Image.Image,
) -> tuple[int, int, int, int] | None:
  """免 NumPy 快速偵測單張 RGB 影格有效畫面邊界 (x0, y0, x1, y1)；純黑影格回傳 None"""
  img = rgb_img if rgb_img.mode == "RGB" else rgb_img.convert("RGB")
  w, h = img.size
  if w < 16 or h < 16:
    return 0, 0, w, h

  r, g, b = img.split()
  max_rgb = ImageChops.lighter(ImageChops.lighter(r, g), b)
  mask = max_rgb.point(_AUTO_CROP_MASK_LUT)

  row_mean = max_rgb.resize((1, h), Image.Resampling.BOX).tobytes()
  col_mean = max_rgb.resize((w, 1), Image.Resampling.BOX).tobytes()
  row_act = mask.resize((1, h), Image.Resampling.BOX).tobytes()
  col_act = mask.resize((w, 1), Image.Resampling.BOX).tobytes()

  y_bounds = _scan_border_bounds(row_mean, row_act)
  x_bounds = _scan_border_bounds(col_mean, col_act)
  if y_bounds is None or x_bounds is None:
    return None

  x0, x1 = x_bounds
  y0, y1 = y_bounds

  # 第二輪精修：同時含上下與左右黑框時（如 9:16 夾於 16:9），先扣除對側黑框再精準掃描
  if (y0 > 0 or y1 < h) and (y1 - y0) >= 16:
    sub_rgb = max_rgb.crop((0, y0, w, y1))
    sub_mask = mask.crop((0, y0, w, y1))
    x_ref = _scan_border_bounds(
        sub_rgb.resize((w, 1), Image.Resampling.BOX).tobytes(),
        sub_mask.resize((w, 1), Image.Resampling.BOX).tobytes(),
    )
    if x_ref is not None:
      x0, x1 = x_ref

  if (x0 > 0 or x1 < w) and (x1 - x0) >= 16:
    sub_rgb = max_rgb.crop((x0, 0, x1, h))
    sub_mask = mask.crop((x0, 0, x1, h))
    y_ref = _scan_border_bounds(
        sub_rgb.resize((1, h), Image.Resampling.BOX).tobytes(),
        sub_mask.resize((1, h), Image.Resampling.BOX).tobytes(),
    )
    if y_ref is not None:
      y0, y1 = y_ref

  return x0, y0, x1, y1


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
    box = detect_image_black_borders(frm.to_image())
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
    with av.open(str(video_path), mode="r") as container:
      if not container.streams.video:
        return None
      vs = container.streams.video[0]
      try:
        vs.thread_type = "AUTO"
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
          for frm in _iter_decoded_frames_safe(container, vs, stop_event=stop_event):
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
        for frm in _iter_decoded_frames_safe(container, vs, stop_event=stop_event):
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


def _create_video_crop_graph(in_vs, src_frame, crop_box: tuple[int, int, int, int]):
  """建立 FFmpeg 原生 YUV 裁切濾鏡圖（免轉 RGB 直接高速裁剪）"""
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
  crop_f.link_to(sink)
  graph.configure()
  return graph


def _crop_video_frame_pil(frm, crop_box: tuple[int, int, int, int]):
  """Pillow 備援裁切（當濾鏡圖不支援特定像素格式或解析度變動時自動接手）"""
  cx, cy, cw, ch = crop_box
  pil_img = frm.to_image()
  w_img, h_img = pil_img.size
  x0 = max(0, min(max(0, w_img - 2), cx))
  y0 = max(0, min(max(0, h_img - 2), cy))
  x1 = max(min(w_img, x0 + 2), min(w_img, x0 + cw))
  y1 = max(min(h_img, y0 + 2), min(h_img, y0 + ch))
  cropped_img = pil_img.crop((x0, y0, x1, y1))
  return av.VideoFrame.from_image(cropped_img), cropped_img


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
    auto_crop: bool = False,
    _precomputed_crop: tuple[int, int, int, int] | None | object = ...,
) -> bool:
  """單檔影片 (MP4 / WebM) 重編 H.265 核心：不重掃 FPS，依標頭延用來源幀率並同步處理音訊軌"""
  aborted = False
  temp_mp4 = output_mp4.with_name(f"{output_mp4.name}.tmp")
  session_id: int | None = None
  codec_name, target_pix_fmt, bitrate_bps, stream_opts = build_encoder_config(
      encoder_key,
      preset_key,
      avg_bitrate_kbps,
      worker_count=worker_count,
      hw_caps=hw_caps,
  )
  entered_encoder = False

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
      if has_audio:
        p_as = probe_in.streams.audio[0]
        acc = p_as.codec_context
        in_audio_codec = str(getattr(acc, "name", "") or "").lower()
        in_audio_sr = int(getattr(acc, "sample_rate", 48000) or 48000)
        in_audio_channels = int(getattr(acc, "channels", 2) or 2)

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
        )
        if stop_event.is_set():
          return False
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
    if encoder_key == "qsv":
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

    # 單趟生產者－消費者管線：解碼影片並同步處理音訊封包/音訊幀，主執行緒獨佔輸出容器
    frame_queue: queue.Queue = queue.Queue(maxsize=max(DECODE_QUEUE_MAXSIZE * 4, 16))
    producer_stop = threading.Event()
    min_preview_interval = 1.0 / CONV_PREVIEW_MAX_FPS
    need_resize = (eff_src_w != width) or (eff_src_h != height)
    out_vtb = (
        _select_exact_video_timebase(src_vtb, nominal_rate)
        if preserve_source_pts
        else Fraction(1, max(1, fallback_fps))
    )
    default_v_dur = max(
        1, int(round(Fraction(1, 1) / nominal_rate / out_vtb))
    )

    def _put_item(item) -> bool:
      while True:
        if stop_event.is_set() or producer_stop.is_set():
          return False
        try:
          frame_queue.put(item, timeout=0.1)
          return True
        except queue.Full:
          continue

    def _video_producer():
      last_prev_ts = 0.0
      v_frame_idx = 0
      skipped_v_pkts = 0
      skipped_a_pkts = 0
      try:
        with av.open(str(video_path), mode="r") as in_c:
          in_vs = in_c.streams.video[0]
          try:
            in_vs.thread_type = "AUTO"
          except Exception:
            pass
          in_as = (
              in_c.streams.audio[0]
              if (eff_audio_mode != "mute" and in_c.streams.audio)
              else None
          )
          demux_streams = [in_vs] + ([in_as] if in_as is not None else [])
          v_tb = in_vs.time_base or out_vtb
          a_tb = (in_as.time_base or Fraction(1, 48000)) if in_as is not None else None
          origin_sec: float | None = None
          origin_frac: Fraction | None = None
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
                raw_pts_frac = (
                    Fraction(frm.pts) * Fraction(ftb)
                    if (frm.pts is not None and ftb is not None)
                    else None
                )
                raw_sec = float(raw_pts_frac) if raw_pts_frac is not None else None
                if origin_sec is None:
                  if raw_pts_frac is not None and abs(raw_sec) > 0.5:
                    origin_frac = raw_pts_frac
                    origin_sec = raw_sec
                  else:
                    origin_frac = Fraction(0)
                    origin_sec = 0.0
                rel_pts_frac = (
                    max(Fraction(0), raw_pts_frac - (origin_frac or Fraction(0)))
                    if raw_pts_frac is not None
                    else None
                )
                rel_sec = float(rel_pts_frac) if rel_pts_frac is not None else None

                work_frm = frm
                cropped_pil_img = None
                if crop_box is not None:
                  raw_fmt = getattr(frm, "format", None)
                  raw_fmt_name = str(getattr(raw_fmt, "name", raw_fmt) or "")
                  if (
                      not crop_graph_failed
                      and frm.width == src_w
                      and frm.height == src_h
                  ):
                    cur_sig = (frm.width, frm.height, raw_fmt_name)
                    try:
                      if crop_graph is None or crop_graph_sig != cur_sig:
                        crop_graph = _create_video_crop_graph(
                            in_vs, frm, crop_box
                        )
                        crop_graph_sig = cur_sig
                      crop_graph.push(frm)
                      work_frm = crop_graph.pull()
                    except Exception:
                      crop_graph = None
                      crop_graph_failed = True
                      work_frm, cropped_pil_img = _crop_video_frame_pil(
                          frm, crop_box
                      )
                  else:
                    work_frm, cropped_pil_img = _crop_video_frame_pil(
                        frm, crop_box
                    )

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
                  yuv_frame = work_frm.reformat(
                      width=width,
                      height=height,
                      format=target_pix_fmt,
                      interpolation=SCALE_INTERPOLATION,
                  )
                else:
                  yuv_frame = work_frm.reformat(
                      format=target_pix_fmt,
                      interpolation=SCALE_INTERPOLATION,
                  )

                preview_img = None
                if (
                    allow_preview
                    and is_preview_enabled is not None
                    and is_preview_enabled()
                ):
                  now_dec = time.monotonic()
                  if (
                      v_frame_idx == 1
                      or (now_dec - last_prev_ts) >= min_preview_interval
                  ):
                    last_prev_ts = now_dec
                    try:
                      if cropped_pil_img is not None:
                        if (
                            cropped_pil_img.width > PREVIEW_MAX_CACHE[0]
                            or cropped_pil_img.height > PREVIEW_MAX_CACHE[1]
                        ):
                          scale_p = min(
                              PREVIEW_MAX_CACHE[0] / cropped_pil_img.width,
                              PREVIEW_MAX_CACHE[1] / cropped_pil_img.height,
                          )
                          pw = max(2, int(round(cropped_pil_img.width * scale_p)))
                          ph = max(2, int(round(cropped_pil_img.height * scale_p)))
                          preview_img = cropped_pil_img.resize(
                              (pw, ph), Image.Resampling.BILINEAR
                          )
                        else:
                          preview_img = cropped_pil_img
                      elif (
                          work_frm.width > PREVIEW_MAX_CACHE[0]
                          or work_frm.height > PREVIEW_MAX_CACHE[1]
                      ):
                        scale_p = min(
                            PREVIEW_MAX_CACHE[0] / work_frm.width,
                            PREVIEW_MAX_CACHE[1] / work_frm.height,
                        )
                        pw = max(2, int(round(work_frm.width * scale_p)))
                        ph = max(2, int(round(work_frm.height * scale_p)))
                        preview_img = work_frm.reformat(
                            width=pw, height=ph, format="rgb24"
                        ).to_image()
                      else:
                        preview_img = work_frm.to_image()
                    except Exception:
                      preview_img = None

                if not _put_item(
                    ("vframe", v_frame_idx, yuv_frame, rel_pts_frac, preview_img)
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
                  raw_a_frac = Fraction(raw_dts) * Fraction(ptb)
                  raw_a_sec = float(raw_a_frac)
                  if abs(raw_a_sec) > 0.5:
                    origin_frac = raw_a_frac
                    origin_sec = raw_a_sec
                  else:
                    origin_frac = Fraction(0)
                    origin_sec = 0.0
                shift_ticks = (
                    int(round((origin_sec or 0.0) / float(ptb)))
                    if ptb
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
                if not _put_item(
                    ("apkt", bytes(pkt), adj_pts, adj_dts, pkt.duration, ptb)
                ):
                  return
              elif eff_audio_mode == "aac":
                a_frames, a_corrupt = _decode_packet_safe(pkt)
                if a_corrupt:
                  if getattr(pkt, "size", 1) != 0:
                    skipped_a_pkts += 1
                  continue
                for afrm in a_frames:
                  if stop_event.is_set() or producer_stop.is_set():
                    return
                  if not _put_item(("aframe", afrm, None, None, None)):
                    return

        _put_item(("eof", skipped_v_pkts, skipped_a_pkts, None, None))
      except Exception as exc:
        wrapped_exc = (
            exc
            if isinstance(exc, _SourceDecodeError)
            else _SourceDecodeError(str(exc))
        )
        while not producer_stop.is_set():
          try:
            frame_queue.put(("error", wrapped_exc, None, None, None), timeout=0.1)
            break
          except queue.Full:
            try:
              frame_queue.get_nowait()
            except queue.Empty:
              pass

    decode_thread = threading.Thread(target=_video_producer, daemon=True)
    decode_thread.start()

    last_pct_int = -1
    last_pct_float = -1.0
    hw_init_held = False

    def _release_hw_init_lock(update_ts: bool = False):
      nonlocal hw_init_held
      if hw_init_held and hw_init_lock is not None:
        try:
          if update_ts and hw_last_init is not None:
            hw_last_init.value = time.monotonic()
        except Exception:
          pass
        try:
          hw_init_lock.release()
        except Exception:
          pass
        hw_init_held = False

    skipped_v_total = 0
    skipped_a_total = 0
    try:
      prefetched: list[tuple] = []
      saw_first_vframe = False
      while not saw_first_vframe:
        if not resume_event.is_set():
          while not resume_event.is_set():
            if stop_event.is_set():
              aborted = True
              break
            time.sleep(0.05)
        if stop_event.is_set() or aborted:
          aborted = True
          break
        try:
          it = frame_queue.get(timeout=0.1)
        except queue.Empty:
          continue
        if it[0] == "error":
          raise it[1]
        if it[0] == "eof":
          skipped_v_total = int(it[1] or 0)
          skipped_a_total = int(it[2] or 0)
          break
        prefetched.append(it)
        if it[0] == "vframe":
          saw_first_vframe = True

      if not aborted and not saw_first_vframe:
        raise _SourceDecodeError(
            f"No decodable video frames found in {video_path.name}"
        )

      if not aborted and saw_first_vframe:
        if (
            encoder_key != "cpu"
            and worker_count > 1
            and hw_init_lock is not None
        ):
          hw_init_lock.acquire()
          hw_init_held = True
          if hw_last_init is not None:
            while not stop_event.is_set():
              rem_wait = HW_INIT_STAGGER_SEC - (
                  time.monotonic() - float(hw_last_init.value)
              )
              if rem_wait <= 0.0:
                break
              time.sleep(min(0.02, rem_wait))
          if stop_event.is_set():
            aborted = True
            _release_hw_init_lock(update_ts=False)

      if not aborted and saw_first_vframe:
        entered_encoder = True
        template_in = (
            av.open(str(video_path), mode="r")
            if eff_audio_mode == "copy"
            else None
        )
        try:
          with av.open(str(temp_mp4), mode="w", format="mp4") as container:
            v_stream = _add_configured_video_stream(
                container,
                codec_name,
                rate=nominal_rate,
                width=width,
                height=height,
                pix_fmt=target_pix_fmt,
                bitrate_bps=bitrate_bps,
                stream_opts=stream_opts,
            )
            if preserve_source_pts:
              v_stream.time_base = out_vtb
              v_stream.codec_context.time_base = out_vtb

            out_astream = None
            audio_resampler = None
            if eff_audio_mode == "copy" and template_in is not None and template_in.streams.audio:
              out_astream = _add_remux_stream(
                  container, template_in.streams.audio[0]
              )
            elif eff_audio_mode == "aac":
              a_layout = "mono" if in_audio_channels == 1 else "stereo"
              out_astream, out_sr, out_lay = _create_aac_output_stream(
                  container, in_audio_sr, a_layout, audio_bitrate_kbps
              )
              audio_resampler = av.AudioResampler(
                  format="fltp", layout=out_lay, rate=out_sr
              )

            encode_start_ts: float | None = None
            paused_total_sec = 0.0
            fps_samples: deque[tuple[float, int]] = deque()
            last_fps_push_ts = 0.0
            fps_push_interval = 0.25

            last_v_pts: int | None = None
            last_v_mux_dts: int | None = None
            last_a_mux_dts: int | None = None
            cfr_out_idx = 0
            cfr_step_sec = 1.0 / max(1, fallback_fps)
            pending_q = deque(prefetched)

            def _mux_video_packets(pkts):
              nonlocal last_v_mux_dts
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
                container.mux(pkt)

            while True:
              if pending_q:
                item = pending_q.popleft()
              else:
                if not resume_event.is_set():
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
                  item = frame_queue.get(timeout=0.1)
                except queue.Empty:
                  continue

              kind = item[0]
              if kind == "eof":
                skipped_v_total = int(item[1] or 0)
                skipped_a_total = int(item[2] or 0)
                break
              if kind == "error":
                raise item[1]

              if kind == "apkt":
                if out_astream is not None:
                  _, raw_bytes, a_pts, a_dts, a_dur, a_tb_pkt = item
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
                  container.mux(npkt)
                continue

              if kind == "aframe":
                if out_astream is not None and audio_resampler is not None:
                  afrm = item[1]
                  for rfrm in _normalize_resampled_frames(
                      audio_resampler.resample(afrm)
                  ):
                    rfrm.pts = None
                    for apkt in out_astream.encode(rfrm):
                      if apkt.dts is not None:
                        if last_a_mux_dts is not None and apkt.dts <= last_a_mux_dts:
                          apkt.dts = last_a_mux_dts + 1
                          if apkt.pts is not None and apkt.pts < apkt.dts:
                            apkt.pts = apkt.dts
                        last_a_mux_dts = apkt.dts
                      container.mux(apkt)
                continue

              # kind == "vframe"
              _, frame_idx, yuv_frame, rel_pts_frac, preview_img = item
              rel_sec = float(rel_pts_frac) if rel_pts_frac is not None else None
              if preserve_source_pts:
                if rel_pts_frac is not None:
                  pts_ticks = int(round(rel_pts_frac / out_vtb))
                else:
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
                _mux_video_packets(v_stream.encode(yuv_frame))
              else:
                # 目標 CFR 模式：依來源時間軸抽幀或補幀，保持影片總長與音畫同步
                if rel_sec is None:
                  yuv_frame.pts = cfr_out_idx
                  yuv_frame.time_base = Fraction(1, max(1, fallback_fps))
                  cfr_out_idx += 1
                  _mux_video_packets(v_stream.encode(yuv_frame))
                else:
                  next_slot_sec = cfr_out_idx * cfr_step_sec
                  if rel_sec + (cfr_step_sec * 0.5) < next_slot_sec:
                    pass  # 略過多餘影格（例如 60fps -> 30fps）
                  else:
                    emitted_here = 0
                    while (
                        rel_sec + (cfr_step_sec * 0.5)
                        >= cfr_out_idx * cfr_step_sec
                        and emitted_here < 120
                    ):
                      yuv_frame.pts = cfr_out_idx
                      yuv_frame.time_base = Fraction(1, max(1, fallback_fps))
                      cfr_out_idx += 1
                      emitted_here += 1
                      _mux_video_packets(v_stream.encode(yuv_frame))

              now = time.monotonic()
              if frame_idx == 1:
                _release_hw_init_lock(update_ts=True)
                encode_start_ts = now
                fps_samples.append((0.0, 1))
                fps_update = None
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
                    and (active_elapsed - fps_samples[1][0]) >= 1.0
                ):
                  fps_samples.popleft()
                fps_update = None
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
              _mux_video_packets(v_stream.encode())
              if out_astream is not None and audio_resampler is not None:
                for rfrm in _normalize_resampled_frames(
                    audio_resampler.resample(None)
                ):
                  rfrm.pts = None
                  for apkt in out_astream.encode(rfrm):
                    if apkt.dts is not None:
                      if last_a_mux_dts is not None and apkt.dts <= last_a_mux_dts:
                        apkt.dts = last_a_mux_dts + 1
                        if apkt.pts is not None and apkt.pts < apkt.dts:
                          apkt.pts = apkt.dts
                      last_a_mux_dts = apkt.dts
                    container.mux(apkt)
                for apkt in out_astream.encode():
                  if apkt.dts is not None:
                    if last_a_mux_dts is not None and apkt.dts <= last_a_mux_dts:
                      apkt.dts = last_a_mux_dts + 1
                      if apkt.pts is not None and apkt.pts < apkt.dts:
                        apkt.pts = apkt.dts
                    last_a_mux_dts = apkt.dts
                  container.mux(apkt)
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
          if template_in is not None:
            try:
              template_in.close()
            except Exception:
              pass
    finally:
      _release_hw_init_lock(update_ts=False)
      producer_stop.set()
      while True:
        try:
          frame_queue.get_nowait()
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
          auto_crop=auto_crop,
          _precomputed_crop=crop_box,
      )
    raise
  finally:
    if on_release_preview is not None:
      on_release_preview()

  if aborted:
    temp_mp4.unlink(missing_ok=True)
    return False

  os.replace(temp_mp4, output_mp4)
  return True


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
    auto_crop: bool = False,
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
        auto_crop=auto_crop,
    )
  aborted = False
  temp_mp4 = output_mp4.with_name(f"{output_mp4.name}.tmp")
  session_id: int | None = None
  codec_name, target_pix_fmt, bitrate_bps, stream_opts = build_encoder_config(
      encoder_key,
      preset_key,
      avg_bitrate_kbps,
      worker_count=worker_count,
      hw_caps=hw_caps,
  )
  entered_encoder = False

  try:
    with Image.open(webp_path) as img:
      total_frames = max(1, getattr(img, "n_frames", 1))
      width, height = compute_output_dimensions(
          img.width,
          img.height,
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
        else:
          raw_durs = extract_webp_frame_durations(webp_path, opened_img=img)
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
              src_w=img.width,
              src_h=img.height,
              dst_w=width,
              dst_h=height,
              size_desc=size_desc,
              mode=mode_desc,
          )
      )
      if encoder_key == "qsv":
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

      # 生產者－消費者雙執行緒管線：解碼與 libswscale 縮放／轉格式與編碼並行
      frame_queue: queue.Queue = queue.Queue(maxsize=DECODE_QUEUE_MAXSIZE)
      producer_stop = threading.Event()
      min_preview_interval = 1.0 / CONV_PREVIEW_MAX_FPS
      need_swscale_resize = bool(target_res) or (scale_pct != 100)
      img.seek(0)

      def _decode_producer():
        last_prev_ts = 0.0
        try:
          for frame_idx, frame in enumerate(
              ImageSequence.Iterator(img), start=1
          ):
            while not resume_event.is_set():
              if stop_event.is_set() or producer_stop.is_set():
                return
              time.sleep(0.05)
            if stop_event.is_set() or producer_stop.is_set():
              return

            want_preview = False
            if (
                allow_preview
                and is_preview_enabled is not None
                and is_preview_enabled()
            ):
              now_dec = time.monotonic()
              if (
                  frame_idx == 1
                  or frame_idx == total_frames
                  or (now_dec - last_prev_ts) >= min_preview_interval
              ):
                last_prev_ts = now_dec
                want_preview = True

            # 100% 且為奇數解析度時直接裁切 1px（非預覽影格免額外 copy，直接交由 libswscale 同步讀取）
            if not need_swscale_resize and frame.size != (width, height):
              rgb_frame = _pil_frame_to_rgb(
                  frame.crop((0, 0, width, height)), copy_rgb=False
              )
            else:
              rgb_frame = _pil_frame_to_rgb(frame, copy_rgb=want_preview)

            # 透過具 AVX2 SIMD 加速的 libswscale 一次完成縮放與目標像素格式轉換
            av_frame = av.VideoFrame.from_image(rgb_frame)
            if need_swscale_resize and (
                av_frame.width != width or av_frame.height != height
            ):
              yuv_frame = av_frame.reformat(
                  width=width,
                  height=height,
                  format=target_pix_fmt,
                  interpolation=SCALE_INTERPOLATION,
              )
            else:
              yuv_frame = av_frame.reformat(
                  format=target_pix_fmt,
                  interpolation=SCALE_INTERPOLATION,
              )

            preview_img = rgb_frame if want_preview else None

            item = ("frame", frame_idx, yuv_frame, preview_img)
            while True:
              if stop_event.is_set() or producer_stop.is_set():
                return
              try:
                frame_queue.put(item, timeout=0.1)
                break
              except queue.Full:
                continue

          while True:
            if stop_event.is_set() or producer_stop.is_set():
              return
            try:
              frame_queue.put(("eof", None, None, None), timeout=0.1)
              break
            except queue.Full:
              continue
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
      hw_init_held = False

      def _release_hw_init_lock(update_ts: bool = False):
        nonlocal hw_init_held
        if hw_init_held and hw_init_lock is not None:
          try:
            if update_ts and hw_last_init is not None:
              hw_last_init.value = time.monotonic()
          except Exception:
            pass
          try:
            hw_init_lock.release()
          except Exception:
            pass
          hw_init_held = False

      try:
        # 先等待第 1 幀解碼完成再進入硬體初始化鎖，避免解碼期間白白佔用鎖
        first_item = None
        while True:
          if not resume_event.is_set():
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
          if first_item[0] != "eof":
            # 多檔硬體編碼錯開工作階段初始化，避免顯卡驅動同時建置造成互相阻塞
            if (
                encoder_key != "cpu"
                and worker_count > 1
                and hw_init_lock is not None
            ):
              hw_init_lock.acquire()
              hw_init_held = True
              if hw_last_init is not None:
                while not stop_event.is_set():
                  rem_wait = HW_INIT_STAGGER_SEC - (
                      time.monotonic() - float(hw_last_init.value)
                  )
                  if rem_wait <= 0.0:
                    break
                  time.sleep(min(0.02, rem_wait))
              if stop_event.is_set():
                aborted = True
                _release_hw_init_lock(update_ts=False)

        if not aborted and first_item is not None and first_item[0] == "frame":
          entered_encoder = True
          # 先寫入 .mp4.tmp 暫存檔並明確指定 format="mp4"，完成後再原子取代目標檔
          with av.open(str(temp_mp4), mode="w", format="mp4") as container:
            stream = _add_configured_video_stream(
                container,
                codec_name,
                rate=nominal_rate,
                width=width,
                height=height,
                pix_fmt=target_pix_fmt,
                bitrate_bps=bitrate_bps,
                stream_opts=stream_opts,
            )

            if use_vfr:
              stream.time_base = ms_tb
              stream.codec_context.time_base = ms_tb

            encode_start_ts: float | None = None
            paused_total_sec = 0.0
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

              for packet in stream.encode(yuv_frame):
                if use_vfr:
                  last_mux_dts = _mux_vfr_packet_core(
                      container, packet, ms_tb, pts_to_duration, last_mux_dts
                  )
                else:
                  container.mux(packet)

              now = time.monotonic()
              if frame_idx == 1:
                # 第 1 幀送進編碼器代表硬體工作階段已完成初始化，立即釋放鎖讓其他檔案接手初始化
                _release_hw_init_lock(update_ts=True)
                encode_start_ts = now
                fps_samples.append((0.0, 1))
                fps_update = None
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
                    and (active_elapsed - fps_samples[1][0]) >= 1.0
                ):
                  fps_samples.popleft()

                fps_update = None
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
              for packet in stream.encode():
                if use_vfr:
                  last_mux_dts = _mux_vfr_packet_core(
                      container, packet, ms_tb, pts_to_duration, last_mux_dts
                  )
                else:
                  container.mux(packet)
              on_progress(100.0, None, actual_item_work)
      finally:
        _release_hw_init_lock(update_ts=False)
        producer_stop.set()
        while True:
          try:
            frame_queue.get_nowait()
          except queue.Empty:
            break
        decode_thread.join(timeout=5.0)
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
      )
    raise
  finally:
    if on_release_preview is not None:
      on_release_preview()

  if aborted:
    temp_mp4.unlink(missing_ok=True)
    return False

  os.replace(temp_mp4, output_mp4)
  return True


def _mp_conversion_worker_main(
    conn,
    mp_resume_event,
    mp_stop_event,
    mp_hw_init_lock=None,
    mp_hw_last_init=None,
):
  """多檔並行專用獨立子行程主迴圈：每個並行任務擁有獨立 GIL 與 PyAV 封裝環境，互不阻塞"""
  _set_current_process_below_normal_win32()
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
            on_progress=lambda pct, fps, work: conn.send(
                ("progress", pct, fps, work)
            ),
            hw_init_lock=mp_hw_init_lock,
            hw_last_init=mp_hw_last_init,
            audio_mode=task.get("audio_mode", DEFAULT_AUDIO_MODE),
            audio_bitrate_kbps=task.get(
                "audio_bitrate_kbps", DEFAULT_AUDIO_BITRATE_KBPS
            ),
            target_res=task.get("target_res"),
            keep_aspect=bool(task.get("keep_aspect", True)),
            auto_crop=bool(task.get("auto_crop", False)),
        )
        conn.send(("result", bool(completed), None))
      except Exception as exc:
        try:
          conn.send(("result", False, str(exc)))
        except Exception:
          break
  finally:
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
      try:
        avoid_keys.add(os.path.normcase(str(cand_p.resolve())))
      except OSError:
        avoid_keys.add(os.path.normcase(str(cand_p)))
  if reserved_paths:
    for rp in reserved_paths:
      try:
        avoid_keys.add(os.path.normcase(str(rp.resolve())))
      except OSError:
        avoid_keys.add(os.path.normcase(str(rp)))

  def _is_taken(cand_name: str) -> bool:
    cand_path = output_dir / cand_name
    if cand_path.exists():
      return True
    try:
      key = os.path.normcase(str(cand_path.resolve()))
    except OSError:
      key = os.path.normcase(str(cand_path))
    return key in avoid_keys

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
) -> bool:
  """無損高速串流拷貝合併多支相容 MP4（支援純視訊、同規格音訊無損拷貝，或混搭 WebP+MP4 時無損視訊＋補靜音 AAC 合併）"""
  a_common_tb = Fraction(1, 90000)
  next_clip_start_dts = 0
  last_mux_dts: int | None = None
  last_a_mux_dts: int | None = None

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
    with av.open(str(temp_mp4), mode="w", format="mp4") as out_container:
      out_stream = _add_remux_stream(out_container, first_vs)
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

        with av.open(str(clip_path), mode="r") as in_container:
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
          with av.open(str(clip_path), mode="r") as a_in:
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
          with av.open(str(clip_path), mode="r") as a_in:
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
  )
  ms_tb = Fraction(1, 1000)
  nominal_rate = fps_to_rate(fallback_fps)
  pts_ms = 0
  pts_to_duration: dict[int, int] = {}
  last_mux_dts: int | None = None
  last_a_mux_dts: int | None = None

  with av.open(str(temp_mp4), mode="w", format="mp4") as out_container:
    stream = _add_configured_video_stream(
        out_container,
        codec_name,
        rate=nominal_rate,
        width=width,
        height=height,
        pix_fmt=target_pix_fmt,
        bitrate_bps=bitrate_bps,
        stream_opts=stream_opts,
    )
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
      with av.open(str(clip_path), mode="r") as in_container:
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
          nonlocal pts_ms, last_mux_dts
          dur_ms_val = max(1, int(dur_ms_val))
          reformatted = frm.reformat(
              width=width,
              height=height,
              format=target_pix_fmt,
              interpolation=SCALE_INTERPOLATION,
          )
          reformatted.pts = pts_ms
          reformatted.time_base = ms_tb
          pts_to_duration[pts_ms] = dur_ms_val
          pts_ms += dur_ms_val
          for pkt in stream.encode(reformatted):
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
        with av.open(str(clip_path), mode="r") as a_in:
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


def extract_webp_frame_durations(
    webp_path: Path, opened_img: Image.Image | None = None
) -> list[int]:
  """取得動態圖 (WebP / GIF / APNG) 每一幀的原始延遲毫秒；優先免解碼讀標頭，異常時回退 Pillow"""
  ext = webp_path.suffix.lower()
  if ext == ".gif":
    _, _, frame_durations, parsed_riff = parse_gif_info(webp_path)
  elif ext in (".apng", ".png"):
    _, _, frame_durations, parsed_riff = parse_apng_info(webp_path)
  else:
    _, _, frame_durations, parsed_riff = parse_webp_riff_info(webp_path)
  expected_frames = (
      max(1, getattr(opened_img, "n_frames", 1))
      if opened_img is not None
      else None
  )

  if parsed_riff and (
      expected_frames is None
      or len(frame_durations) == expected_frames
      or (expected_frames <= 1 and len(frame_durations) <= 1)
  ):
    return frame_durations

  # 非標準容器或影格數不一致時，改由 Pillow 逐幀 seek + load 補讀延遲
  pil_durations: list[int] = []
  try:
    if opened_img is not None:
      n_frames = max(1, getattr(opened_img, "n_frames", 1))
      if n_frames > 1:
        for i in range(n_frames):
          opened_img.seek(i)
          opened_img.load()
          dur = opened_img.info.get("duration", 0)
          pil_durations.append(int(dur) if isinstance(dur, (int, float)) else 0)
        opened_img.seek(0)
    else:
      with Image.open(webp_path) as img:
        n_frames = max(1, getattr(img, "n_frames", 1))
        if n_frames > 1:
          for i in range(n_frames):
            img.seek(i)
            img.load()
            dur = img.info.get("duration", 0)
            pil_durations.append(
                int(dur) if isinstance(dur, (int, float)) else 0
            )
  except Exception:
    return frame_durations

  return pil_durations if pil_durations else frame_durations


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

  # 靜態檔或非標準容器時，改由 Pillow 補讀首幀解析度與延遲
  if width is None or height is None or not parsed_hdr:
    try:
      with Image.open(media_path) as img:
        if width is None or height is None:
          width, height = img.width, img.height
        if not parsed_hdr:
          n_frames = getattr(img, "n_frames", 1)
          if n_frames > 1:
            for i in range(n_frames):
              img.seek(i)
              img.load()
              dur = img.info.get("duration", 0)
              frame_durations.append(
                  int(dur) if isinstance(dur, (int, float)) else 0
              )
    except Exception:
      pass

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


class WindowsDropHelper:
  """純 ctypes 實作 Windows 原生拖放與視窗縮放事件掛鉤（絕不在 WNDPROC 中重入 Tcl/Tk）"""

  def __init__(self, widget: tk.Misc, callback, on_sizemove_change=None):
    self.widget = widget
    self.callback = callback
    self._on_sizemove_change = on_sizemove_change
    self._drop_queue: queue.Queue[list[str]] = queue.Queue()
    self._old_wndproc = None
    self._new_wndproc = None
    self._hwnd = None
    self._user32 = None
    self._shell32 = None
    self._set_wnd_proc = None
    self._poll_after_id = None

    if sys.platform != "win32":
      return

    try:
      self.widget.update_idletasks()
      hwnd = self.widget.winfo_id()

      # 使用獨立 WinDLL 實例，避免汙染全域 ctypes.windll 的 argtypes
      user32 = ctypes.WinDLL("user32", use_last_error=True)
      shell32 = ctypes.WinDLL("shell32", use_last_error=True)
      self._user32 = user32
      self._shell32 = shell32

      is_64bit = sys.maxsize > 2**32
      LRESULT = ctypes.c_ssize_t if is_64bit else ctypes.c_long
      WNDPROC = ctypes.WINFUNCTYPE(
          LRESULT,
          wintypes.HWND,
          wintypes.UINT,
          wintypes.WPARAM,
          wintypes.LPARAM,
      )

      user32.GetParent.argtypes = [wintypes.HWND]
      user32.GetParent.restype = wintypes.HWND
      parent = user32.GetParent(hwnd)
      if parent:
        hwnd = parent
      self._hwnd = hwnd

      shell32.DragAcceptFiles.argtypes = [wintypes.HWND, wintypes.BOOL]
      shell32.DragAcceptFiles.restype = None

      shell32.DragQueryFileW.argtypes = [
          ctypes.c_void_p,
          wintypes.UINT,
          ctypes.c_void_p,
          wintypes.UINT,
      ]
      shell32.DragQueryFileW.restype = wintypes.UINT

      shell32.DragFinish.argtypes = [ctypes.c_void_p]
      shell32.DragFinish.restype = None

      if is_64bit:
        set_wnd_proc = user32.SetWindowLongPtrW
        set_wnd_proc.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        set_wnd_proc.restype = ctypes.c_void_p
      else:
        set_wnd_proc = user32.SetWindowLongW
        set_wnd_proc.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        set_wnd_proc.restype = ctypes.c_long
      self._set_wnd_proc = set_wnd_proc

      user32.CallWindowProcW.argtypes = [
          ctypes.c_void_p,
          wintypes.HWND,
          wintypes.UINT,
          wintypes.WPARAM,
          wintypes.LPARAM,
      ]
      user32.CallWindowProcW.restype = LRESULT

      def _wndproc(h, msg, wparam, lparam):
        if msg == WM_DROPFILES:
          try:
            hdrop = ctypes.c_void_p(wparam)
            count = shell32.DragQueryFileW(hdrop, 0xFFFFFFFF, None, 0)
            dropped_paths = []
            for i in range(count):
              length = shell32.DragQueryFileW(hdrop, i, None, 0)
              if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                shell32.DragQueryFileW(
                    hdrop, i, ctypes.byref(buf), length + 1
                )
                dropped_paths.append(buf.value)
            shell32.DragFinish(hdrop)
            if dropped_paths:
              # 只寫入純 Python 佇列，絕不在 WNDPROC 內呼叫 Tkinter/Tcl
              self._drop_queue.put(dropped_paths)
          except Exception:
            pass
          return 0
        if msg == WM_ENTERSIZEMOVE:
          cb = self._on_sizemove_change
          if cb is not None:
            try:
              cb(True)
            except Exception:
              pass
        elif msg == WM_EXITSIZEMOVE:
          cb = self._on_sizemove_change
          if cb is not None:
            try:
              cb(False)
            except Exception:
              pass
        return user32.CallWindowProcW(
            self._old_wndproc, h, msg, wparam, lparam
        )

      self._new_wndproc = WNDPROC(_wndproc)
      shell32.DragAcceptFiles(self._hwnd, True)
      self._old_wndproc = set_wnd_proc(
          self._hwnd,
          GWLP_WNDPROC,
          ctypes.cast(self._new_wndproc, ctypes.c_void_p).value,
      )
      self._poll_drops()
    except Exception:
      pass

  def _poll_drops(self):
    try:
      while True:
        paths = self._drop_queue.get_nowait()
        self.callback(paths)
    except queue.Empty:
      pass
    except Exception:
      pass
    try:
      self._poll_after_id = self.widget.after(100, self._poll_drops)
    except tk.TclError:
      pass

  def cleanup(self):
    """關閉視窗前還原原始 WNDPROC，避免關閉時發生無效回呼"""
    if self._poll_after_id is not None:
      try:
        self.widget.after_cancel(self._poll_after_id)
      except Exception:
        pass
      self._poll_after_id = None

    if self._hwnd and self._old_wndproc and self._set_wnd_proc:
      try:
        self._set_wnd_proc(self._hwnd, GWLP_WNDPROC, self._old_wndproc)
        if self._shell32:
          self._shell32.DragAcceptFiles(self._hwnd, False)
      except Exception:
        pass
      self._old_wndproc = None



class _GUID(ctypes.Structure):
  _fields_ = [
      ("Data1", ctypes.c_uint32),
      ("Data2", ctypes.c_uint16),
      ("Data3", ctypes.c_uint16),
      ("Data4", ctypes.c_ubyte * 8),
  ]


class _D2D1_PIXEL_FORMAT(ctypes.Structure):
  _fields_ = [
      ("format", ctypes.c_uint32),
      ("alphaMode", ctypes.c_uint32),
  ]


class _D2D1_RENDER_TARGET_PROPERTIES(ctypes.Structure):
  _fields_ = [
      ("type", ctypes.c_uint32),
      ("pixelFormat", _D2D1_PIXEL_FORMAT),
      ("dpiX", ctypes.c_float),
      ("dpiY", ctypes.c_float),
      ("usage", ctypes.c_uint32),
      ("minLevel", ctypes.c_uint32),
  ]


class _D2D1_SIZE_U(ctypes.Structure):
  _fields_ = [
      ("width", ctypes.c_uint32),
      ("height", ctypes.c_uint32),
  ]


class _D2D1_HWND_RENDER_TARGET_PROPERTIES(ctypes.Structure):
  _fields_ = [
      ("hwnd", wintypes.HWND),
      ("pixelSize", _D2D1_SIZE_U),
      ("presentOptions", ctypes.c_uint32),
  ]


class _D2D1_BITMAP_PROPERTIES(ctypes.Structure):
  _fields_ = [
      ("pixelFormat", _D2D1_PIXEL_FORMAT),
      ("dpiX", ctypes.c_float),
      ("dpiY", ctypes.c_float),
  ]


class _D2D1_RECT_F(ctypes.Structure):
  _fields_ = [
      ("left", ctypes.c_float),
      ("top", ctypes.c_float),
      ("right", ctypes.c_float),
      ("bottom", ctypes.c_float),
  ]


class _D2D1_COLOR_F(ctypes.Structure):
  _fields_ = [
      ("r", ctypes.c_float),
      ("g", ctypes.c_float),
      ("b", ctypes.c_float),
      ("a", ctypes.c_float),
  ]


class _BITMAPINFOHEADER(ctypes.Structure):
  _fields_ = [
      ("biSize", ctypes.c_uint32),
      ("biWidth", ctypes.c_int32),
      ("biHeight", ctypes.c_int32),
      ("biPlanes", ctypes.c_uint16),
      ("biBitCount", ctypes.c_uint16),
      ("biCompression", ctypes.c_uint32),
      ("biSizeImage", ctypes.c_uint32),
      ("biXPelsPerMeter", ctypes.c_int32),
      ("biYPelsPerMeter", ctypes.c_int32),
      ("biClrUsed", ctypes.c_uint32),
      ("biClrImportant", ctypes.c_uint32),
  ]


class _BITMAPINFO(ctypes.Structure):
  _fields_ = [
      ("bmiHeader", _BITMAPINFOHEADER),
      ("bmiColors", ctypes.c_uint32 * 1),
  ]


class _PAINTSTRUCT(ctypes.Structure):
  _fields_ = [
      ("hdc", wintypes.HDC),
      ("fErase", wintypes.BOOL),
      ("rcPaint", wintypes.RECT),
      ("fRestore", wintypes.BOOL),
      ("fIncUpdate", wintypes.BOOL),
      ("rgbReserved", ctypes.c_byte * 32),
  ]


class Win32PreviewSurface:
  """純 ctypes Windows 原生預覽繪圖表面（Direct2D GPU 優先，失敗自動無縫回退 Win32 GDI）"""

  def __init__(self, parent_canvas: tk.Canvas):
    self.parent_canvas = parent_canvas
    self.enabled = False
    self.backend = "Tkinter"

    self._user32 = None
    self._gdi32 = None
    self._d2d1 = None
    self._set_wnd_proc = None
    self._parent_hwnd = None
    self._child_hwnd = None
    self._parent_old_wndproc = None
    self._child_old_wndproc = None
    self._parent_wndproc = None
    self._child_wndproc = None
    self._orig_parent_style = None

    # Direct2D COM 狀態與預編譯函式原型
    self._d2d_active = False
    self._d2d_factory = None
    self._d2d_rt = None
    self._d2d_rt_size = (0, 0)
    self._d2d_bitmap = None
    self._d2d_bmp_size = (0, 0)
    self._d2d_bitmap_dirty = False
    self._d2d_bg_color = _D2D1_COLOR_F(240 / 255.0, 240 / 255.0, 240 / 255.0, 1.0)
    self._fn_release = None
    self._fn_create_hwnd_rt = None
    self._fn_create_bitmap = None
    self._fn_draw_bitmap = None
    self._fn_clear = None
    self._fn_begin_draw = None
    self._fn_end_draw = None
    self._fn_set_dpi = None
    self._fn_resize = None
    self._fn_copy_from_mem = None

    # Win32 GDI 雙緩衝備援狀態（Direct2D 不可用或裝置異常時即時接手）
    self._bg_brush = None
    self._back_dc = None
    self._back_bmp = None
    self._back_old_bmp = None
    self._back_w = 0
    self._back_h = 0

    self._visible = False
    self._client_w = 0
    self._client_h = 0
    self._in_sizemove = False
    self._in_sash_resize = False
    self._force_fast = False

    self._dib_bytes: bytes | None = None
    self._src_w = 0
    self._src_h = 0
    self._exact = False
    self._exact_target: tuple[int, int] | None = None
    self._upscale = False
    self._bmi = _BITMAPINFO()
    self._bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    self._bmi.bmiHeader.biPlanes = 1
    self._bmi.bmiHeader.biBitCount = 32
    self._bmi.bmiHeader.biCompression = BI_RGB

    if sys.platform != "win32":
      return

    try:
      self.parent_canvas.update_idletasks()
      parent_hwnd = self.parent_canvas.winfo_id()
      if not parent_hwnd:
        return

      user32 = ctypes.WinDLL("user32", use_last_error=True)
      gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
      self._user32 = user32
      self._gdi32 = gdi32
      self._parent_hwnd = parent_hwnd

      is_64bit = sys.maxsize > 2**32
      LRESULT = ctypes.c_ssize_t if is_64bit else ctypes.c_long
      WNDPROC = ctypes.WINFUNCTYPE(
          LRESULT,
          wintypes.HWND,
          wintypes.UINT,
          wintypes.WPARAM,
          wintypes.LPARAM,
      )

      user32.CreateWindowExW.argtypes = [
          wintypes.DWORD,
          wintypes.LPCWSTR,
          wintypes.LPCWSTR,
          wintypes.DWORD,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_int,
          wintypes.HWND,
          ctypes.c_void_p,
          ctypes.c_void_p,
          ctypes.c_void_p,
      ]
      user32.CreateWindowExW.restype = wintypes.HWND

      user32.DestroyWindow.argtypes = [wintypes.HWND]
      user32.DestroyWindow.restype = wintypes.BOOL

      user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
      user32.ShowWindow.restype = wintypes.BOOL

      user32.SetWindowPos.argtypes = [
          wintypes.HWND,
          wintypes.HWND,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_int,
          wintypes.UINT,
      ]
      user32.SetWindowPos.restype = wintypes.BOOL

      user32.GetClientRect.argtypes = [
          wintypes.HWND,
          ctypes.POINTER(wintypes.RECT),
      ]
      user32.GetClientRect.restype = wintypes.BOOL

      user32.InvalidateRect.argtypes = [
          wintypes.HWND,
          ctypes.c_void_p,
          wintypes.BOOL,
      ]
      user32.InvalidateRect.restype = wintypes.BOOL

      user32.ValidateRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
      user32.ValidateRect.restype = wintypes.BOOL

      user32.UpdateWindow.argtypes = [wintypes.HWND]
      user32.UpdateWindow.restype = wintypes.BOOL

      user32.BeginPaint.argtypes = [
          wintypes.HWND,
          ctypes.POINTER(_PAINTSTRUCT),
      ]
      user32.BeginPaint.restype = wintypes.HDC

      user32.EndPaint.argtypes = [
          wintypes.HWND,
          ctypes.POINTER(_PAINTSTRUCT),
      ]
      user32.EndPaint.restype = wintypes.BOOL

      user32.FillRect.argtypes = [
          wintypes.HDC,
          ctypes.POINTER(wintypes.RECT),
          wintypes.HBRUSH,
      ]
      user32.FillRect.restype = ctypes.c_int

      user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
      user32.GetWindowLongW.restype = ctypes.c_long

      user32.SetWindowLongW.argtypes = [
          wintypes.HWND,
          ctypes.c_int,
          ctypes.c_long,
      ]
      user32.SetWindowLongW.restype = ctypes.c_long

      if is_64bit:
        set_wnd_proc = user32.SetWindowLongPtrW
        set_wnd_proc.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        set_wnd_proc.restype = ctypes.c_void_p
      else:
        set_wnd_proc = user32.SetWindowLongW
      self._set_wnd_proc = set_wnd_proc

      user32.CallWindowProcW.argtypes = [
          ctypes.c_void_p,
          wintypes.HWND,
          wintypes.UINT,
          wintypes.WPARAM,
          wintypes.LPARAM,
      ]
      user32.CallWindowProcW.restype = LRESULT

      gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
      gdi32.CreateCompatibleDC.restype = wintypes.HDC

      gdi32.DeleteDC.argtypes = [wintypes.HDC]
      gdi32.DeleteDC.restype = wintypes.BOOL

      gdi32.CreateCompatibleBitmap.argtypes = [
          wintypes.HDC,
          ctypes.c_int,
          ctypes.c_int,
      ]
      gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP

      gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
      gdi32.SelectObject.restype = wintypes.HGDIOBJ

      gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
      gdi32.DeleteObject.restype = wintypes.BOOL

      gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
      gdi32.CreateSolidBrush.restype = wintypes.HBRUSH

      gdi32.SetStretchBltMode.argtypes = [wintypes.HDC, ctypes.c_int]
      gdi32.SetStretchBltMode.restype = ctypes.c_int

      gdi32.SetBrushOrgEx.argtypes = [
          wintypes.HDC,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_void_p,
      ]
      gdi32.SetBrushOrgEx.restype = wintypes.BOOL

      gdi32.StretchDIBits.argtypes = [
          wintypes.HDC,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_char_p,
          ctypes.POINTER(_BITMAPINFO),
          wintypes.UINT,
          wintypes.DWORD,
      ]
      gdi32.StretchDIBits.restype = ctypes.c_int

      gdi32.BitBlt.argtypes = [
          wintypes.HDC,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_int,
          ctypes.c_int,
          wintypes.HDC,
          ctypes.c_int,
          ctypes.c_int,
          wintypes.DWORD,
      ]
      gdi32.BitBlt.restype = wintypes.BOOL

      # 讀取 Tkinter Canvas 背景色，同步建立 Direct2D 背景色與 GDI 備援筆刷
      r8, g8, b8 = 240, 240, 240
      try:
        bg_name = self.parent_canvas.cget("bg")
        r16, g16, b16 = self.parent_canvas.winfo_rgb(bg_name)
        r8, g8, b8 = (r16 >> 8), (g16 >> 8), (b16 >> 8)
      except Exception:
        pass
      colorref = r8 | (g8 << 8) | (b8 << 16)
      self._bg_brush = gdi32.CreateSolidBrush(colorref)
      self._d2d_bg_color = _D2D1_COLOR_F(
          r8 / 255.0, g8 / 255.0, b8 / 255.0, 1.0
      )

      # 為父層 Canvas 加上 WS_CLIPCHILDREN，避免 Tk DisplayCanvas 蓋過原生子視窗
      orig_style = user32.GetWindowLongW(parent_hwnd, GWL_STYLE)
      self._orig_parent_style = orig_style
      if not (orig_style & WS_CLIPCHILDREN):
        user32.SetWindowLongW(
            parent_hwnd, GWL_STYLE, orig_style | WS_CLIPCHILDREN
        )

      rc = wintypes.RECT()
      if user32.GetClientRect(parent_hwnd, ctypes.byref(rc)):
        self._client_w = max(0, rc.right - rc.left)
        self._client_h = max(0, rc.bottom - rc.top)

      child_hwnd = user32.CreateWindowExW(
          0,
          "STATIC",
          "",
          WS_CHILD | WS_CLIPSIBLINGS,
          0,
          0,
          max(1, self._client_w),
          max(1, self._client_h),
          parent_hwnd,
          None,
          None,
          None,
      )
      if not child_hwnd:
        self.cleanup()
        return
      self._child_hwnd = child_hwnd

      # 優先初始化 Direct2D GPU 渲染管線；失敗時自動靜默回退 Win32 GDI
      if self._init_d2d():
        self._d2d_active = True
        self.backend = "Direct2D"
      else:
        self._d2d_active = False
        self.backend = "GDI"

      def _child_proc(h, msg, wparam, lparam):
        if msg == WM_NCHITTEST:
          # 讓滑鼠點擊穿透至父層 Tkinter Canvas，維持點選外部取消清單選取的行為
          return HTTRANSPARENT
        if msg == WM_ERASEBKGND:
          return 1
        if msg == WM_PAINT:
          if self._d2d_active:
            if self._render_d2d(h):
              return 0
          self._handle_paint_gdi(h)
          return 0
        if self._child_old_wndproc:
          return user32.CallWindowProcW(
              self._child_old_wndproc, h, msg, wparam, lparam
          )
        return 0

      def _parent_proc(h, msg, wparam, lparam):
        if msg == WM_ERASEBKGND and self._visible and self._dib_bytes is not None:
          return 1
        if msg == WM_SIZE and self._child_hwnd:
          cw = lparam & 0xFFFF
          ch = (lparam >> 16) & 0xFFFF
          if cw != self._client_w or ch != self._client_h:
            self._client_w = cw
            self._client_h = ch
            self._in_sash_resize = True
            user32.SetWindowPos(
                self._child_hwnd,
                None,
                0,
                0,
                max(1, cw),
                max(1, ch),
                SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOCOPYBITS,
            )
            if self._d2d_active and self._d2d_rt and cw > 0 and ch > 0:
              self._resize_d2d_rt(cw, ch)
            if self._visible and self._dib_bytes is not None:
              user32.InvalidateRect(self._child_hwnd, None, False)
        if self._parent_old_wndproc:
          return user32.CallWindowProcW(
              self._parent_old_wndproc, h, msg, wparam, lparam
          )
        return 0

      self._child_wndproc = WNDPROC(_child_proc)
      self._child_old_wndproc = set_wnd_proc(
          child_hwnd,
          GWLP_WNDPROC,
          ctypes.cast(self._child_wndproc, ctypes.c_void_p).value,
      )

      self._parent_wndproc = WNDPROC(_parent_proc)
      self._parent_old_wndproc = set_wnd_proc(
          parent_hwnd,
          GWLP_WNDPROC,
          ctypes.cast(self._parent_wndproc, ctypes.c_void_p).value,
      )
      self.enabled = True
    except Exception:
      self.cleanup()

  # ----------------- Direct2D COM 輔助與 GPU 渲染管線 -----------------
  def _com_fn(self, obj_ptr: int, vtbl_index: int, proto):
    vtbl_addr = ctypes.cast(
        ctypes.c_void_p(obj_ptr), ctypes.POINTER(ctypes.c_void_p)
    )[0]
    fn_addr = ctypes.cast(
        ctypes.c_void_p(vtbl_addr), ctypes.POINTER(ctypes.c_void_p)
    )[vtbl_index]
    return proto(fn_addr)

  def _com_release(self, obj_ptr: int | None):
    if obj_ptr and self._fn_release is not None:
      try:
        self._com_fn(obj_ptr, 2, self._fn_release)(obj_ptr)
      except Exception:
        pass

  def _init_d2d(self) -> bool:
    """初始化 Direct2D Factory 與 HwndRenderTarget；任何失敗皆清理並回傳 False 回退 GDI"""
    try:
      d2d1 = ctypes.WinDLL("d2d1", use_last_error=True)
      self._d2d1 = d2d1

      d2d1.D2D1CreateFactory.argtypes = [
          ctypes.c_uint32,
          ctypes.POINTER(_GUID),
          ctypes.c_void_p,
          ctypes.POINTER(ctypes.c_void_p),
      ]
      d2d1.D2D1CreateFactory.restype = ctypes.c_int32

      # 預先建立所有 Direct2D COM vtable 函式原型（繪圖熱迴圈零動態建型別）
      self._fn_release = ctypes.WINFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
      self._fn_create_hwnd_rt = ctypes.WINFUNCTYPE(
          ctypes.c_int32,
          ctypes.c_void_p,
          ctypes.POINTER(_D2D1_RENDER_TARGET_PROPERTIES),
          ctypes.POINTER(_D2D1_HWND_RENDER_TARGET_PROPERTIES),
          ctypes.POINTER(ctypes.c_void_p),
      )
      self._fn_create_bitmap = ctypes.WINFUNCTYPE(
          ctypes.c_int32,
          ctypes.c_void_p,
          ctypes.c_uint64,
          ctypes.c_char_p,
          ctypes.c_uint32,
          ctypes.POINTER(_D2D1_BITMAP_PROPERTIES),
          ctypes.POINTER(ctypes.c_void_p),
      )
      self._fn_draw_bitmap = ctypes.WINFUNCTYPE(
          None,
          ctypes.c_void_p,
          ctypes.c_void_p,
          ctypes.POINTER(_D2D1_RECT_F),
          ctypes.c_float,
          ctypes.c_uint32,
          ctypes.POINTER(_D2D1_RECT_F),
      )
      self._fn_clear = ctypes.WINFUNCTYPE(
          None, ctypes.c_void_p, ctypes.POINTER(_D2D1_COLOR_F)
      )
      self._fn_begin_draw = ctypes.WINFUNCTYPE(None, ctypes.c_void_p)
      self._fn_end_draw = ctypes.WINFUNCTYPE(
          ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
      )
      self._fn_set_dpi = ctypes.WINFUNCTYPE(
          None, ctypes.c_void_p, ctypes.c_float, ctypes.c_float
      )
      self._fn_resize = ctypes.WINFUNCTYPE(
          ctypes.c_int32, ctypes.c_void_p, ctypes.POINTER(_D2D1_SIZE_U)
      )
      self._fn_copy_from_mem = ctypes.WINFUNCTYPE(
          ctypes.c_int32,
          ctypes.c_void_p,
          ctypes.c_void_p,
          ctypes.c_char_p,
          ctypes.c_uint32,
      )

      # IID_ID2D1Factory = {06152247-6f50-465a-9245-118bfd3b6007}
      iid_factory = _GUID(
          0x06152247,
          0x6F50,
          0x465A,
          (ctypes.c_ubyte * 8)(0x92, 0x45, 0x11, 0x8B, 0xFD, 0x3B, 0x60, 0x07),
      )
      factory_ptr = ctypes.c_void_p()
      hr = d2d1.D2D1CreateFactory(
          D2D1_FACTORY_TYPE_SINGLE_THREADED,
          ctypes.byref(iid_factory),
          None,
          ctypes.byref(factory_ptr),
      )
      if hr < 0 or not factory_ptr.value:
        return False
      self._d2d_factory = factory_ptr.value

      init_w = max(1, self._client_w)
      init_h = max(1, self._client_h)
      if not self._create_d2d_render_target(init_w, init_h):
        self._release_d2d_all()
        return False
      return True
    except Exception:
      self._release_d2d_all()
      return False

  def _create_d2d_render_target(self, cw: int, ch: int) -> bool:
    if not self._d2d_factory or not self._child_hwnd:
      return False
    self._release_d2d_device_resources()

    w = max(1, int(cw))
    h = max(1, int(ch))
    create_rt = self._com_fn(self._d2d_factory, 14, self._fn_create_hwnd_rt)

    # 優先使用 IMMEDIATELY 避免拖曳縮放時阻塞於 VSync（由 Windows DWM 合成防撕裂）
    attempts = (
        (
            DXGI_FORMAT_B8G8R8A8_UNORM,
            D2D1_ALPHA_MODE_IGNORE,
            D2D1_PRESENT_OPTIONS_IMMEDIATELY,
        ),
        (
            DXGI_FORMAT_UNKNOWN,
            D2D1_ALPHA_MODE_UNKNOWN,
            D2D1_PRESENT_OPTIONS_IMMEDIATELY,
        ),
        (
            DXGI_FORMAT_UNKNOWN,
            D2D1_ALPHA_MODE_UNKNOWN,
            D2D1_PRESENT_OPTIONS_NONE,
        ),
    )
    for fmt, alpha_mode, present_opt in attempts:
      rt_props = _D2D1_RENDER_TARGET_PROPERTIES(
          type=D2D1_RENDER_TARGET_TYPE_DEFAULT,
          pixelFormat=_D2D1_PIXEL_FORMAT(format=fmt, alphaMode=alpha_mode),
          dpiX=96.0,
          dpiY=96.0,
          usage=D2D1_RENDER_TARGET_USAGE_NONE,
          minLevel=D2D1_FEATURE_LEVEL_DEFAULT,
      )
      hwnd_props = _D2D1_HWND_RENDER_TARGET_PROPERTIES(
          hwnd=self._child_hwnd,
          pixelSize=_D2D1_SIZE_U(width=w, height=h),
          presentOptions=present_opt,
      )
      rt_ptr = ctypes.c_void_p()
      hr = create_rt(
          self._d2d_factory,
          ctypes.byref(rt_props),
          ctypes.byref(hwnd_props),
          ctypes.byref(rt_ptr),
      )
      if hr >= 0 and rt_ptr.value:
        self._d2d_rt = rt_ptr.value
        self._d2d_rt_size = (w, h)
        # 強制 96 DPI 使座標系統 1 DIP == 1 實體像素，避免高 DPI 螢幕重複縮放
        try:
          self._com_fn(self._d2d_rt, 51, self._fn_set_dpi)(
              self._d2d_rt, 96.0, 96.0
          )
        except Exception:
          pass
        self._d2d_bitmap_dirty = True
        return True
    return False

  def _release_d2d_bitmap(self):
    if self._d2d_bitmap:
      self._com_release(self._d2d_bitmap)
      self._d2d_bitmap = None
    self._d2d_bmp_size = (0, 0)
    self._d2d_bitmap_dirty = True

  def _release_d2d_device_resources(self):
    self._release_d2d_bitmap()
    if self._d2d_rt:
      self._com_release(self._d2d_rt)
      self._d2d_rt = None
    self._d2d_rt_size = (0, 0)

  def _release_d2d_all(self):
    self._release_d2d_device_resources()
    if self._d2d_factory:
      self._com_release(self._d2d_factory)
      self._d2d_factory = None
    self._d2d_active = False

  def _disable_d2d_fallback_to_gdi(self):
    """Direct2D 遇到不可恢復錯誤時安全釋放 COM 資源並即時切換至 Win32 GDI 備援"""
    self._release_d2d_all()
    self._d2d_active = False
    self.backend = "GDI"

  def _resize_d2d_rt(self, cw: int, ch: int) -> bool:
    if not self._d2d_rt or cw <= 0 or ch <= 0:
      return False
    if (cw, ch) == self._d2d_rt_size:
      return True
    try:
      sz = _D2D1_SIZE_U(width=int(cw), height=int(ch))
      hr = self._com_fn(self._d2d_rt, 58, self._fn_resize)(
          self._d2d_rt, ctypes.byref(sz)
      )
      if hr >= 0:
        self._d2d_rt_size = (int(cw), int(ch))
        return True
      if (hr & 0xFFFFFFFF) == D2DERR_RECREATE_TARGET:
        self._release_d2d_device_resources()
        return False
      self._disable_d2d_fallback_to_gdi()
      return False
    except Exception:
      self._disable_d2d_fallback_to_gdi()
      return False

  def _sync_d2d_bitmap(self, dib_bytes: bytes, src_w: int, src_h: int) -> int:
    """確保最新影格已上傳 GPU VRAM；解析度未變時原地 CopyFromMemory，拖曳縮放期間零上傳"""
    if not self._d2d_rt:
      return -1
    pitch = src_w * 4
    if self._d2d_bitmap and self._d2d_bmp_size == (src_w, src_h):
      if not self._d2d_bitmap_dirty:
        return 0
      hr = self._com_fn(self._d2d_bitmap, 10, self._fn_copy_from_mem)(
          self._d2d_bitmap, None, dib_bytes, pitch
      )
      if hr >= 0:
        self._d2d_bitmap_dirty = False
        return 0
      self._release_d2d_bitmap()
      if (hr & 0xFFFFFFFF) == D2DERR_RECREATE_TARGET:
        return hr

    self._release_d2d_bitmap()
    size_u64 = (int(src_w) & 0xFFFFFFFF) | ((int(src_h) & 0xFFFFFFFF) << 32)
    bmp_props = _D2D1_BITMAP_PROPERTIES(
        pixelFormat=_D2D1_PIXEL_FORMAT(
            format=DXGI_FORMAT_B8G8R8A8_UNORM,
            alphaMode=D2D1_ALPHA_MODE_IGNORE,
        ),
        dpiX=96.0,
        dpiY=96.0,
    )
    bmp_ptr = ctypes.c_void_p()
    hr = self._com_fn(self._d2d_rt, 4, self._fn_create_bitmap)(
        self._d2d_rt,
        size_u64,
        dib_bytes,
        pitch,
        ctypes.byref(bmp_props),
        ctypes.byref(bmp_ptr),
    )
    if hr < 0 or not bmp_ptr.value:
      return hr if hr < 0 else -1
    self._d2d_bitmap = bmp_ptr.value
    self._d2d_bmp_size = (src_w, src_h)
    self._d2d_bitmap_dirty = False
    return 0

  def _render_d2d(self, hwnd, _allow_recreate: bool = True) -> bool:
    """純 Direct2D GPU 繪製：不呼叫任何 Tcl/Tk；失敗時自動清理並回傳 False 交由 GDI 立即補繪"""
    user32 = self._user32
    if user32 is None or not self._d2d_active:
      return False
    try:
      rc = wintypes.RECT()
      if not user32.GetClientRect(hwnd, ctypes.byref(rc)):
        return False
      cw = rc.right - rc.left
      ch = rc.bottom - rc.top
      if cw <= 0 or ch <= 0:
        user32.ValidateRect(hwnd, None)
        return True

      if not self._d2d_rt:
        if not self._create_d2d_render_target(cw, ch):
          self._disable_d2d_fallback_to_gdi()
          return False
      elif (cw, ch) != self._d2d_rt_size:
        if not self._resize_d2d_rt(cw, ch):
          if not self._d2d_active:
            return False
          if _allow_recreate and self._create_d2d_render_target(cw, ch):
            return self._render_d2d(hwnd, _allow_recreate=False)
          self._disable_d2d_fallback_to_gdi()
          return False

      dib_bytes = self._dib_bytes
      src_w = self._src_w
      src_h = self._src_h
      if dib_bytes is not None and src_w > 0 and src_h > 0:
        hr_bmp = self._sync_d2d_bitmap(dib_bytes, src_w, src_h)
        if hr_bmp < 0:
          if (
              (hr_bmp & 0xFFFFFFFF) == D2DERR_RECREATE_TARGET
              and _allow_recreate
          ):
            self._release_d2d_device_resources()
            return self._render_d2d(hwnd, _allow_recreate=False)
          self._disable_d2d_fallback_to_gdi()
          return False

      rt = self._d2d_rt
      self._com_fn(rt, 48, self._fn_begin_draw)(rt)
      self._com_fn(rt, 47, self._fn_clear)(rt, ctypes.byref(self._d2d_bg_color))

      if self._d2d_bitmap and dib_bytes is not None and src_w > 0 and src_h > 0:
        tw, th = compute_preview_display_size(
            src_w,
            src_h,
            cw,
            ch,
            self._exact,
            self._exact_target,
            self._upscale,
        )
        dx = (cw - tw) // 2
        dy = (ch - th) // 2
        dest_rect = _D2D1_RECT_F(
            float(dx), float(dy), float(dx + tw), float(dy + th)
        )
        interp = (
            D2D1_BITMAP_INTERPOLATION_MODE_NEAREST_NEIGHBOR
            if (tw == src_w and th == src_h)
            else D2D1_BITMAP_INTERPOLATION_MODE_LINEAR
        )
        self._com_fn(rt, 26, self._fn_draw_bitmap)(
            rt,
            self._d2d_bitmap,
            ctypes.byref(dest_rect),
            1.0,
            interp,
            None,
        )

      hr_end = self._com_fn(rt, 49, self._fn_end_draw)(rt, None, None)
      if hr_end < 0:
        if (hr_end & 0xFFFFFFFF) == D2DERR_RECREATE_TARGET and _allow_recreate:
          self._release_d2d_device_resources()
          return self._render_d2d(hwnd, _allow_recreate=False)
        self._disable_d2d_fallback_to_gdi()
        return False

      user32.ValidateRect(hwnd, None)
      return True
    except Exception:
      self._disable_d2d_fallback_to_gdi()
      return False

  # ----------------- Win32 GDI 雙緩衝備援管線 -----------------
  def _release_backbuffer(self):
    gdi32 = self._gdi32
    if gdi32 is None:
      return
    if self._back_dc and self._back_old_bmp:
      try:
        gdi32.SelectObject(self._back_dc, self._back_old_bmp)
      except Exception:
        pass
      self._back_old_bmp = None
    if self._back_bmp:
      try:
        gdi32.DeleteObject(self._back_bmp)
      except Exception:
        pass
      self._back_bmp = None
    if self._back_dc:
      try:
        gdi32.DeleteDC(self._back_dc)
      except Exception:
        pass
      self._back_dc = None
    self._back_w = 0
    self._back_h = 0

  def _ensure_backbuffer(self, hdc, cw: int, ch: int) -> bool:
    """維護 128px 分桶大小的雙緩衝離屏點陣圖，縮放過程中大幅減少 GDI 物件重建"""
    gdi32 = self._gdi32
    if gdi32 is None or cw <= 0 or ch <= 0:
      return False
    need_alloc = (
        not self._back_dc
        or not self._back_bmp
        or cw > self._back_w
        or ch > self._back_h
        or (self._back_w - cw) > 384
        or (self._back_h - ch) > 384
    )
    if not need_alloc:
      return True

    alloc_w = ((cw + 127) // 128) * 128
    alloc_h = ((ch + 127) // 128) * 128
    if not self._back_dc:
      self._back_dc = gdi32.CreateCompatibleDC(hdc)
      if not self._back_dc:
        return False
    elif self._back_old_bmp:
      gdi32.SelectObject(self._back_dc, self._back_old_bmp)
      self._back_old_bmp = None

    if self._back_bmp:
      gdi32.DeleteObject(self._back_bmp)
      self._back_bmp = None

    bmp = gdi32.CreateCompatibleBitmap(hdc, alloc_w, alloc_h)
    if not bmp:
      self._back_w = 0
      self._back_h = 0
      return False

    self._back_old_bmp = gdi32.SelectObject(self._back_dc, bmp)
    self._back_bmp = bmp
    self._back_w = alloc_w
    self._back_h = alloc_h
    return True

  def _handle_paint_gdi(self, hwnd):
    """純 Win32 GDI 雙緩衝備援繪製：不呼叫任何 Tcl/Tk，確保零閃爍與極速縮放"""
    user32 = self._user32
    gdi32 = self._gdi32
    if user32 is None or gdi32 is None:
      return

    ps = _PAINTSTRUCT()
    hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
    if not hdc:
      return
    try:
      rc = wintypes.RECT()
      if not user32.GetClientRect(hwnd, ctypes.byref(rc)):
        return
      cw = rc.right - rc.left
      ch = rc.bottom - rc.top
      if cw <= 0 or ch <= 0:
        return

      dib_bytes = self._dib_bytes
      src_w = self._src_w
      src_h = self._src_h
      use_back = self._ensure_backbuffer(hdc, cw, ch)
      target_dc = self._back_dc if use_back else hdc

      if self._bg_brush:
        user32.FillRect(target_dc, ctypes.byref(rc), self._bg_brush)

      if dib_bytes is not None and src_w > 0 and src_h > 0:
        tw, th = compute_preview_display_size(
            src_w,
            src_h,
            cw,
            ch,
            self._exact,
            self._exact_target,
            self._upscale,
        )
        dx = (cw - tw) // 2
        dy = (ch - th) // 2

        fast_mode = (
            self._in_sizemove
            or self._in_sash_resize
            or self._force_fast
            or (tw == src_w and th == src_h)
        )
        if fast_mode:
          gdi32.SetStretchBltMode(target_dc, COLORONCOLOR)
        else:
          gdi32.SetStretchBltMode(target_dc, HALFTONE)
          gdi32.SetBrushOrgEx(target_dc, 0, 0, None)

        self._bmi.bmiHeader.biWidth = src_w
        self._bmi.bmiHeader.biHeight = -src_h  # Top-down DIB，免上下翻轉
        self._bmi.bmiHeader.biSizeImage = len(dib_bytes)
        gdi32.StretchDIBits(
            target_dc,
            dx,
            dy,
            tw,
            th,
            0,
            0,
            src_w,
            src_h,
            dib_bytes,
            ctypes.byref(self._bmi),
            DIB_RGB_COLORS,
            SRCCOPY,
        )

      if use_back:
        gdi32.BitBlt(hdc, 0, 0, cw, ch, self._back_dc, 0, 0, SRCCOPY)
    finally:
      user32.EndPaint(hwnd, ctypes.byref(ps))

  # ----------------- 對外生命週期控制介面 -----------------
  def set_sizemove(self, active: bool):
    """由頂層視窗 WM_ENTERSIZEMOVE / WM_EXITSIZEMOVE 呼叫（純 Python + Win32，無 Tcl 呼叫）"""
    if not self.enabled:
      return
    self._in_sizemove = bool(active)
    if not active:
      self._in_sash_resize = False
      if (
          not self._d2d_active
          and self._visible
          and self._dib_bytes is not None
          and self._child_hwnd
      ):
        self._user32.InvalidateRect(self._child_hwnd, None, False)

  def set_frame(
      self,
      dib_bytes: bytes,
      src_w: int,
      src_h: int,
      exact: bool,
      exact_target: tuple[int, int] | None,
      upscale: bool,
      fast: bool = False,
  ):
    """主執行緒限定：更新原始 32-bit BGRX 影格緩衝並以 Direct2D（或備援 GDI）立即重繪"""
    if not self.enabled or not self._child_hwnd:
      return
    self._dib_bytes = dib_bytes
    self._src_w = int(src_w)
    self._src_h = int(src_h)
    self._exact = bool(exact)
    self._exact_target = exact_target
    self._upscale = bool(upscale)
    self._force_fast = bool(fast)
    self._d2d_bitmap_dirty = True

    if not self._visible:
      self._visible = True
      rc = wintypes.RECT()
      if self._user32.GetClientRect(self._parent_hwnd, ctypes.byref(rc)):
        self._client_w = max(1, rc.right - rc.left)
        self._client_h = max(1, rc.bottom - rc.top)
        self._user32.SetWindowPos(
            self._child_hwnd,
            None,
            0,
            0,
            self._client_w,
            self._client_h,
            SWP_NOZORDER | SWP_NOACTIVATE | SWP_NOCOPYBITS,
        )
        if self._d2d_active and self._d2d_rt:
          self._resize_d2d_rt(self._client_w, self._client_h)
      self._user32.ShowWindow(self._child_hwnd, SW_SHOWNOACTIVATE)

    self._user32.InvalidateRect(self._child_hwnd, None, False)
    if not (self._in_sizemove or self._in_sash_resize):
      self._user32.UpdateWindow(self._child_hwnd)

  def request_hq_repaint(self):
    """拖曳／拉動分隔線停手後補繪（Direct2D 全程 GPU 線性濾鏡無須補鋸齒；GDI 切回 HALFTONE）"""
    if not self.enabled or not self._child_hwnd:
      return
    self._in_sash_resize = False
    self._force_fast = False
    if not self._d2d_active and self._visible and self._dib_bytes is not None:
      self._user32.InvalidateRect(self._child_hwnd, None, False)
      self._user32.UpdateWindow(self._child_hwnd)

  def clear(self):
    """隱藏原生子視窗並釋放影格緩衝／GPU 貼圖，讓底層 Tkinter Canvas 顯示狀態文字"""
    self._dib_bytes = None
    self._src_w = 0
    self._src_h = 0
    self._release_d2d_bitmap()
    if not self.enabled or not self._child_hwnd:
      return
    if self._visible:
      self._visible = False
      self._user32.ShowWindow(self._child_hwnd, SW_HIDE)
      if self._parent_hwnd:
        self._user32.InvalidateRect(self._parent_hwnd, None, True)

  def cleanup(self):
    """關閉視窗前先還原 WNDPROC，再依序釋放 Direct2D COM、子視窗與 Win32 GDI 資源"""
    self.enabled = False
    self._dib_bytes = None
    user32 = self._user32
    gdi32 = self._gdi32

    if user32 and self._set_wnd_proc:
      if self._parent_hwnd and self._parent_old_wndproc:
        try:
          self._set_wnd_proc(
              self._parent_hwnd, GWLP_WNDPROC, self._parent_old_wndproc
          )
        except Exception:
          pass
        self._parent_old_wndproc = None

      if self._child_hwnd and self._child_old_wndproc:
        try:
          self._set_wnd_proc(
              self._child_hwnd, GWLP_WNDPROC, self._child_old_wndproc
          )
        except Exception:
          pass
        self._child_old_wndproc = None

    if user32 and self._parent_hwnd and self._orig_parent_style is not None:
      try:
        user32.SetWindowLongW(
            self._parent_hwnd, GWL_STYLE, self._orig_parent_style
        )
      except Exception:
        pass
      self._orig_parent_style = None

    # 先釋放 Direct2D COM 資源（Bitmap -> RenderTarget -> Factory），再銷毀目標 HWND
    self._release_d2d_all()

    if user32 and self._child_hwnd:
      try:
        user32.DestroyWindow(self._child_hwnd)
      except Exception:
        pass
      self._child_hwnd = None

    self._release_backbuffer()
    if gdi32 and self._bg_brush:
      try:
        gdi32.DeleteObject(self._bg_brush)
      except Exception:
        pass
      self._bg_brush = None

class PercentProgressBar(_TK_CANVAS_BASE):
  """自繪進度條，支援平滑推進並於正中間顯示百分比與剩餘時間文字"""

  def __init__(self, master, height=22, font_family="Microsoft JhengHei UI", **kwargs):
    super().__init__(
        master,
        height=height,
        bg="#e6e6e6",
        highlightthickness=1,
        highlightbackground="#bcbcbc",
        bd=0,
        **kwargs,
    )
    self._font_family = font_family
    self._percent: float = 0.0
    self._label_text: str | None = None
    self._fill_id = self.create_rectangle(0, 0, 0, 0, fill="#06b025", outline="")
    self._text_id = self.create_text(
        0,
        0,
        text="0%",
        fill="#111111",
        font=(self._font_family, 9, "bold"),
    )
    self.bind("<Configure>", self._redraw)

  def set_progress(self, percent: float | int, label_text: str | None = None):
    pct = max(0.0, min(100.0, float(percent)))
    if abs(pct - self._percent) >= 0.05 or label_text != self._label_text:
      self._percent = pct
      self._label_text = label_text
      self._redraw()

  def set_percent(self, percent: int):
    self.set_progress(percent, None)

  def set_font_family(self, font_family: str):
    if font_family != self._font_family:
      self._font_family = font_family
      try:
        self.itemconfigure(self._text_id, font=(self._font_family, 9, "bold"))
      except tk.TclError:
        pass

  def reset(self):
    self._percent = 0.0
    self._label_text = None
    self._redraw()

  def _redraw(self, _event=None):
    try:
      w = self.winfo_width()
      h = self.winfo_height()
      if w <= 2 or h <= 2:
        return

      fill_w = int(round(w * (self._percent / 100.0)))
      if self._percent > 0.0 and fill_w < 2:
        fill_w = 2
      self.coords(self._fill_id, 0, 0, fill_w, h)
      self.coords(self._text_id, w // 2, h // 2)
      text = (
          self._label_text
          if self._label_text is not None
          else f"{int(round(self._percent))}%"
      )
      self.itemconfigure(self._text_id, text=text)
    except tk.TclError:
      pass



class InlineQueueProgressBar(_TK_CANVAS_BASE):
  """嵌入於待轉檔清單項目內的精簡進度條（初始化動態指示 + 單檔進度 % 與即時 FPS）"""

  def __init__(
      self,
      master,
      font_family: str = "Microsoft JhengHei UI",
      init_text: str = "初始化中...",
      **kwargs,
  ):
    super().__init__(
        master,
        bg="#e6e6e6",
        highlightthickness=1,
        highlightbackground="#bcbcbc",
        bd=0,
        **kwargs,
    )
    self._font_family = font_family
    self._percent: float = -1.0
    self._fps_text = "-- FPS"
    self._init_text = init_text
    self._anim_phase = 0.0
    self._last_size = (0, 0)
    self._fill_id = self.create_rectangle(0, 0, 0, 0, fill="#8ec5fc", outline="")
    self._text_id = self.create_text(
        0,
        0,
        text=self._init_text,
        fill="#111111",
        font=(self._font_family, 8, "bold"),
    )
    self.bind("<Configure>", self._redraw)

  def is_initializing(self) -> bool:
    return self._percent < 0.0

  def set_init_text(self, init_text: str):
    if init_text != self._init_text:
      self._init_text = init_text
      if self._percent < 0.0:
        self._redraw()

  def advance_init_animation(self) -> bool:
    if self._percent >= 0.0:
      return False
    self._anim_phase = (self._anim_phase + 0.08) % 1.0
    self._redraw()
    return True

  def set_progress(
      self,
      percent: float | int | None,
      fps_val: float | None,
      init_text: str | None = None,
  ):
    if init_text is not None:
      self._init_text = init_text

    if percent is None or float(percent) < 0.0:
      changed = self._percent >= 0.0
      self._percent = -1.0
      self._fps_text = "-- FPS"
      if changed or init_text is not None:
        self._redraw()
      return

    pct = max(0.0, min(100.0, float(percent)))
    if fps_val is None:
      fps_text = "-- FPS"
    else:
      val = max(0.0, float(fps_val))
      fps_text = f"{val:.2f} FPS" if val < 0.1 else f"{val:.1f} FPS"

    was_init = self._percent < 0.0
    if (
        was_init
        or abs(pct - self._percent) >= 0.25
        or int(pct) != int(self._percent)
        or fps_text != self._fps_text
    ):
      self._percent = pct
      self._fps_text = fps_text
      self._redraw()

  def set_font_family(self, font_family: str):
    if font_family != self._font_family:
      self._font_family = font_family
      try:
        self.itemconfigure(self._text_id, font=(self._font_family, 8, "bold"))
      except tk.TclError:
        pass

  def _redraw(self, _event=None):
    try:
      w = self.winfo_width()
      h = self.winfo_height()
      if w <= 2 or h <= 2:
        return
      self.coords(self._text_id, w // 2, h // 2)
      if self._percent < 0.0:
        seg_w = max(18, int(w * 0.32))
        x0 = int((w + seg_w) * self._anim_phase) - seg_w
        x1 = x0 + seg_w
        self.itemconfigure(self._fill_id, fill="#8ec5fc")
        self.coords(self._fill_id, max(0, x0), 0, min(w, x1), h)
        self.itemconfigure(self._text_id, text=self._init_text)
        return

      fill_w = int(round(w * (self._percent / 100.0)))
      if self._percent > 0.0 and fill_w < 2:
        fill_w = 2
      disp_pct = (
          100
          if self._percent >= 100.0
          else (min(99, max(1, int(self._percent))) if self._percent > 0.0 else 0)
      )
      self.itemconfigure(self._fill_id, fill="#06b025")
      self.coords(self._fill_id, 0, 0, fill_w, h)
      self.itemconfigure(
          self._text_id, text=f"{disp_pct}% | {self._fps_text}"
      )
    except tk.TclError:
      pass


class VideoTimelineBar(_TK_FRAME_BASE):
  """影片預覽專用可拖拉時間軸（支援播放／暫停切換、拖拉定位、點擊跳轉與滾輪微調）"""

  def __init__(
      self,
      master,
      font_family: str = "Microsoft JhengHei UI",
      on_toggle_play=None,
      on_seek_start=None,
      on_seek=None,
      on_seek_end=None,
      on_step_seek=None,
      **kwargs,
  ):
    super().__init__(master, **kwargs)
    self._font_family = font_family
    self._on_toggle_play = on_toggle_play
    self._on_seek_start = on_seek_start
    self._on_seek = on_seek
    self._on_seek_end = on_seek_end
    self._on_step_seek = on_step_seek

    self._duration_sec: float = 0.0
    self._current_sec: float = 0.0
    self._paused: bool = False
    self._dragging: bool = False
    self._hovered: bool = False
    self._last_time_text: str = ""
    self._last_track_sig: tuple | None = None

    self.columnconfigure(0, weight=0)
    self.columnconfigure(1, weight=1)
    self.columnconfigure(2, weight=0)

    self.btn_play = ttk.Button(
        self,
        text="⏸",
        width=3,
        command=self._handle_play_click,
    )
    self.btn_play.grid(row=0, column=0, padx=(0, 6))

    self.track = tk.Canvas(
        self,
        height=22,
        highlightthickness=0,
        bd=0,
        cursor="hand2",
    )
    self.track.grid(row=0, column=1, sticky="ew")

    self.lbl_time = ttk.Label(
        self,
        text="00:00.0 / 00:00.0",
        font=(self._font_family, 8),
        anchor="e",
    )
    self.lbl_time.grid(row=0, column=2, padx=(6, 0))

    self.track.bind("<Configure>", lambda _e: self._redraw(force=True))
    self.track.bind("<ButtonPress-1>", self._on_press)
    self.track.bind("<B1-Motion>", self._on_motion)
    self.track.bind("<ButtonRelease-1>", self._on_release)
    self.track.bind("<Enter>", self._on_enter)
    self.track.bind("<Leave>", self._on_leave)
    for w in (self, self.track, self.lbl_time):
      w.bind("<MouseWheel>", self._on_wheel)
      w.bind("<Button-4>", self._on_wheel)
      w.bind("<Button-5>", self._on_wheel)

  @property
  def is_dragging(self) -> bool:
    return self._dragging

  def set_font_family(self, font_family: str):
    if font_family != self._font_family:
      self._font_family = font_family
      try:
        self.lbl_time.configure(font=(self._font_family, 8))
      except tk.TclError:
        pass

  def set_paused(self, paused: bool):
    val = bool(paused)
    if val != self._paused:
      self._paused = val
      try:
        self.btn_play.configure(text="▶" if self._paused else "⏸")
      except tk.TclError:
        pass

  def configure_media(
      self, duration_sec: float, current_sec: float = 0.0, paused: bool = False
  ):
    self._duration_sec = max(0.0, float(duration_sec))
    self._current_sec = max(0.0, min(self._duration_sec, float(current_sec)))
    self._dragging = False
    self.set_paused(paused)
    self._redraw(force=True)

  def set_position(self, current_sec: float, duration_sec: float | None = None):
    if duration_sec is not None and duration_sec > 0:
      self._duration_sec = float(duration_sec)
    if self._dragging:
      return
    self._current_sec = max(0.0, min(self._duration_sec, float(current_sec)))
    self._redraw(force=False)

  def _x_to_sec(self, x: int) -> float:
    if self._duration_sec <= 0.0:
      return 0.0
    try:
      w = self.track.winfo_width()
    except tk.TclError:
      w = 100
    pad_x = 8
    usable_w = max(1, w - pad_x * 2)
    ratio = max(0.0, min(1.0, (float(x) - pad_x) / float(usable_w)))
    return ratio * self._duration_sec

  def _handle_play_click(self):
    if self._on_toggle_play is not None:
      self._on_toggle_play()

  def _on_enter(self, _event=None):
    self._hovered = True
    self._redraw(force=True)

  def _on_leave(self, _event=None):
    self._hovered = False
    if not self._dragging:
      self._redraw(force=True)

  def _on_press(self, event):
    if self._duration_sec <= 0.0:
      return
    self._dragging = True
    sec = self._x_to_sec(event.x)
    self._current_sec = sec
    self._redraw(force=True)
    if self._on_seek_start is not None:
      self._on_seek_start()
    if self._on_seek is not None:
      self._on_seek(sec)

  def _on_motion(self, event):
    if not self._dragging or self._duration_sec <= 0.0:
      return
    sec = self._x_to_sec(event.x)
    self._current_sec = sec
    self._redraw(force=True)
    if self._on_seek is not None:
      self._on_seek(sec)

  def _on_release(self, event):
    if not self._dragging:
      return
    self._dragging = False
    sec = self._x_to_sec(event.x)
    self._current_sec = sec
    self._redraw(force=True)
    if self._on_seek_end is not None:
      self._on_seek_end(sec)

  def _on_wheel(self, event):
    if self._duration_sec <= 0.0 or self._on_step_seek is None:
      return "break"
    if getattr(event, "num", None) == 4 or getattr(event, "delta", 0) > 0:
      self._on_step_seek(1)
    elif getattr(event, "num", None) == 5 or getattr(event, "delta", 0) < 0:
      self._on_step_seek(-1)
    return "break"

  def _redraw(self, force: bool = False):
    try:
      time_txt = format_timeline_time(self._current_sec, self._duration_sec)
      if force or time_txt != self._last_time_text:
        self._last_time_text = time_txt
        self.lbl_time.configure(text=time_txt)

      w = self.track.winfo_width()
      h = self.track.winfo_height()
      if w <= 16 or h <= 4:
        return

      pad_x = 8
      usable_w = max(1, w - pad_x * 2)
      ratio = (
          (self._current_sec / self._duration_sec)
          if self._duration_sec > 0.0
          else 0.0
      )
      ratio = max(0.0, min(1.0, ratio))
      thumb_x = pad_x + int(round(usable_w * ratio))
      sig = (w, h, thumb_x, self._dragging, self._hovered)
      if not force and sig == self._last_track_sig:
        return
      self._last_track_sig = sig

      self.track.delete("all")
      cy = h // 2
      y0, y1 = cy - 3, cy + 3
      self.track.create_rectangle(
          pad_x, y0, w - pad_x, y1, fill="#d4d4d4", outline="#bdbdbd", width=1
      )
      fill_color = "#005a9e" if self._dragging else "#0078d7"
      if thumb_x > pad_x:
        self.track.create_rectangle(
            pad_x, y0, thumb_x, y1, fill=fill_color, outline=""
        )
      r = 7 if (self._dragging or self._hovered) else 6
      self.track.create_oval(
          thumb_x - r,
          cy - r,
          thumb_x + r,
          cy + r,
          fill="#ffffff",
          outline=fill_color,
          width=2,
      )
    except tk.TclError:
      pass


class WebPConverterApp:

  def __init__(self, root: tk.Tk):
    self.root = root
    self.root.minsize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
    self.root.resizable(True, True)

    self._lang_code_to_label = dict(LANGUAGE_OPTIONS)
    self._lang_label_to_code = {lbl: code for code, lbl in LANGUAGE_OPTIONS}

    self.config_path = get_config_path()
    self.autosave_queue_path = get_autosave_queue_path()
    self.config = self._load_config()

    saved_lang = self.config.get("language")
    if isinstance(saved_lang, str) and saved_lang in self._lang_code_to_label:
      self.language = saved_lang
    else:
      self.language = detect_system_language()

    self._rebuild_preset_maps()
    self._rebuild_conflict_maps()
    self._rebuild_audio_maps()
    self.root.title(self.t("app_title", version=APP_VERSION))

    # 依語系統一整體程式介面與資訊視窗字型
    self.ui_font_family = resolve_ui_font_family(self.root, self.language)
    self.ui_font = (self.ui_font_family, 9)
    self._apply_unified_fonts()

    # 讀取已記憶的待轉檔清單寬度
    saved_q_w = self.config.get("queue_width", DEFAULT_QUEUE_WIDTH)
    try:
      self.saved_queue_width = max(140, min(800, int(saved_q_w)))
    except (TypeError, ValueError):
      self.saved_queue_width = DEFAULT_QUEUE_WIDTH

    # 讀取已記憶的轉檔與介面設定（首次執行時「和來源一樣」內定勾選）
    saved_fps = self.config.get("fps", 30)
    try:
      saved_fps_int = int(saved_fps)
      if saved_fps_int <= 0:
        saved_fps_int = 30
    except (TypeError, ValueError):
      saved_fps_int = 30
    self.saved_fps = str(saved_fps_int)
    self.auto_source_fps = bool(self.config.get("auto_source_fps", True))
    self.auto_crop = bool(self.config.get("auto_crop", False))

    saved_encoder = self.config.get("encoder", DEFAULT_ENCODER)
    if saved_encoder not in ENCODER_KEYS:
      saved_encoder = DEFAULT_ENCODER
    self.saved_encoder = saved_encoder
    self._available_hw_encoders: dict[str, dict[str, object]] = {}
    self._hw_probe_done = False
    self._hw_probe_after_id = None
    self._user_picked_encoder = False
    self.encoder_radios: dict[str, ttk.Radiobutton] = {}

    saved_preset = self.config.get("preset", DEFAULT_PRESET)
    if saved_preset not in self._preset_code_to_label:
      saved_preset = DEFAULT_PRESET
    self.saved_preset = saved_preset

    saved_conc = self.config.get("concurrency", DEFAULT_CONCURRENCY)
    try:
      saved_conc_int = max(1, min(4, int(saved_conc)))
    except (TypeError, ValueError):
      saved_conc_int = DEFAULT_CONCURRENCY
    self.saved_concurrency = saved_conc_int

    self.use_avg_bitrate = bool(self.config.get("use_avg_bitrate", False))
    saved_br = self.config.get("avg_bitrate_kbps", DEFAULT_AVG_BITRATE_KBPS)
    try:
      saved_br_int = int(saved_br)
      if not (1 <= saved_br_int <= MAX_AVG_BITRATE_KBPS):
        saved_br_int = DEFAULT_AVG_BITRATE_KBPS
    except (TypeError, ValueError):
      saved_br_int = DEFAULT_AVG_BITRATE_KBPS
    self.saved_avg_bitrate_kbps = str(saved_br_int)

    saved_audio_mode = self.config.get("audio_mode", DEFAULT_AUDIO_MODE)
    if saved_audio_mode not in self._audio_code_to_label:
      saved_audio_mode = DEFAULT_AUDIO_MODE
    self.saved_audio_mode = saved_audio_mode

    saved_audio_br = self.config.get(
        "audio_bitrate_kbps", DEFAULT_AUDIO_BITRATE_KBPS
    )
    try:
      saved_audio_br_int = int(saved_audio_br)
      if not (MIN_AUDIO_BITRATE_KBPS <= saved_audio_br_int <= MAX_AUDIO_BITRATE_KBPS):
        saved_audio_br_int = DEFAULT_AUDIO_BITRATE_KBPS
    except (TypeError, ValueError):
      saved_audio_br_int = DEFAULT_AUDIO_BITRATE_KBPS
    self.saved_audio_bitrate_kbps = str(saved_audio_br_int)

    saved_scale = self.config.get("scale_pct", 100)
    try:
      stepped_scale = int(round(float(saved_scale) / 10)) * 10
      self.scale_pct = max(10, min(200, stepped_scale))
    except (TypeError, ValueError):
      self.scale_pct = 100

    self.use_target_res = bool(self.config.get("use_target_res", False))
    saved_target_res = self.config.get("target_res", DEFAULT_TARGET_RESOLUTION)
    if saved_target_res not in TARGET_RESOLUTION_SPECS:
      saved_target_res = DEFAULT_TARGET_RESOLUTION
    self.saved_target_res = saved_target_res
    self.target_res_keep_aspect = bool(
        self.config.get("target_res_keep_aspect", True)
    )
    self.target_res_radios: dict[str, ttk.Radiobutton] = {}
    self._res_tip_window: tk.Toplevel | None = None
    self._res_tip_label: tk.Label | None = None
    self._res_tip_visible = False
    self._res_tip_size: tuple[int, int] = (0, 0)

    self.delete_after_convert = bool(
        self.config.get("delete_after_convert", False)
    )
    self.merge_delete_parts = bool(
        self.config.get("merge_delete_parts", False)
    )
    saved_conflict = self.config.get("conflict_policy", DEFAULT_CONFLICT_POLICY)
    if saved_conflict not in self._conflict_code_to_label:
      saved_conflict = DEFAULT_CONFLICT_POLICY
    self.saved_conflict_policy = saved_conflict
    self.enable_preview = bool(self.config.get("enable_preview", True))
    self._user_enable_preview = self.enable_preview
    self._preview_forced_off = False
    self.exact_preview_size = bool(
        self.config.get("exact_preview_size", False)
    )
    self.upscale_preview = bool(self.config.get("upscale_preview", False))
    if self.exact_preview_size and self.upscale_preview:
      self.upscale_preview = False

    # 固定套用前一次視窗大小與位置
    saved_geom = self.config.get("geometry")
    if isinstance(saved_geom, str) and saved_geom:
      try:
        self.root.geometry(saved_geom)
      except tk.TclError:
        self.root.geometry(DEFAULT_GEOMETRY)
    else:
      self.root.geometry(DEFAULT_GEOMETRY)

    self._closing = False
    self.is_running = False
    self.resume_event = threading.Event()
    self.resume_event.set()
    self.stop_event = threading.Event()
    self._priority_guard = WindowsPriorityGuard()

    # 動態批次佇列控制（支援多檔並行、轉檔中拖放追加與待轉檔重新排序）
    self._batch_lock = threading.Lock()
    self._batch_cond = threading.Condition(self._batch_lock)
    self._batch_tasks: deque[tuple[int, Path, float | None, list[int]]] = (
        deque()
    )
    self._batch_current_item_ids: set[int] = set()
    self._active_worker_count = 0
    self._mp_ctx = None
    self._mp_resume_event = None
    self._mp_stop_event = None
    self._mp_hw_init_lock = None
    self._mp_hw_last_init = None
    self._mp_pool: list[tuple] = []
    self._mp_pool_lock = threading.Lock()
    self._inline_progress_bars: dict[int, InlineQueueProgressBar] = {}
    self._inline_anim_after_id = None
    self._item_live_progress: dict[int, tuple[float, float | None]] = {}
    self._dirty_progress_ids: set[int] = set()
    self._progress_flush_scheduled = False
    self._batch_active = False
    self._batch_generation = 0
    self._batch_total = 0
    self._batch_started = 0
    self._batch_processed = 0
    self._batch_success_count = 0
    self._batch_skipped_count = 0
    self._batch_merged_count = 0
    self._batch_deleted_parts_count = 0
    self._reserved_output_paths: set[Path] = set()
    self._batch_source_paths: set[str] = set()
    self._batch_merge_groups: dict[int, dict] = {}
    self._batch_item_to_merge: dict[int, int] = {}
    # 整體進度（依像素工作量加權平滑推進）與剩餘時間估算狀態
    self._batch_scale_pct = 100
    self._batch_target_res: str | None = None
    self._batch_keep_aspect: bool = True
    self._batch_item_weights: dict[int, float] = {}
    self._batch_active_done_work: dict[int, float] = {}
    self._batch_encoded_work = 0.0
    self._batch_default_item_work = 1_000_000.0
    self._batch_start_ts: float | None = None
    self._batch_wall_start_ts: float | None = None
    self._batch_pause_started_ts: float | None = None
    self._batch_paused_total_sec = 0.0
    self._batch_wall_paused_sec = 0.0
    self._batch_last_elapsed_sec: float | None = None
    self._batch_work_samples: deque[tuple[float, float]] = deque()
    self._batch_ema_rate: float | None = None
    self._batch_last_eta_ts = 0.0
    self._batch_last_eta_sec: float | None = None
    self._overall_progress_pct = 0.0
    self._overall_progress_active = False
    self._eta_tick_after_id = None

    # 待轉檔清單狀態（以唯一 item_id 追蹤，與 Listbox 雙列配對同步：第 i 筆檔案對應列 2*i 與 2*i+1）
    self._scan_token = 0
    self._append_scan_count = 0
    self._next_queue_item_id = 0
    self.queue_item_ids: list[int] = []
    self.queue_files: list[Path] = []
    self.queue_display_names: list[str] = []
    self.queue_info_texts: list[str] = []
    self.queue_detected_fps: list[float | None] = []
    self.queue_frame_durations: list[list[int]] = []
    self.queue_meta_raw: list[tuple[int | None, int | None, int] | None] = []
    self.queue_media_extra: list[dict | None] = []
    self.queue_statuses: list[str] = []
    self._next_merge_group_id = 0
    self.merge_groups: dict[int, dict] = {}
    self._lb_rows: list[tuple[str, int]] = []
    self._file_to_lb_rows: list[tuple[int, int]] = []
    self._merge_to_lb_rows: dict[int, tuple[int, int]] = {}
    self._merge_overlays: dict[int, dict[str, tk.Widget]] = {}
    self._merge_badge_font_cache: tuple[str, object] | None = None
    self._merge_bracket_regions: list[tuple[int, int, int, int, int]] = []
    self._merge_hover_group_id: int | None = None
    self._dir_display_state: tuple[str, dict] | None = None
    self._syncing_listbox_sel = False
    self._prev_lb_sel: set[int] = set()
    self._selection_anchor_file_idx: int | None = None

    # 清單內滑鼠拖拉重新排序狀態（僅於主執行緒操作）
    self._drag_pending = False
    self._drag_active = False
    self._drag_blocked_locked = False
    self._drag_was_selected = False
    self._drag_clicked_file_idx: int | None = None
    self._drag_start_y = 0
    self._drag_last_x = 0
    self._drag_last_y = 0
    self._drag_moving_ids: list[int] = []
    self._drag_had_locked = False
    self._drag_target_slot: int | None = None
    self._drag_target_gid: int | None = None
    self._drag_action: str = "normal"
    self._drag_highlight_gid: int | None = None
    self._drag_highlight_valid: bool = True
    self._drag_autoscroll_id = None
    self._drag_autoscroll_delay = 0

    # 清單滑鼠懸停浮動路徑列狀態（延遲 0.5 秒顯示並跟隨游標）
    self._hover_tip_window: tk.Toplevel | None = None
    self._hover_tip_label: tk.Label | None = None
    self._hover_tip_after_id = None
    self._hover_tip_item_id: int | None = None
    self._hover_tip_visible = False
    self._hover_tip_cursor: tuple[int, int] = (0, 0)
    self._hover_tip_wait_origin: tuple[int, int] = (0, 0)
    self._hover_tip_size: tuple[int, int] = (0, 0)
    self._last_queue_yscroll: tuple[str, str] | None = None

    # 即時單幀預覽信箱（專用背景縮放執行緒非同步處理，編碼執行緒零阻塞）
    self.preview_lock = threading.Lock()
    self._preview_prep_cond = threading.Condition(self.preview_lock)
    self._preview_prep_stop = False
    self._preview_raw_slot: (
        tuple[int, Image.Image, int, int, tuple[int, int] | None] | None
    ) = None
    self._preview_owner_item_id: int | None = None
    self._preview_session_id = 0
    self._next_frame_id = 0
    self._latest_preview_frame: (
        tuple[
            int,
            Image.Image | None,
            Image.Image | None,
            bytes | None,
            tuple[int, int],
            int,
            int,
            tuple[int, int] | None,
        ]
        | None
    ) = None
    self._latest_conv_fps_val: float | None = None
    self._latest_conv_fps_label: str | None = None
    self.preview_canvas_size: tuple[int, int] = (400, 400)

    self.preview_active = False
    self._preview_mode = "none"  # "none" | "conversion" | "selection"
    self._sel_preview_lock = threading.Lock()
    self._sel_preview_cond = threading.Condition(self._sel_preview_lock)
    self._sel_preview_token = 0
    self._sel_preview_ids: tuple[int, ...] = ()
    self._sel_preview_playlist: list[
        tuple[int, Path, str, list[int], float | None]
    ] = []
    self._sel_preview_current_id: int | None = None
    self._sel_preview_fallback_fps: int = saved_fps_int
    self._sel_preview_auto_fps: bool = self.auto_source_fps
    self._sel_preview_speed_ver: int = 0
    self._sel_preview_paused: bool = False
    self._sel_preview_dragging: bool = False
    self._sel_preview_seek_target: float | None = None
    self._sel_preview_seek_ver: int = 0
    self._sel_preview_video_dur: float | None = None
    self._sel_preview_video_fps: float = float(saved_fps_int)
    self._sel_preview_last_rel_sec: float = 0.0
    self._video_timeline_visible: bool = False
    self.preview_fps_label = f"{saved_fps_int} FPS"
    self._preview_fps_is_static = False
    self._preview_fps_is_loading_short = False
    self._preview_fps_spec: tuple[str, bool, int] | None = None
    self.preview_filename = ""
    self.preview_target_size: tuple[int, int] | None = None
    self._sel_preview_src_size: tuple[int, int] | None = None
    self.last_resized_size: tuple[int, int] | None = None
    self.preview_after_id = None

    # 僅限主執行緒操作之目前顯示影格與 PhotoImage / 原生繪圖表面參考
    self._gdi_surface: Win32PreviewSurface | None = None
    self._gdi_enabled = False
    self._last_preview_backend = "Tkinter"
    self.current_frame_entry: (
        tuple[
            int,
            Image.Image | None,
            Image.Image | None,
            bytes | None,
            tuple[int, int],
            int,
            int,
            tuple[int, int] | None,
        ]
        | None
    ) = None
    self.current_photo: ImageTk.PhotoImage | None = None
    self._displayed_frame_id: int | None = None
    self._displayed_render_key: tuple[int, int, bool] | None = None
    self._last_display_img_size: tuple[int, int] | None = None
    self._last_canvas_size: tuple[int, int] = (0, 0)
    self._resizing_preview = False
    self._last_resize_draw_ts = 0.0
    self._resize_fast_after_id = None
    self._resize_hq_after_id = None
    self._resize_info_after_id = None
    self._preview_status_key = "preview_idle"
    self.preview_status_text = self.t("preview_idle")
    self._last_preview_info_text = " \n "

    self._build_ui()
    self.root.bind_all("<Button-1>", self._on_global_click, add="+")
    self.root.bind_all("<Control-a>", self._on_global_select_all)
    self.root.bind_all("<Control-A>", self._on_global_select_all)
    def _on_root_deactivate(e):
      if e.widget is self.root:
        self._hide_queue_hover_tip()
        self._hide_res_option_tip()
        if self._drag_active or self._drag_pending:
          self._cancel_queue_drag()

    self.root.bind("<FocusOut>", _on_root_deactivate, add="+")
    self.root.bind("<Unmap>", _on_root_deactivate, add="+")
    self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # 於 Windows 優先啟用原生 Direct2D GPU 預覽，失敗自動回退 Win32 GDI（零額外套件）
    self._gdi_surface = Win32PreviewSurface(self.preview_canvas)
    self._gdi_enabled = bool(self._gdi_surface.enabled)
    self._sync_preview_backend_badge()

    # 啟用 Windows 拖放檔案與資料夾（同步轉發視窗縮放開始／結束訊號給 GDI 預覽）
    self._drop_helper = WindowsDropHelper(
        self.root,
        self.on_files_dropped,
        on_sizemove_change=(
            self._gdi_surface.set_sizemove if self._gdi_enabled else None
        ),
    )

    # 啟動背景預覽縮放工作執行緒（將預覽縮放移出編碼熱迴圈）
    threading.Thread(target=self._preview_prep_worker, daemon=True).start()

    # 啟動時若有前次自動存檔之未完成清單，自動載入（不重新讀取檔案資訊，僅檢查存在）
    self._try_autoload_queue()

    # 待主視窗顯示並完成初始化後再啟動硬體編碼偵測，避免啟動視窗等待過久
    self._hw_probe_after_id = self.root.after(200, self._start_hw_encoder_probe)

  def t(self, key: str, **kwargs) -> str:
    return tr(self.language, key, **kwargs)

  def _safe_ui_after(self, delay_ms: int, func):
    """安全排程主執行緒回呼，避免視窗關閉瞬間背景執行緒呼叫 root.after 拋出例外"""
    if getattr(self, "_closing", False):
      return None
    try:
      return self.root.after(delay_ms, func)
    except (RuntimeError, tk.TclError):
      return None

  def _preview_frame_title(self) -> str:
    base = self.t("frame_preview")
    if self._gdi_enabled and self._gdi_surface is not None:
      return f"{base} [{self._gdi_surface.backend}]"
    return base

  def _sync_preview_backend_badge(self):
    backend = (
        self._gdi_surface.backend
        if (self._gdi_enabled and self._gdi_surface is not None)
        else "Tkinter"
    )
    if backend != self._last_preview_backend:
      self._last_preview_backend = backend
      try:
        self.right_frame.configure(text=self._preview_frame_title())
      except tk.TclError:
        pass

  def _rebuild_preset_maps(self):
    self._preset_code_to_label = {
        code: self.t(f"preset_{code}") for code in PRESET_KEYS
    }
    self._preset_label_to_code = {
        lbl: code for code, lbl in self._preset_code_to_label.items()
    }

  def _rebuild_conflict_maps(self):
    self._conflict_code_to_label = {
        code: self.t(f"conflict_{code}") for code in CONFLICT_KEYS
    }
    self._conflict_label_to_code = {
        lbl: code for code, lbl in self._conflict_code_to_label.items()
    }

  def _rebuild_audio_maps(self):
    self._audio_code_to_label = {
        code: self.t(f"audio_{code}") for code in AUDIO_MODE_KEYS
    }
    self._audio_label_to_code = {
        lbl: code for code, lbl in self._audio_code_to_label.items()
    }

  def _has_audio_in_queue(self) -> bool:
    """檢查清單是否含音訊影片（清單為空時回傳 True 讓使用者可先預設；純動圖或全無聲時回傳 False 反灰）"""
    if not self.queue_files:
      return True
    extras = getattr(self, "queue_media_extra", [])
    for idx, p in enumerate(self.queue_files):
      ex = extras[idx] if idx < len(extras) else None
      if isinstance(ex, dict):
        if ex.get("has_audio"):
          return True
      elif is_video_media_path(p):
        return True
    return False

  def _update_audio_controls_state(self):
    """依轉檔狀態、清單是否有音訊及音訊模式，即時切換音訊下拉選單與音訊 kbps 輸入框的啟用／反灰"""
    if not hasattr(self, "combo_audio_mode"):
      return
    try:
      if self.is_running or not self._has_audio_in_queue():
        self.combo_audio_mode.configure(state="disabled")
        self.entry_audio_bitrate.configure(state="disabled")
        return

      self.combo_audio_mode.configure(state="readonly")
      mode_code = self._audio_label_to_code.get(
          self.audio_mode_var.get(), DEFAULT_AUDIO_MODE
      )
      br_state = "normal" if mode_code == "aac" else "disabled"
      self.entry_audio_bitrate.configure(state=br_state)
    except tk.TclError:
      pass

  def on_audio_mode_change(self, _event=None):
    mode_code = self._audio_label_to_code.get(
        self.audio_mode_var.get(), DEFAULT_AUDIO_MODE
    )
    self.saved_audio_mode = mode_code
    self._update_audio_controls_state()

  def _format_queue_name_row(self, status: str, display_name: str) -> str:
    prefix = QUEUE_STATUS_STYLE.get(status, ("", "", "#666666"))[0]
    if status == "skipped":
      return f"{prefix}{self.t('status_skipped_tag')}{display_name}"
    return f"{prefix}{display_name}"

  def _set_dir_virtual_text(self, key: str, **kwargs):
    self._dir_display_state = (key, kwargs)
    self.dir_var.set(self.t(key, **kwargs))

  def _set_dir_real_text(self, value: str):
    self._dir_display_state = None
    self.dir_var.set(value)

  def _set_preview_status(self, key: str):
    self._preview_status_key = key
    self.preview_status_text = self.t(key)

  def on_language_change(self, _event=None):
    new_lang = self._lang_label_to_code.get(
        self.lang_var.get(), DEFAULT_LANGUAGE
    )
    if new_lang == self.language:
      return
    self.language = new_lang
    self._apply_language()
    self._save_config()

  def _apply_language(self):
    """即時套用新語系至所有介面元件、字型、清單與預覽狀態列"""
    cur_preset_code = self._preset_label_to_code.get(
        self.preset_var.get(), self.saved_preset
    )
    cur_conflict_code = self._conflict_label_to_code.get(
        self.conflict_var.get(), self.saved_conflict_policy
    )
    cur_audio_code = self._audio_label_to_code.get(
        self.audio_mode_var.get(), self.saved_audio_mode
    )
    self._rebuild_preset_maps()
    self._rebuild_conflict_maps()
    self._rebuild_audio_maps()

    # 依語系切換統一字型
    self.ui_font_family = resolve_ui_font_family(self.root, self.language)
    self.ui_font = (self.ui_font_family, 9)
    self._apply_unified_fonts()

    try:
      self.root.title(self.t("app_title", version=APP_VERSION))

      lbl_w = 13 if self.language in ("en", "ja") else 10
      self.lbl_target_path.configure(
          text=self.t("lbl_target_path"), width=lbl_w
      )
      self.btn_browse.configure(text=self.t("btn_browse"))
      self.lbl_output_fps.configure(
          text=self.t("lbl_output_fps"), width=lbl_w
      )
      self.chk_auto_fps.configure(text=self.t("chk_same_fps"))
      self.chk_auto_crop.configure(text=self.t("chk_auto_crop"))
      self.btn_stop.configure(text=self.t("btn_stop"))

      if self.is_running:
        pause_key = "btn_pause" if self.resume_event.is_set() else "btn_resume"
        self.btn_start_pause.configure(text=self.t(pause_key))
      else:
        self.btn_start_pause.configure(text=self.t("btn_start"))

      self.lbl_encoder.configure(text=self.t("lbl_encoder"), width=lbl_w)
      self.lbl_preset.configure(text=self.t("lbl_preset"), width=lbl_w)
      self.combo_preset.configure(
          values=[self._preset_code_to_label[c] for c in PRESET_KEYS]
      )
      self.preset_var.set(
          self._preset_code_to_label.get(
              cur_preset_code, self._preset_code_to_label[DEFAULT_PRESET]
          )
      )
      self.lbl_concurrency.configure(text=self.t("lbl_concurrency"))
      self.chk_avg_bitrate.configure(text=self.t("chk_avg_bitrate"))
      self.lbl_audio.configure(text=self.t("lbl_audio"))
      self.combo_audio_mode.configure(
          values=[self._audio_code_to_label[c] for c in AUDIO_MODE_KEYS]
      )
      self.audio_mode_var.set(
          self._audio_code_to_label.get(
              cur_audio_code, self._audio_code_to_label[DEFAULT_AUDIO_MODE]
          )
      )
      self._update_audio_controls_state()

      self.rb_scale.configure(text=self.t("lbl_scale"))
      self.scale_slider.configure(font=(self.ui_font_family, 7))
      self.lbl_target_res.configure(
          text=self.t("chk_target_res"), width=lbl_w
      )
      self.chk_keep_aspect.configure(text=self.t("chk_keep_aspect"))
      if self._res_tip_label is not None:
        self._res_tip_label.configure(font=self.ui_font)
      self.chk_delete.configure(text=self.t("chk_delete"))
      self.lbl_conflict.configure(text=self.t("lbl_conflict"))
      self.combo_conflict.configure(
          values=[self._conflict_code_to_label[c] for c in CONFLICT_KEYS]
      )
      self.conflict_var.set(
          self._conflict_code_to_label.get(
              cur_conflict_code,
              self._conflict_code_to_label[DEFAULT_CONFLICT_POLICY],
          )
      )
      self.chk_preview.configure(text=self.t("chk_preview"))
      self.lbl_language.configure(text=self.t("lbl_language"))
      self.chk_exact_preview.configure(text=self.t("chk_exact_preview"))
      self.chk_upscale_preview.configure(text=self.t("chk_upscale_preview"))

      self.lbl_overall_prog.configure(
          text=self.t("lbl_overall_prog"), width=lbl_w
      )
      self.progress.set_font_family(self.ui_font_family)
      if self._overall_progress_active:
        self._apply_overall_progress_ui(
            self._overall_progress_pct, self._batch_last_eta_sec, active=True
        )
      elif self._batch_last_elapsed_sec is not None:
        self._finish_overall_progress_ui(
            completed=True, elapsed_sec=self._batch_last_elapsed_sec
        )
      init_txt = self.t("prog_initializing")
      for bar in self._inline_progress_bars.values():
        bar.set_font_family(self.ui_font_family)
        bar.set_init_text(init_txt)
      self.log_box.configure(font=self.ui_font)

      self.right_frame.configure(text=self._preview_frame_title())
      self.btn_save_queue.configure(text=self.t("btn_save_queue"))
      self.btn_load_queue.configure(text=self.t("btn_load_queue"))
      self.btn_clear_done.configure(text=self.t("btn_clear_done"))
      self.btn_remove_selected.configure(text=self.t("btn_remove_selected"))
      self._update_merge_btn_state()
      self.queue_listbox.configure(font=self.ui_font)
      self.queue_context_menu.configure(font=self.ui_font)
      if self._hover_tip_label is not None:
        self._hover_tip_label.configure(font=self.ui_font)
      if hasattr(self, "video_timeline_bar"):
        self.video_timeline_bar.set_font_family(self.ui_font_family)
      self.preview_canvas.itemconfigure(
          self._canvas_text_id, font=(self.ui_font_family, 10)
      )

      # 若目標路徑欄位顯示的是狀態摘要文字，同步更新語系
      if self._dir_display_state is not None:
        d_key, d_kw = self._dir_display_state
        self.dir_var.set(self.t(d_key, **d_kw))

      # 重新套用清單第二列檔案資訊語系（純記憶體重組，不重讀磁碟）
      if self.queue_files:
        sel_ids = {
            self.queue_item_ids[i] for i in self._get_selected_file_indices()
        }
        for i in range(len(self.queue_files)):
          meta = self.queue_meta_raw[i]
          if meta is not None:
            w, h, fsize = meta
            ex = (
                self.queue_media_extra[i]
                if i < len(self.queue_media_extra)
                else None
            )
            new_info, _ = format_webp_info_line(
                w,
                h,
                fsize,
                self.queue_frame_durations[i],
                lang=self.language,
                media_extra=ex,
            )
            self.queue_info_texts[i] = new_info
        self._rebuild_queue_listbox(select_item_ids=sel_ids)
      else:
        self._update_queue_header()
      self._redraw_merge_brackets()

      # 同步更新預覽畫布提示文字與下方資訊列
      self.preview_status_text = self.t(self._preview_status_key)
      if self._preview_mode == "selection":
        if self._preview_fps_is_static:
          self.preview_fps_label = self.t("meta_static")
        elif self._preview_fps_is_loading_short:
          self.preview_fps_label = self.t("preview_short")
        elif self._preview_fps_spec is not None:
          base_lbl, is_cap, cap_val = self._preview_fps_spec
          self.preview_fps_label = (
              self.t("preview_fps_capped", fps=base_lbl, cap=cap_val)
              if is_cap
              else base_lbl
          )

      self._redraw_canvas(force=True)
      self._refresh_preview_info_label()
    except tk.TclError:
      pass

  def _apply_unified_fonts(self):
    """套用統一字型至 Tk 預設字型群組與所有 ttk 元件"""
    for font_name in (
        "TkDefaultFont",
        "TkTextFont",
        "TkFixedFont",
        "TkMenuFont",
        "TkHeadingFont",
        "TkCaptionFont",
    ):
      try:
        tkfont.nametofont(font_name).configure(
            family=self.ui_font_family, size=9
        )
      except tk.TclError:
        pass

    try:
      style = ttk.Style(self.root)
      style.configure(".", font=self.ui_font)
      style.configure("TLabelframe.Label", font=self.ui_font)
      style.configure(
          "Action.TButton",
          font=(self.ui_font_family, 11, "bold"),
          padding=(12, 8),
      )
      self.root.option_add("*Font", self.ui_font)
      self.root.option_add("*TCombobox*Listbox.font", self.ui_font)
    except tk.TclError:
      pass

  def _load_config(self) -> dict:
    try:
      if self.config_path.exists():
        with open(self.config_path, "r", encoding="utf-8") as f:
          data = json.load(f)
          if isinstance(data, dict):
            return data
    except Exception:
      pass
    return {}

  def _save_config(self):
    try:
      # 僅在視窗非最小化狀態時更新幾何位置與清單寬度
      geom = self.config.get("geometry", DEFAULT_GEOMETRY)
      queue_width = self.saved_queue_width
      if self.root.state() != "iconic":
        geom = self.root.geometry()
        w = self.queue_frame.winfo_width()
        if w >= 140:
          queue_width = w

      # 驗證並儲存 FPS
      try:
        fps_val = int(self.fps_var.get().strip())
        if fps_val <= 0:
          fps_val = int(self.saved_fps)
      except ValueError:
        fps_val = int(self.saved_fps)

      preset_code = self._preset_label_to_code.get(
          self.preset_var.get(), DEFAULT_PRESET
      )
      conflict_code = self._conflict_label_to_code.get(
          self.conflict_var.get(), DEFAULT_CONFLICT_POLICY
      )
      try:
        conc_val = max(1, min(4, int(self.concurrency_var.get().strip())))
      except ValueError:
        conc_val = self.saved_concurrency

      try:
        br_val = int(self.avg_bitrate_var.get().strip())
        if not (1 <= br_val <= MAX_AVG_BITRATE_KBPS):
          br_val = int(self.saved_avg_bitrate_kbps)
      except ValueError:
        br_val = int(self.saved_avg_bitrate_kbps)

      audio_mode_code = self._audio_label_to_code.get(
          self.audio_mode_var.get(), DEFAULT_AUDIO_MODE
      )
      try:
        audio_br_val = int(self.audio_bitrate_var.get().strip())
        if not (MIN_AUDIO_BITRATE_KBPS <= audio_br_val <= MAX_AUDIO_BITRATE_KBPS):
          audio_br_val = int(self.saved_audio_bitrate_kbps)
      except ValueError:
        audio_br_val = int(self.saved_audio_bitrate_kbps)

      encoder_val = (
          self.encoder_var.get()
          if (self._hw_probe_done or self._user_picked_encoder)
          else self.saved_encoder
      )
      if encoder_val not in ENCODER_KEYS:
        encoder_val = DEFAULT_ENCODER

      data = {
          "language": self.language,
          "geometry": geom,
          "queue_width": queue_width,
          "fps": fps_val,
          "auto_source_fps": bool(self.auto_fps_var.get()),
          "auto_crop": bool(self.auto_crop_var.get()),
          "encoder": encoder_val,
          "preset": preset_code,
          "concurrency": conc_val,
          "use_avg_bitrate": bool(self.use_avg_bitrate_var.get()),
          "avg_bitrate_kbps": br_val,
          "audio_mode": audio_mode_code,
          "audio_bitrate_kbps": audio_br_val,
          "conflict_policy": conflict_code,
          "scale_pct": int(self.scale_pct),
          "use_target_res": self.size_mode_var.get() in TARGET_RESOLUTION_SPECS,
          "target_res": (
              self.size_mode_var.get()
              if self.size_mode_var.get() in TARGET_RESOLUTION_SPECS
              else self.saved_target_res
          ),
          "target_res_keep_aspect": bool(self.keep_aspect_var.get()),
          "delete_after_convert": bool(self.delete_var.get()),
          "merge_delete_parts": bool(self.merge_delete_parts),
          "enable_preview": bool(
              self._user_enable_preview
              if self._preview_forced_off
              else self.preview_var.get()
          ),
          "exact_preview_size": bool(self.exact_preview_var.get()),
          "upscale_preview": bool(self.upscale_preview_var.get()),
      }
      with open(self.config_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
      pass

  def on_close(self):
    self._closing = True
    self._save_config()
    self._autosave_unfinished_queue()
    self._stop_selection_preview(clear_canvas=False)
    self._cancel_preview_timer()
    self._cancel_eta_tick()
    if self._hw_probe_after_id is not None:
      try:
        self.root.after_cancel(self._hw_probe_after_id)
      except tk.TclError:
        pass
      self._hw_probe_after_id = None
    self._destroy_queue_hover_tip()
    self._destroy_res_option_tip()
    self._cancel_queue_drag()
    self._clear_all_inline_progress_bars()
    self._clear_all_merge_overlays()
    if hasattr(self, "_gdi_surface") and self._gdi_surface is not None:
      self._gdi_surface.cleanup()
    if hasattr(self, "_drop_helper") and self._drop_helper is not None:
      self._drop_helper.cleanup()
    self.stop_event.set()
    self.resume_event.set()
    if self._mp_stop_event is not None:
      try:
        self._mp_stop_event.set()
      except Exception:
        pass
    if self._mp_resume_event is not None:
      try:
        self._mp_resume_event.set()
      except Exception:
        pass
    self._shutdown_mp_pool(timeout=1.5)
    if hasattr(self, "_priority_guard") and self._priority_guard is not None:
      self._priority_guard.leave_conversion()
    with self.preview_lock:
      self._preview_prep_stop = True
      self._preview_raw_slot = None
      self._preview_prep_cond.notify_all()
    with self._batch_lock:
      self._batch_active = False
      self._batch_current_item_ids.clear()
      self._batch_tasks.clear()
      self._batch_cond.notify_all()
    self.root.destroy()

  def _build_ui(self):
    # 主容器採用 grid：左欄固定寬度，中欄（待轉檔清單）與右欄（預覽）放入 PanedWindow 可拖拉調整寬度
    main_frame = ttk.Frame(self.root, padding=10)
    main_frame.pack(fill="both", expand=True)

    main_frame.rowconfigure(0, weight=1)
    main_frame.columnconfigure(0, weight=0, minsize=540)  # 左欄：操作介面與紀錄
    main_frame.columnconfigure(1, weight=1, minsize=440)  # 中右區：待轉檔清單 + 預覽（可拖拉分隔線）

    left_frame = ttk.Frame(main_frame)
    left_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

    self.right_paned = tk.PanedWindow(
        main_frame,
        orient="horizontal",
        sashwidth=6,
        sashpad=2,
        bd=0,
        relief="flat",
    )
    self.right_paned.grid(row=0, column=1, sticky="nsew")
    self.right_paned.bind(
        "<ButtonRelease-1>", self._on_sash_release, add="+"
    )

    self.queue_frame = ttk.LabelFrame(
        self.right_paned,
        text=self.t("frame_queue_count", total=0, suffix=""),
        padding=6,
    )
    self.right_frame = ttk.LabelFrame(
        self.right_paned, text=self.t("frame_preview"), padding=8
    )
    right_frame = self.right_frame

    self.right_paned.add(
        self.queue_frame,
        minsize=140,
        width=self.saved_queue_width,
        stretch="never",
    )
    self.right_paned.add(right_frame, minsize=200, stretch="always")

    lbl_w = 13 if self.language in ("en", "ja") else 10

    # ================= 左側：控制與紀錄 =================
    # --- 目標資料夾設定（預設空白，支援拖放檔案與資料夾） ---
    frame_dir = ttk.Frame(left_frame)
    frame_dir.pack(fill="x", pady=(0, 6))

    self.lbl_target_path = ttk.Label(
        frame_dir, text=self.t("lbl_target_path"), width=lbl_w
    )
    self.lbl_target_path.pack(side="left")
    self.dir_var = tk.StringVar(value="")
    self.entry_dir = ttk.Entry(frame_dir, textvariable=self.dir_var)
    self.entry_dir.pack(side="left", fill="x", expand=True, padx=(0, 6))
    self.entry_dir.bind("<Return>", lambda _e: self._on_dir_entry_commit())
    self.entry_dir.bind("<FocusOut>", lambda _e: self._on_dir_entry_commit())

    self.btn_browse = ttk.Button(
        frame_dir, text=self.t("btn_browse"), command=self.browse_folder
    )
    self.btn_browse.pack(side="left")

    # --- FPS 設定 ---
    frame_ctrl = ttk.Frame(left_frame)
    frame_ctrl.pack(fill="x", pady=(2, 4))

    self.lbl_output_fps = ttk.Label(
        frame_ctrl, text=self.t("lbl_output_fps"), width=lbl_w
    )
    self.lbl_output_fps.pack(side="left")
    self.fps_var = tk.StringVar(value=self.saved_fps)
    self.fps_var.trace_add("write", self._on_fps_var_change)
    self.entry_fps = ttk.Entry(
        frame_ctrl,
        textvariable=self.fps_var,
        width=8,
    )
    self.entry_fps.pack(side="left")

    self.auto_fps_var = tk.BooleanVar(value=self.auto_source_fps)
    self.chk_auto_fps = ttk.Checkbutton(
        frame_ctrl,
        text=self.t("chk_same_fps"),
        variable=self.auto_fps_var,
        command=self.on_toggle_auto_fps,
    )
    self.chk_auto_fps.pack(side="left", padx=(10, 10))

    self.auto_crop_var = tk.BooleanVar(value=self.auto_crop)
    self.chk_auto_crop = ttk.Checkbutton(
        frame_ctrl,
        text=self.t("chk_auto_crop"),
        variable=self.auto_crop_var,
        command=self.on_toggle_auto_crop,
    )
    self.chk_auto_crop.pack(side="right")
    self.chk_auto_crop.bind(
        "<Enter>",
        lambda e: self._show_res_option_tip(self.t("tip_auto_crop"), e),
        add="+",
    )
    self.chk_auto_crop.bind(
        "<Motion>",
        lambda e: self._move_res_option_tip(self.t("tip_auto_crop"), e),
        add="+",
    )
    self.chk_auto_crop.bind(
        "<Leave>", lambda _e: self._hide_res_option_tip(), add="+"
    )
    self.chk_auto_crop.bind(
        "<ButtonPress-1>", lambda _e: self._hide_res_option_tip(), add="+"
    )

    # --- 編碼器選擇（CPU + 自動偵測可用硬體加速，不可用項目反灰不可選） ---
    frame_hw = ttk.Frame(left_frame)
    frame_hw.pack(fill="x", pady=(2, 2))

    self.lbl_encoder = ttk.Label(
        frame_hw, text=self.t("lbl_encoder"), width=lbl_w
    )
    self.lbl_encoder.pack(side="left")

    self.encoder_var = tk.StringVar(value=DEFAULT_ENCODER)
    self.encoder_radios = {}
    for enc_key in ENCODER_KEYS:
      rb = ttk.Radiobutton(
          frame_hw,
          text=str(ENCODER_SPECS[enc_key]["label"]),
          value=enc_key,
          variable=self.encoder_var,
          command=self.on_select_encoder,
          state="normal" if enc_key == "cpu" else "disabled",
      )
      rb.pack(side="left", padx=(0, 10))
      self.encoder_radios[enc_key] = rb

    # --- 編碼速度 Preset 與同時轉檔數設定 ---
    frame_enc = ttk.Frame(left_frame)
    frame_enc.pack(fill="x", pady=4)

    self.lbl_preset = ttk.Label(
        frame_enc, text=self.t("lbl_preset"), width=lbl_w
    )
    self.lbl_preset.pack(side="left")
    self.preset_var = tk.StringVar(
        value=self._preset_code_to_label[self.saved_preset]
    )
    self.combo_preset = ttk.Combobox(
        frame_enc,
        textvariable=self.preset_var,
        values=[self._preset_code_to_label[c] for c in PRESET_KEYS],
        state="readonly",
        width=20,
    )
    self.combo_preset.pack(side="left")

    self.concurrency_var = tk.StringVar(value=str(self.saved_concurrency))
    self.combo_concurrency = ttk.Combobox(
        frame_enc,
        textvariable=self.concurrency_var,
        values=CONCURRENCY_OPTIONS,
        state="readonly",
        width=4,
    )
    self.combo_concurrency.pack(side="right")

    self.lbl_concurrency = ttk.Label(
        frame_enc, text=self.t("lbl_concurrency")
    )
    self.lbl_concurrency.pack(side="right", padx=(10, 4))

    # --- 平均 bitrate 設定（勾選時套用 1:1.8:3.6 之 -b:v / -maxrate / -bufsize，單位 k） ---
    frame_bitrate = ttk.Frame(left_frame)
    frame_bitrate.pack(fill="x", pady=(2, 4))

    self.use_avg_bitrate_var = tk.BooleanVar(value=self.use_avg_bitrate)
    self.chk_avg_bitrate = ttk.Checkbutton(
        frame_bitrate,
        text=self.t("chk_avg_bitrate"),
        variable=self.use_avg_bitrate_var,
        command=self.on_toggle_avg_bitrate,
    )
    self.chk_avg_bitrate.pack(side="left")

    self.avg_bitrate_var = tk.StringVar(value=self.saved_avg_bitrate_kbps)
    self.entry_avg_bitrate = ttk.Entry(
        frame_bitrate,
        textvariable=self.avg_bitrate_var,
        width=9,
        state="normal" if self.use_avg_bitrate else "disabled",
    )
    self.entry_avg_bitrate.pack(side="left", padx=(8, 4))

    self.lbl_bitrate_unit = ttk.Label(frame_bitrate, text="k")
    self.lbl_bitrate_unit.pack(side="left")

    # 音訊模式與音訊 kbps 設定（常駐於同列右側；無音訊清單時自動反灰，僅轉碼 AAC 時啟用 kbps）
    self.lbl_audio_unit = ttk.Label(frame_bitrate, text="kbps")
    self.lbl_audio_unit.pack(side="right")

    self.audio_bitrate_var = tk.StringVar(value=self.saved_audio_bitrate_kbps)
    self.entry_audio_bitrate = ttk.Entry(
        frame_bitrate,
        textvariable=self.audio_bitrate_var,
        width=5,
        state="normal" if self.saved_audio_mode == "aac" else "disabled",
    )
    self.entry_audio_bitrate.pack(side="right", padx=(4, 2))

    self.audio_mode_var = tk.StringVar(
        value=self._audio_code_to_label[self.saved_audio_mode]
    )
    self.combo_audio_mode = ttk.Combobox(
        frame_bitrate,
        textvariable=self.audio_mode_var,
        values=[self._audio_code_to_label[c] for c in AUDIO_MODE_KEYS],
        state="readonly",
        width=13,
    )
    self.combo_audio_mode.pack(side="right")
    self.combo_audio_mode.bind(
        "<<ComboboxSelected>>", self.on_audio_mode_change
    )

    self.lbl_audio = ttk.Label(frame_bitrate, text=self.t("lbl_audio"))
    self.lbl_audio.pack(side="right", padx=(10, 4))

    # --- 輸出尺寸模式（單選互斥：輸出比例 或 目標解析度 4K/2K/1080P/720P/480P） ---
    self.size_mode_var = tk.StringVar(
        value=self.saved_target_res if self.use_target_res else "scale"
    )

    frame_scale = ttk.Frame(left_frame)
    frame_scale.pack(fill="x", pady=(2, 6))

    self.rb_scale = ttk.Radiobutton(
        frame_scale,
        text=self.t("lbl_scale"),
        value="scale",
        variable=self.size_mode_var,
        command=self.on_select_size_mode,
    )
    self.rb_scale.pack(side="left", anchor="n", pady=(4, 0), padx=(0, 4))
    self.scale_slider = tk.Scale(
        frame_scale,
        from_=10,
        to=200,
        resolution=10,
        tickinterval=10,
        orient="horizontal",
        showvalue=False,
        sliderlength=16,
        highlightthickness=0,
        bd=1,
        font=(self.ui_font_family, 7),
        command=self._on_scale_change,
    )
    self._scale_default_fg = self.scale_slider.cget("fg")
    self.scale_slider.set(self.scale_pct)
    self.scale_slider.pack(side="left", fill="x", expand=True, padx=(0, 8))

    self.scale_label_var = tk.StringVar(value=f"{self.scale_pct}%")
    self.lbl_scale_pct = ttk.Label(
        frame_scale, textvariable=self.scale_label_var, width=6, anchor="e"
    )
    self.lbl_scale_pct.pack(side="left", anchor="n", pady=(4, 0))

    # --- 目標解析度選項（4K / 2K / 1080P / 720P / 480P + 右側「維持原檔比例」勾選項） ---
    frame_target_res = ttk.Frame(left_frame)
    frame_target_res.pack(fill="x", pady=(0, 6))

    self.lbl_target_res = ttk.Label(
        frame_target_res, text=self.t("chk_target_res"), width=lbl_w
    )
    self.lbl_target_res.pack(side="left")

    self.target_res_radios = {}
    for res_key in TARGET_RESOLUTION_KEYS:
      res_label, res_w, res_h = TARGET_RESOLUTION_SPECS[res_key]
      rb = ttk.Radiobutton(
          frame_target_res,
          text=res_label,
          value=res_key,
          variable=self.size_mode_var,
          command=self.on_select_size_mode,
      )
      rb.pack(side="left", padx=(4, 0))
      tip_text = f"{res_w}x{res_h} / {res_h}x{res_w}"
      rb.bind(
          "<Enter>",
          lambda e, txt=tip_text: self._show_res_option_tip(txt, e),
          add="+",
      )
      rb.bind(
          "<Motion>",
          lambda e, txt=tip_text: self._move_res_option_tip(txt, e),
          add="+",
      )
      rb.bind("<Leave>", lambda _e: self._hide_res_option_tip(), add="+")
      rb.bind(
          "<ButtonPress-1>", lambda _e: self._hide_res_option_tip(), add="+"
      )
      self.target_res_radios[res_key] = rb

    self.keep_aspect_var = tk.BooleanVar(value=self.target_res_keep_aspect)
    self.chk_keep_aspect = ttk.Checkbutton(
        frame_target_res,
        text=self.t("chk_keep_aspect"),
        variable=self.keep_aspect_var,
        command=self.on_toggle_keep_aspect,
    )
    self.chk_keep_aspect.pack(side="right")
    self._update_size_controls_state()

    # --- 一般選項（完成後刪除原檔 + 目標檔已存在處理方式） ---
    frame_opt_general = ttk.Frame(left_frame)
    frame_opt_general.pack(fill="x", pady=(0, 4))

    self.delete_var = tk.BooleanVar(value=self.delete_after_convert)
    self.chk_delete = ttk.Checkbutton(
        frame_opt_general,
        text=self.t("chk_delete"),
        variable=self.delete_var,
        command=self.on_toggle_delete,
    )
    self.chk_delete.pack(side="left")

    self.conflict_var = tk.StringVar(
        value=self._conflict_code_to_label[self.saved_conflict_policy]
    )
    self.combo_conflict = ttk.Combobox(
        frame_opt_general,
        textvariable=self.conflict_var,
        values=[self._conflict_code_to_label[c] for c in CONFLICT_KEYS],
        state="readonly",
        width=18,
    )
    self.combo_conflict.pack(side="right")

    self.lbl_conflict = ttk.Label(
        frame_opt_general, text=self.t("lbl_conflict")
    )
    self.lbl_conflict.pack(side="right", padx=(10, 4))

    # --- 即時預覽母選項 + 語言選擇（靠右對齊） ---
    frame_opt_preview = ttk.Frame(left_frame)
    frame_opt_preview.pack(fill="x", pady=(0, 2))

    self.preview_var = tk.BooleanVar(value=self.enable_preview)
    self.chk_preview = ttk.Checkbutton(
        frame_opt_preview,
        text=self.t("chk_preview"),
        variable=self.preview_var,
        command=self.on_toggle_preview,
    )
    self.chk_preview.pack(side="left")

    self.lang_var = tk.StringVar(value=self._lang_code_to_label[self.language])
    self.combo_lang = ttk.Combobox(
        frame_opt_preview,
        textvariable=self.lang_var,
        values=[lbl for _, lbl in LANGUAGE_OPTIONS],
        state="readonly",
        width=11,
    )
    self.combo_lang.pack(side="right")
    self.combo_lang.bind("<<ComboboxSelected>>", self.on_language_change)

    self.lbl_language = ttk.Label(
        frame_opt_preview, text=self.t("lbl_language")
    )
    self.lbl_language.pack(side="right", padx=(8, 4))

    # --- 即時預覽子選項（縮排於母選項正下方，僅在勾選母選項時作用） ---
    frame_opt_preview_sub = ttk.Frame(left_frame)
    frame_opt_preview_sub.pack(fill="x", pady=(0, 2))

    self.exact_preview_var = tk.BooleanVar(value=self.exact_preview_size)
    self.chk_exact_preview = ttk.Checkbutton(
        frame_opt_preview_sub,
        text=self.t("chk_exact_preview"),
        variable=self.exact_preview_var,
        command=self.on_toggle_exact_preview,
        state="normal" if self.enable_preview else "disabled",
    )
    self.chk_exact_preview.pack(side="left", padx=(24, 0))

    frame_opt_preview_sub2 = ttk.Frame(left_frame)
    frame_opt_preview_sub2.pack(fill="x", pady=(0, 6))

    self.upscale_preview_var = tk.BooleanVar(value=self.upscale_preview)
    self.chk_upscale_preview = ttk.Checkbutton(
        frame_opt_preview_sub2,
        text=self.t("chk_upscale_preview"),
        variable=self.upscale_preview_var,
        command=self.on_toggle_upscale_preview,
        state="normal" if self.enable_preview else "disabled",
    )
    self.chk_upscale_preview.pack(side="left", padx=(24, 0))

    # --- 整體批次進度條（中間顯示 %；單檔進度與速度已整合至檔案清單內） ---
    frame_prog = ttk.Frame(left_frame)
    frame_prog.pack(fill="x", pady=(4, 6))

    self.lbl_overall_prog = ttk.Label(
        frame_prog, text=self.t("lbl_overall_prog"), width=lbl_w
    )
    self.lbl_overall_prog.pack(side="left")
    self.progress = PercentProgressBar(
        frame_prog, height=22, font_family=self.ui_font_family
    )
    self.progress.pack(side="left", fill="x", expand=True)

    # --- 開始／暫停與中斷主操作按鈕（加大並置於歷程視窗正上方） ---
    frame_action = ttk.Frame(left_frame)
    frame_action.pack(fill="x", pady=(2, 6))
    frame_action.columnconfigure(0, weight=3, uniform="actbtn")
    frame_action.columnconfigure(1, weight=2, uniform="actbtn")

    self.btn_start_pause = ttk.Button(
        frame_action,
        text=self.t("btn_start"),
        style="Action.TButton",
        command=self.on_start_pause_click,
    )
    self.btn_start_pause.grid(
        row=0, column=0, sticky="ew", padx=(0, 6), ipady=3
    )

    self.btn_stop = ttk.Button(
        frame_action,
        text=self.t("btn_stop"),
        style="Action.TButton",
        command=self.stop_conversion,
        state="disabled",
    )
    self.btn_stop.grid(row=0, column=1, sticky="ew", padx=(6, 0), ipady=3)

    # --- 執行紀錄視窗（隨視窗上下伸縮，與主介面統一字型） ---
    frame_log = ttk.Frame(left_frame)
    frame_log.pack(fill="both", expand=True, pady=(0, 0))

    self.log_box = scrolledtext.ScrolledText(
        frame_log, state="disabled", font=self.ui_font
    )
    self.log_box.pack(fill="both", expand=True)

    # ================= 中間：待轉檔清單（雙列顯示：檔名 + 檔案資訊） =================
    self.queue_frame.rowconfigure(0, weight=0)
    self.queue_frame.rowconfigure(1, weight=1)
    self.queue_frame.columnconfigure(0, weight=1)
    self.queue_frame.columnconfigure(1, weight=0)

    queue_toolbar = ttk.Frame(self.queue_frame)
    queue_toolbar.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 4))
    queue_toolbar.columnconfigure(0, weight=1, uniform="qbtn")
    queue_toolbar.columnconfigure(1, weight=1, uniform="qbtn")

    self.btn_save_queue = ttk.Button(
        queue_toolbar,
        text=self.t("btn_save_queue"),
        command=self.save_queue_dialog,
        state="disabled",
    )
    self.btn_save_queue.grid(
        row=0, column=0, sticky="ew", padx=(0, 2), pady=(0, 3)
    )

    self.btn_load_queue = ttk.Button(
        queue_toolbar,
        text=self.t("btn_load_queue"),
        command=self.load_queue_dialog,
    )
    self.btn_load_queue.grid(
        row=0, column=1, sticky="ew", padx=(2, 0), pady=(0, 3)
    )

    self.btn_clear_done = ttk.Button(
        queue_toolbar,
        text=self.t("btn_clear_done"),
        command=self.clear_done_from_queue,
        state="disabled",
    )
    self.btn_clear_done.grid(row=1, column=0, sticky="ew", padx=(0, 2))

    self.btn_remove_selected = ttk.Button(
        queue_toolbar,
        text=self.t("btn_remove_selected"),
        command=self.remove_selected_from_queue,
        state="disabled",
    )
    self.btn_remove_selected.grid(row=1, column=1, sticky="ew", padx=(2, 0))

    self.btn_merge_selected = ttk.Button(
        queue_toolbar,
        text=self.t("btn_merge_selected"),
        command=self.on_merge_button_click,
        state="disabled",
    )
    self.btn_merge_selected.grid(
        row=2, column=0, columnspan=2, sticky="ew", pady=(3, 0)
    )

    self.queue_listbox = tk.Listbox(
        self.queue_frame,
        width=1,  # 由 grid weight=1 伸縮填滿，避免顯示右側合併連線時撐寬整體清單右邊界
        font=self.ui_font,
        activestyle="none",
        selectmode="extended",  # 支援單選、Ctrl 多選、Shift 連續多選
        exportselection=False,
    )
    self.queue_listbox.grid(row=1, column=0, sticky="nsew")
    self._drop_indicator = tk.Frame(
        self.queue_listbox, height=2, bg="#0078d7", bd=0, highlightthickness=0
    )
    self.queue_context_menu = tk.Menu(
        self.queue_listbox, tearoff=0, font=self.ui_font
    )
    self.queue_listbox.bind("<<ListboxSelect>>", self._on_queue_select)
    self.queue_listbox.bind("<Button-1>", self._on_queue_button_press)
    self.queue_listbox.bind("<Double-Button-1>", self._on_queue_double_click)
    self.queue_listbox.bind("<B1-Motion>", self._on_queue_drag_motion)
    self.queue_listbox.bind("<ButtonRelease-1>", self._on_queue_button_release)
    self.queue_listbox.bind("<B1-Leave>", lambda _e: "break")
    self.queue_listbox.bind("<B1-Enter>", lambda _e: "break")
    self.queue_listbox.bind("<Button-3>", self._on_queue_right_click)
    self.queue_listbox.bind("<Control-a>", lambda _e: self.select_all_queue_items())
    self.queue_listbox.bind("<Control-A>", lambda _e: self.select_all_queue_items())
    self.queue_listbox.bind("<Escape>", lambda _e: self._cancel_queue_drag())
    self.queue_listbox.bind("<Up>", self._on_queue_arrow_nav)
    self.queue_listbox.bind("<Down>", self._on_queue_arrow_nav)
    self.queue_listbox.bind("<Shift-Up>", self._on_queue_arrow_nav)
    self.queue_listbox.bind("<Shift-Down>", self._on_queue_arrow_nav)
    self.queue_listbox.bind(
        "<Delete>", lambda _e: self.remove_selected_from_queue()
    )
    self.queue_listbox.bind("<Motion>", self._on_queue_hover_motion)
    self.queue_listbox.bind("<Leave>", self._on_queue_hover_leave)
    self.queue_listbox.bind(
        "<MouseWheel>", lambda _e: self._hide_queue_hover_tip(), add="+"
    )
    self.queue_listbox.bind(
        "<Button-4>", lambda _e: self._hide_queue_hover_tip(), add="+"
    )
    self.queue_listbox.bind(
        "<Button-5>", lambda _e: self._hide_queue_hover_tip(), add="+"
    )

    self.queue_scroll_y = ttk.Scrollbar(
        self.queue_frame, orient="vertical", command=self.queue_listbox.yview
    )
    self.queue_scroll_y.grid(row=1, column=1, sticky="ns")

    queue_scroll_x = ttk.Scrollbar(
        self.queue_frame, orient="horizontal", command=self.queue_listbox.xview
    )
    queue_scroll_x.grid(row=2, column=0, sticky="ew")

    self.queue_listbox.configure(
        yscrollcommand=self._on_queue_yscroll, xscrollcommand=queue_scroll_x.set
    )
    def _on_queue_configure(_e):
      self._sync_inline_progress_overlays()
      self._redraw_merge_brackets()

    self.queue_listbox.bind("<Configure>", _on_queue_configure)

    # ================= 右側：即時預覽區（固定 Canvas 物件 + 固定雙行資訊列） =================
    right_frame.rowconfigure(0, weight=1)
    right_frame.columnconfigure(0, weight=1)

    self.preview_canvas = tk.Canvas(
        right_frame, highlightthickness=0, bd=0
    )
    self.preview_canvas.grid(row=0, column=0, sticky="nsew")
    self._canvas_img_id = self.preview_canvas.create_image(
        0, 0, anchor="center", state="hidden"
    )
    self._canvas_text_id = self.preview_canvas.create_text(
        0,
        0,
        text=self.preview_status_text,
        fill="#666666",
        font=(self.ui_font_family, 10),
        state="normal",
    )
    self.preview_canvas.bind("<Configure>", self._on_canvas_resize)

    # MP4 / WebM 待機預覽專用可拖拉時間軸（預設隱藏，僅於預覽影片時顯示）
    self.video_timeline_bar = VideoTimelineBar(
        right_frame,
        font_family=self.ui_font_family,
        on_toggle_play=self._on_timeline_toggle_play,
        on_seek_start=self._on_timeline_seek_start,
        on_seek=self._on_timeline_seek,
        on_seek_end=self._on_timeline_seek_end,
        on_step_seek=self._on_timeline_step_seek,
    )
    self.video_timeline_bar.grid(row=1, column=0, sticky="ew", pady=(6, 0))
    self.video_timeline_bar.grid_remove()

    # 始終維持 2 行固定高度（預設 " \n "、不設 wraplength），避免畫布上下跳動
    self.preview_info = ttk.Label(
        right_frame, text=" \n ", anchor="center", justify="center", width=1
    )
    self.preview_info.grid(row=2, column=0, sticky="ew", pady=(6, 0))

  # ================= 拖放與待轉檔清單管理（僅在主執行緒操作 UI） =================
  def _get_file_lb_rows(self, file_idx: int) -> tuple[int, int] | None:
    """取得第 file_idx 筆檔案於 Listbox 中的 (檔名列, 資訊列) 索引"""
    if not (0 <= file_idx < len(self.queue_files)):
      return None
    f2r = getattr(self, "_file_to_lb_rows", None)
    if f2r and file_idx < len(f2r):
      return f2r[file_idx]
    return file_idx * 2, file_idx * 2 + 1

  def _lb_row_to_file_idx(self, row: int) -> int | None:
    """將 Listbox 列索引轉為檔案索引（若該列為合併群組邊界列則回傳 None）"""
    lb_rows = getattr(self, "_lb_rows", None)
    if lb_rows:
      if 0 <= row < len(lb_rows):
        kind, val = lb_rows[row]
        if kind in ("file_name", "file_info") and 0 <= val < len(
            self.queue_files
        ):
          return val
      return None
    file_idx = row // 2
    if 0 <= file_idx < len(self.queue_files):
      return file_idx
    return None

  def _lb_row_to_merge_border(self, row: int) -> tuple[str, int] | None:
    """若 Listbox 列為合併群組的上下邊界列，回傳 (kind, gid)，否則回傳 None"""
    lb_rows = getattr(self, "_lb_rows", None)
    if lb_rows and 0 <= row < len(lb_rows):
      kind, val = lb_rows[row]
      if kind in ("merge_top", "merge_bottom") and val in self.merge_groups:
        return kind, val
    return None

  def _get_selected_file_indices(self) -> list[int]:
    try:
      selected: set[int] = set()
      for row in self.queue_listbox.curselection():
        f_idx = self._lb_row_to_file_idx(row)
        if f_idx is not None:
          selected.add(f_idx)
      return sorted(selected)
    except tk.TclError:
      return []

  def _hit_test_queue_row(self, y: int) -> int | None:
    """依滑鼠 Y 座標判斷命中的 Listbox 列索引；若落在清單空白處則回傳 None"""
    total_rows = self.queue_listbox.size()
    if total_rows == 0:
      return None
    nearest_row = self.queue_listbox.nearest(y)
    bbox = self.queue_listbox.bbox(nearest_row)
    if bbox is None or y < bbox[1] or y > bbox[1] + bbox[3]:
      return None
    return nearest_row

  def _hit_test_queue_file(self, y: int) -> int | None:
    """依滑鼠 Y 座標判斷命中的檔案索引；若落在合併邊界或空白處則回傳 None"""
    if not self.queue_files:
      return None
    row = self._hit_test_queue_row(y)
    if row is None:
      return None
    return self._lb_row_to_file_idx(row)

  def _hit_test_queue_merge_border(self, y: int) -> int | None:
    """依滑鼠 Y 座標判斷是否命中合併群組的上下邊界列，命中時回傳群組 gid"""
    if not self.merge_groups:
      return None
    row = self._hit_test_queue_row(y)
    if row is None:
      return None
    hit = self._lb_row_to_merge_border(row)
    return hit[1] if hit is not None else None

  # ================= 清單檔名懸停浮動路徑列（延遲 0.5 秒顯示、跟隨游標） =================
  def _ensure_queue_hover_tip(self) -> tuple[tk.Toplevel, tk.Label]:
    if self._hover_tip_window is None or self._hover_tip_label is None:
      tip = tk.Toplevel(self.root)
      tip.withdraw()
      tip.overrideredirect(True)
      try:
        tip.wm_attributes("-topmost", True)
      except tk.TclError:
        pass
      lbl = tk.Label(
          tip,
          text="",
          bg="#ffffe1",
          fg="#1a1a1a",
          relief="solid",
          bd=1,
          padx=6,
          pady=2,
          font=self.ui_font,
          justify="left",
      )
      lbl.pack()
      self._hover_tip_window = tip
      self._hover_tip_label = lbl
    return self._hover_tip_window, self._hover_tip_label

  def _position_queue_hover_tip(self, x_root: int, y_root: int):
    tip = self._hover_tip_window
    if tip is None:
      return
    try:
      tip_w, tip_h = self._hover_tip_size
      if tip_w <= 0 or tip_h <= 0:
        tip_w = tip.winfo_reqwidth()
        tip_h = tip.winfo_reqheight()
      screen_w = self.root.winfo_screenwidth()
      screen_h = self.root.winfo_screenheight()
      tx, ty = compute_hover_tip_position(
          x_root, y_root, tip_w, tip_h, screen_w, screen_h
      )
      tip.geometry(f"+{tx}+{ty}")
    except tk.TclError:
      pass

  def _hide_queue_hover_tip(self):
    if self._hover_tip_after_id is not None:
      try:
        self.root.after_cancel(self._hover_tip_after_id)
      except tk.TclError:
        pass
      self._hover_tip_after_id = None
    self._hover_tip_item_id = None
    if self._hover_tip_visible:
      self._hover_tip_visible = False
      if self._hover_tip_window is not None:
        try:
          self._hover_tip_window.withdraw()
        except tk.TclError:
          pass

  def _destroy_queue_hover_tip(self):
    self._hide_queue_hover_tip()
    if self._hover_tip_window is not None:
      try:
        self._hover_tip_window.destroy()
      except tk.TclError:
        pass
      self._hover_tip_window = None
      self._hover_tip_label = None

  def _schedule_queue_hover_tip(self, item_id: int, x_root: int, y_root: int):
    if self._hover_tip_after_id is not None:
      try:
        self.root.after_cancel(self._hover_tip_after_id)
      except tk.TclError:
        pass
      self._hover_tip_after_id = None
    self._hover_tip_item_id = item_id
    self._hover_tip_wait_origin = (x_root, y_root)
    self._hover_tip_after_id = self.root.after(500, self._show_queue_hover_tip)

  def _is_widget_queue_hover_member(self, widget) -> bool:
    if widget is None:
      return False
    return (
        widget is self.queue_listbox
        or getattr(widget, "master", None) is self.queue_listbox
    )

  def _show_queue_hover_tip(self):
    self._hover_tip_after_id = None
    if self._drag_active or self._drag_pending:
      self._hide_queue_hover_tip()
      return

    item_id = self._hover_tip_item_id
    if item_id is None:
      return

    idx = self._find_queue_index_by_id(item_id)
    if idx is None or not (0 <= idx < len(self.queue_files)):
      self._hide_queue_hover_tip()
      return

    try:
      px, py = self.root.winfo_pointerxy()
      under = self.root.winfo_containing(px, py)
      if not self._is_widget_queue_hover_member(under):
        self._hide_queue_hover_tip()
        return
      local_y = py - self.queue_listbox.winfo_rooty()
      if self._hit_test_queue_file(local_y) != idx:
        self._hide_queue_hover_tip()
        return
      self._hover_tip_cursor = (px, py)
    except Exception:
      px, py = self._hover_tip_cursor

    try:
      tip, lbl = self._ensure_queue_hover_tip()
      target_path = self.queue_files[idx]
      try:
        folder_path = (
            target_path.parent
            if target_path.is_absolute()
            else target_path.resolve().parent
        )
      except OSError:
        folder_path = target_path.parent
      lbl.configure(text=str(folder_path), font=self.ui_font)
      tip.update_idletasks()
      self._hover_tip_size = (tip.winfo_reqwidth(), tip.winfo_reqheight())
      self._position_queue_hover_tip(px, py)
      tip.deiconify()
      tip.lift()
      self._hover_tip_visible = True
    except tk.TclError:
      self._hide_queue_hover_tip()

  def _on_queue_hover_motion(self, event):
    """滑鼠在清單內移動：停在檔名上 0.5 秒後顯示路徑並跟隨游標，移開即取消"""
    try:
      if self._drag_active or self._drag_pending:
        self._hide_queue_hover_tip()
        return

      file_idx = self._hit_test_queue_file(event.y)
      if file_idx is None or not (0 <= file_idx < len(self.queue_item_ids)):
        border_gid = self._hit_test_queue_merge_border(event.y)
        if border_gid is not None and border_gid in self.merge_groups:
          grp = self.merge_groups[border_gid]
          tip, lbl = self._ensure_queue_hover_tip()
          tip_text = self.t(
              "merge_tip_fmt",
              name=grp["output_name"],
              count=len(grp["item_ids"]),
          )
          if self._merge_hover_group_id != border_gid or not self._hover_tip_visible:
            self._hide_queue_hover_tip()
            self._merge_hover_group_id = border_gid
            lbl.configure(text=tip_text, font=self.ui_font)
            tip.update_idletasks()
            self._hover_tip_size = (tip.winfo_reqwidth(), tip.winfo_reqheight())
            tip.deiconify()
            tip.lift()
            self._hover_tip_visible = True
          self._position_queue_hover_tip(int(event.x_root), int(event.y_root))
          return
        self._merge_hover_group_id = None
        self._hide_queue_hover_tip()
        return
      if self._merge_hover_group_id is not None:
        self._merge_hover_group_id = None
        self._hide_queue_hover_tip()

      item_id = self.queue_item_ids[file_idx]
      x_root = int(event.x_root)
      y_root = int(event.y_root)
      self._hover_tip_cursor = (x_root, y_root)

      if self._hover_tip_visible:
        if self._hover_tip_item_id == item_id:
          self._position_queue_hover_tip(x_root, y_root)
        else:
          self._hide_queue_hover_tip()
          self._schedule_queue_hover_tip(item_id, x_root, y_root)
        return

      if self._hover_tip_item_id != item_id:
        self._schedule_queue_hover_tip(item_id, x_root, y_root)
      else:
        ox, oy = self._hover_tip_wait_origin
        if abs(x_root - ox) > 3 or abs(y_root - oy) > 3:
          self._schedule_queue_hover_tip(item_id, x_root, y_root)
    except tk.TclError:
      pass

  def _on_queue_hover_leave(self, event):
    """滑鼠離開清單或子進度條時取消懸停路徑顯示"""
    try:
      dest = self.root.winfo_containing(int(event.x_root), int(event.y_root))
      if self._is_widget_queue_hover_member(dest):
        return
      if self._hover_tip_window is not None and (
          dest is self._hover_tip_window
          or getattr(dest, "master", None) is self._hover_tip_window
      ):
        return
    except Exception:
      pass
    self._hide_queue_hover_tip()

  def _apply_file_selection(
      self,
      file_indices: set[int] | list[int],
      active_file_idx: int | None = None,
      anchor_file_idx: int | None = None,
      sync_preview: bool = True,
      see_file_idx: int | None = None,
  ):
    """主執行緒限定：以檔案為單位（檔名列＋資訊列成對）套用選取狀態"""
    try:
      total_files = len(self.queue_files)
      total_rows = self.queue_listbox.size()
      valid_files: list[int] = []
      new_sel: set[int] = set()
      for i in sorted(set(file_indices)):
        rows = self._get_file_lb_rows(i)
        if rows is not None and rows[1] < total_rows:
          valid_files.append(i)
          new_sel.add(rows[0])
          new_sel.add(rows[1])

      self._syncing_listbox_sel = True
      try:
        self.queue_listbox.selection_clear(0, "end")
        for file_idx in valid_files:
          rows = self._get_file_lb_rows(file_idx)
          if rows is not None:
            self.queue_listbox.selection_set(rows[0], rows[1])

        if anchor_file_idx is not None and 0 <= anchor_file_idx < total_files:
          self._selection_anchor_file_idx = anchor_file_idx
          a_rows = self._get_file_lb_rows(anchor_file_idx)
          if a_rows is not None and a_rows[0] < total_rows:
            self.queue_listbox.selection_anchor(a_rows[0])
        elif not valid_files:
          self._selection_anchor_file_idx = None

        if active_file_idx is not None and 0 <= active_file_idx < total_files:
          act_rows = self._get_file_lb_rows(active_file_idx)
          if act_rows is not None and act_rows[0] < total_rows:
            self.queue_listbox.activate(act_rows[0])
        elif valid_files:
          first_rows = self._get_file_lb_rows(valid_files[0])
          if first_rows is not None and first_rows[0] < total_rows:
            self.queue_listbox.activate(first_rows[0])

        if see_file_idx is not None and 0 <= see_file_idx < total_files:
          s_rows = self._get_file_lb_rows(see_file_idx)
          if s_rows is not None and s_rows[1] < total_rows:
            self.queue_listbox.see(s_rows[1])
            self.queue_listbox.see(s_rows[0])

        self._prev_lb_sel = new_sel
      finally:
        self._syncing_listbox_sel = False

      self._update_remove_btn_state()
      self._update_merge_btn_state()
      if self.merge_groups:
        self._redraw_merge_brackets()
      if sync_preview and not self._drag_active:
        self._sync_selection_preview()
    except tk.TclError:
      pass

  def _on_queue_select(self, _event=None):
    """維持檔名列與下方資訊列成對連動選取／取消選取（自動排除合併邊界列）"""
    if self._syncing_listbox_sel:
      return

    try:
      total_rows = self.queue_listbox.size()
      cur = set(self.queue_listbox.curselection())
      selected_files: set[int] = set()
      for r in cur:
        f_idx = self._lb_row_to_file_idx(r)
        if f_idx is not None:
          rows = self._get_file_lb_rows(f_idx)
          if rows is not None and rows[1] < total_rows:
            selected_files.add(f_idx)

      new_sel: set[int] = set()
      for file_idx in selected_files:
        rows = self._get_file_lb_rows(file_idx)
        if rows is not None and rows[1] < total_rows:
          new_sel.add(rows[0])
          new_sel.add(rows[1])

      if new_sel != cur:
        self._syncing_listbox_sel = True
        try:
          self.queue_listbox.selection_clear(0, "end")
          for file_idx in sorted(selected_files):
            rows = self._get_file_lb_rows(file_idx)
            if rows is not None:
              self.queue_listbox.selection_set(rows[0], rows[1])
        finally:
          self._syncing_listbox_sel = False

      self._prev_lb_sel = new_sel
      if not selected_files:
        self._selection_anchor_file_idx = None
    except tk.TclError:
      pass

    self._update_remove_btn_state()
    self._update_merge_btn_state()
    if self.merge_groups:
      self._redraw_merge_brackets()
    if not self._drag_active:
      self._sync_selection_preview()

  def _on_queue_arrow_nav(self, event):
    """上下鍵一次移動一筆完整檔案（自動略過合併邊界列），搭配 Shift 可連續擴充選取"""
    total_files = len(self.queue_files)
    if total_files == 0:
      return "break"

    shift_held = bool(event.state & 0x1)
    ctrl_held = bool(event.state & 0x4)
    if ctrl_held and not shift_held:
      return "break"

    try:
      try:
        raw_active = self._lb_row_to_file_idx(self.queue_listbox.index("active"))
        active_idx = raw_active if raw_active is not None else -1
      except tk.TclError:
        active_idx = -1

      cur_files = self._get_selected_file_indices()
      if 0 <= active_idx < total_files and (shift_held or active_idx in cur_files):
        cur_idx = active_idx
      elif cur_files:
        cur_idx = cur_files[-1] if event.keysym == "Down" else cur_files[0]
      else:
        cur_idx = 0 if event.keysym == "Down" else (total_files - 1)

      delta = 1 if event.keysym == "Down" else -1
      next_idx = max(0, min(total_files - 1, cur_idx + delta))

      if shift_held:
        anchor = self._selection_anchor_file_idx
        if anchor is None or not (0 <= anchor < total_files):
          anchor = cur_idx
        lo, hi = min(anchor, next_idx), max(anchor, next_idx)
        target_files = set(range(lo, hi + 1))
        if ctrl_held:
          target_files |= set(cur_files)
        self._apply_file_selection(
            target_files,
            active_file_idx=next_idx,
            anchor_file_idx=anchor,
            sync_preview=True,
            see_file_idx=next_idx,
        )
      else:
        self._apply_file_selection(
            {next_idx},
            active_file_idx=next_idx,
            anchor_file_idx=next_idx,
            sync_preview=True,
            see_file_idx=next_idx,
        )
    except tk.TclError:
      pass
    return "break"

  def select_all_queue_items(self):
    """Ctrl+A 全選待轉檔清單中的所有檔案"""
    if not self.queue_files:
      return "break"
    self._cancel_queue_drag()
    total = len(self.queue_files)
    self._apply_file_selection(
        set(range(total)),
        active_file_idx=total - 1,
        anchor_file_idx=0,
        sync_preview=True,
    )
    return "break"

  def _on_global_select_all(self, _event=None):
    """全域 Ctrl+A：焦點在輸入框或紀錄文字區時保留文字全選，其餘情況全選檔案清單"""
    try:
      focused = self.root.focus_get()
      if isinstance(focused, (tk.Entry, ttk.Entry, tk.Text)):
        return None
      if self.queue_files:
        self.queue_listbox.focus_set()
        return self.select_all_queue_items()
    except tk.TclError:
      pass
    return None

  def _find_queue_index_by_id(self, item_id: int) -> int | None:
    try:
      return self.queue_item_ids.index(item_id)
    except ValueError:
      return None

  def _is_queue_item_movable(self, idx: int) -> bool:
    """主執行緒呼叫：檢查該清單項目目前是否允許拖拉重新排序"""
    if not (0 <= idx < len(self.queue_files)):
      return False
    status = self.queue_statuses[idx]
    if status in ("done", "processing"):
      return False

    item_id = self.queue_item_ids[idx]
    with self._batch_lock:
      if self._batch_active and not self.stop_event.is_set():
        if status != "pending" or item_id in self._batch_current_item_ids:
          return False
        return any(t[0] == item_id for t in self._batch_tasks)
    return status in ("pending", "failed", "skipped")

  def _is_queue_item_removable(self, idx: int) -> bool:
    """主執行緒呼叫：檢查該清單項目目前是否允許移除（正在轉檔中項目不可移除）"""
    if not (0 <= idx < len(self.queue_files)):
      return False
    if self.queue_statuses[idx] == "processing":
      return False
    item_id = self.queue_item_ids[idx]
    with self._batch_lock:
      if item_id in self._batch_current_item_ids:
        return False
    return True

  def _get_min_drop_slot(self, moving_ids_set: set[int]) -> int:
    """計算允許拖拉插入的最前位置（不可插入於已完成或正在轉檔中的項目之前）"""
    n = len(self.queue_files)
    with self._batch_lock:
      batch_active = self._batch_active and not self.stop_event.is_set()
      queued_ids = {t[0] for t in self._batch_tasks} if batch_active else set()
      current_ids = set(self._batch_current_item_ids) if batch_active else set()

    last_locked = -1
    for i in range(n):
      iid = self.queue_item_ids[i]
      if iid in moving_ids_set:
        continue
      st = self.queue_statuses[i]
      if batch_active:
        is_mov = (
            (st == "pending")
            and (iid not in current_ids)
            and (iid in queued_ids)
        )
      else:
        is_mov = st in ("pending", "failed", "skipped")
      if not is_mov:
        last_locked = i
    return last_locked + 1

  def _set_listbox_cursor(self, cursor_name: str):
    try:
      self.queue_listbox.configure(cursor=cursor_name)
    except tk.TclError:
      pass

  def _cancel_drag_autoscroll(self):
    if self._drag_autoscroll_id is not None:
      try:
        self.root.after_cancel(self._drag_autoscroll_id)
      except tk.TclError:
        pass
      self._drag_autoscroll_id = None
    self._drag_autoscroll_delay = 0

  def _cancel_queue_drag(self):
    self._cancel_drag_autoscroll()
    self._drag_pending = False
    self._drag_active = False
    self._drag_blocked_locked = False
    self._drag_was_selected = False
    self._drag_clicked_file_idx = None
    had_highlight = self._drag_highlight_gid is not None
    self._drag_moving_ids = []
    self._drag_had_locked = False
    self._drag_target_slot = None
    self._drag_target_gid = None
    self._drag_action = "normal"
    self._drag_highlight_gid = None
    self._drag_highlight_valid = True
    try:
      self._drop_indicator.place_forget()
    except tk.TclError:
      pass
    self._set_listbox_cursor("")
    if had_highlight:
      self._redraw_merge_brackets()

  def _select_single_file(self, file_idx: int):
    self._apply_file_selection(
        {file_idx},
        active_file_idx=file_idx,
        anchor_file_idx=file_idx,
        sync_preview=True,
    )

  def _is_widget_in_queue_area(self, widget) -> bool:
    if not isinstance(widget, tk.Misc):
      return False
    cur = widget
    while cur is not None:
      if cur is self.queue_frame or cur is self.queue_context_menu:
        return True
      cur = getattr(cur, "master", None)
    return False

  def _is_widget_preview_hot_control(self, widget) -> bool:
    """待機預覽即時熱切換例外控制項：輸出 FPS / 和來源一樣 / 輸出比例與 5 個目標解析度選項 / 維持原檔比例 / 預覽固定為輸出解析度 / 允許放大 / 影片時間軸"""
    tl_bar = getattr(self, "video_timeline_bar", None)
    if tl_bar is not None and isinstance(widget, tk.Misc):
      cur = widget
      while cur is not None:
        if cur is tl_bar:
          return True
        cur = getattr(cur, "master", None)
    hot_widgets = (
        getattr(self, "lbl_output_fps", None),
        getattr(self, "entry_fps", None),
        getattr(self, "chk_auto_fps", None),
        getattr(self, "rb_scale", None),
        getattr(self, "scale_slider", None),
        getattr(self, "lbl_scale_pct", None),
        getattr(self, "lbl_target_res", None),
        *getattr(self, "target_res_radios", {}).values(),
        getattr(self, "chk_keep_aspect", None),
        getattr(self, "chk_exact_preview", None),
        getattr(self, "chk_upscale_preview", None),
    )
    return any(w is not None and widget is w for w in hot_widgets)

  def _clear_queue_selection(self, stop_preview: bool = True):
    try:
      self._selection_anchor_file_idx = None
      if self.queue_listbox.curselection():
        self._syncing_listbox_sel = True
        try:
          self.queue_listbox.selection_clear(0, "end")
          self._prev_lb_sel = set()
        finally:
          self._syncing_listbox_sel = False
        self._update_remove_btn_state()
        self._update_merge_btn_state()
        if self.merge_groups:
          self._redraw_merge_brackets()
    except tk.TclError:
      pass
    if stop_preview and not self.is_running:
      self._stop_selection_preview(clear_canvas=True)

  def _on_sash_release(self, _event=None):
    """放開中間分隔線後立即以高畫質補繪預覽畫面"""
    try:
      if (
          self.preview_active
          and self.enable_preview
          and self.current_frame_entry is not None
      ):
        if self._resize_hq_after_id is not None:
          try:
            self.root.after_cancel(self._resize_hq_after_id)
          except tk.TclError:
            pass
          self._resize_hq_after_id = None
        self._run_resize_hq_redraw()
    except Exception:
      pass

  def _on_global_click(self, event):
    """滑鼠點選清單以外區域時取消檔案選取並結束待機預覽（分隔線與即時熱切換預覽設定除外）"""
    try:
      self._hide_res_option_tip()
      try:
        self.queue_context_menu.unpost()
      except tk.TclError:
        pass
      if event.widget is self.right_paned:
        self._cancel_queue_drag()
        return
      if self._is_widget_in_queue_area(event.widget):
        return
      if self._is_widget_preview_hot_control(event.widget):
        self._cancel_queue_drag()
        return
      self._cancel_queue_drag()
      self._clear_queue_selection(stop_preview=True)
    except Exception:
      pass

  def _on_queue_button_press(self, event):
    """統一以「檔案（2 列）」為單位處理單選、Ctrl 切換、Shift 區間選取與拖拉起點"""
    try:
      self._hide_queue_hover_tip()
      try:
        self.queue_context_menu.unpost()
      except tk.TclError:
        pass

      self.queue_listbox.focus_set()
      if not self.queue_files:
        return "break"

      shift_held = bool(event.state & 0x1)
      ctrl_held = bool(event.state & 0x4)
      file_idx = self._hit_test_queue_file(event.y)

      if file_idx is None:
        border_gid = self._hit_test_queue_merge_border(event.y)
        if border_gid is not None and border_gid in self.merge_groups:
          self._cancel_queue_drag()
          self._select_merge_group_items(border_gid)
          if not shift_held and not ctrl_held:
            self._drag_pending = True
            self._drag_active = False
            self._drag_blocked_locked = False
            self._drag_was_selected = False
            self._drag_clicked_file_idx = None
            self._drag_start_y = event.y
            self._drag_last_x = event.x
            self._drag_last_y = event.y
            self._drag_moving_ids = []
            self._drag_had_locked = False
            self._drag_target_slot = None
            self._drag_target_gid = None
            self._drag_action = "normal"
            self._drag_highlight_gid = None
            self._drag_highlight_valid = True
          return "break"
        self._cancel_queue_drag()
        if not ctrl_held:
          self._clear_queue_selection(stop_preview=True)
        return "break"

      selected_set = set(self._get_selected_file_indices())

      # Shift / Ctrl+Shift 連續區間選取（以雙列檔案為單位，不依賴 Tkinter 單列原生行為）
      if shift_held:
        self._cancel_queue_drag()
        anchor = self._selection_anchor_file_idx
        if anchor is None or not (0 <= anchor < len(self.queue_files)):
          anchor = file_idx
        lo, hi = min(anchor, file_idx), max(anchor, file_idx)
        range_set = set(range(lo, hi + 1))
        new_selected = (selected_set | range_set) if ctrl_held else range_set
        self._apply_file_selection(
            new_selected,
            active_file_idx=file_idx,
            anchor_file_idx=anchor,
            sync_preview=True,
        )
        return "break"

      # Ctrl 單獨點擊：立即以 2 列為單位切換選取／取消選取，無需等待滑鼠放開
      if ctrl_held:
        self._cancel_queue_drag()
        if file_idx in selected_set:
          selected_set.remove(file_idx)
        else:
          selected_set.add(file_idx)
        self._apply_file_selection(
            selected_set,
            active_file_idx=file_idx,
            anchor_file_idx=file_idx,
            sync_preview=True,
        )
        return "break"

      # 一般左鍵點擊：保留既有已選項目供多選拖拉排序，若點擊未選項目則改為單選
      was_selected = file_idx in selected_set
      if not was_selected:
        self._select_single_file(file_idx)

      self._drag_pending = True
      self._drag_active = False
      self._drag_blocked_locked = False
      self._drag_was_selected = was_selected
      self._drag_clicked_file_idx = file_idx
      self._drag_start_y = event.y
      self._drag_last_x = event.x
      self._drag_last_y = event.y
      self._drag_moving_ids = []
      self._drag_had_locked = False
      self._drag_target_slot = None
      self._drag_target_gid = None
      self._drag_action = "normal"
      self._drag_highlight_gid = None
      self._drag_highlight_valid = True
      return "break"
    except tk.TclError:
      return "break"

  def _on_queue_double_click(self, event):
    """雙擊合併群組上下邊界列開啟合併設定，其餘交由一般點擊處理"""
    try:
      border_gid = self._hit_test_queue_merge_border(event.y)
      if border_gid is not None and border_gid in self.merge_groups:
        self._cancel_queue_drag()
        self._select_merge_group_items(border_gid)
        if not self.is_running:
          self.edit_merge_group(border_gid)
        return "break"
    except tk.TclError:
      pass
    return self._on_queue_button_press(event)

  # ================= 清單右鍵選單與快捷操作 =================
  def _on_queue_right_click(self, event):
    """清單右鍵選單：點選未選項目時先單選該檔，點選合併邊界則選取整個群組"""
    try:
      self._hide_queue_hover_tip()
      self._cancel_queue_drag()
      self.queue_listbox.focus_set()

      file_idx = self._hit_test_queue_file(event.y)
      if file_idx is not None:
        selected_files = self._get_selected_file_indices()
        if file_idx not in selected_files:
          self._select_single_file(file_idx)
      else:
        border_gid = self._hit_test_queue_merge_border(event.y)
        if border_gid is not None and border_gid in self.merge_groups:
          self._select_merge_group_items(border_gid)

      self._populate_queue_context_menu()
      self.queue_context_menu.tk_popup(event.x_root, event.y_root)
    except tk.TclError:
      pass
    finally:
      try:
        self.queue_context_menu.grab_release()
      except tk.TclError:
        pass
    return "break"

  def _populate_queue_context_menu(self):
    """依目前選取項目與轉檔狀態動態建立右鍵選單"""
    menu = self.queue_context_menu
    menu.delete(0, "end")

    selected_indices = self._get_selected_file_indices()
    has_files = bool(self.queue_files)
    has_sel = bool(selected_indices)
    movable_ids = [
        self.queue_item_ids[i]
        for i in selected_indices
        if self._is_queue_item_movable(i)
    ]
    has_movable = bool(movable_ids)
    has_removable = any(
        self._is_queue_item_removable(i) for i in selected_indices
    )
    has_done = any(s == "done" for s in self.queue_statuses)
    has_resettable = (not self.is_running) and any(
        self.queue_statuses[i] in ("done", "failed", "skipped") for i in selected_indices
    )
    can_merge = self._can_merge_selected()
    sel_merge_groups = self._get_merge_groups_for_indices(selected_indices)
    can_edit_merge = (not self.is_running) and len(sel_merge_groups) == 1
    can_unmerge = (not self.is_running) and bool(sel_merge_groups)

    menu.add_command(
        label=self.t("menu_open_folder"),
        command=self.open_selected_file_folder,
        state="normal" if has_sel else "disabled",
    )
    menu.add_command(
        label=self.t("menu_copy_paths"),
        command=self.copy_selected_paths,
        state="normal" if has_sel else "disabled",
    )
    menu.add_separator()
    menu.add_command(
        label=self.t("menu_move_top"),
        command=self.move_selected_to_top,
        state="normal" if has_movable else "disabled",
    )
    menu.add_command(
        label=self.t("menu_move_bottom"),
        command=self.move_selected_to_bottom,
        state="normal" if has_movable else "disabled",
    )
    menu.add_separator()
    menu.add_command(
        label=self.t("menu_merge_selected"),
        command=self.merge_selected_in_queue,
        state="normal" if can_merge else "disabled",
    )
    if sel_merge_groups:
      menu.add_command(
          label=self.t("menu_edit_merge"),
          command=lambda gid=sel_merge_groups[0]: self.edit_merge_group(gid),
          state="normal" if can_edit_merge else "disabled",
      )
      menu.add_command(
          label=self.t("menu_unmerge"),
          command=self.unmerge_selected_in_queue,
          state="normal" if can_unmerge else "disabled",
      )
    menu.add_separator()
    menu.add_command(
        label=self.t("menu_select_all"),
        command=self.select_all_queue_items,
        state="normal" if has_files else "disabled",
    )
    menu.add_command(
        label=self.t("menu_clear_sel"),
        command=lambda: self._clear_queue_selection(stop_preview=True),
        state="normal" if has_sel else "disabled",
    )
    menu.add_command(
        label=self.t("menu_reset_pending"),
        command=self.reset_selected_to_pending,
        state="normal" if has_resettable else "disabled",
    )
    menu.add_separator()
    menu.add_command(
        label=self.t("menu_remove_sel"),
        command=self.remove_selected_from_queue,
        state="normal" if has_removable else "disabled",
    )
    menu.add_command(
        label=self.t("menu_clear_done"),
        command=self.clear_done_from_queue,
        state="normal" if has_done else "disabled",
    )
    menu.add_separator()
    menu.add_command(
        label=self.t("menu_save_queue"),
        command=self.save_queue_dialog,
        state="normal" if (not self.is_running and has_files) else "disabled",
    )
    menu.add_command(
        label=self.t("menu_load_queue"),
        command=self.load_queue_dialog,
        state="normal" if (not self.is_running) else "disabled",
    )

  def open_selected_file_folder(self):
    """於檔案總管中開啟第一個選取檔案的所在資料夾並反白該檔案"""
    selected_indices = self._get_selected_file_indices()
    if not selected_indices:
      return
    target = self.queue_files[selected_indices[0]]
    try:
      if sys.platform == "win32":
        if target.exists():
          subprocess.Popen(["explorer", "/select,", str(target.resolve())])
        elif target.parent.exists():
          os.startfile(str(target.parent.resolve()))
        else:
          messagebox.showwarning(
              self.t("dlg_title_info"),
              self.t("msg_not_found_path", target=target),
          )
      elif sys.platform == "darwin":
        if target.exists():
          subprocess.Popen(["open", "-R", str(target)])
        elif target.parent.exists():
          subprocess.Popen(["open", str(target.parent)])
      else:
        folder = target.parent if target.parent.exists() else None
        if folder is not None:
          subprocess.Popen(["xdg-open", str(folder)])
    except Exception as e:
      messagebox.showerror(
          self.t("dlg_title_error"), self.t("msg_open_folder_err", err=e)
      )

  def copy_selected_paths(self):
    """將選取項目的完整檔案路徑複製到剪貼簿"""
    selected_indices = self._get_selected_file_indices()
    if not selected_indices:
      return
    paths_text = "\n".join(str(self.queue_files[i]) for i in selected_indices)
    try:
      self.root.clipboard_clear()
      self.root.clipboard_append(paths_text)
      self.root.update_idletasks()
      self.log(self.t("log_copied_paths", count=len(selected_indices)))
    except tk.TclError:
      pass

  def move_selected_to_top(self):
    """將選取中的待轉檔項目移到待轉區最前方（自動避開已完成與轉檔中項目）"""
    selected_indices = self._get_selected_file_indices()
    if not selected_indices:
      return
    movable_ids = [
        self.queue_item_ids[i]
        for i in selected_indices
        if self._is_queue_item_movable(i)
    ]
    if not movable_ids:
      self.log(self.t("log_cannot_move_locked"))
      return
    had_locked = len(movable_ids) < len(selected_indices)
    self._commit_queue_reorder(movable_ids, target_slot=0, had_locked=had_locked)

  def move_selected_to_bottom(self):
    """將選取中的待轉檔項目移到清單最後方"""
    selected_indices = self._get_selected_file_indices()
    if not selected_indices:
      return
    movable_ids = [
        self.queue_item_ids[i]
        for i in selected_indices
        if self._is_queue_item_movable(i)
    ]
    if not movable_ids:
      self.log(self.t("log_cannot_move_locked"))
      return
    had_locked = len(movable_ids) < len(selected_indices)
    self._commit_queue_reorder(
        movable_ids, target_slot=len(self.queue_files), had_locked=had_locked
    )

  def reset_selected_to_pending(self):
    """將選取中已完成或失敗的項目重設為待轉檔狀態，方便個別重新轉檔"""
    if self.is_running:
      return
    selected_indices = self._get_selected_file_indices()
    reset_indices = [
        idx
        for idx in selected_indices
        if 0 <= idx < len(self.queue_statuses)
        and self.queue_statuses[idx] in ("done", "failed", "skipped")
    ]
    if not reset_indices:
      return
    for gid in self._get_merge_groups_for_indices(selected_indices):
      grp = self.merge_groups.get(gid)
      if grp is not None:
        grp["status"] = "pending"
    if len(reset_indices) == 1:
      self._apply_queue_item_status(reset_indices[0], "pending")
    else:
      sel_ids = {self.queue_item_ids[i] for i in selected_indices}
      for idx in reset_indices:
        self.queue_statuses[idx] = "pending"
      self._rebuild_queue_listbox(select_item_ids=sel_ids)
    self.log(self.t("log_reset_pending", count=len(reset_indices)))

  def _get_merge_group_visual_bounds(
      self, gid: int, first_vis_row: int, last_vis_row: int, lb_h: int
  ) -> tuple[float, float, float, float, float, float] | None:
    """取得合併群組上下邊界列在 Listbox 可見區域中的 Y 座標：
    回傳 (top_y0, top_y1, top_mid, bot_y0, bot_y1, bot_mid)；若完全在視窗外則回傳 None。
    """
    m2r = getattr(self, "_merge_to_lb_rows", None)
    if not m2r or gid not in m2r:
      return None
    row_top, row_bot = m2r[gid]
    if row_bot < first_vis_row or row_top > last_vis_row:
      return None

    b_top = self.queue_listbox.bbox(row_top)
    b_bot = self.queue_listbox.bbox(row_bot)

    if b_top is not None:
      top_y0 = float(b_top[1])
      top_y1 = float(b_top[1] + b_top[3])
      top_mid = (top_y0 + top_y1) / 2.0
    elif row_top < first_vis_row:
      top_y0 = top_y1 = top_mid = -10000.0
    else:
      return None

    if b_bot is not None:
      bot_y0 = float(b_bot[1])
      bot_y1 = float(b_bot[1] + b_bot[3])
      bot_mid = (bot_y0 + bot_y1) / 2.0
    elif row_bot > last_vis_row:
      bot_y0 = bot_y1 = bot_mid = float(lb_h + 10000)
    else:
      return None

    return top_y0, top_y1, top_mid, bot_y0, bot_y1, bot_mid

  def _compute_line_y_for_slot(
      self,
      target_slot: int,
      n: int,
      lb_h: int,
      target_gid: int | None = None,
      action: str = "normal",
  ) -> int:
    """依目標插入槽位與是否位於合併群組內側／外側，計算精確指示線 Y 座標"""
    line_y: int | None = None
    inside_group = (
        action in ("add_to_group", "invalid_group_add", "reorder_in_group")
        and target_gid is not None
        and target_gid in self.merge_groups
    )

    if inside_group:
      id_to_idx = {iid: i for i, iid in enumerate(self.queue_item_ids)}
      g_indices = sorted(
          id_to_idx[iid]
          for iid in self.merge_groups[target_gid]["item_ids"]
          if iid in id_to_idx
      )
      m_rows = getattr(self, "_merge_to_lb_rows", {}).get(target_gid)
      if g_indices:
        a0, a1 = g_indices[0], g_indices[-1]
        if target_slot <= a0:
          f_rows = self._get_file_lb_rows(a0)
          if f_rows is not None:
            b = self.queue_listbox.bbox(f_rows[0])
            if b is not None:
              line_y = b[1]
          if line_y is None and m_rows is not None:
            b = self.queue_listbox.bbox(m_rows[0])
            if b is not None:
              line_y = b[1] + b[3]
        elif target_slot > a1:
          f_rows = self._get_file_lb_rows(a1)
          if f_rows is not None:
            b = self.queue_listbox.bbox(f_rows[1])
            if b is not None:
              line_y = b[1] + b[3]
          if line_y is None and m_rows is not None:
            b = self.queue_listbox.bbox(m_rows[1])
            if b is not None:
              line_y = b[1]
        else:
          f_rows = self._get_file_lb_rows(target_slot)
          if f_rows is not None:
            b = self.queue_listbox.bbox(f_rows[0])
            if b is not None:
              line_y = b[1]
          if line_y is None and target_slot > 0:
            p_rows = self._get_file_lb_rows(target_slot - 1)
            if p_rows is not None:
              b = self.queue_listbox.bbox(p_rows[1])
              if b is not None:
                line_y = b[1] + b[3]
    else:
      # 落於群組外側：若有合併群組上下邊界列相鄰，指示線精準貼在邊界列的外側
      if target_slot < n:
        f_rows = self._get_file_lb_rows(target_slot)
        if f_rows is not None:
          anchor_row = f_rows[0]
          if (
              anchor_row > 0
              and self._lb_row_to_merge_border(anchor_row - 1) is not None
              and self._lb_row_to_merge_border(anchor_row - 1)[0] == "merge_top"
          ):
            anchor_row -= 1
          b = self.queue_listbox.bbox(anchor_row)
          if b is not None:
            line_y = b[1]
      if line_y is None and target_slot > 0:
        p_rows = self._get_file_lb_rows(target_slot - 1)
        if p_rows is not None:
          anchor_row = p_rows[1]
          if (
              self._lb_row_to_merge_border(anchor_row + 1) is not None
              and self._lb_row_to_merge_border(anchor_row + 1)[0]
              == "merge_bottom"
          ):
            anchor_row += 1
          b = self.queue_listbox.bbox(anchor_row)
          if b is not None:
            line_y = b[1] + b[3]

    if line_y is None:
      first_vis_row = self.queue_listbox.nearest(0)
      ref_row = (
          self._get_file_lb_rows(target_slot)[0]
          if (target_slot < n and self._get_file_lb_rows(target_slot))
          else self.queue_listbox.size()
      )
      if ref_row <= first_vis_row:
        line_y = 1
      else:
        line_y = max(1, lb_h - 2)
    return line_y

  def _resolve_drag_target(
      self, x: int, y: int, moving_ids: list[int]
  ) -> tuple[int, int | None, str, int | None]:
    """解析拖拉落點與合併群組互動（利用群組上下加寬邊界區分內側最頭／最尾加入與外側移除）。
    回傳 (target_slot, target_gid, action, line_y)。
    """
    n = len(self.queue_files)
    if n == 0:
      return 0, None, "normal", None

    lb_w = self.queue_listbox.winfo_width()
    lb_h = self.queue_listbox.winfo_height()
    moving_set = set(moving_ids)
    id_to_idx = {iid: i for i, iid in enumerate(self.queue_item_ids)}
    min_slot = self._get_min_drop_slot(moving_set)

    # 1. 計算 Listbox 內的原始插入槽位（相容檔案列與合併上下邊界列）
    clamped_y_hit = max(0, min(max(0, lb_h - 1), int(y)))
    nearest_row = self.queue_listbox.nearest(clamped_y_hit)
    _ix0, _iy0, _ix1, _iy1, _, _ = self._get_listbox_inner_rect()
    first_vis_row = self.queue_listbox.nearest(_iy0)
    last_vis_row = self.queue_listbox.nearest(max(_iy0, _iy1 - 1))

    border_hit = self._lb_row_to_merge_border(nearest_row)
    if border_hit is not None:
      b_kind, b_gid = border_hit
      g_idx_hit = sorted(
          id_to_idx[iid]
          for iid in self.merge_groups[b_gid]["item_ids"]
          if iid in id_to_idx
      )
      if g_idx_hit:
        raw_slot = g_idx_hit[0] if b_kind == "merge_top" else (g_idx_hit[-1] + 1)
      else:
        raw_slot = 0 if b_kind == "merge_top" else n
    else:
      file_idx = self._lb_row_to_file_idx(nearest_row)
      if file_idx is None:
        raw_slot = 0 if y < 0 else n
      else:
        f_rows = self._get_file_lb_rows(file_idx)
        row_name, row_info = f_rows if f_rows is not None else (file_idx * 2, file_idx * 2 + 1)
        bbox_top = self.queue_listbox.bbox(row_name)
        bbox_bot = self.queue_listbox.bbox(row_info)
        if y < 0:
          raw_slot = file_idx
        elif lb_h > 0 and y >= lb_h:
          raw_slot = file_idx + 1
        elif bbox_top is not None and bbox_bot is not None:
          mid_y = (bbox_top[1] + bbox_bot[1] + bbox_bot[3]) / 2.0
          raw_slot = file_idx if y < mid_y else (file_idx + 1)
        elif bbox_top is not None:
          raw_slot = file_idx if y < bbox_top[1] + bbox_top[3] else (file_idx + 1)
        elif bbox_bot is not None:
          raw_slot = file_idx if y < bbox_bot[1] else (file_idx + 1)
        else:
          raw_slot = n

    target_slot = max(min_slot, min(n, raw_slot))

    # 2. 若拖曳滑出清單右側並對準合併群組右側括號區域，直接鎖定該群組作為加入或內部排序目標
    if not self.is_running and self.merge_groups and lb_w > 0 and x >= lb_w:
      hit_gid = self._hit_test_merge_bracket(y)
      if hit_gid is not None and hit_gid in self.merge_groups:
        grp = self.merge_groups[hit_gid]
        all_idx = sorted(
            id_to_idx[iid] for iid in grp["item_ids"] if iid in id_to_idx
        )
        if all_idx:
          a0, a1 = all_idx[0], all_idx[-1]
          br_slot = max(min_slot, max(a0, min(a1 + 1, raw_slot)))
          if moving_set and moving_set.issubset(set(grp["item_ids"])):
            act = "reorder_in_group"
          else:
            ok, _ = self._can_add_items_to_merge_group(hit_gid, moving_ids)
            act = "add_to_group" if ok else "invalid_group_add"
          line_y = self._compute_line_y_for_slot(
              br_slot, n, lb_h, target_gid=hit_gid, action=act
          )
          return br_slot, hit_gid, act, line_y

    # 轉檔中不更動既定合併群組成員，僅避開群組縫隙
    if self.is_running or not self.merge_groups:
      target_slot = self._snap_drop_slot_around_merge_groups(
          target_slot, moving_set
      )
      return (
          target_slot,
          None,
          "normal",
          self._compute_line_y_for_slot(target_slot, n, lb_h),
      )

    # 3. 利用各合併群組上下加寬邊界的中線 [top_mid, bot_mid] 精準判斷「群組內（含最頭／最尾）」
    for gid, grp in self.merge_groups.items():
      all_idx = sorted(
          id_to_idx[iid] for iid in grp["item_ids"] if iid in id_to_idx
      )
      if not all_idx:
        continue
      bounds = self._get_merge_group_visual_bounds(
          gid, first_vis_row, last_vis_row, lb_h
      )
      if bounds is None:
        continue
      top_y0, top_y1, top_mid, bot_y0, bot_y1, bot_mid = bounds
      if not (top_mid <= y <= bot_mid):
        continue

      a0, a1 = all_idx[0], all_idx[-1]
      if min_slot > a1 + 1:
        continue

      if y <= top_y1:
        inner_slot = a0
      elif y >= bot_y0:
        inner_slot = a1 + 1
      else:
        inner_slot = max(a0, min(a1 + 1, raw_slot))
      inner_slot = max(min_slot, min(a1 + 1, inner_slot))

      g_set = set(grp["item_ids"])
      rem_idx = [
          i for i in all_idx if self.queue_item_ids[i] not in moving_set
      ]

      if moving_set and moving_set.issubset(g_set):
        if not rem_idx:
          # 整組全選且落回原群組範圍內：保持群組完整
          return (
              inner_slot,
              gid,
              "normal",
              self._compute_line_y_for_slot(
                  inner_slot, n, lb_h, target_gid=gid, action="reorder_in_group"
              ),
          )
        return (
            inner_slot,
            gid,
            "reorder_in_group",
            self._compute_line_y_for_slot(
                inner_slot, n, lb_h, target_gid=gid, action="reorder_in_group"
            ),
        )

      if not rem_idx:
        continue

      ok, _ = self._can_add_items_to_merge_group(gid, moving_ids)
      act = "add_to_group" if ok else "invalid_group_add"
      return (
          inner_slot,
          gid,
          act,
          self._compute_line_y_for_slot(
              inner_slot, n, lb_h, target_gid=gid, action=act
          ),
      )

    # 4. 游標位於所有合併群組上下邊界之外：判定整組搬移、移出群組或一般排序
    src_gids = {
        gid
        for iid in moving_ids
        for gid in (self._find_merge_group_for_item_id(iid),)
        if gid is not None
    }
    if len(src_gids) == 1:
      src_gid = next(iter(src_gids))
      g_set = set(self.merge_groups[src_gid]["item_ids"])
      if moving_set == g_set:
        # 整組全選搬移至他處：保持合併群組完整
        return (
            target_slot,
            src_gid,
            "normal",
            self._compute_line_y_for_slot(
                target_slot, n, lb_h, target_gid=None, action="normal"
            ),
        )

    if src_gids:
      # 拖出合併群組上下邊界外 -> 立即標示為移出群組（無須跨越群組外相鄰檔案）
      return (
          target_slot,
          None,
          "remove_from_group",
          self._compute_line_y_for_slot(
              target_slot, n, lb_h, target_gid=None, action="remove_from_group"
          ),
      )

    return (
        target_slot,
        None,
        "normal",
        self._compute_line_y_for_slot(
            target_slot, n, lb_h, target_gid=None, action="normal"
        ),
    )

  def _update_drag_indicator(self, y: int, x: int | None = None):
    try:
      if x is None:
        x = self._drag_last_x
      target_slot, target_gid, action, line_y = self._resolve_drag_target(
          x, y, self._drag_moving_ids
      )
      self._drag_target_slot = target_slot
      self._drag_target_gid = target_gid
      self._drag_action = action

      new_hl_gid = (
          target_gid if action in ("add_to_group", "invalid_group_add") else None
      )
      new_hl_valid = action != "invalid_group_add"
      if (
          new_hl_gid != self._drag_highlight_gid
          or new_hl_valid != self._drag_highlight_valid
      ):
        self._drag_highlight_gid = new_hl_gid
        self._drag_highlight_valid = new_hl_valid
        self._redraw_merge_brackets()

      if action == "invalid_group_add":
        ind_color, ind_h = "#c62828", 3
        self._set_listbox_cursor("no")
      elif action == "add_to_group":
        ind_color, ind_h = "#0f8a2c", 3
        self._set_listbox_cursor("sb_v_double_arrow")
      elif action == "remove_from_group":
        ind_color, ind_h = "#d96b1f", 2
        self._set_listbox_cursor("sb_v_double_arrow")
      else:
        ind_color, ind_h = "#0078d7", 2
        self._set_listbox_cursor("sb_v_double_arrow")

      if line_y is not None:
        ix0, iy0, _ix1, iy1, iw, _lb_h = self._get_listbox_inner_rect()
        clamped_y = max(iy0, min(max(iy0, iy1 - ind_h), line_y - 1))
        self._drop_indicator.configure(bg=ind_color)
        self._drop_indicator.place(
            x=ix0, y=clamped_y, width=iw, height=ind_h, bordermode="outside"
        )
        self._raise_overlay_widget(self._drop_indicator)
      else:
        self._drop_indicator.place_forget()
    except tk.TclError:
      pass

  def _drag_autoscroll_tick(self):
    self._drag_autoscroll_id = None
    self._drag_autoscroll_delay = 0
    if not self._drag_active:
      return
    try:
      lb_h = self.queue_listbox.winfo_height()
      y = self._drag_last_y
      x = self._drag_last_x
      step, delay_ms = compute_drag_autoscroll(y, lb_h)
      if step == 0:
        return

      top_frac, bot_frac = self.queue_listbox.yview()
      can_scroll = (step < 0 and top_frac > 0.0) or (step > 0 and bot_frac < 1.0)
      if can_scroll:
        self.queue_listbox.yview_scroll(step, "units")
        self._update_drag_indicator(y, x)
        next_delay = delay_ms
      else:
        self._update_drag_indicator(y, x)
        next_delay = 80

      self._drag_autoscroll_delay = next_delay
      self._drag_autoscroll_id = self.root.after(
          next_delay, self._drag_autoscroll_tick
      )
    except tk.TclError:
      pass

  def _on_queue_drag_motion(self, event):
    """拖拉中即時過濾可移動項目、更新插入指示線並依超界距離加速捲動"""
    if not self._drag_pending:
      return "break"

    try:
      self._drag_last_x = event.x
      self._drag_last_y = event.y
      if not self._drag_active and not self._drag_blocked_locked:
        if abs(event.y - self._drag_start_y) < 6:
          return "break"

        selected_files = self._get_selected_file_indices()
        movable_ids = [
            self.queue_item_ids[i]
            for i in selected_files
            if self._is_queue_item_movable(i)
        ]
        if not movable_ids:
          self._drag_blocked_locked = True
          self._set_listbox_cursor("no")
          return "break"

        self._drag_active = True
        self._drag_moving_ids = movable_ids
        self._drag_had_locked = len(movable_ids) < len(selected_files)
        self._set_listbox_cursor("sb_v_double_arrow")

      if self._drag_blocked_locked:
        return "break"

      if self._drag_active:
        self._update_drag_indicator(event.y, event.x)
        lb_h = self.queue_listbox.winfo_height()
        step, delay_ms = compute_drag_autoscroll(event.y, lb_h)
        if step == 0:
          self._cancel_drag_autoscroll()
        elif self._drag_autoscroll_id is None or delay_ms < self._drag_autoscroll_delay:
          self._cancel_drag_autoscroll()
          self._drag_autoscroll_delay = delay_ms
          self._drag_autoscroll_id = self.root.after(
              delay_ms, self._drag_autoscroll_tick
          )
      return "break"
    except tk.TclError:
      return None

  def _on_queue_button_release(self, _event):
    """放開滑鼠：提交重新排序（含拖入／拖出合併群組），或於未拖拉時切換為單選該項目"""
    if not self._drag_pending:
      return "break"

    was_active = self._drag_active
    was_blocked = self._drag_blocked_locked
    was_selected = self._drag_was_selected
    clicked_idx = self._drag_clicked_file_idx
    moving_ids = list(self._drag_moving_ids)
    target_slot = self._drag_target_slot
    target_gid = self._drag_target_gid
    drag_action = self._drag_action
    had_locked = self._drag_had_locked

    self._cancel_queue_drag()

    if was_active:
      if drag_action == "invalid_group_add":
        grp_res = (
            self._get_merge_group_resolution(target_gid)
            if target_gid is not None
            else None
        )
        w, h = grp_res if grp_res is not None else (0, 0)
        self.log(self.t("log_merge_drag_incompatible", w=w, h=h))
        return "break"
      if target_slot is not None:
        self._commit_queue_reorder(
            moving_ids,
            target_slot,
            had_locked,
            drag_action=drag_action,
            target_gid=target_gid,
        )
      return "break"

    if was_blocked:
      self.log(self.t("log_cannot_drag_locked"))
      return "break"

    if was_selected and clicked_idx is not None and 0 <= clicked_idx < len(self.queue_files):
      self._select_single_file(clicked_idx)
    return "break"

  def _get_merge_group_style(
      self, gid: int
  ) -> tuple[str, str, str, str]:
    """取得合併群組目前的 (線條色, 底色, 文字色, 標籤文字)，含狀態與拖拉高光"""
    grp = self.merge_groups[gid]
    st = grp.get("status", "pending")
    stroke, badge_bg, badge_fg = MERGE_GROUP_COLORS[
        grp.get("color_idx", 0) % len(MERGE_GROUP_COLORS)
    ]
    if st == "done":
      badge_txt = self.t("merge_badge_done")
      stroke, badge_bg, badge_fg = "#0f8a2c", "#e6f6ea", "#0b6b21"
    elif st == "merging":
      badge_txt = self.t("merge_badge_running")
      stroke, badge_bg, badge_fg = "#005fb8", "#e3f0fd", "#004b93"
    elif st == "failed":
      badge_txt = self.t("merge_badge_failed")
      stroke, badge_bg, badge_fg = "#c62828", "#fdeaea", "#9c1d1d"
    elif st == "skipped":
      badge_txt = self.t("merge_badge_skipped")
      stroke, badge_bg, badge_fg = "#b26a00", "#fdf3e1", "#8a5200"
    else:
      badge_txt = self.t("merge_badge")

    if self._drag_highlight_gid == gid:
      if self._drag_highlight_valid:
        stroke, badge_bg, badge_fg = "#0f8a2c", "#d8f5df", "#0b6b21"
      else:
        stroke, badge_bg, badge_fg = "#c62828", "#fde2e2", "#9c1d1d"
    return stroke, badge_bg, badge_fg, badge_txt

  def _get_listbox_bg(self) -> str:
    try:
      bg = self.queue_listbox.cget("bg")
      if bg:
        return str(bg)
    except Exception:
      pass
    return "#ffffff"

  def _sync_merge_border_row_styles(self):
    """主執行緒限定：同步 Listbox 內各合併群組上下留白邊界列底色（實際線條由精準裁切 Canvas 繪製）"""
    try:
      total_rows = self.queue_listbox.size()
      lb_bg = self._get_listbox_bg()
      for gid, (r_top, r_bot) in list(self._merge_to_lb_rows.items()):
        if gid not in self.merge_groups:
          continue
        for r in (r_top, r_bot):
          if 0 <= r < total_rows:
            self.queue_listbox.itemconfig(
                r,
                fg=lb_bg,
                bg=lb_bg,
                selectbackground=lb_bg,
                selectforeground=lb_bg,
            )
    except tk.TclError:
      pass

  def _rebuild_queue_listbox(self, select_item_ids: set[int] | None = None):
    """主執行緒限定：依目前資料與合併群組邊界重繪整個 Listbox 並保留捲動位置與指定選取"""
    try:
      self._hide_queue_hover_tip()
      yview = self.queue_listbox.yview()
      self._syncing_listbox_sel = True
      try:
        self.queue_listbox.delete(0, "end")
        self._lb_rows = []
        self._file_to_lb_rows = []
        self._merge_to_lb_rows = {}
        new_sel: set[int] = set()
        first_sel_row: int | None = None
        first_sel_file_idx: int | None = None

        id_to_idx = {iid: i for i, iid in enumerate(self.queue_item_ids)}
        start_of_group: dict[int, int] = {}
        end_of_group: dict[int, int] = {}
        for gid, grp in self.merge_groups.items():
          g_indices = sorted(
              id_to_idx[iid] for iid in grp["item_ids"] if iid in id_to_idx
          )
          if g_indices:
            start_of_group[g_indices[0]] = gid
            end_of_group[g_indices[-1]] = gid

        top_row_by_gid: dict[int, int] = {}

        for idx, (iid, name, info, status) in enumerate(
            zip(
                self.queue_item_ids,
                self.queue_display_names,
                self.queue_info_texts,
                self.queue_statuses,
            )
        ):
          if idx in start_of_group:
            gid = start_of_group[idx]
            lb_bg = self._get_listbox_bg()
            row_top = len(self._lb_rows)
            self.queue_listbox.insert("end", " ")
            self.queue_listbox.itemconfig(
                row_top,
                fg=lb_bg,
                bg=lb_bg,
                selectbackground=lb_bg,
                selectforeground=lb_bg,
            )
            self._lb_rows.append(("merge_top", gid))
            top_row_by_gid[gid] = row_top

          _, name_fg, info_fg = QUEUE_STATUS_STYLE.get(
              status, ("", "", "#666666")
          )
          bg = QUEUE_ROW_BG[idx % 2]
          row_name = len(self._lb_rows)
          row_info = row_name + 1
          self.queue_listbox.insert("end", self._format_queue_name_row(status, name))
          self.queue_listbox.insert("end", f"  {info}")
          self.queue_listbox.itemconfig(row_name, fg=name_fg, bg=bg)
          self.queue_listbox.itemconfig(row_info, fg=info_fg, bg=bg)
          self._lb_rows.append(("file_name", idx))
          self._lb_rows.append(("file_info", idx))
          self._file_to_lb_rows.append((row_name, row_info))

          if select_item_ids and iid in select_item_ids:
            new_sel.add(row_name)
            new_sel.add(row_info)
            if first_sel_row is None:
              first_sel_row = row_name
              first_sel_file_idx = idx

          if idx in end_of_group:
            gid = end_of_group[idx]
            lb_bg = self._get_listbox_bg()
            row_bot = len(self._lb_rows)
            self.queue_listbox.insert("end", " ")
            self.queue_listbox.itemconfig(
                row_bot,
                fg=lb_bg,
                bg=lb_bg,
                selectbackground=lb_bg,
                selectforeground=lb_bg,
            )
            self._lb_rows.append(("merge_bottom", gid))
            if gid in top_row_by_gid:
              self._merge_to_lb_rows[gid] = (top_row_by_gid[gid], row_bot)

        for r in sorted(new_sel):
          self.queue_listbox.selection_set(r)
        if first_sel_row is not None:
          self.queue_listbox.activate(first_sel_row)
          self.queue_listbox.selection_anchor(first_sel_row)
          self._selection_anchor_file_idx = first_sel_file_idx
        else:
          self._selection_anchor_file_idx = None
        self._prev_lb_sel = new_sel
      finally:
        self._syncing_listbox_sel = False

      self.queue_listbox.yview_moveto(yview[0])
      self._update_queue_header()
      self._update_queue_toolbar_states()
      self._sync_inline_progress_overlays()
      self._redraw_merge_brackets()
    except tk.TclError:
      pass

  def _commit_queue_reorder(
      self,
      moving_item_ids: list[int],
      target_slot: int,
      had_locked: bool = False,
      drag_action: str | None = None,
      target_gid: int | None = None,
  ):
    """原子化重排清單與執行中批次佇列，並支援拖拉新增／移除合併群組成員（不解除原群組）"""
    moved_ids: list[int] = []
    skipped_mid_drag = False
    reordered_during_run = False

    # 若為拖入既有合併群組，先重跑一次完整合併條件檢查（解析度一致）
    if (
        drag_action == "add_to_group"
        and target_gid is not None
        and not self.is_running
    ):
      ok_merge, grp_res = self._can_add_items_to_merge_group(
          target_gid, moving_item_ids
      )
      if not ok_merge:
        w, h = grp_res if grp_res is not None else (0, 0)
        self.log(self.t("log_merge_drag_incompatible", w=w, h=h))
        return

    with self._batch_lock:
      batch_active = self._batch_active and not self.stop_event.is_set()
      queued_ids = {t[0] for t in self._batch_tasks} if batch_active else set()
      current_ids = set(self._batch_current_item_ids) if batch_active else set()

      n = len(self.queue_files)
      valid_moving_indices: list[int] = []
      for iid in moving_item_ids:
        idx = self._find_queue_index_by_id(iid)
        if idx is None:
          continue
        st = self.queue_statuses[idx]
        if batch_active:
          is_mov = (
              (st == "pending")
              and (iid not in current_ids)
              and (iid in queued_ids)
          )
        else:
          is_mov = st in ("pending", "failed", "skipped")
        if is_mov:
          valid_moving_indices.append(idx)
        else:
          skipped_mid_drag = True

      if not valid_moving_indices:
        if skipped_mid_drag:
          self.log(self.t("log_cannot_reorder_started"))
        return

      valid_moving_indices.sort()
      moving_set = set(valid_moving_indices)
      remaining_indices = [i for i in range(n) if i not in moving_set]

      locked_remaining: list[int] = []
      for i in remaining_indices:
        iid = self.queue_item_ids[i]
        st = self.queue_statuses[i]
        if batch_active:
          is_mov = (
              (st == "pending")
              and (iid not in current_ids)
              and (iid in queued_ids)
          )
        else:
          is_mov = st in ("pending", "failed", "skipped")
        if not is_mov:
          locked_remaining.append(i)

      min_slot = (max(locked_remaining) + 1) if locked_remaining else 0
      clamped_slot = max(min_slot, min(n, target_slot))
      if batch_active or drag_action is None:
        clamped_slot = self._snap_drop_slot_around_merge_groups(
            clamped_slot, {self.queue_item_ids[i] for i in valid_moving_indices}
        )
      insert_pos = sum(1 for i in remaining_indices if i < clamped_slot)
      new_order = (
          remaining_indices[:insert_pos]
          + valid_moving_indices
          + remaining_indices[insert_pos:]
      )

      moved_ids = [self.queue_item_ids[i] for i in valid_moving_indices]
      membership_changing = (not batch_active) and (
          drag_action in ("add_to_group", "remove_from_group")
      )
      if new_order == list(range(n)) and not membership_changing:
        return

      if new_order != list(range(n)):
        self.queue_item_ids = [self.queue_item_ids[i] for i in new_order]
        self.queue_files = [self.queue_files[i] for i in new_order]
        self.queue_display_names = [
            self.queue_display_names[i] for i in new_order
        ]
        self.queue_info_texts = [self.queue_info_texts[i] for i in new_order]
        self.queue_detected_fps = [self.queue_detected_fps[i] for i in new_order]
        self.queue_frame_durations = [
            self.queue_frame_durations[i] for i in new_order
        ]
        self.queue_meta_raw = [self.queue_meta_raw[i] for i in new_order]
        self.queue_media_extra = [
            self.queue_media_extra[i] for i in new_order
        ]
        self.queue_statuses = [self.queue_statuses[i] for i in new_order]

      if batch_active:
        self._batch_tasks = deque(
            (
                self.queue_item_ids[i],
                self.queue_files[i],
                self.queue_detected_fps[i],
                self.queue_frame_durations[i],
            )
            for i in range(n)
            if self.queue_item_ids[i] in queued_ids
        )
        reordered_during_run = True

    # 更新合併群組成員歸屬（移出成員時不解除原合併群組）
    added_to_name: str | None = None
    removed_from_merge_cnt = 0
    moved_id_set = set(moved_ids)
    if not self.is_running and self.merge_groups:
      if drag_action == "add_to_group" and target_gid in self.merge_groups:
        for gid in list(self.merge_groups.keys()):
          if gid == target_gid:
            continue
          old_len = len(self.merge_groups[gid]["item_ids"])
          remain = [
              iid
              for iid in self.merge_groups[gid]["item_ids"]
              if iid not in moved_id_set
          ]
          if len(remain) != old_len:
            if not remain:
              self.merge_groups.pop(gid, None)
            else:
              self.merge_groups[gid]["item_ids"] = remain
              self.merge_groups[gid]["status"] = "pending"
        tgrp = self.merge_groups[target_gid]
        for iid in moved_ids:
          if iid not in tgrp["item_ids"]:
            tgrp["item_ids"].append(iid)
        tgrp["status"] = "pending"
      elif drag_action == "remove_from_group":
        for gid in list(self.merge_groups.keys()):
          old_ids = self.merge_groups[gid]["item_ids"]
          remain = [iid for iid in old_ids if iid not in moved_id_set]
          diff = len(old_ids) - len(remain)
          if diff > 0:
            removed_from_merge_cnt += diff
            if not remain:
              self.merge_groups.pop(gid, None)
            else:
              self.merge_groups[gid]["item_ids"] = remain
              self.merge_groups[gid]["status"] = "pending"
      elif drag_action is None:
        # 例如右鍵「移到待轉最前 / 最後」：若僅移動群組內部分項目導致分離，僅將被移項目移出群組，不解除原群組
        id_to_idx_now = {iid: i for i, iid in enumerate(self.queue_item_ids)}
        for gid in list(self.merge_groups.keys()):
          g_ids = self.merge_groups[gid]["item_ids"]
          if any(iid in moved_id_set for iid in g_ids) and not set(
              g_ids
          ).issubset(moved_id_set):
            pos_all = sorted(
                id_to_idx_now[iid] for iid in g_ids if iid in id_to_idx_now
            )
            if pos_all and (pos_all[-1] - pos_all[0] + 1 != len(pos_all)):
              remain = [iid for iid in g_ids if iid not in moved_id_set]
              removed_from_merge_cnt += len(g_ids) - len(remain)
              if not remain:
                self.merge_groups.pop(gid, None)
              else:
                self.merge_groups[gid]["item_ids"] = remain
                self.merge_groups[gid]["status"] = "pending"

    self._sync_merge_groups_after_queue_change()
    if drag_action == "add_to_group" and target_gid in self.merge_groups:
      added_to_name = str(self.merge_groups[target_gid]["output_name"])

    self._rebuild_queue_listbox(select_item_ids=set(moved_ids))
    if not self.is_running:
      self._sync_selection_preview()
    if added_to_name is not None:
      self.log(
          self.t(
              "log_merge_drag_added", count=len(moved_ids), name=added_to_name
          )
      )
    elif removed_from_merge_cnt > 0:
      self.log(
          self.t("log_merge_drag_removed", count=removed_from_merge_cnt)
      )

    if reordered_during_run or had_locked or skipped_mid_drag:
      skip_note = (
          self.t("log_reorder_skip_note")
          if (had_locked or skipped_mid_drag)
          else ""
      )
      self.log(
          self.t("log_reordered", count=len(moved_ids), skip_note=skip_note)
      )

  def _update_queue_header(self):
    total = len(self.queue_files)
    if total == 0 and self._append_scan_count > 0:
      self.queue_frame.configure(text=self.t("frame_queue_scanning"))
      return
    done_count = sum(1 for s in self.queue_statuses if s == "done")
    suffix = (
        self.t("queue_append_scanning") if self._append_scan_count > 0 else ""
    )
    if done_count > 0:
      self.queue_frame.configure(
          text=self.t(
              "frame_queue_done", done=done_count, total=total, suffix=suffix
          )
      )
    else:
      self.queue_frame.configure(
          text=self.t("frame_queue_count", total=total, suffix=suffix)
      )

  def _update_remove_btn_state(self):
    try:
      has_removable = any(
          self._is_queue_item_removable(i)
          for i in self._get_selected_file_indices()
      )
      state = "normal" if has_removable else "disabled"
      self.btn_remove_selected.configure(state=state)
    except tk.TclError:
      pass

  def _update_clear_done_btn_state(self):
    try:
      has_done = any(s == "done" for s in self.queue_statuses)
      state = "normal" if has_done else "disabled"
      self.btn_clear_done.configure(state=state)
    except tk.TclError:
      pass

  def _update_save_load_btn_state(self):
    try:
      has_files = bool(self.queue_files)
      save_state = "normal" if (not self.is_running and has_files) else "disabled"
      load_state = "normal" if (not self.is_running) else "disabled"
      self.btn_save_queue.configure(state=save_state)
      self.btn_load_queue.configure(state=load_state)
    except tk.TclError:
      pass

  def _update_queue_toolbar_states(self):
    self._update_remove_btn_state()
    self._update_clear_done_btn_state()
    self._update_save_load_btn_state()
    self._update_merge_btn_state()
    self._update_audio_controls_state()

  # ================= 檔案合併群組管理、視覺連線與命名視窗 =================
  def _get_queue_item_resolution(self, idx: int) -> tuple[int, int] | None:
    """取得清單第 idx 筆檔案的解析度 (w, h)，無法辨識時回傳 None"""
    if not (0 <= idx < len(self.queue_files)):
      return None
    if idx < len(self.queue_meta_raw):
      mr = self.queue_meta_raw[idx]
      if mr is not None and mr[0] and mr[1]:
        return int(mr[0]), int(mr[1])
    if idx < len(self.queue_info_texts):
      first_part = self.queue_info_texts[idx].split(" | ", 1)[0].strip()
      if "x" in first_part:
        parts = first_part.split("x", 1)
        if parts[0].isdigit() and parts[1].isdigit():
          w_val, h_val = int(parts[0]), int(parts[1])
          if w_val > 0 and h_val > 0:
            return w_val, h_val
    return None

  def _find_merge_group_for_item_id(self, item_id: int) -> int | None:
    for gid, grp in self.merge_groups.items():
      if item_id in grp["item_ids"]:
        return gid
    return None

  def _get_merge_groups_for_indices(self, indices: list[int]) -> list[int]:
    gids: list[int] = []
    seen: set[int] = set()
    for idx in indices:
      if 0 <= idx < len(self.queue_item_ids):
        gid = self._find_merge_group_for_item_id(self.queue_item_ids[idx])
        if gid is not None and gid not in seen:
          seen.add(gid)
          gids.append(gid)
    return gids

  def _get_queue_item_output_resolution(
      self, idx: int
  ) -> tuple[int, int] | None:
    """依目前輸出比例／目標解析度設定計算清單第 idx 筆檔案之實際輸出解析度 (w, h)"""
    src_res = self._get_queue_item_resolution(idx)
    if src_res is None:
      return None
    return compute_output_dimensions(
        src_res[0],
        src_res[1],
        scale_pct=self.scale_pct,
        target_res=(self.saved_target_res if self.use_target_res else None),
        keep_aspect=self.target_res_keep_aspect,
    )

  def _can_merge_selected(self) -> bool:
    """多選至少 2 個檔案且實際目標輸出解析度完全相同（非轉檔中）時回傳 True"""
    if self.is_running:
      return False
    selected = self._get_selected_file_indices()
    if len(selected) < 2:
      return False
    first_res: tuple[int, int] | None = None
    for idx in selected:
      res = self._get_queue_item_output_resolution(idx)
      if res is None:
        return False
      if first_res is None:
        first_res = res
      elif res != first_res:
        return False
    return first_res is not None

  def _get_exact_selected_merge_group_id(self) -> int | None:
    """若目前選取項目恰好等於某一個既有合併群組的全部成員，回傳該群組 gid，否則回傳 None"""
    if not self.merge_groups:
      return None
    selected = self._get_selected_file_indices()
    if not selected:
      return None
    sel_ids = {
        self.queue_item_ids[i]
        for i in selected
        if 0 <= i < len(self.queue_item_ids)
    }
    if not sel_ids:
      return None
    for gid, grp in self.merge_groups.items():
      g_ids = set(grp["item_ids"])
      if g_ids and g_ids == sel_ids:
        return gid
    return None

  def _update_merge_btn_state(self):
    try:
      if self._get_exact_selected_merge_group_id() is not None:
        self.btn_merge_selected.configure(
            text=self.t("btn_unmerge_selected"),
            state="disabled" if self.is_running else "normal",
        )
      else:
        self.btn_merge_selected.configure(
            text=self.t("btn_merge_selected"),
            state="normal" if self._can_merge_selected() else "disabled",
        )
    except tk.TclError:
      pass

  def on_merge_button_click(self):
    """工具列合併按鈕：全選單一既有合併群組時執行取消合併，其餘情況執行合併設定"""
    if self.is_running:
      return
    if self._get_exact_selected_merge_group_id() is not None:
      self.unmerge_selected_in_queue()
    else:
      self.merge_selected_in_queue()

  def _get_merge_group_resolution(self, gid: int) -> tuple[int, int] | None:
    """取得合併群組目前的基準目標輸出解析度 (w, h)"""
    grp = self.merge_groups.get(gid)
    if grp is None:
      return None
    id_to_idx = {iid: i for i, iid in enumerate(self.queue_item_ids)}
    for iid in grp["item_ids"]:
      idx = id_to_idx.get(iid)
      if idx is not None:
        res = self._get_queue_item_output_resolution(idx)
        if res is not None:
          return res
    return None

  def _can_add_items_to_merge_group(
      self, gid: int, item_ids: list[int]
  ) -> tuple[bool, tuple[int, int] | None]:
    """拖入檔案至合併群組時重新執行合併條件檢查：全部現有成員與新增項目皆須具相同有效目標輸出解析度"""
    if self.is_running or gid not in self.merge_groups or not item_ids:
      return False, None
    grp = self.merge_groups[gid]
    grp_res = self._get_merge_group_resolution(gid)
    if grp_res is None:
      return False, None
    id_to_idx = {iid: i for i, iid in enumerate(self.queue_item_ids)}
    check_ids = list(dict.fromkeys(list(grp["item_ids"]) + list(item_ids)))
    for iid in check_ids:
      idx = id_to_idx.get(iid)
      if idx is None:
        return False, grp_res
      res = self._get_queue_item_output_resolution(idx)
      if res is None or res != grp_res:
        return False, grp_res
    return True, grp_res

  def _refresh_merge_group_default_name(self, gid: int):
    """若該合併群組未自訂檔名，依目前首個檔案自動更新為「第一個檔案+_merged.mp4」並避開衝突"""
    grp = self.merge_groups.get(gid)
    if grp is None or grp.get("custom_name", False):
      return
    id_to_idx = {iid: i for i, iid in enumerate(self.queue_item_ids)}
    ordered_paths = [
        self.queue_files[id_to_idx[iid]]
        for iid in grp["item_ids"]
        if iid in id_to_idx
    ]
    if not ordered_paths:
      return
    other_paths = self._get_other_merge_target_paths(exclude_group_id=gid)
    grp["output_name"] = suggest_merged_filename(
        ordered_paths, Path(grp["output_dir"]), reserved_paths=other_paths
    )

  def _snap_drop_slot_around_merge_groups(
      self, target_slot: int, moving_ids: set[int]
  ) -> int:
    """避免將外部項目拖放插入其他既有合併群組的縫隙中而意外拆散群組"""
    if not self.merge_groups:
      return target_slot
    id_to_idx = {iid: i for i, iid in enumerate(self.queue_item_ids)}
    for grp in self.merge_groups.values():
      g_ids = grp["item_ids"]
      if any(iid in moving_ids for iid in g_ids):
        continue
      g_indices = sorted(id_to_idx[iid] for iid in g_ids if iid in id_to_idx)
      if len(g_indices) < 2:
        continue
      g_start, g_end = g_indices[0], g_indices[-1]
      if g_start < target_slot <= g_end:
        mid = (g_start + g_end + 1) / 2.0
        target_slot = g_start if target_slot < mid else (g_end + 1)
    return target_slot

  def _sync_merge_groups_after_queue_change(self) -> int:
    """清單重排或刪減後校準所有合併群組順序與預設檔名；移除檔案時保留合併群組（僅於 0 檔時清除）"""
    if not self.merge_groups:
      return 0
    id_to_idx = {iid: i for i, iid in enumerate(self.queue_item_ids)}
    to_delete: list[int] = []
    for gid, grp in list(self.merge_groups.items()):
      present = [iid for iid in grp["item_ids"] if iid in id_to_idx]
      if not present:
        to_delete.append(gid)
        continue
      present.sort(key=lambda iid: id_to_idx[iid])
      grp["item_ids"] = present
      first_id = present[0]
      if not grp.get("custom_name", False):
        if grp.get("_name_first_id") != first_id:
          self._refresh_merge_group_default_name(gid)
      grp["_name_first_id"] = first_id
    for gid in to_delete:
      self.merge_groups.pop(gid, None)
    return len(to_delete)

  def _set_merge_group_status(self, group_id: int, status: str):
    """背景執行緒安全呼叫：更新合併群組右側標籤狀態"""
    def _apply():
      grp = self.merge_groups.get(group_id)
      if grp is not None:
        grp["status"] = status
        self._redraw_merge_brackets()

    self._safe_ui_after(0, _apply)

  def _get_other_merge_target_paths(
      self, exclude_group_id: int | None = None
  ) -> set[Path]:
    paths: set[Path] = set()
    for gid, grp in self.merge_groups.items():
      if exclude_group_id is not None and gid == exclude_group_id:
        continue
      paths.add(Path(grp["output_dir"]) / grp["output_name"])
    return paths

  def _open_merge_dialog(
      self,
      item_ids: list[int],
      resolution: tuple[int, int],
      editing_group_id: int | None = None,
  ) -> dict | None:
    """顯示合併檔名與設定對話框：自動提供無衝突建議檔名，並即時檢查與提醒檔名衝突"""
    id_to_idx = {iid: i for i, iid in enumerate(self.queue_item_ids)}
    ordered_paths = [
        self.queue_files[id_to_idx[iid]]
        for iid in item_ids
        if iid in id_to_idx
    ]
    ordered_names = [
        self.queue_display_names[id_to_idx[iid]]
        for iid in item_ids
        if iid in id_to_idx
    ]
    min_required = 1 if editing_group_id is not None else 2
    if len(ordered_paths) < min_required:
      return None

    other_group_paths = self._get_other_merge_target_paths(
        exclude_group_id=editing_group_id
    )
    if editing_group_id is not None and editing_group_id in self.merge_groups:
      cur_grp = self.merge_groups[editing_group_id]
      init_dir = Path(cur_grp["output_dir"])
      init_name = str(cur_grp["output_name"])
      init_del = bool(cur_grp.get("delete_parts", self.merge_delete_parts))
    else:
      init_dir = ordered_paths[0].parent
      init_name = suggest_merged_filename(
          ordered_paths, init_dir, reserved_paths=other_group_paths
      )
      init_del = bool(self.merge_delete_parts)

    dlg = tk.Toplevel(self.root)
    dlg.title(self.t("dlg_merge_title"))
    dlg.transient(self.root)
    dlg.resizable(True, False)
    dlg.minsize(480, 310)

    result: dict | None = None
    dir_var = tk.StringVar(value=str(init_dir))
    name_var = tk.StringVar(value=init_name)
    del_parts_var = tk.BooleanVar(value=init_del)
    status_var = tk.StringVar(value="")

    body = ttk.Frame(dlg, padding=12)
    body.pack(fill="both", expand=True)

    ttk.Label(
        body,
        text=self.t(
            "dlg_merge_summary",
            count=len(ordered_paths),
            w=resolution[0],
            h=resolution[1],
        ),
        font=(self.ui_font_family, 9, "bold"),
    ).pack(anchor="w", pady=(0, 6))

    # 預覽將依序合併的檔案清單
    list_frame = ttk.Frame(body)
    list_frame.pack(fill="x", pady=(0, 8))
    preview_lb = tk.Listbox(
        list_frame,
        height=min(6, max(3, len(ordered_names))),
        font=self.ui_font,
        activestyle="none",
        exportselection=False,
    )
    preview_sb = ttk.Scrollbar(
        list_frame, orient="vertical", command=preview_lb.yview
    )
    preview_lb.configure(yscrollcommand=preview_sb.set)
    preview_lb.pack(side="left", fill="x", expand=True)
    preview_sb.pack(side="right", fill="y")
    for seq, nm in enumerate(ordered_names, start=1):
      preview_lb.insert("end", f"{seq}. {nm}")

    # 輸出資料夾選擇列
    dir_row = ttk.Frame(body)
    dir_row.pack(fill="x", pady=(0, 6))
    ttk.Label(dir_row, text=self.t("dlg_merge_dir"), width=12).pack(side="left")
    entry_out_dir = ttk.Entry(dir_row, textvariable=dir_var)
    entry_out_dir.pack(side="left", fill="x", expand=True, padx=(0, 6))

    def _browse_out_dir():
      cur_d = dir_var.get().strip()
      kw = {"initialdir": cur_d} if cur_d and Path(cur_d).is_dir() else {}
      chosen = filedialog.askdirectory(parent=dlg, **kw)
      if chosen:
        dir_var.set(chosen)

    ttk.Button(
        dir_row, text=self.t("btn_browse"), command=_browse_out_dir
    ).pack(side="left")

    # 合併輸出檔名輸入列 + 自動命名鈕
    name_row = ttk.Frame(body)
    name_row.pack(fill="x", pady=(0, 4))
    ttk.Label(name_row, text=self.t("dlg_merge_filename"), width=12).pack(
        side="left"
    )
    entry_name = ttk.Entry(name_row, textvariable=name_var)
    entry_name.pack(side="left", fill="x", expand=True, padx=(0, 6))

    def _auto_fill_name():
      out_d = Path(dir_var.get().strip()) if dir_var.get().strip() else init_dir
      name_var.set(
          suggest_merged_filename(
              ordered_paths, out_d, reserved_paths=other_group_paths
          )
      )
      entry_name.focus_set()
      entry_name.select_range(0, "end")

    ttk.Button(
        name_row, text=self.t("dlg_merge_auto_name"), command=_auto_fill_name
    ).pack(side="left")

    # 即時檔名驗證與衝突提示列
    lbl_status = tk.Label(
        body,
        textvariable=status_var,
        anchor="w",
        justify="left",
        font=self.ui_font,
        fg="#555555",
        wraplength=460,
    )
    lbl_status.pack(fill="x", pady=(2, 6))

    ttk.Checkbutton(
        body,
        text=self.t("dlg_merge_delete_parts"),
        variable=del_parts_var,
    ).pack(anchor="w", pady=(0, 10))

    # 底部按鈕列
    btn_row = ttk.Frame(body)
    btn_row.pack(fill="x")

    btn_ok = ttk.Button(btn_row, text=self.t("dlg_merge_ok"), width=10)
    btn_cancel = ttk.Button(
        btn_row, text=self.t("dlg_merge_cancel"), width=10, command=dlg.destroy
    )
    btn_cancel.pack(side="right", padx=(6, 0))
    btn_ok.pack(side="right")

    if editing_group_id is not None:
      def _on_unmerge():
        nonlocal result
        result = {"action": "unmerge"}
        dlg.destroy()

      ttk.Button(
          btn_row, text=self.t("dlg_merge_unmerge"), command=_on_unmerge
      ).pack(side="left")

    member_mp4_keys = set()
    for p in ordered_paths:
      for cand_p in (p, get_default_output_mp4_path(p)):
        try:
          member_mp4_keys.add(os.path.normcase(str(cand_p.resolve())))
        except OSError:
          member_mp4_keys.add(os.path.normcase(str(cand_p)))

    other_group_keys = set()
    for gp in other_group_paths:
      try:
        other_group_keys.add(os.path.normcase(str(gp.resolve())))
      except OSError:
        other_group_keys.add(os.path.normcase(str(gp)))

    policy_label = self.conflict_var.get()

    def _validate(*_args) -> bool:
      raw_nm = name_var.get().strip()
      if not raw_nm or raw_nm.rstrip(" .") in ("", ".mp4", ".MP4"):
        status_var.set(self.t("dlg_merge_err_empty"))
        lbl_status.configure(fg="#c62828")
        btn_ok.configure(state="disabled")
        return False
      if has_invalid_filename_chars(raw_nm):
        status_var.set(self.t("dlg_merge_err_invalid"))
        lbl_status.configure(fg="#c62828")
        btn_ok.configure(state="disabled")
        return False

      norm_name = sanitize_mp4_filename(raw_nm)
      out_d = Path(dir_var.get().strip()) if dir_var.get().strip() else init_dir
      target = out_d / norm_name
      try:
        target_key = os.path.normcase(str(target.resolve()))
      except OSError:
        target_key = os.path.normcase(str(target))

      btn_ok.configure(state="normal")
      if target_key in other_group_keys:
        status_var.set(
            self.t("dlg_merge_warn_other_group", policy=policy_label)
        )
        lbl_status.configure(fg="#b26a00")
      elif target_key in member_mp4_keys:
        status_var.set(self.t("dlg_merge_warn_member", policy=policy_label))
        lbl_status.configure(fg="#b26a00")
      elif target.exists():
        status_var.set(self.t("dlg_merge_warn_exists", policy=policy_label))
        lbl_status.configure(fg="#b26a00")
      else:
        status_var.set(self.t("dlg_merge_ok_path", path=target))
        lbl_status.configure(fg="#2e7d32")
      return True

    def _on_ok(_event=None):
      nonlocal result
      if not _validate():
        return
      out_d = Path(dir_var.get().strip()) if dir_var.get().strip() else init_dir
      norm_name = sanitize_mp4_filename(name_var.get().strip())
      auto_default = suggest_merged_filename(
          ordered_paths, out_d, reserved_paths=other_group_paths
      )
      is_custom = norm_name.casefold() != auto_default.casefold()
      result = {
          "action": "save",
          "output_dir": out_d,
          "output_name": norm_name,
          "delete_parts": bool(del_parts_var.get()),
          "custom_name": is_custom,
      }
      dlg.destroy()

    btn_ok.configure(command=_on_ok)
    name_var.trace_add("write", _validate)
    dir_var.trace_add("write", _validate)
    dlg.bind("<Return>", _on_ok)
    dlg.bind("<Escape>", lambda _e: dlg.destroy())
    _validate()

    # 置中顯示於主視窗上方
    dlg.update_idletasks()
    try:
      dw = max(480, dlg.winfo_reqwidth())
      dh = dlg.winfo_reqheight()
      px = self.root.winfo_rootx() + (self.root.winfo_width() - dw) // 2
      py = self.root.winfo_rooty() + (self.root.winfo_height() - dh) // 2
      dlg.geometry(f"{dw}x{dh}+{max(0, px)}+{max(0, py)}")
    except tk.TclError:
      pass

    entry_name.focus_set()
    dot_pos = name_var.get().lower().rfind(".mp4")
    entry_name.select_range(0, dot_pos if dot_pos > 0 else "end")
    dlg.grab_set()
    self.root.wait_window(dlg)
    return result

  def merge_selected_in_queue(self):
    """將多選且解析度相同的檔案重新排序為相鄰並連結為合併群組"""
    if not self._can_merge_selected():
      return

    selected_indices = self._get_selected_file_indices()
    selected_ids = [self.queue_item_ids[i] for i in selected_indices]
    resolution = self._get_queue_item_output_resolution(selected_indices[0])
    if resolution is None:
      return

    # 若選取項目恰好等於某既有合併群組，直接進入編輯模式
    editing_gid: int | None = None
    sel_set = set(selected_ids)
    for gid, grp in self.merge_groups.items():
      if set(grp["item_ids"]) == sel_set:
        editing_gid = gid
        break

    dialog_res = self._open_merge_dialog(
        selected_ids, resolution, editing_group_id=editing_gid
    )
    if not dialog_res:
      return

    if dialog_res.get("action") == "unmerge" and editing_gid is not None:
      self.merge_groups.pop(editing_gid, None)
      self._rebuild_queue_listbox(select_item_ids=set(selected_ids))
      self.log(self.t("log_merge_group_removed", count=1))
      return

    self.merge_delete_parts = bool(dialog_res["delete_parts"])
    out_dir = Path(dialog_res["output_dir"])
    out_name = str(dialog_res["output_name"])
    is_custom_name = bool(dialog_res.get("custom_name", False))

    if editing_gid is not None and editing_gid in self.merge_groups:
      grp = self.merge_groups[editing_gid]
      grp["output_dir"] = out_dir
      grp["output_name"] = out_name
      grp["delete_parts"] = self.merge_delete_parts
      grp["custom_name"] = is_custom_name
      grp["status"] = "pending"
      self._redraw_merge_brackets()
      self.log(self.t("log_merge_group_updated", name=out_name))
      return

    # 從任何重疊的舊群組抽離選取項目（移除檔案時不解除原群組，僅於 0 檔時清除）
    for gid in list(self.merge_groups.keys()):
      remain = [iid for iid in self.merge_groups[gid]["item_ids"] if iid not in sel_set]
      if not remain:
        self.merge_groups.pop(gid, None)
      else:
        self.merge_groups[gid]["item_ids"] = remain

    # 重新排序：將多選檔案依目前順序集中排列於最前選取位置，使其相鄰並保留其他群組連續
    n = len(self.queue_files)
    moving_indices = sorted(selected_indices)
    moving_set = set(moving_indices)
    anchor_idx = moving_indices[0]
    remaining_indices = [i for i in range(n) if i not in moving_set]
    insert_pos = sum(1 for i in remaining_indices if i < anchor_idx)
    new_order = (
        remaining_indices[:insert_pos]
        + moving_indices
        + remaining_indices[insert_pos:]
    )

    if new_order != list(range(n)):
      self.queue_item_ids = [self.queue_item_ids[i] for i in new_order]
      self.queue_files = [self.queue_files[i] for i in new_order]
      self.queue_display_names = [
          self.queue_display_names[i] for i in new_order
      ]
      self.queue_info_texts = [self.queue_info_texts[i] for i in new_order]
      self.queue_detected_fps = [self.queue_detected_fps[i] for i in new_order]
      self.queue_frame_durations = [
          self.queue_frame_durations[i] for i in new_order
      ]
      self.queue_meta_raw = [self.queue_meta_raw[i] for i in new_order]
      self.queue_media_extra = [
          self.queue_media_extra[i] for i in new_order
      ]
      self.queue_statuses = [self.queue_statuses[i] for i in new_order]

    self._next_merge_group_id += 1
    new_gid = self._next_merge_group_id
    used_colors = {g.get("color_idx", 0) for g in self.merge_groups.values()}
    color_idx = next(
        (c for c in range(len(MERGE_GROUP_COLORS)) if c not in used_colors),
        (new_gid - 1) % len(MERGE_GROUP_COLORS),
    )
    self.merge_groups[new_gid] = {
        "id": new_gid,
        "item_ids": list(selected_ids),
        "output_dir": out_dir,
        "output_name": out_name,
        "delete_parts": self.merge_delete_parts,
        "custom_name": is_custom_name,
        "_name_first_id": selected_ids[0] if selected_ids else None,
        "color_idx": color_idx,
        "status": "pending",
    }

    self._sync_merge_groups_after_queue_change()
    self._rebuild_queue_listbox(select_item_ids=set(selected_ids))
    self._save_config()
    self.log(
        self.t(
            "log_merge_group_set", count=len(selected_ids), name=out_name
        )
    )

  def edit_merge_group(self, group_id: int):
    """開啟既有合併群組的編輯對話框（可更改輸出檔名、資料夾或取消合併）"""
    if self.is_running or group_id not in self.merge_groups:
      return
    grp = self.merge_groups[group_id]
    item_ids = list(grp["item_ids"])
    first_idx = self._find_queue_index_by_id(item_ids[0]) if item_ids else None
    if first_idx is None:
      return
    res = self._get_queue_item_output_resolution(first_idx) or (0, 0)
    dialog_res = self._open_merge_dialog(
        item_ids, res, editing_group_id=group_id
    )
    if not dialog_res:
      return
    if dialog_res.get("action") == "unmerge":
      self.merge_groups.pop(group_id, None)
      self._rebuild_queue_listbox(select_item_ids=set(item_ids))
      self.log(self.t("log_merge_group_removed", count=1))
      return
    self.merge_delete_parts = bool(dialog_res["delete_parts"])
    grp["output_dir"] = Path(dialog_res["output_dir"])
    grp["output_name"] = str(dialog_res["output_name"])
    grp["delete_parts"] = self.merge_delete_parts
    grp["custom_name"] = bool(dialog_res.get("custom_name", False))
    grp["status"] = "pending"
    self._redraw_merge_brackets()
    self._save_config()
    self.log(self.t("log_merge_group_updated", name=grp["output_name"]))

  def unmerge_selected_in_queue(self):
    """解除目前選取檔案所屬的所有合併群組"""
    if self.is_running:
      return
    sel_indices = self._get_selected_file_indices()
    sel_ids = {self.queue_item_ids[i] for i in sel_indices}
    gids = self._get_merge_groups_for_indices(sel_indices)
    if not gids:
      return
    for gid in gids:
      self.merge_groups.pop(gid, None)
    self._rebuild_queue_listbox(select_item_ids=sel_ids)
    self.log(self.t("log_merge_group_removed", count=len(gids)))

  def _clear_all_merge_overlays(self):
    """主執行緒限定：銷毀所有覆蓋於清單上的合併邊界與右側大括號元件"""
    overlays = getattr(self, "_merge_overlays", None)
    if not overlays:
      return
    for parts in list(overlays.values()):
      for w in parts.values():
        try:
          w.destroy()
        except Exception:
          pass
    overlays.clear()

  def _hide_merge_overlay(self, gid: int):
    parts = self._merge_overlays.get(gid)
    if not parts:
      return
    for w in parts.values():
      try:
        w.place_forget()
      except tk.TclError:
        pass

  def _ensure_merge_overlay(self, gid: int) -> dict[str, tk.Widget]:
    """主執行緒限定：建立單一合併群組的清單內嵌覆蓋層（上邊界、下邊界、右側連線與合併標籤）"""
    existing = self._merge_overlays.get(gid)
    if existing is not None:
      return existing

    lb = self.queue_listbox
    top_cv = tk.Canvas(lb, bd=0, highlightthickness=0, cursor="hand2")
    bot_cv = tk.Canvas(lb, bd=0, highlightthickness=0, cursor="hand2")
    spine_cv = tk.Canvas(lb, bd=0, highlightthickness=0, cursor="hand2")
    badge_cv = tk.Canvas(lb, bd=0, highlightthickness=0, cursor="hand2")
    parts: dict[str, tk.Widget] = {
        "top": top_cv,
        "bot": bot_cv,
        "spine": spine_cv,
        "badge": badge_cv,
    }

    for w in parts.values():
      w.bind(
          "<Button-1>",
          lambda e, g=gid, src=w: self._on_merge_overlay_press(g, src, e),
      )
      w.bind(
          "<B1-Motion>",
          lambda e, src=w: self._forward_overlay_mouse_event(
              src, self._on_queue_drag_motion, e
          ),
      )
      w.bind(
          "<ButtonRelease-1>",
          lambda e, src=w: self._forward_overlay_mouse_event(
              src, self._on_queue_button_release, e
          ),
      )
      w.bind(
          "<Double-Button-1>",
          lambda e, g=gid: self._on_merge_overlay_double_click(g, e),
      )
      w.bind(
          "<Button-3>",
          lambda e, g=gid: self._on_merge_overlay_right_click(g, e),
      )
      w.bind(
          "<Motion>",
          lambda e, g=gid: self._on_merge_overlay_motion(g, e),
      )
      w.bind("<Leave>", self._on_merge_overlay_leave)
      w.bind("<MouseWheel>", self._forward_overlay_wheel)
      w.bind("<Button-4>", self._forward_overlay_wheel)
      w.bind("<Button-5>", self._forward_overlay_wheel)

    self._merge_overlays[gid] = parts
    return parts

  def _raise_overlay_widget(self, widget):
    """安全提升子元件堆疊層級（避免 tk.Canvas.lift 誤觸 tag_raise 而拋出 TclError）"""
    try:
      if isinstance(widget, tk.Misc):
        tk.Misc.lift(widget)
      else:
        widget.lift()
    except tk.TclError:
      pass

  def _measure_merge_badge_width(
      self, badge_txt: str, inner_w: int, left_rx: int, right_margin: int = 2
  ) -> int:
    """依目前語系與字型實測合併標籤像素寬度，確保各語言文字完整顯示且絕不超出清單右邊界"""
    txt_w: int | None = None
    if tkfont is not None and isinstance(self.queue_listbox, tk.Misc):
      try:
        cache = getattr(self, "_merge_badge_font_cache", None)
        if cache is None or cache[0] != self.ui_font_family:
          f_obj = tkfont.Font(
              root=self.root,
              family=self.ui_font_family,
              size=8,
              weight="bold",
          )
          self._merge_badge_font_cache = (self.ui_font_family, f_obj)
        else:
          f_obj = cache[1]
        txt_w = int(f_obj.measure(badge_txt))
      except Exception:
        txt_w = None
    if txt_w is None:
      txt_w = sum(11 if ord(ch) > 127 else 7 for ch in badge_txt)
    desired_w = txt_w + 12
    max_w = max(24, inner_w - left_rx - right_margin - 8)
    min_w = min(34, max_w)
    return max(min_w, min(desired_w, max_w))

  def _raise_all_merge_overlays(self):
    """維持合併覆蓋層位於內嵌進度條之上，並於拖拉時讓插入指示線保持最頂層"""
    overlays = getattr(self, "_merge_overlays", None)
    if overlays:
      for parts in overlays.values():
        for key in ("top", "bot", "spine", "badge"):
          w = parts.get(key)
          if w is not None:
            self._raise_overlay_widget(w)
    if getattr(self, "_drag_active", False):
      self._raise_overlay_widget(self._drop_indicator)

  def _get_selected_merge_spine_spans(
      self,
      file_indices: list[int],
      selected_rows: set[int],
      spine_y0: int,
      spine_y1: int,
      total_rows: int,
  ) -> list[tuple[int, int]]:
    """計算合併群組垂直主線中，與目前選取(藍色)檔案列重疊的局部 Y 區段（已排除內嵌進度條覆蓋列）"""
    if not selected_rows or spine_y1 <= spine_y0:
      return []
    try:
      sel_bd = max(0, int(self.queue_listbox.cget("selectborderwidth")))
    except Exception:
      sel_bd = 0

    raw_spans: list[tuple[int, int]] = []
    inline_bars = getattr(self, "_inline_progress_bars", {})
    for f_idx in file_indices:
      f_rows = self._get_file_lb_rows(f_idx)
      if f_rows is None:
        continue
      row_name, row_info = f_rows
      info_covered_by_bar = (
          0 <= f_idx < len(self.queue_statuses)
          and self.queue_statuses[f_idx] == "processing"
          and self.queue_item_ids[f_idx] in inline_bars
      )
      for row, covered in ((row_name, False), (row_info, info_covered_by_bar)):
        if covered or row not in selected_rows:
          continue
        bbox = self.queue_listbox.bbox(row)
        if bbox is None:
          continue
        cell_y0 = bbox[1] - sel_bd
        next_bbox = (
            self.queue_listbox.bbox(row + 1) if (row + 1 < total_rows) else None
        )
        if next_bbox is not None:
          cell_y1 = max(bbox[1] + bbox[3], next_bbox[1] - sel_bd)
        else:
          cell_y1 = bbox[1] + bbox[3] + 1 + sel_bd

        sy0 = max(spine_y0, cell_y0)
        sy1 = min(spine_y1, cell_y1)
        if sy1 > sy0:
          raw_spans.append((sy0 - spine_y0, sy1 - spine_y0))

    if not raw_spans:
      return []
    raw_spans.sort()
    merged: list[tuple[int, int]] = []
    for y0, y1 in raw_spans:
      if merged and y0 <= merged[-1][1] + 1:
        merged[-1] = (merged[-1][0], max(merged[-1][1], y1))
      else:
        merged.append((y0, y1))
    return merged

  def _get_listbox_inner_rect(self) -> tuple[int, int, int, int, int, int]:
    """回傳 queue_listbox 內部可繪製矩形 (inner_x0, inner_y0, inner_x1, inner_y1, inner_w, lb_h)"""
    lb_w = self.queue_listbox.winfo_width()
    lb_h = self.queue_listbox.winfo_height()
    try:
      bd = int(self.queue_listbox.cget("bd"))
    except Exception:
      bd = 2
    try:
      ht = int(self.queue_listbox.cget("highlightthickness"))
    except Exception:
      ht = 1
    inset = max(1, bd + ht)
    inner_x0 = inset
    inner_y0 = inset
    inner_x1 = max(inner_x0 + 1, lb_w - inset)
    inner_y1 = max(inner_y0 + 1, lb_h - inset)
    return inner_x0, inner_y0, inner_x1, inner_y1, inner_x1 - inner_x0, lb_h

  def _redraw_merge_brackets(self):
    """主執行緒限定：由「合併」字框正中向上下延伸畫線並往左包住群組，且字框絕不超出清單右邊界"""
    try:
      self._merge_bracket_regions = []
      if not hasattr(self, "_merge_overlays"):
        self._merge_overlays = {}

      # 清除已失效群組的覆蓋層元件
      for old_gid in list(self._merge_overlays.keys()):
        if old_gid not in self.merge_groups:
          parts = self._merge_overlays.pop(old_gid, {})
          for w in parts.values():
            try:
              w.destroy()
            except Exception:
              pass

      if not self.merge_groups:
        self._clear_all_merge_overlays()
        return

      inner_x0, inner_y0, inner_x1, inner_y1, inner_w, lb_h = (
          self._get_listbox_inner_rect()
      )
      total_rows = self.queue_listbox.size()
      if lb_h <= 10 or inner_w <= 24 or total_rows <= 0:
        for gid in list(self._merge_overlays.keys()):
          self._hide_merge_overlay(gid)
        return

      id_to_idx = {iid: i for i, iid in enumerate(self.queue_item_ids)}
      selected_rows = set(self.queue_listbox.curselection())
      first_vis_row = self.queue_listbox.nearest(inner_y0)
      last_vis_row = self.queue_listbox.nearest(max(inner_y0, inner_y1 - 1))
      lb_bg = self._get_listbox_bg()
      left_rx = 5
      right_margin = 2

      self._sync_merge_border_row_styles()

      for gid, grp in self.merge_groups.items():
        indices = sorted(
            id_to_idx[iid] for iid in grp["item_ids"] if iid in id_to_idx
        )
        if not indices:
          self._hide_merge_overlay(gid)
          continue
        m_rows = self._merge_to_lb_rows.get(gid)
        f0 = self._get_file_lb_rows(indices[0])
        f1 = self._get_file_lb_rows(indices[-1])
        if m_rows is not None:
          first_row, last_row = m_rows
          has_border_rows = True
        elif f0 is not None and f1 is not None:
          first_row, last_row = f0[0], f1[1]
          has_border_rows = False
        else:
          self._hide_merge_overlay(gid)
          continue

        if last_row < first_vis_row or first_row > last_vis_row:
          self._hide_merge_overlay(gid)
          continue

        bbox_top = self.queue_listbox.bbox(first_row)
        bbox_bot = self.queue_listbox.bbox(last_row)
        top_visible = bbox_top is not None
        bot_visible = bbox_bot is not None
        if not top_visible and not bot_visible and not (
            first_row < first_vis_row and last_row > last_vis_row
        ):
          self._hide_merge_overlay(gid)
          continue

        # 嚴格夾緊上下邊界位置，確保永遠不覆蓋首檔檔名或最後一檔資訊列
        first_file_top_y = None
        if f0 is not None:
          b_f0 = self.queue_listbox.bbox(f0[0])
          if b_f0 is not None:
            first_file_top_y = b_f0[1]
        last_file_bot_y = None
        if f1 is not None:
          b_f1 = self.queue_listbox.bbox(f1[1])
          if b_f1 is not None:
            last_file_bot_y = b_f1[1] + b_f1[3]

        stroke, badge_bg, badge_fg, badge_txt = self._get_merge_group_style(gid)
        line_w = 3 if self._drag_highlight_gid == gid else 2
        box_w = 2 if self._drag_highlight_gid == gid else 1

        # 依目前語系與狀態精準量測「合併」字框寬度，貼齊清單右內緣且不超出右邊界，
        # 並以字框正中央 X 座標 (spine_rx) 作為上下垂直大括號主線位置
        badge_w = self._measure_merge_badge_width(
            badge_txt, inner_w, left_rx, right_margin=right_margin
        )
        badge_rx1 = max(left_rx + 8, inner_w - right_margin)
        badge_rx0 = max(left_rx + 4, badge_rx1 - badge_w)
        eff_badge_w = max(12, badge_rx1 - badge_rx0)
        spine_rx = (badge_rx0 + badge_rx1) // 2

        # 記錄右側括號有效 Y 範圍供拖拉與點擊判定
        reg_y0 = (
            (bbox_top[1] + bbox_top[3] // 2) if top_visible else inner_y0
        )
        reg_y1 = (
            (bbox_bot[1] + bbox_bot[3] // 2) if bot_visible else inner_y1
        )
        if reg_y1 <= reg_y0:
          self._hide_merge_overlay(gid)
          continue
        self._merge_bracket_regions.append(
            (gid, inner_x0, int(reg_y0), inner_x1, int(reg_y1))
        )

        # 無實質 Tk 視窗（單元測試假 Listbox）時只更新區域快取不建立實體子元件
        if not isinstance(self.queue_listbox, tk.Misc):
          continue

        parts = self._ensure_merge_overlay(gid)
        top_cv = parts["top"]
        bot_cv = parts["bot"]
        spine_cv = parts["spine"]
        badge_cv = parts["badge"]

        # 1. 上邊界橫線（自字框中央線往上延伸後往左包住群組頂部）
        top_placed = False
        top_cy1 = inner_y0
        if has_border_rows and top_visible:
          by, bh = bbox_top[1], bbox_top[3]
          cy0 = max(inner_y0, by)
          max_y1 = (
              min(inner_y1, by + bh, first_file_top_y)
              if first_file_top_y is not None
              else min(inner_y1, by + bh)
          )
          cy1 = max_y1
          if cy1 > cy0:
            top_h = cy1 - cy0
            line_y_loc = (by + bh // 2) - cy0
            top_cv.configure(bg=lb_bg)
            top_cv.delete("all")
            # 橫線下方至首檔之間填淡色群組內底色，讓「跨過橫線即進群組最頭」一目了然
            if line_y_loc < top_h:
              top_cv.create_rectangle(
                  left_rx,
                  max(0, line_y_loc),
                  spine_rx + 1,
                  top_h,
                  fill=badge_bg,
                  outline="",
              )
            if 0 <= line_y_loc <= top_h:
              top_cv.create_line(
                  left_rx,
                  min(top_h, line_y_loc + 5),
                  left_rx,
                  line_y_loc,
                  spine_rx,
                  line_y_loc,
                  spine_rx,
                  top_h,
                  fill=stroke,
                  width=line_w,
                  joinstyle="miter",
              )
            elif line_y_loc < 0:
              top_cv.create_line(
                  spine_rx, 0, spine_rx, top_h, fill=stroke, width=line_w
              )
            top_cv.place(
                x=inner_x0,
                y=cy0,
                width=inner_w,
                height=top_h,
                bordermode="outside",
            )
            self._raise_overlay_widget(top_cv)
            top_cy1 = cy1
            top_placed = True
        if not top_placed:
          top_cv.place_forget()

        # 2. 下邊界橫線（嚴格置於最後一個檔案資訊列正下方，自字框中央線往下延伸後往左包住群組底部）
        bot_placed = False
        bot_cy0 = inner_y1
        if has_border_rows and bot_visible:
          by, bh = bbox_bot[1], bbox_bot[3]
          min_y0 = (
              max(inner_y0, by, last_file_bot_y)
              if last_file_bot_y is not None
              else max(inner_y0, by)
          )
          cy0 = min_y0
          cy1 = min(inner_y1, by + bh)
          if cy1 > cy0:
            bot_h = cy1 - cy0
            line_y_loc = (by + bh // 2) - cy0
            bot_cv.configure(bg=lb_bg)
            bot_cv.delete("all")
            # 橫線上方至尾檔資訊列之間填淡色群組內底色，清楚分隔且絕不蓋到文字
            if line_y_loc > 0:
              bot_cv.create_rectangle(
                  left_rx,
                  0,
                  spine_rx + 1,
                  min(bot_h, line_y_loc),
                  fill=badge_bg,
                  outline="",
              )
            if 0 <= line_y_loc <= bot_h:
              bot_cv.create_line(
                  left_rx,
                  max(0, line_y_loc - 5),
                  left_rx,
                  line_y_loc,
                  spine_rx,
                  line_y_loc,
                  spine_rx,
                  0,
                  fill=stroke,
                  width=line_w,
                  joinstyle="miter",
              )
            elif line_y_loc > bot_h:
              bot_cv.create_line(
                  spine_rx, 0, spine_rx, bot_h, fill=stroke, width=line_w
              )
            bot_cv.place(
                x=inner_x0,
                y=cy0,
                width=inner_w,
                height=bot_h,
                bordermode="outside",
            )
            self._raise_overlay_widget(bot_cv)
            bot_cy0 = cy0
            bot_placed = True
        if not bot_placed:
          bot_cv.place_forget()

        # 3. 垂直大括號主線（對齊「合併」字框正中央向上下延伸，行經已選取藍底檔案列時即時切為白色）
        spine_y0 = top_cy1 if top_placed else inner_y0
        spine_y1 = bot_cy0 if bot_placed else inner_y1
        if spine_y1 > spine_y0:
          spine_h = spine_y1 - spine_y0
          spine_x_abs = inner_x0 + spine_rx - (line_w // 2)
          spine_cv.configure(bg=stroke)
          spine_cv.delete("all")
          sel_spans = self._get_selected_merge_spine_spans(
              indices, selected_rows, spine_y0, spine_y1, total_rows
          )
          for sy0, sy1 in sel_spans:
            spine_cv.create_rectangle(
                0,
                sy0,
                line_w,
                sy1,
                fill=MERGE_SPINE_SELECTED_COLOR,
                outline="",
            )
          spine_cv.place(
              x=spine_x_abs,
              y=spine_y0,
              width=line_w,
              height=spine_h,
              bordermode="outside",
          )
          self._raise_overlay_widget(spine_cv)
        else:
          spine_cv.place_forget()

        # 4. 「合併」字框膠囊（置中蓋於垂直大括號主線中段，右緣貼齊清單內界絕不超出）
        badge_h = 18
        vis_y0 = max(inner_y0, reg_y0)
        vis_y1 = min(inner_y1, reg_y1)
        if vis_y1 - vis_y0 >= 12:
          y_mid = (vis_y0 + vis_y1) / 2.0
          badge_x = inner_x0 + badge_rx0
          badge_y = int(round(y_mid - badge_h / 2.0))
          if spine_y1 - spine_y0 >= badge_h + 2:
            badge_y = max(
                spine_y0 + 1, min(spine_y1 - badge_h - 1, badge_y)
            )
          else:
            badge_y = max(
                inner_y0 + 1, min(inner_y1 - badge_h - 1, badge_y)
            )
          badge_cv.configure(bg=badge_bg)
          badge_cv.delete("all")
          if box_w >= 2:
            badge_cv.create_rectangle(
                1,
                1,
                eff_badge_w - 2,
                badge_h - 2,
                fill=badge_bg,
                outline=stroke,
                width=box_w,
            )
          else:
            badge_cv.create_rectangle(
                0,
                0,
                eff_badge_w - 1,
                badge_h - 1,
                fill=badge_bg,
                outline=stroke,
                width=1,
            )
          badge_cv.create_text(
              eff_badge_w / 2.0,
              badge_h / 2.0,
              text=badge_txt,
              fill=badge_fg,
              font=(self.ui_font_family, 8, "bold"),
          )
          badge_cv.place(
              x=badge_x,
              y=badge_y,
              width=eff_badge_w,
              height=badge_h,
              bordermode="outside",
          )
          self._raise_overlay_widget(badge_cv)
        else:
          badge_cv.place_forget()

      if self._drag_active:
        self._raise_overlay_widget(self._drop_indicator)
    except tk.TclError:
      pass

  def _hit_test_merge_bracket(self, y: int) -> int | None:
    for gid, _x0, y0, _x1, y1 in self._merge_bracket_regions:
      if y0 - 4 <= y <= y1 + 4:
        return gid
    return None

  def _select_merge_group_items(self, group_id: int):
    grp = self.merge_groups.get(group_id)
    if grp is None:
      return
    id_to_idx = {iid: i for i, iid in enumerate(self.queue_item_ids)}
    indices = [id_to_idx[iid] for iid in grp["item_ids"] if iid in id_to_idx]
    if indices:
      self._apply_file_selection(
          indices,
          active_file_idx=indices[0],
          anchor_file_idx=indices[0],
          sync_preview=True,
      )

  def _on_merge_overlay_press(self, gid: int, src_widget, event):
    """點擊合併邊界或右側大括號：選取整組檔案並準備整組拖拉搬移"""
    try:
      self._hide_queue_hover_tip()
      try:
        self.queue_context_menu.unpost()
      except tk.TclError:
        pass
      if gid not in self.merge_groups:
        return "break"
      self.queue_listbox.focus_set()
      self._cancel_queue_drag()
      self._select_merge_group_items(gid)
      shift_held = bool(getattr(event, "state", 0) & 0x1)
      ctrl_held = bool(getattr(event, "state", 0) & 0x4)
      if not shift_held and not ctrl_held:
        local_x = int(event.x) + src_widget.winfo_x()
        local_y = int(event.y) + src_widget.winfo_y()
        self._drag_pending = True
        self._drag_active = False
        self._drag_blocked_locked = False
        self._drag_was_selected = False
        self._drag_clicked_file_idx = None
        self._drag_start_y = local_y
        self._drag_last_x = local_x
        self._drag_last_y = local_y
        self._drag_moving_ids = []
        self._drag_had_locked = False
        self._drag_target_slot = None
        self._drag_target_gid = None
        self._drag_action = "normal"
        self._drag_highlight_gid = None
        self._drag_highlight_valid = True
    except tk.TclError:
      pass
    return "break"

  def _on_merge_overlay_double_click(self, gid: int, _event):
    if gid in self.merge_groups and not self.is_running:
      self._cancel_queue_drag()
      self._select_merge_group_items(gid)
      self.edit_merge_group(gid)
    return "break"

  def _on_merge_overlay_right_click(self, gid: int, event):
    if gid in self.merge_groups:
      self._hide_queue_hover_tip()
      self._cancel_queue_drag()
      self.queue_listbox.focus_set()
      self._select_merge_group_items(gid)
      try:
        self._populate_queue_context_menu()
        self.queue_context_menu.tk_popup(event.x_root, event.y_root)
      except tk.TclError:
        pass
      finally:
        try:
          self.queue_context_menu.grab_release()
        except tk.TclError:
          pass
    return "break"

  def _on_merge_overlay_motion(self, gid: int, event):
    if self._drag_active or self._drag_pending or gid not in self.merge_groups:
      self._merge_hover_group_id = None
      self._hide_queue_hover_tip()
      return
    try:
      grp = self.merge_groups[gid]
      tip, lbl = self._ensure_queue_hover_tip()
      tip_text = self.t(
          "merge_tip_fmt",
          name=grp["output_name"],
          count=len(grp["item_ids"]),
      )
      if self._merge_hover_group_id != gid or not self._hover_tip_visible:
        self._hide_queue_hover_tip()
        self._merge_hover_group_id = gid
        lbl.configure(text=tip_text, font=self.ui_font)
        tip.update_idletasks()
        self._hover_tip_size = (tip.winfo_reqwidth(), tip.winfo_reqheight())
        tip.deiconify()
        tip.lift()
        self._hover_tip_visible = True
      self._position_queue_hover_tip(int(event.x_root), int(event.y_root))
    except tk.TclError:
      pass

  def _on_merge_overlay_leave(self, _event=None):
    self._merge_hover_group_id = None
    self._hide_queue_hover_tip()

  def _serialize_queue_items(self, only_unfinished: bool = False) -> list[dict]:
    """將目前清單與預讀資訊序列化為 JSON 可儲存清單（不重新讀取檔案）"""
    items: list[dict] = []
    for idx in range(len(self.queue_files)):
      status = self.queue_statuses[idx]
      if only_unfinished and status == "done":
        continue
      saved_status = "pending" if status == "processing" else status
      if saved_status not in ("pending", "done", "failed", "skipped"):
        saved_status = "pending"
      items.append({
          "path": str(self.queue_files[idx]),
          "display_name": self.queue_display_names[idx],
          "info_text": self.queue_info_texts[idx],
          "detected_fps": self.queue_detected_fps[idx],
          "frame_durations": list(self.queue_frame_durations[idx]),
          "meta_raw": (
              list(self.queue_meta_raw[idx])
              if self.queue_meta_raw[idx] is not None
              else None
          ),
          "media_extra": (
              dict(self.queue_media_extra[idx])
              if (
                  idx < len(self.queue_media_extra)
                  and isinstance(self.queue_media_extra[idx], dict)
              )
              else None
          ),
          "status": saved_status,
      })
    return items

  def _serialize_merge_groups(self, included_paths: set[str]) -> list[dict]:
    id_to_idx = {iid: i for i, iid in enumerate(self.queue_item_ids)}
    out: list[dict] = []
    for grp in self.merge_groups.values():
      member_paths = [
          str(self.queue_files[id_to_idx[iid]])
          for iid in grp["item_ids"]
          if iid in id_to_idx and str(self.queue_files[id_to_idx[iid]]) in included_paths
      ]
      if len(member_paths) >= 1:
        out.append({
            "paths": member_paths,
            "output_dir": str(grp["output_dir"]),
            "output_name": str(grp["output_name"]),
            "delete_parts": bool(grp.get("delete_parts", False)),
            "custom_name": bool(grp.get("custom_name", False)),
            "color_idx": int(grp.get("color_idx", 0)),
        })
    return out

  def _write_queue_file(self, save_path: Path, items: list[dict]):
    included = {it["path"] for it in items if isinstance(it, dict) and "path" in it}
    payload = {
        "version": 1,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "items": items,
        "merge_groups": self._serialize_merge_groups(included),
    }
    with open(save_path, "w", encoding="utf-8") as f:
      json.dump(payload, f, ensure_ascii=False, indent=2)

  def save_queue_dialog(self):
    """手動儲存目前檔案清單與預讀資訊為 JSON 檔"""
    if self.is_running:
      return
    if not self.queue_files:
      messagebox.showinfo(
          self.t("dlg_title_info"), self.t("msg_queue_empty_save")
      )
      return

    save_file = filedialog.asksaveasfilename(
        title=self.t("dlg_save_queue"),
        defaultextension=".json",
        initialfile="webp_queue.json",
        filetypes=[
            (self.t("filetype_json"), "*.json"),
            (self.t("filetype_all"), "*.*"),
        ],
    )
    if not save_file:
      return

    try:
      items = self._serialize_queue_items(only_unfinished=False)
      self._write_queue_file(Path(save_file), items)
      self.log(
          self.t("log_saved_queue", count=len(items), path=save_file)
      )
    except Exception as e:
      messagebox.showerror(
          self.t("dlg_title_error"), self.t("msg_save_queue_err", err=e)
      )

  def _load_queue_from_path(
      self, load_path: Path, is_autosave: bool = False
  ) -> tuple[int, int]:
    """讀取清單存檔：僅檢查是否為現存 .webp 檔案，不重新讀取 WebP 資訊"""
    with open(load_path, "r", encoding="utf-8") as f:
      raw = json.load(f)

    if isinstance(raw, dict) and isinstance(raw.get("items"), list):
      raw_items = raw["items"]
    elif isinstance(raw, list):
      raw_items = raw
    else:
      raise ValueError(self.t("msg_invalid_queue_fmt"))

    files: list[Path] = []
    display_names: list[str] = []
    info_texts: list[str] = []
    detected_fps_list: list[float | None] = []
    frame_durations_list: list[list[int]] = []
    meta_raw_list: list[tuple[int | None, int | None, int] | None] = []
    media_extra_list: list[dict | None] = []
    statuses: list[str] = []
    seen: set[Path] = set()
    missing_count = 0

    for entry in raw_items:
      if not isinstance(entry, dict):
        continue
      path_str = entry.get("path")
      if not isinstance(path_str, str) or not path_str.strip():
        continue

      p = Path(path_str)
      if p.suffix.lower() not in SUPPORTED_MEDIA_EXTENSIONS or not p.is_file():
        missing_count += 1
        continue

      try:
        resolved = p.resolve()
      except OSError:
        resolved = p
      if resolved in seen:
        continue
      seen.add(resolved)

      disp = entry.get("display_name")
      if not isinstance(disp, str) or not disp:
        disp = p.name

      info_text = entry.get("info_text")
      if not isinstance(info_text, str) or not info_text:
        info_text = self.t("meta_no_info")

      det_fps_raw = entry.get("detected_fps")
      det_fps: float | None = None
      if isinstance(det_fps_raw, (int, float)) and det_fps_raw > 0:
        det_fps = float(det_fps_raw)

      durs_raw = entry.get("frame_durations")
      durs: list[int] = []
      if isinstance(durs_raw, list):
        for d in durs_raw:
          if isinstance(d, (int, float)):
            durs.append(int(d))

      media_extra_entry = entry.get("media_extra")
      media_extra: dict | None = (
          dict(media_extra_entry)
          if isinstance(media_extra_entry, dict)
          else ({"kind": "video", "detected_fps": det_fps, "has_audio": True} if is_video_media_path(p) else None)
      )

      meta_raw_entry = entry.get("meta_raw")
      meta_raw: tuple[int | None, int | None, int] | None = None
      if isinstance(meta_raw_entry, list) and len(meta_raw_entry) == 3:
        mw, mh, mfsize = meta_raw_entry
        if isinstance(mfsize, (int, float)) and mfsize >= 0:
          mw_i = int(mw) if isinstance(mw, (int, float)) else None
          mh_i = int(mh) if isinstance(mh, (int, float)) else None
          meta_raw = (mw_i, mh_i, int(mfsize))
          info_text, _ = format_webp_info_line(
              mw_i,
              mh_i,
              int(mfsize),
              durs,
              lang=self.language,
              media_extra=media_extra,
          )
      elif len(durs) > 1 and info_text.count(" | ") == 2:
        # 相容舊版清單存檔：直接以存檔內已記錄的每幀延遲補算估算秒數（不重新讀檔）
        cached_analysis = analyze_vfr_durations(durs)
        if (
            cached_analysis["use_vfr"]
            and cached_analysis["duration_sec"] is not None
        ):
          parts = info_text.split(" | ")
          dur_str = f"{cached_analysis['duration_sec']:.1f}s"
          info_text = f"{parts[0]} | {parts[1]} | {dur_str} | {parts[2]}"

      st = entry.get("status", "pending")
      if st not in ("pending", "done", "failed", "skipped"):
        st = "pending"

      files.append(p)
      display_names.append(disp)
      info_texts.append(info_text)
      detected_fps_list.append(det_fps)
      frame_durations_list.append(durs)
      meta_raw_list.append(meta_raw)
      media_extra_list.append(media_extra)
      statuses.append(st)

    # 取消進行中的掃描與待機預覽，直接套用讀取到的快取清單
    self._scan_token += 1
    self._cancel_queue_drag()
    self._clear_all_inline_progress_bars()
    self._stop_selection_preview(clear_canvas=True)

    new_ids: list[int] = []
    for _ in files:
      self._next_queue_item_id += 1
      new_ids.append(self._next_queue_item_id)

    self.queue_item_ids = new_ids
    self.queue_files = files
    self.queue_display_names = display_names
    self.queue_info_texts = info_texts
    self.queue_detected_fps = detected_fps_list
    self.queue_frame_durations = frame_durations_list
    self.queue_meta_raw = meta_raw_list
    self.queue_media_extra = media_extra_list
    self.queue_statuses = statuses
    self.merge_groups = {}

    # 還原存檔中的合併群組（相容舊版無 merge_groups 欄位的存檔）
    raw_groups = raw.get("merge_groups") if isinstance(raw, dict) else None
    if isinstance(raw_groups, list) and files:
      path_to_id: dict[str, int] = {}
      for iid, p in zip(new_ids, files):
        try:
          path_to_id[os.path.normcase(str(p.resolve()))] = iid
        except OSError:
          path_to_id[os.path.normcase(str(p))] = iid
      for g_entry in raw_groups:
        if not isinstance(g_entry, dict):
          continue
        g_paths = g_entry.get("paths")
        if not isinstance(g_paths, list) or len(g_paths) < 1:
          continue
        g_ids: list[int] = []
        for gp in g_paths:
          if not isinstance(gp, str):
            continue
          p_obj = Path(gp)
          try:
            k = os.path.normcase(str(p_obj.resolve()))
          except OSError:
            k = os.path.normcase(str(p_obj))
          iid = path_to_id.get(k)
          if iid is not None and iid not in g_ids:
            g_ids.append(iid)
        if len(g_ids) >= 1:
          out_name = g_entry.get("output_name")
          if not isinstance(out_name, str) or not out_name.strip():
            continue
          out_dir_raw = g_entry.get("output_dir")
          out_dir = (
              Path(out_dir_raw)
              if isinstance(out_dir_raw, str) and out_dir_raw.strip()
              else files[0].parent
          )
          self._next_merge_group_id += 1
          gid = self._next_merge_group_id
          self.merge_groups[gid] = {
              "id": gid,
              "item_ids": g_ids,
              "output_dir": out_dir,
              "output_name": sanitize_mp4_filename(out_name),
              "delete_parts": bool(g_entry.get("delete_parts", False)),
              "custom_name": bool(g_entry.get("custom_name", False)),
              "_name_first_id": g_ids[0] if g_ids else None,
              "color_idx": int(g_entry.get("color_idx", (gid - 1) % len(MERGE_GROUP_COLORS))),
              "status": "pending",
          }
      self._sync_merge_groups_after_queue_change()

    self._rebuild_queue_listbox()

    if files:
      if is_autosave:
        self._set_dir_virtual_text("dir_autoload", count=len(files))
      else:
        self._set_dir_virtual_text(
            "dir_loaded_queue", name=load_path.name, count=len(files)
        )
    elif not is_autosave:
      self._set_dir_real_text("")

    return len(files), missing_count

  def load_queue_dialog(self):
    """手動讀取先前儲存的檔案清單（不重新讀取 WebP，只檢查檔案存在）"""
    if self.is_running:
      return

    load_file = filedialog.askopenfilename(
        title=self.t("dlg_load_queue"),
        filetypes=[
            (self.t("filetype_json"), "*.json"),
            (self.t("filetype_all"), "*.*"),
        ],
    )
    if not load_file:
      return

    try:
      loaded_count, missing_count = self._load_queue_from_path(
          Path(load_file), is_autosave=False
      )
      miss_note = (
          self.t("log_miss_note_paren", count=missing_count)
          if missing_count > 0
          else ""
      )
      self.log(
          self.t(
              "log_loaded_queue",
              count=loaded_count,
              miss_note=miss_note,
              path=load_file,
          )
      )
      if loaded_count == 0:
        messagebox.showwarning(
            self.t("dlg_title_info"),
            self.t("msg_no_existing_files", miss_note=miss_note),
        )
    except Exception as e:
      messagebox.showerror(
          self.t("dlg_title_error"), self.t("msg_load_queue_err", err=e)
      )

  def _autosave_unfinished_queue(self):
    """程式結束時：若清單內有未轉檔完成的檔案，自動存檔；否則清除舊的自動存檔"""
    try:
      unfinished_items = self._serialize_queue_items(only_unfinished=True)
      if unfinished_items:
        self._write_queue_file(self.autosave_queue_path, unfinished_items)
      else:
        self.autosave_queue_path.unlink(missing_ok=True)
    except Exception:
      pass

  def _try_autoload_queue(self):
    """程式啟動時自動載入前次關閉時保存的未完成清單（僅檢查檔案是否存在）"""
    try:
      if not self.autosave_queue_path.is_file():
        return
      loaded_count, missing_count = self._load_queue_from_path(
          self.autosave_queue_path, is_autosave=True
      )
      if loaded_count > 0:
        miss_note = (
            self.t("log_miss_note_comma", count=missing_count)
            if missing_count > 0
            else ""
        )
        self.log(
            self.t(
                "log_autoload_done", count=loaded_count, miss_note=miss_note
            )
        )
      else:
        self.autosave_queue_path.unlink(missing_ok=True)
    except Exception:
      pass

  def remove_selected_from_queue(self):
    """從待轉檔清單中移除使用者選取的項目（轉檔中亦可使用，自動保護正在轉檔中項目並同步批次佇列）"""
    selected_indices = self._get_selected_file_indices()
    if not selected_indices:
      return

    removable_indices: list[int] = []
    skipped_processing_count = 0
    removed_from_batch = 0
    new_overall_pct: int | None = None

    with self._batch_lock:
      batch_active = self._batch_active and not self.stop_event.is_set()
      current_ids = set(self._batch_current_item_ids)
      removable_ids: set[int] = set()

      for idx in selected_indices:
        if not (0 <= idx < len(self.queue_files)):
          continue
        iid = self.queue_item_ids[idx]
        if self.queue_statuses[idx] == "processing" or iid in current_ids:
          skipped_processing_count += 1
          continue
        removable_indices.append(idx)
        removable_ids.add(iid)

      new_overall_eta: float | None = None
      if removable_ids and batch_active:
        old_len = len(self._batch_tasks)
        self._batch_tasks = deque(
            t for t in self._batch_tasks if t[0] not in removable_ids
        )
        removed_from_batch = old_len - len(self._batch_tasks)
        if removed_from_batch > 0:
          for rid in removable_ids:
            self._batch_item_weights.pop(rid, None)
            self._batch_active_done_work.pop(rid, None)
          self._batch_total = max(
              self._batch_processed, self._batch_total - removed_from_batch
          )
          new_overall_pct, new_overall_eta = self._compute_overall_progress_locked(
              force_eta=True
          )
          self._batch_cond.notify_all()

    if not removable_indices:
      if skipped_processing_count > 0:
        self.log(self.t("log_cannot_remove_processing"))
      self._update_remove_btn_state()
      return

    self._hide_queue_hover_tip()
    self._cancel_queue_drag()
    removable_idx_set = set(removable_indices)
    remaining_sel_ids = {
        self.queue_item_ids[i]
        for i in selected_indices
        if i not in removable_idx_set and 0 <= i < len(self.queue_item_ids)
    }
    for idx in reversed(removable_indices):
      if 0 <= idx < len(self.queue_files):
        self._remove_inline_progress_bar(self.queue_item_ids[idx])
        del self.queue_item_ids[idx]
        del self.queue_files[idx]
        del self.queue_display_names[idx]
        del self.queue_info_texts[idx]
        del self.queue_detected_fps[idx]
        del self.queue_frame_durations[idx]
        if idx < len(self.queue_media_extra):
          del self.queue_media_extra[idx]
        del self.queue_meta_raw[idx]
        del self.queue_statuses[idx]

    if new_overall_pct is not None:
      self._apply_overall_progress_ui(
          new_overall_pct, new_overall_eta, active=True
      )

    self._sync_merge_groups_after_queue_change()
    self._rebuild_queue_listbox(select_item_ids=remaining_sel_ids)
    try:
      self.root.after_idle(self._sync_inline_progress_overlays)
      self.root.after_idle(self._redraw_merge_brackets)
    except tk.TclError:
      pass
    self._sync_selection_preview()

    if self.is_running or skipped_processing_count > 0:
      skip_note = (
          self.t("log_remove_skip_processing_note")
          if skipped_processing_count > 0
          else ""
      )
      self.log(
          self.t(
              "log_removed_during_run",
              count=len(removable_indices),
              skip_note=skip_note,
          )
      )

  def clear_done_from_queue(self):
    """一鍵清除清單中所有已打綠色勾勾（轉檔完成）的項目（轉檔中亦可使用）"""
    with self._batch_lock:
      current_ids = set(self._batch_current_item_ids)
    done_indices = [
        idx
        for idx, status in enumerate(self.queue_statuses)
        if status == "done" and self.queue_item_ids[idx] not in current_ids
    ]
    if not done_indices:
      self._update_clear_done_btn_state()
      return

    self._hide_queue_hover_tip()
    self._cancel_queue_drag()
    done_idx_set = set(done_indices)
    remaining_sel_ids = {
        self.queue_item_ids[i]
        for i in self._get_selected_file_indices()
        if i not in done_idx_set and 0 <= i < len(self.queue_item_ids)
    }
    for idx in reversed(done_indices):
      if 0 <= idx < len(self.queue_files):
        self._remove_inline_progress_bar(self.queue_item_ids[idx])
        del self.queue_item_ids[idx]
        del self.queue_files[idx]
        del self.queue_display_names[idx]
        del self.queue_info_texts[idx]
        del self.queue_detected_fps[idx]
        del self.queue_frame_durations[idx]
        if idx < len(self.queue_media_extra):
          del self.queue_media_extra[idx]
        del self.queue_meta_raw[idx]
        del self.queue_statuses[idx]

    self._sync_merge_groups_after_queue_change()
    self._rebuild_queue_listbox(select_item_ids=remaining_sel_ids)
    try:
      self.root.after_idle(self._sync_inline_progress_overlays)
      self.root.after_idle(self._redraw_merge_brackets)
    except tk.TclError:
      pass
    self._sync_selection_preview()

  def _read_metadata_batch(
      self,
      paths: list[Path],
      lang: str,
      cancel_token: int | None = None,
  ) -> list[
      tuple[
          str,
          float | None,
          list[int],
          tuple[int | None, int | None, int] | None,
          dict | None,
      ]
  ] | None:
    """使用多執行緒池批次預讀媒體標頭資訊（保留原始順序並支援中途取消）"""
    if not paths:
      return []

    if len(paths) <= 2:
      out = []
      for p in paths:
        if cancel_token is not None and cancel_token != self._scan_token:
          return None
        out.append(read_media_metadata(p, lang=lang))
      return out

    def _one(p: Path):
      if cancel_token is not None and cancel_token != self._scan_token:
        return None
      return read_media_metadata(p, lang=lang)

    results = []
    with ThreadPoolExecutor(max_workers=SCAN_MAX_WORKERS) as pool:
      for res in pool.map(_one, paths):
        if cancel_token is not None and cancel_token != self._scan_token:
          return None
        if res is None:
          return None
        results.append(res)
    return results

  def _append_dropped_items(
      self, paths: list[Path], attach_to_running_batch: bool
  ):
    """拖放檔案／資料夾追加至清單尾端（無論待機或轉檔中皆保留既有檔案，不清除原有清單）"""
    with self._batch_lock:
      batch_gen = self._batch_generation
    scan_token = self._scan_token

    self._append_scan_count += 1
    self._update_queue_header()

    def _finish_cancelled():
      self._append_scan_count = max(0, self._append_scan_count - 1)
      try:
        self._update_queue_header()
      except tk.TclError:
        pass

    def _worker():
      collected: list[tuple[Path, str]] = []
      seen: set[Path] = set()
      sorted_paths = sorted(
          paths,
          key=lambda p: (_LogicalPathKey(p.name), _LogicalPathKey(p)),
      )

      for p in sorted_paths:
        if not attach_to_running_batch and scan_token != self._scan_token:
          self.root.after(0, _finish_cancelled)
          return
        if is_supported_media_file(p):
          try:
            resolved = p.resolve()
          except OSError:
            resolved = p
          if resolved not in seen:
            seen.add(resolved)
            collected.append((p, p.name))
        elif p.is_dir():
          try:
            dir_items: list[tuple[Path, str]] = []
            for sub in iter_supported_media_in_dir(p):
              if not attach_to_running_batch and scan_token != self._scan_token:
                self.root.after(0, _finish_cancelled)
                return
              try:
                resolved = sub.resolve()
              except OSError:
                resolved = sub
              if resolved not in seen:
                seen.add(resolved)
                try:
                  rel = str(sub.relative_to(p))
                except ValueError:
                  rel = sub.name
                dir_items.append((sub, rel))
            dir_items.sort(
                key=lambda item: (
                    _LogicalPathKey(item[1]),
                    _LogicalPathKey(item[0]),
                )
            )
            collected.extend(dir_items)
          except Exception:
            pass

      cur_lang = self.language
      meta_batch = self._read_metadata_batch(
          [p for p, _ in collected],
          lang=cur_lang,
          cancel_token=(None if attach_to_running_batch else scan_token),
      )
      if meta_batch is None:
        self.root.after(0, _finish_cancelled)
        return

      results = [
          (p, disp, info_str, det_fps, frame_durs, meta_raw, media_extra)
          for (p, disp), (
              info_str,
              det_fps,
              frame_durs,
              meta_raw,
              media_extra,
          ) in zip(collected, meta_batch)
      ]

      def _apply():
        self._append_scan_count = max(0, self._append_scan_count - 1)
        try:
          if not attach_to_running_batch and scan_token != self._scan_token:
            self._update_queue_header()
            return

          had_existing_files = bool(self.queue_files)
          had_done_items = any(
              s in ("done", "skipped") for s in self.queue_statuses
          )

          existing_resolved: set[Path] = set()
          for q_path in self.queue_files:
            try:
              existing_resolved.add(q_path.resolve())
            except OSError:
              existing_resolved.add(q_path)

          added_tasks: list[tuple[int, Path, float | None, list[int]]] = []
          added_meta_info: list[
              tuple[
                  int,
                  tuple[int | None, int | None, int] | None,
                  list[int],
                  str,
                  dict | None,
              ]
          ] = []
          first_added_row: int | None = None
          dup_count = 0
          _, name_fg, info_fg = QUEUE_STATUS_STYLE["pending"]

          for (
              p,
              disp,
              info_str,
              det_fps,
              frame_durs,
              meta_raw,
              media_extra,
          ) in results:
            try:
              resolved = p.resolve()
            except OSError:
              resolved = p
            if resolved in existing_resolved:
              dup_count += 1
              continue
            existing_resolved.add(resolved)

            if meta_raw is not None:
              info_str, _ = format_webp_info_line(
                  meta_raw[0],
                  meta_raw[1],
                  meta_raw[2],
                  frame_durs,
                  lang=self.language,
                  media_extra=media_extra,
              )

            self._next_queue_item_id += 1
            item_id = self._next_queue_item_id
            new_idx = len(self.queue_files)
            self.queue_item_ids.append(item_id)
            self.queue_files.append(p)
            self.queue_display_names.append(disp)
            self.queue_info_texts.append(info_str)
            self.queue_detected_fps.append(det_fps)
            self.queue_frame_durations.append(frame_durs)
            self.queue_meta_raw.append(meta_raw)
            self.queue_media_extra.append(media_extra)
            self.queue_statuses.append("pending")

            row_name = len(self._lb_rows)
            row_info = row_name + 1
            if first_added_row is None:
              first_added_row = row_name
            bg = QUEUE_ROW_BG[new_idx % 2]
            self.queue_listbox.insert("end", disp)
            self.queue_listbox.insert("end", f"  {info_str}")
            self.queue_listbox.itemconfig(row_name, fg=name_fg, bg=bg)
            self.queue_listbox.itemconfig(row_info, fg=info_fg, bg=bg)
            self._lb_rows.append(("file_name", new_idx))
            self._lb_rows.append(("file_info", new_idx))
            self._file_to_lb_rows.append((row_name, row_info))

            added_tasks.append((item_id, p, det_fps, frame_durs))
            added_meta_info.append(
                (item_id, meta_raw, frame_durs, info_str, media_extra)
            )

          if added_tasks and not self.is_running:
            if not had_existing_files:
              if len(paths) == 1 and paths[0].is_dir():
                self._set_dir_real_text(str(paths[0]))
              elif len(self.queue_files) == 1:
                self._set_dir_real_text(str(self.queue_files[0]))
              else:
                self._set_dir_virtual_text(
                    "dir_dropped_files", count=len(self.queue_files)
                )
            else:
              self._set_dir_virtual_text(
                  "dir_queue_total", count=len(self.queue_files)
              )
            if first_added_row is not None and not self._drag_active:
              self.queue_listbox.see(self.queue_listbox.size() - 1)
              self.queue_listbox.see(first_added_row)

          self._update_queue_header()
          self._update_queue_toolbar_states()

          if not added_tasks:
            if dup_count > 0:
              self.log(self.t("log_drop_dups_only", count=dup_count))
            else:
              self.log(self.t("log_drop_no_webp"))
            return

          dup_note = (
              self.t("log_dup_note", count=dup_count) if dup_count > 0 else ""
          )

          appended_to_batch = False
          new_total = 0
          new_overall_pct = None
          new_overall_eta = None
          with self._batch_lock:
            can_attach = (
                self._batch_active
                and not self.stop_event.is_set()
                and (
                    not attach_to_running_batch
                    or batch_gen == self._batch_generation
                )
            )
            if can_attach:
              self._batch_tasks.extend(added_tasks)
              for _iid, _p, _fps, _durs in added_tasks:
                self._batch_source_paths.add(_norm_path_key(_p))
              self._batch_total += len(added_tasks)
              new_total = self._batch_total
              scale_for_batch = self._batch_scale_pct
              target_res_for_batch = self._batch_target_res
              keep_aspect_for_batch = self._batch_keep_aspect
              fallback_work = self._batch_default_item_work
              for iid, m_raw, f_durs, i_str, m_extra in added_meta_info:
                w_est = estimate_webp_pixel_work(
                    m_raw,
                    f_durs,
                    info_text=i_str,
                    scale_pct=scale_for_batch,
                    media_extra=m_extra,
                    target_res=target_res_for_batch,
                    keep_aspect=keep_aspect_for_batch,
                )
                self._batch_item_weights[iid] = (
                    w_est if w_est is not None else fallback_work
                )
              new_overall_pct, new_overall_eta = (
                  self._compute_overall_progress_locked(force_eta=True)
              )
              appended_to_batch = True
              self._batch_cond.notify_all()

          if appended_to_batch:
            if new_overall_pct is not None:
              self._apply_overall_progress_ui(
                  new_overall_pct, new_overall_eta, active=True
              )
            self.log(
                self.t(
                    "log_added_to_batch",
                    count=len(added_tasks),
                    dup_note=dup_note,
                    total=new_total,
                )
            )
          elif attach_to_running_batch:
            self.log(
                self.t(
                    "log_added_after_end",
                    count=len(added_tasks),
                    dup_note=dup_note,
                )
            )
          elif had_done_items:
            self.log(
                self.t(
                    "log_added_after_done",
                    count=len(added_tasks),
                    dup_note=dup_note,
                )
            )
          elif had_existing_files:
            self.log(
                self.t(
                    "log_added_to_queue",
                    count=len(added_tasks),
                    dup_note=dup_note,
                    total=len(self.queue_files),
                )
            )
        except tk.TclError:
          pass

      self._safe_ui_after(0, _apply)

    threading.Thread(target=_worker, daemon=True).start()

  def on_files_dropped(self, dropped_paths: list[str]):
    """處理拖放進視窗的檔案或資料夾（無論待機或轉檔中皆追加至清單尾端，不清除原有檔案）"""
    paths = [Path(p) for p in dropped_paths if Path(p).exists()]
    if not paths:
      return

    self._append_dropped_items(paths, attach_to_running_batch=self.is_running)

  def _on_dir_entry_commit(self):
    if self.is_running:
      return
    path_str = self.dir_var.get().strip()
    if path_str.startswith("["):
      return
    self.scan_target_dir()

  def scan_target_dir(self):
    """選定或變更路徑時立即於背景掃描並列出所有待轉 WebP 與檔案資訊"""
    if self.is_running:
      return

    path_str = self.dir_var.get().strip()
    self._scan_token += 1
    current_token = self._scan_token

    if not path_str:
      self._set_queue_data([], [], [], [], [], [])
      return

    target_path = Path(path_str)
    if is_supported_media_file(target_path):
      self.queue_frame.configure(text=self.t("frame_queue_reading"))

      def _single_worker():
        info_str, det_fps, frame_durs, meta_raw, media_extra = (
            read_media_metadata(target_path, lang=self.language)
        )

        def _apply():
          if current_token == self._scan_token and not self.is_running:
            self._set_queue_data(
                [target_path],
                [target_path.name],
                [info_str],
                [det_fps],
                [frame_durs],
                [meta_raw],
                [media_extra],
            )

        self._safe_ui_after(0, _apply)

      threading.Thread(target=_single_worker, daemon=True).start()
      return

    if not target_path.exists() or not target_path.is_dir():
      self._set_queue_data([], [], [], [], [], [])
      return

    self.queue_frame.configure(text=self.t("frame_queue_scanning"))

    def _worker():
      cur_lang = self.language
      webp_files: list[Path] = []
      items: list[str] = []
      infos: list[str] = []
      fps_list: list[float | None] = []
      dur_list: list[list[int]] = []
      meta_list: list[tuple[int | None, int | None, int] | None] = []
      extra_list: list[dict | None] = []
      try:
        pairs: list[tuple[Path, str]] = []
        for p in iter_supported_media_in_dir(target_path):
          if current_token != self._scan_token:
            return
          try:
            rel = str(p.relative_to(target_path))
          except ValueError:
            rel = p.name
          pairs.append((p, rel))

        pairs.sort(
            key=lambda item: (
                _LogicalPathKey(item[1]),
                _LogicalPathKey(item[0]),
            )
        )
        webp_files = [p for p, _ in pairs]
        items = [rel for _, rel in pairs]

        meta_batch = self._read_metadata_batch(
            webp_files, lang=cur_lang, cancel_token=current_token
        )
        if meta_batch is None:
          return
        infos = [m[0] for m in meta_batch]
        fps_list = [m[1] for m in meta_batch]
        dur_list = [m[2] for m in meta_batch]
        meta_list = [m[3] for m in meta_batch]
        extra_list = [m[4] for m in meta_batch]
      except Exception:
        webp_files = []
        items = []
        infos = []
        fps_list = []
        dur_list = []
        meta_list = []
        extra_list = []

      def _apply():
        if current_token == self._scan_token and not self.is_running:
          self._set_queue_data(
              webp_files,
              items,
              infos,
              fps_list,
              dur_list,
              meta_list,
              extra_list,
          )

      self._safe_ui_after(0, _apply)

    threading.Thread(target=_worker, daemon=True).start()

  def _set_queue_data(
      self,
      files: list[Path],
      display_items: list[str],
      info_items: list[str],
      detected_fps_items: list[float | None],
      frame_durations_items: list[list[int]] | None = None,
      meta_raw_items: list[tuple[int | None, int | None, int] | None]
      | None = None,
      media_extra_items: list[dict | None] | None = None,
  ):
    if frame_durations_items is None:
      frame_durations_items = [[] for _ in files]
    if meta_raw_items is None:
      meta_raw_items = [None for _ in files]
    if media_extra_items is None:
      media_extra_items = [None for _ in files]

    def _update():
      try:
        self._hide_queue_hover_tip()
        self._cancel_queue_drag()
        self._clear_all_inline_progress_bars()
        self._stop_selection_preview(clear_canvas=True)
        new_ids: list[int] = []
        for _ in files:
          self._next_queue_item_id += 1
          new_ids.append(self._next_queue_item_id)
        self.queue_item_ids = new_ids
        self.queue_files = list(files)
        self.queue_display_names = list(display_items)
        formatted_infos: list[str] = []
        for i, info in enumerate(info_items):
          mr = meta_raw_items[i] if i < len(meta_raw_items) else None
          fd = frame_durations_items[i] if i < len(frame_durations_items) else []
          me = media_extra_items[i] if i < len(media_extra_items) else None
          if mr is not None:
            new_info, _ = format_webp_info_line(
                mr[0], mr[1], mr[2], fd, lang=self.language, media_extra=me
            )
            formatted_infos.append(new_info)
          else:
            formatted_infos.append(info)
        self.queue_info_texts = formatted_infos
        self.queue_detected_fps = list(detected_fps_items)
        self.queue_frame_durations = [list(d) for d in frame_durations_items]
        self.queue_meta_raw = list(meta_raw_items)
        self.queue_media_extra = list(media_extra_items)
        self.queue_statuses = ["pending"] * len(files)
        self.merge_groups = {}

        self._syncing_listbox_sel = True
        try:
          self.queue_listbox.delete(0, "end")
          self._lb_rows = []
          self._file_to_lb_rows = []
          self._merge_to_lb_rows = {}
          _, name_fg, info_fg = QUEUE_STATUS_STYLE["pending"]
          for idx, (name, info) in enumerate(
              zip(self.queue_display_names, self.queue_info_texts)
          ):
            row_name = len(self._lb_rows)
            row_info = row_name + 1
            bg = QUEUE_ROW_BG[idx % 2]
            self.queue_listbox.insert("end", name)
            self.queue_listbox.insert("end", f"  {info}")
            self.queue_listbox.itemconfig(row_name, fg=name_fg, bg=bg)
            self.queue_listbox.itemconfig(row_info, fg=info_fg, bg=bg)
            self._lb_rows.append(("file_name", idx))
            self._lb_rows.append(("file_info", idx))
            self._file_to_lb_rows.append((row_name, row_info))
          self._prev_lb_sel = set()
          self._selection_anchor_file_idx = None
        finally:
          self._syncing_listbox_sel = False

        self._update_queue_header()
        self._update_queue_toolbar_states()
        self._redraw_merge_brackets()
      except tk.TclError:
        pass

    self.root.after(0, _update)

  def _forward_overlay_mouse_event(self, bar, handler, event):
    """將點擊／拖拉／右鍵事件由清單內進度條轉發給底層 Listbox，確保選取與右鍵操作無縫銜接"""
    try:
      proxy = types.SimpleNamespace(
          x=event.x + bar.winfo_x(),
          y=event.y + bar.winfo_y(),
          x_root=event.x_root,
          y_root=event.y_root,
          state=event.state,
          delta=getattr(event, "delta", 0),
          num=getattr(event, "num", 0),
          widget=self.queue_listbox,
      )
      return handler(proxy)
    except tk.TclError:
      return "break"

  def _forward_overlay_wheel(self, event):
    """將滾輪捲動事件由清單內進度條轉發給 Listbox"""
    self._hide_queue_hover_tip()
    try:
      delta = getattr(event, "delta", 0)
      if delta:
        step = -1 if delta > 0 else 1
        self.queue_listbox.yview_scroll(step * 3, "units")
      elif getattr(event, "num", 0) == 4:
        self.queue_listbox.yview_scroll(-3, "units")
      elif getattr(event, "num", 0) == 5:
        self.queue_listbox.yview_scroll(3, "units")
    except tk.TclError:
      pass
    return "break"

  def _ensure_inline_progress_bar(self, item_id: int) -> InlineQueueProgressBar:
    """主執行緒限定：取得或建立指定清單項目的內嵌進度條"""
    bar = self._inline_progress_bars.get(item_id)
    if bar is not None:
      return bar

    bar = InlineQueueProgressBar(
        self.queue_listbox,
        font_family=self.ui_font_family,
        init_text=self.t("prog_initializing"),
    )
    bar.bind(
        "<Button-1>",
        lambda e, b=bar: self._forward_overlay_mouse_event(
            b, self._on_queue_button_press, e
        ),
    )
    bar.bind(
        "<Double-Button-1>",
        lambda e, b=bar: self._forward_overlay_mouse_event(
            b, self._on_queue_button_press, e
        ),
    )
    bar.bind(
        "<B1-Motion>",
        lambda e, b=bar: self._forward_overlay_mouse_event(
            b, self._on_queue_drag_motion, e
        ),
    )
    bar.bind(
        "<ButtonRelease-1>",
        lambda e, b=bar: self._forward_overlay_mouse_event(
            b, self._on_queue_button_release, e
        ),
    )
    bar.bind(
        "<Button-3>",
        lambda e, b=bar: self._forward_overlay_mouse_event(
            b, self._on_queue_right_click, e
        ),
    )
    bar.bind(
        "<Motion>",
        lambda e, b=bar: self._forward_overlay_mouse_event(
            b, self._on_queue_hover_motion, e
        ),
    )
    bar.bind("<Leave>", self._on_queue_hover_leave)
    bar.bind("<MouseWheel>", self._forward_overlay_wheel)
    bar.bind("<Button-4>", self._forward_overlay_wheel)
    bar.bind("<Button-5>", self._forward_overlay_wheel)
    self._inline_progress_bars[item_id] = bar
    return bar

  def _remove_inline_progress_bar(self, item_id: int):
    """主執行緒限定：銷毀並移除指定項目的內嵌進度條"""
    bar = self._inline_progress_bars.pop(item_id, None)
    if bar is not None:
      try:
        bar.destroy()
      except tk.TclError:
        pass
    with self._batch_lock:
      self._item_live_progress.pop(item_id, None)
      self._dirty_progress_ids.discard(item_id)

  def _cancel_inline_anim_timer(self):
    if self._inline_anim_after_id is not None:
      try:
        self.root.after_cancel(self._inline_anim_after_id)
      except tk.TclError:
        pass
      self._inline_anim_after_id = None

  def _ensure_inline_anim_timer(self):
    if self._inline_anim_after_id is not None:
      return
    try:
      self._inline_anim_after_id = self.root.after(80, self._tick_inline_anim)
    except tk.TclError:
      self._inline_anim_after_id = None

  def _tick_inline_anim(self):
    self._inline_anim_after_id = None
    any_init = False
    for bar in list(self._inline_progress_bars.values()):
      try:
        if bar.advance_init_animation():
          any_init = True
      except tk.TclError:
        pass
    if any_init and self.is_running:
      try:
        self._inline_anim_after_id = self.root.after(
            80, self._tick_inline_anim
        )
      except tk.TclError:
        self._inline_anim_after_id = None

  def _clear_all_inline_progress_bars(self):
    """主執行緒限定：移除所有清單內嵌進度條"""
    self._cancel_inline_anim_timer()
    for bar in list(self._inline_progress_bars.values()):
      try:
        bar.destroy()
      except tk.TclError:
        pass
    self._inline_progress_bars.clear()
    with self._batch_lock:
      self._item_live_progress.clear()
      self._dirty_progress_ids.clear()
      self._progress_flush_scheduled = False

  def _sync_inline_progress_overlays(self):
    """主執行緒限定：依目前 Listbox 可見區域與列位置即時對齊所有處理中項目的內嵌進度條"""
    if not self._inline_progress_bars:
      return
    try:
      lb_w = self.queue_listbox.winfo_width()
      lb_h = self.queue_listbox.winfo_height()
      total_rows = self.queue_listbox.size()
      stale_ids: list[int] = []

      for item_id, bar in list(self._inline_progress_bars.items()):
        idx = self._find_queue_index_by_id(item_id)
        if (
            idx is None
            or idx >= len(self.queue_statuses)
            or self.queue_statuses[idx] != "processing"
        ):
          stale_ids.append(item_id)
          continue

        f_rows = self._get_file_lb_rows(idx)
        if f_rows is None:
          bar.place_forget()
          continue
        row_info = f_rows[1]
        if row_info >= total_rows or lb_w <= 24 or lb_h <= 10:
          bar.place_forget()
          continue

        bbox = self.queue_listbox.bbox(row_info)
        if bbox is None or bbox[1] + bbox[3] <= 0 or bbox[1] >= lb_h:
          bar.place_forget()
          continue

        ix0, _iy0, ix1, _iy1, iw, _ = self._get_listbox_inner_rect()
        bar_h = max(13, bbox[3] - 2)
        right_pad = 12 if self.merge_groups else 6
        bar_w = max(48, iw - right_pad)
        bar.place(
            x=ix0 + 2,
            y=bbox[1] + 1,
            width=bar_w,
            height=bar_h,
            bordermode="outside",
        )

      for iid in stale_ids:
        self._remove_inline_progress_bar(iid)

      self._raise_all_merge_overlays()
    except tk.TclError:
      pass

  def _on_queue_yscroll(self, first: str, last: str):
    """垂直捲動同步回呼：更新捲軸並即時跟隨移動清單內嵌進度條"""
    try:
      self.queue_scroll_y.set(first, last)
    except tk.TclError:
      pass
    cur_yscroll = (first, last)
    if (
        not self._syncing_listbox_sel
        and self._last_queue_yscroll is not None
        and cur_yscroll != self._last_queue_yscroll
    ):
      self._hide_queue_hover_tip()
    self._last_queue_yscroll = cur_yscroll
    self._sync_inline_progress_overlays()
    self._redraw_merge_brackets()

  def _get_batch_active_elapsed_locked(self, now: float) -> float:
    """呼叫端須持有 _batch_lock：計算扣除暫停時間後的實際編碼經過秒數（供 ETA 速率估算）"""
    if self._batch_start_ts is None:
      return 0.0
    paused = self._batch_paused_total_sec
    if self._batch_pause_started_ts is not None:
      paused += max(0.0, now - max(self._batch_start_ts, self._batch_pause_started_ts))
    return max(0.0, (now - self._batch_start_ts) - paused)

  def _get_batch_wall_elapsed_locked(self, now: float) -> float:
    """呼叫端須持有 _batch_lock：計算自點擊開始起扣除暫停時間後的整批實際總耗時"""
    if self._batch_wall_start_ts is None:
      return 0.0
    paused = self._batch_wall_paused_sec
    if self._batch_pause_started_ts is not None:
      paused += max(
          0.0, now - max(self._batch_wall_start_ts, self._batch_pause_started_ts)
      )
    return max(0.0, (now - self._batch_wall_start_ts) - paused)

  def _set_item_actual_work(self, item_id: int, actual_work: float):
    """背景工作執行緒呼叫：開啟檔案得知實際解析度與總幀數後，校準該檔像素工作量權重"""
    actual_w = max(1.0, float(actual_work))
    with self._batch_lock:
      if not self._batch_active:
        return
      self._batch_item_weights[item_id] = actual_w
      self._batch_active_done_work.setdefault(item_id, 0.0)

  def _compute_overall_progress_locked(
      self, now: float | None = None, force_eta: bool = False
  ) -> tuple[float, float | None]:
    """呼叫端須持有 _batch_lock：依總像素工作量計算平滑整體百分比與估算剩餘秒數"""
    done_work = self._batch_encoded_work + sum(
        self._batch_active_done_work.values()
    )
    rem_work = sum(
        max(0.0, w - self._batch_active_done_work.get(iid, 0.0))
        for iid, w in self._batch_item_weights.items()
    )
    total_work = done_work + rem_work

    if total_work > 0.0:
      raw_pct = (done_work * 100.0) / total_work
      if rem_work > 0.0 or self._batch_tasks or self._active_worker_count > 0:
        pct = min(99.9, max(0.0, raw_pct))
      else:
        pct = 100.0
    else:
      raw_pct = self._batch_processed * 100.0 / max(1, self._batch_total)
      if self._batch_tasks or self._active_worker_count > 0:
        pct = min(99.9, max(0.0, raw_pct))
      else:
        pct = min(100.0, max(0.0, raw_pct))

    if now is None:
      now = time.monotonic()

    # 暫停期間凍結剩餘時間估算值，避免時間漂移
    if self._batch_pause_started_ts is not None:
      return pct, self._batch_last_eta_sec

    active_elapsed = self._get_batch_active_elapsed_locked(now)
    if active_elapsed > 0.0 and (
        not self._batch_work_samples
        or (active_elapsed - self._batch_work_samples[-1][0]) >= 0.4
    ):
      self._batch_work_samples.append((active_elapsed, done_work))
      while (
          len(self._batch_work_samples) > 2
          and (active_elapsed - self._batch_work_samples[1][0]) >= 15.0
      ):
        self._batch_work_samples.popleft()

    if force_eta or (now - self._batch_last_eta_ts) >= 0.5:
      self._batch_last_eta_ts = now
      if active_elapsed < 1.0 or done_work <= 0.0:
        self._batch_last_eta_sec = None
      else:
        cum_rate = done_work / active_elapsed
        raw_rate = cum_rate
        if active_elapsed >= 6.0 and len(self._batch_work_samples) >= 2:
          t0, w0 = self._batch_work_samples[0]
          dt = active_elapsed - t0
          dw = done_work - w0
          if dt >= 3.0 and dw > 0.0:
            raw_rate = 0.6 * (dw / dt) + 0.4 * cum_rate

        if self._batch_ema_rate is None:
          self._batch_ema_rate = raw_rate
        else:
          self._batch_ema_rate = 0.35 * raw_rate + 0.65 * self._batch_ema_rate

        if self._batch_ema_rate > 0.0:
          self._batch_last_eta_sec = max(0.0, rem_work / self._batch_ema_rate)
        else:
          self._batch_last_eta_sec = None

    return pct, self._batch_last_eta_sec

  def _apply_overall_progress_ui(
      self, pct: float, eta_sec: float | None, active: bool = True
  ):
    """主執行緒限定：更新整體進度條平滑填滿比例與剩餘時間文字"""
    self._overall_progress_pct = max(0.0, min(100.0, float(pct)))
    self._overall_progress_active = bool(active)
    try:
      if active:
        if self._overall_progress_pct <= 0.0:
          lbl = self.t("prog_initializing")
        else:
          if self._overall_progress_pct < 1.0:
            pct_str = f"{max(0.1, self._overall_progress_pct):.1f}"
          else:
            pct_str = str(min(99, int(self._overall_progress_pct)))
          lbl = self.t("prog_eta_fmt", pct=pct_str, eta=format_eta(eta_sec))
        self.progress.set_progress(self._overall_progress_pct, lbl)
      else:
        self.progress.set_progress(self._overall_progress_pct, None)
    except tk.TclError:
      pass

  def _finish_overall_progress_ui(
      self, completed: bool, elapsed_sec: float | None = None
  ):
    """主執行緒限定：批次結束或中斷時停止定時更新並收斂整體進度條顯示（完成時附帶總耗時）"""
    self._cancel_eta_tick()
    if completed:
      self._overall_progress_pct = 100.0
      self._overall_progress_active = False
      if elapsed_sec is not None:
        self._batch_last_elapsed_sec = max(0.0, float(elapsed_sec))
        lbl = self.t(
            "prog_done_elapsed_fmt",
            elapsed=format_elapsed(self._batch_last_elapsed_sec),
        )
        try:
          self.progress.set_progress(100.0, lbl)
        except tk.TclError:
          pass
      else:
        self._batch_last_elapsed_sec = None
        self._apply_overall_progress_ui(100.0, None, active=False)
    else:
      self._batch_last_elapsed_sec = None
      self._apply_overall_progress_ui(
          self._overall_progress_pct, None, active=False
      )

  def _cancel_eta_tick(self):
    if self._eta_tick_after_id is not None:
      try:
        self.root.after_cancel(self._eta_tick_after_id)
      except tk.TclError:
        pass
      self._eta_tick_after_id = None

  def _start_eta_tick(self):
    self._cancel_eta_tick()
    try:
      self._eta_tick_after_id = self.root.after(500, self._eta_tick)
    except tk.TclError:
      self._eta_tick_after_id = None

  def _eta_tick(self):
    """主執行緒定時回呼（0.5 秒）：即使單幀耗時較長也能穩定刷新剩餘時間估算"""
    self._eta_tick_after_id = None
    with self._batch_lock:
      if not self._batch_active or self.stop_event.is_set():
        return
      overall_pct, overall_eta = self._compute_overall_progress_locked()
    self._apply_overall_progress_ui(overall_pct, overall_eta, active=True)
    try:
      self._eta_tick_after_id = self.root.after(500, self._eta_tick)
    except tk.TclError:
      self._eta_tick_after_id = None

  def _report_item_progress(
      self,
      item_id: int,
      percent: float | int | None = None,
      fps_val: float | None = None,
      completed_work: float | None = None,
  ):
    """背景工作執行緒呼叫：合併節流回報單檔進度 %、即時 FPS 與已完成像素工作量"""
    schedule = False
    with self._batch_lock:
      work_changed = False
      if completed_work is not None and item_id in self._batch_item_weights:
        clamped_w = max(
            0.0, min(self._batch_item_weights[item_id], float(completed_work))
        )
        if clamped_w > 0.0 and self._batch_start_ts is None:
          self._batch_start_ts = time.monotonic()
        if clamped_w != self._batch_active_done_work.get(item_id):
          self._batch_active_done_work[item_id] = clamped_w
          work_changed = True

      cur_pct, cur_fps = self._item_live_progress.get(item_id, (-1.0, None))
      new_pct = (
          cur_pct
          if percent is None
          else max(-1.0, min(100.0, float(percent)))
      )
      new_fps = cur_fps if fps_val is None else float(fps_val)
      if (
          not work_changed
          and (new_pct, new_fps) == (cur_pct, cur_fps)
          and item_id in self._item_live_progress
      ):
        return
      self._item_live_progress[item_id] = (new_pct, new_fps)
      self._dirty_progress_ids.add(item_id)
      if not self._progress_flush_scheduled:
        self._progress_flush_scheduled = True
        schedule = True

    if schedule:
      if self._safe_ui_after(50, self._flush_queue_progress_ui) is None:
        with self._batch_lock:
          self._progress_flush_scheduled = False

  def _flush_queue_progress_ui(self):
    """主執行緒限定：將批次暫存的各檔案進度、FPS 與平滑整體進度同步刷新至 UI"""
    with self._batch_lock:
      self._progress_flush_scheduled = False
      dirty = list(self._dirty_progress_ids)
      self._dirty_progress_ids.clear()
      snapshots = {
          iid: self._item_live_progress.get(iid)
          for iid in dirty
          if iid in self._item_live_progress
      }
      overall_snap = (
          self._compute_overall_progress_locked()
          if (self._batch_active and not self.stop_event.is_set())
          else None
      )

    need_sync = False
    for iid, snap in snapshots.items():
      if snap is None:
        continue
      idx = self._find_queue_index_by_id(iid)
      if idx is None or self.queue_statuses[idx] != "processing":
        self._remove_inline_progress_bar(iid)
        continue
      is_new = iid not in self._inline_progress_bars
      bar = self._ensure_inline_progress_bar(iid)
      bar.set_progress(snap[0], snap[1])
      if is_new:
        need_sync = True

    if need_sync:
      self._sync_inline_progress_overlays()

    if overall_snap is not None:
      self._apply_overall_progress_ui(
          overall_snap[0], overall_snap[1], active=True
      )

  def _apply_queue_item_status(
      self, idx: int, status: str, scroll_to: bool = False
  ):
    """主執行緒限定：原地更新指定清單項目的前綴符號、雙列顏色與內嵌進度條"""
    try:
      if not (0 <= idx < len(self.queue_files)):
        return
      f_rows = self._get_file_lb_rows(idx)
      if f_rows is None:
        return
      row_name, row_info = f_rows
      if row_info >= self.queue_listbox.size():
        return

      item_id = self.queue_item_ids[idx]
      self.queue_statuses[idx] = status
      prefix, name_fg, info_fg = QUEUE_STATUS_STYLE.get(
          status, ("", "", "#666666")
      )
      bg = QUEUE_ROW_BG[idx % 2]
      new_text = self._format_queue_name_row(status, self.queue_display_names[idx])

      was_selected = self.queue_listbox.selection_includes(
          row_name
      ) or self.queue_listbox.selection_includes(row_info)
      yview = self.queue_listbox.yview()
      top_row: int | None = None
      try:
        top_row = int(self.queue_listbox.index("@0,0"))
      except Exception:
        top_row = None

      self._syncing_listbox_sel = True
      try:
        self.queue_listbox.delete(row_name)
        self.queue_listbox.insert(row_name, new_text)
        self.queue_listbox.itemconfig(row_name, fg=name_fg, bg=bg)
        self.queue_listbox.itemconfig(row_info, fg=info_fg, bg=bg)

        if was_selected:
          self.queue_listbox.selection_set(row_name, row_info)
        self._prev_lb_sel = set(self.queue_listbox.curselection())
      finally:
        self._syncing_listbox_sel = False

      # 預設維持使用者目前捲動位置（精確還原頂端列，避免轉檔推進時強制跳回）
      if scroll_to and not self._drag_active:
        self.queue_listbox.see(row_info)
        self.queue_listbox.see(row_name)
      elif top_row is not None:
        try:
          self.queue_listbox.yview(top_row)
        except Exception:
          self.queue_listbox.yview_moveto(yview[0])
      else:
        self.queue_listbox.yview_moveto(yview[0])

      if status == "processing":
        with self._batch_lock:
          pct, fps_val = self._item_live_progress.setdefault(
              item_id, (-1.0, None)
          )
        bar = self._ensure_inline_progress_bar(item_id)
        bar.set_progress(pct, fps_val, init_text=self.t("prog_initializing"))
        if pct < 0.0:
          self._ensure_inline_anim_timer()
      else:
        self._remove_inline_progress_bar(item_id)

      self._sync_inline_progress_overlays()
      self._update_queue_header()
      self._update_remove_btn_state()
      self._update_clear_done_btn_state()
      if self.merge_groups:
        self._redraw_merge_brackets()
    except tk.TclError:
      pass

  def _set_queue_item_status_by_id(
      self, item_id: int, status: str, scroll_to: bool = False
  ):
    def _apply():
      idx = self._find_queue_index_by_id(item_id)
      if idx is not None:
        self._apply_queue_item_status(idx, status, scroll_to)

    self._safe_ui_after(0, _apply)

  # ================= 即時單幀預覽控制（單槽覆寫、專用背景縮放執行緒） =================
  def _set_preview_info(self, text: str):
    if text != self._last_preview_info_text:
      self._last_preview_info_text = text
      self.preview_info.configure(text=text)

  def _format_display_filename(self, canvas_w: int) -> str:
    # 依目前預覽畫布寬度動態估算可容納字元數，維持單行不換行
    max_chars = max(18, min(64, canvas_w // 8))
    return truncate_filename_middle(self.preview_filename, max_chars=max_chars)

  def _preview_prep_worker(self):
    """專用背景預備執行緒：Windows GDI 模式免縮放直接封裝 BGRX；其餘平台預先縮放"""
    while True:
      with self.preview_lock:
        while self._preview_raw_slot is None and not self._preview_prep_stop:
          self._preview_prep_cond.wait()
        if self._preview_prep_stop:
          return
        slot = self._preview_raw_slot
        self._preview_raw_slot = None
        if slot is None:
          continue
        session_id, rgb_frame, frame_idx, total_frames, exact_target = slot
        if session_id != self._preview_session_id:
          continue
        canvas_w, canvas_h = self.preview_canvas_size

      exact = self.exact_preview_size
      upscale = self.upscale_preview
      use_gdi = self._gdi_enabled
      try:
        orig_img = rgb_frame
        if (
            orig_img.width > PREVIEW_MAX_CACHE[0]
            or orig_img.height > PREVIEW_MAX_CACHE[1]
        ):
          orig_img = orig_img.copy()
          orig_img.thumbnail(PREVIEW_MAX_CACHE, Image.Resampling.BILINEAR)

        src_size = orig_img.size
        if use_gdi:
          if orig_img.mode != "RGB":
            orig_img = orig_img.convert("RGB")
          dib_bytes = orig_img.tobytes("raw", "BGRX")
          prepared_img = None
          kept_orig = None
        else:
          tw, th = compute_preview_display_size(
              src_size[0],
              src_size[1],
              canvas_w,
              canvas_h,
              exact,
              exact_target,
              upscale,
          )
          if src_size == (tw, th):
            prepared_img = orig_img
          else:
            prepared_img = orig_img.resize((tw, th), Image.Resampling.BILINEAR)
          dib_bytes = None
          kept_orig = orig_img
      except Exception:
        continue

      with self.preview_lock:
        if session_id != self._preview_session_id:
          continue
        self._next_frame_id += 1
        self._latest_preview_frame = (
            self._next_frame_id,
            prepared_img,
            kept_orig,
            dib_bytes,
            src_size,
            frame_idx,
            max(total_frames, frame_idx),
            exact_target,
        )

  def _push_preview_frame(
      self,
      rgb_frame: Image.Image,
      frame_idx: int,
      total_frames: int,
      session_id: int,
      exact_target: tuple[int, int] | None = None,
  ):
    """背景執行緒呼叫：非同步投遞最新影格至縮放執行緒（零阻塞、零累積記憶體）"""
    with self.preview_lock:
      if session_id != self._preview_session_id:
        return
      self._preview_raw_slot = (
          session_id,
          rgb_frame,
          frame_idx,
          max(total_frames, frame_idx),
          exact_target,
      )
      self._preview_prep_cond.notify()

  def _try_claim_preview(
      self, item_id: int, filename: str, output_size: tuple[int, int]
  ) -> int | None:
    """多檔並行時由單一執行中任務認領預覽畫面所有權"""
    with self.preview_lock:
      if (
          self._preview_owner_item_id is not None
          and self._preview_owner_item_id != item_id
      ):
        return None
      self._preview_owner_item_id = item_id
      cur_fps_lbl = self._latest_conv_fps_label or self.t("proc_fps_idle")
    return self.start_preview(
        filename, cur_fps_lbl, output_size, owner_item_id=item_id
    )

  def _release_preview_owner(self, item_id: int):
    """任務結束時釋放預覽所有權，讓其他仍在轉檔的並行工作無縫接手"""
    with self.preview_lock:
      if self._preview_owner_item_id == item_id:
        self._preview_owner_item_id = None

  def _adjust_window_size_for_preview(self):
    """若同時勾選預覽與固定輸出解析度，僅變更視窗大小（不鎖定 resizable）"""
    should_resize = (
        self.preview_active
        and self.enable_preview
        and self.exact_preview_size
        and self.preview_target_size is not None
    )
    if not should_resize:
      return

    target_img_w, target_img_h = self.preview_target_size
    try:
      self.root.update_idletasks()
      cur_win_w = self.root.winfo_width()
      cur_win_h = self.root.winfo_height()
      cur_can_w = self.preview_canvas.winfo_width()
      cur_can_h = self.preview_canvas.winfo_height()

      extra_w = (cur_win_w - cur_can_w) if cur_can_w > 10 else 820
      extra_h = (cur_win_h - cur_can_h) if cur_can_h > 10 else 80

      new_w = max(MIN_WINDOW_WIDTH, target_img_w + extra_w)
      new_h = max(MIN_WINDOW_HEIGHT, target_img_h + extra_h)
      new_size = (new_w, new_h)

      if self.last_resized_size == new_size and (cur_win_w, cur_win_h) == new_size:
        return

      if (cur_win_w, cur_win_h) != new_size:
        self.root.geometry(f"{new_w}x{new_h}")
        self.root.update_idletasks()

      self.last_resized_size = new_size
    except tk.TclError:
      pass

  def _cancel_resize_timers(self):
    for attr in (
        "_resize_fast_after_id",
        "_resize_hq_after_id",
        "_resize_info_after_id",
    ):
      aid = getattr(self, attr, None)
      if aid is not None:
        try:
          self.root.after_cancel(aid)
        except tk.TclError:
          pass
        setattr(self, attr, None)
    self._resizing_preview = False

  def _run_resize_fast_redraw(self):
    self._resize_fast_after_id = None
    self._last_resize_draw_ts = time.monotonic()
    self._redraw_canvas(fast=True)

  def _run_resize_hq_redraw(self):
    self._resize_hq_after_id = None
    if self._resize_fast_after_id is not None:
      try:
        self.root.after_cancel(self._resize_fast_after_id)
      except tk.TclError:
        pass
      self._resize_fast_after_id = None
    self._resizing_preview = False
    if self._gdi_enabled and self._gdi_surface is not None:
      self._gdi_surface.request_hq_repaint()
      self._sync_preview_backend_badge()
      self._refresh_preview_info_label()
    else:
      self._redraw_canvas(fast=False)

  def _run_resize_info_refresh(self):
    self._resize_info_after_id = None
    self._refresh_preview_info_label()

  def _on_canvas_resize(self, _event=None):
    """預覽畫布縮放回呼：Windows 下由 Win32 GDI 同步原生拉伸，停手後補繪 HALFTONE 與資訊列"""
    try:
      w = self.preview_canvas.winfo_width()
      h = self.preview_canvas.winfo_height()
      if w <= 10 or h <= 10:
        return

      self.preview_canvas.coords(self._canvas_img_id, w // 2, h // 2)
      self.preview_canvas.coords(self._canvas_text_id, w // 2, h // 2)

      if (w, h) == self._last_canvas_size:
        return

      self._last_canvas_size = (w, h)
      with self.preview_lock:
        self.preview_canvas_size = (w, h)

      if (
          self.current_frame_entry is not None
          and self.enable_preview
          and self.preview_active
      ):
        (
            frame_id,
            _,
            _,
            dib_bytes,
            src_size,
            _,
            _,
            exact_target,
        ) = self.current_frame_entry
        tw, th = compute_preview_display_size(
            src_size[0],
            src_size[1],
            w,
            h,
            self.exact_preview_size,
            exact_target,
            self.upscale_preview,
        )

        # Windows 原生 GDI 路徑：WM_SIZE 已同步拉伸重繪，這裡只更新顯示尺寸與排程停手高畫質補繪
        if self._gdi_enabled and self._gdi_surface is not None and dib_bytes is not None:
          self._last_display_img_size = (tw, th)
          if self._resize_info_after_id is not None:
            try:
              self.root.after_cancel(self._resize_info_after_id)
            except tk.TclError:
              pass
          self._resize_info_after_id = self.root.after(
              80, self._run_resize_info_refresh
          )
          if self._resize_hq_after_id is not None:
            try:
              self.root.after_cancel(self._resize_hq_after_id)
            except tk.TclError:
              pass
          self._resize_hq_after_id = self.root.after(
              120, self._run_resize_hq_redraw
          )
          return

        # 非 Windows 回退路徑：實際顯示像素尺寸未變時跳過重建 PhotoImage
        if (
            self._displayed_frame_id == frame_id
            and self._displayed_render_key == (tw, th, False)
        ):
          if self._resize_info_after_id is not None:
            try:
              self.root.after_cancel(self._resize_info_after_id)
            except tk.TclError:
              pass
          self._resize_info_after_id = self.root.after(
              80, self._run_resize_info_refresh
          )
          return

        self._resizing_preview = True
        now = time.monotonic()
        if (now - self._last_resize_draw_ts) >= 0.045:
          if self._resize_fast_after_id is not None:
            try:
              self.root.after_cancel(self._resize_fast_after_id)
            except tk.TclError:
              pass
            self._resize_fast_after_id = None
          self._last_resize_draw_ts = now
          self._redraw_canvas(fast=True)
        elif self._resize_fast_after_id is None:
          self._resize_fast_after_id = self.root.after(
              45, self._run_resize_fast_redraw
          )

        if self._resize_hq_after_id is not None:
          try:
            self.root.after_cancel(self._resize_hq_after_id)
          except tk.TclError:
            pass
        self._resize_hq_after_id = self.root.after(
            120, self._run_resize_hq_redraw
        )
      else:
        self._refresh_preview_info_label()
    except tk.TclError:
      pass

  def _redraw_canvas(self, force: bool = False, fast: bool = False):
    try:
      w = self.preview_canvas.winfo_width()
      h = self.preview_canvas.winfo_height()
      if w <= 10 or h <= 10:
        return

      fps_label = self.preview_fps_label

      if (
          self.current_frame_entry is not None
          and self.enable_preview
          and self.preview_active
      ):
        (
            frame_id,
            prepared_img,
            orig_img,
            dib_bytes,
            src_size,
            frame_idx,
            total_frames,
            exact_target,
        ) = self.current_frame_entry
        exact = self.exact_preview_size
        upscale = self.upscale_preview
        eff_exact_target = (
            self.preview_target_size
            if (
                self._preview_mode == "selection"
                and self.preview_target_size is not None
            )
            else exact_target
        )
        tw, th = compute_preview_display_size(
            src_size[0],
            src_size[1],
            w,
            h,
            exact,
            eff_exact_target,
            upscale,
        )

        # Windows 原生 Win32 GDI 繪製路徑（完全略過 ImageTk.PhotoImage 與主執行緒像素縮放）
        if self._gdi_enabled and self._gdi_surface is not None and dib_bytes is not None:
          render_key = (tw, th, bool(fast))
          if (
              not force
              and self._displayed_frame_id == frame_id
              and self._displayed_render_key == render_key
          ):
            return

          self.current_photo = None
          self._displayed_frame_id = frame_id
          self._displayed_render_key = render_key
          self._last_display_img_size = (tw, th)
          self.preview_canvas.itemconfigure(
              self._canvas_text_id, state="hidden"
          )
          self.preview_canvas.itemconfigure(
              self._canvas_img_id, image="", state="hidden"
          )
          self._gdi_surface.set_frame(
              dib_bytes,
              src_size[0],
              src_size[1],
              exact=exact,
              exact_target=eff_exact_target,
              upscale=upscale,
              fast=fast,
          )
          self._sync_preview_backend_badge()
          disp_w, disp_h = tw, th
        else:
          if self._gdi_surface is not None:
            self._gdi_surface.clear()
          if orig_img is None:
            return
          use_fast = bool(fast or self._resizing_preview)
          if prepared_img is not None and prepared_img.size == (tw, th):
            render_key = (tw, th, False)
          else:
            render_key = (tw, th, use_fast)

          if (
              not force
              and self._displayed_frame_id == frame_id
              and self._displayed_render_key == render_key
          ):
            return

          if prepared_img is not None and prepared_img.size == (tw, th):
            display_img = prepared_img
          elif orig_img.size == (tw, th):
            display_img = orig_img
          else:
            resample = (
                Image.Resampling.NEAREST
                if use_fast
                else Image.Resampling.BILINEAR
            )
            display_img = orig_img.resize((tw, th), resample)

          photo = ImageTk.PhotoImage(display_img)
          self.current_photo = photo
          self._displayed_frame_id = frame_id
          self._displayed_render_key = render_key
          disp_w, disp_h = display_img.width, display_img.height
          self._last_display_img_size = (disp_w, disp_h)

          self.preview_canvas.itemconfigure(
              self._canvas_text_id, state="hidden"
          )
          self.preview_canvas.itemconfigure(
              self._canvas_img_id, image=photo, state="normal"
          )

        short_name = self._format_display_filename(w)
        if self._preview_mode == "conversion":
          self._set_preview_info(
              self.t(
                  "preview_info_line_conv",
                  name=short_name,
                  frame=frame_idx,
                  total=total_frames,
                  w=disp_w,
                  h=disp_h,
              )
          )
        else:
          self._set_preview_info(
              self.t(
                  "preview_info_line",
                  name=short_name,
                  frame=frame_idx,
                  total=total_frames,
                  w=disp_w,
                  h=disp_h,
                  fps=fps_label,
              )
          )
      else:
        self._displayed_frame_id = None
        self._displayed_render_key = None
        self._last_display_img_size = None
        self.current_photo = None
        if self._gdi_surface is not None:
          self._gdi_surface.clear()
        self.preview_canvas.itemconfigure(
            self._canvas_img_id, image="", state="hidden"
        )
        self.preview_canvas.itemconfigure(
            self._canvas_text_id,
            text=self.preview_status_text,
            state="normal",
        )
        if self.preview_active:
          short_name = self._format_display_filename(w)
          if self._preview_mode == "conversion":
            sub_text = (
                self.t("preview_waiting_conv")
                if self.enable_preview
                else self.t("preview_off_conv")
            )
          else:
            sub_text = (
                self.t("preview_waiting", fps=fps_label)
                if self.enable_preview
                else self.t("preview_off_sub", fps=fps_label)
            )
          self._set_preview_info(f"{short_name}\n{sub_text}")
        else:
          self._set_preview_info(" \n ")
    except tk.TclError:
      pass

  def _refresh_preview_info_label(self):
    """主執行緒呼叫：僅更新預覽下方資訊列文字，不重繪畫布也不重置播放進度"""
    try:
      w = self.preview_canvas.winfo_width()
      if w <= 10 or not self.preview_active:
        return
      short_name = self._format_display_filename(w)
      fps_label = self.preview_fps_label
      if (
          self.current_frame_entry is not None
          and self.enable_preview
          and self._last_display_img_size is not None
      ):
        _, _, _, _, _, frame_idx, total_frames, _ = self.current_frame_entry
        disp_w, disp_h = self._last_display_img_size
        if self._preview_mode == "conversion":
          self._set_preview_info(
              self.t(
                  "preview_info_line_conv",
                  name=short_name,
                  frame=frame_idx,
                  total=total_frames,
                  w=disp_w,
                  h=disp_h,
              )
          )
        else:
          self._set_preview_info(
              self.t(
                  "preview_info_line",
                  name=short_name,
                  frame=frame_idx,
                  total=total_frames,
                  w=disp_w,
                  h=disp_h,
                  fps=fps_label,
              )
          )
      else:
        if self._preview_mode == "conversion":
          sub_text = (
              self.t("preview_waiting_conv")
              if self.enable_preview
              else self.t("preview_off_conv")
          )
        else:
          sub_text = (
              self.t("preview_waiting", fps=fps_label)
              if self.enable_preview
              else self.t("preview_off_sub", fps=fps_label)
          )
        self._set_preview_info(f"{short_name}\n{sub_text}")
    except tk.TclError:
      pass

  def start_preview(
      self,
      filename: str,
      fps_label: str,
      output_size: tuple[int, int],
      owner_item_id: int | None = None,
  ) -> int:
    """初始化轉檔中檔案的即時單幀預覽並回傳 session_id"""
    self._sel_preview_token += 1
    self._sel_preview_ids = ()
    with self._sel_preview_lock:
      self._sel_preview_playlist = []
      self._sel_preview_current_id = None
      self._sel_preview_paused = False
      self._sel_preview_dragging = False
      self._sel_preview_seek_target = None
      self._sel_preview_video_dur = None
      self._sel_preview_cond.notify_all()

    with self.preview_lock:
      self._preview_session_id += 1
      session_id = self._preview_session_id
      self._preview_owner_item_id = owner_item_id
      self._preview_raw_slot = None
      self._latest_preview_frame = None
      if owner_item_id is None:
        self._latest_conv_fps_val = None
        self._latest_conv_fps_label = None
      self._next_frame_id = 0

    def _init():
      with self.preview_lock:
        if session_id != self._preview_session_id:
          return
      self._cancel_preview_timer()
      self._hide_video_timeline()
      self._preview_mode = "conversion"
      self.preview_active = True
      self.preview_fps_label = fps_label
      self.preview_filename = filename
      self.preview_target_size = output_size
      self.current_frame_entry = None
      self.current_photo = None
      self._displayed_frame_id = None
      self._displayed_render_key = None
      self._last_display_img_size = None
      self._set_preview_status(
          "preview_loading" if self.enable_preview else "preview_disabled"
      )
      self._adjust_window_size_for_preview()
      self._redraw_canvas(force=True)
      self._tick_preview()

    self._safe_ui_after(0, _init)
    return session_id

  def stop_preview(self):
    with self.preview_lock:
      self._preview_session_id += 1
      session_id = self._preview_session_id
      self._preview_owner_item_id = None
      self._preview_raw_slot = None
      self._latest_preview_frame = None
      self._latest_conv_fps_val = None
      self._latest_conv_fps_label = None

    def _clear():
      with self.preview_lock:
        if session_id != self._preview_session_id:
          return
      self._preview_mode = "none"
      self.preview_active = False
      self._cancel_preview_timer()
      self.current_frame_entry = None
      self.current_photo = None
      self._displayed_frame_id = None
      self._displayed_render_key = None
      self._last_display_img_size = None
      self.preview_filename = ""
      self.preview_target_size = None
      self.last_resized_size = None
      self._set_preview_status("preview_idle")
      self._redraw_canvas(force=True)

    self._safe_ui_after(0, _clear)

  def _stop_selection_preview(self, clear_canvas: bool = True):
    """主執行緒呼叫：結束清單選取項目的待機動畫預覽"""
    self._sel_preview_token += 1
    self._sel_preview_ids = ()
    with self._sel_preview_lock:
      self._sel_preview_playlist = []
      self._sel_preview_current_id = None
      self._sel_preview_paused = False
      self._sel_preview_dragging = False
      self._sel_preview_seek_target = None
      self._sel_preview_video_dur = None
      self._sel_preview_cond.notify_all()

    self._hide_video_timeline()

    if self._preview_mode != "selection":
      return

    with self.preview_lock:
      self._preview_session_id += 1
      self._preview_raw_slot = None
      self._latest_preview_frame = None
      self._latest_conv_fps_val = None
      self._latest_conv_fps_label = None

    self._preview_mode = "none"
    self.preview_active = False
    self._cancel_preview_timer()
    self.current_frame_entry = None
    self.current_photo = None
    self._displayed_frame_id = None
    self._displayed_render_key = None
    self._last_display_img_size = None
    self.preview_filename = ""
    self.preview_target_size = None
    self._sel_preview_src_size = None
    self.last_resized_size = None
    self._set_preview_status("preview_idle")
    if clear_canvas:
      self._redraw_canvas(force=True)

  def _sync_selection_preview(self, force_restart: bool = False):
    """主執行緒呼叫：依清單選取更新待機預覽；若目前播放中檔案仍在選取內則不重置繼續播放"""
    if self.is_running:
      return

    selected_indices = self._get_selected_file_indices()
    if not selected_indices:
      self._stop_selection_preview(clear_canvas=True)
      return

    playlist_ids = tuple(self.queue_item_ids[i] for i in selected_indices)
    if (
        not force_restart
        and self._preview_mode == "selection"
        and playlist_ids == self._sel_preview_ids
    ):
      return

    fallback_fps = self._get_effective_output_fps()
    auto_fps = bool(self.auto_fps_var.get())

    playlist: list[tuple[int, Path, str, list[int], float | None]] = [
        (
            self.queue_item_ids[i],
            self.queue_files[i],
            self.queue_display_names[i],
            list(self.queue_frame_durations[i]),
            self.queue_detected_fps[i],
        )
        for i in selected_indices
    ]

    # 若目前正在播放的檔案仍在新選取清單內：直接熱更新播放清單，不重置動畫進度
    if not force_restart and self._preview_mode == "selection":
      live_updated = False
      new_title = ""
      with self._sel_preview_lock:
        cur_id = self._sel_preview_current_id
        if cur_id is not None and cur_id in playlist_ids:
          speed_changed = (
              fallback_fps != self._sel_preview_fallback_fps
              or auto_fps != self._sel_preview_auto_fps
          )
          self._sel_preview_playlist = playlist
          self._sel_preview_fallback_fps = fallback_fps
          self._sel_preview_auto_fps = auto_fps
          if speed_changed:
            self._sel_preview_speed_ver += 1
            self._sel_preview_cond.notify_all()
          pos = playlist_ids.index(cur_id) + 1
          cur_disp = playlist[pos - 1][2]
          new_title = (
              f"[{pos}/{len(playlist)}] {cur_disp}"
              if len(playlist) > 1
              else cur_disp
          )
          live_updated = True

      if live_updated:
        self._sel_preview_ids = playlist_ids
        self.preview_filename = new_title
        self._refresh_preview_info_label()
        return

    # 全新選取、強制重啟、或目前播放中檔案已被取消選取時，啟動新預覽播放執行緒
    self._sel_preview_token += 1
    token = self._sel_preview_token
    self._sel_preview_ids = playlist_ids
    self._preview_mode = "selection"

    with self._sel_preview_lock:
      self._sel_preview_playlist = playlist
      self._sel_preview_current_id = playlist[0][0]
      self._sel_preview_fallback_fps = fallback_fps
      self._sel_preview_auto_fps = auto_fps
      self._sel_preview_paused = False
      self._sel_preview_dragging = False
      self._sel_preview_seek_target = None
      self._sel_preview_video_dur = None
      self._sel_preview_cond.notify_all()
    self._hide_video_timeline()

    with self.preview_lock:
      self._preview_session_id += 1
      session_id = self._preview_session_id
      self._preview_raw_slot = None
      self._latest_preview_frame = None
      self._latest_conv_fps_val = None
      self._latest_conv_fps_label = None
      self._next_frame_id = 0

    self._cancel_preview_timer()
    self.preview_active = True
    first_name = (
        f"[1/{len(playlist)}] {playlist[0][2]}"
        if len(playlist) > 1
        else playlist[0][2]
    )
    self.preview_filename = first_name
    self.preview_fps_label = self.t("preview_short")
    self._preview_fps_is_static = False
    self._preview_fps_is_loading_short = True
    self._preview_fps_spec = None
    self.preview_target_size = None
    self._sel_preview_src_size = None
    self.current_frame_entry = None
    self.current_photo = None
    self._displayed_frame_id = None
    self._displayed_render_key = None
    self._last_display_img_size = None
    self._set_preview_status(
        "preview_loading" if self.enable_preview else "preview_disabled"
    )
    self._redraw_canvas(force=True)
    self._tick_preview()

    threading.Thread(
        target=self._selection_preview_worker,
        args=(token, session_id),
        daemon=True,
    ).start()

  def _show_video_timeline(self, duration_sec: float, current_sec: float = 0.0):
    """主執行緒限定：顯示影片預覽時間軸"""
    if not hasattr(self, "video_timeline_bar"):
      return
    try:
      with self._sel_preview_lock:
        paused = self._sel_preview_paused
      if not self._video_timeline_visible:
        self.video_timeline_bar.grid()
        self._video_timeline_visible = True
        self.video_timeline_bar.update_idletasks()
      self.video_timeline_bar.configure_media(
          duration_sec=duration_sec, current_sec=current_sec, paused=paused
      )
    except tk.TclError:
      pass

  def _hide_video_timeline(self):
    """主執行緒限定：隱藏影片預覽時間軸"""
    if not hasattr(self, "video_timeline_bar"):
      return
    try:
      if self._video_timeline_visible:
        self.video_timeline_bar.grid_remove()
        self._video_timeline_visible = False
    except tk.TclError:
      pass

  def _on_timeline_toggle_play(self):
    """主執行緒限定：切換影片預覽播放／暫停"""
    with self._sel_preview_lock:
      if self._sel_preview_video_dur is None:
        return
      self._sel_preview_paused = not self._sel_preview_paused
      new_paused = self._sel_preview_paused
      self._sel_preview_cond.notify_all()
    if hasattr(self, "video_timeline_bar"):
      self.video_timeline_bar.set_paused(new_paused)

  def _on_timeline_seek_start(self):
    """主執行緒限定：開始拖拉影片時間軸"""
    with self._sel_preview_lock:
      self._sel_preview_dragging = True
      self._sel_preview_cond.notify_all()

  def _on_timeline_seek(self, target_sec: float):
    """主執行緒限定：拖拉或點擊時間軸指定目標秒數（最新位置覆蓋舊請求，即時跳轉）"""
    with self._sel_preview_lock:
      dur = self._sel_preview_video_dur
      if dur is None or dur <= 0.0:
        return
      clamped = max(0.0, min(dur, float(target_sec)))
      self._sel_preview_seek_target = clamped
      self._sel_preview_last_rel_sec = clamped
      self._sel_preview_seek_ver += 1
      self._sel_preview_cond.notify_all()

  def _on_timeline_seek_end(self, target_sec: float):
    """主執行緒限定：放開時間軸拖拉，定位到最終秒數並依播放／暫停狀態繼續"""
    with self._sel_preview_lock:
      dur = self._sel_preview_video_dur
      self._sel_preview_dragging = False
      if dur is not None and dur > 0.0:
        clamped = max(0.0, min(dur, float(target_sec)))
        self._sel_preview_seek_target = clamped
        self._sel_preview_last_rel_sec = clamped
        self._sel_preview_seek_ver += 1
      self._sel_preview_cond.notify_all()

  def _on_timeline_step_seek(self, direction: int):
    """主執行緒限定：在時間軸上捲動滑鼠滾輪微調前後畫面（暫停時逐幀步進，播放時步進 1 秒）"""
    with self._sel_preview_lock:
      dur = self._sel_preview_video_dur
      if dur is None or dur <= 0.0:
        return
      if self._sel_preview_paused:
        step = 1.0 / max(1.0, self._sel_preview_video_fps)
      else:
        step = max(0.1, min(1.0, dur / 30.0))
      cur = self._sel_preview_last_rel_sec
      target = max(0.0, min(dur, cur + (step if direction > 0 else -step)))
      self._sel_preview_seek_target = target
      self._sel_preview_last_rel_sec = target
      self._sel_preview_seek_ver += 1
      self._sel_preview_cond.notify_all()
    if hasattr(self, "video_timeline_bar"):
      self.video_timeline_bar.set_position(target, dur)

  def _sleep_selection_preview(
      self,
      seconds: float,
      token: int,
      expected_speed_ver: int | None = None,
      expected_seek_ver: int | None = None,
      break_on_pause: bool = False,
  ) -> bool:
    """可即時喚醒的待機預覽等待；回傳 True 代表仍有效（含速度／時間軸異動喚醒），False 代表已取消"""
    deadline = time.monotonic() + seconds
    with self._sel_preview_lock:
      while True:
        if token != self._sel_preview_token or self.is_running:
          return False
        if (
            expected_speed_ver is not None
            and self._sel_preview_speed_ver != expected_speed_ver
        ):
          return True
        if (
            expected_seek_ver is not None
            and self._sel_preview_seek_ver != expected_seek_ver
        ):
          return True
        if break_on_pause and (
            self._sel_preview_paused or self._sel_preview_dragging
        ):
          return True
        rem = deadline - time.monotonic()
        if rem <= 0:
          return True
        self._sel_preview_cond.wait(timeout=min(0.025, rem))

  def _selection_preview_worker(
      self,
      token: int,
      session_id: int,
  ):
    """背景依序播放清單中單選或多選的 WebP 動畫（依輸出 FPS / 和來源一樣即時同步，上限 PREVIEW_MAX_FPS）"""
    last_played_id: int | None = None
    consecutive_failures = 0

    while token == self._sel_preview_token and not self.is_running:
      with self._sel_preview_lock:
        pl = list(self._sel_preview_playlist)
        fallback_fps = self._sel_preview_fallback_fps
        auto_fps = self._sel_preview_auto_fps
        speed_ver = self._sel_preview_speed_ver
        if not pl:
          self._sel_preview_current_id = None
          return

        if last_played_id is None:
          next_idx = 0
        else:
          prev_idx = next(
              (k for k, it in enumerate(pl) if it[0] == last_played_id),
              None,
          )
          next_idx = ((prev_idx + 1) % len(pl)) if prev_idx is not None else 0

        iid, webp_path, disp_name, pre_durs, pre_fps = pl[next_idx]
        self._sel_preview_current_id = iid

      last_played_id = iid

      while not self.enable_preview:
        if not self._sleep_selection_preview(0.05, token):
          return

      if not webp_path.is_file():
        consecutive_failures += 1
        if consecutive_failures >= len(pl):
          with self._sel_preview_lock:
            if token == self._sel_preview_token:
              self._sel_preview_current_id = None

          def _show_missing():
            if token != self._sel_preview_token or self.is_running:
              return
            self._set_preview_status("preview_error")
            self.current_frame_entry = None
            self._redraw_canvas(force=True)

          self._safe_ui_after(0, _show_missing)
          return
        continue

      try:
        def _apply_fps_label_ui(t_snap: dict):
          if token != self._sel_preview_token or self.is_running:
            return
          is_st = t_snap["is_static"]
          self._preview_fps_is_static = is_st
          self._preview_fps_is_loading_short = False
          if is_st:
            self._preview_fps_spec = None
            self.preview_fps_label = self.t("meta_static")
          else:
            base_lbl = t_snap["base_fps_label"]
            is_cap = t_snap["is_capped"]
            cap_val = t_snap["cap_fps"]
            self._preview_fps_spec = (base_lbl, is_cap, cap_val)
            self.preview_fps_label = (
                self.t("preview_fps_capped", fps=base_lbl, cap=cap_val)
                if is_cap
                else base_lbl
            )
          self._refresh_preview_info_label()

        def _post_item_meta(
            item_id, d_name, t_snap, src_sz, video_dur: float | None = None
        ):
          def _update_item_meta():
            if token != self._sel_preview_token or self.is_running:
              return
            with self._sel_preview_lock:
              pl_now = self._sel_preview_playlist
              tot_now = len(pl_now)
              pos_now = next(
                  (k + 1 for k, it in enumerate(pl_now) if it[0] == item_id),
                  1,
              )
            self.preview_filename = (
                f"[{pos_now}/{tot_now}] {d_name}" if tot_now > 1 else d_name
            )
            self._sel_preview_src_size = src_sz
            self.preview_target_size = compute_output_dimensions(
                src_sz[0],
                src_sz[1],
                scale_pct=self.scale_pct,
                target_res=(self.saved_target_res if self.use_target_res else None),
                keep_aspect=self.target_res_keep_aspect,
            )
            if video_dur is not None and video_dur > 0.0:
              self._show_video_timeline(video_dur, 0.0)
            else:
              self._hide_video_timeline()
            self._adjust_window_size_for_preview()
            _apply_fps_label_ui(t_snap)

          self._safe_ui_after(0, _update_item_meta)

        if is_video_media_path(webp_path):
          with av.open(str(webp_path), mode="r") as v_in:
            if not v_in.streams.video:
              raise RuntimeError("No video stream")
            vs = v_in.streams.video[0]
            try:
              vs.thread_type = "AUTO"
            except Exception:
              pass
            vw = int(getattr(vs, "width", 0) or getattr(vs.codec_context, "width", 0) or 2)
            vh = int(getattr(vs, "height", 0) or getattr(vs.codec_context, "height", 0) or 2)
            out_w, out_h = compute_output_dimensions(
                vw,
                vh,
                scale_pct=self.scale_pct,
                target_res=(self.saved_target_res if self.use_target_res else None),
                keep_aspect=self.target_res_keep_aspect,
            )

            v_rate = _extract_video_stream_rate(vs, container=v_in)
            eff_pre_fps = float(v_rate) if v_rate is not None else pre_fps
            dur_s = None
            if getattr(vs, "duration", None) and getattr(vs, "time_base", None):
              try:
                dv = float(vs.duration * vs.time_base)
                if dv > 0:
                  dur_s = dv
              except Exception:
                pass
            if dur_s is None and getattr(v_in, "duration", None):
              try:
                dv = float(v_in.duration) / 1_000_000.0
                if dv > 0:
                  dur_s = dv
              except Exception:
                pass
            hdr_f = int(getattr(vs, "frames", 0) or 0)
            if hdr_f > 0:
              est_n = hdr_f
            elif dur_s is not None and eff_pre_fps:
              est_n = max(2, int(round(dur_s * eff_pre_fps)))
            else:
              est_n = 2

            if (dur_s is None or dur_s <= 0.0) and est_n > 1 and eff_pre_fps:
              dur_s = est_n / float(eff_pre_fps)

            timing = resolve_standby_preview_timing(
                n_frames=max(2, est_n),
                auto_source_fps=auto_fps,
                output_fps=fallback_fps,
                pre_durs=[],
                pre_fps=eff_pre_fps,
                max_fps=PREVIEW_MAX_FPS,
                lang=self.language,
            )
            with self._sel_preview_lock:
              self._sel_preview_video_dur = dur_s
              self._sel_preview_video_fps = float(
                  eff_pre_fps if (eff_pre_fps and eff_pre_fps > 0) else (fallback_fps or 30)
              )
              self._sel_preview_last_rel_sec = 0.0
              self._sel_preview_seek_target = None
              seek_ver = self._sel_preview_seek_ver
            _post_item_meta(iid, disp_name, timing, (vw, vh), video_dur=dur_s)

            v_tb = vs.time_base or Fraction(1, 90000)
            origin_pts_sec: float | None = None
            last_rel_sec: float | None = None
            play_origin_wall: float | None = None
            play_origin_rel: float = 0.0
            next_cfr_slot: int = 0
            next_cap_slot: int = 0
            last_pushed_wall: float = 0.0
            last_tl_push_wall: float = 0.0
            pushed_any = False
            pts_inferred_fps = False

            def _post_timeline_pos(rel_pos: float, force_tl: bool = False):
              nonlocal last_tl_push_wall, dur_s
              if dur_s is None or dur_s <= 0.0:
                return
              if rel_pos > dur_s:
                dur_s = rel_pos
                with self._sel_preview_lock:
                  self._sel_preview_video_dur = dur_s
              now_tl = time.monotonic()
              if not force_tl and (now_tl - last_tl_push_wall) < 0.05:
                return
              last_tl_push_wall = now_tl
              d_snap = dur_s

              def _upd_tl():
                if token != self._sel_preview_token or self.is_running:
                  return
                if hasattr(self, "video_timeline_bar"):
                  self.video_timeline_bar.set_position(rel_pos, d_snap)

              self._safe_ui_after(0, _upd_tl)

            def _vfrm_to_rgb(frm_obj) -> Image.Image:
              if (
                  frm_obj.width > PREVIEW_MAX_CACHE[0]
                  or frm_obj.height > PREVIEW_MAX_CACHE[1]
              ):
                sc = min(
                    PREVIEW_MAX_CACHE[0] / frm_obj.width,
                    PREVIEW_MAX_CACHE[1] / frm_obj.height,
                )
                pw = max(2, int(round(frm_obj.width * sc)))
                ph = max(2, int(round(frm_obj.height * sc)))
                return frm_obj.reformat(
                    width=pw, height=ph, format="rgb24"
                ).to_image()
              return frm_obj.to_image()

            def _sync_video_speed(cur_rel: float | None) -> bool:
              nonlocal speed_ver, auto_fps, fallback_fps, timing
              nonlocal play_origin_wall, play_origin_rel, next_cfr_slot, next_cap_slot
              with self._sel_preview_lock:
                cur_ver = self._sel_preview_speed_ver
                if cur_ver == speed_ver:
                  return False
                speed_ver = cur_ver
                auto_fps = self._sel_preview_auto_fps
                fallback_fps = self._sel_preview_fallback_fps
              timing = resolve_standby_preview_timing(
                  n_frames=max(2, est_n),
                  auto_source_fps=auto_fps,
                  output_fps=fallback_fps,
                  pre_durs=[],
                  pre_fps=eff_pre_fps,
                  max_fps=PREVIEW_MAX_FPS,
                  lang=self.language,
              )
              self._safe_ui_after(0, lambda ts=timing: _apply_fps_label_ui(ts))
              if cur_rel is not None and play_origin_wall is not None:
                play_origin_wall = time.monotonic()
                play_origin_rel = cur_rel
                next_cfr_slot = int(
                    (cur_rel + 1e-6) / max(1e-6, timing["default_delay_sec"])
                )
                next_cap_slot = int(
                    (cur_rel + 1e-6) * float(PREVIEW_MAX_FPS)
                )
              return True

            pending_seek: float | None = None
            active_seek_target: float | None = None
            seek_decoded_count = 0
            last_seek_frame = None
            last_seek_rel = 0.0
            seq_frame_idx = 0

            while token == self._sel_preview_token and not self.is_running:
              if pending_seek is not None:
                target_rel = max(
                    0.0,
                    min(dur_s, pending_seek) if (dur_s and dur_s > 0.0) else pending_seek,
                )
                pending_seek = None
                base_origin = origin_pts_sec if origin_pts_sec is not None else 0.0
                target_abs = base_origin + target_rel
                offset = (
                    0
                    if (target_rel <= 0.005 and base_origin <= 0.05)
                    else int(round(target_abs / float(v_tb)))
                )
                try:
                  v_in.seek(offset, backward=True, any_frame=False, stream=vs)
                except Exception:
                  try:
                    v_in.seek(0)
                  except Exception:
                    pass
                active_seek_target = target_rel
                seek_decoded_count = 0
                last_seek_frame = None
                last_seek_rel = target_rel
                last_rel_sec = None
                play_origin_wall = None
                pushed_any = False

              seek_interrupted = False
              for vfrm in _iter_decoded_frames_safe(v_in, vs):
                if token != self._sel_preview_token or self.is_running:
                  return
                if not self.enable_preview:
                  while not self.enable_preview:
                    if not self._sleep_selection_preview(0.05, token):
                      return
                  play_origin_wall = None

                with self._sel_preview_lock:
                  if self._sel_preview_seek_target is not None:
                    pending_seek = self._sel_preview_seek_target
                    self._sel_preview_seek_target = None
                    seek_ver = self._sel_preview_seek_ver
                    seek_interrupted = True
                if seek_interrupted:
                  break

                ftb = getattr(vfrm, "time_base", None) or v_tb
                raw_sec = (
                    float(vfrm.pts * ftb)
                    if (getattr(vfrm, "pts", None) is not None and ftb is not None)
                    else None
                )
                if raw_sec is not None:
                  if origin_pts_sec is None:
                    origin_pts_sec = raw_sec
                  rel_sec = max(0.0, raw_sec - origin_pts_sec)
                  # 若容器標頭缺少原生 FPS，依實際影格 PTS 間隔推算來源 FPS（避免誤落回輸入框 FPS）
                  if (
                      eff_pre_fps is None
                      and not pts_inferred_fps
                      and last_rel_sec is not None
                      and (rel_sec - last_rel_sec) > 0.001
                  ):
                    inferred = 1.0 / (rel_sec - last_rel_sec)
                    if 0.1 <= inferred <= 240.0:
                      eff_pre_fps = float(fps_to_rate(inferred))
                      pts_inferred_fps = True
                      if dur_s is not None and hdr_f <= 0:
                        est_n = max(est_n, int(round(dur_s * eff_pre_fps)))
                      with self._sel_preview_lock:
                        self._sel_preview_video_fps = eff_pre_fps
                      timing = resolve_standby_preview_timing(
                          n_frames=max(2, est_n),
                          auto_source_fps=auto_fps,
                          output_fps=fallback_fps,
                          pre_durs=[],
                          pre_fps=eff_pre_fps,
                          max_fps=PREVIEW_MAX_FPS,
                          lang=self.language,
                      )
                      self._safe_ui_after(
                          0, lambda ts=timing: _apply_fps_label_ui(ts)
                      )
                  last_rel_sec = rel_sec
                else:
                  if last_rel_sec is None:
                    rel_sec = (
                        active_seek_target
                        if active_seek_target is not None
                        else 0.0
                    )
                  else:
                    step_fb = (
                        (1.0 / eff_pre_fps)
                        if (eff_pre_fps is not None and eff_pre_fps > 0)
                        else timing["default_delay_sec"]
                    )
                    rel_sec = last_rel_sec + step_fb
                  last_rel_sec = rel_sec

                fps_for_idx = (
                    eff_pre_fps
                    if (eff_pre_fps is not None and eff_pre_fps > 0)
                    else float(fallback_fps or 30)
                )
                seq_frame_idx = max(1, int(round(rel_sec * fps_for_idx)) + 1)

                just_landed_seek = False
                if active_seek_target is not None:
                  seek_decoded_count += 1
                  last_seek_frame = vfrm
                  last_seek_rel = rel_sec
                  if (
                      rel_sec < active_seek_target - 0.02
                      and seek_decoded_count < 1500
                  ):
                    continue
                  active_seek_target = None
                  last_seek_frame = None
                  just_landed_seek = True
                  play_origin_wall = time.monotonic()
                  play_origin_rel = rel_sec
                  cfr_step = max(1e-6, timing["default_delay_sec"])
                  next_cfr_slot = int((rel_sec + 1e-6) / cfr_step) + 1
                  next_cap_slot = (
                      int((rel_sec + 1e-6) * float(PREVIEW_MAX_FPS)) + 1
                  )

                _sync_video_speed(rel_sec)

                if not just_landed_seek:
                  # 依「和來源一樣」或「指定輸出 FPS」決定是否顯示此影格及目標播放時間軸位置
                  if auto_fps:
                    if timing["is_capped"]:
                      cap_step = 1.0 / float(PREVIEW_MAX_FPS)
                      cap_slot = int((rel_sec + 1e-6) / cap_step)
                      if pushed_any and cap_slot < next_cap_slot:
                        continue
                      next_cap_slot = cap_slot + 1
                    target_rel = rel_sec
                  else:
                    # 指定輸出 FPS 模式：比照實際影片轉檔時間軸抽幀／保速播放（不變速、不拖慢）
                    cfr_step = max(1e-6, timing["default_delay_sec"])
                    slot_idx = int((rel_sec + 1e-6) / cfr_step)
                    if pushed_any and slot_idx < next_cfr_slot:
                      continue
                    target_rel = slot_idx * cfr_step
                    next_cfr_slot = slot_idx + 1

                  # 以連續牆鐘對齊目標時間（自動扣除解碼耗時，避免每幀疊加延遲）
                  if play_origin_wall is None:
                    play_origin_wall = time.monotonic()
                    play_origin_rel = target_rel
                  else:
                    while True:
                      if token != self._sel_preview_token or self.is_running:
                        return
                      with self._sel_preview_lock:
                        if self._sel_preview_seek_target is not None:
                          pending_seek = self._sel_preview_seek_target
                          self._sel_preview_seek_target = None
                          seek_ver = self._sel_preview_seek_ver
                          seek_interrupted = True
                          break
                        if self._sel_preview_paused or self._sel_preview_dragging:
                          break
                      if _sync_video_speed(rel_sec):
                        target_rel = rel_sec
                        if not auto_fps:
                          cfr_step = max(1e-6, timing["default_delay_sec"])
                          next_cfr_slot = int((rel_sec + 1e-6) / cfr_step) + 1
                        break
                      now_m = time.monotonic()
                      target_wall = play_origin_wall + (
                          target_rel - play_origin_rel
                      )
                      rem = target_wall - now_m
                      if rem <= 0.0:
                        break
                      if not self._sleep_selection_preview(
                          min(rem, 0.25),
                          token,
                          expected_speed_ver=speed_ver,
                          expected_seek_ver=seek_ver,
                          break_on_pause=True,
                      ):
                        return
                    if seek_interrupted:
                      break

                    # 若高解析度解碼落後牆鐘逾 50ms，跳過中間影格的 RGB 轉換以維持實時節奏
                    now_after = time.monotonic()
                    lag = now_after - (
                        play_origin_wall + (target_rel - play_origin_rel)
                    )
                    if pushed_any and lag > 0.05:
                      if (now_after - last_pushed_wall) < 0.10:
                        continue
                      play_origin_wall = now_after
                      play_origin_rel = target_rel

                rgb_frame = _vfrm_to_rgb(vfrm)
                cur_out = compute_output_dimensions(
                    vw,
                    vh,
                    scale_pct=self.scale_pct,
                    target_res=(
                        self.saved_target_res if self.use_target_res else None
                    ),
                    keep_aspect=self.target_res_keep_aspect,
                )
                self._push_preview_frame(
                    rgb_frame,
                    seq_frame_idx,
                    max(est_n, seq_frame_idx),
                    session_id,
                    exact_target=cur_out,
                )
                with self._sel_preview_lock:
                  if self._sel_preview_seek_target is None:
                    self._sel_preview_last_rel_sec = rel_sec
                _post_timeline_pos(rel_sec, force_tl=just_landed_seek)
                last_pushed_wall = time.monotonic()
                pushed_any = True
                consecutive_failures = 0

                # 若使用者點擊暫停或正在拖拉時間軸，停留在目前影格並隨時回應新的拖拉定位
                was_held = False
                while token == self._sel_preview_token and not self.is_running:
                  with self._sel_preview_lock:
                    if self._sel_preview_seek_target is not None:
                      pending_seek = self._sel_preview_seek_target
                      self._sel_preview_seek_target = None
                      seek_ver = self._sel_preview_seek_ver
                      seek_interrupted = True
                      break
                    is_held = (
                        self._sel_preview_paused or self._sel_preview_dragging
                    )
                  if not is_held:
                    break
                  was_held = True
                  if not self._sleep_selection_preview(
                      0.05, token, expected_seek_ver=seek_ver
                  ):
                    return
                if seek_interrupted:
                  break
                if was_held:
                  play_origin_wall = time.monotonic()
                  play_origin_rel = rel_sec

              if seek_interrupted or pending_seek is not None:
                continue

              # 若拖拉至影片最尾端解碼到 EOF，補送最後一幀並對齊時間軸尾端
              if active_seek_target is not None and last_seek_frame is not None:
                rgb_frame = _vfrm_to_rgb(last_seek_frame)
                cur_out = compute_output_dimensions(
                    vw,
                    vh,
                    scale_pct=self.scale_pct,
                    target_res=(
                        self.saved_target_res if self.use_target_res else None
                    ),
                    keep_aspect=self.target_res_keep_aspect,
                )
                end_idx = max(est_n, seq_frame_idx)
                self._push_preview_frame(
                    rgb_frame,
                    end_idx,
                    end_idx,
                    session_id,
                    exact_target=cur_out,
                )
                end_pos = dur_s if (dur_s and dur_s > 0.0) else last_seek_rel
                with self._sel_preview_lock:
                  self._sel_preview_last_rel_sec = end_pos
                _post_timeline_pos(end_pos, force_tl=True)
                active_seek_target = None
                last_seek_frame = None
                pushed_any = True
                consecutive_failures = 0

              # 若在影片尾端處於暫停或拖拉狀態，維持停留在尾幀，待恢復播放或往回拖拉
              eof_seek = False
              while token == self._sel_preview_token and not self.is_running:
                with self._sel_preview_lock:
                  if self._sel_preview_seek_target is not None:
                    pending_seek = self._sel_preview_seek_target
                    self._sel_preview_seek_target = None
                    seek_ver = self._sel_preview_seek_ver
                    eof_seek = True
                    break
                  is_held = (
                      self._sel_preview_paused or self._sel_preview_dragging
                  )
                if not is_held:
                  break
                if not self._sleep_selection_preview(
                    0.05, token, expected_seek_ver=seek_ver
                ):
                  return
              if eof_seek or pending_seek is not None:
                continue

              # 尾幀停留一幀時間後再重播或切換至下一個檔案，避免尾幀瞬間閃過
              if pushed_any and token == self._sel_preview_token and not self.is_running:
                tail_dur = min(1.0, max(0.016, timing["default_delay_sec"]))
                if not self._sleep_selection_preview(
                    tail_dur,
                    token,
                    expected_speed_ver=speed_ver,
                    expected_seek_ver=seek_ver,
                ):
                  return
                with self._sel_preview_lock:
                  if self._sel_preview_seek_target is not None:
                    pending_seek = self._sel_preview_seek_target
                    self._sel_preview_seek_target = None
                    seek_ver = self._sel_preview_seek_ver
                if pending_seek is not None:
                  continue
              break
          continue

        with Image.open(webp_path) as img:
          n_frames = max(1, getattr(img, "n_frames", 1))
          out_w, out_h = compute_output_dimensions(
              img.width,
              img.height,
              scale_pct=self.scale_pct,
              target_res=(self.saved_target_res if self.use_target_res else None),
              keep_aspect=self.target_res_keep_aspect,
          )

          timing = resolve_standby_preview_timing(
              n_frames=n_frames,
              auto_source_fps=auto_fps,
              output_fps=fallback_fps,
              pre_durs=pre_durs,
              pre_fps=pre_fps,
              max_fps=PREVIEW_MAX_FPS,
              lang=self.language,
          )
          is_static_item = timing["is_static"]
          with self._sel_preview_lock:
            self._sel_preview_video_dur = None
            self._sel_preview_seek_target = None
          src_img_sz = (img.width, img.height)
          _post_item_meta(iid, disp_name, timing, src_img_sz, video_dur=None)
          img.seek(0)

          for frame_idx, frame in enumerate(
              ImageSequence.Iterator(img), start=1
          ):
            if token != self._sel_preview_token or self.is_running:
              return

            while not self.enable_preview:
              if not self._sleep_selection_preview(0.05, token):
                return

            t0 = time.monotonic()
            rgb_frame = _pil_frame_to_rgb(frame)
            cur_out = compute_output_dimensions(
                src_img_sz[0],
                src_img_sz[1],
                scale_pct=self.scale_pct,
                target_res=(
                    self.saved_target_res if self.use_target_res else None
                ),
                keep_aspect=self.target_res_keep_aspect,
            )
            self._push_preview_frame(
                rgb_frame,
                frame_idx,
                n_frames,
                session_id,
                exact_target=cur_out,
            )
            consecutive_failures = 0

            if is_static_item:
              # 靜態圖：單選時維持靜止不耗 CPU；若中途新增多選則依停留時間自動切往下一檔
              shown_at = time.monotonic()
              while token == self._sel_preview_token and not self.is_running:
                with self._sel_preview_lock:
                  cur_len = len(self._sel_preview_playlist)
                if cur_len <= 1:
                  if not self._sleep_selection_preview(0.05, token):
                    return
                else:
                  rem = 1.5 - (time.monotonic() - shown_at)
                  if rem <= 0:
                    break
                  if not self._sleep_selection_preview(min(0.05, rem), token):
                    return
            else:
              while True:
                if token != self._sel_preview_token or self.is_running:
                  return
                with self._sel_preview_lock:
                  cur_ver = self._sel_preview_speed_ver
                  if cur_ver != speed_ver:
                    speed_ver = cur_ver
                    auto_fps = self._sel_preview_auto_fps
                    fallback_fps = self._sel_preview_fallback_fps
                    timing = resolve_standby_preview_timing(
                        n_frames=n_frames,
                        auto_source_fps=auto_fps,
                        output_fps=fallback_fps,
                        pre_durs=pre_durs,
                        pre_fps=pre_fps,
                        max_fps=PREVIEW_MAX_FPS,
                        lang=self.language,
                    )
                    self._safe_ui_after(
                        0, lambda ts=timing: _apply_fps_label_ui(ts)
                    )

                delays_sec = timing["frame_delays_sec"]
                dur_sec = (
                    delays_sec[frame_idx - 1]
                    if frame_idx - 1 < len(delays_sec)
                    else timing["default_delay_sec"]
                )
                rem = dur_sec - (time.monotonic() - t0)
                if rem <= 0:
                  break
                if not self._sleep_selection_preview(
                    rem, token, expected_speed_ver=speed_ver
                ):
                  return
      except Exception:
        consecutive_failures += 1
        if consecutive_failures >= len(pl):
          with self._sel_preview_lock:
            if token == self._sel_preview_token:
              self._sel_preview_current_id = None

          def _show_error():
            if token != self._sel_preview_token or self.is_running:
              return
            self._set_preview_status("preview_error")
            self.current_frame_entry = None
            self._redraw_canvas(force=True)

          self._safe_ui_after(0, _show_error)
          return
        continue

  def _cancel_preview_timer(self):
    self._cancel_resize_timers()
    if self.preview_after_id is not None:
      try:
        self.root.after_cancel(self.preview_after_id)
      except tk.TclError:
        pass
      self.preview_after_id = None

  def _tick_preview(self):
    if not self.preview_active:
      return

    if not self.enable_preview:
      self.preview_after_id = self.root.after(100, self._tick_preview)
      return

    if self._preview_mode == "conversion":
      interval_ms = max(16, int(round(1000.0 / CONV_PREVIEW_MAX_FPS)))
    else:
      # 待機預覽以略高於上限的頻率檢查新影格（無新幀時零重繪），避免 60 FPS 畫面節拍抖動
      interval_ms = max(8, int(round(1000.0 / (PREVIEW_MAX_FPS * 1.5))))

    if self._preview_mode == "selection" or self.resume_event.is_set():
      latest_entry = None
      with self.preview_lock:
        if (
            self._latest_preview_frame is not None
            and self._latest_preview_frame[0] != self._displayed_frame_id
        ):
          latest_entry = self._latest_preview_frame

      if latest_entry is not None:
        self.current_frame_entry = latest_entry
        self._redraw_canvas()

    self.preview_after_id = self.root.after(interval_ms, self._tick_preview)

  # ================= 基本控制 =================
  def _refresh_selection_preview_output_size(self):
    """待機預覽中切換比例或目標解析度時即時更新預覽目標輸出尺寸（不中斷播放）"""
    if (
        self.is_running
        or not self.preview_active
        or self._preview_mode != "selection"
    ):
      return
    src_sz = self._sel_preview_src_size
    if src_sz is None and self.current_frame_entry is not None:
      src_sz = self.current_frame_entry[4]
    if src_sz is None:
      return
    new_target = compute_output_dimensions(
        src_sz[0],
        src_sz[1],
        scale_pct=self.scale_pct,
        target_res=(self.saved_target_res if self.use_target_res else None),
        keep_aspect=self.target_res_keep_aspect,
    )
    if new_target == self.preview_target_size:
      return
    self.preview_target_size = new_target
    if self.current_frame_entry is not None:
      e = self.current_frame_entry
      self.current_frame_entry = (
          e[0],
          e[1],
          e[2],
          e[3],
          e[4],
          e[5],
          e[6],
          new_target,
      )
    if self.exact_preview_size and self.enable_preview:
      self._cancel_resize_timers()
      self._adjust_window_size_for_preview()
      self._redraw_canvas(force=True)
      if self._gdi_enabled and self._gdi_surface is not None:
        self._gdi_surface.request_hq_repaint()

  def _on_scale_change(self, val: str):
    stepped = int(round(float(val) / 10)) * 10
    stepped = max(10, min(200, stepped))
    self.scale_pct = stepped
    if hasattr(self, "scale_label_var"):
      self.scale_label_var.set(f"{stepped}%")
    self._update_merge_btn_state()
    self._refresh_selection_preview_output_size()

  def _update_size_controls_state(self):
    """依轉檔狀態與單選模式同步切換比例滑桿與「維持原檔比例」的啟用／反灰狀態"""
    if not hasattr(self, "rb_scale"):
      return
    try:
      if self.is_running:
        self.rb_scale.configure(state="disabled")
        self.scale_slider.configure(state="disabled", fg="#9e9e9e")
        self.lbl_scale_pct.configure(state="disabled")
        for rb in self.target_res_radios.values():
          rb.configure(state="disabled")
        self.chk_keep_aspect.configure(state="disabled")
        return

      self.rb_scale.configure(state="normal")
      for rb in self.target_res_radios.values():
        rb.configure(state="normal")

      use_res = self.size_mode_var.get() in TARGET_RESOLUTION_SPECS
      if use_res:
        self.scale_slider.configure(state="disabled", fg="#9e9e9e")
        self.lbl_scale_pct.configure(state="disabled")
        self.chk_keep_aspect.configure(state="normal")
      else:
        self.scale_slider.configure(
            state="normal", fg=self._scale_default_fg
        )
        self.lbl_scale_pct.configure(state="normal")
        self.chk_keep_aspect.configure(state="disabled")
    except tk.TclError:
      pass

  def on_select_size_mode(self):
    mode = self.size_mode_var.get()
    if mode in TARGET_RESOLUTION_SPECS:
      self.use_target_res = True
      self.saved_target_res = mode
    else:
      self.use_target_res = False
    self._update_size_controls_state()
    self._update_merge_btn_state()
    self._refresh_selection_preview_output_size()

  def on_toggle_keep_aspect(self):
    self.target_res_keep_aspect = bool(self.keep_aspect_var.get())
    self._update_merge_btn_state()
    self._refresh_selection_preview_output_size()

  def _ensure_res_option_tip(self) -> tuple[tk.Toplevel, tk.Label]:
    if self._res_tip_window is None or self._res_tip_label is None:
      tip = tk.Toplevel(self.root)
      tip.withdraw()
      tip.overrideredirect(True)
      try:
        tip.wm_attributes("-topmost", True)
      except tk.TclError:
        pass
      lbl = tk.Label(
          tip,
          text="",
          bg="#ffffe1",
          fg="#1a1a1a",
          relief="solid",
          bd=1,
          padx=6,
          pady=2,
          font=self.ui_font,
          justify="left",
      )
      lbl.pack()
      self._res_tip_window = tip
      self._res_tip_label = lbl
    return self._res_tip_window, self._res_tip_label

  def _position_res_option_tip(self, x_root: int, y_root: int):
    tip = self._res_tip_window
    if tip is None:
      return
    try:
      tip_w, tip_h = self._res_tip_size
      if tip_w <= 0 or tip_h <= 0:
        tip_w = tip.winfo_reqwidth()
        tip_h = tip.winfo_reqheight()
      screen_w = self.root.winfo_screenwidth()
      screen_h = self.root.winfo_screenheight()
      tx, ty = compute_hover_tip_position(
          x_root, y_root, tip_w, tip_h, screen_w, screen_h
      )
      tip.geometry(f"+{tx}+{ty}")
    except tk.TclError:
      pass

  def _show_res_option_tip(self, text: str, event):
    try:
      tip, lbl = self._ensure_res_option_tip()
      lbl.configure(text=text, font=self.ui_font)
      tip.update_idletasks()
      self._res_tip_size = (tip.winfo_reqwidth(), tip.winfo_reqheight())
      self._position_res_option_tip(int(event.x_root), int(event.y_root))
      tip.deiconify()
      tip.lift()
      self._res_tip_visible = True
    except tk.TclError:
      self._hide_res_option_tip()

  def _move_res_option_tip(self, text: str, event):
    if not self._res_tip_visible:
      self._show_res_option_tip(text, event)
      return
    self._position_res_option_tip(int(event.x_root), int(event.y_root))

  def _hide_res_option_tip(self):
    if self._res_tip_visible:
      self._res_tip_visible = False
      if self._res_tip_window is not None:
        try:
          self._res_tip_window.withdraw()
        except tk.TclError:
          pass

  def _destroy_res_option_tip(self):
    self._hide_res_option_tip()
    if self._res_tip_window is not None:
      try:
        self._res_tip_window.destroy()
      except tk.TclError:
        pass
      self._res_tip_window = None
      self._res_tip_label = None

  def browse_folder(self):
    initial = self.dir_var.get().strip()
    kwargs = {"initialdir": initial} if initial and Path(initial).is_dir() else {}
    folder = filedialog.askdirectory(**kwargs)
    if folder:
      self._set_dir_real_text(folder)
      self.scan_target_dir()

  def _get_effective_output_fps(self) -> int:
    try:
      val = int(self.fps_var.get().strip())
      if val > 0:
        return val
    except (ValueError, tk.TclError):
      pass
    try:
      fallback = int(self.saved_fps)
      if fallback > 0:
        return fallback
    except (TypeError, ValueError):
      pass
    return 30

  def _notify_selection_preview_speed_changed(self):
    """主執行緒呼叫：即時同步待機預覽的「輸出 FPS / 和來源一樣」設定並立即喚醒播放執行緒"""
    auto_fps = bool(self.auto_fps_var.get())
    out_fps = self._get_effective_output_fps()
    with self._sel_preview_lock:
      changed = (
          auto_fps != self._sel_preview_auto_fps
          or out_fps != self._sel_preview_fallback_fps
      )
      self._sel_preview_auto_fps = auto_fps
      self._sel_preview_fallback_fps = out_fps
      if changed:
        self._sel_preview_speed_ver += 1
        self._sel_preview_cond.notify_all()

  def _on_fps_var_change(self, *_args):
    if self.is_running:
      return
    try:
      val = int(self.fps_var.get().strip())
      if val > 0:
        self.saved_fps = str(val)
        self._notify_selection_preview_speed_changed()
    except (ValueError, tk.TclError):
      pass

  def on_toggle_auto_fps(self):
    self.auto_source_fps = bool(self.auto_fps_var.get())
    self._notify_selection_preview_speed_changed()

  def _start_hw_encoder_probe(self):
    """於視窗進入後背景偵測系統可用硬體編碼器並更新介面可選狀態"""
    self._hw_probe_after_id = None
    if self.is_running:
      try:
        self._hw_probe_after_id = self.root.after(
            500, self._start_hw_encoder_probe
        )
      except tk.TclError:
        pass
      return

    def _worker():
      detected = probe_hardware_encoders(ENCODER_KEYS)
      self._safe_ui_after(
          0, lambda d=detected: self._apply_hw_probe_result(d)
      )

    threading.Thread(target=_worker, daemon=True).start()

  def _apply_hw_probe_result(self, detected: dict[str, dict[str, object]]):
    """主執行緒限定：套用硬體編碼偵測結果，啟用可用項目並維持不可用項目反灰"""
    self._available_hw_encoders = dict(detected)
    self._hw_probe_done = True
    if not self.is_running and not self._user_picked_encoder:
      if (
          self.saved_encoder == "cpu"
          or self.saved_encoder in self._available_hw_encoders
      ):
        self.encoder_var.set(self.saved_encoder)
      else:
        self.encoder_var.set(DEFAULT_ENCODER)
    elif (
        self.encoder_var.get() != "cpu"
        and self.encoder_var.get() not in self._available_hw_encoders
    ):
      self.encoder_var.set(DEFAULT_ENCODER)
    self._update_encoder_radios_state()

  def _update_encoder_radios_state(self):
    """主執行緒限定：同步編碼器單選鈕啟用／反灰狀態"""
    try:
      for key, rb in self.encoder_radios.items():
        if self.is_running:
          state = "disabled"
        elif key == "cpu":
          state = "normal"
        else:
          state = "normal" if (key in self._available_hw_encoders) else "disabled"
        rb.configure(state=state)
    except tk.TclError:
      pass

  def on_select_encoder(self):
    self._user_picked_encoder = True
    chosen = self.encoder_var.get()
    if chosen != "cpu" and chosen not in self._available_hw_encoders:
      self.encoder_var.set(DEFAULT_ENCODER)
      chosen = DEFAULT_ENCODER
    self.saved_encoder = chosen

  def on_toggle_auto_crop(self):
    self.auto_crop = bool(self.auto_crop_var.get())

  def on_toggle_avg_bitrate(self):
    self.use_avg_bitrate = bool(self.use_avg_bitrate_var.get())
    if not self.is_running:
      self.entry_avg_bitrate.configure(
          state="normal" if self.use_avg_bitrate else "disabled"
      )

  def on_toggle_delete(self):
    self.delete_after_convert = self.delete_var.get()
    if self.is_running:
      status = self.t("state_on" if self.delete_after_convert else "state_off")
      self.log(self.t("log_toggle_delete", status=status))

  def on_toggle_preview(self):
    if self._preview_forced_off:
      return
    self.enable_preview = bool(self.preview_var.get())
    self._user_enable_preview = self.enable_preview
    # 主預覽關閉時停用所有預覽子選項
    sub_state = "normal" if self.enable_preview else "disabled"
    self.chk_exact_preview.configure(state=sub_state)
    self.chk_upscale_preview.configure(state=sub_state)
    if self.is_running:
      status = self.t("state_on" if self.enable_preview else "state_off")
      self.log(self.t("log_toggle_preview", status=status))

    if not self.enable_preview:
      with self.preview_lock:
        self._preview_raw_slot = None
        self._latest_preview_frame = None
      self.current_frame_entry = None
      self.current_photo = None
      self._displayed_frame_id = None
      self._displayed_render_key = None
      if self.preview_active:
        self._set_preview_status("preview_disabled")
        self._redraw_canvas(force=True)
    elif self._preview_mode == "selection" and not self.is_running:
      self._sync_selection_preview(force_restart=True)
    elif self.preview_active:
      self._set_preview_status("preview_loading")
      self._adjust_window_size_for_preview()
      self._redraw_canvas(force=True)

  def on_toggle_exact_preview(self):
    if self._preview_forced_off:
      return
    self.exact_preview_size = bool(self.exact_preview_var.get())
    self.upscale_preview = bool(self.upscale_preview_var.get())
    # 與「允許預覽放大至預覽框邊緣」互斥
    if self.exact_preview_size and self.upscale_preview:
      self.upscale_preview = False
      self.upscale_preview_var.set(False)
    if self.is_running and self.enable_preview:
      status = self.t("state_on" if self.exact_preview_size else "state_off")
      self.log(self.t("log_toggle_exact", status=status))

    if self.preview_active and self.enable_preview:
      self._cancel_resize_timers()
      self._adjust_window_size_for_preview()
      self._redraw_canvas(force=True)
      if self._gdi_enabled and self._gdi_surface is not None:
        self._gdi_surface.request_hq_repaint()

  def on_toggle_upscale_preview(self):
    if self._preview_forced_off:
      return
    self.upscale_preview = bool(self.upscale_preview_var.get())
    # 與「預覽固定為輸出解析度」互斥
    if self.upscale_preview and self.exact_preview_size:
      self.exact_preview_size = False
      self.exact_preview_var.set(False)
    if self.is_running and self.enable_preview:
      status = self.t("state_on" if self.upscale_preview else "state_off")
      self.log(self.t("log_toggle_upscale", status=status))

    if self.preview_active and self.enable_preview:
      self._cancel_resize_timers()
      self._redraw_canvas(force=True)
      if self._gdi_enabled and self._gdi_surface is not None:
        self._gdi_surface.request_hq_repaint()

  def log(self, message: str):
    def _append():
      try:
        self.log_box.configure(state="normal")
        self.log_box.insert("end", message + "\n")
        self.log_box.see("end")
        self.log_box.configure(state="disabled")
      except tk.TclError:
        pass

    self._safe_ui_after(0, _append)

  def set_controls_state(self, running: bool):
    input_state = "disabled" if running else "normal"
    fps_state = input_state
    combo_state = "disabled" if running else "readonly"

    def _update():
      self.is_running = running
      self.entry_dir.configure(state=input_state)
      self.btn_browse.configure(state=input_state)
      self.entry_fps.configure(state=fps_state)
      self.chk_auto_fps.configure(state=input_state)
      self.chk_auto_crop.configure(state=input_state)
      self._update_encoder_radios_state()
      self.combo_preset.configure(state=combo_state)
      self.combo_concurrency.configure(state=combo_state)
      self.chk_avg_bitrate.configure(state=input_state)
      self.entry_avg_bitrate.configure(
          state=(
              "disabled"
              if running
              else ("normal" if self.use_avg_bitrate_var.get() else "disabled")
          )
      )
      self._update_audio_controls_state()
      self.combo_conflict.configure(state=combo_state)
      self._update_size_controls_state()
      if running:
        pause_text = self.t(
            "btn_pause" if self.resume_event.is_set() else "btn_resume"
        )
        btn_state = "disabled" if self.stop_event.is_set() else "normal"
        self.btn_start_pause.configure(state=btn_state, text=pause_text)
        self.btn_stop.configure(state=btn_state)
        self._update_queue_toolbar_states()
        if self._preview_forced_off:
          self.preview_var.set(False)
          self.chk_preview.configure(state="disabled")
          self.chk_exact_preview.configure(state="disabled")
          self.chk_upscale_preview.configure(state="disabled")
        else:
          sub_state = "normal" if self.enable_preview else "disabled"
          self.chk_preview.configure(state="normal")
          self.chk_exact_preview.configure(state=sub_state)
          self.chk_upscale_preview.configure(state=sub_state)
      else:
        if self._preview_forced_off:
          self._preview_forced_off = False
          self.enable_preview = self._user_enable_preview
          self.preview_var.set(self._user_enable_preview)
        sub_state = "normal" if self.enable_preview else "disabled"
        self.chk_preview.configure(state="normal")
        self.chk_exact_preview.configure(state=sub_state)
        self.chk_upscale_preview.configure(state=sub_state)
        self.btn_start_pause.configure(
            state="normal", text=self.t("btn_start")
        )
        self.btn_stop.configure(state="disabled")
        self._update_queue_toolbar_states()
        self._priority_guard.leave_conversion()

    if threading.current_thread() is threading.main_thread():
      _update()
    else:
      self._safe_ui_after(0, _update)

  def on_start_pause_click(self):
    """合併後的單一按鈕：待機時啟動轉檔，轉檔中切換暫停／繼續"""
    if not self.is_running:
      self.start_conversion()
    elif not self.stop_event.is_set():
      self.toggle_pause()

  def toggle_pause(self):
    if not self.is_running or self.stop_event.is_set():
      return
    now = time.monotonic()
    if self.resume_event.is_set():
      with self._batch_lock:
        if self._batch_pause_started_ts is None:
          self._batch_pause_started_ts = now
      self.resume_event.clear()
      if self._mp_resume_event is not None:
        try:
          self._mp_resume_event.clear()
        except Exception:
          pass
      self.btn_start_pause.configure(text=self.t("btn_resume"))
      self.log(self.t("log_paused"))
    else:
      with self._batch_lock:
        if self._batch_pause_started_ts is not None:
          if self._batch_start_ts is not None:
            self._batch_paused_total_sec += max(
                0.0, now - max(self._batch_start_ts, self._batch_pause_started_ts)
            )
          if self._batch_wall_start_ts is not None:
            self._batch_wall_paused_sec += max(
                0.0,
                now - max(self._batch_wall_start_ts, self._batch_pause_started_ts),
            )
          self._batch_pause_started_ts = None
      self.resume_event.set()
      if self._mp_resume_event is not None:
        try:
          self._mp_resume_event.set()
        except Exception:
          pass
      self.btn_start_pause.configure(text=self.t("btn_pause"))
      self.log(self.t("log_resumed"))

  def stop_conversion(self):
    if not self.is_running:
      return
    self.stop_event.set()
    self.resume_event.set()
    if self._mp_stop_event is not None:
      try:
        self._mp_stop_event.set()
      except Exception:
        pass
    if self._mp_resume_event is not None:
      try:
        self._mp_resume_event.set()
      except Exception:
        pass
    now = time.monotonic()
    with self._batch_lock:
      if self._batch_pause_started_ts is not None:
        if self._batch_start_ts is not None:
          self._batch_paused_total_sec += max(
              0.0, now - max(self._batch_start_ts, self._batch_pause_started_ts)
          )
        if self._batch_wall_start_ts is not None:
          self._batch_wall_paused_sec += max(
              0.0,
              now - max(self._batch_wall_start_ts, self._batch_pause_started_ts),
          )
        self._batch_pause_started_ts = None
      self._batch_cond.notify_all()
    self.btn_start_pause.configure(state="disabled")
    self.btn_stop.configure(state="disabled")
    self.log(self.t("log_stopping"))

  def start_conversion(self):
    if self.is_running:
      return

    if not self.queue_files:
      messagebox.showerror(
          self.t("dlg_title_error"), self.t("msg_queue_empty_start")
      )
      return

    # 僅處理尚未完成（未打勾）的項目；若全部都已完成則詢問是否重新轉檔
    selected_indices_for_batch = [
        i for i in range(len(self.queue_files)) if self.queue_statuses[i] != "done"
    ]
    if not selected_indices_for_batch:
      if not messagebox.askyesno(
          self.t("dlg_title_info"), self.t("msg_all_done_reconvert")
      ):
        return
      sel_ids_reconvert = {
          self.queue_item_ids[i] for i in self._get_selected_file_indices()
      }
      self.queue_statuses = ["pending"] * len(self.queue_files)
      for grp in self.merge_groups.values():
        grp["status"] = "pending"
      self._rebuild_queue_listbox(select_item_ids=sel_ids_reconvert)
      selected_indices_for_batch = list(range(len(self.queue_files)))

    # 確保合併群組中若有缺少實體 .mp4 的已完成項目，會一併排入重新轉檔
    id_to_idx_start = {iid: i for i, iid in enumerate(self.queue_item_ids)}
    selected_idx_set = set(selected_indices_for_batch)
    batch_merge_groups: dict[int, dict] = {}
    batch_item_to_merge: dict[int, int] = {}
    requeued_missing_indices: list[int] = []

    for gid, grp in self.merge_groups.items():
      grp_item_ids = [iid for iid in grp["item_ids"] if iid in id_to_idx_start]
      if len(grp_item_ids) < 2:
        continue
      part_paths: dict[int, Path] = {}
      need_run_group = False
      for iid in grp_item_ids:
        q_idx = id_to_idx_start[iid]
        if q_idx in selected_idx_set:
          need_run_group = True
        else:
          existing_mp4 = get_default_output_mp4_path(self.queue_files[q_idx])
          if (
              not existing_mp4.is_file()
              and self.queue_files[q_idx].suffix.lower() == ".mp4"
              and self.queue_files[q_idx].is_file()
          ):
            existing_mp4 = self.queue_files[q_idx]
          if existing_mp4.is_file():
            part_paths[iid] = existing_mp4
          else:
            requeued_missing_indices.append(q_idx)
            selected_indices_for_batch.append(q_idx)
            selected_idx_set.add(q_idx)
            need_run_group = True
      if need_run_group or grp.get("status") != "done":
        grp["status"] = "pending"
        batch_merge_groups[gid] = {
            "id": gid,
            "item_ids": grp_item_ids,
            "source_paths": [self.queue_files[id_to_idx_start[iid]] for iid in grp_item_ids],
            "source_path_by_id": {
                iid: self.queue_files[id_to_idx_start[iid]]
                for iid in grp_item_ids
            },
            "replaced_source_ids": set(),
            "output_dir": Path(grp["output_dir"]),
            "output_name": str(grp["output_name"]),
            "delete_parts": bool(grp.get("delete_parts", False)),
            "part_paths": part_paths,
            "failed_ids": set(),
            "aborted_ids": set(),
            "triggered": False,
        }
        for iid in grp_item_ids:
          batch_item_to_merge[iid] = gid

    if requeued_missing_indices:
      if len(requeued_missing_indices) == 1:
        self._apply_queue_item_status(requeued_missing_indices[0], "pending")
      else:
        sel_ids_req = {
            self.queue_item_ids[i] for i in self._get_selected_file_indices()
        }
        for q_idx in requeued_missing_indices:
          self.queue_statuses[q_idx] = "pending"
        self._rebuild_queue_listbox(select_item_ids=sel_ids_req)
    selected_indices_for_batch.sort()
    self._redraw_merge_brackets()

    tasks = [
        (
            self.queue_item_ids[i],
            self.queue_files[i],
            self.queue_detected_fps[i],
            list(self.queue_frame_durations[i]),
        )
        for i in selected_indices_for_batch
    ]

    auto_source_fps = bool(self.auto_fps_var.get())
    try:
      fallback_fps = int(self.fps_var.get().strip())
      if fallback_fps <= 0:
        raise ValueError
    except ValueError:
      messagebox.showerror(self.t("dlg_title_error"), self.t("msg_invalid_fps"))
      return

    use_avg_bitrate = bool(self.use_avg_bitrate_var.get())
    avg_bitrate_kbps: int | None = None
    if use_avg_bitrate:
      try:
        parsed_br = int(self.avg_bitrate_var.get().strip())
        if not (1 <= parsed_br <= MAX_AVG_BITRATE_KBPS):
          raise ValueError
        avg_bitrate_kbps = parsed_br
        self.saved_avg_bitrate_kbps = str(parsed_br)
      except ValueError:
        messagebox.showerror(
            self.t("dlg_title_error"), self.t("msg_invalid_bitrate")
        )
        return

    audio_mode = self._audio_label_to_code.get(
        self.audio_mode_var.get(), DEFAULT_AUDIO_MODE
    )
    self.saved_audio_mode = audio_mode
    audio_bitrate_kbps = DEFAULT_AUDIO_BITRATE_KBPS
    if audio_mode == "aac" and self._has_audio_in_queue():
      try:
        parsed_abr = int(self.audio_bitrate_var.get().strip())
        if not (MIN_AUDIO_BITRATE_KBPS <= parsed_abr <= MAX_AUDIO_BITRATE_KBPS):
          raise ValueError
        audio_bitrate_kbps = parsed_abr
        self.saved_audio_bitrate_kbps = str(parsed_abr)
      except ValueError:
        messagebox.showerror(
            self.t("dlg_title_error"), self.t("msg_invalid_audio_bitrate")
        )
        return
    else:
      try:
        parsed_abr = int(self.audio_bitrate_var.get().strip())
        if MIN_AUDIO_BITRATE_KBPS <= parsed_abr <= MAX_AUDIO_BITRATE_KBPS:
          audio_bitrate_kbps = parsed_abr
        else:
          audio_bitrate_kbps = int(self.saved_audio_bitrate_kbps)
      except ValueError:
        audio_bitrate_kbps = int(self.saved_audio_bitrate_kbps)

    encoder_key = self.encoder_var.get()
    if encoder_key != "cpu" and encoder_key not in self._available_hw_encoders:
      encoder_key = DEFAULT_ENCODER
      self.encoder_var.set(DEFAULT_ENCODER)
    hw_caps_snapshot = dict(self._available_hw_encoders)

    preset_code = self._preset_label_to_code.get(
        self.preset_var.get(), DEFAULT_PRESET
    )
    conflict_policy = self._conflict_label_to_code.get(
        self.conflict_var.get(), DEFAULT_CONFLICT_POLICY
    )
    try:
      concurrency = max(1, min(4, int(self.concurrency_var.get().strip())))
    except ValueError:
      concurrency = DEFAULT_CONCURRENCY

    # MP4 僅選擇「覆蓋」且未勾選「完成後刪除原檔」時，於開始前提示輸出規則與原檔保護
    mp4_tasks = [p for _, p, _, _ in tasks if p.suffix.lower() == ".mp4"]
    mp4_task_count = len(mp4_tasks)
    if (
        mp4_task_count > 0
        and conflict_policy == "overwrite"
        and not bool(self.delete_var.get())
    ):
      mp4_already_h265_count = sum(
          1 for p in mp4_tasks if is_h265_suffixed_mp4_stem(p.stem)
      )
      h265_note = (
          self.t(
              "msg_mp4_overwrite_already_h265_note",
              h265_count=mp4_already_h265_count,
          )
          if mp4_already_h265_count > 0
          else ""
      )
      if not messagebox.askokcancel(
          self.t("dlg_title_info"),
          self.t(
              "msg_mp4_overwrite_h265_notice",
              count=mp4_task_count,
              h265_note=h265_note,
          ),
      ):
        return

    self.log_box.configure(state="normal")
    self.log_box.delete("1.0", "end")
    self.log_box.configure(state="disabled")
    self.progress.reset()
    self._clear_all_inline_progress_bars()

    self.is_running = True
    self.auto_source_fps = auto_source_fps
    auto_crop = bool(self.auto_crop_var.get())
    self.auto_crop = auto_crop
    self.delete_after_convert = self.delete_var.get()
    self._user_enable_preview = bool(self.preview_var.get())
    self.exact_preview_size = bool(self.exact_preview_var.get())
    scale_pct = self.scale_pct
    size_mode = self.size_mode_var.get()
    self.use_target_res = size_mode in TARGET_RESOLUTION_SPECS
    if self.use_target_res:
      self.saved_target_res = size_mode
    target_res = size_mode if self.use_target_res else None
    keep_aspect = bool(self.keep_aspect_var.get())
    self.target_res_keep_aspect = keep_aspect
    self.stop_event.clear()
    self.resume_event.set()

    self._cancel_queue_drag()
    self._stop_selection_preview(clear_canvas=False)

    # 多檔並行轉換時強制關閉預覽並停用選項；單檔轉換時保留即時預覽功能
    if concurrency > 1:
      self._preview_forced_off = True
      self.enable_preview = False
      self.preview_var.set(False)
      self._cancel_preview_timer()
      with self.preview_lock:
        self._preview_session_id += 1
        self._preview_owner_item_id = None
        self._preview_raw_slot = None
        self._latest_preview_frame = None
        self._latest_conv_fps_val = None
        self._latest_conv_fps_label = None
      self._preview_mode = "none"
      self.preview_active = False
      self.current_frame_entry = None
      self.current_photo = None
      self._displayed_frame_id = None
      self._displayed_render_key = None
      self._last_display_img_size = None
      self.preview_filename = ""
      self.preview_target_size = None
      self._set_preview_status("preview_parallel_disabled")
      self._redraw_canvas(force=True)
    else:
      self._preview_forced_off = False
      self.enable_preview = self._user_enable_preview
      with self.preview_lock:
        self._preview_owner_item_id = None
        self._latest_conv_fps_val = None
        self._latest_conv_fps_label = None

    # 預先以快取解析度與總幀數計算每個待轉項目的像素工作量權重（缺漏者以同批均值補估）
    raw_weights: list[tuple[int, float | None]] = []
    known_weights: list[float] = []
    for i in selected_indices_for_batch:
      w_est = estimate_webp_pixel_work(
          self.queue_meta_raw[i],
          self.queue_frame_durations[i],
          info_text=self.queue_info_texts[i],
          scale_pct=scale_pct,
          media_extra=(
              self.queue_media_extra[i]
              if i < len(self.queue_media_extra)
              else None
          ),
          target_res=target_res,
          keep_aspect=keep_aspect,
      )
      raw_weights.append((self.queue_item_ids[i], w_est))
      if w_est is not None:
        known_weights.append(w_est)
    default_item_work = (
        (sum(known_weights) / len(known_weights))
        if known_weights
        else 1_000_000.0
    )

    with self._batch_lock:
      self._batch_generation += 1
      self._batch_tasks = deque(tasks)
      self._batch_current_item_ids.clear()
      self._active_worker_count = 0
      self._item_live_progress.clear()
      self._dirty_progress_ids.clear()
      self._batch_total = len(tasks)
      self._batch_started = 0
      self._batch_processed = 0
      self._batch_success_count = 0
      self._batch_skipped_count = 0
      self._batch_merged_count = 0
      self._batch_deleted_parts_count = 0
      self._reserved_output_paths.clear()
      self._batch_source_paths = {_norm_path_key(p) for _, p, _, _ in tasks}
      self._batch_merge_groups = batch_merge_groups
      self._batch_item_to_merge = batch_item_to_merge
      self._batch_scale_pct = scale_pct
      self._batch_target_res = target_res
      self._batch_keep_aspect = keep_aspect
      self._batch_default_item_work = default_item_work
      self._batch_item_weights = {
          iid: (w if w is not None else default_item_work)
          for iid, w in raw_weights
      }
      self._batch_active_done_work.clear()
      self._batch_encoded_work = 0.0
      self._batch_start_ts = None
      self._batch_wall_start_ts = time.monotonic()
      self._batch_pause_started_ts = None
      self._batch_paused_total_sec = 0.0
      self._batch_wall_paused_sec = 0.0
      self._batch_last_elapsed_sec = None
      self._batch_work_samples.clear()
      self._batch_ema_rate = None
      self._batch_last_eta_ts = 0.0
      self._batch_last_eta_sec = None
      self._batch_active = True

    self._apply_overall_progress_ui(0.0, None, active=True)
    self._start_eta_tick()
    self.set_controls_state(running=True)
    self._priority_guard.enter_conversion()

    thread = threading.Thread(
        target=self._run_batch,
        args=(
            fallback_fps,
            auto_source_fps,
            scale_pct,
            preset_code,
            concurrency,
            conflict_policy,
            avg_bitrate_kbps,
            encoder_key,
            hw_caps_snapshot,
            audio_mode,
            audio_bitrate_kbps,
            target_res,
            keep_aspect,
            auto_crop,
        ),
        daemon=True,
    )
    thread.start()

  # ================= 多行程並行子行程池與單檔轉檔橋接 =================
  def _shutdown_mp_pool(self, timeout: float = 2.0):
    """安全關閉並清理所有常駐多行程轉檔子行程"""
    with self._mp_pool_lock:
      pool = list(self._mp_pool)
      self._mp_pool.clear()
    for _proc, conn in pool:
      if conn is None:
        continue
      try:
        conn.send(("shutdown", None))
      except Exception:
        pass
      try:
        conn.close()
      except Exception:
        pass
    deadline = time.monotonic() + max(0.2, float(timeout))
    for proc, _conn in pool:
      if proc is None:
        continue
      try:
        rem = max(0.05, deadline - time.monotonic())
        proc.join(timeout=rem)
        if proc.is_alive():
          proc.terminate()
          proc.join(timeout=0.5)
      except Exception:
        pass

  def _prepare_mp_pool(self, target_count: int) -> bool:
    """建立或重用多檔並行常駐子行程池，於批次起跑前以微錯峰預先並發啟動"""
    if target_count <= 1:
      self._shutdown_mp_pool(timeout=1.0)
      return False

    with self._mp_pool_lock:
      try:
        if self._mp_ctx is None:
          self._mp_ctx = multiprocessing.get_context("spawn")
          self._mp_resume_event = self._mp_ctx.Event()
          self._mp_stop_event = self._mp_ctx.Event()
          self._mp_hw_init_lock = self._mp_ctx.Lock()
          self._mp_hw_last_init = self._mp_ctx.Value("d", 0.0)
      except Exception:
        self._mp_ctx = None
        return False

      # 清理已結束或已回收為 None 的舊子行程
      alive_pool: list[tuple] = []
      for proc, conn in self._mp_pool:
        if proc is not None and conn is not None and proc.is_alive():
          alive_pool.append((proc, conn))
        elif conn is not None:
          try:
            conn.close()
          except Exception:
            pass
      self._mp_pool = alive_pool

      # 若並行數調降，關閉多餘子行程
      excess: list[tuple] = []
      while len(self._mp_pool) > target_count:
        excess.append(self._mp_pool.pop())
      for proc, conn in excess:
        if conn is not None:
          try:
            conn.send(("shutdown", None))
          except Exception:
            pass
          try:
            conn.close()
          except Exception:
            pass
        if proc is not None:
          try:
            proc.join(timeout=1.5)
            if proc.is_alive():
              proc.terminate()
              proc.join(timeout=0.5)
          except Exception:
            pass

      if self.resume_event.is_set():
        self._mp_resume_event.set()
      else:
        self._mp_resume_event.clear()
      if self.stop_event.is_set():
        self._mp_stop_event.set()
      else:
        self._mp_stop_event.clear()

      try:
        self._mp_hw_last_init.value = 0.0
      except Exception:
        pass

      spawned_any = False
      while len(self._mp_pool) < target_count:
        if self.stop_event.is_set():
          break
        if spawned_any:
          time.sleep(WORKER_SPAWN_STAGGER_SEC)
        try:
          p_conn, c_conn = self._mp_ctx.Pipe(duplex=True)
          proc = self._mp_ctx.Process(
              target=_mp_conversion_worker_main,
              args=(
                  c_conn,
                  self._mp_resume_event,
                  self._mp_stop_event,
                  self._mp_hw_init_lock,
                  self._mp_hw_last_init,
              ),
              daemon=True,
          )
          proc.start()
          c_conn.close()
          self._mp_pool.append((proc, p_conn))
          spawned_any = True
        except Exception:
          break

      return len(self._mp_pool) > 0

  def _acquire_mp_worker(self, slot_idx: int) -> tuple | None:
    """依槽位取得常駐子行程；若意外終止則自動重建"""
    with self._mp_pool_lock:
      if self._mp_ctx is None or self.stop_event.is_set():
        return None
      if slot_idx < len(self._mp_pool):
        proc, conn = self._mp_pool[slot_idx]
        if proc is not None and conn is not None and proc.is_alive():
          return proc, conn
        if conn is not None:
          try:
            conn.close()
          except Exception:
            pass
        self._mp_pool[slot_idx] = (None, None)

      try:
        p_conn, c_conn = self._mp_ctx.Pipe(duplex=True)
        proc = self._mp_ctx.Process(
            target=_mp_conversion_worker_main,
            args=(
                c_conn,
                self._mp_resume_event,
                self._mp_stop_event,
                self._mp_hw_init_lock,
                self._mp_hw_last_init,
            ),
            daemon=True,
        )
        proc.start()
        c_conn.close()
        if slot_idx < len(self._mp_pool):
          self._mp_pool[slot_idx] = (proc, p_conn)
        else:
          self._mp_pool.append((proc, p_conn))
        return proc, p_conn
      except Exception:
        return None

  def _discard_mp_worker(self, slot_idx: int):
    """關閉並移除異常中斷的指定槽位子行程"""
    entry = None
    with self._mp_pool_lock:
      if slot_idx < len(self._mp_pool):
        entry = self._mp_pool[slot_idx]
        self._mp_pool[slot_idx] = (None, None)
    if entry is None:
      return
    proc, conn = entry
    if conn is not None:
      try:
        conn.send(("shutdown", None))
      except Exception:
        pass
      try:
        conn.close()
      except Exception:
        pass
    if proc is not None:
      try:
        proc.join(timeout=1.5)
        if proc.is_alive():
          proc.terminate()
          proc.join(timeout=0.5)
      except Exception:
        pass

  def _convert_single_webp(
      self,
      item_id: int,
      webp_path: Path,
      output_mp4: Path,
      fallback_fps: int,
      auto_source_fps: bool,
      scale_pct: int,
      preset_key: str,
      cached_durations: list[int] | None = None,
      allow_preview: bool = True,
      avg_bitrate_kbps: int | None = None,
      worker_count: int = DEFAULT_CONCURRENCY,
      encoder_key: str = DEFAULT_ENCODER,
      hw_caps: dict[str, dict[str, object]] | None = None,
      hw_init_lock=None,
      hw_last_init=None,
      audio_mode: str = DEFAULT_AUDIO_MODE,
      audio_bitrate_kbps: int = DEFAULT_AUDIO_BITRATE_KBPS,
      target_res: str | None = None,
      keep_aspect: bool = True,
      auto_crop: bool = False,
  ) -> bool:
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
        encoder_key=encoder_key,
        hw_caps=hw_caps,
        lang=self.language,
        resume_event=self.resume_event,
        stop_event=self.stop_event,
        on_log=self.log,
        on_actual_work=lambda w: self._set_item_actual_work(item_id, w),
        on_progress=lambda pct, fps, work: self._report_item_progress(
            item_id, percent=pct, fps_val=fps, completed_work=work
        ),
        is_preview_enabled=lambda: self.enable_preview,
        on_claim_preview=lambda name, sz: self._try_claim_preview(
            item_id, name, sz
        ),
        on_push_preview=lambda img_rgb, f_idx, tot, sid, sz: (
            self._push_preview_frame(img_rgb, f_idx, tot, sid, exact_target=sz)
        ),
        on_release_preview=lambda: self._release_preview_owner(item_id),
        hw_init_lock=hw_init_lock,
        hw_last_init=hw_last_init,
        audio_mode=audio_mode,
        audio_bitrate_kbps=audio_bitrate_kbps,
        target_res=target_res,
        keep_aspect=keep_aspect,
        auto_crop=auto_crop,
    )

  def _reserve_output_path(
      self,
      webp_path: Path,
      conflict_policy: str,
      replace_original_mp4: bool = False,
  ) -> tuple[Path | None, Path | None, bool]:
    """依目標檔衝突策略決定並預留輸出路徑（以保護原始檔為原則）：
    - 來源為 .mp4 時：預設輸出加上 _h265（原檔名已含 _h265 則加 _re）
    - 僅選覆蓋時：初次轉檔輸出 _h265（或 _re）；若已存在該輸出檔仍直接覆蓋該輸出檔，絕不覆蓋原檔或同批次其他來源檔
    - 勾選刪除原檔+覆蓋時：若 _h265（或 _re）已存在則先寫入獨立暫存名，刪原檔後再更名為原檔名
    """
    base_mp4 = get_default_output_mp4_path(webp_path)
    try:
      base_key = base_mp4.resolve()
    except OSError:
      base_key = base_mp4
    src_norm = _norm_path_key(webp_path)
    base_norm = _norm_path_key(base_mp4)

    with self._batch_lock:
      base_is_protected_src = (
          base_norm == src_norm or base_norm in self._batch_source_paths
      )
      base_reserved = base_key in self._reserved_output_paths
      base_exists = base_mp4.exists() or base_reserved or base_is_protected_src

      if conflict_policy == "skip":
        if base_exists:
          return None, None, False
        self._reserved_output_paths.add(base_key)
        return base_mp4, base_key, False

      if conflict_policy == "rename":
        if not base_exists:
          self._reserved_output_paths.add(base_key)
          return base_mp4, base_key, False
        stem = base_mp4.stem
        suffix = base_mp4.suffix
        parent = base_mp4.parent
        num = 1
        while True:
          candidate = parent / f"{stem}({num}){suffix}"
          try:
            cand_key = candidate.resolve()
          except OSError:
            cand_key = candidate
          cand_norm = _norm_path_key(candidate)
          if (
              not candidate.exists()
              and cand_key not in self._reserved_output_paths
              and cand_norm not in self._batch_source_paths
              and cand_norm != src_norm
          ):
            self._reserved_output_paths.add(cand_key)
            return candidate, cand_key, True
          num += 1

      # 覆蓋策略：MP4 若預計刪除原檔並更名為原檔名，且預設輸出檔已存在或為同批次來源，先寫入不衝突暫存檔再更名回原檔名
      if replace_original_mp4 and base_exists:
        stem = webp_path.stem
        parent = webp_path.parent
        num = 1
        while True:
          candidate = parent / f".{stem}.replacing_{num}.mp4"
          try:
            cand_key = candidate.resolve()
          except OSError:
            cand_key = candidate
          cand_norm = _norm_path_key(candidate)
          if (
              not candidate.exists()
              and cand_key not in self._reserved_output_paths
              and cand_norm not in self._batch_source_paths
          ):
            self._reserved_output_paths.add(cand_key)
            return candidate, cand_key, False
          num += 1

      # 覆蓋策略（保護原始檔與並發安全）：若目標檔恰好為同批次其他來源檔或正被並行任務寫入，改名遞增避免破壞來源檔
      if not replace_original_mp4 and (base_is_protected_src or base_reserved):
        stem = base_mp4.stem
        suffix = base_mp4.suffix
        parent = base_mp4.parent
        num = 1
        while True:
          candidate = parent / f"{stem}({num}){suffix}"
          try:
            cand_key = candidate.resolve()
          except OSError:
            cand_key = candidate
          cand_norm = _norm_path_key(candidate)
          if (
              not candidate.exists()
              and cand_key not in self._reserved_output_paths
              and cand_norm not in self._batch_source_paths
              and cand_norm != src_norm
          ):
            self._reserved_output_paths.add(cand_key)
            return candidate, cand_key, True
          num += 1

      # 既有 _h265 / _re 輸出檔（非本批次來源檔）於覆蓋模式下直接覆蓋，同時保留原始檔
      self._reserved_output_paths.add(base_key)
      return base_mp4, base_key, False

  def _reserve_merge_output_path(
      self, desired_mp4: Path, conflict_policy: str
  ) -> tuple[Path | None, Path | None, bool]:
    """依目標檔衝突策略決定並預留合併輸出檔路徑，避免覆蓋衝突或並行搶佔"""
    try:
      base_key = desired_mp4.resolve()
    except OSError:
      base_key = desired_mp4

    with self._batch_lock:
      base_exists = desired_mp4.exists() or (
          base_key in self._reserved_output_paths
      )

      if conflict_policy == "skip":
        if base_exists:
          return None, None, False
        self._reserved_output_paths.add(base_key)
        return desired_mp4, base_key, False

      if conflict_policy == "rename":
        if not base_exists:
          self._reserved_output_paths.add(base_key)
          return desired_mp4, base_key, False
        stem = desired_mp4.stem
        suffix = desired_mp4.suffix or ".mp4"
        parent = desired_mp4.parent
        num = 1
        while True:
          candidate = parent / f"{stem}({num}){suffix}"
          try:
            cand_key = candidate.resolve()
          except OSError:
            cand_key = candidate
          if (
              not candidate.exists()
              and cand_key not in self._reserved_output_paths
          ):
            self._reserved_output_paths.add(cand_key)
            return candidate, cand_key, True
          num += 1

      # 預設策略：覆蓋
      self._reserved_output_paths.add(base_key)
      return desired_mp4, base_key, False

  def _execute_merge_group(
      self,
      group_snap: dict,
      fallback_fps: int,
      preset_key: str,
      conflict_policy: str,
      avg_bitrate_kbps: int | None,
      worker_count: int,
      encoder_key: str,
      hw_caps: dict[str, dict[str, object]] | None,
      audio_mode: str = DEFAULT_AUDIO_MODE,
      audio_bitrate_kbps: int = DEFAULT_AUDIO_BITRATE_KBPS,
  ):
    """背景工作執行緒呼叫：在群組內所有檔案完成轉檔後依序合併為單一 MP4"""
    gid = group_snap["id"]
    out_dir = Path(group_snap["output_dir"])
    out_name = str(group_snap["output_name"])
    desired_mp4 = out_dir / out_name
    item_ids: list[int] = list(group_snap["item_ids"])
    part_paths_map: dict[int, Path] = dict(group_snap["part_paths"])
    failed_ids: set[int] = set(group_snap["failed_ids"])
    aborted_ids: set[int] = set(group_snap["aborted_ids"])

    if self.stop_event.is_set() or aborted_ids:
      self._set_merge_group_status(gid, "pending")
      return

    if failed_ids or any(iid not in part_paths_map for iid in item_ids):
      self._set_merge_group_status(gid, "failed")
      self.log(self.t("log_merge_skipped_failed", name=out_name))
      return

    ordered_mp4s = [part_paths_map[iid] for iid in item_ids]
    if any(not p.is_file() for p in ordered_mp4s):
      self._set_merge_group_status(gid, "failed")
      self.log(self.t("log_merge_skipped_failed", name=out_name))
      return

    target_mp4, reserved_key, was_renamed = self._reserve_merge_output_path(
        desired_mp4, conflict_policy
    )
    if target_mp4 is None:
      self._set_merge_group_status(gid, "skipped")
      self.log(self.t("log_merge_skipped_exists", name=out_name))
      return

    try:
      self._set_merge_group_status(gid, "merging")
      self.log(
          self.t(
              "log_merge_start",
              count=len(ordered_mp4s),
              name=target_mp4.name,
          )
      )
      if was_renamed:
        self.log(self.t("log_merge_renamed_output", name=target_mp4.name))

      ok = merge_mp4_files_core(
          mp4_paths=ordered_mp4s,
          output_mp4=target_mp4,
          fallback_fps=fallback_fps,
          preset_key=preset_key,
          avg_bitrate_kbps=avg_bitrate_kbps,
          worker_count=worker_count,
          encoder_key=encoder_key,
          hw_caps=hw_caps,
          lang=self.language,
          stop_event=self.stop_event,
          on_log=self.log,
          audio_mode=audio_mode,
          audio_bitrate_kbps=audio_bitrate_kbps,
      )
      if not ok:
        self._set_merge_group_status(gid, "pending")
        return

      self._set_merge_group_status(gid, "done")
      with self._batch_lock:
        self._batch_merged_count += 1
      self.log(self.t("log_merge_done", path=target_mp4))

      if group_snap.get("delete_parts"):
        protected_norms: set[str] = set()
        try:
          protected_norms.add(os.path.normcase(str(target_mp4.resolve())))
        except OSError:
          protected_norms.add(os.path.normcase(str(target_mp4)))
        replaced_ids = set(group_snap.get("replaced_source_ids", set()))
        src_by_id = group_snap.get("source_path_by_id")
        if isinstance(src_by_id, dict):
          for sid, sp in src_by_id.items():
            if sid in replaced_ids:
              continue
            try:
              protected_norms.add(os.path.normcase(str(Path(sp).resolve())))
            except OSError:
              protected_norms.add(os.path.normcase(str(sp)))
        else:
          for prot_p in group_snap.get("source_paths", []):
            try:
              protected_norms.add(os.path.normcase(str(Path(prot_p).resolve())))
            except OSError:
              protected_norms.add(os.path.normcase(str(prot_p)))
        del_cnt = 0
        for part_p in ordered_mp4s:
          try:
            part_norm = os.path.normcase(str(part_p.resolve()))
          except OSError:
            part_norm = os.path.normcase(str(part_p))
          if part_norm in protected_norms:
            continue
          try:
            part_p.unlink()
            del_cnt += 1
          except OSError:
            pass
        if del_cnt > 0:
          with self._batch_lock:
            self._batch_deleted_parts_count += del_cnt
          self.log(self.t("log_merge_deleted_parts", count=del_cnt))
    except Exception as exc:
      self._set_merge_group_status(gid, "failed")
      self.log(self.t("log_merge_failed", name=target_mp4.name, err=exc))
    finally:
      if reserved_key is not None:
        with self._batch_lock:
          self._reserved_output_paths.discard(reserved_key)

  def _format_batch_completion_texts(
      self,
      success_count: int,
      skipped_count: int,
      final_total: int,
      elapsed_str: str,
      merged_count: int = 0,
      deleted_parts_count: int = 0,
  ) -> tuple[str, str]:
    """組裝批次完成紀錄與對話框訊息（若合併後有刪除來源單檔 MP4，附加此批次產出檔案數統計）"""
    if skipped_count > 0:
      log_text = self.t(
          "log_batch_finished_skip",
          success=success_count,
          skipped=skipped_count,
          total=final_total,
          elapsed=elapsed_str,
      )
      msg_text = self.t(
          "msg_batch_done_skip",
          success=success_count,
          skipped=skipped_count,
          total=final_total,
          elapsed=elapsed_str,
      )
    else:
      log_text = self.t(
          "log_batch_finished",
          success=success_count,
          total=final_total,
          elapsed=elapsed_str,
      )
      msg_text = self.t(
          "msg_batch_done",
          success=success_count,
          total=final_total,
          elapsed=elapsed_str,
      )

    if deleted_parts_count > 0:
      output_count = max(0, success_count - deleted_parts_count + merged_count)
      log_extra = self.t(
          "log_batch_output_summary",
          output=output_count,
          success=success_count,
          deleted=deleted_parts_count,
          merged=merged_count,
      )
      msg_extra = self.t(
          "msg_batch_output_summary",
          output=output_count,
          success=success_count,
          deleted=deleted_parts_count,
          merged=merged_count,
      )
      log_text = f"{log_text}\n{log_extra}"
      msg_lines = msg_text.splitlines()
      if len(msg_lines) >= 2:
        msg_lines.insert(-1, msg_extra)
        msg_text = "\n".join(msg_lines)
      else:
        msg_text = f"{msg_text}\n{msg_extra}"

    return log_text, msg_text

  def _run_batch(
      self,
      fallback_fps: int,
      auto_source_fps: bool,
      scale_pct: int,
      preset_key: str,
      concurrency: int = DEFAULT_CONCURRENCY,
      conflict_policy: str = DEFAULT_CONFLICT_POLICY,
      avg_bitrate_kbps: int | None = None,
      encoder_key: str = DEFAULT_ENCODER,
      hw_caps: dict[str, dict[str, object]] | None = None,
      audio_mode: str = DEFAULT_AUDIO_MODE,
      audio_bitrate_kbps: int = DEFAULT_AUDIO_BITRATE_KBPS,
      target_res: str | None = None,
      keep_aspect: bool = True,
      auto_crop: bool = False,
  ):
    try:
      with self._batch_lock:
        init_total = self._batch_total

      if init_total == 0:
        self.log(self.t("log_no_webp_batch"))
        return

      worker_count = max(1, min(4, int(concurrency)))
      allow_preview = worker_count == 1
      del_status = self.t("state_on" if self.delete_after_convert else "state_off")
      prev_status = self.t(
          "state_on" if (allow_preview and self.enable_preview) else "state_off"
      )
      fps_desc = (
          self.t("fps_desc_vfr", fps=fallback_fps)
          if auto_source_fps
          else self.t("fps_desc_cfr", fps=fallback_fps)
      )
      enc_label = str(
          ENCODER_SPECS.get(encoder_key, ENCODER_SPECS[DEFAULT_ENCODER])[
              "label"
          ]
      )
      batch_size_desc = format_output_size_spec(
          scale_pct, target_res, keep_aspect, lang=self.language, for_batch=True
      )
      _, _, _, eff_batch_opts = build_encoder_config(
          encoder_key,
          preset_key,
          avg_bitrate_kbps,
          worker_count=worker_count,
          hw_caps=hw_caps,
      )
      eff_preset_display = eff_batch_opts.get("preset", preset_key)
      self.log(
          self.t(
              "log_batch_start",
              total=init_total,
              encoder=enc_label,
              preset=eff_preset_display,
              workers=worker_count,
              fps_desc=fps_desc,
              size_desc=batch_size_desc,
              del_status=del_status,
              prev_status=prev_status,
          )
      )

      # 多檔並行時預先建立／重用獨立常駐子行程池，徹底隔離 GIL 並減少重複啟動開銷
      effective_workers = min(worker_count, init_total)
      use_mp_workers = worker_count > 1 and self._prepare_mp_pool(
          effective_workers
      )
      if worker_count <= 1:
        self._shutdown_mp_pool(timeout=1.0)

      thread_hw_init_lock = threading.Lock() if (not use_mp_workers and worker_count > 1) else None
      thread_hw_last_init = (
          types.SimpleNamespace(value=0.0)
          if thread_hw_init_lock is not None
          else None
      )

      def _batch_worker(slot_idx: int):
        first_task = True
        try:
          while True:
            with self._batch_lock:
              while not self.stop_event.is_set() and not self._batch_tasks:
                if self._active_worker_count > 0:
                  self._batch_cond.wait(timeout=0.2)
                else:
                  break

              if self.stop_event.is_set() or not self._batch_tasks:
                if self._active_worker_count == 0:
                  self._batch_active = False
                  self._batch_cond.notify_all()
                return

              item_id, webp_path, _detected_fps, cached_durs = (
                  self._batch_tasks.popleft()
              )
              self._batch_current_item_ids.add(item_id)
              self._active_worker_count += 1
              self._batch_started += 1
              run_idx = self._batch_started
              cur_total = self._batch_total

            reserved_key: Path | None = None
            item_completed = False
            item_skipped_existing: Path | None = None
            item_output_mp4: Path | None = None
            item_replaced_source = False
            item_aborted = False
            try:
              if not webp_path.exists():
                self._set_queue_item_status_by_id(item_id, "failed")
                self.log(
                    self.t(
                        "log_processing_file",
                        idx=run_idx,
                        total=cur_total,
                        name=webp_path.name,
                    )
                )
                self.log(self.t("log_missing_source", path=webp_path))
                continue

              replace_mp4_mode = (
                  webp_path.suffix.lower() == ".mp4"
                  and conflict_policy == "overwrite"
                  and bool(self.delete_after_convert)
              )
              output_mp4, reserved_key, was_renamed = self._reserve_output_path(
                  webp_path,
                  conflict_policy,
                  replace_original_mp4=replace_mp4_mode,
              )
              if output_mp4 is None:
                self._set_queue_item_status_by_id(item_id, "skipped")
                self.log(
                    self.t(
                        "log_processing_file",
                        idx=run_idx,
                        total=cur_total,
                        name=webp_path.name,
                    )
                )
                existing_base = get_default_output_mp4_path(webp_path)
                self.log(
                    self.t(
                        "log_skipped_exists",
                        name=existing_base.name,
                    )
                )
                if existing_base.is_file():
                  item_skipped_existing = existing_base
                with self._batch_lock:
                  self._batch_skipped_count += 1
                continue

              self._set_queue_item_status_by_id(item_id, "processing")
              self.log(
                  self.t(
                      "log_processing_file",
                      idx=run_idx,
                      total=cur_total,
                      name=webp_path.name,
                  )
              )
              if was_renamed:
                self.log(self.t("log_renamed_output", name=output_mp4.name))
              elif (
                  webp_path.suffix.lower() == ".mp4"
                  and conflict_policy == "overwrite"
                  and not replace_mp4_mode
                  and output_mp4.exists()
              ):
                self.log(
                    self.t("log_overwrite_mp4_target", name=output_mp4.name)
                )

              try:
                # 多檔首批開工微幅錯峰，降低多路同時讀檔與硬體初始化尖峰
                if first_task and slot_idx > 0 and worker_count > 1:
                  stagger = slot_idx * (0.06 if encoder_key != "cpu" else 0.04)
                  deadline = time.monotonic() + stagger
                  while not self.stop_event.is_set():
                    rem = deadline - time.monotonic()
                    if rem <= 0.0:
                      break
                    time.sleep(min(0.02, rem))
                first_task = False

                child = (
                    self._acquire_mp_worker(slot_idx) if use_mp_workers else None
                )
                if child is not None:
                  worker_proc, parent_conn = child
                  task_payload = {
                      "webp_path": str(webp_path),
                      "output_mp4": str(output_mp4),
                      "fallback_fps": fallback_fps,
                      "auto_source_fps": auto_source_fps,
                      "scale_pct": scale_pct,
                      "preset_key": preset_key,
                      "cached_durations": cached_durs,
                      "avg_bitrate_kbps": avg_bitrate_kbps,
                      "worker_count": worker_count,
                      "encoder_key": encoder_key,
                      "hw_caps": hw_caps,
                      "lang": self.language,
                      "audio_mode": audio_mode,
                      "audio_bitrate_kbps": audio_bitrate_kbps,
                      "target_res": target_res,
                      "keep_aspect": keep_aspect,
                      "auto_crop": auto_crop,
                  }
                  parent_conn.send(("task", task_payload))
                  completed = False
                  worker_err: str | None = None
                  while True:
                    if parent_conn.poll(0.1):
                      try:
                        evt = parent_conn.recv()
                      except (EOFError, OSError, BrokenPipeError) as pipe_err:
                        worker_err = str(pipe_err)
                        self._discard_mp_worker(slot_idx)
                        break
                      kind = evt[0]
                      if kind == "log":
                        self.log(evt[1])
                      elif kind == "actual_work":
                        self._set_item_actual_work(item_id, evt[1])
                      elif kind == "progress":
                        self._report_item_progress(
                            item_id,
                            percent=evt[1],
                            fps_val=evt[2],
                            completed_work=evt[3],
                        )
                      elif kind == "result":
                        completed = bool(evt[1])
                        worker_err = evt[2]
                        break
                    elif worker_proc is None or not worker_proc.is_alive():
                      if not self.stop_event.is_set():
                        worker_err = "Worker process exited unexpectedly"
                      self._discard_mp_worker(slot_idx)
                      break
                  if worker_err is not None:
                    raise RuntimeError(worker_err)
                else:
                  completed = self._convert_single_webp(
                      item_id,
                      webp_path,
                      output_mp4,
                      fallback_fps,
                      auto_source_fps,
                      scale_pct,
                      preset_key,
                      cached_durations=cached_durs,
                      allow_preview=allow_preview,
                      avg_bitrate_kbps=avg_bitrate_kbps,
                      worker_count=worker_count,
                      encoder_key=encoder_key,
                      hw_caps=hw_caps,
                      hw_init_lock=thread_hw_init_lock,
                      hw_last_init=thread_hw_last_init,
                      audio_mode=audio_mode,
                      audio_bitrate_kbps=audio_bitrate_kbps,
                      target_res=target_res,
                      keep_aspect=keep_aspect,
                      auto_crop=auto_crop,
                  )
                if not completed:
                  item_aborted = True
                  self._set_queue_item_status_by_id(item_id, "pending")
                  self.log(self.t("log_aborted_file", name=output_mp4.name))
                  continue

                item_completed = True
                item_output_mp4 = output_mp4
                is_mp4_src = webp_path.suffix.lower() == ".mp4"
                default_out_mp4 = get_default_output_mp4_path(webp_path)
                used_staging = replace_mp4_mode and not _is_same_file_path(
                    output_mp4, default_out_mp4
                )

                self._set_queue_item_status_by_id(item_id, "done")
                with self._batch_lock:
                  self._batch_success_count += 1

                if self.delete_after_convert:
                  if _is_same_file_path(webp_path, output_mp4):
                    self.log(self.t("log_done_file", path=output_mp4))
                    self.log(
                        self.t(
                            "log_delete_skip_same_file", name=webp_path.name
                        )
                    )
                  else:
                    if not used_staging:
                      self.log(self.t("log_done_file", path=output_mp4))
                    deleted_ok = False
                    try:
                      del_mode, del_reason = delete_source_file(webp_path)
                      deleted_ok = True
                      if del_mode == "permanent":
                        self.log(
                            self.t(
                                "log_deleted_source_virtual",
                                name=webp_path.name,
                                reason=del_reason,
                            )
                        )
                      else:
                        self.log(
                            self.t(
                                "log_deleted_source_recycle",
                                name=webp_path.name,
                            )
                        )
                    except OSError as e:
                      self.log(
                          self.t(
                              "log_delete_warn", name=webp_path.name, err=e
                          )
                      )

                    if deleted_ok and is_mp4_src and conflict_policy == "overwrite":
                      try:
                        os.replace(output_mp4, webp_path)
                        item_output_mp4 = webp_path
                        item_replaced_source = True
                        self.log(
                            self.t("log_renamed_back_source", path=webp_path)
                        )
                      except OSError as e:
                        self.log(
                            self.t(
                                "log_rename_back_warn",
                                name=webp_path.name,
                                err=e,
                            )
                        )
                        if used_staging:
                          self.log(self.t("log_done_file", path=output_mp4))
                    elif used_staging:
                      self.log(self.t("log_done_file", path=output_mp4))
                else:
                  if used_staging:
                    with self._batch_lock:
                      default_is_src = (
                          _norm_path_key(default_out_mp4)
                          in self._batch_source_paths
                      )
                    if not default_is_src:
                      try:
                        os.replace(output_mp4, default_out_mp4)
                        item_output_mp4 = default_out_mp4
                      except OSError:
                        pass
                  self.log(self.t("log_done_file", path=item_output_mp4))
              except Exception as e:
                self._set_queue_item_status_by_id(item_id, "failed")
                self.log(self.t("log_convert_err", err=e))
            finally:
              overall_snap: tuple[float, float | None] | None = None
              ready_merge_snap: dict | None = None
              with self._batch_lock:
                if reserved_key is not None:
                  self._reserved_output_paths.discard(reserved_key)
                item_weight = self._batch_item_weights.pop(item_id, 0.0)
                active_done = self._batch_active_done_work.pop(item_id, 0.0)
                if item_completed:
                  self._batch_encoded_work += item_weight
                elif active_done > 0.0:
                  self._batch_encoded_work += active_done
                self._batch_current_item_ids.discard(item_id)
                self._item_live_progress.pop(item_id, None)
                self._dirty_progress_ids.discard(item_id)

                # 回報合併群組內此檔案結果；若整組最後一檔剛完成，於此工作執行緒立即接續合併
                mg_id = self._batch_item_to_merge.get(item_id)
                if mg_id is not None and mg_id in self._batch_merge_groups:
                  mg = self._batch_merge_groups[mg_id]
                  if item_completed and item_output_mp4 is not None:
                    mg["part_paths"][item_id] = item_output_mp4
                    if item_replaced_source:
                      mg.setdefault("replaced_source_ids", set()).add(item_id)
                  elif item_skipped_existing is not None:
                    mg["part_paths"][item_id] = item_skipped_existing
                  elif item_aborted or self.stop_event.is_set():
                    mg["aborted_ids"].add(item_id)
                  else:
                    mg["failed_ids"].add(item_id)

                  done_ids = (
                      set(mg["part_paths"].keys())
                      | mg["failed_ids"]
                      | mg["aborted_ids"]
                  )
                  if (
                      not mg["triggered"]
                      and all(iid in done_ids for iid in mg["item_ids"])
                  ):
                    mg["triggered"] = True
                    ready_merge_snap = {
                        "id": mg["id"],
                        "item_ids": list(mg["item_ids"]),
                        "source_paths": list(mg.get("source_paths", [])),
                        "source_path_by_id": dict(
                            mg.get("source_path_by_id", {})
                        ),
                        "replaced_source_ids": set(
                            mg.get("replaced_source_ids", set())
                        ),
                        "output_dir": mg["output_dir"],
                        "output_name": mg["output_name"],
                        "delete_parts": mg["delete_parts"],
                        "part_paths": dict(mg["part_paths"]),
                        "failed_ids": set(mg["failed_ids"]),
                        "aborted_ids": set(mg["aborted_ids"]),
                    }

                if not self.stop_event.is_set():
                  self._batch_processed += 1
                  overall_snap = self._compute_overall_progress_locked()

                if ready_merge_snap is None:
                  self._active_worker_count = max(0, self._active_worker_count - 1)
                  self._batch_cond.notify_all()

              if overall_snap is not None:
                self._safe_ui_after(
                    0,
                    lambda p=overall_snap[0], e=overall_snap[1]: (
                        self._apply_overall_progress_ui(p, e, active=True)
                    ),
                )

              if ready_merge_snap is not None:
                try:
                  self._execute_merge_group(
                      ready_merge_snap,
                      fallback_fps=fallback_fps,
                      preset_key=preset_key,
                      conflict_policy=conflict_policy,
                      avg_bitrate_kbps=avg_bitrate_kbps,
                      worker_count=worker_count,
                      encoder_key=encoder_key,
                      hw_caps=hw_caps,
                      audio_mode=audio_mode,
                      audio_bitrate_kbps=audio_bitrate_kbps,
                  )
                finally:
                  with self._batch_lock:
                    self._active_worker_count = max(
                        0, self._active_worker_count - 1
                    )
                    self._batch_cond.notify_all()
        finally:
          pass

      workers = [
          threading.Thread(target=_batch_worker, args=(idx,), daemon=True)
          for idx in range(worker_count)
      ]
      for w in workers:
        w.start()
      for w in workers:
        w.join()

      # 保底處理所有成員已事前完成而尚未觸發的合併群組
      if not self.stop_event.is_set():
        leftover_snaps: list[dict] = []
        with self._batch_lock:
          for mg in self._batch_merge_groups.values():
            if not mg["triggered"]:
              mg["triggered"] = True
              leftover_snaps.append({
                  "id": mg["id"],
                  "item_ids": list(mg["item_ids"]),
                  "source_paths": list(mg.get("source_paths", [])),
                  "source_path_by_id": dict(mg.get("source_path_by_id", {})),
                  "replaced_source_ids": set(
                      mg.get("replaced_source_ids", set())
                  ),
                  "output_dir": mg["output_dir"],
                  "output_name": mg["output_name"],
                  "delete_parts": mg["delete_parts"],
                  "part_paths": dict(mg["part_paths"]),
                  "failed_ids": set(mg["failed_ids"]),
                  "aborted_ids": set(mg["aborted_ids"]),
              })
        for snap in leftover_snaps:
          if self.stop_event.is_set():
            break
          self._execute_merge_group(
              snap,
              fallback_fps=fallback_fps,
              preset_key=preset_key,
              conflict_policy=conflict_policy,
              avg_bitrate_kbps=avg_bitrate_kbps,
              worker_count=worker_count,
              encoder_key=encoder_key,
              hw_caps=hw_caps,
              audio_mode=audio_mode,
              audio_bitrate_kbps=audio_bitrate_kbps,
          )

      now_done = time.monotonic()
      with self._batch_lock:
        self._batch_active = False
        success_count = self._batch_success_count
        skipped_count = self._batch_skipped_count
        merged_count = self._batch_merged_count
        deleted_parts_count = self._batch_deleted_parts_count
        final_total = self._batch_total
        total_elapsed_sec = self._get_batch_wall_elapsed_locked(now_done)

      aborted_batch = self.stop_event.is_set()
      elapsed_str = format_elapsed(total_elapsed_sec)
      self._safe_ui_after(
          0,
          lambda done=not aborted_batch, el=(
              None if aborted_batch else total_elapsed_sec
          ): self._finish_overall_progress_ui(done, elapsed_sec=el),
      )

      if aborted_batch:
        if skipped_count > 0:
          self.log(
              self.t(
                  "log_batch_aborted_skip",
                  success=success_count,
                  skipped=skipped_count,
                  total=final_total,
              )
          )
        else:
          self.log(
              self.t(
                  "log_batch_aborted", success=success_count, total=final_total
              )
          )
      else:
        log_done_text, msg_done_text = self._format_batch_completion_texts(
            success_count=success_count,
            skipped_count=skipped_count,
            final_total=final_total,
            elapsed_str=elapsed_str,
            merged_count=merged_count,
            deleted_parts_count=deleted_parts_count,
        )
        self.log(log_done_text)
        self._safe_ui_after(
            0,
            lambda title=self.t("dlg_title_done"), body=msg_done_text: (
                messagebox.showinfo(title, body)
            ),
        )

    finally:
      self._priority_guard.leave_conversion()
      with self._batch_lock:
        self._batch_active = False
        self._batch_current_item_ids.clear()
        self._reserved_output_paths.clear()
        self._batch_source_paths.clear()
        self._batch_merge_groups.clear()
        self._batch_item_to_merge.clear()
        self._active_worker_count = 0
        self._item_live_progress.clear()
        self._dirty_progress_ids.clear()
        self._batch_item_weights.clear()
        self._batch_active_done_work.clear()
        self._batch_pause_started_ts = None
        self._batch_cond.notify_all()
      if self.stop_event.is_set():
        self._shutdown_mp_pool(timeout=2.0)
      self._safe_ui_after(0, self._cancel_eta_tick)
      self._safe_ui_after(0, self._clear_all_inline_progress_bars)
      self.stop_preview()
      self.set_controls_state(running=False)


if __name__ == "__main__":
  multiprocessing.freeze_support()
  enable_windows_dpi_awareness()
  root = tk.Tk()
  app = WebPConverterApp(root)
  root.mainloop()
