from collections import deque
from concurrent.futures import ThreadPoolExecutor
import ctypes
from ctypes import wintypes
from fractions import Fraction
import json
import locale
import os
from pathlib import Path
import queue
import struct
import subprocess
import sys
import threading
import time
import tkinter as tk
import types
from tkinter import filedialog, font as tkfont, messagebox, scrolledtext, ttk
import av
from PIL import Image, ImageSequence, ImageTk

APP_VERSION = "v1.0.1"

PREVIEW_MAX_CACHE = (3840, 2160)
PREVIEW_MAX_FPS = 30  # 待機動畫預覽最高更新率（30 Hz）
CONV_PREVIEW_MAX_FPS = 12  # 轉檔中預覽推送上限（12 Hz，降低對編碼效能的影響）
DECODE_QUEUE_MAXSIZE = 4  # 單檔解碼/編碼雙執行緒管線緩衝上限
SCAN_MAX_WORKERS = min(8, max(2, os.cpu_count() or 4))

DEFAULT_GEOMETRY = "1220x600"
DEFAULT_QUEUE_WIDTH = 250
MIN_WINDOW_WIDTH = 1020
MIN_WINDOW_HEIGHT = 530

# CPU 軟體編碼速度與並行轉檔預設選項（libx265，使用編碼器預設畫質）
PRESET_KEYS = ("ultrafast", "veryfast", "fast", "medium", "slow")
DEFAULT_PRESET = "fast"
CONCURRENCY_OPTIONS = ("1", "2", "3", "4")
DEFAULT_CONCURRENCY = 1
CONFLICT_KEYS = ("overwrite", "rename", "skip")
DEFAULT_CONFLICT_POLICY = "overwrite"
DEFAULT_AVG_BITRATE_KBPS = 2000
MAX_AVG_BITRATE_KBPS = 1000000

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
        "app_title": "WebP 批次轉 MP4 {version} (H.265 / CPU)",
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
        "btn_start": "開始",
        "btn_pause": "暫停",
        "btn_resume": "繼續",
        "btn_stop": "中斷",
        "lbl_preset": "編碼速度:",
        "lbl_concurrency": "同時轉檔:",
        "chk_avg_bitrate": "平均bitrate",
        "lbl_scale": "輸出比例:",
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
        "btn_save_queue": "💾 儲存清單",
        "btn_load_queue": "📂 讀取清單",
        "btn_clear_done": "✔ 清除已完成",
        "btn_remove_selected": "🗑 移除選取",
        "menu_open_folder": "📂 開啟所在資料夾",
        "menu_copy_paths": "📋 複製檔案路徑",
        "menu_move_top": "⬆ 移到待轉最前",
        "menu_move_bottom": "⬇ 移到清單最後",
        "menu_select_all": "☑ 全選清單 (Ctrl+A)",
        "menu_clear_sel": "⬜ 取消選取",
        "menu_reset_pending": "🔄 重設為待轉檔",
        "menu_remove_sel": "🗑 移除選取 (Delete)",
        "menu_clear_done": "✔ 清除已完成",
        "menu_save_queue": "💾 儲存清單...",
        "menu_load_queue": "📂 讀取清單...",
        "dlg_title_info": "提示",
        "dlg_title_error": "錯誤",
        "dlg_title_done": "完成",
        "dlg_save_queue": "儲存檔案清單",
        "dlg_load_queue": "讀取檔案清單",
        "filetype_json": "清單存檔 (*.json)",
        "filetype_all": "所有檔案 (*.*)",
        "msg_not_found_path": "找不到檔案或資料夾:\n{target}",
        "msg_open_folder_err": "無法開啟資料夾:\n{err}",
        "msg_queue_empty_save": "目前待轉檔清單是空的, 沒有可儲存的項目.",
        "msg_save_queue_err": "儲存清單失敗:\n{err}",
        "msg_invalid_queue_fmt": "清單檔案格式無效.",
        "msg_no_existing_files": "清單中沒有找到任何現存的檔案{miss_note}.",
        "msg_load_queue_err": "讀取清單失敗:\n{err}",
        "msg_queue_empty_start": "待轉檔清單是空的, 請先選擇目標路徑或拖放 .webp 檔案/資料夾.",
        "msg_all_done_reconvert": "清單中的所有檔案都已轉檔完成, 是否要全部重新轉檔?",
        "msg_invalid_fps": "輸出 FPS 必須是正整數 (例如 24, 30, 60).",
        "msg_invalid_bitrate": "平均bitrate 必須是 1 ~ 1000000 的正整數 (單位: k, 例如 1500, 2000).",
        "msg_batch_done": "批次轉檔結束!\n成功: {success} / {total}",
        "msg_batch_done_skip": "批次轉檔結束!\n成功: {success} / 略過: {skipped} / 共: {total}",
        "dir_dropped_files": "[已拖放 {count} 個 WebP 檔案]",
        "dir_queue_total": "[清單共 {count} 個 WebP 檔案]",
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
        "log_drop_no_webp": "  [提示] 拖放的項目中沒有可新增的 .webp 檔案.",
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
        "log_file_spec": "  -> 解析度: {src_w}x{src_h} -> {dst_w}x{dst_h} ({scale}%) | 輸出模式: {mode}",
        "log_no_webp_batch": "找不到任何待轉檔的 .webp 檔案.",
        "fps_desc_vfr": "自動沿用原檔延遲 VFR (備援 {fps} FPS)",
        "fps_desc_cfr": "{fps} FPS (CFR)",
        "log_batch_start": "共 {total} 個 WebP 檔案, 編碼速度 preset={preset} / 同時轉檔 {workers} / {fps_desc} / 比例 {scale}% 開始轉檔 (刪原檔: {del_status} / 預覽: {prev_status}; 轉檔中可隨時拖放新增檔案)...\n",
        "log_processing_file": "[{idx}/{total}] 處理中: {name}",
        "log_missing_source": "  [錯誤] 找不到來源檔案 (可能已被移動或刪除): {path}",
        "log_aborted_file": "  -> 已中斷並清除未完成檔案: {name}",
        "log_done_file": "  -> 完成: {path}",
        "log_deleted_source": "  -> 已刪除原檔: {name}",
        "log_delete_warn": "  [警告] 無法刪除原檔 ({name}): {err}",
        "log_convert_err": "  [錯誤] 轉檔失敗: {err}",
        "log_skipped_exists": "  -> 已略過 (目標檔已存在): {name}",
        "log_renamed_output": "  -> 目標檔已存在, 改存為: {name}",
        "log_batch_aborted": "\n轉檔已中斷! 已完成 {success} / {total} 個檔案.",
        "log_batch_aborted_skip": "\n轉檔已中斷! 成功 {success} / 略過 {skipped} / 共 {total} 個檔案.",
        "log_batch_finished": "\n全部處理完成! 成功 {success} / {total} 個檔案.",
        "log_batch_finished_skip": "\n全部處理完成! 成功 {success} / 略過 {skipped} / 共 {total} 個檔案.",
    },
    "zh_CN": {
        "app_title": "WebP 批量转 MP4 {version} (H.265 / CPU)",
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
        "btn_start": "开始",
        "btn_pause": "暂停",
        "btn_resume": "继续",
        "btn_stop": "中断",
        "lbl_preset": "编码速度:",
        "lbl_concurrency": "同时转码:",
        "chk_avg_bitrate": "平均bitrate",
        "lbl_scale": "输出比例:",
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
        "btn_save_queue": "💾 保存列表",
        "btn_load_queue": "📂 读取列表",
        "btn_clear_done": "✔ 清除已完成",
        "btn_remove_selected": "🗑 移除选中",
        "menu_open_folder": "📂 打开所在文件夹",
        "menu_copy_paths": "📋 复制文件路径",
        "menu_move_top": "⬆ 移至待转最前",
        "menu_move_bottom": "⬇ 移至列表最后",
        "menu_select_all": "☑ 全选列表 (Ctrl+A)",
        "menu_clear_sel": "⬜ 取消选中",
        "menu_reset_pending": "🔄 重置为待转码",
        "menu_remove_sel": "🗑 移除选中 (Delete)",
        "menu_clear_done": "✔ 清除已完成",
        "menu_save_queue": "💾 保存列表...",
        "menu_load_queue": "📂 读取列表...",
        "dlg_title_info": "提示",
        "dlg_title_error": "错误",
        "dlg_title_done": "完成",
        "dlg_save_queue": "保存文件列表",
        "dlg_load_queue": "读取文件列表",
        "filetype_json": "列表存档 (*.json)",
        "filetype_all": "所有文件 (*.*)",
        "msg_not_found_path": "找不到文件或文件夹:\n{target}",
        "msg_open_folder_err": "无法打开文件夹:\n{err}",
        "msg_queue_empty_save": "当前待转码列表为空, 没有可保存的项目.",
        "msg_save_queue_err": "保存列表失败:\n{err}",
        "msg_invalid_queue_fmt": "列表文件格式无效.",
        "msg_no_existing_files": "列表中没有找到任何现存的文件{miss_note}.",
        "msg_load_queue_err": "读取列表失败:\n{err}",
        "msg_queue_empty_start": "待转码列表为空, 请先选择目标路径或拖放 .webp 文件/文件夹.",
        "msg_all_done_reconvert": "列表中的所有文件都已转码完成, 是否要全部重新转码?",
        "msg_invalid_fps": "输出 FPS 必须是正整数 (例如 24, 30, 60).",
        "msg_invalid_bitrate": "平均bitrate 必须是 1 ~ 1000000 的正整数 (单位: k, 例如 1500, 2000).",
        "msg_batch_done": "批量转码结束!\n成功: {success} / {total}",
        "msg_batch_done_skip": "批量转码结束!\n成功: {success} / 跳过: {skipped} / 共: {total}",
        "dir_dropped_files": "[已拖放 {count} 个 WebP 文件]",
        "dir_queue_total": "[列表共 {count} 个 WebP 文件]",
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
        "log_drop_no_webp": "  [提示] 拖放的项目中没有可新增的 .webp 文件.",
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
        "log_file_spec": "  -> 分辨率: {src_w}x{src_h} -> {dst_w}x{dst_h} ({scale}%) | 输出模式: {mode}",
        "log_no_webp_batch": "找不到任何待转码的 .webp 文件.",
        "fps_desc_vfr": "自动沿用原文件延迟 VFR (备用 {fps} FPS)",
        "fps_desc_cfr": "{fps} FPS (CFR)",
        "log_batch_start": "共 {total} 个 WebP 文件, 编码速度 preset={preset} / 同时转码 {workers} / {fps_desc} / 比例 {scale}% 开始转码 (删原文件: {del_status} / 预览: {prev_status}; 转码中可随时拖放新增文件)...\n",
        "log_processing_file": "[{idx}/{total}] 处理中: {name}",
        "log_missing_source": "  [错误] 找不到源文件 (可能已被移动或删除): {path}",
        "log_aborted_file": "  -> 已中断并清除未完成文件: {name}",
        "log_done_file": "  -> 完成: {path}",
        "log_deleted_source": "  -> 已删除原文件: {name}",
        "log_delete_warn": "  [警告] 无法删除原文件 ({name}): {err}",
        "log_convert_err": "  [错误] 转码失败: {err}",
        "log_skipped_exists": "  -> 已跳过 (目标文件已存在): {name}",
        "log_renamed_output": "  -> 目标文件已存在, 改存为: {name}",
        "log_batch_aborted": "\n转码已中断! 已完成 {success} / {total} 个文件.",
        "log_batch_aborted_skip": "\n转码已中断! 成功 {success} / 跳过 {skipped} / 共 {total} 个文件.",
        "log_batch_finished": "\n全部处理完成! 成功 {success} / {total} 个文件.",
        "log_batch_finished_skip": "\n全部处理完成! 成功 {success} / 跳过 {skipped} / 共 {total} 个文件.",
    },
    "en": {
        "app_title": "WebP to MP4 Batch Converter {version} (H.265 / CPU)",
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
        "btn_start": "Start",
        "btn_pause": "Pause",
        "btn_resume": "Resume",
        "btn_stop": "Stop",
        "lbl_preset": "Speed:",
        "lbl_concurrency": "Parallel:",
        "chk_avg_bitrate": "Avg bitrate",
        "lbl_scale": "Output Scale:",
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
        "btn_save_queue": "💾 Save List",
        "btn_load_queue": "📂 Load List",
        "btn_clear_done": "✔ Clear Done",
        "btn_remove_selected": "🗑 Remove",
        "menu_open_folder": "📂 Open Containing Folder",
        "menu_copy_paths": "📋 Copy File Path(s)",
        "menu_move_top": "⬆ Move to Top of Pending",
        "menu_move_bottom": "⬇ Move to Bottom",
        "menu_select_all": "☑ Select All (Ctrl+A)",
        "menu_clear_sel": "⬜ Clear Selection",
        "menu_reset_pending": "🔄 Reset to Pending",
        "menu_remove_sel": "🗑 Remove Selected (Delete)",
        "menu_clear_done": "✔ Clear Done",
        "menu_save_queue": "💾 Save List...",
        "menu_load_queue": "📂 Load List...",
        "dlg_title_info": "Info",
        "dlg_title_error": "Error",
        "dlg_title_done": "Done",
        "dlg_save_queue": "Save File List",
        "dlg_load_queue": "Load File List",
        "filetype_json": "Queue File (*.json)",
        "filetype_all": "All Files (*.*)",
        "msg_not_found_path": "File or folder not found:\n{target}",
        "msg_open_folder_err": "Failed to open folder:\n{err}",
        "msg_queue_empty_save": "The file queue is empty. Nothing to save.",
        "msg_save_queue_err": "Failed to save list:\n{err}",
        "msg_invalid_queue_fmt": "Invalid queue file format.",
        "msg_no_existing_files": "No existing files found in the list{miss_note}.",
        "msg_load_queue_err": "Failed to load list:\n{err}",
        "msg_queue_empty_start": "The file queue is empty. Please choose a path or drag and drop .webp files/folders.",
        "msg_all_done_reconvert": "All files in the list are already converted. Convert all again?",
        "msg_invalid_fps": "Output FPS must be a positive integer (e.g. 24, 30, 60).",
        "msg_invalid_bitrate": "Avg bitrate must be an integer between 1 and 1000000 (unit: k, e.g. 1500, 2000).",
        "msg_batch_done": "Batch conversion finished!\nSucceeded: {success} / {total}",
        "msg_batch_done_skip": "Batch conversion finished!\nSucceeded: {success} / Skipped: {skipped} / Total: {total}",
        "dir_dropped_files": "[Dropped {count} WebP files]",
        "dir_queue_total": "[{count} WebP files in queue]",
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
        "log_drop_no_webp": "  [Info] No new .webp files found in dropped items.",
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
        "log_file_spec": "  -> Resolution: {src_w}x{src_h} -> {dst_w}x{dst_h} ({scale}%) | Mode: {mode}",
        "log_no_webp_batch": "No pending .webp files found.",
        "fps_desc_vfr": "Source VFR (fallback {fps} FPS)",
        "fps_desc_cfr": "{fps} FPS (CFR)",
        "log_batch_start": "Starting conversion of {total} WebP file(s), preset={preset} / parallel {workers} / {fps_desc} / scale {scale}% (delete source: {del_status} / preview: {prev_status}; drop files anytime to append)...\n",
        "log_processing_file": "[{idx}/{total}] Processing: {name}",
        "log_missing_source": "  [Error] Source file not found (moved or deleted): {path}",
        "log_aborted_file": "  -> Aborted and removed incomplete file: {name}",
        "log_done_file": "  -> Done: {path}",
        "log_deleted_source": "  -> Deleted source: {name}",
        "log_delete_warn": "  [Warning] Could not delete source ({name}): {err}",
        "log_convert_err": "  [Error] Conversion failed: {err}",
        "log_skipped_exists": "  -> Skipped (target already exists): {name}",
        "log_renamed_output": "  -> Target exists, saving as: {name}",
        "log_batch_aborted": "\nConversion aborted! Completed {success} / {total} file(s).",
        "log_batch_aborted_skip": "\nConversion aborted! Succeeded: {success} / Skipped: {skipped} / Total: {total}.",
        "log_batch_finished": "\nAll done! Succeeded: {success} / {total} file(s).",
        "log_batch_finished_skip": "\nAll done! Succeeded: {success} / Skipped: {skipped} / Total: {total}.",
    },
    "ja": {
        "app_title": "WebP 一括 MP4 変換 {version} (H.265 / CPU)",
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
        "btn_start": "開始",
        "btn_pause": "一時停止",
        "btn_resume": "再開",
        "btn_stop": "中止",
        "lbl_preset": "変換速度:",
        "lbl_concurrency": "同時変換:",
        "chk_avg_bitrate": "平均bitrate",
        "lbl_scale": "出力比率:",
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
        "btn_save_queue": "💾 リスト保存",
        "btn_load_queue": "📂 リスト読込",
        "btn_clear_done": "✔ 完了を消去",
        "btn_remove_selected": "🗑 選択を削除",
        "menu_open_folder": "📂 保存先フォルダを開く",
        "menu_copy_paths": "📋 ファイルパスをコピー",
        "menu_move_top": "⬆ 待機リストの先頭へ",
        "menu_move_bottom": "⬇ リストの最後へ",
        "menu_select_all": "☑ すべて選択 (Ctrl+A)",
        "menu_clear_sel": "⬜ 選択を解除",
        "menu_reset_pending": "🔄 待機状態にリセット",
        "menu_remove_sel": "🗑 選択を削除 (Delete)",
        "menu_clear_done": "✔ 完了を消去",
        "menu_save_queue": "💾 リストを保存...",
        "menu_load_queue": "📂 リストを読込...",
        "dlg_title_info": "情報",
        "dlg_title_error": "エラー",
        "dlg_title_done": "完了",
        "dlg_save_queue": "ファイルリストを保存",
        "dlg_load_queue": "ファイルリストを読み込む",
        "filetype_json": "リストファイル (*.json)",
        "filetype_all": "すべてのファイル (*.*)",
        "msg_not_found_path": "ファイルまたはフォルダが見つかりません:\n{target}",
        "msg_open_folder_err": "フォルダを開けませんでした:\n{err}",
        "msg_queue_empty_save": "リストが空のため保存できる項目がありません.",
        "msg_save_queue_err": "リストの保存に失敗しました:\n{err}",
        "msg_invalid_queue_fmt": "リストファイルの形式が無効です.",
        "msg_no_existing_files": "リスト内に存在するファイルがありません{miss_note}.",
        "msg_load_queue_err": "リストの読み込みに失敗しました:\n{err}",
        "msg_queue_empty_start": "変換リストが空です. パスを選択するか .webp ファイル/フォルダをドロップしてください.",
        "msg_all_done_reconvert": "リスト内のすべてのファイルは変換済みです. すべて再変換しますか?",
        "msg_invalid_fps": "出力 FPS には正の整数を入力してください (例: 24, 30, 60).",
        "msg_invalid_bitrate": "平均bitrate は 1 ~ 1000000 の正の整数を入力してください (単位: k, 例: 1500, 2000).",
        "msg_batch_done": "一括変換が完了しました!\n成功: {success} / {total}",
        "msg_batch_done_skip": "一括変換が完了しました!\n成功: {success} / スキップ: {skipped} / 計 {total} 件",
        "dir_dropped_files": "[{count} 件の WebP ファイルをドロップ]",
        "dir_queue_total": "[リスト計 {count} 件の WebP ファイル]",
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
        "log_drop_no_webp": "  [情報] 追加できる .webp ファイルがありません.",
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
        "log_file_spec": "  -> 解像度: {src_w}x{src_h} -> {dst_w}x{dst_h} ({scale}%) | 出力モード: {mode}",
        "log_no_webp_batch": "変換対象の .webp ファイルが見つかりません.",
        "fps_desc_vfr": "元フレーム遅延 VFR (予備 {fps} FPS)",
        "fps_desc_cfr": "{fps} FPS (CFR)",
        "log_batch_start": "計 {total} 件の WebP ファイルを変換開始, preset={preset} / 同時変換 {workers} / {fps_desc} / 比率 {scale}% (元削除: {del_status} / プレビュー: {prev_status}; 変換中もファイル追加可能)...\n",
        "log_processing_file": "[{idx}/{total}] 処理中: {name}",
        "log_missing_source": "  [エラー] 元ファイルが見つかりません (移動または削除済みの可能性): {path}",
        "log_aborted_file": "  -> 中止して未完了ファイルを削除しました: {name}",
        "log_done_file": "  -> 完了: {path}",
        "log_deleted_source": "  -> 元ファイルを削除しました: {name}",
        "log_delete_warn": "  [警告] 元ファイルを削除できませんでした ({name}): {err}",
        "log_convert_err": "  [エラー] 変換失敗: {err}",
        "log_skipped_exists": "  -> スキップ (出力先が既に存在): {name}",
        "log_renamed_output": "  -> 出力先が存在するため別名保存: {name}",
        "log_batch_aborted": "\n変換を中止しました! 完了: {success} / {total} 件.",
        "log_batch_aborted_skip": "\n変換を中止しました! 成功: {success} / スキップ: {skipped} / 計 {total} 件.",
        "log_batch_finished": "\nすべて完了しました! 成功: {success} / {total} 件.",
        "log_batch_finished_skip": "\nすべて完了しました! 成功: {success} / スキップ: {skipped} / 計 {total} 件.",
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


def format_fps(fps: float | int) -> str:
  """將 FPS 格式化為簡潔字串（整數不帶小數點，其餘保留 1 位小數）"""
  val = float(fps)
  if abs(val - round(val)) < 0.05 and round(val) >= 1:
    return str(int(round(val)))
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


def estimate_webp_pixel_work(
    meta_raw: tuple[int | None, int | None, int] | None,
    frame_durations: list[int] | None,
    info_text: str = "",
    scale_pct: int = 100,
) -> float | None:
  """依預讀解析度、縮放比例與總幀數估算單檔轉檔像素工作量（寬 x 高 x 總幀數）"""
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

  base_w = (src_w // 2) * 2
  base_h = (src_h // 2) * 2
  if scale_pct == 100:
    dst_w = max(2, base_w)
    dst_h = max(2, base_h)
  else:
    sf = scale_pct / 100.0
    dst_w = max(2, (int(round(base_w * sf)) // 2) * 2)
    dst_h = max(2, (int(round(base_h * sf)) // 2) * 2)

  n_frames = len(frame_durations) if (frame_durations and len(frame_durations) > 1) else 1
  return float(dst_w * dst_h * n_frames)


def fps_to_rate(fps: float | int) -> Fraction:
  """將 FPS 轉為 PyAV 編碼器相容的精確 Fraction（自動對齊相近整數並限制合理範圍）"""
  val = max(0.1, min(240.0, float(fps)))
  if abs(val - round(val)) < 0.05 and round(val) >= 1:
    return Fraction(int(round(val)), 1)
  return Fraction(max(1, int(round(val * 10))), 10)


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


def build_libx265_rate_control(
    preset_key: str,
    avg_bitrate_kbps: int | None,
    worker_count: int = 1,
    total_cores: int | None = None,
) -> tuple[int | None, dict[str, str]]:
  """組裝 libx265 編碼選項；自動切分執行緒池並保留系統核心，啟用平均 bitrate 時套用 -b:v / -maxrate(=N) / -bufsize(=2N)"""
  pool_threads, frame_threads = compute_libx265_thread_params(
      worker_count=worker_count, total_cores=total_cores
  )
  opts: dict[str, str] = {
      "preset": preset_key,
      "x265-params": f"pools={pool_threads}:frame-threads={frame_threads}",
  }
  if avg_bitrate_kbps is not None and avg_bitrate_kbps > 0:
    bitrate_bps = int(avg_bitrate_kbps) * 1000
    opts["maxrate"] = str(bitrate_bps)
    opts["bufsize"] = str(bitrate_bps * 2)
    return bitrate_bps, opts
  return None, opts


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


def extract_webp_frame_durations(
    webp_path: Path, opened_img: Image.Image | None = None
) -> list[int]:
  """取得動態 WebP 每一幀的原始延遲毫秒；優先免解碼讀 RIFF，異常時回退 Pillow (seek + load)"""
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
) -> tuple[str, float | None]:
  """依原始預讀數值與目前語系動態格式化清單第二列檔案資訊"""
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


def read_webp_metadata(
    webp_path: Path, lang: str = DEFAULT_LANGUAGE
) -> tuple[str, float | None, list[int], tuple[int | None, int | None, int] | None]:
  """快速讀取 WebP 首幀解析度、檔案容量(MB)與各幀延遲換算之 VFR/FPS 資訊（免解碼像素）"""
  try:
    file_size = webp_path.stat().st_size
  except OSError:
    return tr(lang, "meta_read_error"), None, [], None

  width, height, frame_durations, parsed_riff = parse_webp_riff_info(
      webp_path, file_size=file_size
  )

  # 靜態 VP8/VP8L（無 VP8X）或非標準檔案時，改由 Pillow 補讀首幀解析度與延遲
  if width is None or height is None or not parsed_riff:
    try:
      with Image.open(webp_path) as img:
        if width is None or height is None:
          width, height = img.width, img.height
        if not parsed_riff:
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
  info_line, detected_fps = format_webp_info_line(
      width, height, file_size, saved_durations, lang=lang
  )
  return info_line, detected_fps, saved_durations, (width, height, file_size)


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

class PercentProgressBar(tk.Canvas):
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



class InlineQueueProgressBar(tk.Canvas):
  """嵌入於待轉檔清單項目內的精簡進度條（同時顯示單檔進度 % 與即時 FPS）"""

  def __init__(
      self,
      master,
      font_family: str = "Microsoft JhengHei UI",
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
    self._percent = 0
    self._fps_text = "-- FPS"
    self._last_size = (0, 0)
    self._fill_id = self.create_rectangle(0, 0, 0, 0, fill="#06b025", outline="")
    self._text_id = self.create_text(
        0,
        0,
        text="0% | -- FPS",
        fill="#111111",
        font=(self._font_family, 8, "bold"),
    )
    self.bind("<Configure>", self._redraw)

  def set_progress(self, percent: int, fps_val: float | None):
    percent = max(0, min(100, int(percent)))
    if fps_val is None:
      fps_text = "-- FPS"
    else:
      val = max(0.0, float(fps_val))
      fps_text = f"{val:.2f} FPS" if val < 0.1 else f"{val:.1f} FPS"

    if percent != self._percent or fps_text != self._fps_text:
      self._percent = percent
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
      fill_w = int(w * (self._percent / 100.0))
      self.coords(self._fill_id, 0, 0, fill_w, h)
      self.coords(self._text_id, w // 2, h // 2)
      self.itemconfigure(
          self._text_id, text=f"{self._percent}% | {self._fps_text}"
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

    saved_scale = self.config.get("scale_pct", 100)
    try:
      stepped_scale = int(round(float(saved_scale) / 10)) * 10
      self.scale_pct = max(10, min(200, stepped_scale))
    except (TypeError, ValueError):
      self.scale_pct = 100

    self.delete_after_convert = bool(
        self.config.get("delete_after_convert", False)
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
    self._inline_progress_bars: dict[int, InlineQueueProgressBar] = {}
    self._item_live_progress: dict[int, tuple[int, float | None]] = {}
    self._dirty_progress_ids: set[int] = set()
    self._progress_flush_scheduled = False
    self._batch_active = False
    self._batch_generation = 0
    self._batch_total = 0
    self._batch_started = 0
    self._batch_processed = 0
    self._batch_success_count = 0
    self._batch_skipped_count = 0
    self._reserved_output_paths: set[Path] = set()
    # 整體進度（依像素工作量加權平滑推進）與剩餘時間估算狀態
    self._batch_scale_pct = 100
    self._batch_item_weights: dict[int, float] = {}
    self._batch_active_done_work: dict[int, float] = {}
    self._batch_encoded_work = 0.0
    self._batch_default_item_work = 1_000_000.0
    self._batch_start_ts: float | None = None
    self._batch_pause_started_ts: float | None = None
    self._batch_paused_total_sec = 0.0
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
    self.queue_statuses: list[str] = []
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
    self._drag_last_y = 0
    self._drag_moving_ids: list[int] = []
    self._drag_had_locked = False
    self._drag_target_slot: int | None = None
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
    self._sel_preview_token = 0
    self._sel_preview_ids: tuple[int, ...] = ()
    self._sel_preview_playlist: list[
        tuple[int, Path, str, list[int], float | None]
    ] = []
    self._sel_preview_current_id: int | None = None
    self._sel_preview_fallback_fps: int = saved_fps_int
    self.preview_fps_label = f"{saved_fps_int} FPS"
    self._preview_fps_is_static = False
    self._preview_fps_is_loading_short = False
    self.preview_filename = ""
    self.preview_target_size: tuple[int, int] | None = None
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

  def t(self, key: str, **kwargs) -> str:
    return tr(self.language, key, **kwargs)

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
    self._rebuild_preset_maps()
    self._rebuild_conflict_maps()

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
      self.btn_stop.configure(text=self.t("btn_stop"))

      if self.is_running:
        pause_key = "btn_pause" if self.resume_event.is_set() else "btn_resume"
        self.btn_start_pause.configure(text=self.t(pause_key))
      else:
        self.btn_start_pause.configure(text=self.t("btn_start"))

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

      self.lbl_scale.configure(text=self.t("lbl_scale"), width=lbl_w)
      self.scale_slider.configure(font=(self.ui_font_family, 7))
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
      for bar in self._inline_progress_bars.values():
        bar.set_font_family(self.ui_font_family)
      self.log_box.configure(font=self.ui_font)

      self.right_frame.configure(text=self._preview_frame_title())
      self.btn_save_queue.configure(text=self.t("btn_save_queue"))
      self.btn_load_queue.configure(text=self.t("btn_load_queue"))
      self.btn_clear_done.configure(text=self.t("btn_clear_done"))
      self.btn_remove_selected.configure(text=self.t("btn_remove_selected"))
      self.queue_listbox.configure(font=self.ui_font)
      self.queue_context_menu.configure(font=self.ui_font)
      if self._hover_tip_label is not None:
        self._hover_tip_label.configure(font=self.ui_font)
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
            new_info, _ = format_webp_info_line(
                w, h, fsize, self.queue_frame_durations[i], lang=self.language
            )
            self.queue_info_texts[i] = new_info
        self._rebuild_queue_listbox(select_item_ids=sel_ids)
      else:
        self._update_queue_header()

      # 同步更新預覽畫布提示文字與下方資訊列
      self.preview_status_text = self.t(self._preview_status_key)
      if self._preview_mode == "selection":
        if self._preview_fps_is_static:
          self.preview_fps_label = self.t("meta_static")
        elif self._preview_fps_is_loading_short:
          self.preview_fps_label = self.t("preview_short")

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

      data = {
          "language": self.language,
          "geometry": geom,
          "queue_width": queue_width,
          "fps": fps_val,
          "auto_source_fps": bool(self.auto_fps_var.get()),
          "preset": preset_code,
          "concurrency": conc_val,
          "use_avg_bitrate": bool(self.use_avg_bitrate_var.get()),
          "avg_bitrate_kbps": br_val,
          "conflict_policy": conflict_code,
          "scale_pct": int(self.scale_pct),
          "delete_after_convert": bool(self.delete_var.get()),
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
    self._save_config()
    self._autosave_unfinished_queue()
    self._stop_selection_preview(clear_canvas=False)
    self._cancel_preview_timer()
    self._cancel_eta_tick()
    self._destroy_queue_hover_tip()
    self._cancel_queue_drag()
    self._clear_all_inline_progress_bars()
    if hasattr(self, "_gdi_surface") and self._gdi_surface is not None:
      self._gdi_surface.cleanup()
    if hasattr(self, "_drop_helper") and self._drop_helper is not None:
      self._drop_helper.cleanup()
    self.stop_event.set()
    self.resume_event.set()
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

    # --- FPS 與控制按鈕 ---
    frame_ctrl = ttk.Frame(left_frame)
    frame_ctrl.pack(fill="x", pady=(4, 4))

    self.lbl_output_fps = ttk.Label(
        frame_ctrl, text=self.t("lbl_output_fps"), width=lbl_w
    )
    self.lbl_output_fps.pack(side="left")
    self.fps_var = tk.StringVar(value=self.saved_fps)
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

    self.btn_stop = ttk.Button(
        frame_ctrl,
        text=self.t("btn_stop"),
        command=self.stop_conversion,
        state="disabled",
    )
    self.btn_stop.pack(side="right", padx=(6, 0), ipadx=6, ipady=4)

    self.btn_start_pause = ttk.Button(
        frame_ctrl, text=self.t("btn_start"), command=self.on_start_pause_click
    )
    self.btn_start_pause.pack(side="right", ipadx=10, ipady=4)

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

    # --- 平均 bitrate 設定（勾選時套用 -b:v / -maxrate / -bufsize=2x，單位 k） ---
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

    # --- 輸出尺寸縮放滑桿 (10% ~ 200%，每 10% 顯示分段且依分段拖拉移動) ---
    frame_scale = ttk.Frame(left_frame)
    frame_scale.pack(fill="x", pady=(2, 6))

    self.lbl_scale = ttk.Label(
        frame_scale, text=self.t("lbl_scale"), width=lbl_w
    )
    self.lbl_scale.pack(side="left", anchor="n", pady=(4, 0))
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
    self.scale_slider.set(self.scale_pct)
    self.scale_slider.pack(side="left", fill="x", expand=True, padx=(0, 8))

    self.scale_label_var = tk.StringVar(value=f"{self.scale_pct}%")
    ttk.Label(
        frame_scale, textvariable=self.scale_label_var, width=6, anchor="e"
    ).pack(side="left", anchor="n", pady=(4, 0))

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

    # --- 執行紀錄視窗（隨視窗上下伸縮，與主介面統一字型） ---
    frame_log = ttk.Frame(left_frame)
    frame_log.pack(fill="both", expand=True, pady=(4, 0))

    self.log_box = scrolledtext.ScrolledText(
        frame_log, state="disabled", font=self.ui_font
    )
    self.log_box.pack(fill="both", expand=True)

    # ================= 中間：待轉檔清單（雙列顯示：檔名 + 檔案資訊） =================
    self.queue_frame.rowconfigure(0, weight=0)
    self.queue_frame.rowconfigure(1, weight=1)
    self.queue_frame.columnconfigure(0, weight=1)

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

    self.queue_listbox = tk.Listbox(
        self.queue_frame,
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
    self.queue_listbox.bind("<Double-Button-1>", self._on_queue_button_press)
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
    self.queue_listbox.bind(
        "<Configure>", lambda _e: self._sync_inline_progress_overlays()
    )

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

    # 始終維持 2 行固定高度（預設 " \n "、不設 wraplength），避免畫布上下跳動
    self.preview_info = ttk.Label(
        right_frame, text=" \n ", anchor="center", justify="center", width=1
    )
    self.preview_info.grid(row=1, column=0, sticky="ew", pady=(6, 0))

  # ================= 拖放與待轉檔清單管理（僅在主執行緒操作 UI） =================
  def _get_selected_file_indices(self) -> list[int]:
    try:
      total_files = len(self.queue_files)
      return sorted({
          row // 2
          for row in self.queue_listbox.curselection()
          if 0 <= (row // 2) < total_files
      })
    except tk.TclError:
      return []

  def _hit_test_queue_file(self, y: int) -> int | None:
    """依滑鼠 Y 座標判斷命中的檔案索引；若落在清單空白處則回傳 None"""
    total_files = len(self.queue_files)
    total_rows = self.queue_listbox.size()
    if total_files == 0 or total_rows == 0:
      return None

    nearest_row = self.queue_listbox.nearest(y)
    bbox = self.queue_listbox.bbox(nearest_row)
    if bbox is None or y < bbox[1] or y > bbox[1] + bbox[3]:
      return None

    file_idx = nearest_row // 2
    if 0 <= file_idx < total_files:
      return file_idx
    return None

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
        self._hide_queue_hover_tip()
        return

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
      valid_files = sorted(
          i
          for i in set(file_indices)
          if 0 <= i < total_files and (i * 2 + 1) < total_rows
      )

      new_sel: set[int] = set()
      for file_idx in valid_files:
        new_sel.add(file_idx * 2)
        new_sel.add(file_idx * 2 + 1)

      self._syncing_listbox_sel = True
      try:
        self.queue_listbox.selection_clear(0, "end")
        for file_idx in valid_files:
          self.queue_listbox.selection_set(file_idx * 2, file_idx * 2 + 1)

        if anchor_file_idx is not None and 0 <= anchor_file_idx < total_files:
          self._selection_anchor_file_idx = anchor_file_idx
          if anchor_file_idx * 2 < total_rows:
            self.queue_listbox.selection_anchor(anchor_file_idx * 2)
        elif not valid_files:
          self._selection_anchor_file_idx = None

        if active_file_idx is not None and 0 <= active_file_idx < total_files:
          if active_file_idx * 2 < total_rows:
            self.queue_listbox.activate(active_file_idx * 2)
        elif valid_files:
          self.queue_listbox.activate(valid_files[0] * 2)

        if see_file_idx is not None and 0 <= see_file_idx < total_files:
          row_name = see_file_idx * 2
          row_info = row_name + 1
          if row_info < total_rows:
            self.queue_listbox.see(row_info)
            self.queue_listbox.see(row_name)

        self._prev_lb_sel = new_sel
      finally:
        self._syncing_listbox_sel = False

      self._update_remove_btn_state()
      if sync_preview and not self._drag_active:
        self._sync_selection_preview()
    except tk.TclError:
      pass

  def _on_queue_select(self, _event=None):
    """維持檔名列與下方資訊列成對連動選取／取消選取（外部或鍵盤觸發時的保底同步）"""
    if self._syncing_listbox_sel:
      return

    try:
      total_rows = self.queue_listbox.size()
      cur = set(self.queue_listbox.curselection())
      selected_files = {r // 2 for r in cur if (r // 2) * 2 + 1 < total_rows}

      new_sel: set[int] = set()
      for file_idx in selected_files:
        row_name = file_idx * 2
        row_info = row_name + 1
        if row_info < total_rows:
          new_sel.add(row_name)
          new_sel.add(row_info)

      if new_sel != cur:
        self._syncing_listbox_sel = True
        try:
          self.queue_listbox.selection_clear(0, "end")
          for file_idx in sorted(selected_files):
            self.queue_listbox.selection_set(file_idx * 2, file_idx * 2 + 1)
        finally:
          self._syncing_listbox_sel = False

      self._prev_lb_sel = new_sel
      if not selected_files:
        self._selection_anchor_file_idx = None
    except tk.TclError:
      pass

    self._update_remove_btn_state()
    if not self._drag_active:
      self._sync_selection_preview()

  def _on_queue_arrow_nav(self, event):
    """上下鍵一次移動一筆完整檔案（2 列），搭配 Shift 可連續擴充選取"""
    total_files = len(self.queue_files)
    if total_files == 0:
      return "break"

    shift_held = bool(event.state & 0x1)
    ctrl_held = bool(event.state & 0x4)
    if ctrl_held and not shift_held:
      return "break"

    try:
      try:
        active_idx = self.queue_listbox.index("active") // 2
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
    self._drag_moving_ids = []
    self._drag_had_locked = False
    self._drag_target_slot = None
    try:
      self._drop_indicator.place_forget()
    except tk.TclError:
      pass
    self._set_listbox_cursor("")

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
    """滑鼠點選清單以外區域時取消檔案選取並結束待機預覽（拉動中間分隔線除外）"""
    try:
      try:
        self.queue_context_menu.unpost()
      except tk.TclError:
        pass
      if event.widget is self.right_paned:
        self._cancel_queue_drag()
        return
      if self._is_widget_in_queue_area(event.widget):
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
      self._drag_last_y = event.y
      self._drag_moving_ids = []
      self._drag_had_locked = False
      self._drag_target_slot = None
      return "break"
    except tk.TclError:
      return "break"

  # ================= 清單右鍵選單與快捷操作 =================
  def _on_queue_right_click(self, event):
    """清單右鍵選單：點選未選項目時先單選該檔，點選已選項目則保留多選"""
    try:
      self._hide_queue_hover_tip()
      self._cancel_queue_drag()
      self.queue_listbox.focus_set()

      file_idx = self._hit_test_queue_file(event.y)
      if file_idx is not None:
        selected_files = self._get_selected_file_indices()
        if file_idx not in selected_files:
          self._select_single_file(file_idx)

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
    reset_count = 0
    for idx in selected_indices:
      if 0 <= idx < len(self.queue_statuses) and self.queue_statuses[idx] in (
          "done",
          "failed",
          "skipped",
      ):
        self._apply_queue_item_status(idx, "pending")
        reset_count += 1
    if reset_count > 0:
      self.log(self.t("log_reset_pending", count=reset_count))

  def _compute_drop_slot_and_y(self, y: int) -> tuple[int, int | None]:
    """依滑鼠 Y 座標計算插入槽位（受已轉檔／轉檔中項目邊界限制）與指示線像素位置"""
    n = len(self.queue_files)
    if n == 0:
      return 0, None

    lb_h = self.queue_listbox.winfo_height()
    clamped_y_hit = max(0, min(max(0, lb_h - 1), int(y)))
    nearest_row = self.queue_listbox.nearest(clamped_y_hit)
    file_idx = max(0, min(n - 1, nearest_row // 2))
    row_name = file_idx * 2
    row_info = row_name + 1
    bbox_top = self.queue_listbox.bbox(row_name)
    bbox_bot = self.queue_listbox.bbox(row_info)

    if y < 0:
      raw_slot = file_idx
    elif lb_h > 0 and y >= lb_h:
      raw_slot = file_idx + 1
    elif bbox_top is not None and bbox_bot is not None:
      top_y = bbox_top[1]
      bot_y = bbox_bot[1] + bbox_bot[3]
      mid_y = (top_y + bot_y) / 2.0
      raw_slot = file_idx if y < mid_y else (file_idx + 1)
    elif bbox_top is not None:
      raw_slot = file_idx if y < bbox_top[1] + bbox_top[3] else (file_idx + 1)
    elif bbox_bot is not None:
      raw_slot = file_idx if y < bbox_bot[1] else (file_idx + 1)
    else:
      raw_slot = n

    min_slot = self._get_min_drop_slot(set(self._drag_moving_ids))
    target_slot = max(min_slot, min(n, raw_slot))

    # 計算指示線在 Listbox 內的可見 Y 座標
    line_y: int | None = None
    if target_slot < n:
      b = self.queue_listbox.bbox(target_slot * 2)
      if b is not None:
        line_y = b[1]
    if line_y is None and target_slot > 0:
      b = self.queue_listbox.bbox((target_slot - 1) * 2 + 1)
      if b is not None:
        line_y = b[1] + b[3]
    if line_y is None:
      first_vis_row = self.queue_listbox.nearest(0)
      if target_slot * 2 <= first_vis_row:
        line_y = 1
      else:
        line_y = max(1, lb_h - 2)
    return target_slot, line_y

  def _update_drag_indicator(self, y: int):
    try:
      target_slot, line_y = self._compute_drop_slot_and_y(y)
      self._drag_target_slot = target_slot
      if line_y is not None:
        lb_h = self.queue_listbox.winfo_height()
        clamped_y = max(0, min(max(0, lb_h - 2), line_y - 1))
        self._drop_indicator.place(x=0, y=clamped_y, relwidth=1.0, height=2)
        self._drop_indicator.lift()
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
      step, delay_ms = compute_drag_autoscroll(y, lb_h)
      if step == 0:
        return

      top_frac, bot_frac = self.queue_listbox.yview()
      can_scroll = (step < 0 and top_frac > 0.0) or (step > 0 and bot_frac < 1.0)
      if can_scroll:
        self.queue_listbox.yview_scroll(step, "units")
        self._update_drag_indicator(y)
        next_delay = delay_ms
      else:
        self._update_drag_indicator(y)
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
        self._update_drag_indicator(event.y)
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
    """放開滑鼠：提交重新排序，或於未拖拉時切換為單選該項目"""
    if not self._drag_pending:
      return "break"

    was_active = self._drag_active
    was_blocked = self._drag_blocked_locked
    was_selected = self._drag_was_selected
    clicked_idx = self._drag_clicked_file_idx
    moving_ids = list(self._drag_moving_ids)
    target_slot = self._drag_target_slot
    had_locked = self._drag_had_locked

    self._cancel_queue_drag()

    if was_active:
      if target_slot is not None:
        self._commit_queue_reorder(moving_ids, target_slot, had_locked)
      return "break"

    if was_blocked:
      self.log(self.t("log_cannot_drag_locked"))
      return "break"

    if was_selected and clicked_idx is not None and 0 <= clicked_idx < len(self.queue_files):
      self._select_single_file(clicked_idx)
    return "break"

  def _rebuild_queue_listbox(self, select_item_ids: set[int] | None = None):
    """主執行緒限定：依目前資料重繪整個 Listbox 並保留捲動位置與指定選取"""
    try:
      self._hide_queue_hover_tip()
      yview = self.queue_listbox.yview()
      self._syncing_listbox_sel = True
      try:
        self.queue_listbox.delete(0, "end")
        new_sel: set[int] = set()
        first_sel_row: int | None = None

        for idx, (iid, name, info, status) in enumerate(
            zip(
                self.queue_item_ids,
                self.queue_display_names,
                self.queue_info_texts,
                self.queue_statuses,
            )
        ):
          prefix, name_fg, info_fg = QUEUE_STATUS_STYLE.get(
              status, ("", "", "#666666")
          )
          bg = QUEUE_ROW_BG[idx % 2]
          row_name = idx * 2
          row_info = row_name + 1
          self.queue_listbox.insert("end", self._format_queue_name_row(status, name))
          self.queue_listbox.insert("end", f"  {info}")
          self.queue_listbox.itemconfig(row_name, fg=name_fg, bg=bg)
          self.queue_listbox.itemconfig(row_info, fg=info_fg, bg=bg)

          if select_item_ids and iid in select_item_ids:
            new_sel.add(row_name)
            new_sel.add(row_info)
            if first_sel_row is None:
              first_sel_row = row_name

        for r in sorted(new_sel):
          self.queue_listbox.selection_set(r)
        if first_sel_row is not None:
          self.queue_listbox.activate(first_sel_row)
          self.queue_listbox.selection_anchor(first_sel_row)
          self._selection_anchor_file_idx = first_sel_row // 2
        else:
          self._selection_anchor_file_idx = None
        self._prev_lb_sel = new_sel
      finally:
        self._syncing_listbox_sel = False

      self.queue_listbox.yview_moveto(yview[0])
      self._update_queue_header()
      self._update_queue_toolbar_states()
      self._sync_inline_progress_overlays()
    except tk.TclError:
      pass

  def _commit_queue_reorder(
      self,
      moving_item_ids: list[int],
      target_slot: int,
      had_locked: bool = False,
  ):
    """原子化重排清單與執行中批次佇列，確保不更動轉檔中與已完成項目"""
    moved_ids: list[int] = []
    skipped_mid_drag = False
    reordered_during_run = False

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
      insert_pos = sum(1 for i in remaining_indices if i < clamped_slot)
      new_order = (
          remaining_indices[:insert_pos]
          + valid_moving_indices
          + remaining_indices[insert_pos:]
      )

      if new_order == list(range(n)):
        return

      moved_ids = [self.queue_item_ids[i] for i in valid_moving_indices]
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

    self._rebuild_queue_listbox(select_item_ids=set(moved_ids))
    if not self.is_running:
      self._sync_selection_preview()

    if reordered_during_run or had_locked or skipped_mid_drag:
      skip_note = (
          self.t("log_reorder_skip_note")
          if (had_locked or skipped_mid_drag)
          else ""
      )
      self.log(
          self.t("log_reordered", count=len(moved_ids), skip_note=skip_note)
      )

  def _refresh_queue_backgrounds(self):
    """依目前順序重套交替底色，讓每個兩列檔案區塊保持清晰區隔"""
    try:
      total_rows = self.queue_listbox.size()
      for file_idx in range(len(self.queue_files)):
        row_name = file_idx * 2
        row_info = row_name + 1
        if row_info >= total_rows:
          break
        bg = QUEUE_ROW_BG[file_idx % 2]
        self.queue_listbox.itemconfig(row_name, bg=bg)
        self.queue_listbox.itemconfig(row_info, bg=bg)
    except tk.TclError:
      pass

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
          "status": saved_status,
      })
    return items

  def _write_queue_file(self, save_path: Path, items: list[dict]):
    payload = {
        "version": 1,
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "items": items,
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
      if p.suffix.lower() != ".webp" or not p.is_file():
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

      meta_raw_entry = entry.get("meta_raw")
      meta_raw: tuple[int | None, int | None, int] | None = None
      if isinstance(meta_raw_entry, list) and len(meta_raw_entry) == 3:
        mw, mh, mfsize = meta_raw_entry
        if isinstance(mfsize, (int, float)) and mfsize >= 0:
          mw_i = int(mw) if isinstance(mw, (int, float)) else None
          mh_i = int(mh) if isinstance(mh, (int, float)) else None
          meta_raw = (mw_i, mh_i, int(mfsize))
          info_text, _ = format_webp_info_line(
              mw_i, mh_i, int(mfsize), durs, lang=self.language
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
    self.queue_statuses = statuses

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
    self._syncing_listbox_sel = True
    try:
      for idx in reversed(removable_indices):
        if 0 <= idx < len(self.queue_files):
          self._remove_inline_progress_bar(self.queue_item_ids[idx])
          del self.queue_item_ids[idx]
          del self.queue_files[idx]
          del self.queue_display_names[idx]
          del self.queue_info_texts[idx]
          del self.queue_detected_fps[idx]
          del self.queue_frame_durations[idx]
          del self.queue_meta_raw[idx]
          del self.queue_statuses[idx]
        self.queue_listbox.delete(idx * 2, idx * 2 + 1)
      self._prev_lb_sel = set(self.queue_listbox.curselection())
      remaining_sel = self._get_selected_file_indices()
      self._selection_anchor_file_idx = remaining_sel[0] if remaining_sel else None
    finally:
      self._syncing_listbox_sel = False

    if new_overall_pct is not None:
      self._apply_overall_progress_ui(
          new_overall_pct, new_overall_eta, active=True
      )

    self._refresh_queue_backgrounds()
    self._sync_inline_progress_overlays()
    try:
      self.root.after_idle(self._sync_inline_progress_overlays)
    except tk.TclError:
      pass
    self._update_queue_header()
    self._update_queue_toolbar_states()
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
    self._syncing_listbox_sel = True
    try:
      for idx in reversed(done_indices):
        if 0 <= idx < len(self.queue_files):
          self._remove_inline_progress_bar(self.queue_item_ids[idx])
          del self.queue_item_ids[idx]
          del self.queue_files[idx]
          del self.queue_display_names[idx]
          del self.queue_info_texts[idx]
          del self.queue_detected_fps[idx]
          del self.queue_frame_durations[idx]
          del self.queue_meta_raw[idx]
          del self.queue_statuses[idx]
        self.queue_listbox.delete(idx * 2, idx * 2 + 1)
      self._prev_lb_sel = set(self.queue_listbox.curselection())
      remaining_sel = self._get_selected_file_indices()
      self._selection_anchor_file_idx = remaining_sel[0] if remaining_sel else None
    finally:
      self._syncing_listbox_sel = False

    self._refresh_queue_backgrounds()
    self._sync_inline_progress_overlays()
    try:
      self.root.after_idle(self._sync_inline_progress_overlays)
    except tk.TclError:
      pass
    self._update_queue_header()
    self._update_queue_toolbar_states()
    self._sync_selection_preview()

  def _read_metadata_batch(
      self,
      paths: list[Path],
      lang: str,
      cancel_token: int | None = None,
  ) -> list[
      tuple[str, float | None, list[int], tuple[int | None, int | None, int] | None]
  ] | None:
    """使用多執行緒池批次預讀 WebP 檔案資訊（保留原始順序並支援中途取消）"""
    if not paths:
      return []

    if len(paths) <= 2:
      out = []
      for p in paths:
        if cancel_token is not None and cancel_token != self._scan_token:
          return None
        out.append(read_webp_metadata(p, lang=lang))
      return out

    def _one(p: Path):
      if cancel_token is not None and cancel_token != self._scan_token:
        return None
      return read_webp_metadata(p, lang=lang)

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

      for p in paths:
        if not attach_to_running_batch and scan_token != self._scan_token:
          self.root.after(0, _finish_cancelled)
          return
        if p.is_file() and p.suffix.lower() == ".webp":
          resolved = p.resolve()
          if resolved not in seen:
            seen.add(resolved)
            collected.append((p, p.name))
        elif p.is_dir():
          try:
            for sub in p.rglob("*.webp"):
              if not attach_to_running_batch and scan_token != self._scan_token:
                self.root.after(0, _finish_cancelled)
                return
              resolved = sub.resolve()
              if resolved not in seen:
                seen.add(resolved)
                try:
                  rel = str(sub.relative_to(p))
                except ValueError:
                  rel = sub.name
                collected.append((sub, rel))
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
          (p, disp, info_str, det_fps, frame_durs, meta_raw)
          for (p, disp), (info_str, det_fps, frame_durs, meta_raw) in zip(
              collected, meta_batch
          )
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
              tuple[int, tuple[int | None, int | None, int] | None, list[int], str]
          ] = []
          first_added_row: int | None = None
          dup_count = 0
          _, name_fg, info_fg = QUEUE_STATUS_STYLE["pending"]

          for p, disp, info_str, det_fps, frame_durs, meta_raw in results:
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
            self.queue_statuses.append("pending")

            row_name = new_idx * 2
            row_info = row_name + 1
            if first_added_row is None:
              first_added_row = row_name
            bg = QUEUE_ROW_BG[new_idx % 2]
            self.queue_listbox.insert("end", disp)
            self.queue_listbox.insert("end", f"  {info_str}")
            self.queue_listbox.itemconfig(row_name, fg=name_fg, bg=bg)
            self.queue_listbox.itemconfig(row_info, fg=info_fg, bg=bg)

            added_tasks.append((item_id, p, det_fps, frame_durs))
            added_meta_info.append((item_id, meta_raw, frame_durs, info_str))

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
              self._batch_total += len(added_tasks)
              new_total = self._batch_total
              scale_for_batch = self._batch_scale_pct
              fallback_work = self._batch_default_item_work
              for iid, m_raw, f_durs, i_str in added_meta_info:
                w_est = estimate_webp_pixel_work(
                    m_raw, f_durs, info_text=i_str, scale_pct=scale_for_batch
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

      self.root.after(0, _apply)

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
    if target_path.is_file() and target_path.suffix.lower() == ".webp":
      self.queue_frame.configure(text=self.t("frame_queue_reading"))

      def _single_worker():
        info_str, det_fps, frame_durs, meta_raw = read_webp_metadata(
            target_path, lang=self.language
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
            )

        self.root.after(0, _apply)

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
      try:
        for p in target_path.rglob("*.webp"):
          if current_token != self._scan_token:
            return
          webp_files.append(p)
          try:
            items.append(str(p.relative_to(target_path)))
          except ValueError:
            items.append(p.name)

        meta_batch = self._read_metadata_batch(
            webp_files, lang=cur_lang, cancel_token=current_token
        )
        if meta_batch is None:
          return
        infos = [m[0] for m in meta_batch]
        fps_list = [m[1] for m in meta_batch]
        dur_list = [m[2] for m in meta_batch]
        meta_list = [m[3] for m in meta_batch]
      except Exception:
        webp_files = []
        items = []
        infos = []
        fps_list = []
        dur_list = []
        meta_list = []

      def _apply():
        if current_token == self._scan_token and not self.is_running:
          self._set_queue_data(
              webp_files, items, infos, fps_list, dur_list, meta_list
          )

      self.root.after(0, _apply)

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
  ):
    if frame_durations_items is None:
      frame_durations_items = [[] for _ in files]
    if meta_raw_items is None:
      meta_raw_items = [None for _ in files]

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
          if mr is not None:
            new_info, _ = format_webp_info_line(
                mr[0], mr[1], mr[2], fd, lang=self.language
            )
            formatted_infos.append(new_info)
          else:
            formatted_infos.append(info)
        self.queue_info_texts = formatted_infos
        self.queue_detected_fps = list(detected_fps_items)
        self.queue_frame_durations = [list(d) for d in frame_durations_items]
        self.queue_meta_raw = list(meta_raw_items)
        self.queue_statuses = ["pending"] * len(files)

        self._syncing_listbox_sel = True
        try:
          self.queue_listbox.delete(0, "end")
          _, name_fg, info_fg = QUEUE_STATUS_STYLE["pending"]
          for idx, (name, info) in enumerate(
              zip(self.queue_display_names, self.queue_info_texts)
          ):
            row_name = idx * 2
            row_info = row_name + 1
            bg = QUEUE_ROW_BG[idx % 2]
            self.queue_listbox.insert("end", name)
            self.queue_listbox.insert("end", f"  {info}")
            self.queue_listbox.itemconfig(row_name, fg=name_fg, bg=bg)
            self.queue_listbox.itemconfig(row_info, fg=info_fg, bg=bg)
          self._prev_lb_sel = set()
          self._selection_anchor_file_idx = None
        finally:
          self._syncing_listbox_sel = False

        self._update_queue_header()
        self._update_queue_toolbar_states()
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
        self.queue_listbox, font_family=self.ui_font_family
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

  def _clear_all_inline_progress_bars(self):
    """主執行緒限定：移除所有清單內嵌進度條"""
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

        row_info = idx * 2 + 1
        if row_info >= total_rows or lb_w <= 24 or lb_h <= 10:
          bar.place_forget()
          continue

        bbox = self.queue_listbox.bbox(row_info)
        if bbox is None or bbox[1] + bbox[3] <= 0 or bbox[1] >= lb_h:
          bar.place_forget()
          continue

        bar_h = max(13, bbox[3] - 2)
        bar_w = max(48, lb_w - 8)
        bar.place(x=4, y=bbox[1] + 1, width=bar_w, height=bar_h)

      for iid in stale_ids:
        self._remove_inline_progress_bar(iid)

      if self._drag_active:
        self._drop_indicator.lift()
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

  def _get_batch_active_elapsed_locked(self, now: float) -> float:
    """呼叫端須持有 _batch_lock：計算扣除暫停時間後的實際轉檔經過秒數"""
    if self._batch_start_ts is None:
      return 0.0
    paused = self._batch_paused_total_sec
    if self._batch_pause_started_ts is not None:
      paused += max(0.0, now - max(self._batch_start_ts, self._batch_pause_started_ts))
    return max(0.0, (now - self._batch_start_ts) - paused)

  def _set_item_actual_work(self, item_id: int, actual_work: float):
    """背景工作執行緒呼叫：開啟檔案得知實際解析度與總幀數後，校準該檔像素工作量權重"""
    actual_w = max(1.0, float(actual_work))
    with self._batch_lock:
      if not self._batch_active:
        return
      if self._batch_start_ts is None:
        self._batch_start_ts = time.monotonic()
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
      if active_elapsed < 1.5 or done_work <= 0.0:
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
        disp_pct = min(99, int(self._overall_progress_pct))
        lbl = self.t("prog_eta_fmt", pct=disp_pct, eta=format_eta(eta_sec))
        self.progress.set_progress(self._overall_progress_pct, lbl)
      else:
        self.progress.set_progress(self._overall_progress_pct, None)
    except tk.TclError:
      pass

  def _finish_overall_progress_ui(self, completed: bool):
    """主執行緒限定：批次結束或中斷時停止定時更新並收斂整體進度條顯示"""
    self._cancel_eta_tick()
    if completed:
      self._apply_overall_progress_ui(100.0, None, active=False)
    else:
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
      percent: int | None = None,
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
        if clamped_w != self._batch_active_done_work.get(item_id):
          self._batch_active_done_work[item_id] = clamped_w
          work_changed = True

      cur_pct, cur_fps = self._item_live_progress.get(item_id, (0, None))
      new_pct = cur_pct if percent is None else max(0, min(100, int(percent)))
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
      try:
        self.root.after(50, self._flush_queue_progress_ui)
      except tk.TclError:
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
      row_name = idx * 2
      row_info = row_name + 1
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
          pct, fps_val = self._item_live_progress.setdefault(item_id, (0, None))
        bar = self._ensure_inline_progress_bar(item_id)
        bar.set_progress(pct, fps_val)
      else:
        self._remove_inline_progress_bar(item_id)

      self._sync_inline_progress_overlays()
      self._update_queue_header()
      self._update_remove_btn_state()
      self._update_clear_done_btn_state()
    except tk.TclError:
      pass

  def _set_queue_item_status_by_id(
      self, item_id: int, status: str, scroll_to: bool = False
  ):
    def _apply():
      idx = self._find_queue_index_by_id(item_id)
      if idx is not None:
        self._apply_queue_item_status(idx, status, scroll_to)

    self.root.after(0, _apply)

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

  def _push_conversion_fps(self, fps_val: float):
    """背景執行緒呼叫：更新轉檔中即時處理速度標籤（多檔並行時顯示總合處理張數/秒）"""
    with self.preview_lock:
      if self._preview_mode != "conversion" and self._preview_owner_item_id is None:
        return
      self._latest_conv_fps_val = fps_val
      self._latest_conv_fps_label = format_proc_fps(fps_val, self.language)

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
        tw, th = compute_preview_display_size(
            src_size[0],
            src_size[1],
            w,
            h,
            exact,
            exact_target,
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
              exact_target=exact_target,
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

    self.root.after(0, _init)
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

    self.root.after(0, _clear)

  def _stop_selection_preview(self, clear_canvas: bool = True):
    """主執行緒呼叫：結束清單選取項目的待機動畫預覽"""
    self._sel_preview_token += 1
    self._sel_preview_ids = ()
    with self._sel_preview_lock:
      self._sel_preview_playlist = []
      self._sel_preview_current_id = None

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

    try:
      fallback_fps = int(self.fps_var.get().strip())
      if fallback_fps <= 0:
        fallback_fps = int(self.saved_fps)
    except ValueError:
      fallback_fps = int(self.saved_fps)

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
          self._sel_preview_playlist = playlist
          self._sel_preview_fallback_fps = fallback_fps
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
    self.preview_target_size = None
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

  def _sleep_selection_preview(
      self, seconds: float, token: int
  ) -> bool:
    """可快速中斷的預覽等待；回傳 True 代表仍有效，False 代表已被取消"""
    deadline = time.monotonic() + seconds
    while True:
      if token != self._sel_preview_token or self.is_running:
        return False
      rem = deadline - time.monotonic()
      if rem <= 0:
        return True
      time.sleep(min(0.025, rem))

  def _selection_preview_worker(
      self,
      token: int,
      session_id: int,
  ):
    """背景依序播放清單中單選或多選的 WebP 動畫（支援播放中熱增減選取不重置當前播放）"""
    last_played_id: int | None = None
    consecutive_failures = 0

    while token == self._sel_preview_token and not self.is_running:
      with self._sel_preview_lock:
        pl = list(self._sel_preview_playlist)
        fallback_fps = self._sel_preview_fallback_fps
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
      fallback_ms = max(16, int(round(1000.0 / max(1, fallback_fps))))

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

          self.root.after(0, _show_missing)
          return
        continue

      try:
        with Image.open(webp_path) as img:
          n_frames = max(1, getattr(img, "n_frames", 1))
          out_w = (img.width // 2) * 2
          out_h = (img.height // 2) * 2
          if self.scale_pct != 100:
            sf = self.scale_pct / 100.0
            out_w = max(2, (int(round(out_w * sf)) // 2) * 2)
            out_h = max(2, (int(round(out_h * sf)) // 2) * 2)

          # 直接依據預讀入的資訊決定每幀播放延遲與標籤
          frame_delays_ms: list[int] = []
          default_ms = fallback_ms
          is_static_item = n_frames <= 1
          if is_static_item:
            fps_label = self.t("meta_static")
          elif pre_durs:
            analysis = analyze_vfr_durations(
                pre_durs, total_frames=n_frames
            )
            if analysis["use_vfr"]:
              frame_delays_ms = analysis["durations"]
              default_ms = analysis["avg_ms"]
              avg_str = format_fps(analysis["avg_fps"])
              fps_label = (
                  f"VFR ~{avg_str} FPS"
                  if analysis["is_variable"]
                  else f"~{avg_str} FPS"
              )
            else:
              default_ms = fallback_ms
              fps_label = f"{fallback_fps} FPS"
          elif pre_fps is not None and pre_fps > 0:
            default_ms = max(10, int(round(1000.0 / pre_fps)))
            fps_label = f"~{format_fps(pre_fps)} FPS"
          else:
            default_ms = fallback_ms
            fps_label = f"{fallback_fps} FPS"

          def _update_item_meta(
              item_id=iid,
              d_name=disp_name,
              f_lbl=fps_label,
              is_st=is_static_item,
              sz=(out_w, out_h),
          ):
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
            self._preview_fps_is_static = is_st
            self._preview_fps_is_loading_short = False
            self.preview_fps_label = (
                self.t("meta_static") if is_st else f_lbl
            )
            self.preview_target_size = sz
            self._adjust_window_size_for_preview()
            self._refresh_preview_info_label()

          self.root.after(0, _update_item_meta)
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
            rgb_frame = (
                frame.copy() if frame.mode == "RGB" else frame.convert("RGB")
            )
            self._push_preview_frame(
                rgb_frame,
                frame_idx,
                n_frames,
                session_id,
                exact_target=(out_w, out_h),
            )
            consecutive_failures = 0

            if n_frames <= 1:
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
              dur_ms = (
                  frame_delays_ms[frame_idx - 1]
                  if frame_idx - 1 < len(frame_delays_ms)
                  else default_ms
              )
              dur_ms = max(10, int(dur_ms))
              elapsed = time.monotonic() - t0
              rem = (dur_ms / 1000.0) - elapsed
              if rem > 0 and not self._sleep_selection_preview(rem, token):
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

          self.root.after(0, _show_error)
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

    max_fps = (
        CONV_PREVIEW_MAX_FPS
        if self._preview_mode == "conversion"
        else PREVIEW_MAX_FPS
    )
    interval_ms = max(16, int(round(1000.0 / max_fps)))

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
  def _on_scale_change(self, val: str):
    stepped = int(round(float(val) / 10)) * 10
    stepped = max(10, min(200, stepped))
    self.scale_pct = stepped
    if hasattr(self, "scale_label_var"):
      self.scale_label_var.set(f"{stepped}%")

  def browse_folder(self):
    initial = self.dir_var.get().strip()
    kwargs = {"initialdir": initial} if initial and Path(initial).is_dir() else {}
    folder = filedialog.askdirectory(**kwargs)
    if folder:
      self._set_dir_real_text(folder)
      self.scan_target_dir()

  def on_toggle_auto_fps(self):
    self.auto_source_fps = self.auto_fps_var.get()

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
      self._adjust_window_size_for_preview()
      self._redraw_canvas(force=True)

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
      self._redraw_canvas(force=True)

  def log(self, message: str):
    def _append():
      self.log_box.configure(state="normal")
      self.log_box.insert("end", message + "\n")
      self.log_box.see("end")
      self.log_box.configure(state="disabled")

    self.root.after(0, _append)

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
      self.combo_conflict.configure(state=combo_state)
      self.scale_slider.configure(state=input_state)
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
      self.root.after(0, _update)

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
      self.btn_start_pause.configure(text=self.t("btn_resume"))
      self.log(self.t("log_paused"))
    else:
      with self._batch_lock:
        if self._batch_pause_started_ts is not None:
          if self._batch_start_ts is not None:
            self._batch_paused_total_sec += max(
                0.0, now - max(self._batch_start_ts, self._batch_pause_started_ts)
            )
          self._batch_pause_started_ts = None
      self.resume_event.set()
      self.btn_start_pause.configure(text=self.t("btn_pause"))
      self.log(self.t("log_resumed"))

  def stop_conversion(self):
    if not self.is_running:
      return
    self.stop_event.set()
    self.resume_event.set()
    with self._batch_lock:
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
      for i in range(len(self.queue_files)):
        self._apply_queue_item_status(i, "pending")
      selected_indices_for_batch = list(range(len(self.queue_files)))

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

    self.log_box.configure(state="normal")
    self.log_box.delete("1.0", "end")
    self.log_box.configure(state="disabled")
    self.progress.reset()
    self._clear_all_inline_progress_bars()

    self.is_running = True
    self.auto_source_fps = auto_source_fps
    self.delete_after_convert = self.delete_var.get()
    self._user_enable_preview = bool(self.preview_var.get())
    self.exact_preview_size = bool(self.exact_preview_var.get())
    scale_pct = self.scale_pct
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
      self._reserved_output_paths.clear()
      self._batch_scale_pct = scale_pct
      self._batch_default_item_work = default_item_work
      self._batch_item_weights = {
          iid: (w if w is not None else default_item_work)
          for iid, w in raw_weights
      }
      self._batch_active_done_work.clear()
      self._batch_encoded_work = 0.0
      self._batch_start_ts = None
      self._batch_pause_started_ts = None
      self._batch_paused_total_sec = 0.0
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
        ),
        daemon=True,
    )
    thread.start()

  # ================= 純 CPU 轉檔核心 (雙執行緒管線 + libswscale + 原生 VFR/CFR + 原子寫入) =================
  def _mux_vfr_packet(
      self,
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
      # 使用 pop 釋放已封裝影格紀錄，讓超長動畫記憶體維持常數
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
  ) -> bool:
    aborted = False
    temp_mp4 = output_mp4.with_name(f"{output_mp4.name}.tmp")
    session_id: int | None = None

    try:
      with Image.open(webp_path) as img:
        total_frames = max(1, getattr(img, "n_frames", 1))
        base_width = (img.width // 2) * 2
        base_height = (img.height // 2) * 2

        if scale_pct == 100:
          width = base_width
          height = base_height
        else:
          scale_factor = scale_pct / 100.0
          width = max(2, (int(round(base_width * scale_factor)) // 2) * 2)
          height = max(2, (int(round(base_height * scale_factor)) // 2) * 2)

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
              mode_desc = self.t(
                  "mode_vfr_fixed",
                  fps=avg_fps_str,
                  avg_ms=analysis["avg_ms"],
                  zero=analysis["zero_count"],
              )
            else:
              mode_desc = self.t("mode_vfr", fps=avg_fps_str)
          elif analysis["reason"] == "too_many_zero":
            nominal_rate = cfr_rate
            mode_desc = self.t(
                "mode_cfr_zero",
                fps=fallback_fps,
                zero=analysis["zero_count"],
                total=total_frames,
            )
          else:
            nominal_rate = cfr_rate
            mode_desc = self.t("mode_cfr_static", fps=fallback_fps)
        else:
          nominal_rate = cfr_rate
          mode_desc = self.t("mode_cfr", fps=fallback_fps)

        self.log(
            self.t(
                "log_file_spec",
                src_w=img.width,
                src_h=img.height,
                dst_w=width,
                dst_h=height,
                scale=scale_pct,
                mode=mode_desc,
            )
        )
        if allow_preview:
          session_id = self._try_claim_preview(
              item_id, webp_path.name, (width, height)
          )
        frame_pixels = float(max(1, width * height))
        actual_item_work = frame_pixels * float(total_frames)
        self._set_item_actual_work(item_id, actual_item_work)
        self._report_item_progress(
            item_id, percent=0, fps_val=None, completed_work=0.0
        )

        # 生產者－消費者雙執行緒管線：解碼與 libswscale 縮放／轉 YUV420P 與 libx265 編碼並行
        frame_queue: queue.Queue = queue.Queue(maxsize=DECODE_QUEUE_MAXSIZE)
        producer_stop = threading.Event()
        min_preview_interval = 1.0 / CONV_PREVIEW_MAX_FPS
        need_swscale_resize = scale_pct != 100
        img.seek(0)

        def _decode_producer():
          last_prev_ts = 0.0
          try:
            for frame_idx, frame in enumerate(
                ImageSequence.Iterator(img), start=1
            ):
              while not self.resume_event.is_set():
                if self.stop_event.is_set() or producer_stop.is_set():
                  return
                time.sleep(0.05)
              if self.stop_event.is_set() or producer_stop.is_set():
                return

              # 100% 且為奇數解析度時直接裁切 1px（同時解耦 Pillow 緩衝）；來源已為 RGB 則免 convert
              if not need_swscale_resize and frame.size != (width, height):
                cropped = frame.crop((0, 0, width, height))
                rgb_frame = (
                    cropped if cropped.mode == "RGB" else cropped.convert("RGB")
                )
              else:
                rgb_frame = (
                    frame.copy()
                    if frame.mode == "RGB"
                    else frame.convert("RGB")
                )

              # 透過具 AVX2 SIMD 加速的 libswscale 一次完成縮放與 RGB -> YUV420P 轉換
              av_frame = av.VideoFrame.from_image(rgb_frame)
              if need_swscale_resize and (
                  av_frame.width != width or av_frame.height != height
              ):
                yuv_frame = av_frame.reformat(
                    width=width, height=height, format="yuv420p"
                )
              else:
                yuv_frame = av_frame.reformat(format="yuv420p")

              # 僅在單檔預覽允許且開啟並符合 12 Hz 節流條件時保留預覽影像，其餘立即釋放 RGB 記憶體
              preview_img = None
              if allow_preview and self.enable_preview:
                now_dec = time.monotonic()
                if (
                    frame_idx == 1
                    or frame_idx == total_frames
                    or (now_dec - last_prev_ts) >= min_preview_interval
                ):
                  last_prev_ts = now_dec
                  preview_img = rgb_frame

              item = ("frame", frame_idx, yuv_frame, preview_img)
              while True:
                if self.stop_event.is_set() or producer_stop.is_set():
                  return
                try:
                  frame_queue.put(item, timeout=0.1)
                  break
                except queue.Full:
                  continue

            while True:
              if self.stop_event.is_set() or producer_stop.is_set():
                return
              try:
                frame_queue.put(("eof", None, None, None), timeout=0.1)
                break
              except queue.Full:
                continue
          except Exception as exc:
            while not producer_stop.is_set():
              try:
                frame_queue.put(("error", exc, None, None), timeout=0.1)
                break
              except queue.Full:
                try:
                  frame_queue.get_nowait()
                except queue.Empty:
                  pass

        decode_thread = threading.Thread(target=_decode_producer, daemon=True)
        decode_thread.start()

        last_pct = -1
        ms_tb = Fraction(1, 1000)
        pts_ms = 0
        pts_to_duration: dict[int, int] = {}
        last_mux_dts: int | None = None

        try:
          # 先寫入 .mp4.tmp 暫存檔並明確指定 format="mp4"，完成後再原子取代目標檔
          with av.open(str(temp_mp4), mode="w", format="mp4") as container:
            stream = container.add_stream("libx265", rate=nominal_rate)
            stream.width = width
            stream.height = height
            stream.pix_fmt = "yuv420p"
            bitrate_bps, stream_opts = build_libx265_rate_control(
                preset_key, avg_bitrate_kbps, worker_count=worker_count
            )
            if bitrate_bps is not None:
              stream.bit_rate = bitrate_bps
            stream.options = stream_opts

            if use_vfr:
              # 同時設定 muxer 與 codec_context 時間基準為 1/1000s（毫秒級 VFR）
              stream.time_base = ms_tb
              stream.codec_context.time_base = ms_tb

            # 轉檔即時處理速度統計（最近 1 秒滑動視窗，自動扣除暫停時間）
            encode_start_ts = time.monotonic()
            paused_total_sec = 0.0
            fps_samples: deque[tuple[float, int]] = deque([(0.0, 0)])
            last_fps_push_ts = 0.0
            fps_push_interval = 0.25

            while True:
              if not self.resume_event.is_set():
                pause_started = time.monotonic()
                while not self.resume_event.is_set():
                  if self.stop_event.is_set():
                    aborted = True
                    break
                  time.sleep(0.05)
                paused_total_sec += time.monotonic() - pause_started

              if self.stop_event.is_set():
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
                  last_mux_dts = self._mux_vfr_packet(
                      container, packet, ms_tb, pts_to_duration, last_mux_dts
                  )
                else:
                  container.mux(packet)

              now = time.monotonic()
              active_elapsed = max(
                  0.0, (now - encode_start_ts) - paused_total_sec
              )
              fps_samples.append((active_elapsed, frame_idx))
              while (
                  len(fps_samples) > 2
                  and (active_elapsed - fps_samples[1][0]) >= 1.0
              ):
                fps_samples.popleft()

              fps_update: float | None = None
              if (
                  frame_idx == 1
                  or frame_idx == total_frames
                  or (now - last_fps_push_ts) >= fps_push_interval
              ):
                win_dt = active_elapsed - fps_samples[0][0]
                win_df = frame_idx - fps_samples[0][1]
                if win_dt >= 0.001 and win_df > 0:
                  last_fps_push_ts = now
                  fps_update = win_df / win_dt

              pct = min(99, int(frame_idx * 100 / total_frames))
              pct_update: int | None = None
              if pct != last_pct:
                last_pct = pct
                pct_update = pct

              if pct_update is not None or fps_update is not None:
                self._report_item_progress(
                    item_id,
                    percent=pct_update,
                    fps_val=fps_update,
                    completed_work=min(
                        actual_item_work, float(frame_idx) * frame_pixels
                    ),
                )

              if (
                  allow_preview
                  and session_id is not None
                  and self.enable_preview
                  and preview_img is not None
              ):
                self._push_preview_frame(
                    preview_img,
                    frame_idx,
                    total_frames,
                    session_id,
                    exact_target=(width, height),
                )

            if not aborted:
              for packet in stream.encode():
                if use_vfr:
                  last_mux_dts = self._mux_vfr_packet(
                      container, packet, ms_tb, pts_to_duration, last_mux_dts
                  )
                else:
                  container.mux(packet)
              self._report_item_progress(
                  item_id, percent=100, completed_work=actual_item_work
              )
        finally:
          # 務必在 Image.open 上下文關閉前結束解碼執行緒，避免跨執行緒操作已關閉的 PIL Image
          producer_stop.set()
          while True:
            try:
              frame_queue.get_nowait()
            except queue.Empty:
              break
          decode_thread.join(timeout=5.0)
    except Exception:
      temp_mp4.unlink(missing_ok=True)
      raise
    finally:
      self._release_preview_owner(item_id)

    if aborted:
      temp_mp4.unlink(missing_ok=True)
      return False

    # 編碼與封裝完全成功後才原子取代目標檔案，避免中斷或錯誤時誤刪既有同名 .mp4
    os.replace(temp_mp4, output_mp4)
    return True

  def _reserve_output_path(
      self, webp_path: Path, conflict_policy: str
  ) -> tuple[Path | None, Path | None, bool]:
    """依目標檔衝突策略決定並預留輸出路徑，避免多檔並行同時搶佔相同檔名"""
    base_mp4 = webp_path.with_suffix(".mp4")
    try:
      base_key = base_mp4.resolve()
    except OSError:
      base_key = base_mp4

    with self._batch_lock:
      base_exists = base_mp4.exists() or (base_key in self._reserved_output_paths)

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
          if (
              not candidate.exists()
              and cand_key not in self._reserved_output_paths
          ):
            self._reserved_output_paths.add(cand_key)
            return candidate, cand_key, True
          num += 1

      # 預設策略：覆蓋
      self._reserved_output_paths.add(base_key)
      return base_mp4, base_key, False

  def _run_batch(
      self,
      fallback_fps: int,
      auto_source_fps: bool,
      scale_pct: int,
      preset_key: str,
      concurrency: int = DEFAULT_CONCURRENCY,
      conflict_policy: str = DEFAULT_CONFLICT_POLICY,
      avg_bitrate_kbps: int | None = None,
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
      self.log(
          self.t(
              "log_batch_start",
              total=init_total,
              preset=preset_key,
              workers=worker_count,
              fps_desc=fps_desc,
              scale=scale_pct,
              del_status=del_status,
              prev_status=prev_status,
          )
      )

      def _batch_worker():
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

            output_mp4, reserved_key, was_renamed = self._reserve_output_path(
                webp_path, conflict_policy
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
              self.log(
                  self.t(
                      "log_skipped_exists",
                      name=webp_path.with_suffix(".mp4").name,
                  )
              )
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

            try:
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
              )
              if not completed:
                self._set_queue_item_status_by_id(item_id, "pending")
                self.log(self.t("log_aborted_file", name=output_mp4.name))
                continue

              item_completed = True
              self._set_queue_item_status_by_id(item_id, "done")
              self.log(self.t("log_done_file", path=output_mp4))
              with self._batch_lock:
                self._batch_success_count += 1

              if self.delete_after_convert:
                try:
                  webp_path.unlink()
                  self.log(self.t("log_deleted_source", name=webp_path.name))
                except OSError as e:
                  self.log(
                      self.t("log_delete_warn", name=webp_path.name, err=e)
                  )
            except Exception as e:
              self._set_queue_item_status_by_id(item_id, "failed")
              self.log(self.t("log_convert_err", err=e))
          finally:
            overall_snap: tuple[float, float | None] | None = None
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
              self._active_worker_count = max(0, self._active_worker_count - 1)
              if not self.stop_event.is_set():
                self._batch_processed += 1
                overall_snap = self._compute_overall_progress_locked()
              self._batch_cond.notify_all()
            if overall_snap is not None:
              self.root.after(
                  0,
                  lambda p=overall_snap[0], e=overall_snap[1]: (
                      self._apply_overall_progress_ui(p, e, active=True)
                  ),
              )

      workers = [
          threading.Thread(target=_batch_worker, daemon=True)
          for _ in range(worker_count)
      ]
      for w in workers:
        w.start()
      for w in workers:
        w.join()

      with self._batch_lock:
        self._batch_active = False
        success_count = self._batch_success_count
        skipped_count = self._batch_skipped_count
        final_total = self._batch_total

      aborted_batch = self.stop_event.is_set()
      self.root.after(
          0, lambda done=not aborted_batch: self._finish_overall_progress_ui(done)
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
        if skipped_count > 0:
          self.log(
              self.t(
                  "log_batch_finished_skip",
                  success=success_count,
                  skipped=skipped_count,
                  total=final_total,
              )
          )
          self.root.after(
              0,
              lambda sc=success_count, sk=skipped_count, ft=final_total: (
                  messagebox.showinfo(
                      self.t("dlg_title_done"),
                      self.t(
                          "msg_batch_done_skip",
                          success=sc,
                          skipped=sk,
                          total=ft,
                      ),
                  )
              ),
          )
        else:
          self.log(
              self.t(
                  "log_batch_finished", success=success_count, total=final_total
              )
          )
          self.root.after(
              0,
              lambda sc=success_count, ft=final_total: messagebox.showinfo(
                  self.t("dlg_title_done"),
                  self.t("msg_batch_done", success=sc, total=ft),
              ),
          )

    finally:
      self._priority_guard.leave_conversion()
      with self._batch_lock:
        self._batch_active = False
        self._batch_current_item_ids.clear()
        self._reserved_output_paths.clear()
        self._active_worker_count = 0
        self._item_live_progress.clear()
        self._dirty_progress_ids.clear()
        self._batch_item_weights.clear()
        self._batch_active_done_work.clear()
        self._batch_pause_started_ts = None
        self._batch_cond.notify_all()
      self.root.after(0, self._cancel_eta_tick)
      self.root.after(0, self._clear_all_inline_progress_bars)
      self.stop_preview()
      self.set_controls_state(running=False)


if __name__ == "__main__":
  enable_windows_dpi_awareness()
  root = tk.Tk()
  app = WebPConverterApp(root)
  root.mainloop()
