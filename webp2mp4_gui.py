"""WebP2MP4 PySide6 桌面介面層（共用 webp2mp4_core.py 純邏輯核心，原生高 DPI、拖放、虛擬捲動與可拖拉中斷線）。"""

from __future__ import annotations

import multiprocessing

# 打包版子行程必須於匯入 PySide6 與核心模組前攔截，避免每個背景工作行程重複載入整套 Qt DLL
if __name__ == "__main__":
  multiprocessing.freeze_support()

import bisect
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import ctypes
from dataclasses import dataclass, field
import faulthandler
from fractions import Fraction
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
import traceback

from webp2mp4_core import (
    APP_VERSION,
    AUDIO_MODE_KEYS,
    COMPLETION_NOTIFY_KEYS,
    CONCURRENCY_OPTIONS,
    CONFLICT_KEYS,
    CONV_PREVIEW_MAX_FPS,
    DEFAULT_AUDIO_BITRATE_KBPS,
    DEFAULT_AUDIO_MODE,
    DEFAULT_AVG_BITRATE_KBPS,
    DEFAULT_COMPLETION_NOTIFY,
    DEFAULT_CONCURRENCY,
    DEFAULT_CONFLICT_POLICY,
    DEFAULT_DELETE_MODE,
    DEFAULT_ENCODER,
    DEFAULT_FILE_SORT_MODE,
    DEFAULT_GEOMETRY,
    DEFAULT_LANGUAGE,
    DEFAULT_PRESET,
    DEFAULT_QUEUE_WIDTH,
    DEFAULT_SHOW_INTERNAL_PARAMS,
    DEFAULT_TARGET_RESOLUTION,
    DELETE_MODE_KEYS,
    ENCODER_KEYS,
    ENCODER_SPECS,
    ETA_PERF_PROFILE_NOTE,
    FILE_SORT_MODE_KEYS,
    LANGUAGE_OPTIONS,
    LANG_FONT_CANDIDATES,
    MAX_AUDIO_BITRATE_KBPS,
    MAX_AVG_BITRATE_KBPS,
    MERGE_GROUP_COLORS,
    MERGE_SPINE_SELECTED_COLOR,
    MIN_AUDIO_BITRATE_KBPS,
    MIN_WINDOW_HEIGHT,
    MIN_WINDOW_WIDTH,
    PRESET_KEYS,
    PREVIEW_MAX_CACHE,
    PREVIEW_MAX_FPS,
    QUEUE_ROW_BG,
    QUEUE_STATUS_STYLE,
    SCAN_MAX_WORKERS,
    SUPPORTED_MEDIA_EXTENSIONS,
    TARGET_RESOLUTION_KEYS,
    TARGET_RESOLUTION_SPECS,
    WindowsPriorityGuard,
    _IS_WORKER_PROCESS,
    _RawFrameImage,
    _av_frame_to_raw_image,
    _composite_av_frame_over_black,
    _convert_single_webp_core,
    _create_alpha_black_filter_graph,
    _ensure_av,
    _extract_video_stream_rate,
    _is_alpha_pix_fmt,
    _is_same_file_path,
    _iter_decoded_frames_safe,
    _make_video_reformatter,
    _mp_conversion_worker_main,
    _norm_path_key,
    _open_pyav_image_container,
    _parse_cached_hw_encoders,
    analyze_vfr_durations,
    apply_preview_crop_image,
    av,
    build_encoder_config,
    build_eta_item_meta,
    compute_drag_autoscroll,
    compute_output_dimensions,
    compute_preview_display_size,
    delete_source_file,
    detect_system_language,
    detect_video_black_borders,
    enable_windows_error_mode,
    ensure_path_ready_for_io,
    ensure_volumes_ready_for_paths,
    estimate_parallel_makespan,
    estimate_webp_pixel_work,
    format_elapsed,
    format_eta,
    format_output_size_spec,
    format_timeline_time,
    format_webp_info_line,
    fps_to_rate,
    get_autosave_queue_path,
    get_config_path,
    get_default_output_mp4_path,
    get_perf_encoder_bucket,
    get_volume_key,
    has_invalid_filename_chars,
    inspect_webp_alpha_needed,
    invalidate_volume_awake,
    is_av_loaded,
    is_h265_suffixed_mp4_stem,
    is_supported_media_file,
    is_transient_disk_error,
    is_video_media_path,
    is_volume_warm,
    iter_supported_media_in_dir,
    lookup_eta_perf_benchmark,
    merge_mp4_files_core,
    parse_custom_ffmpeg_args,
    parse_eta_perf_profile,
    probe_hardware_encoders,
    read_media_metadata,
    resolve_standby_preview_timing,
    sanitize_mp4_filename,
    smooth_eta_display,
    sort_path_pairs_by_mode,
    sort_paths_by_mode,
    suggest_merged_filename,
    tr,
    truncate_filename_middle,
    update_eta_perf_profile,
)

_GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)(?:([+-]\d+)([+-]\d+))?$")


def _parse_geometry_str(geom: object) -> tuple[int, int, int | None, int | None] | None:
  """解析相容 Tkinter 格式之視窗幾何字串 WxH 或 WxH+X+Y"""
  if not isinstance(geom, str):
    return None
  m = _GEOMETRY_RE.match(geom.strip())
  if not m:
    return None
  w = max(MIN_WINDOW_WIDTH, int(m.group(1)))
  h = max(MIN_WINDOW_HEIGHT, int(m.group(2)))
  x = int(m.group(3)) if m.group(3) is not None else None
  y = int(m.group(4)) if m.group(4) is not None else None
  return w, h, x, y


def _format_geometry_str(w: int, h: int, x: int, y: int) -> str:
  sx = f"+{x}" if x >= 0 else str(x)
  sy = f"+{y}" if y >= 0 else str(y)
  return f"{max(MIN_WINDOW_WIDTH, int(w))}x{max(MIN_WINDOW_HEIGHT, int(h))}{sx}{sy}"


@dataclass
class QueueItem:
  """待轉檔清單單筆資料模型"""

  item_id: int
  path: Path
  display_name: str
  info_text: str
  detected_fps: float | None = None
  frame_durations: list[int] = field(default_factory=list)
  meta_raw: tuple[int | None, int | None, int] | None = None
  media_extra: dict | None = None
  status: str = "pending"
  progress_pct: float = -1.0  # < 0 表示初始化中
  progress_fps: float | None = None
  progress_avg_fps: float | None = None


def _setup_crash_diagnostics():
  """啟用 C 層 faulthandler 與未捕捉例外紀錄（正常關閉且無錯誤時自動刪除空日誌）"""
  crash_path = get_config_path().parent / "webp2mp4_crash.log"
  crash_fh = None
  try:
    crash_fh = open(crash_path, "w", encoding="utf-8", buffering=1)
    faulthandler.enable(file=crash_fh, all_threads=True)
  except Exception:
    crash_fh = None
    if sys.stderr is not None:
      try:
        faulthandler.enable(all_threads=True)
      except Exception:
        pass

  def _log_unhandled(prefix: str, exc_type, exc_value, exc_tb):
    msg = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    if crash_fh is not None and not crash_fh.closed:
      try:
        crash_fh.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] {prefix}\n{msg}\n")
        crash_fh.flush()
      except Exception:
        pass

  orig_excepthook = sys.excepthook

  def _sys_hook(exc_type, exc_value, exc_tb):
    _log_unhandled("Uncaught exception", exc_type, exc_value, exc_tb)
    orig_excepthook(exc_type, exc_value, exc_tb)

  sys.excepthook = _sys_hook

  if hasattr(threading, "excepthook"):
    orig_th_hook = threading.excepthook

    def _th_hook(args):
      _log_unhandled(
          f"Thread exception ({getattr(args.thread, 'name', '?')})",
          args.exc_type,
          args.exc_value,
          args.exc_traceback,
      )
      orig_th_hook(args)

    threading.excepthook = _th_hook

  return crash_path, crash_fh, _log_unhandled


if not _IS_WORKER_PROCESS:
  from PySide6.QtCore import (
      QAbstractListModel,
      QEvent,
      QItemSelection,
      QItemSelectionModel,
      QModelIndex,
      QObject,
      QPoint,
      QRect,
      QRectF,
      QSize,
      Qt,
      QTimer,
      Signal,
      Slot,
  )
  from PySide6.QtGui import (
      QAction,
      QBrush,
      QColor,
      QFont,
      QFontDatabase,
      QFontMetrics,
      QIcon,
      QImage,
      QKeySequence,
      QPainter,
      QPen,
      QPixmap,
      QShortcut,
      QTextBlockUserData,
      QTextCharFormat,
      QTextCursor,
  )
  from PySide6.QtWidgets import (
      QAbstractButton,
      QAbstractItemView,
      QApplication,
      QButtonGroup,
      QCheckBox,
      QComboBox,
      QDialog,
      QFileDialog,
      QFrame,
      QGridLayout,
      QGroupBox,
      QHBoxLayout,
      QLabel,
      QLineEdit,
      QListView,
      QListWidget,
      QMainWindow,
      QMenu,
      QMessageBox,
      QPlainTextEdit,
      QPushButton,
      QRadioButton,
      QScrollBar,
      QSizePolicy,
      QSlider,
      QSplitter,
      QSplitterHandle,
      QStyledItemDelegate,
      QStyle,
      QStyleFactory,
      QToolTip,
      QVBoxLayout,
      QWidget,
  )

  _QT_FONT_FAMILY_CACHE: dict[str, str] = {}

  def _win32_is_font_installed(face_name: str) -> bool | None:
    """透過 Win32 GDI EnumFontFamiliesExW 單點檢查指定字型是否已安裝（免全系統字型枚舉）"""
    if sys.platform != "win32":
      return None
    try:
      from ctypes import wintypes

      class _LOGFONTW(ctypes.Structure):
        _fields_ = [
            ("lfHeight", ctypes.c_int32),
            ("lfWidth", ctypes.c_int32),
            ("lfEscapement", ctypes.c_int32),
            ("lfOrientation", ctypes.c_int32),
            ("lfWeight", ctypes.c_int32),
            ("lfItalic", ctypes.c_ubyte),
            ("lfUnderline", ctypes.c_ubyte),
            ("lfStrikeOut", ctypes.c_ubyte),
            ("lfCharSet", ctypes.c_ubyte),
            ("lfOutPrecision", ctypes.c_ubyte),
            ("lfClipPrecision", ctypes.c_ubyte),
            ("lfQuality", ctypes.c_ubyte),
            ("lfPitchAndFamily", ctypes.c_ubyte),
            ("lfFaceName", ctypes.c_wchar * 32),
        ]

      user32 = ctypes.WinDLL("user32", use_last_error=False)
      gdi32 = ctypes.WinDLL("gdi32", use_last_error=False)
      user32.GetDC.argtypes = [wintypes.HWND]
      user32.GetDC.restype = wintypes.HDC
      user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
      user32.ReleaseDC.restype = ctypes.c_int
      enum_cb_t = ctypes.WINFUNCTYPE(
          ctypes.c_int,
          ctypes.c_void_p,
          ctypes.c_void_p,
          wintypes.DWORD,
          ctypes.c_ssize_t,
      )
      gdi32.EnumFontFamiliesExW.argtypes = [
          wintypes.HDC,
          ctypes.POINTER(_LOGFONTW),
          enum_cb_t,
          ctypes.c_ssize_t,
          wintypes.DWORD,
      ]
      gdi32.EnumFontFamiliesExW.restype = ctypes.c_int

      hdc = user32.GetDC(None)
      if not hdc:
        return None
      found = False

      def _on_font(_lpelfe, _lpntme, _font_type, _lparam):
        nonlocal found
        found = True
        return 0

      cb = enum_cb_t(_on_font)
      try:
        lf = _LOGFONTW()
        lf.lfCharSet = 1  # DEFAULT_CHARSET
        lf.lfFaceName = face_name[:31]
        gdi32.EnumFontFamiliesExW(hdc, ctypes.byref(lf), cb, 0, 0)
      finally:
        user32.ReleaseDC(None, hdc)
      return found
    except (OSError, AttributeError, ValueError):
      return None


  def resolve_qt_font_family(lang: str = DEFAULT_LANGUAGE) -> str:
    """依語系挑選系統已安裝之統一字型（Windows 採單點查詢免掃全系統字型表，並快取結果）"""
    cached = _QT_FONT_FAMILY_CACHE.get(lang)
    if cached is not None:
      return cached
    candidates = LANG_FONT_CANDIDATES.get(
        lang, LANG_FONT_CANDIDATES[DEFAULT_LANGUAGE]
    )
    resolved = None
    if sys.platform == "win32":
      win32_ok = True
      for cand in candidates:
        hit = _win32_is_font_installed(cand)
        if hit is True:
          resolved = cand
          break
        if hit is None:
          win32_ok = False
          break
      if resolved is None and win32_ok:
        resolved = candidates[0]
    if resolved is None:
      try:
        available = {f.lower(): f for f in QFontDatabase.families()}
      except (RuntimeError, OSError):
        available = {}
      for cand in candidates:
        hit_name = available.get(cand.lower())
        if hit_name is not None:
          resolved = hit_name
          break
    if resolved is None:
      resolved = candidates[0]
    _QT_FONT_FAMILY_CACHE[lang] = resolved
    return resolved


  def _event_pos(event) -> QPoint:
    """相容 PySide6 QMouseEvent.position() / pos()"""
    if hasattr(event, "position"):
      return event.position().toPoint()
    return event.pos()


  def _event_global_pos(event) -> QPoint:
    """相容 PySide6 QMouseEvent.globalPosition() / globalPos()"""
    if hasattr(event, "globalPosition"):
      return event.globalPosition().toPoint()
    return event.globalPos()


  class _UiBridge(QObject):
    """跨執行緒安全排程橋接：所有背景執行緒透過 Qt QueuedConnection 將回呼排回 UI 主執行緒"""

    invoke = Signal(object)

    def __init__(self, parent: QObject | None = None):
      super().__init__(parent)
      self.invoke.connect(self._on_invoke, Qt.ConnectionType.QueuedConnection)

    @Slot(object)
    def _on_invoke(self, fn):
      if callable(fn):
        fn()


  class _LogBlockData(QTextBlockUserData):
    """紀錄區單行隱藏資料：保存完整檔案路徑供游標懸停提示與右鍵開啟使用"""

    def __init__(self, path: Path | None = None):
      super().__init__()
      self.path: Path | None = path


  class LogViewerWidget(QPlainTextEdit):
    """強化版執行紀錄區：支援分層色彩、只顯示檔名＋懸停完整路徑 Tooltip、右鍵開啟檔案／資料夾與清空紀錄"""

    _LEVEL_STYLES: dict[str, tuple[str, bool]] = {
        "header": ("#005fb8", True),
        "success": ("#0f8a2c", False),
        "warn": ("#b26a00", False),
        "error": ("#c62828", True),
        "detail": ("#666666", False),
        "sep": ("#bcbcbc", False),
        "info": ("#1f2328", False),
    }

    def __init__(self, window: "WebPConverterQtWindow", parent: QWidget | None = None):
      super().__init__(parent)
      self._win = window
      self.setReadOnly(True)
      self.viewport().setMouseTracking(True)
      self._formats: dict[str, QTextCharFormat] = {}
      for lvl, (hex_col, is_bold) in self._LEVEL_STYLES.items():
        fmt = QTextCharFormat()
        fmt.setForeground(QBrush(QColor(hex_col)))
        if is_bold:
          fmt.setFontWeight(QFont.Weight.Bold)
        self._formats[lvl] = fmt

    def _infer_level(self, text: str) -> str:
      s = text.strip()
      if not s:
        return "info"
      if s.startswith("─"):
        return "sep"
      if any(tag in s for tag in ("[錯誤]", "[错误]", "[Error]", "[エラー]")):
        return "error"
      if any(
          tag in s
          for tag in (
              "[警告]",
              "[Warning]",
              "[音訊同步]",
              "[音频同步]",
              "[A/V Sync]",
              "[音ズレ補正]",
              "⏭",
              "⏹",
              "無法編碼此檔案",
              "无法编码此文件",
              "falling back to CPU",
              "CPU に切り替え",
              "[已暫停]",
              "[已暂停]",
              "[Paused]",
              "[一時停止]",
              "[中斷中]",
              "[中断中]",
              "[Stopping]",
              "[中止中]",
              "[排程中斷]",
              "[排程中断]",
              "[Stop Scheduled]",
              "[中止予約]",
          )
      ):
        return "warn"
      if (
          s.startswith("✔")
          or any(
              kw in s
              for kw in (
                  "全部處理完成",
                  "全部处理完成",
                  "All done!",
                  "すべて完了しました",
              )
          )
      ):
        return "success"
      if s.startswith("▶") or (s.startswith("[") and "] ▶" in s):
        return "header"
      if text.startswith("  "):
        return "detail"
      return "info"

    def append_entry(
        self,
        message: str,
        level: str | None = None,
        path: Path | str | None = None,
    ):
      resolved_path = Path(path) if path is not None else None
      lines = str(message).splitlines() or [""]
      doc = self.document()
      cursor = QTextCursor(doc)
      cursor.movePosition(QTextCursor.MoveOperation.End)
      is_empty_doc = doc.isEmpty()

      for idx, line in enumerate(lines):
        if not is_empty_doc or idx > 0:
          cursor.insertBlock()
        eff_level = (
            level
            if (level is not None and not (idx > 0 and line.startswith("  ") and level == "header"))
            else self._infer_level(line)
        )
        fmt = self._formats.get(eff_level, self._formats["info"])
        cursor.setCharFormat(fmt)
        cursor.insertText(line)
        if resolved_path is not None and line.strip():
          cursor.block().setUserData(_LogBlockData(resolved_path))

      sb = self.verticalScrollBar()
      if sb is not None:
        sb.setValue(sb.maximum())

    def _path_at_pos(self, pos: QPoint) -> Path | None:
      tc = self.cursorForPosition(pos)
      blk = tc.block()
      if blk.isValid():
        ud = blk.userData()
        if isinstance(ud, _LogBlockData) and ud.path is not None:
          return ud.path
      return None

    def viewportEvent(self, event):
      if event.type() == QEvent.Type.ToolTip:
        target = self._path_at_pos(event.pos())
        if target is not None:
          QToolTip.showText(event.globalPos(), str(target), self.viewport())
        else:
          QToolTip.hideText()
        return True
      return super().viewportEvent(event)

    def contextMenuEvent(self, event):
      pos = event.pos()
      target = self._path_at_pos(pos)
      if target is None:
        blk = self.textCursor().block()
        if blk.isValid():
          ud = blk.userData()
          if isinstance(ud, _LogBlockData) and ud.path is not None:
            target = ud.path

      menu = QMenu(self)
      has_path = target is not None
      has_sel = self.textCursor().hasSelection()
      has_text = not self.document().isEmpty()

      act_open_file = QAction(self._win.t("menu_log_open_file"), menu)
      act_open_file.setEnabled(has_path)
      if target is not None:
        act_open_file.triggered.connect(
            lambda _checked=False, p=target: self._win._open_file_for_path(p)
        )
      menu.addAction(act_open_file)

      act_open_dir = QAction(self._win.t("menu_open_folder"), menu)
      act_open_dir.setEnabled(has_path)
      if target is not None:
        act_open_dir.triggered.connect(
            lambda _checked=False, p=target: self._win._open_folder_for_path(p)
        )
      menu.addAction(act_open_dir)

      act_copy_path = QAction(self._win.t("menu_log_copy_path"), menu)
      act_copy_path.setEnabled(has_path)
      if target is not None:
        act_copy_path.triggered.connect(
            lambda _checked=False, p=target: self._copy_path(p)
        )
      menu.addAction(act_copy_path)

      menu.addSeparator()

      act_copy = QAction(self._win.t("menu_text_copy"), menu)
      act_copy.setEnabled(has_sel)
      act_copy.triggered.connect(self.copy)
      menu.addAction(act_copy)

      act_sel_all = QAction(self._win.t("menu_text_select_all"), menu)
      act_sel_all.setEnabled(has_text)
      act_sel_all.triggered.connect(self.selectAll)
      menu.addAction(act_sel_all)

      menu.addSeparator()

      act_clear = QAction(self._win.t("menu_log_clear"), menu)
      act_clear.setEnabled(has_text)
      act_clear.triggered.connect(self.clear)
      menu.addAction(act_clear)

      menu.exec(event.globalPos())

    def _copy_path(self, target: Path):
      cb = QApplication.clipboard()
      if cb is not None:
        cb.setText(str(target))


  class _MarqueeOverlayWidget(QWidget):
    """跨全視窗滑鼠穿透式半透明藍框覆蓋層（檔案總管風格，支援從清單外側起拉與跨頁延伸）"""

    def __init__(self, parent: QWidget):
      super().__init__(parent)
      self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
      self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
      self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
      self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
      self._last_rect: QRect | None = None
      self.hide()

    def show_rect(self, rect: QRect):
      if rect.width() < 2 or rect.height() < 2:
        self.hide_box()
        return
      if self.isVisible() and self._last_rect == rect:
        return
      self._last_rect = QRect(rect)
      self.setGeometry(rect)
      if not self.isVisible():
        self.show()
      self.raise_()
      self.update()

    def hide_box(self):
      self._last_rect = None
      if self.isVisible():
        self.hide()

    def paintEvent(self, _event):
      painter = QPainter(self)
      if not painter.isActive():
        return
      try:
        r = self.rect()
        if r.width() <= 1 or r.height() <= 1:
          return
        painter.fillRect(r, QColor(0, 120, 215, 56))
        painter.setPen(QPen(QColor(0, 120, 215, 220), 1))
        painter.drawRect(r.adjusted(0, 0, -1, -1))
      finally:
        painter.end()


  class PercentProgressBar(QWidget):
    """自繪平滑進度條：支援浮點進度填滿與正中央百分比／剩餘時間／總耗時文字"""

    def __init__(self, parent: QWidget | None = None, height: int = 22):
      super().__init__(parent)
      self.setFixedHeight(height)
      self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
      self._percent: float = 0.0
      self._label_text: str | None = None
      self._font_family: str = "Microsoft JhengHei UI"
      self._cached_font: QFont | None = None
      self._cached_fm: QFontMetrics | None = None
      self._rebuild_font_cache()

    def _rebuild_font_cache(self):
      f = QFont(self._font_family, 9)
      f.setBold(True)
      self._cached_font = f
      self._cached_fm = QFontMetrics(f)

    def set_font_family(self, family: str):
      if family != self._font_family:
        self._font_family = family
        self._rebuild_font_cache()
        self.update()

    def set_progress(self, percent: float | int, label_text: str | None = None):
      pct = max(0.0, min(100.0, float(percent)))
      if abs(pct - self._percent) >= 0.05 or label_text != self._label_text:
        self._percent = pct
        self._label_text = label_text
        self.update()

    def reset(self):
      self._percent = 0.0
      self._label_text = None
      self.update()

    def paintEvent(self, _event):
      painter = QPainter(self)
      if not painter.isActive():
        return
      try:
        r = self.rect()
        if r.width() <= 2 or r.height() <= 2:
          return
        painter.fillRect(r, QColor("#e6e6e6"))
        inner = r.adjusted(1, 1, -1, -1)
        if self._percent > 0.0 and inner.width() > 0:
          fill_w = max(2, int(round(inner.width() * (self._percent / 100.0))))
          painter.fillRect(
              QRect(inner.left(), inner.top(), min(inner.width(), fill_w), inner.height()),
              QColor("#06b025"),
          )
        painter.setPen(QColor("#bcbcbc"))
        painter.drawRect(r.adjusted(0, 0, -1, -1))

        if self._cached_font is None or self._cached_fm is None:
          self._rebuild_font_cache()
        assert self._cached_font is not None and self._cached_fm is not None
        painter.setFont(self._cached_font)
        painter.setPen(QColor("#111111"))
        text = (
            self._label_text
            if self._label_text is not None
            else f"{int(round(self._percent))}%"
        )
        avail_w = max(16, r.width() - 8)
        elided = self._cached_fm.elidedText(
            text, Qt.TextElideMode.ElideRight, avail_w
        )
        painter.drawText(r, Qt.AlignmentFlag.AlignCenter, elided)
      finally:
        painter.end()


  class PreviewCanvasWidget(QWidget):
    """純 Qt 原生硬體合成預覽畫布（直接從 _RawFrameImage 繪製，零 Win32 COM／GDI 補丁）"""

    resized = Signal(int, int)

    def __init__(self, parent: QWidget | None = None):
      super().__init__(parent)
      self.setSizePolicy(
          QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
      )
      self.setMinimumSize(180, 140)
      self._status_text: str = ""
      self._font_family: str = "Microsoft JhengHei UI"
      self._qimage: QImage | None = None
      self._img_buf: bytes | None = None  # 保持像素緩衝存活，避免 QImage 懸空指標
      self._src_size: tuple[int, int] = (0, 0)
      self._exact: bool = False
      self._exact_target: tuple[int, int] | None = None
      self._upscale: bool = False
      self._last_disp_size: tuple[int, int] | None = None
      self._frame_seq: int = 0
      self._scaled_pixmap: QPixmap | None = None
      self._scaled_key: tuple[int, int, int] | None = None
      self._scaled_is_exact: bool = True

    def set_font_family(self, family: str):
      if family != self._font_family:
        self._font_family = family
        self.update()

    def set_status_text(self, text: str):
      if text != self._status_text:
        self._status_text = text
        if self._qimage is None:
          self.update()

    def clear_frame(self, status_text: str | None = None):
      if status_text is not None:
        self._status_text = status_text
      self._qimage = None
      self._img_buf = None
      self._src_size = (0, 0)
      self._last_disp_size = None
      self._scaled_pixmap = None
      self._scaled_key = None
      self.update()

    def set_frame(
        self,
        raw_img: _RawFrameImage,
        exact: bool,
        exact_target: tuple[int, int] | None,
        upscale: bool,
    ) -> tuple[int, int]:
      w, h = raw_img.width, raw_img.height
      buf = raw_img.data
      stride = raw_img.stride
      if raw_img.fmt == "bgr0":
        qimg = QImage(buf, w, h, stride, QImage.Format.Format_RGB32)
      else:
        qimg = QImage(buf, w, h, stride, QImage.Format.Format_RGB888)
      self._img_buf = buf
      self._qimage = qimg
      self._src_size = raw_img.orig_size
      self._exact = bool(exact)
      self._exact_target = exact_target
      self._upscale = bool(upscale)
      self._frame_seq += 1
      self._scaled_pixmap = None
      self._scaled_key = None
      tw, th = self.compute_display_size()
      self._last_disp_size = (tw, th)
      self.update()
      return tw, th

    def update_display_options(
        self,
        exact: bool,
        exact_target: tuple[int, int] | None,
        upscale: bool,
    ) -> tuple[int, int] | None:
      self._exact = bool(exact)
      self._exact_target = exact_target
      self._upscale = bool(upscale)
      if self._qimage is None:
        return None
      tw, th = self.compute_display_size()
      self._last_disp_size = (tw, th)
      self.update()
      return tw, th

    def compute_display_size(self) -> tuple[int, int]:
      if self._src_size[0] <= 0 or self._src_size[1] <= 0:
        return 0, 0
      return compute_preview_display_size(
          self._src_size[0],
          self._src_size[1],
          max(1, self.width()),
          max(1, self.height()),
          self._exact,
          self._exact_target,
          self._upscale,
      )

    @property
    def last_display_size(self) -> tuple[int, int] | None:
      return self._last_disp_size

    def resizeEvent(self, event):
      super().resizeEvent(event)
      if self._qimage is not None:
        self._last_disp_size = self.compute_display_size()
      self.resized.emit(self.width(), self.height())

    def paintEvent(self, _event):
      painter = QPainter(self)
      if not painter.isActive():
        return
      try:
        r = self.rect()
        painter.fillRect(r, self.palette().window())
        if self._qimage is not None and self._src_size[0] > 0 and self._src_size[1] > 0:
          tw, th = self.compute_display_size()
          self._last_disp_size = (tw, th)
          if tw > 0 and th > 0:
            dx = (r.width() - tw) // 2
            dy = (r.height() - th) // 2
            dpr = max(1.0, float(self.devicePixelRatioF()))
            phys_w = max(1, int(round(tw * dpr)))
            phys_h = max(1, int(round(th * dpr)))
            cache_key = (self._frame_seq, phys_w, phys_h)
            if self._scaled_pixmap is None or self._scaled_key != cache_key:
              qw = self._qimage.width()
              qh = self._qimage.height()
              if abs(qw - phys_w) <= 2 and abs(qh - phys_h) <= 2:
                pm = QPixmap.fromImage(self._qimage)
                pm.setDevicePixelRatio(dpr)
                self._scaled_is_exact = True
              elif qw <= phys_w and qh <= phys_h:
                pm = QPixmap.fromImage(self._qimage)
                self._scaled_is_exact = False
              else:
                scaled_img = self._qimage.scaled(
                    phys_w,
                    phys_h,
                    Qt.AspectRatioMode.IgnoreAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
                pm = QPixmap.fromImage(scaled_img)
                pm.setDevicePixelRatio(dpr)
                self._scaled_is_exact = True
              self._scaled_pixmap = pm
              self._scaled_key = cache_key
            painter.setRenderHint(
                QPainter.RenderHint.SmoothPixmapTransform,
                not self._scaled_is_exact,
            )
            painter.drawPixmap(QRect(dx, dy, tw, th), self._scaled_pixmap)
        elif self._status_text:
          painter.setFont(QFont(self._font_family, 9))
          painter.setPen(QColor("#666666"))
          painter.drawText(
              r.adjusted(8, 8, -8, -8),
              Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
              self._status_text,
          )
      finally:
        painter.end()


  class _TimelineTrackWidget(QWidget):
    """影片時間軸互動軌道（支援點擊定位、拖曳捲動與滑鼠滾輪步進）"""

    seek_started = Signal()
    seek_moved = Signal(float)
    seek_ended = Signal(float)
    step_requested = Signal(int)

    def __init__(self, parent: QWidget | None = None):
      super().__init__(parent)
      self.setFixedHeight(20)
      self.setMouseTracking(True)
      self.setCursor(Qt.CursorShape.PointingHandCursor)
      self._duration_sec: float = 0.0
      self._current_sec: float = 0.0
      self._dragging: bool = False
      self._hovered: bool = False

    @property
    def is_dragging(self) -> bool:
      return self._dragging

    def set_values(self, current_sec: float, duration_sec: float):
      self._duration_sec = max(0.0, float(duration_sec))
      if not self._dragging:
        self._current_sec = max(0.0, min(self._duration_sec, float(current_sec)))
      self.update()

    def _x_to_sec(self, x: int) -> float:
      if self._duration_sec <= 0.0:
        return 0.0
      pad_x = 8
      usable = max(1, self.width() - pad_x * 2)
      ratio = max(0.0, min(1.0, (float(x) - pad_x) / float(usable)))
      return ratio * self._duration_sec

    def enterEvent(self, event):
      self._hovered = True
      self.update()
      super().enterEvent(event)

    def leaveEvent(self, event):
      self._hovered = False
      if not self._dragging:
        self.update()
      super().leaveEvent(event)

    def mousePressEvent(self, event):
      if event.button() == Qt.MouseButton.LeftButton and self._duration_sec > 0.0:
        self._dragging = True
        sec = self._x_to_sec(_event_pos(event).x())
        self._current_sec = sec
        self.update()
        self.seek_started.emit()
        self.seek_moved.emit(sec)
        event.accept()
        return
      super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
      if self._dragging and self._duration_sec > 0.0:
        sec = self._x_to_sec(_event_pos(event).x())
        self._current_sec = sec
        self.update()
        self.seek_moved.emit(sec)
        event.accept()
        return
      super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
      if self._dragging and event.button() == Qt.MouseButton.LeftButton:
        self._dragging = False
        sec = self._x_to_sec(_event_pos(event).x())
        self._current_sec = sec
        self.update()
        self.seek_ended.emit(sec)
        event.accept()
        return
      super().mouseReleaseEvent(event)

    def wheelEvent(self, event):
      if self._duration_sec <= 0.0:
        return
      delta = event.angleDelta().y()
      if delta > 0:
        self.step_requested.emit(1)
      elif delta < 0:
        self.step_requested.emit(-1)
      event.accept()

    def paintEvent(self, _event):
      painter = QPainter(self)
      if not painter.isActive():
        return
      try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        w = self.width()
        h = self.height()
        if w <= 16 or h <= 4:
          return
        pad_x = 8
        usable = max(1, w - pad_x * 2)
        ratio = (
            (self._current_sec / self._duration_sec)
            if self._duration_sec > 0.0
            else 0.0
        )
        ratio = max(0.0, min(1.0, ratio))
        thumb_x = pad_x + int(round(usable * ratio))
        cy = h // 2
        track_rect = QRect(pad_x, cy - 3, usable, 6)
        painter.setPen(QColor("#bdbdbd"))
        painter.setBrush(QColor("#d4d4d4"))
        painter.drawRoundedRect(track_rect, 2, 2)

        fill_color = QColor("#005a9e" if self._dragging else "#0078d7")
        if thumb_x > pad_x:
          painter.setPen(Qt.PenStyle.NoPen)
          painter.setBrush(fill_color)
          painter.drawRoundedRect(
              QRect(pad_x, cy - 3, thumb_x - pad_x, 6), 2, 2
          )

        r = 7 if (self._dragging or self._hovered) else 6
        painter.setPen(QPen(fill_color, 2))
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QPoint(thumb_x, cy), r, r)
      finally:
        painter.end()


  class VideoTimelineBar(QWidget):
    """MP4 / WebM 待機預覽專用時間軸元件"""

    toggle_play = Signal()
    seek_start = Signal()
    seek = Signal(float)
    seek_end = Signal(float)
    step_seek = Signal(int)

    def __init__(self, parent: QWidget | None = None):
      super().__init__(parent)
      self._duration_sec: float = 0.0
      self._current_sec: float = 0.0
      self._paused: bool = False
      self._font_family: str = "Microsoft JhengHei UI"

      lay = QHBoxLayout(self)
      lay.setContentsMargins(0, 2, 0, 0)
      lay.setSpacing(5)

      self.btn_play = QPushButton("⏸")
      self.btn_play.setFixedSize(26, 22)
      self.btn_play.clicked.connect(self.toggle_play.emit)
      lay.addWidget(self.btn_play)

      self.track = _TimelineTrackWidget(self)
      self.track.seek_started.connect(self.seek_start.emit)
      self.track.seek_moved.connect(self._on_track_moved)
      self.track.seek_ended.connect(self._on_track_ended)
      self.track.step_requested.connect(self.step_seek.emit)
      lay.addWidget(self.track, 1)

      self.lbl_time = QLabel("00:00.0 / 00:00.0")
      self.lbl_time.setAlignment(
          Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
      )
      lay.addWidget(self.lbl_time)

    def set_font_family(self, family: str):
      self._font_family = family
      self.lbl_time.setFont(QFont(family, 8))

    def set_paused(self, paused: bool):
      self._paused = bool(paused)
      self.btn_play.setText("▶" if self._paused else "⏸")

    def configure_media(
        self, duration_sec: float, current_sec: float = 0.0, paused: bool = False
    ):
      self._duration_sec = max(0.0, float(duration_sec))
      self._current_sec = max(0.0, min(self._duration_sec, float(current_sec)))
      self.set_paused(paused)
      self.track.set_values(self._current_sec, self._duration_sec)
      self.lbl_time.setText(
          format_timeline_time(self._current_sec, self._duration_sec)
      )

    def set_position(self, current_sec: float, duration_sec: float | None = None):
      if duration_sec is not None and duration_sec > 0:
        self._duration_sec = float(duration_sec)
      if self.track.is_dragging:
        return
      self._current_sec = max(0.0, min(self._duration_sec, float(current_sec)))
      self.track.set_values(self._current_sec, self._duration_sec)
      self.lbl_time.setText(
          format_timeline_time(self._current_sec, self._duration_sec)
      )

    def _on_track_moved(self, sec: float):
      self._current_sec = sec
      self.lbl_time.setText(format_timeline_time(sec, self._duration_sec))
      self.seek.emit(sec)

    def _on_track_ended(self, sec: float):
      self._current_sec = sec
      self.lbl_time.setText(format_timeline_time(sec, self._duration_sec))
      self.seek_end.emit(sec)

    def wheelEvent(self, event):
      self.track.wheelEvent(event)

  class QueueListModel(QAbstractListModel):
    """待轉檔清單虛擬化資料模型（直接連接 QListView，數千檔案捲動零卡頓）"""

    def __init__(self, window: "WebPConverterQtWindow"):
      super().__init__(window)
      self._win = window

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
      if parent.isValid():
        return 0
      return len(self._win.queue_items)

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
      row = index.row()
      if not index.isValid() or not (0 <= row < len(self._win.queue_items)):
        return None
      item = self._win.queue_items[row]
      if role == Qt.ItemDataRole.DisplayRole:
        return self._win._format_queue_name_row(item.status, item.display_name)
      if role == Qt.ItemDataRole.ToolTipRole:
        gid = self._win._find_merge_group_for_item_id(item.item_id)
        try:
          folder_str = str(
              item.path.parent
              if item.path.is_absolute()
              else Path(os.path.abspath(str(item.path))).parent
          )
        except OSError:
          folder_str = str(item.path.parent)
        if gid is not None and gid in self._win.merge_groups:
          grp = self._win.merge_groups[gid]
          m_tip = self._win.t(
              "merge_tip_fmt",
              name=grp["output_name"],
              count=len(grp["item_ids"]),
          )
          return f"{folder_str}\n{m_tip}"
        return folder_str
      return None

    def notify_reset(self):
      self._win._rebuild_queue_index_cache()
      self.beginResetModel()
      self.endResetModel()

    def append_items(self, new_items: list[QueueItem]):
      """尾端增量新增清單項目（保留現有選取與捲動位置，避免整表重置）"""
      if not new_items:
        return
      first_row = len(self._win.queue_items)
      last_row = first_row + len(new_items) - 1
      self.beginInsertRows(QModelIndex(), first_row, last_row)
      self._win.queue_items.extend(new_items)
      for offset, it in enumerate(new_items):
        self._win._id_to_row[it.item_id] = first_row + offset
      self.endInsertRows()

    def notify_row_changed(self, row: int):
      if 0 <= row < len(self._win.queue_items):
        idx = self.index(row, 0)
        self.dataChanged.emit(idx, idx)

    def notify_all_changed(self):
      n = len(self._win.queue_items)
      if n > 0:
        self.dataChanged.emit(self.index(0, 0), self.index(n - 1, 0))


  class QueueItemDelegate(QStyledItemDelegate):
    """自繪雙列檔案卡片、內嵌進度條與合併群組大括號／標籤（全於單次 paint 完成，零覆蓋元件錯位）"""

    BASE_ROW_H = 36
    MERGE_PAD_H = 10
    STOP_MARKER_H = 22

    def __init__(self, window: "WebPConverterQtWindow", parent: QObject | None = None):
      super().__init__(parent)
      self._win = window
      self._init_anim_phase: float = 0.0
      self._cached_font_family: str = ""
      self._name_font: QFont | None = None
      self._info_font: QFont | None = None
      self._prog_font: QFont | None = None
      self._badge_font: QFont | None = None
      self._name_fm: QFontMetrics | None = None
      self._info_fm: QFontMetrics | None = None
      self._prog_fm: QFontMetrics | None = None
      self._badge_fm: QFontMetrics | None = None
      self._name_h: int = 18
      self._info_h: int = 16
      self._base_h: int = self.BASE_ROW_H
      self._badge_h: int = 16
      self._badge_w_cache: dict[str, int] = {}

    def advance_init_phase(self):
      self._init_anim_phase = (self._init_anim_phase + 0.08) % 1.0

    def invalidate_font_cache(self):
      self._cached_font_family = ""
      self._badge_w_cache.clear()

    def _ensure_font_cache(self):
      fam = self._win.ui_font_family
      if fam == self._cached_font_family and self._name_font is not None:
        return
      self._cached_font_family = fam
      nf = QFont(fam, 9)
      inf = QFont(fam, 8)
      pf = QFont(fam, 8)
      pf.setBold(True)
      bf = QFont(fam, 8)
      bf.setBold(True)
      nfm = QFontMetrics(nf)
      ifm = QFontMetrics(inf)
      pfm = QFontMetrics(pf)
      bfm = QFontMetrics(bf)
      self._name_font = nf
      self._info_font = inf
      self._prog_font = pf
      self._badge_font = bf
      self._name_fm = nfm
      self._info_fm = ifm
      self._prog_fm = pfm
      self._badge_fm = bfm
      self._name_h = nfm.height() + 2
      self._info_h = ifm.height() + 2
      self._base_h = max(self.BASE_ROW_H, self._name_h + self._info_h + 2)
      self._badge_h = max(16, bfm.height() + 2)
      self._badge_w_cache.clear()

    def badge_geometry(
        self, rect_left: int, rect_right: int, badge_txt: str
    ) -> tuple[int, int, int, int, int, QFont]:
      """以快取字型與量測計算合併標籤與右側垂直主線之統一水平／高度幾何"""
      self._ensure_font_cache()
      assert self._badge_font is not None and self._badge_fm is not None
      rect_w = max(1, rect_right - rect_left + 1)
      txt_w = self._badge_w_cache.get(badge_txt)
      if txt_w is None:
        txt_w = self._badge_fm.horizontalAdvance(badge_txt) + 10
        self._badge_w_cache[badge_txt] = txt_w
      badge_w = max(34, min(rect_w // 2, txt_w))
      left_x = rect_left + 5
      badge_x1 = rect_right - 3
      badge_x0 = max(left_x + 4, badge_x1 - badge_w)
      eff_badge_w = max(12, badge_x1 - badge_x0)
      spine_x = (badge_x0 + badge_x1) // 2
      return badge_x0, badge_x1, eff_badge_w, self._badge_h, spine_x, self._badge_font

    def _merge_pos_info(self, row: int) -> tuple[int | None, bool, bool, int, int]:
      """O(1) 查詢 (gid, is_first, is_last, first_row, last_row)"""
      items = self._win.queue_items
      if not (0 <= row < len(items)):
        return None, False, False, -1, -1
      gid = self._win._item_id_to_gid.get(items[row].item_id)
      if gid is None:
        return None, False, False, -1, -1
      bounds = self._win._gid_to_bounds.get(gid)
      if bounds is None:
        return None, False, False, -1, -1
      r0, r1 = bounds
      return gid, (row == r0), (row == r1), r0, r1

    def _row_metrics(self) -> tuple[QFont, QFont, int, int, int]:
      self._ensure_font_cache()
      assert self._name_font is not None and self._info_font is not None
      return (
          self._name_font,
          self._info_font,
          self._name_h,
          self._info_h,
          self._base_h,
      )

    def _has_stop_marker_below(self, row: int) -> bool:
      marker_id = self._win._stop_marker_after_id
      if marker_id is None:
        return False
      items = self._win.queue_items
      return 0 <= row < len(items) and items[row].item_id == marker_id

    def sizeHint(self, option, index: QModelIndex) -> QSize:
      row = index.row()
      gid, is_first, is_last, _r0, _r1 = self._merge_pos_info(row)
      _, _, _, _, h = self._row_metrics()
      if gid is not None:
        if is_first:
          h += self.MERGE_PAD_H
        if is_last:
          h += self.MERGE_PAD_H
      if self._has_stop_marker_below(row):
        h += self.STOP_MARKER_H
      return QSize(max(120, option.rect.width()), h)

    def paint(self, painter: QPainter, option, index: QModelIndex):
      row = index.row()
      if not (0 <= row < len(self._win.queue_items)):
        return
      if not painter.isActive():
        return
      item = self._win.queue_items[row]
      painter.save()
      try:
        rect = option.rect
        is_selected = bool(option.state & QStyle.StateFlag.State_Selected)
        gid, is_first, is_last, r0, r1 = self._merge_pos_info(row)

        has_stop = self._has_stop_marker_below(row)
        stop_pad = self.STOP_MARKER_H if has_stop else 0
        top_pad = self.MERGE_PAD_H if (gid is not None and is_first) else 0
        bot_pad = self.MERGE_PAD_H if (gid is not None and is_last) else 0
        card_rect = QRect(
            rect.left(),
            rect.top() + top_pad,
            rect.width(),
            max(16, rect.height() - top_pad - bot_pad - stop_pad),
        )

        # 1. 背景填色（上下合併邊界留白 + 雙列卡片交替底色／選取藍底）
        painter.fillRect(rect, QColor("#ffffff"))
        if is_selected:
          painter.fillRect(card_rect, QColor("#0078d7"))
        else:
          painter.fillRect(card_rect, QColor(QUEUE_ROW_BG[row % 2]))

        # 2. 合併群組幾何計算（右側大括號預留區）
        stroke_hex = badge_bg_hex = badge_fg_hex = badge_txt = ""
        spine_x = rect.right() - 8
        badge_w = 0
        line_w = 2
        if gid is not None:
          stroke_hex, badge_bg_hex, badge_fg_hex, badge_txt = (
              self._win._get_merge_group_style(gid)
          )
          hl_match = self._win._drag_highlight_gid == gid
          line_w = 3 if hl_match else 2
          _, _, badge_w, _, spine_x, _ = self.badge_geometry(
              rect.left(), rect.right(), badge_txt
          )

        right_text_margin = (badge_w + 8) if gid is not None else 6
        text_left = card_rect.left() + 6
        text_width = max(24, card_rect.width() - 6 - right_text_margin)

        # 3. 第一行：狀態前綴 + 檔名
        _, name_fg_hex, info_fg_hex = QUEUE_STATUS_STYLE.get(
            item.status, ("", "", "#666666")
        )
        name_font, info_font, name_h, _info_h, _base_h = self._row_metrics()
        painter.setFont(name_font)
        if is_selected:
          name_color = QColor("#ffffff")
        elif name_fg_hex:
          name_color = QColor(name_fg_hex)
        else:
          name_color = QColor("#111111")
        painter.setPen(name_color)
        name_rect = QRect(
            text_left, card_rect.top() + 1, text_width, name_h
        )
        raw_name = self._win._format_queue_name_row(item.status, item.display_name)
        assert self._name_fm is not None
        elided_name = self._name_fm.elidedText(
            raw_name, Qt.TextElideMode.ElideMiddle, text_width
        )
        painter.drawText(
            name_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            elided_name,
        )

        # 4. 第二行：處理中畫內嵌進度條；其餘狀態畫檔案資訊文字
        info_rect = QRect(
            text_left,
            card_rect.top() + 1 + name_h,
            text_width,
            max(14, card_rect.height() - name_h - 2),
        )
        if item.status == "processing":
          bar_w = max(48, card_rect.width() - 8 - (right_text_margin if gid is not None else 0))
          bar_rect = QRect(
              card_rect.left() + 4,
              info_rect.top(),
              bar_w,
              max(14, info_rect.height()),
          )
          painter.fillRect(bar_rect, QColor("#e6e6e6"))
          inner_bar = bar_rect.adjusted(1, 1, -1, -1)
          if item.progress_pct < 0.0:
            seg_w = max(18, int(inner_bar.width() * 0.32))
            x0 = int((inner_bar.width() + seg_w) * self._init_anim_phase) - seg_w
            sx0 = max(inner_bar.left(), inner_bar.left() + x0)
            sx1 = min(inner_bar.right() + 1, inner_bar.left() + x0 + seg_w)
            if sx1 > sx0:
              painter.fillRect(
                  QRect(sx0, inner_bar.top(), sx1 - sx0, inner_bar.height()),
                  QColor("#8ec5fc"),
              )
            bar_text = self._win.t("prog_initializing")
          else:
            pct = max(0.0, min(100.0, float(item.progress_pct)))
            fill_w = int(round(inner_bar.width() * (pct / 100.0)))
            if pct > 0.0 and fill_w < 2:
              fill_w = 2
            if fill_w > 0:
              painter.fillRect(
                  QRect(
                      inner_bar.left(),
                      inner_bar.top(),
                      min(inner_bar.width(), fill_w),
                      inner_bar.height(),
                  ),
                  QColor("#06b025"),
              )
            disp_pct = (
                100
                if pct >= 100.0
                else (min(99, max(1, int(pct))) if pct > 0.0 else 0)
            )
            if item.progress_fps is None:
              fps_txt = "-- FPS"
            else:
              fv = max(0.0, float(item.progress_fps))
              cur_s = f"{fv:.2f}" if fv < 0.1 else f"{fv:.1f}"
              if item.progress_avg_fps is not None:
                afv = max(0.0, float(item.progress_avg_fps))
                avg_s = f"{afv:.2f}" if afv < 0.1 else f"{afv:.1f}"
                avg_lbl = self._win.t("prog_avg_fps_short")
                fps_txt = f"{cur_s} / {avg_lbl}{avg_s} FPS"
              else:
                fps_txt = f"{cur_s} FPS"
            bar_text = f"{disp_pct}% | {fps_txt}"
          painter.setPen(QColor("#bcbcbc"))
          painter.drawRect(bar_rect.adjusted(0, 0, -1, -1))
          assert self._prog_font is not None and self._prog_fm is not None
          painter.setFont(self._prog_font)
          painter.setPen(QColor("#111111"))
          elided_bar = self._prog_fm.elidedText(
              bar_text, Qt.TextElideMode.ElideRight, max(24, bar_rect.width() - 6)
          )
          painter.drawText(bar_rect, Qt.AlignmentFlag.AlignCenter, elided_bar)
        else:
          painter.setFont(info_font)
          painter.setPen(QColor("#e8f2fc" if is_selected else info_fg_hex))
          assert self._info_fm is not None
          elided_info = self._info_fm.elidedText(
              f"  {item.info_text}", Qt.TextElideMode.ElideRight, text_width
          )
          painter.drawText(
              info_rect,
              Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
              elided_info,
          )

        # 5. 繪製合併群組上／下邊界與右側垂直主線（選取藍底上切為高對比白線）
        if gid is not None:
          stroke_color = QColor(stroke_hex)
          badge_bg = QColor(badge_bg_hex)
          badge_fg = QColor(badge_fg_hex)
          left_x = rect.left() + 5

          if is_first:
            top_line_y = rect.top() + self.MERGE_PAD_H // 2
            painter.fillRect(
                QRect(
                    left_x,
                    top_line_y,
                    max(1, spine_x - left_x + 1),
                    card_rect.top() - top_line_y,
                ),
                badge_bg,
            )
            pen = QPen(stroke_color, line_w)
            painter.setPen(pen)
            painter.drawLine(left_x, top_line_y + 4, left_x, top_line_y)
            painter.drawLine(left_x, top_line_y, spine_x, top_line_y)
            painter.drawLine(spine_x, top_line_y, spine_x, card_rect.top())

          if is_last:
            bot_line_y = card_rect.bottom() + 1 + self.MERGE_PAD_H // 2
            painter.fillRect(
                QRect(
                    left_x,
                    card_rect.bottom() + 1,
                    max(1, spine_x - left_x + 1),
                    max(0, bot_line_y - (card_rect.bottom() + 1)),
                ),
                badge_bg,
            )
            pen = QPen(stroke_color, line_w)
            painter.setPen(pen)
            painter.drawLine(left_x, bot_line_y - 4, left_x, bot_line_y)
            painter.drawLine(left_x, bot_line_y, spine_x, bot_line_y)
            painter.drawLine(spine_x, card_rect.bottom() + 1, spine_x, bot_line_y)

          # 右側主線貫穿卡片區（「合併」膠囊標籤由 QueueListView.paintEvent 跨列垂直置中疊繪）
          spine_color = (
              QColor(MERGE_SPINE_SELECTED_COLOR) if is_selected else stroke_color
          )
          painter.setPen(QPen(spine_color, line_w))
          painter.drawLine(spine_x, card_rect.top(), spine_x, card_rect.bottom() + 1)
          if not is_last and stop_pad > 0:
            painter.setPen(QPen(stroke_color, line_w))
            painter.drawLine(spine_x, card_rect.bottom() + 1, spine_x, rect.bottom() + 1)

        # 6. 繪製「目前轉檔後中斷」分隔線（置於本列最底端專屬緩衝帶，不遮擋卡片與合併框線）
        if stop_pad > 0:
          stop_rect = QRect(
              rect.left(),
              rect.bottom() + 1 - stop_pad,
              rect.width(),
              stop_pad,
          )
          painter.fillRect(stop_rect, QColor("#fff5f5"))
          cy = stop_rect.top() + stop_rect.height() // 2
          stop_txt = self._win.t("queue_stop_divider")
          assert self._badge_font is not None and self._badge_fm is not None
          pill_w = min(
              max(64, stop_rect.width() - 16),
              self._badge_fm.horizontalAdvance(stop_txt) + 14,
          )
          pill_h = min(stop_pad - 4, max(16, self._badge_h))
          pill_x = stop_rect.left() + max(4, (stop_rect.width() - pill_w) // 2)
          pill_y = cy - pill_h // 2
          pill_rect = QRect(pill_x, pill_y, pill_w, pill_h)
          line_pen = QPen(QColor("#d32f2f"), 2, Qt.PenStyle.DashLine)
          painter.setPen(line_pen)
          if pill_rect.left() > stop_rect.left() + 6:
            painter.drawLine(stop_rect.left() + 4, cy, pill_rect.left() - 4, cy)
          if pill_rect.right() < stop_rect.right() - 6:
            painter.drawLine(pill_rect.right() + 4, cy, stop_rect.right() - 4, cy)
          painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
          is_dragging_stop = bool(
              hasattr(self._win, "queue_view")
              and self._win.queue_view._stop_drag_active
          )
          painter.setBrush(QColor("#fff0f0" if is_dragging_stop else "#fdeaea"))
          painter.setPen(QPen(QColor("#e57373" if is_dragging_stop else "#d32f2f"), 1))
          painter.drawRoundedRect(
              QRectF(pill_rect).adjusted(0.5, 0.5, -0.5, -0.5), 3.0, 3.0
          )
          painter.setFont(self._badge_font)
          painter.setPen(QColor("#c62828" if is_dragging_stop else "#b71c1c"))
          painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, stop_txt)
      finally:
        painter.restore()


  class QueueListView(QListView):
    """自訂待轉檔清單視圖：原生虛擬捲動、拖拉排序、拖入／移出合併群組、框選與外部檔案拖放"""

    def __init__(self, window: "WebPConverterQtWindow", parent: QWidget | None = None):
      super().__init__(parent)
      self._win = window
      self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
      self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
      self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
      self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
      self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
      self.setMouseTracking(True)
      self.setAcceptDrops(True)
      self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
      self.customContextMenuRequested.connect(self._win._on_queue_context_menu)

      # 內部拖拉排序狀態
      self._drag_pending = False
      self._drag_active = False
      self._drag_blocked = False
      self._drag_was_selected = False
      self._drag_clicked_row: int | None = None
      self._drag_start_pos = QPoint()
      self._drag_last_pos = QPoint()
      self._drag_moving_ids: list[int] = []
      self._drag_had_locked = False
      self._drag_target_slot: int | None = None
      self._drag_target_gid: int | None = None
      self._drag_action: str = "normal"
      self._drag_insert_above_stop: bool = False
      self._drop_line_y: int | None = None
      self._drop_line_color = QColor("#0078d7")
      self._drop_line_h = 2
      self._stop_drag_pending = False
      self._stop_drag_active = False
      self._stop_drag_target_slot: int | None = None
      self._stop_hovering = False

      # 合併群組標籤實際繪製區域快取（供點擊／雙擊精準命中）
      self._merge_badge_rects: dict[int, QRect] = {}

      # 邊界自動捲動計時器（單次觸發排程，避免滑鼠持續微動不斷重置倒數）
      self._autoscroll_timer = QTimer(self)
      self._autoscroll_timer.setSingleShot(True)
      self._autoscroll_timer.timeout.connect(self._on_autoscroll_tick)
      self._autoscroll_step = 0
      self._autoscroll_delay = 0
      self._autoscroll_dir = 0

    def cancel_drag(self):
      self._autoscroll_timer.stop()
      self._autoscroll_step = 0
      self._autoscroll_delay = 0
      self._autoscroll_dir = 0
      self._drag_pending = False
      self._drag_active = False
      self._drag_blocked = False
      self._drag_was_selected = False
      self._drag_clicked_row = None
      self._drag_moving_ids = []
      self._drag_had_locked = False
      self._drag_target_slot = None
      self._drag_target_gid = None
      self._drag_action = "normal"
      self._drag_insert_above_stop = False
      self._drop_line_y = None
      self._stop_drag_pending = False
      self._stop_drag_active = False
      self._stop_drag_target_slot = None
      self._stop_hovering = False
      if self._win._drag_highlight_gid is not None:
        self._win._drag_highlight_gid = None
        self._win._drag_highlight_valid = True
      self.unsetCursor()
      self.viewport().update()

    def _hit_stop_divider(self, pos: QPoint) -> bool:
      if self._win._stop_marker_after_id is None:
        return False
      idx = self.indexAt(pos)
      if not idx.isValid():
        return False
      row = idx.row()
      if not self._win.queue_delegate._has_stop_marker_below(row):
        return False
      vrect = self.visualRect(idx)
      return pos.y() > vrect.bottom() - QueueItemDelegate.STOP_MARKER_H

    def _hit_merge_border_or_badge(self, pos: QPoint) -> int | None:
      if self._hit_stop_divider(pos):
        return None
      for gid, brect in self._merge_badge_rects.items():
        if gid in self._win.merge_groups and brect.contains(pos):
          return gid
      idx = self.indexAt(pos)
      if not idx.isValid():
        return None
      row = idx.row()
      if not (0 <= row < len(self._win.queue_items)):
        return None
      iid = self._win.queue_items[row].item_id
      gid = self._win._find_merge_group_for_item_id(iid)
      if gid is None or gid not in self._win.merge_groups:
        return None
      vrect = self.visualRect(idx)
      stop_pad = (
          QueueItemDelegate.STOP_MARKER_H
          if self._win.queue_delegate._has_stop_marker_below(row)
          else 0
      )
      eff_bot = vrect.bottom() - stop_pad
      indices = self._win._get_merge_group_row_indices(gid)
      if not indices:
        return None
      if row == indices[0] and pos.y() < vrect.top() + QueueItemDelegate.MERGE_PAD_H:
        return gid
      if row == indices[-1] and pos.y() > eff_bot - QueueItemDelegate.MERGE_PAD_H:
        return gid
      if pos.x() >= vrect.right() - 48:
        return gid
      return None

    def _resolve_drag_target(self, pos: QPoint) -> tuple[int, int | None, str, int | None]:
      n = len(self._win.queue_items)
      if n == 0:
        return 0, None, "normal", None
      vp_h = self.viewport().height()
      moving_set = set(self._drag_moving_ids)
      min_slot = self._win._get_min_drop_slot(moving_set)
      y = pos.y()

      # 找出對應列與原始槽位
      clamped_y = max(0, min(max(0, vp_h - 1), y))
      hit_idx = self.indexAt(QPoint(max(4, min(self.viewport().width() - 4, pos.x())), clamped_y))
      if hit_idx.isValid():
        r = hit_idx.row()
        vr = self.visualRect(hit_idx)
        sp_r = (
            QueueItemDelegate.STOP_MARKER_H
            if self._win.queue_delegate._has_stop_marker_below(r)
            else 0
        )
        mid_y = (vr.top() + (vr.bottom() - sp_r)) / 2.0
        raw_slot = r if y < mid_y else (r + 1)
      else:
        raw_slot = 0 if y <= 0 else n
      target_slot = max(min_slot, min(n, raw_slot))

      stop_id = self._win._stop_marker_after_id
      stop_row = (
          self._win._find_queue_index_by_id(stop_id)
          if stop_id is not None
          else None
      )
      insert_above_stop = False
      if stop_row is not None and target_slot == stop_row + 1:
        vr_stop = self.visualRect(self.model().index(stop_row, 0))
        if vr_stop.isValid() and vr_stop.height() > 0:
          stop_mid_y = vr_stop.bottom() - (QueueItemDelegate.STOP_MARKER_H / 2.0)
          insert_above_stop = y < stop_mid_y
      self._drag_insert_above_stop = insert_above_stop

      def _slot_to_line_y(slot: int, inside_gid: int | None = None) -> int:
        if n <= 0:
          return 1
        if (
            inside_gid is None
            and insert_above_stop
            and stop_row is not None
            and slot == stop_row + 1
        ):
          vr_st = self.visualRect(self.model().index(stop_row, 0))
          if vr_st.isValid() and vr_st.height() > 0:
            return vr_st.bottom() - QueueItemDelegate.STOP_MARKER_H + 1
        if slot < n:
          vr_s = self.visualRect(self.model().index(slot, 0))
          if vr_s.isValid() and vr_s.height() > 0:
            if inside_gid is not None:
              indices_g = self._win._get_merge_group_row_indices(inside_gid)
              if indices_g and slot == indices_g[0]:
                return vr_s.top() + QueueItemDelegate.MERGE_PAD_H
            return vr_s.top()
        if slot > 0:
          vr_p = self.visualRect(self.model().index(slot - 1, 0))
          if vr_p.isValid() and vr_p.height() > 0:
            sp_p = (
                QueueItemDelegate.STOP_MARKER_H
                if self._win.queue_delegate._has_stop_marker_below(slot - 1)
                else 0
            )
            if inside_gid is not None:
              indices_g = self._win._get_merge_group_row_indices(inside_gid)
              if indices_g and slot - 1 == indices_g[-1]:
                return vr_p.bottom() - sp_p - QueueItemDelegate.MERGE_PAD_H
            return vr_p.bottom() + 1
        return 1 if y < vp_h // 2 else max(1, vp_h - 2)

      if self._win.is_running or not self._win.merge_groups:
        target_slot = self._win._snap_drop_slot_around_merge_groups(
            target_slot, moving_set
        )
        return target_slot, None, "normal", _slot_to_line_y(target_slot)

      # 判斷游標是否落於任一合併群組內側（介於上下邊界橫線中線之間）
      for gid, grp in self._win.merge_groups.items():
        g_indices = self._win._get_merge_group_row_indices(gid)
        if not g_indices:
          continue
        vr0 = self.visualRect(self.model().index(g_indices[0], 0))
        vr1 = self.visualRect(self.model().index(g_indices[-1], 0))
        sp_last = (
            QueueItemDelegate.STOP_MARKER_H
            if self._win.queue_delegate._has_stop_marker_below(g_indices[-1])
            else 0
        )
        top_mid = (vr0.top() + QueueItemDelegate.MERGE_PAD_H // 2) if vr0.isValid() else -10000
        bot_mid = (vr1.bottom() - sp_last - QueueItemDelegate.MERGE_PAD_H // 2) if vr1.isValid() else vp_h + 10000
        if not (top_mid <= y <= bot_mid):
          continue
        a0, a1 = g_indices[0], g_indices[-1]
        if min_slot > a1 + 1:
          continue
        inner_slot = max(min_slot, max(a0, min(a1 + 1, raw_slot)))
        g_set = set(grp["item_ids"])
        if moving_set and moving_set.issubset(g_set):
          act = "normal" if moving_set == g_set else "reorder_in_group"
          return inner_slot, gid, act, _slot_to_line_y(inner_slot, inside_gid=gid)
        ok, _ = self._win._can_add_items_to_merge_group(gid, self._drag_moving_ids)
        act = "add_to_group" if ok else "invalid_group_add"
        return inner_slot, gid, act, _slot_to_line_y(inner_slot, inside_gid=gid)

      # 游標在所有合併群組外側
      src_gids = {
          gid
          for iid in self._drag_moving_ids
          for gid in (self._win._find_merge_group_for_item_id(iid),)
          if gid is not None
      }
      if len(src_gids) == 1:
        sg = next(iter(src_gids))
        if moving_set == set(self._win.merge_groups[sg]["item_ids"]):
          return target_slot, sg, "normal", _slot_to_line_y(target_slot)
      if src_gids:
        return target_slot, None, "remove_from_group", _slot_to_line_y(target_slot)
      return target_slot, None, "normal", _slot_to_line_y(target_slot)

    def _update_drag_visual(self, pos: QPoint):
      slot, gid, action, line_y = self._resolve_drag_target(pos)
      self._drag_target_slot = slot
      self._drag_target_gid = gid
      self._drag_action = action
      new_hl = gid if action in ("add_to_group", "invalid_group_add") else None
      new_valid = action != "invalid_group_add"
      self._win._drag_highlight_gid = new_hl
      self._win._drag_highlight_valid = new_valid

      if action == "invalid_group_add":
        self._drop_line_color = QColor("#c62828")
        self._drop_line_h = 3
        self.setCursor(Qt.CursorShape.ForbiddenCursor)
      elif action == "add_to_group":
        self._drop_line_color = QColor("#0f8a2c")
        self._drop_line_h = 3
        self.setCursor(Qt.CursorShape.SizeVerCursor)
      elif action == "remove_from_group":
        self._drop_line_color = QColor("#d96b1f")
        self._drop_line_h = 2
        self.setCursor(Qt.CursorShape.SizeVerCursor)
      else:
        self._drop_line_color = QColor("#0078d7")
        self._drop_line_h = 2
        self.setCursor(Qt.CursorShape.SizeVerCursor)

      self._drop_line_y = line_y
      self.viewport().update()

    def _resolve_stop_divider_drag_target(
        self, pos: QPoint
    ) -> tuple[int, int | None]:
      """計算中斷 (Stop) 分隔線拖拉目標槽位（不可切分合併群組：拖拉遇合併序列自動越過整組）"""
      n = len(self._win.queue_items)
      if n <= 0:
        return 1, None
      vp_h = self.viewport().height()
      min_slot = self._win._get_min_stop_marker_slot()
      y = pos.y()
      clamped_y = max(0, min(max(0, vp_h - 1), y))
      hit_idx = self.indexAt(
          QPoint(max(4, min(self.viewport().width() - 4, pos.x())), clamped_y)
      )
      if hit_idx.isValid():
        r = hit_idx.row()
        vr = self.visualRect(hit_idx)
        sp_r = (
            QueueItemDelegate.STOP_MARKER_H
            if self._win.queue_delegate._has_stop_marker_below(r)
            else 0
        )
        card_bot = vr.bottom() - sp_r
        if y > card_bot:
          raw_slot = r + 1
        else:
          mid_y = (vr.top() + card_bot) / 2.0
          raw_slot = r if y < mid_y else (r + 1)
      else:
        raw_slot = min_slot if y <= 0 else n

      target_slot = max(min_slot, min(n, raw_slot))

      def _group_mid_y(g_start: int, g_end: int) -> float | None:
        m = self.model()
        if m is None:
          return None
        vr0 = self.visualRect(m.index(g_start, 0))
        vr1 = self.visualRect(m.index(g_end, 0))
        if not vr0.isValid() or not vr1.isValid():
          return None
        sp_end = (
            QueueItemDelegate.STOP_MARKER_H
            if self._win.queue_delegate._has_stop_marker_below(g_end)
            else 0
        )
        return (vr0.top() + (vr1.bottom() - sp_end)) / 2.0

      target_slot = self._win._snap_stop_slot_around_merge_groups(
          target_slot,
          min_slot=min_slot,
          cursor_y=float(y),
          group_mid_y_fn=_group_mid_y,
      )

      line_y: int | None = None
      m = self.model()
      if m is not None:
        if target_slot < n:
          vr_s = self.visualRect(m.index(target_slot, 0))
          if vr_s.isValid() and vr_s.height() > 0:
            line_y = vr_s.top()
        if line_y is None and target_slot > 0:
          vr_p = self.visualRect(m.index(target_slot - 1, 0))
          if vr_p.isValid() and vr_p.height() > 0:
            sp_p = (
                QueueItemDelegate.STOP_MARKER_H
                if self._win.queue_delegate._has_stop_marker_below(target_slot - 1)
                else 0
            )
            line_y = vr_p.bottom() - sp_p + 1
      if line_y is None:
        line_y = 1 if y < vp_h // 2 else max(1, vp_h - 3)
      return target_slot, line_y

    def _update_stop_drag_visual(self, pos: QPoint):
      slot, line_y = self._resolve_stop_divider_drag_target(pos)
      self._stop_drag_target_slot = slot
      self._drop_line_color = QColor("#d32f2f")
      self._drop_line_h = 3
      self._drop_line_y = line_y
      self.setCursor(Qt.CursorShape.SizeVerCursor)
      self.viewport().update()

    def _on_autoscroll_tick(self):
      self._autoscroll_delay = 0
      self._autoscroll_dir = 0
      if not self._drag_active and not self._stop_drag_active:
        self._autoscroll_step = 0
        return
      step, delay_ms = compute_drag_autoscroll(
          self._drag_last_pos.y(), self.viewport().height()
      )
      if step == 0:
        self._autoscroll_step = 0
        return
      sb = self.verticalScrollBar()
      can_scroll = sb is not None and (
          (step < 0 and sb.value() > sb.minimum())
          or (step > 0 and sb.value() < sb.maximum())
      )
      if can_scroll and sb is not None:
        sb.setValue(sb.value() + step * 14)
        if self._stop_drag_active:
          self._update_stop_drag_visual(self._drag_last_pos)
        else:
          self._update_drag_visual(self._drag_last_pos)
        self._autoscroll_step = step
        self._autoscroll_delay = delay_ms
        self._autoscroll_dir = -1 if step < 0 else 1
        self._autoscroll_timer.start(delay_ms)
      else:
        self._autoscroll_step = 0

    def mousePressEvent(self, event):
      if event.button() != Qt.MouseButton.LeftButton:
        super().mousePressEvent(event)
        return

      self.setFocus()
      pos = _event_pos(event)
      gpos = _event_global_pos(event)
      mods = event.modifiers()
      ctrl = bool(mods & Qt.KeyboardModifier.ControlModifier)
      shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)

      # 0. 點擊中斷 (Stop) 分隔線本體：啟動中斷線上下拖拉（拖拉遇合併群自動越過整組）
      if self._hit_stop_divider(pos):
        self._win._cancel_marquee_selection(restore_prev=False)
        self.cancel_drag()
        self._stop_drag_pending = True
        self._stop_drag_active = False
        self._drag_start_pos = pos
        self._drag_last_pos = pos
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        event.accept()
        return

      # 1. 點擊合併群組邊界或右側標籤：直接全選該群組並準備整組拖拉
      hit_gid = self._hit_merge_border_or_badge(pos)
      if hit_gid is not None and not ctrl and not shift:
        self._win._cancel_marquee_selection(restore_prev=False)
        self.cancel_drag()
        self._win._select_merge_group_items(hit_gid)
        self._drag_pending = True
        self._drag_start_pos = pos
        self._drag_last_pos = pos
        event.accept()
        return

      idx = self.indexAt(pos)
      # 2. 點擊清單空白處：取消選取（無 Ctrl 時）並啟動跨頁框選
      if not idx.isValid():
        self._win._cancel_marquee_selection(restore_prev=False)
        self.cancel_drag()
        orig_sel = set(self._win._get_selected_file_indices())
        if not ctrl:
          self._win._clear_queue_selection(stop_preview=True)
        if self._win.queue_items:
          self._win._begin_marquee_pending(
              gpos,
              ctrl_held=ctrl,
              started_in_listbox=True,
              orig_selected=orig_sel,
          )
        event.accept()
        return

      row = idx.row()
      selected_rows = set(self._win._get_selected_file_indices())

      # 3. Shift / Ctrl+Shift 區間選取
      if shift:
        self._win._cancel_marquee_selection(restore_prev=False)
        self.cancel_drag()
        anchor = self._win._selection_anchor_row
        if anchor is None or not (0 <= anchor < len(self._win.queue_items)):
          anchor = row
        lo, hi = min(anchor, row), max(anchor, row)
        range_set = set(range(lo, hi + 1))
        new_sel = (selected_rows | range_set) if ctrl else range_set
        self._win._select_rows(
            sorted(new_sel),
            active_row=row,
            anchor_row=anchor,
            sync_preview=True,
        )
        event.accept()
        return

      # 4. Ctrl 點擊：立即切換單筆選取；若按住拖曳則進入 Ctrl 反相跨頁框選
      if ctrl:
        orig_sel = set(selected_rows)
        self._win._cancel_marquee_selection(restore_prev=False)
        self.cancel_drag()
        if row in selected_rows:
          selected_rows.remove(row)
        else:
          selected_rows.add(row)
        self._win._select_rows(
            sorted(selected_rows),
            active_row=row,
            anchor_row=row,
            sync_preview=True,
        )
        self._win._begin_marquee_pending(
            gpos,
            ctrl_held=True,
            started_in_listbox=True,
            orig_selected=orig_sel,
        )
        event.accept()
        return

      # 5. 一般左鍵點選檔案列：若已選取則保留多選以便整批拖拉排序；未選取則單選後準備拖拉
      self._win._cancel_marquee_selection(restore_prev=False)
      was_selected = row in selected_rows
      if not was_selected:
        self._win._select_rows(
            [row], active_row=row, anchor_row=row, sync_preview=True
        )
      self._drag_pending = True
      self._drag_active = False
      self._drag_blocked = False
      self._drag_was_selected = was_selected
      self._drag_clicked_row = row
      self._drag_start_pos = pos
      self._drag_last_pos = pos
      event.accept()

    def leaveEvent(self, event):
      if self._stop_hovering and not self._stop_drag_pending and not self._drag_pending:
        self._stop_hovering = False
        self.unsetCursor()
      super().leaveEvent(event)

    def mouseMoveEvent(self, event):
      pos = _event_pos(event)
      self._drag_last_pos = pos

      if self._stop_drag_pending:
        if not self._stop_drag_active:
          if abs(pos.y() - self._drag_start_pos.y()) < 4:
            event.accept()
            return
          self._stop_drag_active = True
        self._update_stop_drag_visual(pos)
        step, delay_ms = compute_drag_autoscroll(pos.y(), self.viewport().height())
        if step == 0:
          self._autoscroll_timer.stop()
          self._autoscroll_step = 0
          self._autoscroll_delay = 0
          self._autoscroll_dir = 0
        else:
          step_dir = -1 if step < 0 else 1
          self._autoscroll_step = step
          if (
              not self._autoscroll_timer.isActive()
              or step_dir != self._autoscroll_dir
              or delay_ms < self._autoscroll_delay
          ):
            self._autoscroll_timer.stop()
            self._autoscroll_delay = delay_ms
            self._autoscroll_dir = step_dir
            self._autoscroll_timer.start(delay_ms)
        event.accept()
        return

      if self._drag_pending:
        if not self._drag_active and not self._drag_blocked:
          if abs(pos.y() - self._drag_start_pos.y()) < 6:
            event.accept()
            return
          sel_rows = self._win._get_selected_file_indices()
          movable_ids = [
              self._win.queue_items[r].item_id
              for r in sel_rows
              if self._win._is_queue_item_movable(r)
          ]
          if not movable_ids:
            self._drag_blocked = True
            self.setCursor(Qt.CursorShape.ForbiddenCursor)
            event.accept()
            return
          self._drag_active = True
          self._drag_moving_ids = movable_ids
          self._drag_had_locked = len(movable_ids) < len(sel_rows)

        if self._drag_blocked:
          event.accept()
          return

        if self._drag_active:
          self._update_drag_visual(pos)
          step, delay_ms = compute_drag_autoscroll(pos.y(), self.viewport().height())
          if step == 0:
            self._autoscroll_timer.stop()
            self._autoscroll_step = 0
            self._autoscroll_delay = 0
            self._autoscroll_dir = 0
          else:
            step_dir = -1 if step < 0 else 1
            self._autoscroll_step = step
            if (
                not self._autoscroll_timer.isActive()
                or step_dir != self._autoscroll_dir
                or delay_ms < self._autoscroll_delay
            ):
              self._autoscroll_timer.stop()
              self._autoscroll_delay = delay_ms
              self._autoscroll_dir = step_dir
              self._autoscroll_timer.start(delay_ms)
          event.accept()
          return

      if not self._drag_pending and not self._stop_drag_pending:
        on_stop = self._hit_stop_divider(pos)
        if on_stop != self._stop_hovering:
          self._stop_hovering = on_stop
          if on_stop:
            self.setCursor(Qt.CursorShape.SizeVerCursor)
          else:
            self.unsetCursor()

      super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
      if event.button() == Qt.MouseButton.LeftButton:
        if self._stop_drag_pending or self._stop_drag_active:
          was_active = self._stop_drag_active
          target_slot = self._stop_drag_target_slot
          self.cancel_drag()
          if was_active and target_slot is not None:
            self._win._move_stop_marker_to_slot(target_slot)
          event.accept()
          return
        if self._drag_pending or self._drag_active:
          was_active = self._drag_active
          was_blocked = self._drag_blocked
          was_selected = self._drag_was_selected
          clicked_row = self._drag_clicked_row
          moving_ids = list(self._drag_moving_ids)
          target_slot = self._drag_target_slot
          target_gid = self._drag_target_gid
          action = self._drag_action
          insert_above_stop = self._drag_insert_above_stop
          had_locked = self._drag_had_locked
          self.cancel_drag()

          if was_active:
            if action == "invalid_group_add":
              grp_res = (
                  self._win._get_merge_group_resolution(target_gid)
                  if target_gid is not None
                  else None
              )
              w, h = grp_res if grp_res is not None else (0, 0)
              self._win.log(self._win.t("log_merge_drag_incompatible", w=w, h=h))
            elif target_slot is not None:
              self._win._commit_queue_reorder(
                  moving_ids,
                  target_slot,
                  had_locked=had_locked,
                  drag_action=action,
                  target_gid=target_gid,
                  insert_above_stop=insert_above_stop,
              )
          elif was_blocked:
            self._win.log(self._win.t("log_cannot_drag_locked"))
          elif (
              was_selected
              and clicked_row is not None
              and 0 <= clicked_row < len(self._win.queue_items)
          ):
            self._win._select_rows([clicked_row], active_row=clicked_row, sync_preview=True)
          event.accept()
          return
      super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
      if event.button() == Qt.MouseButton.LeftButton:
        pos = _event_pos(event)
        if self._hit_stop_divider(pos):
          self.cancel_drag()
          if self._win.is_running and not self._win.stop_event.is_set():
            self._win.stop_conversion(global_pos=_event_global_pos(event))
          event.accept()
          return
        gid = self._hit_merge_border_or_badge(pos)
        if gid is not None and not self._win.is_running:
          self.cancel_drag()
          self._win._select_merge_group_items(gid)
          self._win.edit_merge_group(gid)
          event.accept()
          return
      super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
      key = event.key()
      if key == Qt.Key.Key_Delete:
        self._win.remove_selected_from_queue()
        event.accept()
        return
      if key == Qt.Key.Key_Escape:
        if self._win._marquee_active or self._win._marquee_pending:
          self._win._cancel_marquee_selection(restore_prev=True)
          event.accept()
          return
        if (
            self._drag_active
            or self._drag_pending
            or self._stop_drag_active
            or self._stop_drag_pending
        ):
          self.cancel_drag()
          event.accept()
          return
      super().keyPressEvent(event)

    def scrollContentsBy(self, dx: int, dy: int):
      super().scrollContentsBy(dx, dy)
      if self._win.merge_groups:
        self.viewport().update()
      if (
          self._win._marquee_active
          and not self._win._in_marquee_autoscroll
          and not self._win._in_marquee_update
      ):
        self._win._on_marquee_scrolled()

    def _draw_merge_group_badges(self, painter: QPainter):
      """於視口層級跨列繪製「合併」膠囊標籤，確保偶數列與長群組捲動時皆精準垂直置中"""
      self._merge_badge_rects.clear()
      if not self._win.merge_groups or not self._win.queue_items:
        return
      vp = self.viewport().rect()
      vp_h = vp.height()
      if vp.width() <= 24 or vp_h <= 12:
        return

      model = self.model()
      if model is None:
        return

      pad_h = QueueItemDelegate.MERGE_PAD_H
      half_pad = pad_h // 2

      painter.save()
      try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for gid in self._win.merge_groups:
          indices = self._win._get_merge_group_row_indices(gid)
          if not indices:
            continue
          vr_first = self.visualRect(model.index(indices[0], 0))
          vr_last = self.visualRect(model.index(indices[-1], 0))
          if not vr_first.isValid() or not vr_last.isValid():
            continue

          sp_last = (
              QueueItemDelegate.STOP_MARKER_H
              if self._win.queue_delegate._has_stop_marker_below(indices[-1])
              else 0
          )
          group_top_y = vr_first.top() + half_pad
          group_bot_y = vr_last.bottom() + 1 - sp_last - half_pad
          if group_bot_y < 0 or group_top_y > vp_h:
            continue

          vis_y0 = max(0, group_top_y)
          vis_y1 = min(vp_h, group_bot_y)
          if vis_y1 - vis_y0 < 12:
            continue

          stroke_hex, badge_bg_hex, badge_fg_hex, badge_txt = (
              self._win._get_merge_group_style(gid)
          )
          hl_match = self._win._drag_highlight_gid == gid
          box_w = 2 if hl_match else 1
          badge_x0, _badge_x1, eff_badge_w, badge_h, _spine_x, bfont = (
              self._win.queue_delegate.badge_geometry(
                  vp.left(), vp.right(), badge_txt
              )
          )

          spine_y0 = max(0, vr_first.top() + pad_h)
          spine_y1 = min(vp_h, vr_last.bottom() + 1 - sp_last - pad_h)
          y_mid = (vis_y0 + vis_y1) / 2.0
          by = int(round(y_mid - badge_h / 2.0))
          if spine_y1 - spine_y0 >= badge_h + 2:
            by = max(spine_y0 + 1, min(spine_y1 - badge_h - 1, by))
          else:
            by = max(1, min(max(1, vp_h - badge_h - 1), by))

          b_rect = QRect(badge_x0, by, eff_badge_w, badge_h)
          self._merge_badge_rects[gid] = b_rect

          painter.setBrush(QColor(badge_bg_hex))
          painter.setPen(QPen(QColor(stroke_hex), box_w))
          painter.drawRoundedRect(
              QRectF(b_rect).adjusted(0.5, 0.5, -0.5, -0.5), 3.0, 3.0
          )
          painter.setFont(bfont)
          painter.setPen(QColor(badge_fg_hex))
          painter.drawText(b_rect, Qt.AlignmentFlag.AlignCenter, badge_txt)
      finally:
        painter.restore()

    def paintEvent(self, event):
      super().paintEvent(event)
      need_badges = bool(self._win.merge_groups)
      need_drop_line = (
          (self._drag_active or self._stop_drag_active)
          and self._drop_line_y is not None
      )
      if not need_badges and not need_drop_line:
        self._merge_badge_rects.clear()
        return
      painter = QPainter(self.viewport())
      if not painter.isActive():
        return
      try:
        if need_badges:
          self._draw_merge_group_badges(painter)
        else:
          self._merge_badge_rects.clear()
        if need_drop_line and self._drop_line_y is not None:
          y = max(
              0,
              min(
                  self.viewport().height() - self._drop_line_h,
                  self._drop_line_y,
              ),
          )
          painter.fillRect(
              QRect(2, y, max(4, self.viewport().width() - 4), self._drop_line_h),
              self._drop_line_color,
          )
      finally:
        painter.end()

    def dragEnterEvent(self, event):
      if event.mimeData().hasUrls():
        event.acceptProposedAction()
      else:
        event.ignore()

    def dragMoveEvent(self, event):
      if event.mimeData().hasUrls():
        event.acceptProposedAction()
      else:
        event.ignore()

    def dropEvent(self, event):
      if event.mimeData().hasUrls():
        paths = [
            url.toLocalFile()
            for url in event.mimeData().urls()
            if url.isLocalFile() and url.toLocalFile()
        ]
        if paths:
          self._win.on_files_dropped(paths)
        event.acceptProposedAction()
      else:
        event.ignore()


  class PreferencesDialog(QDialog):
    """偏好設定視窗（刪除原檔偏好、新增檔案排序方式、完成轉檔後通知、轉檔時顯示內部參數）"""

    def __init__(self, window: "WebPConverterQtWindow"):
      super().__init__(window)
      self._win = window
      self.setWindowTitle(window.t("dlg_pref_title"))
      self.setModal(True)
      self.setMinimumWidth(390)

      root_lay = QVBoxLayout(self)
      root_lay.setContentsMargins(10, 10, 10, 10)
      root_lay.setSpacing(6)

      grid = QGridLayout()
      grid.setHorizontalSpacing(8)
      grid.setVerticalSpacing(5)
      root_lay.addLayout(grid)

      # 1. 刪除原檔偏好
      self._del_code_to_lbl = {
          "direct": window.t("pref_delete_direct"),
          "recycle_bin": window.t("pref_delete_recycle"),
      }
      grid.addWidget(QLabel(window.t("lbl_pref_delete_mode")), 0, 0)
      self.combo_del = QComboBox()
      for k in DELETE_MODE_KEYS:
        self.combo_del.addItem(self._del_code_to_lbl[k], k)
      cur_del_idx = max(0, self.combo_del.findData(window.delete_mode))
      self.combo_del.setCurrentIndex(cur_del_idx)
      grid.addWidget(self.combo_del, 0, 1)

      lbl_hint = QLabel(window.t("pref_delete_hint"))
      lbl_hint.setStyleSheet("color: #666666;")
      lbl_hint.setFont(QFont(window.ui_font_family, 8))
      lbl_hint.setWordWrap(True)
      grid.addWidget(lbl_hint, 1, 0, 1, 2)

      # 2. 新增檔案排序方式
      self._sort_code_to_lbl = {
          "none": window.t("pref_sort_none"),
          "logical": window.t("pref_sort_logical"),
          "natural": window.t("pref_sort_natural"),
      }
      grid.addWidget(QLabel(window.t("lbl_pref_file_sort")), 2, 0)
      self.combo_sort = QComboBox()
      for k in FILE_SORT_MODE_KEYS:
        self.combo_sort.addItem(self._sort_code_to_lbl[k], k)
      cur_sort_idx = max(0, self.combo_sort.findData(window.file_sort_mode))
      self.combo_sort.setCurrentIndex(cur_sort_idx)
      grid.addWidget(self.combo_sort, 2, 1)

      # 3. 完成轉檔後通知方式
      self._notify_code_to_lbl = {
          "popup": window.t("pref_notify_popup"),
          "log": window.t("pref_notify_log"),
      }
      grid.addWidget(QLabel(window.t("lbl_pref_completion_notify")), 3, 0)
      self.combo_notify = QComboBox()
      for k in COMPLETION_NOTIFY_KEYS:
        self.combo_notify.addItem(self._notify_code_to_lbl[k], k)
      cur_notify_idx = max(
          0, self.combo_notify.findData(window.completion_notify_mode)
      )
      self.combo_notify.setCurrentIndex(cur_notify_idx)
      grid.addWidget(self.combo_notify, 3, 1)
      grid.setColumnStretch(1, 1)

      # 4. 轉檔時顯示內部參數
      self.chk_show_internal = QCheckBox(
          window.t("chk_pref_show_internal_params")
      )
      self.chk_show_internal.setChecked(bool(window.show_internal_params))
      root_lay.addWidget(self.chk_show_internal)

      # 底部按鈕
      btn_row = QHBoxLayout()
      btn_row.addStretch(1)
      btn_ok = QPushButton(window.t("dlg_pref_ok"))
      btn_ok.setDefault(True)
      btn_ok.setMinimumWidth(80)
      btn_ok.clicked.connect(self.accept)
      btn_cancel = QPushButton(window.t("dlg_pref_cancel"))
      btn_cancel.setMinimumWidth(80)
      btn_cancel.clicked.connect(self.reject)
      btn_row.addWidget(btn_ok)
      btn_row.addWidget(btn_cancel)
      root_lay.addLayout(btn_row)

    def get_values(self) -> dict:
      return {
          "delete_mode": str(self.combo_del.currentData() or DEFAULT_DELETE_MODE),
          "delete_label": self.combo_del.currentText(),
          "file_sort_mode": str(
              self.combo_sort.currentData() or DEFAULT_FILE_SORT_MODE
          ),
          "sort_label": self.combo_sort.currentText(),
          "completion_notify_mode": str(
              self.combo_notify.currentData() or DEFAULT_COMPLETION_NOTIFY
          ),
          "notify_label": self.combo_notify.currentText(),
          "show_internal_params": bool(self.chk_show_internal.isChecked()),
      }


  class MergeGroupDialog(QDialog):
    """合併群組設定與檔名衝突即時檢查視窗"""

    def __init__(
        self,
        window: "WebPConverterQtWindow",
        ordered_paths: list[Path],
        ordered_names: list[str],
        resolution: tuple[int, int],
        init_dir: Path,
        init_name: str,
        init_delete_parts: bool,
        other_group_paths: set[Path],
        editing_group_id: int | None = None,
    ):
      super().__init__(window)
      self._win = window
      self._ordered_paths = ordered_paths
      self._init_dir = init_dir
      self._other_group_paths = other_group_paths
      self._editing_group_id = editing_group_id
      self.result_data: dict | None = None

      self._member_mp4_keys = set()
      for p in ordered_paths:
        for cand_p in (p, get_default_output_mp4_path(p)):
          self._member_mp4_keys.add(_norm_path_key(cand_p))
      self._other_group_keys = {_norm_path_key(gp) for gp in other_group_paths}
      self._policy_label = window.combo_conflict.currentText()

      self.setWindowTitle(window.t("dlg_merge_title"))
      self.setModal(True)
      self.setMinimumWidth(500)

      root_lay = QVBoxLayout(self)
      root_lay.setContentsMargins(10, 10, 10, 10)
      root_lay.setSpacing(6)

      lbl_sum = QLabel(
          window.t(
              "dlg_merge_summary",
              count=len(ordered_paths),
              w=resolution[0],
              h=resolution[1],
          )
      )
      sfont = QFont(window.ui_font_family, 9)
      sfont.setBold(True)
      lbl_sum.setFont(sfont)
      root_lay.addWidget(lbl_sum)

      list_w = QListWidget()
      list_w.setMaximumHeight(min(130, max(64, len(ordered_names) * 22 + 8)))
      for seq, nm in enumerate(ordered_names, start=1):
        list_w.addItem(f"{seq}. {nm}")
      root_lay.addWidget(list_w)

      form = QGridLayout()
      form.setHorizontalSpacing(6)
      form.setVerticalSpacing(4)
      root_lay.addLayout(form)

      form.addWidget(QLabel(window.t("dlg_merge_dir")), 0, 0)
      self.edit_dir = QLineEdit(str(init_dir))
      form.addWidget(self.edit_dir, 0, 1)
      btn_dir = QPushButton(window.t("btn_browse"))
      btn_dir.clicked.connect(self._browse_dir)
      form.addWidget(btn_dir, 0, 2)

      form.addWidget(QLabel(window.t("dlg_merge_filename")), 1, 0)
      self.edit_name = QLineEdit(init_name)
      form.addWidget(self.edit_name, 1, 1)
      btn_auto = QPushButton(window.t("dlg_merge_auto_name"))
      btn_auto.clicked.connect(self._auto_fill_name)
      form.addWidget(btn_auto, 1, 2)
      form.setColumnStretch(1, 1)

      self.lbl_status = QLabel("")
      self.lbl_status.setWordWrap(True)
      root_lay.addWidget(self.lbl_status)

      self.chk_del_parts = QCheckBox(window.t("dlg_merge_delete_parts"))
      self.chk_del_parts.setChecked(bool(init_delete_parts))
      root_lay.addWidget(self.chk_del_parts)

      btn_row = QHBoxLayout()
      if editing_group_id is not None:
        btn_unmerge = QPushButton(window.t("dlg_merge_unmerge"))
        btn_unmerge.clicked.connect(self._on_unmerge)
        btn_row.addWidget(btn_unmerge)
      btn_row.addStretch(1)
      self.btn_ok = QPushButton(window.t("dlg_merge_ok"))
      self.btn_ok.setDefault(True)
      self.btn_ok.setMinimumWidth(84)
      self.btn_ok.clicked.connect(self._on_ok)
      btn_cancel = QPushButton(window.t("dlg_merge_cancel"))
      btn_cancel.setMinimumWidth(84)
      btn_cancel.clicked.connect(self.reject)
      btn_row.addWidget(self.btn_ok)
      btn_row.addWidget(btn_cancel)
      root_lay.addLayout(btn_row)

      self.edit_name.textChanged.connect(self._validate)
      self.edit_dir.textChanged.connect(self._validate)
      self._validate()

      dot_pos = init_name.lower().rfind(".mp4")
      self.edit_name.setFocus()
      self.edit_name.setSelection(0, dot_pos if dot_pos > 0 else len(init_name))

    def _browse_dir(self):
      cur_d = self.edit_dir.text().strip()
      start_d = (
          cur_d
          if (cur_d and is_volume_warm(Path(cur_d)) and Path(cur_d).is_dir())
          else ""
      )
      chosen = QFileDialog.getExistingDirectory(self, "", start_d)
      if chosen:
        self.edit_dir.setText(chosen)

    def _auto_fill_name(self):
      out_d = (
          Path(self.edit_dir.text().strip())
          if self.edit_dir.text().strip()
          else self._init_dir
      )
      suggested = suggest_merged_filename(
          self._ordered_paths, out_d, reserved_paths=self._other_group_paths
      )
      self.edit_name.setText(suggested)
      self.edit_name.setFocus()
      self.edit_name.selectAll()

    def _validate(self) -> bool:
      raw_nm = self.edit_name.text().strip()
      if not raw_nm or raw_nm.rstrip(" .") in ("", ".mp4", ".MP4"):
        self.lbl_status.setText(self._win.t("dlg_merge_err_empty"))
        self.lbl_status.setStyleSheet("color: #c62828;")
        self.btn_ok.setEnabled(False)
        return False
      if has_invalid_filename_chars(raw_nm):
        self.lbl_status.setText(self._win.t("dlg_merge_err_invalid"))
        self.lbl_status.setStyleSheet("color: #c62828;")
        self.btn_ok.setEnabled(False)
        return False

      norm_name = sanitize_mp4_filename(raw_nm)
      out_d = (
          Path(self.edit_dir.text().strip())
          if self.edit_dir.text().strip()
          else self._init_dir
      )
      target = out_d / norm_name
      target_key = _norm_path_key(target)
      target_exists = False
      if is_volume_warm(target):
        try:
          target_exists = target.exists()
        except OSError:
          target_exists = False

      self.btn_ok.setEnabled(True)
      if target_key in self._other_group_keys:
        self.lbl_status.setText(
            self._win.t("dlg_merge_warn_other_group", policy=self._policy_label)
        )
        self.lbl_status.setStyleSheet("color: #b26a00;")
      elif target_key in self._member_mp4_keys:
        self.lbl_status.setText(
            self._win.t("dlg_merge_warn_member", policy=self._policy_label)
        )
        self.lbl_status.setStyleSheet("color: #b26a00;")
      elif target_exists:
        self.lbl_status.setText(
            self._win.t("dlg_merge_warn_exists", policy=self._policy_label)
        )
        self.lbl_status.setStyleSheet("color: #b26a00;")
      else:
        self.lbl_status.setText(
            self._win.t("dlg_merge_ok_path", path=target)
        )
        self.lbl_status.setStyleSheet("color: #2e7d32;")
      return True

    def _on_unmerge(self):
      self.result_data = {"action": "unmerge"}
      self.accept()

    def _on_ok(self):
      if not self._validate():
        return
      out_d = (
          Path(self.edit_dir.text().strip())
          if self.edit_dir.text().strip()
          else self._init_dir
      )
      norm_name = sanitize_mp4_filename(self.edit_name.text().strip())
      auto_default = suggest_merged_filename(
          self._ordered_paths,
          out_d,
          reserved_paths=self._other_group_paths,
          check_disk=is_volume_warm(out_d),
      )
      self.result_data = {
          "action": "save",
          "output_dir": out_d,
          "output_name": norm_name,
          "delete_parts": bool(self.chk_del_parts.isChecked()),
          "custom_name": norm_name.casefold() != auto_default.casefold(),
      }
      self.accept()

  class WebPConverterQtWindow(QMainWindow):
    """WebP2MP4 PySide6 主視窗（完整對應原版所有轉檔、合併、預覽、拖放、多語系與本機 ETA 學習功能）"""

    def __init__(self, crash_fh=None):
      super().__init__()
      self.setMinimumSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
      self.setAcceptDrops(True)

      self._crash_fh = crash_fh
      self._freeze_watchdog_active = False
      self._bridge = _UiBridge(self)
      self._closing = False
      self._window_minimized = False
      self.is_running = False
      self._updating_ui = False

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

      self.ui_font_family = resolve_qt_font_family(self.language)
      self._rebuild_option_maps()
      self.setWindowTitle(self.t("app_title", version=APP_VERSION))

      # --- 讀取記憶設定（與 Tkinter 版 webp2mp4_config.json 100% 相容） ---
      saved_q_w = self.config.get("queue_width", DEFAULT_QUEUE_WIDTH)
      try:
        self.saved_queue_width = max(140, min(800, int(saved_q_w)))
      except (TypeError, ValueError):
        self.saved_queue_width = DEFAULT_QUEUE_WIDTH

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

      cached_hw_parsed = _parse_cached_hw_encoders(
          self.config.get("hw_encoders_cache")
      )
      if cached_hw_parsed is not None:
        self._available_hw_encoders = dict(cached_hw_parsed[0])
        self._cached_hw_av_ver = cached_hw_parsed[1]
        self._hw_cache_loaded = True
      else:
        self._available_hw_encoders = {}
        self._cached_hw_av_ver = ""
        self._hw_cache_loaded = False
      self._hw_probe_done = False
      self._autoload_pending = False
      self._user_picked_encoder = False

      saved_preset = self.config.get("preset", DEFAULT_PRESET)
      if saved_preset not in PRESET_KEYS:
        saved_preset = DEFAULT_PRESET
      self.saved_preset = saved_preset

      saved_conc = self.config.get("concurrency", DEFAULT_CONCURRENCY)
      try:
        self.saved_concurrency = max(1, min(4, int(saved_conc)))
      except (TypeError, ValueError):
        self.saved_concurrency = DEFAULT_CONCURRENCY

      self.use_avg_bitrate = bool(self.config.get("use_avg_bitrate", False))
      saved_br = self.config.get("avg_bitrate_kbps", DEFAULT_AVG_BITRATE_KBPS)
      try:
        saved_br_int = int(saved_br)
        if not (1 <= saved_br_int <= MAX_AVG_BITRATE_KBPS):
          saved_br_int = DEFAULT_AVG_BITRATE_KBPS
      except (TypeError, ValueError):
        saved_br_int = DEFAULT_AVG_BITRATE_KBPS
      self.saved_avg_bitrate_kbps = str(saved_br_int)

      raw_saved_ff = self.config.get("custom_ffmpeg_args", "")
      self.saved_ffmpeg_args = (
          raw_saved_ff.strip() if isinstance(raw_saved_ff, str) else ""
      )

      saved_audio_mode = self.config.get("audio_mode", DEFAULT_AUDIO_MODE)
      if saved_audio_mode not in AUDIO_MODE_KEYS:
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

      self.delete_after_convert = bool(
          self.config.get("delete_after_convert", False)
      )
      saved_delete_mode = self.config.get("delete_mode", DEFAULT_DELETE_MODE)
      if saved_delete_mode not in DELETE_MODE_KEYS:
        saved_delete_mode = DEFAULT_DELETE_MODE
      self.delete_mode = saved_delete_mode

      saved_file_sort = self.config.get("file_sort_mode", DEFAULT_FILE_SORT_MODE)
      if saved_file_sort not in FILE_SORT_MODE_KEYS:
        saved_file_sort = DEFAULT_FILE_SORT_MODE
      self.file_sort_mode = saved_file_sort

      saved_notify = self.config.get(
          "completion_notify_mode", DEFAULT_COMPLETION_NOTIFY
      )
      if saved_notify not in COMPLETION_NOTIFY_KEYS:
        saved_notify = DEFAULT_COMPLETION_NOTIFY
      self.completion_notify_mode = saved_notify

      self.show_internal_params = bool(
          self.config.get("show_internal_params", DEFAULT_SHOW_INTERNAL_PARAMS)
      )
      self.merge_delete_parts = bool(
          self.config.get("merge_delete_parts", False)
      )

      saved_conflict = self.config.get("conflict_policy", DEFAULT_CONFLICT_POLICY)
      if saved_conflict not in CONFLICT_KEYS:
        saved_conflict = DEFAULT_CONFLICT_POLICY
      self.saved_conflict_policy = saved_conflict

      self.enable_preview = bool(self.config.get("enable_preview", True))
      self._user_enable_preview = self.enable_preview
      self._preview_forced_off = False
      self._preview_pane_collapsed = False
      self._saved_preview_pane_width: int = 380
      self.exact_preview_size = bool(
          self.config.get("exact_preview_size", False)
      )
      self.upscale_preview = bool(self.config.get("upscale_preview", False))
      if self.exact_preview_size and self.upscale_preview:
        self.upscale_preview = False

      # --- 執行與批次狀態 ---
      self.resume_event = threading.Event()
      self.resume_event.set()
      self.stop_event = threading.Event()
      self._priority_guard = WindowsPriorityGuard()

      self._batch_lock = threading.Lock()
      self._batch_cond = threading.Condition(self._batch_lock)
      self._batch_tasks: deque[tuple[int, Path, float | None, list[int]]] = deque()
      self._batch_current_item_ids: set[int] = set()
      self._active_worker_count = 0
      self._mp_ctx = None
      self._mp_resume_event = None
      self._mp_stop_event = None
      self._mp_pool: dict[int, tuple] = {}
      self._mp_pool_lock = threading.Lock()
      self._mp_prewarm_gen = 0

      self._item_live_progress: dict[int, tuple[float, float | None, float | None]] = {}
      self._dirty_progress_ids: set[int] = set()
      self._progress_flush_scheduled = False
      self._batch_active = False
      self._stop_after_current = False
      self._stop_expanded = False
      self._stop_marker_after_id: int | None = None
      self._batch_stop_allowed_ids: set[int] | None = None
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

      # ETA 像素加權與本機效能基準狀態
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
      self._eta_perf_profile: dict = parse_eta_perf_profile(
          self.config.get("eta_perf_profile")
      )
      self._eta_profile_dirty = False
      self._batch_worker_count = 1
      self._batch_enc_bucket = get_perf_encoder_bucket(
          self.saved_encoder, self.saved_preset
      )
      self._batch_has_custom_args = False
      self._batch_auto_crop = False
      self._batch_item_meta: dict[int, dict] = {}
      self._batch_item_start_ae: dict[int, float] = {}
      self._batch_item_tail_ae: dict[int, float] = {}
      self._batch_session_ratio: float | None = None
      self._batch_worker_sec = 0.0
      self._batch_last_sample_ae = 0.0
      self._batch_item_rate_state: dict[int, dict] = {}
      self._batch_work_samples: deque[tuple[float, float, float]] = deque()
      self._batch_ema_rate: float | None = None
      self._batch_last_eta_ts = 0.0
      self._batch_last_eta_sec: float | None = None
      self._overall_progress_pct = 0.0
      self._overall_progress_active = False

      # --- 待轉檔清單與合併群組狀態 ---
      self._scan_token = 0
      self._append_scan_count = 0
      self._next_queue_item_id = 0
      self.queue_items: list[QueueItem] = []
      self._next_merge_group_id = 0
      self.merge_groups: dict[int, dict] = {}
      self._id_to_row: dict[int, int] = {}
      self._item_id_to_gid: dict[int, int] = {}
      self._gid_to_rows: dict[int, tuple[int, ...]] = {}
      self._gid_to_bounds: dict[int, tuple[int, int]] = {}
      self._drag_highlight_gid: int | None = None
      self._drag_highlight_valid: bool = True
      self._selection_anchor_row: int | None = None
      self._dir_display_state: tuple[str, dict] | None = None

      # 全視窗跨頁框選狀態（支援從按鈕／選項／輸入框／捲軸／分隔線以外任意空白處起拉）
      self._marquee_pending = False
      self._marquee_active = False
      self._marquee_started_in_listbox = False
      self._marquee_start_global = QPoint()
      self._marquee_cur_global = QPoint()
      self._marquee_anchor_vy = 0.0
      self._marquee_anchor_outside: str | None = None
      self._marquee_scrolled = False
      self._marquee_ctrl_held = False
      self._marquee_base_selected: set[int] = set()
      self._marquee_orig_selected: set[int] = set()
      self._marquee_last_selected: set[int] | None = None
      self._marquee_vlayout: tuple[list[float], list[float], list[float], float] | None = None
      self._in_marquee_update = False
      self._in_marquee_autoscroll = False
      self._marquee_autoscroll_step = 0
      self._marquee_autoscroll_delay = 0
      self._marquee_autoscroll_dir = 0
      self._marquee_autoscroll_timer = QTimer(self)
      self._marquee_autoscroll_timer.setSingleShot(True)
      self._marquee_autoscroll_timer.timeout.connect(self._marquee_autoscroll_tick)

      # --- 即時預覽與待機預覽狀態 ---
      self.preview_lock = threading.Lock()
      self._preview_owner_item_id: int | None = None
      self._preview_session_id = 0
      self._next_frame_id = 0
      self._latest_preview_frame: (
          tuple[int, _RawFrameImage, int, int, tuple[int, int] | None] | None
      ) = None
      self._displayed_frame_id: int | None = None
      self.current_frame_entry: (
          tuple[int, _RawFrameImage, int, int, tuple[int, int] | None] | None
      ) = None

      self.preview_active = False
      self._preview_mode = "none"  # "none" | "conversion" | "selection"
      self._sel_preview_lock = threading.Lock()
      self._sel_preview_cond = threading.Condition(self._sel_preview_lock)
      self._sel_preview_stop = False
      self._sel_preview_token = 0
      self._sel_preview_session_id = 0
      self._sel_preview_ids: tuple[int, ...] = ()
      self._sel_preview_playlist: list[
          tuple[int, Path, str, list[int], float | None]
      ] = []
      self._sel_preview_current_id: int | None = None
      self._sel_preview_fallback_fps: int = saved_fps_int
      self._sel_preview_auto_fps: bool = self.auto_source_fps
      self._sel_preview_speed_ver: int = 0
      self._sel_preview_auto_crop: bool = self.auto_crop
      self._sel_preview_crop_ver: int = 0
      self._preview_crop_cache_lock = threading.Lock()
      self._preview_crop_cache: dict[object, tuple[int, int, int, int] | None] = {}
      self._sel_preview_paused: bool = False
      self._sel_preview_dragging: bool = False
      self._sel_preview_seek_target: float | None = None
      self._sel_preview_seek_ver: int = 0
      self._sel_preview_video_dur: float | None = None
      self._sel_preview_video_fps: float = float(saved_fps_int)
      self._sel_preview_last_rel_sec: float = 0.0
      self.preview_fps_label = f"{saved_fps_int} FPS"
      self._preview_fps_is_static = False
      self._preview_fps_is_loading_short = False
      self._preview_fps_spec: tuple[str, bool, int] | None = None
      self.preview_filename = ""
      self.preview_target_size: tuple[int, int] | None = None
      self._sel_preview_src_size: tuple[int, int] | None = None
      self.last_resized_size: tuple[int, int] | None = None
      self._preview_status_key = "preview_idle"
      self._preview_status_kwargs: dict[str, object] = {}
      self.preview_status_text = self.t("preview_idle")
      self._conv_preview_max_size: tuple[int, int] = (640, 480)
      self._preview_info_fm: QFontMetrics | None = None
      self._last_preview_info_text: str = " \n "

      # 計時器
      self._eta_timer = QTimer(self)
      self._eta_timer.setInterval(500)
      self._eta_timer.timeout.connect(self._eta_tick)

      self._preview_timer = QTimer(self)
      self._preview_timer.timeout.connect(self._tick_preview)

      self._inline_anim_timer = QTimer(self)
      self._inline_anim_timer.setInterval(80)
      self._inline_anim_timer.timeout.connect(self._tick_inline_anim)

      self._freeze_watchdog_timer = QTimer(self)
      self._freeze_watchdog_timer.setInterval(2000)
      self._freeze_watchdog_timer.timeout.connect(self._tick_freeze_watchdog)

      # 先套用統一字型再建構介面元件，避免建完後觸發全視窗 ApplicationFontChange 二次佈局重算
      init_font = QFont(self.ui_font_family, 9)
      app_inst = QApplication.instance()
      if app_inst is not None:
        app_inst.setFont(init_font)
      self.setFont(init_font)
      self._build_ui()
      self._marquee_overlay = _MarqueeOverlayWidget(self)
      if app_inst is not None:
        app_inst.installEventFilter(self)
      self._apply_unified_font()
      self._restore_window_geometry()
      self._apply_splitter_initial_width()
      self._sync_preview_pane_visibility(initial=True)

      # 啟動常駐待機預覽單執行緒
      threading.Thread(target=self._selection_preview_worker, daemon=True).start()

      # 視窗現身後錯峰執行背景作業：已有硬體快取時延後 PyAV 載入、硬體複驗與子行程池預熱，不搶佔首繪資源
      self._autoload_pending = True
      QTimer.singleShot(10, self._start_autoload_queue_async)
      hw_probe_delay_ms = 1500 if self._hw_cache_loaded else 60
      QTimer.singleShot(hw_probe_delay_ms, self._start_hw_encoder_probe)
      if self._hw_cache_loaded and self.saved_concurrency > 1:
        QTimer.singleShot(2200, self._start_initial_mp_prewarm)

    # ----------------- 基礎輔助：翻譯、主執行緒排程、字型、設定檔 -----------------
    def t(self, key: str, **kwargs) -> str:
      return tr(self.language, key, **kwargs)

    def _call_ui(self, fn):
      if self._closing:
        return
      if threading.current_thread() is threading.main_thread():
        fn()
      else:
        try:
          self._bridge.invoke.emit(fn)
        except RuntimeError:
          pass

    def _call_ui_delayed(self, delay_ms: int, fn):
      if self._closing:
        return

      def _schedule():
        if not self._closing:
          QTimer.singleShot(max(0, int(delay_ms)), fn)

      self._call_ui(_schedule)

    def _rebuild_option_maps(self):
      self._preset_code_to_label = {
          c: self.t(f"preset_{c}") for c in PRESET_KEYS
      }
      self._conflict_code_to_label = {
          c: self.t(f"conflict_{c}") for c in CONFLICT_KEYS
      }
      self._audio_code_to_label = {
          c: self.t(f"audio_{c}") for c in AUDIO_MODE_KEYS
      }

    def _apply_unified_font(self, sync_metrics: bool = True):
      f = QFont(self.ui_font_family, 9)
      app = QApplication.instance()
      if app is not None:
        cur_af = app.font()
        if cur_af.family() != self.ui_font_family or cur_af.pointSize() != 9:
          app.setFont(f)
      cur_sf = self.font()
      if cur_sf.family() != self.ui_font_family or cur_sf.pointSize() != 9:
        self.setFont(f)
      if hasattr(self, "progress"):
        self.progress.set_font_family(self.ui_font_family)
      if hasattr(self, "preview_canvas"):
        self.preview_canvas.set_font_family(self.ui_font_family)
      if hasattr(self, "video_timeline_bar"):
        self.video_timeline_bar.set_font_family(self.ui_font_family)
      if hasattr(self, "queue_delegate"):
        self.queue_delegate.invalidate_font_cache()
        if hasattr(self, "queue_view"):
          self.queue_view.scheduleDelayedItemsLayout()
          self.queue_view.viewport().update()
      if hasattr(self, "preview_info"):
        self.preview_info.setFont(f)
        self._preview_info_fm = QFontMetrics(f)
        self.preview_info.setFixedHeight(
            max(30, self._preview_info_fm.lineSpacing() * 2 + 4)
        )
      if hasattr(self, "btn_start_pause"):
        bf = QFont(self.ui_font_family, 11)
        bf.setBold(True)
        self.btn_start_pause.setFont(bf)
        self.btn_stop.setFont(bf)
        if hasattr(self, "_btn_stop_sub"):
          self._btn_stop_sub.setFont(bf)
        if hasattr(self, "_stop_menu"):
          self._stop_menu.setFont(bf)
      if sync_metrics and hasattr(self, "left_panel"):
        self._sync_left_panel_metrics()

    def _sync_left_panel_metrics(self):
      """依目前語系與字型實際量測左欄標籤與最寬列需求，防止任何文字被截斷或超出邊框"""
      fm = QFontMetrics(self.font())
      left_labels = (
          self.lbl_target_path,
          self.lbl_output_fps,
          self.lbl_encoder,
          self.lbl_preset,
          self.lbl_ffmpeg_args,
          self.lbl_target_res,
          self.lbl_overall_prog,
      )
      lbl_w = max(fm.horizontalAdvance(lb.text()) for lb in left_labels) + 6
      for lb in left_labels:
        lb.setFixedWidth(lbl_w)
      self.lbl_scale_pct.setFixedWidth(fm.horizontalAdvance("200%") + 6)
      for cb in (
          self.combo_preset,
          self.combo_audio_mode,
          self.combo_conflict,
          self.combo_lang,
      ):
        cb.updateGeometry()
      self.left_lay.invalidate()
      self.left_lay.activate()
      row_hint_w = 0
      for i in range(self.left_lay.count()):
        item = self.left_lay.itemAt(i)
        if item is not None and item.layout() is not None:
          row_hint_w = max(
              row_hint_w,
              item.layout().minimumSize().width(),
              item.layout().sizeHint().width(),
          )
      target_w = max(540, min(640, row_hint_w + 4))
      self.left_panel.setFixedWidth(target_w)
      if self._preview_pane_collapsed:
        self.setMinimumWidth(max(720, target_w + 180 + 24))

    def _restore_window_geometry(self):
      parsed = _parse_geometry_str(self.config.get("geometry"))
      if parsed is None:
        parsed = _parse_geometry_str(DEFAULT_GEOMETRY)
      if parsed is None:
        self.resize(1220, 600)
        return
      w, h, x, y = parsed
      self.resize(w, h)
      if x is not None and y is not None:
        # 確保視窗不會開在螢幕可視範圍之外
        screen = QApplication.primaryScreen()
        if screen is not None:
          avail = screen.availableGeometry()
          if avail.width() > 200 and avail.height() > 200:
            x = max(avail.left() - w + 120, min(avail.right() - 120, x))
            y = max(avail.top(), min(avail.bottom() - 80, y))
        self.move(x, y)

    def _apply_splitter_initial_width(self):
      if hasattr(self, "right_splitter"):
        lw = self.left_panel.width() if hasattr(self, "left_panel") else 540
        rem = max(220, self.width() - lw - 24 - self.saved_queue_width)
        self.right_splitter.setSizes([self.saved_queue_width, rem])

    def _sync_preview_pane_visibility(self, initial: bool = False):
      """依預覽啟用狀態自動收合／展開右欄預覽區（方式 B：主視窗向右縮窄／展開；僅在取消勾選預覽或多檔並行強制關閉時收合）"""
      if not hasattr(self, "preview_group") or not hasattr(self, "right_splitter"):
        return
      should_collapse = bool(self._preview_forced_off or not self.enable_preview)
      if should_collapse == self._preview_pane_collapsed and not initial:
        return

      lw = self.left_panel.width() if hasattr(self, "left_panel") else 540
      min_collapsed_w = max(720, lw + 180 + 24)
      handle_w = max(0, int(self.right_splitter.handleWidth()))

      if should_collapse:
        if not self._preview_pane_collapsed:
          cur_w = self.width()
          if initial:
            prev_w = max(200, cur_w - lw - 24 - self.saved_queue_width)
          else:
            sizes = self.right_splitter.sizes()
            p_w = sizes[1] if len(sizes) >= 2 else self.preview_group.width()
            prev_w = max(200, int(p_w) + handle_w)
          self._saved_preview_pane_width = prev_w
          self._preview_pane_collapsed = True
          self.preview_group.hide()
          self.setMinimumWidth(min_collapsed_w)
          if not self.isMaximized() and not self.isMinimized():
            new_w = max(min_collapsed_w, cur_w - prev_w)
            self.resize(new_w, self.height())
      else:
        if not self._preview_pane_collapsed:
          return
        cur_q_w = max(
            180,
            self.queue_group.width() if self.queue_group.width() >= 140 else self.saved_queue_width,
        )
        prev_w = max(200, int(self._saved_preview_pane_width))
        self._preview_pane_collapsed = False
        self.preview_group.show()
        self.setMinimumWidth(MIN_WINDOW_WIDTH)
        if not self.isMaximized() and not self.isMinimized():
          target_w = max(MIN_WINDOW_WIDTH, self.width() + prev_w)
          screen = self.screen() or QApplication.primaryScreen()
          avail = screen.availableGeometry() if screen is not None else None
          if avail is not None and avail.width() >= MIN_WINDOW_WIDTH:
            target_w = min(target_w, avail.width())
          self.resize(target_w, self.height())
          if avail is not None and avail.width() > 200:
            fg = self.frameGeometry()
            if fg.right() > avail.right():
              shift_x = fg.right() - avail.right()
              new_x = max(avail.left(), self.x() - shift_x)
              self.move(new_x, self.y())
        self.right_splitter.setSizes([cur_q_w, max(200, prev_w - handle_w)])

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
        geom = self.config.get("geometry", DEFAULT_GEOMETRY)
        queue_width = self.saved_queue_width
        if not self.isMinimized():
          if self.isMaximized():
            ng = self.normalGeometry()
            if ng.isValid() and ng.width() >= 200 and ng.height() >= 200:
              save_w = (
                  max(MIN_WINDOW_WIDTH, ng.width() + self._saved_preview_pane_width)
                  if (self._preview_pane_collapsed and ng.width() < MIN_WINDOW_WIDTH)
                  else ng.width()
              )
              geom = _format_geometry_str(save_w, ng.height(), ng.x(), ng.y())
          else:
            g = self.geometry()
            save_w = (
                max(MIN_WINDOW_WIDTH, g.width() + self._saved_preview_pane_width)
                if self._preview_pane_collapsed
                else g.width()
            )
            geom = _format_geometry_str(save_w, g.height(), g.x(), g.y())
          qw = self.queue_group.width()
          if qw >= 140:
            queue_width = qw

        try:
          fps_val = int(self.edit_fps.text().strip())
          if fps_val <= 0:
            fps_val = int(self.saved_fps)
        except ValueError:
          fps_val = int(self.saved_fps)

        preset_code = str(self.combo_preset.currentData() or DEFAULT_PRESET)
        conflict_code = str(
            self.combo_conflict.currentData() or DEFAULT_CONFLICT_POLICY
        )
        try:
          conc_val = max(1, min(4, int(self.combo_concurrency.currentText())))
        except ValueError:
          conc_val = self.saved_concurrency

        try:
          br_val = int(self.edit_avg_bitrate.text().strip())
          if not (1 <= br_val <= MAX_AVG_BITRATE_KBPS):
            br_val = int(self.saved_avg_bitrate_kbps)
        except ValueError:
          br_val = int(self.saved_avg_bitrate_kbps)

        audio_mode_code = str(
            self.combo_audio_mode.currentData() or DEFAULT_AUDIO_MODE
        )
        try:
          audio_br_val = int(self.edit_audio_bitrate.text().strip())
          if not (MIN_AUDIO_BITRATE_KBPS <= audio_br_val <= MAX_AUDIO_BITRATE_KBPS):
            audio_br_val = int(self.saved_audio_bitrate_kbps)
        except ValueError:
          audio_br_val = int(self.saved_audio_bitrate_kbps)

        cur_enc = self._get_selected_encoder_key()
        encoder_val = (
            cur_enc
            if (
                self._hw_probe_done
                or self._user_picked_encoder
                or self._hw_cache_loaded
            )
            else self.saved_encoder
        )
        if encoder_val not in ENCODER_KEYS:
          encoder_val = DEFAULT_ENCODER

        size_mode = self._get_selected_size_mode()
        use_res = size_mode in TARGET_RESOLUTION_SPECS
        target_res_val = size_mode if use_res else self.saved_target_res

        data = {
            "language": self.language,
            "geometry": geom,
            "queue_width": queue_width,
            "fps": fps_val,
            "auto_source_fps": bool(self.chk_auto_fps.isChecked()),
            "auto_crop": bool(self.chk_auto_crop.isChecked()),
            "encoder": encoder_val,
            "preset": preset_code,
            "concurrency": conc_val,
            "use_avg_bitrate": bool(self.chk_avg_bitrate.isChecked()),
            "avg_bitrate_kbps": br_val,
            "custom_ffmpeg_args": self.edit_ffmpeg_args.text().strip(),
            "audio_mode": audio_mode_code,
            "audio_bitrate_kbps": audio_br_val,
            "conflict_policy": conflict_code,
            "scale_pct": int(self.scale_pct),
            "use_target_res": use_res,
            "target_res": target_res_val,
            "target_res_keep_aspect": bool(self.chk_keep_aspect.isChecked()),
            "delete_after_convert": bool(self.chk_delete.isChecked()),
            "delete_mode": (
                self.delete_mode
                if self.delete_mode in DELETE_MODE_KEYS
                else DEFAULT_DELETE_MODE
            ),
            "file_sort_mode": (
                self.file_sort_mode
                if self.file_sort_mode in FILE_SORT_MODE_KEYS
                else DEFAULT_FILE_SORT_MODE
            ),
            "completion_notify_mode": (
                self.completion_notify_mode
                if self.completion_notify_mode in COMPLETION_NOTIFY_KEYS
                else DEFAULT_COMPLETION_NOTIFY
            ),
            "show_internal_params": bool(self.show_internal_params),
            "merge_delete_parts": bool(self.merge_delete_parts),
            "enable_preview": bool(
                self._user_enable_preview
                if self._preview_forced_off
                else self.chk_preview.isChecked()
            ),
            "exact_preview_size": bool(self.chk_exact_preview.isChecked()),
            "upscale_preview": bool(self.chk_upscale_preview.isChecked()),
        }
        if self._hw_probe_done or self._hw_cache_loaded:
          av_ver = (
              str(getattr(av, "__version__", "") or "")
              if is_av_loaded()
              else self._cached_hw_av_ver
          )
          data["hw_encoders_cache"] = {
              "platform": sys.platform,
              "av_version": av_ver,
              "encoders": {
                  k: {
                      "pix_fmt": str(v.get("pix_fmt", "")),
                      "minimal_opts": bool(v.get("minimal_opts", False)),
                  }
                  for k, v in self._available_hw_encoders.items()
                  if k != "cpu" and isinstance(v, dict)
              },
          }
        with self._batch_lock:
          prof_snap = json.loads(json.dumps(self._eta_perf_profile))
          self._eta_profile_dirty = False
        if isinstance(prof_snap, dict):
          prof_snap["_note"] = ETA_PERF_PROFILE_NOTE
          prof_snap["version"] = 1
          data["eta_perf_profile"] = prof_snap
        with open(self.config_path, "w", encoding="utf-8") as f:
          json.dump(data, f, ensure_ascii=False, indent=2)
      except Exception:
        pass

    # ----------------- 建立三欄介面 -----------------
    def _build_ui(self):
      central = QWidget(self)
      self.setCentralWidget(central)
      root_lay = QHBoxLayout(central)
      root_lay.setContentsMargins(8, 8, 8, 8)
      root_lay.setSpacing(8)

      # 左欄（依字型與語系自動確保容納最寬列，基本寬度 540px）：控制項 + 進度條 + 大按鈕 + 紀錄區
      self.left_panel = QWidget(central)
      self.left_panel.setFixedWidth(540)
      left_lay = QVBoxLayout(self.left_panel)
      left_lay.setContentsMargins(0, 0, 0, 0)
      left_lay.setSpacing(3)
      self.left_lay = left_lay
      root_lay.addWidget(self.left_panel, 0)

      # 中右區（QSplitter 可自由拖拉分隔線）：待轉檔清單 + 即時動畫預覽
      self.right_splitter = QSplitter(Qt.Orientation.Horizontal, central)
      self.right_splitter.setChildrenCollapsible(False)
      root_lay.addWidget(self.right_splitter, 1)

      lbl_w = 88 if self.language in ("en", "ja") else 74

      def _make_lbl(text: str, fixed_w: int | None = lbl_w) -> QLabel:
        lb = QLabel(text)
        if fixed_w is not None:
          lb.setFixedWidth(fixed_w)
        return lb

      # 1. 目標路徑
      row_dir = QHBoxLayout()
      row_dir.setSpacing(5)
      self.lbl_target_path = _make_lbl(self.t("lbl_target_path"))
      self.edit_dir = QLineEdit()
      self.edit_dir.editingFinished.connect(self._on_dir_entry_commit)
      self.btn_browse = QPushButton(self.t("btn_browse"))
      self.btn_browse.clicked.connect(self.browse_folder)
      row_dir.addWidget(self.lbl_target_path)
      row_dir.addWidget(self.edit_dir, 1)
      row_dir.addWidget(self.btn_browse)
      left_lay.addLayout(row_dir)

      # 2. 輸出 FPS + 和來源一樣
      row_fps = QHBoxLayout()
      row_fps.setSpacing(5)
      self.lbl_output_fps = _make_lbl(self.t("lbl_output_fps"))
      self.edit_fps = QLineEdit(self.saved_fps)
      self.edit_fps.setFixedWidth(58)
      self.edit_fps.textChanged.connect(self._on_fps_text_changed)
      self.chk_auto_fps = QCheckBox(self.t("chk_same_fps"))
      self.chk_auto_fps.setChecked(self.auto_source_fps)
      self.chk_auto_fps.toggled.connect(self.on_toggle_auto_fps)
      row_fps.addWidget(self.lbl_output_fps)
      row_fps.addWidget(self.edit_fps)
      row_fps.addSpacing(4)
      row_fps.addWidget(self.chk_auto_fps)
      row_fps.addStretch(1)
      left_lay.addLayout(row_fps)

      # 3. 編碼器單選
      row_enc = QHBoxLayout()
      row_enc.setSpacing(8)
      self.lbl_encoder = _make_lbl(self.t("lbl_encoder"))
      row_enc.addWidget(self.lbl_encoder)
      self._encoder_btn_group = QButtonGroup(self)
      self.encoder_radios: dict[str, QRadioButton] = {}
      init_encoder = (
          self.saved_encoder
          if (
              self.saved_encoder == "cpu"
              or (
                  self._hw_cache_loaded
                  and self.saved_encoder in self._available_hw_encoders
              )
          )
          else DEFAULT_ENCODER
      )
      for enc_key in ENCODER_KEYS:
        rb = QRadioButton(str(ENCODER_SPECS[enc_key]["label"]))
        init_enabled = enc_key == "cpu" or (
            self._hw_cache_loaded and enc_key in self._available_hw_encoders
        )
        rb.setEnabled(init_enabled)
        rb.setChecked(enc_key == init_encoder)
        rb.toggled.connect(
            lambda checked, k=enc_key: self.on_select_encoder(k) if checked else None
        )
        self._encoder_btn_group.addButton(rb)
        row_enc.addWidget(rb)
        self.encoder_radios[enc_key] = rb
      row_enc.addStretch(1)
      left_lay.addLayout(row_enc)

      # 4. 編碼速度 + 同時轉檔數
      row_preset = QHBoxLayout()
      row_preset.setSpacing(5)
      self.lbl_preset = _make_lbl(self.t("lbl_preset"))
      self.combo_preset = QComboBox()
      self.combo_preset.setSizeAdjustPolicy(
          QComboBox.SizeAdjustPolicy.AdjustToContents
      )
      self.combo_preset.setMinimumWidth(150)
      for c in PRESET_KEYS:
        self.combo_preset.addItem(self._preset_code_to_label[c], c)
      self.combo_preset.setCurrentIndex(
          max(0, self.combo_preset.findData(self.saved_preset))
      )
      self.lbl_concurrency = QLabel(self.t("lbl_concurrency"))
      self.combo_concurrency = QComboBox()
      self.combo_concurrency.addItems(list(CONCURRENCY_OPTIONS))
      self.combo_concurrency.setFixedWidth(48)
      self.combo_concurrency.setCurrentText(str(self.saved_concurrency))
      self.combo_concurrency.currentTextChanged.connect(self.on_concurrency_change)
      row_preset.addWidget(self.lbl_preset)
      row_preset.addWidget(self.combo_preset)
      row_preset.addStretch(1)
      row_preset.addWidget(self.lbl_concurrency)
      row_preset.addWidget(self.combo_concurrency)
      left_lay.addLayout(row_preset)

      # 5. 平均 bitrate + 音訊設定
      row_br = QHBoxLayout()
      row_br.setSpacing(4)
      self.chk_avg_bitrate = QCheckBox(self.t("chk_avg_bitrate"))
      self.chk_avg_bitrate.setChecked(self.use_avg_bitrate)
      self.chk_avg_bitrate.toggled.connect(self.on_toggle_avg_bitrate)
      self.edit_avg_bitrate = QLineEdit(self.saved_avg_bitrate_kbps)
      self.edit_avg_bitrate.setFixedWidth(64)
      self.edit_avg_bitrate.setEnabled(self.use_avg_bitrate)
      self.lbl_bitrate_unit = QLabel("k")

      self.lbl_audio = QLabel(self.t("lbl_audio"))
      self.combo_audio_mode = QComboBox()
      self.combo_audio_mode.setSizeAdjustPolicy(
          QComboBox.SizeAdjustPolicy.AdjustToContents
      )
      self.combo_audio_mode.setMinimumWidth(100)
      for c in AUDIO_MODE_KEYS:
        self.combo_audio_mode.addItem(self._audio_code_to_label[c], c)
      self.combo_audio_mode.setCurrentIndex(
          max(0, self.combo_audio_mode.findData(self.saved_audio_mode))
      )
      self.combo_audio_mode.currentIndexChanged.connect(self.on_audio_mode_change)
      self.edit_audio_bitrate = QLineEdit(self.saved_audio_bitrate_kbps)
      self.edit_audio_bitrate.setFixedWidth(44)
      self.edit_audio_bitrate.setEnabled(self.saved_audio_mode == "aac")
      self.lbl_audio_unit = QLabel("kbps")

      row_br.addWidget(self.chk_avg_bitrate)
      row_br.addWidget(self.edit_avg_bitrate)
      row_br.addWidget(self.lbl_bitrate_unit)
      row_br.addStretch(1)
      row_br.addWidget(self.lbl_audio)
      row_br.addWidget(self.combo_audio_mode)
      row_br.addWidget(self.edit_audio_bitrate)
      row_br.addWidget(self.lbl_audio_unit)
      left_lay.addLayout(row_br)

      # 6. 自訂 FFmpeg 參數
      row_ff = QHBoxLayout()
      row_ff.setSpacing(5)
      self.lbl_ffmpeg_args = _make_lbl(self.t("lbl_ffmpeg_args"))
      self.edit_ffmpeg_args = QLineEdit(self.saved_ffmpeg_args)
      self.edit_ffmpeg_args.setToolTip(self.t("tip_ffmpeg_args"))
      row_ff.addWidget(self.lbl_ffmpeg_args)
      row_ff.addWidget(self.edit_ffmpeg_args, 1)
      left_lay.addLayout(row_ff)

      # 7. 輸出尺寸單選群組（輸出比例 10~200% 或 目標解析度 4K/2K/1080P/720P/480P）
      self._size_mode_group = QButtonGroup(self)

      row_scale = QHBoxLayout()
      row_scale.setSpacing(5)
      self.rb_scale = QRadioButton(self.t("lbl_scale"))
      self.rb_scale.setChecked(not self.use_target_res)
      self._size_mode_group.addButton(self.rb_scale)
      self.rb_scale.toggled.connect(
          lambda checked: self.on_select_size_mode() if checked else None
      )
      self.scale_slider = QSlider(Qt.Orientation.Horizontal)
      self.scale_slider.setRange(1, 20)
      self.scale_slider.setSingleStep(1)
      self.scale_slider.setPageStep(1)
      self.scale_slider.setTickInterval(1)
      self.scale_slider.setTickPosition(QSlider.TickPosition.TicksBelow)
      self.scale_slider.setFixedHeight(22)
      self.scale_slider.setValue(max(1, min(20, self.scale_pct // 10)))
      self.scale_slider.valueChanged.connect(self._on_scale_slider_changed)
      self.lbl_scale_pct = QLabel(f"{self.scale_pct}%")
      self.lbl_scale_pct.setFixedWidth(40)
      self.lbl_scale_pct.setAlignment(
          Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
      )
      row_scale.addWidget(self.rb_scale)
      row_scale.addWidget(self.scale_slider, 1)
      row_scale.addWidget(self.lbl_scale_pct)
      left_lay.addLayout(row_scale)

      row_res = QHBoxLayout()
      row_res.setSpacing(3)
      self.lbl_target_res = _make_lbl(self.t("chk_target_res"))
      row_res.addWidget(self.lbl_target_res)
      self.target_res_radios: dict[str, QRadioButton] = {}
      for res_key in TARGET_RESOLUTION_KEYS:
        res_label, rw, rh = TARGET_RESOLUTION_SPECS[res_key]
        rb = QRadioButton(res_label)
        rb.setToolTip(f"{rw}x{rh} / {rh}x{rw}")
        rb.setChecked(self.use_target_res and self.saved_target_res == res_key)
        self._size_mode_group.addButton(rb)
        rb.toggled.connect(
            lambda checked: self.on_select_size_mode() if checked else None
        )
        row_res.addWidget(rb)
        self.target_res_radios[res_key] = rb

      self.chk_auto_crop = QCheckBox(self.t("chk_auto_crop"))
      self.chk_auto_crop.setChecked(self.auto_crop)
      self.chk_auto_crop.setToolTip(self.t("tip_auto_crop"))
      self.chk_auto_crop.toggled.connect(self.on_toggle_auto_crop)
      row_res.addSpacing(3)
      row_res.addWidget(self.chk_auto_crop)

      row_res.addStretch(1)
      self.chk_keep_aspect = QCheckBox(self.t("chk_keep_aspect"))
      self.chk_keep_aspect.setChecked(self.target_res_keep_aspect)
      self.chk_keep_aspect.toggled.connect(self.on_toggle_keep_aspect)
      row_res.addWidget(self.chk_keep_aspect)
      left_lay.addLayout(row_res)

      # 8. 刪原檔 + 目標檔已存在策略
      row_gen = QHBoxLayout()
      row_gen.setSpacing(5)
      self.chk_delete = QCheckBox(self.t("chk_delete"))
      self.chk_delete.setChecked(self.delete_after_convert)
      self.chk_delete.toggled.connect(self.on_toggle_delete)
      self.lbl_conflict = QLabel(self.t("lbl_conflict"))
      self.combo_conflict = QComboBox()
      self.combo_conflict.setSizeAdjustPolicy(
          QComboBox.SizeAdjustPolicy.AdjustToContents
      )
      self.combo_conflict.setMinimumWidth(136)
      for c in CONFLICT_KEYS:
        self.combo_conflict.addItem(self._conflict_code_to_label[c], c)
      self.combo_conflict.setCurrentIndex(
          max(0, self.combo_conflict.findData(self.saved_conflict_policy))
      )
      row_gen.addWidget(self.chk_delete)
      row_gen.addStretch(1)
      row_gen.addWidget(self.lbl_conflict)
      row_gen.addWidget(self.combo_conflict)
      left_lay.addLayout(row_gen)

      # 9. 即時預覽母選項 + 語言選單
      row_prev1 = QHBoxLayout()
      row_prev1.setSpacing(5)
      self.chk_preview = QCheckBox(self.t("chk_preview"))
      self.chk_preview.setChecked(self.enable_preview)
      self.chk_preview.toggled.connect(self.on_toggle_preview)
      self.lbl_language = QLabel(self.t("lbl_language"))
      self.combo_lang = QComboBox()
      self.combo_lang.setSizeAdjustPolicy(
          QComboBox.SizeAdjustPolicy.AdjustToContents
      )
      self.combo_lang.setMinimumWidth(92)
      for code, lbl in LANGUAGE_OPTIONS:
        self.combo_lang.addItem(lbl, code)
      self.combo_lang.setCurrentIndex(
          max(0, self.combo_lang.findData(self.language))
      )
      self.combo_lang.currentIndexChanged.connect(self.on_language_change)
      row_prev1.addWidget(self.chk_preview)
      row_prev1.addStretch(1)
      row_prev1.addWidget(self.lbl_language)
      row_prev1.addWidget(self.combo_lang)
      left_lay.addLayout(row_prev1)

      # 10. 預覽子選項 1
      row_prev2 = QHBoxLayout()
      row_prev2.setContentsMargins(18, 0, 0, 0)
      self.chk_exact_preview = QCheckBox(self.t("chk_exact_preview"))
      self.chk_exact_preview.setChecked(self.exact_preview_size)
      self.chk_exact_preview.setEnabled(self.enable_preview)
      self.chk_exact_preview.toggled.connect(self.on_toggle_exact_preview)
      row_prev2.addWidget(self.chk_exact_preview)
      row_prev2.addStretch(1)
      left_lay.addLayout(row_prev2)

      # 11. 預覽子選項 2 + 偏好設定按鈕
      row_prev3 = QHBoxLayout()
      row_prev3.setContentsMargins(18, 0, 0, 0)
      self.chk_upscale_preview = QCheckBox(self.t("chk_upscale_preview"))
      self.chk_upscale_preview.setChecked(self.upscale_preview)
      self.chk_upscale_preview.setEnabled(self.enable_preview)
      self.chk_upscale_preview.toggled.connect(self.on_toggle_upscale_preview)
      self.btn_preferences = QPushButton(self.t("btn_preferences"))
      self.btn_preferences.clicked.connect(self.open_preferences_dialog)
      row_prev3.addWidget(self.chk_upscale_preview)
      row_prev3.addStretch(1)
      row_prev3.addWidget(self.btn_preferences)
      left_lay.addLayout(row_prev3)

      # 12. 整體進度條
      row_prog = QHBoxLayout()
      row_prog.setSpacing(5)
      self.lbl_overall_prog = _make_lbl(self.t("lbl_overall_prog"))
      self.progress = PercentProgressBar(self, height=22)
      row_prog.addWidget(self.lbl_overall_prog)
      row_prog.addWidget(self.progress, 1)
      left_lay.addLayout(row_prog)

      # 13. 開始／暫停與中斷主操作按鈕
      row_act = QHBoxLayout()
      row_act.setSpacing(8)
      self.btn_start_pause = QPushButton(self.t("btn_start"))
      self.btn_start_pause.setFixedHeight(34)
      self.btn_start_pause.clicked.connect(self.on_start_pause_click)
      self.btn_stop = QPushButton(self.t("btn_stop"))
      self.btn_stop.setFixedHeight(34)
      self.btn_stop.setEnabled(False)
      self.btn_stop.clicked.connect(self.on_stop_button_click)
      self._btn_stop_sub = QPushButton(self)
      self._btn_stop_sub.setFixedHeight(34)
      self._btn_stop_sub.hide()
      self._btn_stop_sub.clicked.connect(self._on_stop_sub_click)
      self._stop_menu = QMenu(self.btn_stop)
      self._stop_menu.aboutToShow.connect(self._populate_stop_menu)
      row_act.addWidget(self.btn_start_pause, 3)
      row_act.addWidget(self.btn_stop, 2)
      left_lay.addLayout(row_act)

      # 14. 執行紀錄區
      self.log_box = LogViewerWidget(self)
      left_lay.addWidget(self.log_box, 1)

      # ================= 中欄：待轉檔清單 =================
      self.queue_group = QGroupBox(
          self.t("frame_queue_count", total=0, suffix="")
      )
      self.queue_group.setMinimumWidth(180)
      q_lay = QVBoxLayout(self.queue_group)
      q_lay.setContentsMargins(5, 4, 5, 5)
      q_lay.setSpacing(3)

      tb_grid = QGridLayout()
      tb_grid.setHorizontalSpacing(3)
      tb_grid.setVerticalSpacing(3)
      self.btn_save_queue = QPushButton(self.t("btn_save_queue"))
      self.btn_save_queue.setEnabled(False)
      self.btn_save_queue.clicked.connect(self.save_queue_dialog)
      self.btn_load_queue = QPushButton(self.t("btn_load_queue"))
      self.btn_load_queue.clicked.connect(self.load_queue_dialog)
      self.btn_clear_done = QPushButton(self.t("btn_clear_done"))
      self.btn_clear_done.setEnabled(False)
      self.btn_clear_done.clicked.connect(self.clear_done_from_queue)
      self.btn_remove_selected = QPushButton(self.t("btn_remove_selected"))
      self.btn_remove_selected.setEnabled(False)
      self.btn_remove_selected.clicked.connect(self.remove_selected_from_queue)
      self.btn_merge_selected = QPushButton(self.t("btn_merge_selected"))
      self.btn_merge_selected.setEnabled(False)
      self.btn_merge_selected.clicked.connect(self.on_merge_button_click)
      for qbtn in (
          self.btn_save_queue,
          self.btn_load_queue,
          self.btn_clear_done,
          self.btn_remove_selected,
          self.btn_merge_selected,
      ):
        qbtn.setMinimumWidth(0)
        qbtn.setFixedHeight(24)

      tb_grid.addWidget(self.btn_save_queue, 0, 0)
      tb_grid.addWidget(self.btn_load_queue, 0, 1)
      tb_grid.addWidget(self.btn_clear_done, 1, 0)
      tb_grid.addWidget(self.btn_remove_selected, 1, 1)
      tb_grid.addWidget(self.btn_merge_selected, 2, 0, 1, 2)
      tb_grid.setColumnStretch(0, 1)
      tb_grid.setColumnStretch(1, 1)
      q_lay.addLayout(tb_grid)

      self.queue_model = QueueListModel(self)
      self.queue_delegate = QueueItemDelegate(self, self)
      self.queue_view = QueueListView(self, self.queue_group)
      self.queue_view.setModel(self.queue_model)
      self.queue_view.setItemDelegate(self.queue_delegate)
      self.queue_view.selectionModel().selectionChanged.connect(
          self._on_queue_selection_changed
      )
      q_lay.addWidget(self.queue_view, 1)
      self.right_splitter.addWidget(self.queue_group)

      # ================= 右欄：即時動畫預覽 =================
      self.preview_group = QGroupBox(f"{self.t('frame_preview')} [Qt]")
      self.preview_group.setMinimumWidth(200)
      p_lay = QVBoxLayout(self.preview_group)
      p_lay.setContentsMargins(6, 4, 6, 6)
      p_lay.setSpacing(3)

      self.preview_canvas = PreviewCanvasWidget(self.preview_group)
      self.preview_canvas.set_status_text(self.preview_status_text)
      self.preview_canvas.resized.connect(self._on_preview_canvas_resized)
      p_lay.addWidget(self.preview_canvas, 1)

      self.video_timeline_bar = VideoTimelineBar(self.preview_group)
      self.video_timeline_bar.toggle_play.connect(self._on_timeline_toggle_play)
      self.video_timeline_bar.seek_start.connect(self._on_timeline_seek_start)
      self.video_timeline_bar.seek.connect(self._on_timeline_seek)
      self.video_timeline_bar.seek_end.connect(self._on_timeline_seek_end)
      self.video_timeline_bar.step_seek.connect(self._on_timeline_step_seek)
      self.video_timeline_bar.hide()
      p_lay.addWidget(self.video_timeline_bar, 0)

      self.preview_info = QLabel(" \n ")
      self.preview_info.setAlignment(Qt.AlignmentFlag.AlignCenter)
      self.preview_info.setSizePolicy(
          QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed
      )
      self.preview_info.setFixedHeight(34)
      p_lay.addWidget(self.preview_info, 0)

      self.right_splitter.addWidget(self.preview_group)
      self.right_splitter.setStretchFactor(0, 0)
      self.right_splitter.setStretchFactor(1, 1)

      self._update_size_controls_state()
      self._update_audio_controls_state()

      # 全域 Ctrl+A 快捷鍵（輸入框／紀錄區保留文字全選，其餘全選清單）
      self._shortcut_select_all = QShortcut(QKeySequence("Ctrl+A"), self)
      self._shortcut_select_all.activated.connect(self._on_global_select_all)

    # ----------------- 原生拖放與關閉事件 -----------------
    def dragEnterEvent(self, event):
      if event.mimeData().hasUrls():
        event.acceptProposedAction()
      else:
        event.ignore()

    def dragMoveEvent(self, event):
      if event.mimeData().hasUrls():
        event.acceptProposedAction()
      else:
        event.ignore()

    def dropEvent(self, event):
      if event.mimeData().hasUrls():
        paths = [
            url.toLocalFile()
            for url in event.mimeData().urls()
            if url.isLocalFile() and url.toLocalFile()
        ]
        if paths:
          self.on_files_dropped(paths)
        event.acceptProposedAction()
      else:
        event.ignore()

    def changeEvent(self, event):
      if event.type() == QEvent.Type.WindowStateChange:
        self._window_minimized = bool(self.isMinimized())
      super().changeEvent(event)

    def closeEvent(self, event):
      self._closing = True
      self._mp_prewarm_gen += 1
      self._save_config()
      self._autosave_unfinished_queue()
      self._stop_selection_preview(clear_canvas=False)
      self._disarm_freeze_watchdog()
      self._preview_timer.stop()
      self._eta_timer.stop()
      self._inline_anim_timer.stop()
      self._cancel_marquee_selection(restore_prev=False)
      self.queue_view.cancel_drag()
      app_inst = QApplication.instance()
      if app_inst is not None:
        try:
          app_inst.removeEventFilter(self)
        except Exception:
          pass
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
      self._priority_guard.leave_conversion()
      with self._sel_preview_lock:
        self._sel_preview_stop = True
        self._sel_preview_token += 1
        self._sel_preview_playlist = []
        self._sel_preview_cond.notify_all()
      with self._batch_lock:
        self._batch_active = False
        self._batch_current_item_ids.clear()
        self._batch_tasks.clear()
        self._batch_cond.notify_all()
      event.accept()

    # ----------------- 語系、偏好設定與控制項事件 -----------------
    def _set_dir_virtual_text(self, key: str, **kwargs):
      self._dir_display_state = (key, kwargs)
      self.edit_dir.setText(self.t(key, **kwargs))

    def _set_dir_real_text(self, value: str):
      self._dir_display_state = None
      self.edit_dir.setText(value)

    def _set_preview_status(self, key: str, **kwargs):
      self._preview_status_key = key
      self._preview_status_kwargs = dict(kwargs)
      self.preview_status_text = self.t(key, **kwargs)
      self.preview_canvas.set_status_text(self.preview_status_text)

    def _get_selected_encoder_key(self) -> str:
      for k, rb in self.encoder_radios.items():
        if rb.isChecked():
          return k
      return DEFAULT_ENCODER

    def _set_selected_encoder_key(self, key: str):
      target = key if key in self.encoder_radios else DEFAULT_ENCODER
      self._updating_ui = True
      try:
        self.encoder_radios[target].setChecked(True)
      finally:
        self._updating_ui = False

    def _get_selected_size_mode(self) -> str:
      for k, rb in self.target_res_radios.items():
        if rb.isChecked():
          return k
      return "scale"

    def _has_audio_in_queue(self) -> bool:
      if not self.queue_items:
        return True
      for it in self.queue_items:
        if isinstance(it.media_extra, dict):
          if it.media_extra.get("has_audio"):
            return True
        elif is_video_media_path(it.path):
          return True
      return False

    def _update_audio_controls_state(self):
      if self.is_running or not self._has_audio_in_queue():
        self.combo_audio_mode.setEnabled(False)
        self.edit_audio_bitrate.setEnabled(False)
        return
      self.combo_audio_mode.setEnabled(True)
      mode = str(self.combo_audio_mode.currentData() or DEFAULT_AUDIO_MODE)
      self.edit_audio_bitrate.setEnabled(mode == "aac")

    def on_audio_mode_change(self, _idx: int = 0):
      if self._updating_ui:
        return
      self.saved_audio_mode = str(
          self.combo_audio_mode.currentData() or DEFAULT_AUDIO_MODE
      )
      self._update_audio_controls_state()

    def on_language_change(self, _idx: int = 0):
      if self._updating_ui:
        return
      new_lang = str(self.combo_lang.currentData() or DEFAULT_LANGUAGE)
      if new_lang == self.language:
        return
      self.language = new_lang
      self._apply_language()
      self._save_config()

    def _apply_language(self):
      cur_preset = str(self.combo_preset.currentData() or self.saved_preset)
      cur_conflict = str(
          self.combo_conflict.currentData() or self.saved_conflict_policy
      )
      cur_audio = str(
          self.combo_audio_mode.currentData() or self.saved_audio_mode
      )
      self._rebuild_option_maps()
      self.ui_font_family = resolve_qt_font_family(self.language)
      self._apply_unified_font(sync_metrics=False)

      self._updating_ui = True
      try:
        self.setWindowTitle(self.t("app_title", version=APP_VERSION))

        self.lbl_target_path.setText(self.t("lbl_target_path"))
        self.btn_browse.setText(self.t("btn_browse"))
        self.lbl_output_fps.setText(self.t("lbl_output_fps"))
        self.chk_auto_fps.setText(self.t("chk_same_fps"))
        self.chk_auto_crop.setText(self.t("chk_auto_crop"))
        self.chk_auto_crop.setToolTip(self.t("tip_auto_crop"))
        self.lbl_encoder.setText(self.t("lbl_encoder"))
        self.lbl_preset.setText(self.t("lbl_preset"))
        self.combo_preset.clear()
        for c in PRESET_KEYS:
          self.combo_preset.addItem(self._preset_code_to_label[c], c)
        self.combo_preset.setCurrentIndex(
            max(0, self.combo_preset.findData(cur_preset))
        )

        self.lbl_concurrency.setText(self.t("lbl_concurrency"))
        self.chk_avg_bitrate.setText(self.t("chk_avg_bitrate"))
        self.lbl_ffmpeg_args.setText(self.t("lbl_ffmpeg_args"))
        self.edit_ffmpeg_args.setToolTip(self.t("tip_ffmpeg_args"))
        self.lbl_audio.setText(self.t("lbl_audio"))
        self.combo_audio_mode.clear()
        for c in AUDIO_MODE_KEYS:
          self.combo_audio_mode.addItem(self._audio_code_to_label[c], c)
        self.combo_audio_mode.setCurrentIndex(
            max(0, self.combo_audio_mode.findData(cur_audio))
        )

        self.rb_scale.setText(self.t("lbl_scale"))
        self.lbl_target_res.setText(self.t("chk_target_res"))
        self.chk_keep_aspect.setText(self.t("chk_keep_aspect"))
        self.chk_delete.setText(self.t("chk_delete"))
        self.lbl_conflict.setText(self.t("lbl_conflict"))
        self.combo_conflict.clear()
        for c in CONFLICT_KEYS:
          self.combo_conflict.addItem(self._conflict_code_to_label[c], c)
        self.combo_conflict.setCurrentIndex(
            max(0, self.combo_conflict.findData(cur_conflict))
        )

        self.chk_preview.setText(self.t("chk_preview"))
        self.lbl_language.setText(self.t("lbl_language"))
        self.chk_exact_preview.setText(self.t("chk_exact_preview"))
        self.chk_upscale_preview.setText(self.t("chk_upscale_preview"))
        self.btn_preferences.setText(self.t("btn_preferences"))
        self.lbl_overall_prog.setText(self.t("lbl_overall_prog"))

        self._collapse_stop_options()
        if self.is_running:
          self.btn_start_pause.setText(
              self.t("btn_pause" if self.resume_event.is_set() else "btn_resume")
          )
        else:
          self.btn_start_pause.setText(self.t("btn_start"))

        self.preview_group.setTitle(f"{self.t('frame_preview')} [Qt]")
        self.btn_save_queue.setText(self.t("btn_save_queue"))
        self.btn_load_queue.setText(self.t("btn_load_queue"))
        self.btn_clear_done.setText(self.t("btn_clear_done"))
        self.btn_remove_selected.setText(self.t("btn_remove_selected"))
        self._update_merge_btn_state()
        self._update_audio_controls_state()
        self._sync_left_panel_metrics()

        if self._dir_display_state is not None:
          d_key, d_kw = self._dir_display_state
          self.edit_dir.setText(self.t(d_key, **d_kw))

        if self._overall_progress_active:
          self._apply_overall_progress_ui(
              self._overall_progress_pct, self._batch_last_eta_sec, active=True
          )
        elif self._batch_last_elapsed_sec is not None:
          self._finish_overall_progress_ui(
              completed=True, elapsed_sec=self._batch_last_elapsed_sec
          )

        for it in self.queue_items:
          if it.meta_raw is not None:
            w, h, fsize = it.meta_raw
            it.info_text, _ = format_webp_info_line(
                w, h, fsize, it.frame_durations,
                lang=self.language, media_extra=it.media_extra,
            )
        self.queue_model.notify_all_changed()
        self._update_queue_header()

        self.preview_status_text = self.t(
            self._preview_status_key, **self._preview_status_kwargs
        )
        self.preview_canvas.set_status_text(self.preview_status_text)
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
        self._refresh_preview_info_label()
      finally:
        self._updating_ui = False

    def open_preferences_dialog(self):
      dlg = PreferencesDialog(self)
      if dlg.exec() != int(QDialog.DialogCode.Accepted):
        return
      vals = dlg.get_values()
      del_changed = vals["delete_mode"] != self.delete_mode
      sort_changed = vals["file_sort_mode"] != self.file_sort_mode
      notify_changed = (
          vals["completion_notify_mode"] != self.completion_notify_mode
      )
      params_changed = vals["show_internal_params"] != self.show_internal_params

      self.delete_mode = vals["delete_mode"]
      self.file_sort_mode = vals["file_sort_mode"]
      self.completion_notify_mode = vals["completion_notify_mode"]
      self.show_internal_params = vals["show_internal_params"]
      self._save_config()

      if self.is_running:
        if del_changed:
          self.log(self.t("log_pref_delete_mode", mode=vals["delete_label"]))
        if sort_changed:
          self.log(self.t("log_pref_file_sort", mode=vals["sort_label"]))
        if notify_changed:
          self.log(
              self.t("log_pref_completion_notify", mode=vals["notify_label"])
          )
        if params_changed:
          st = self.t("state_on" if self.show_internal_params else "state_off")
          self.log(self.t("log_pref_show_internal", status=st))

    def _on_scale_slider_changed(self, step_val: int):
      self.scale_pct = max(10, min(200, int(step_val) * 10))
      self.lbl_scale_pct.setText(f"{self.scale_pct}%")
      self._update_merge_btn_state()
      self._refresh_selection_preview_output_size()

    def _update_size_controls_state(self):
      if self.is_running:
        self.rb_scale.setEnabled(False)
        self.scale_slider.setEnabled(False)
        self.lbl_scale_pct.setEnabled(False)
        for rb in self.target_res_radios.values():
          rb.setEnabled(False)
        self.chk_keep_aspect.setEnabled(False)
        return
      self.rb_scale.setEnabled(True)
      for rb in self.target_res_radios.values():
        rb.setEnabled(True)
      use_res = self._get_selected_size_mode() in TARGET_RESOLUTION_SPECS
      self.scale_slider.setEnabled(not use_res)
      self.lbl_scale_pct.setEnabled(not use_res)
      self.chk_keep_aspect.setEnabled(use_res)

    def on_select_size_mode(self):
      if self._updating_ui:
        return
      mode = self._get_selected_size_mode()
      if mode in TARGET_RESOLUTION_SPECS:
        self.use_target_res = True
        self.saved_target_res = mode
      else:
        self.use_target_res = False
      self._update_size_controls_state()
      self._update_merge_btn_state()
      self._refresh_selection_preview_output_size()

    def on_toggle_keep_aspect(self, checked: bool):
      self.target_res_keep_aspect = bool(checked)
      self._update_merge_btn_state()
      self._refresh_selection_preview_output_size()

    def browse_folder(self):
      initial = self.edit_dir.text().strip()
      start_dir = (
          initial
          if (
              initial
              and not initial.startswith("[")
              and is_volume_warm(Path(initial))
              and Path(initial).is_dir()
          )
          else ""
      )
      folder = QFileDialog.getExistingDirectory(self, "", start_dir)
      if folder:
        self._set_dir_real_text(folder)
        self.scan_target_dir()

    def _on_dir_entry_commit(self):
      if self.is_running:
        return
      path_str = self.edit_dir.text().strip()
      if path_str.startswith("["):
        return
      self.scan_target_dir()

    def _get_effective_output_fps(self) -> int:
      try:
        val = int(self.edit_fps.text().strip())
        if val > 0:
          return val
      except ValueError:
        pass
      try:
        fb = int(self.saved_fps)
        if fb > 0:
          return fb
      except (TypeError, ValueError):
        pass
      return 30

    def _notify_selection_preview_speed_changed(self):
      auto_fps = bool(self.chk_auto_fps.isChecked())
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

    def _on_fps_text_changed(self, text: str):
      if self.is_running:
        return
      try:
        val = int(text.strip())
        if val > 0:
          self.saved_fps = str(val)
          self._notify_selection_preview_speed_changed()
      except ValueError:
        pass

    def on_toggle_auto_fps(self, checked: bool):
      self.auto_source_fps = bool(checked)
      self._notify_selection_preview_speed_changed()

    def on_toggle_auto_crop(self, checked: bool):
      new_val = bool(checked)
      self.auto_crop = new_val
      with self._sel_preview_lock:
        if self._sel_preview_auto_crop != new_val:
          self._sel_preview_auto_crop = new_val
          self._sel_preview_crop_ver += 1
          self._sel_preview_cond.notify_all()

    def on_toggle_avg_bitrate(self, checked: bool):
      self.use_avg_bitrate = bool(checked)
      if not self.is_running:
        self.edit_avg_bitrate.setEnabled(self.use_avg_bitrate)

    def on_toggle_delete(self, checked: bool):
      self.delete_after_convert = bool(checked)
      if self.is_running:
        st = self.t("state_on" if self.delete_after_convert else "state_off")
        self.log(self.t("log_toggle_delete", status=st))

    def on_toggle_preview(self, checked: bool):
      if self._preview_forced_off or self._updating_ui:
        return
      self.enable_preview = bool(checked)
      self._user_enable_preview = self.enable_preview
      self.chk_exact_preview.setEnabled(self.enable_preview)
      self.chk_upscale_preview.setEnabled(self.enable_preview)
      self._sync_preview_pane_visibility()
      if self.is_running:
        st = self.t("state_on" if self.enable_preview else "state_off")
        self.log(self.t("log_toggle_preview", status=st))

      if not self.enable_preview:
        self._preview_timer.stop()
        with self.preview_lock:
          self._latest_preview_frame = None
        self.current_frame_entry = None
        self._displayed_frame_id = None
        if self.preview_active:
          self._set_preview_status("preview_disabled")
          self.preview_canvas.clear_frame(self.preview_status_text)
          self._refresh_preview_info_label()
      elif self._preview_mode == "selection" and not self.is_running:
        self._sync_selection_preview(force_restart=True)
      elif self.preview_active:
        self._set_preview_status("preview_loading")
        self._adjust_window_size_for_preview()
        self._update_conv_preview_max_size()
        self.preview_canvas.clear_frame(self.preview_status_text)
        self._refresh_preview_info_label()
        if not self._preview_timer.isActive():
          self._preview_timer.start(
              max(16, int(round(1000.0 / CONV_PREVIEW_MAX_FPS)))
          )

    def on_toggle_exact_preview(self, checked: bool):
      if self._preview_forced_off or self._updating_ui:
        return
      self.exact_preview_size = bool(checked)
      if self.exact_preview_size and self.chk_upscale_preview.isChecked():
        self._updating_ui = True
        try:
          self.upscale_preview = False
          self.chk_upscale_preview.setChecked(False)
        finally:
          self._updating_ui = False
      if self.is_running and self.enable_preview:
        st = self.t("state_on" if self.exact_preview_size else "state_off")
        self.log(self.t("log_toggle_exact", status=st))
      if self.preview_active and self.enable_preview:
        self._adjust_window_size_for_preview()
        self._update_conv_preview_max_size()
        self._refresh_current_preview_display()
      else:
        self._update_conv_preview_max_size()

    def on_toggle_upscale_preview(self, checked: bool):
      if self._preview_forced_off or self._updating_ui:
        return
      self.upscale_preview = bool(checked)
      if self.upscale_preview and self.chk_exact_preview.isChecked():
        self._updating_ui = True
        try:
          self.exact_preview_size = False
          self.chk_exact_preview.setChecked(False)
        finally:
          self._updating_ui = False
      if self.is_running and self.enable_preview:
        st = self.t("state_on" if self.upscale_preview else "state_off")
        self.log(self.t("log_toggle_upscale", status=st))
      if self.preview_active and self.enable_preview:
        self._update_conv_preview_max_size()
        self._refresh_current_preview_display()
      else:
        self._update_conv_preview_max_size()

    def on_select_encoder(self, key: str):
      if self._updating_ui:
        return
      self._user_picked_encoder = True
      if key != "cpu" and key not in self._available_hw_encoders:
        self._set_selected_encoder_key(DEFAULT_ENCODER)
        key = DEFAULT_ENCODER
      self.saved_encoder = key

    def _update_encoder_radios_state(self):
      for key, rb in self.encoder_radios.items():
        if self.is_running:
          rb.setEnabled(False)
        elif key == "cpu":
          rb.setEnabled(True)
        else:
          rb.setEnabled(key in self._available_hw_encoders)

    def on_concurrency_change(self, text: str):
      try:
        new_conc = max(1, min(4, int(text.strip())))
      except ValueError:
        return
      self.saved_concurrency = new_conc
      if not self.is_running and not self._closing:
        self._schedule_mp_pool_prewarm(new_conc)

    def _start_initial_mp_prewarm(self):
      if self._closing or self.is_running:
        return
      if self.saved_concurrency > 1:
        self._schedule_mp_pool_prewarm(self.saved_concurrency)

    def _start_hw_encoder_probe(self):
      if self._closing:
        return
      if self.is_running:
        QTimer.singleShot(500, self._start_hw_encoder_probe)
        return

      def _worker():
        try:
          _ensure_av()
        except Exception:
          pass
        detected = probe_hardware_encoders(ENCODER_KEYS)
        av_ver = (
            str(getattr(av, "__version__", "") or "") if is_av_loaded() else ""
        )
        self._call_ui(
            lambda d=detected, v=av_ver: self._apply_hw_probe_result(d, av_ver=v)
        )

      threading.Thread(target=_worker, daemon=True).start()

    def _apply_hw_probe_result(
        self, detected: dict[str, dict[str, object]], av_ver: str = ""
    ):
      prev_cached = dict(self._available_hw_encoders)
      had_cache = self._hw_cache_loaded
      prev_av_ver = self._cached_hw_av_ver

      self._available_hw_encoders = dict(detected)
      self._hw_probe_done = True
      self._hw_cache_loaded = True
      if av_ver:
        self._cached_hw_av_ver = av_ver

      if not self.is_running and not self._user_picked_encoder:
        if (
            self.saved_encoder == "cpu"
            or self.saved_encoder in self._available_hw_encoders
        ):
          self._set_selected_encoder_key(self.saved_encoder)
        else:
          self._set_selected_encoder_key(DEFAULT_ENCODER)
      else:
        cur = self._get_selected_encoder_key()
        if cur != "cpu" and cur not in self._available_hw_encoders:
          self._set_selected_encoder_key(DEFAULT_ENCODER)
      self._update_encoder_radios_state()

      if (
          not had_cache
          or detected != prev_cached
          or (av_ver and av_ver != prev_av_ver)
      ):
        self._save_config()

      if not self.is_running and not self._closing:
        if self.saved_concurrency > 1:
          with self._mp_pool_lock:
            pool_ready = (
                sum(
                    1
                    for p, c in self._mp_pool.values()
                    if p is not None and c is not None and p.is_alive()
                )
                >= self.saved_concurrency
            )
          if not pool_ready:
            self._schedule_mp_pool_prewarm(self.saved_concurrency)

    def _schedule_mp_pool_prewarm(self, target_count: int):
      self._mp_prewarm_gen += 1
      gen = self._mp_prewarm_gen
      target = max(1, min(4, int(target_count)))

      def _prewarm_worker():
        if self._closing or self.is_running:
          return
        if target <= 1:
          with self._mp_pool_lock:
            if self._closing or self.is_running or gen != self._mp_prewarm_gen:
              return
          self._shutdown_mp_pool(timeout=1.0)
          return
        self._prepare_mp_pool(
            target, max_keep=target, is_prewarm=True, prewarm_gen=gen
        )

      threading.Thread(target=_prewarm_worker, daemon=True).start()

    def log(
        self,
        message: str,
        level: str | None = None,
        path: Path | str | None = None,
    ):
      def _append():
        self.log_box.append_entry(message, level=level, path=path)

      self._call_ui(_append)

    def _tick_freeze_watchdog(self):
      if not self._freeze_watchdog_active or self._closing:
        self._disarm_freeze_watchdog()
        return
      fh = self._crash_fh
      if fh is None or getattr(fh, "closed", True):
        self._disarm_freeze_watchdog()
        return
      try:
        faulthandler.dump_traceback_later(12.0, repeat=True, file=fh)
      except (AttributeError, OSError, RuntimeError):
        self._disarm_freeze_watchdog()

    def _arm_freeze_watchdog(self):
      fh = self._crash_fh
      if self._closing or fh is None or getattr(fh, "closed", True):
        return
      self._freeze_watchdog_active = True
      if not self._freeze_watchdog_timer.isActive():
        self._freeze_watchdog_timer.start()
      try:
        faulthandler.dump_traceback_later(12.0, repeat=True, file=fh)
      except (AttributeError, OSError, RuntimeError):
        self._disarm_freeze_watchdog()

    def _disarm_freeze_watchdog(self):
      self._freeze_watchdog_active = False
      if hasattr(self, "_freeze_watchdog_timer") and self._freeze_watchdog_timer.isActive():
        self._freeze_watchdog_timer.stop()
      try:
        faulthandler.cancel_dump_traceback_later()
      except (AttributeError, OSError, RuntimeError):
        pass

    def set_controls_state(self, running: bool):
      def _update():
        self.is_running = running
        en = not running
        self.edit_dir.setEnabled(en)
        self.btn_browse.setEnabled(en)
        self.edit_fps.setEnabled(en)
        self.chk_auto_fps.setEnabled(en)
        self.chk_auto_crop.setEnabled(en)
        self._update_encoder_radios_state()
        self.combo_preset.setEnabled(en)
        self.combo_concurrency.setEnabled(en)
        self.chk_avg_bitrate.setEnabled(en)
        self.edit_avg_bitrate.setEnabled(
            en and self.chk_avg_bitrate.isChecked()
        )
        self.edit_ffmpeg_args.setEnabled(en)
        self._update_audio_controls_state()
        self.combo_conflict.setEnabled(en)
        self._update_size_controls_state()

        if running:
          pause_txt = self.t(
              "btn_pause" if self.resume_event.is_set() else "btn_resume"
          )
          btn_en = not self.stop_event.is_set()
          self.btn_start_pause.setEnabled(btn_en)
          self.btn_start_pause.setText(pause_txt)
          self._collapse_stop_options()
          self.btn_stop.setEnabled(btn_en)
          self.btn_stop.setText(
              self.t("btn_stop_scheduled")
              if self._stop_after_current
              else self.t("btn_stop")
          )
          self._update_queue_toolbar_states()
          if self._preview_forced_off:
            self._updating_ui = True
            try:
              self.chk_preview.setChecked(False)
            finally:
              self._updating_ui = False
            self.chk_preview.setEnabled(False)
            self.chk_exact_preview.setEnabled(False)
            self.chk_upscale_preview.setEnabled(False)
          else:
            self.chk_preview.setEnabled(True)
            self.chk_exact_preview.setEnabled(self.enable_preview)
            self.chk_upscale_preview.setEnabled(self.enable_preview)
          self._sync_preview_pane_visibility()
          self._arm_freeze_watchdog()
        else:
          if self._preview_forced_off:
            self._preview_forced_off = False
            self.enable_preview = self._user_enable_preview
            self._updating_ui = True
            try:
              self.chk_preview.setChecked(self._user_enable_preview)
            finally:
              self._updating_ui = False
          self.chk_preview.setEnabled(True)
          self.chk_exact_preview.setEnabled(self.enable_preview)
          self.chk_upscale_preview.setEnabled(self.enable_preview)
          self._sync_preview_pane_visibility()
          self._collapse_stop_options()
          self.btn_start_pause.setEnabled(True)
          self.btn_start_pause.setText(self.t("btn_start"))
          self.btn_stop.setEnabled(False)
          self.btn_stop.setText(self.t("btn_stop"))
          self._update_queue_toolbar_states()
          self._priority_guard.leave_conversion()
          self._disarm_freeze_watchdog()

      self._call_ui(_update)

    # ================= 待轉檔清單：選取、右鍵選單、重排與合併群組 =================
    def _format_queue_name_row(self, status: str, display_name: str) -> str:
      prefix = QUEUE_STATUS_STYLE.get(status, ("", "", "#666666"))[0]
      if status == "skipped":
        return f"{prefix}{self.t('status_skipped_tag')}{display_name}"
      return f"{prefix}{display_name}"

    def _rebuild_queue_index_cache(self):
      """重建待轉檔清單與合併群組之 O(1) 索引快取"""
      id_to_row = {it.item_id: i for i, it in enumerate(self.queue_items)}
      item_to_gid: dict[int, int] = {}
      gid_to_rows: dict[int, tuple[int, ...]] = {}
      gid_to_bounds: dict[int, tuple[int, int]] = {}
      for gid, grp in self.merge_groups.items():
        rows = tuple(
            sorted(id_to_row[iid] for iid in grp["item_ids"] if iid in id_to_row)
        )
        if rows:
          gid_to_rows[gid] = rows
          gid_to_bounds[gid] = (rows[0], rows[-1])
          for r in rows:
            item_to_gid[self.queue_items[r].item_id] = gid
      self._id_to_row = id_to_row
      self._item_id_to_gid = item_to_gid
      self._gid_to_rows = gid_to_rows
      self._gid_to_bounds = gid_to_bounds
      if (
          self._stop_marker_after_id is not None
          and self._stop_marker_after_id not in id_to_row
      ):
        self._stop_marker_after_id = None

    def _set_stop_marker_after_id(self, item_id: int | None):
      if self._stop_marker_after_id == item_id:
        return
      self._stop_marker_after_id = item_id
      if hasattr(self, "queue_view"):
        self.queue_view.scheduleDelayedItemsLayout()
        self.queue_view.viewport().update()

    def _find_queue_index_by_id(self, item_id: int) -> int | None:
      idx = self._id_to_row.get(item_id)
      if (
          idx is not None
          and 0 <= idx < len(self.queue_items)
          and self.queue_items[idx].item_id == item_id
      ):
        return idx
      for i, it in enumerate(self.queue_items):
        if it.item_id == item_id:
          self._id_to_row[item_id] = i
          return i
      return None

    def _get_selected_file_indices(self) -> list[int]:
      sm = self.queue_view.selectionModel()
      if sm is None:
        return []
      rows = sorted({
          idx.row()
          for idx in sm.selectedRows()
          if 0 <= idx.row() < len(self.queue_items)
      })
      return rows

    def _select_rows(
        self,
        rows: list[int] | tuple[int, ...] | set[int],
        active_row: int | None = None,
        anchor_row: int | None = None,
        sync_preview: bool = True,
    ):
      sm = self.queue_view.selectionModel()
      if sm is None:
        return
      n = len(self.queue_items)
      valid = sorted({r for r in rows if 0 <= r < n})
      sel = QItemSelection()
      if valid:
        r_start = valid[0]
        r_prev = valid[0]
        for r in valid[1:]:
          if r == r_prev + 1:
            r_prev = r
          else:
            sel.select(
                self.queue_model.index(r_start, 0),
                self.queue_model.index(r_prev, 0),
            )
            r_start = r_prev = r
        sel.select(
            self.queue_model.index(r_start, 0),
            self.queue_model.index(r_prev, 0),
        )
      prev_block = sm.blockSignals(True)
      try:
        sm.select(
            sel,
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows,
        )
        if active_row is not None and 0 <= active_row < n:
          sm.setCurrentIndex(
              self.queue_model.index(active_row, 0),
              QItemSelectionModel.SelectionFlag.NoUpdate,
          )
        elif valid:
          sm.setCurrentIndex(
              self.queue_model.index(valid[0], 0),
              QItemSelectionModel.SelectionFlag.NoUpdate,
          )
      finally:
        sm.blockSignals(prev_block)
      if anchor_row is not None and 0 <= anchor_row < n:
        self._selection_anchor_row = anchor_row
      elif active_row is not None and 0 <= active_row < n:
        self._selection_anchor_row = active_row
      elif not valid:
        self._selection_anchor_row = None
      self.queue_view.viewport().update()
      self._update_remove_btn_state()
      self._update_merge_btn_state()
      if sync_preview:
        self._sync_selection_preview()

    def _select_item_ids(self, item_ids: set[int], sync_preview: bool = True):
      rows = [
          i for i, it in enumerate(self.queue_items) if it.item_id in item_ids
      ]
      self._select_rows(
          rows, active_row=(rows[0] if rows else None), sync_preview=sync_preview
      )

    def _clear_queue_selection(self, stop_preview: bool = True):
      self._selection_anchor_row = None
      sm = self.queue_view.selectionModel()
      if sm is not None and sm.hasSelection():
        sm.clearSelection()
      self._update_remove_btn_state()
      self._update_merge_btn_state()
      if stop_preview and not self.is_running:
        self._stop_selection_preview(clear_canvas=True)

    def _on_queue_selection_changed(self, _sel=None, _desel=None):
      self._update_remove_btn_state()
      self._update_merge_btn_state()
      self.queue_view.viewport().update()
      if not self.queue_view._drag_active and not self._marquee_active:
        sm = self.queue_view.selectionModel()
        if sm is not None:
          if not sm.hasSelection():
            self._selection_anchor_row = None
          else:
            shift_held = bool(
                QApplication.keyboardModifiers()
                & Qt.KeyboardModifier.ShiftModifier
            )
            if not shift_held or self._selection_anchor_row is None:
              cur_idx = sm.currentIndex()
              if cur_idx.isValid() and 0 <= cur_idx.row() < len(self.queue_items):
                self._selection_anchor_row = cur_idx.row()
        self._sync_selection_preview()

    # ----------------- 全視窗跨頁框選引擎 -----------------
    @staticmethod
    def _is_widget_inside(widget: QWidget | None, ancestor: QWidget | None) -> bool:
      if widget is None or ancestor is None:
        return False
      cur = widget
      while cur is not None:
        if cur is ancestor:
          return True
        cur = cur.parentWidget()
      return False

    def _is_widget_in_queue_area(self, widget: QWidget | None) -> bool:
      return self._is_widget_inside(widget, self.queue_group)

    def _is_widget_preview_hot_control(self, widget: QWidget | None) -> bool:
      """待機預覽即時熱切換例外控制項：點擊這些元件時不取消選取與待機預覽"""
      if widget is None:
        return False
      if self._is_widget_inside(widget, self.video_timeline_bar):
        return True
      hot_widgets = (
          self.lbl_output_fps,
          self.edit_fps,
          self.chk_auto_fps,
          self.rb_scale,
          self.scale_slider,
          self.lbl_scale_pct,
          self.lbl_target_res,
          *self.target_res_radios.values(),
          self.chk_auto_crop,
          self.chk_keep_aspect,
          self.chk_exact_preview,
          self.chk_upscale_preview,
          self.lbl_ffmpeg_args,
          self.edit_ffmpeg_args,
      )
      return any(self._is_widget_inside(widget, hw) for hw in hot_widgets)

    def _can_start_marquee_on_widget(self, widget: QWidget | None) -> bool:
      """判斷點擊起點是否為允許啟動清單框選的非互動空白區域（含預覽畫布、群組外框與間距）"""
      if not isinstance(widget, QWidget) or widget.window() is not self:
        return False
      excluded_types = (
          QAbstractButton,
          QComboBox,
          QSlider,
          QLineEdit,
          QPlainTextEdit,
          QScrollBar,
          QMenu,
          QSplitterHandle,
          PercentProgressBar,
          QListWidget,
          QListView,
      )
      cur: QWidget | None = widget
      while cur is not None:
        if (
            cur is self.queue_view
            or cur is self.video_timeline_bar
            or cur is self.log_box
            or cur is getattr(self, "_marquee_overlay", None)
        ):
          return False
        if isinstance(cur, excluded_types):
          return False
        if cur is self:
          break
        cur = cur.parentWidget()
      return True

    def _build_queue_virtual_layout(
        self,
    ) -> tuple[list[float], list[float], list[float], float]:
      """計算待轉檔清單全部項目之虛擬內容像素座標：(row_tops, card_tops, card_bots, content_h)"""
      n = len(self.queue_items)
      if n <= 0:
        return [], [], [], 0.0
      _, _, _, _, base_h = self.queue_delegate._row_metrics()
      pad_h = QueueItemDelegate.MERGE_PAD_H

      first_rows = {b[0] for b in self._gid_to_bounds.values()}
      last_rows = {b[1] for b in self._gid_to_bounds.values()}

      row_tops: list[float] = []
      card_tops: list[float] = []
      card_bots: list[float] = []
      y = 0.0
      base_f = float(base_h)
      pad_f = float(pad_h)
      stop_h = float(QueueItemDelegate.STOP_MARKER_H)
      stop_id = self._stop_marker_after_id
      for r_idx in range(n):
        top_pad = pad_f if r_idx in first_rows else 0.0
        bot_pad = pad_f if r_idx in last_rows else 0.0
        stop_pad = (
            stop_h
            if (stop_id is not None and self.queue_items[r_idx].item_id == stop_id)
            else 0.0
        )
        row_tops.append(y)
        card_tops.append(y + top_pad)
        card_bots.append(y + top_pad + base_f)
        y += base_f + top_pad + bot_pad + stop_pad
      return row_tops, card_tops, card_bots, y

    def _get_queue_scroll_origin_y(self, row_tops: list[float]) -> float:
      """取得清單視口頂端對應之虛擬內容 Y 座標（以實際可見列零誤差校正）"""
      sb = self.queue_view.verticalScrollBar()
      fallback_y = float(sb.value()) if sb is not None else 0.0
      if not row_tops:
        return fallback_y
      vp = self.queue_view.viewport()
      if vp.height() <= 0:
        return fallback_y
      idx = self.queue_view.indexAt(QPoint(4, 2))
      if not idx.isValid():
        idx = self.queue_view.indexAt(QPoint(4, min(vp.height() - 1, 20)))
      if idx.isValid() and 0 <= idx.row() < len(row_tops):
        vr = self.queue_view.visualRect(idx)
        if vr.isValid() and vr.height() > 0:
          return row_tops[idx.row()] - float(vr.top())
      return fallback_y

    def _cancel_marquee_autoscroll(self):
      self._marquee_autoscroll_timer.stop()
      self._marquee_autoscroll_step = 0
      self._marquee_autoscroll_delay = 0
      self._marquee_autoscroll_dir = 0

    def _cancel_marquee_selection(self, restore_prev: bool = False):
      was_active = self._marquee_active
      prev_sel = set(self._marquee_orig_selected) if restore_prev else None
      self._cancel_marquee_autoscroll()
      self._marquee_pending = False
      self._marquee_active = False
      self._marquee_started_in_listbox = False
      self._marquee_anchor_outside = None
      self._marquee_scrolled = False
      self._marquee_base_selected = set()
      self._marquee_orig_selected = set()
      self._marquee_last_selected = None
      self._marquee_vlayout = None
      self._in_marquee_update = False
      self._in_marquee_autoscroll = False
      if hasattr(self, "_marquee_overlay"):
        self._marquee_overlay.hide_box()
      if was_active and prev_sel is not None:
        self._select_rows(
            sorted(prev_sel),
            active_row=(min(prev_sel) if prev_sel else None),
            anchor_row=(min(prev_sel) if prev_sel else None),
            sync_preview=True,
        )

    def _begin_marquee_pending(
        self,
        start_global: QPoint,
        ctrl_held: bool = False,
        started_in_listbox: bool = False,
        orig_selected: set[int] | None = None,
    ):
      """記錄全視窗框選起點（未超過 4px 拖曳門檻前不顯示藍框，保留單純點擊行為）"""
      if not self.queue_items:
        return
      vlayout = self._build_queue_virtual_layout()
      row_tops = vlayout[0]
      if not row_tops:
        return

      vp = self.queue_view.viewport()
      vp_tl = vp.mapToGlobal(QPoint(0, 0))
      vp_h = vp.height()
      scroll_origin_y = self._get_queue_scroll_origin_y(row_tops)
      start_vp_y = float(start_global.y() - vp_tl.y())

      if start_vp_y < 0.0:
        anchor_vy = scroll_origin_y
        anchor_outside: str | None = "above"
      elif start_vp_y > float(vp_h):
        anchor_vy = scroll_origin_y + float(vp_h)
        anchor_outside = "below"
      else:
        anchor_vy = scroll_origin_y + start_vp_y
        anchor_outside = None

      cur_sel = (
          set(orig_selected)
          if orig_selected is not None
          else set(self._get_selected_file_indices())
      )
      self.queue_view.cancel_drag()
      self._cancel_marquee_autoscroll()
      self._marquee_pending = True
      self._marquee_active = False
      self._marquee_started_in_listbox = bool(started_in_listbox)
      self._marquee_start_global = QPoint(start_global)
      self._marquee_cur_global = QPoint(start_global)
      self._marquee_anchor_vy = anchor_vy
      self._marquee_anchor_outside = anchor_outside
      self._marquee_scrolled = False
      self._marquee_ctrl_held = bool(ctrl_held)
      self._marquee_orig_selected = set(cur_sel)
      self._marquee_base_selected = set(cur_sel) if ctrl_held else set()
      self._marquee_last_selected = None
      self._marquee_vlayout = vlayout

    def _draw_marquee_box(self):
      """繪製覆蓋整個主視窗的檔案總管風格半透明藍框（清單捲動時起點自動延伸貼齊邊界）"""
      if not self._marquee_active or not hasattr(self, "_marquee_overlay"):
        return
      win_rect = self.rect()
      if win_rect.width() <= 2 or win_rect.height() <= 2:
        return

      vis_start_y_global = self._marquee_start_global.y()
      if self._marquee_scrolled and self._marquee_anchor_outside is None:
        vlayout = self._marquee_vlayout or self._build_queue_virtual_layout()
        row_tops = vlayout[0]
        if row_tops:
          vp = self.queue_view.viewport()
          vp_tl = vp.mapToGlobal(QPoint(0, 0))
          vp_h = vp.height()
          scroll_origin_y = self._get_queue_scroll_origin_y(row_tops)
          anchor_vp_y = self._marquee_anchor_vy - scroll_origin_y
          clamped_vp_y = max(0.0, min(float(vp_h), anchor_vp_y))
          vis_start_y_global = int(round(vp_tl.y() + clamped_vp_y))

      p0 = self.mapFromGlobal(
          QPoint(self._marquee_start_global.x(), vis_start_y_global)
      )
      p1 = self.mapFromGlobal(self._marquee_cur_global)
      x0 = max(0, min(win_rect.width() - 2, min(p0.x(), p1.x())))
      x1 = max(0, min(win_rect.width() - 1, max(p0.x(), p1.x())))
      y0 = max(0, min(win_rect.height() - 2, min(p0.y(), p1.y())))
      y1 = max(0, min(win_rect.height() - 1, max(p0.y(), p1.y())))
      rect = QRect(x0, y0, max(2, x1 - x0 + 1), max(2, y1 - y0 + 1))
      self._marquee_overlay.show_rect(rect)

    def _update_marquee_selection(self) -> tuple[int, int]:
      """依目前框選虛擬內容範圍更新清單選取，並回傳超界自動捲動參數 (step, delay_ms)"""
      if (
          not self._marquee_active
          or not self.queue_items
          or self._in_marquee_update
      ):
        return 0, 0
      self._in_marquee_update = True
      try:
        return self._update_marquee_selection_inner()
      finally:
        self._in_marquee_update = False

    def _update_marquee_selection_inner(self) -> tuple[int, int]:
      if self._marquee_vlayout is None or len(self._marquee_vlayout[0]) != len(
          self.queue_items
      ):
        self._marquee_vlayout = self._build_queue_virtual_layout()
      row_tops, card_tops, card_bots, content_h = self._marquee_vlayout
      if not row_tops:
        return 0, 0

      vp = self.queue_view.viewport()
      vp_tl = vp.mapToGlobal(QPoint(0, 0))
      vp_w = vp.width()
      vp_h = vp.height()
      if vp_w <= 0 or vp_h <= 0:
        return 0, 0

      sb = self.queue_view.verticalScrollBar()
      at_top = sb is None or sb.value() <= sb.minimum()
      at_bot = sb is None or sb.value() >= sb.maximum()
      scroll_origin_y = self._get_queue_scroll_origin_y(row_tops)

      vp_x0 = float(vp_tl.x())
      vp_x1 = vp_x0 + float(vp_w)
      box_x0 = float(
          min(self._marquee_start_global.x(), self._marquee_cur_global.x())
      )
      box_x1 = float(
          max(self._marquee_start_global.x(), self._marquee_cur_global.x())
      )
      cur_vp_y = float(self._marquee_cur_global.y() - vp_tl.y())

      vis_top_vy = scroll_origin_y
      vis_bot_vy = scroll_origin_y + float(vp_h)
      anchor_vy = self._marquee_anchor_vy

      if cur_vp_y < 0.0:
        cur_vy = 0.0 if at_top else vis_top_vy
      elif cur_vp_y > float(vp_h):
        cur_vy = max(vis_bot_vy, content_h) if at_bot else vis_bot_vy
      else:
        cur_vy = scroll_origin_y + cur_vp_y

      vertical_intersects = True
      if self._marquee_anchor_outside == "above":
        if cur_vp_y < 0.0 and vis_top_vy <= anchor_vy:
          vertical_intersects = False
      elif self._marquee_anchor_outside == "below":
        if cur_vp_y > float(vp_h) and vis_bot_vy >= anchor_vy:
          vertical_intersects = False

      horiz_overlap = (box_x1 >= vp_x0) and (box_x0 <= vp_x1)
      touched: set[int] = set()
      if horiz_overlap and vertical_intersects:
        vy_lo = min(anchor_vy, cur_vy)
        vy_hi = max(anchor_vy, cur_vy)
        if vy_hi >= 0.0 and vy_lo < content_h:
          if vy_hi == vy_lo:
            lo_i = bisect.bisect_right(card_bots, vy_lo)
            hi_i = bisect.bisect_right(card_tops, vy_lo) - 1
          else:
            lo_i = bisect.bisect_right(card_bots, vy_lo)
            hi_i = bisect.bisect_left(card_tops, vy_hi) - 1
          lo_i = max(0, lo_i)
          hi_i = min(len(row_tops) - 1, hi_i)
          if lo_i <= hi_i:
            touched = set(range(lo_i, hi_i + 1))

      target_sel = (
          (self._marquee_base_selected ^ touched)
          if self._marquee_ctrl_held
          else touched
      )
      if target_sel != self._marquee_last_selected:
        self._marquee_last_selected = set(target_sel)
        if target_sel:
          sel_touched = touched & target_sel
          ref_set = sel_touched if sel_touched else target_sel
          act_idx = max(ref_set) if cur_vy >= anchor_vy else min(ref_set)
          anc_idx = min(ref_set) if cur_vy >= anchor_vy else max(ref_set)
        else:
          act_idx = None
          anc_idx = None
        self._select_rows(
            sorted(target_sel),
            active_row=act_idx,
            anchor_row=anc_idx,
            sync_preview=False,
        )

      if not horiz_overlap:
        return 0, 0
      if cur_vp_y < 0.0:
        if at_top:
          return 0, 0
        if self._marquee_anchor_outside == "above" and vis_top_vy <= anchor_vy:
          return 0, 0
        step, delay_ms = compute_drag_autoscroll(int(round(cur_vp_y)), vp_h)
        return (step, delay_ms) if step < 0 else (0, 0)
      if cur_vp_y > float(vp_h):
        if at_bot:
          return 0, 0
        if self._marquee_anchor_outside == "below" and vis_bot_vy >= anchor_vy:
          return 0, 0
        step, delay_ms = compute_drag_autoscroll(int(round(cur_vp_y)), vp_h)
        return (step, delay_ms) if step > 0 else (0, 0)
      return 0, 0

    def _marquee_autoscroll_tick(self):
      self._marquee_autoscroll_delay = 0
      self._marquee_autoscroll_dir = 0
      if (
          not self._marquee_active
          or self.queue_view._drag_active
          or self.queue_view._drag_pending
      ):
        return
      self._in_marquee_autoscroll = True
      try:
        step, delay_ms = self._update_marquee_selection()
        if step == 0:
          self._draw_marquee_box()
          return
        sb = self.queue_view.verticalScrollBar()
        can_scroll = sb is not None and (
            (step < 0 and sb.value() > sb.minimum())
            or (step > 0 and sb.value() < sb.maximum())
        )
        if can_scroll and sb is not None:
          sb.setValue(sb.value() + step * 18)
          self._marquee_scrolled = True
          self._update_marquee_selection()
          self._draw_marquee_box()
          self._marquee_autoscroll_step = step
          self._marquee_autoscroll_delay = delay_ms
          self._marquee_autoscroll_dir = -1 if step < 0 else 1
          self._marquee_autoscroll_timer.start(delay_ms)
        else:
          self._update_marquee_selection()
          self._draw_marquee_box()
      finally:
        self._in_marquee_autoscroll = False

    def _on_marquee_scrolled(self):
      if (
          not self._marquee_active
          or self._in_marquee_autoscroll
          or self._in_marquee_update
      ):
        return
      self._marquee_scrolled = True
      self._update_marquee_selection()
      self._draw_marquee_box()

    def _on_marquee_motion(self, cur_global: QPoint):
      if not self._marquee_pending and not self._marquee_active:
        return
      self._marquee_cur_global = QPoint(cur_global)
      if not self._marquee_active:
        dx = abs(self._marquee_cur_global.x() - self._marquee_start_global.x())
        dy = abs(self._marquee_cur_global.y() - self._marquee_start_global.y())
        if dx < 4 and dy < 4:
          return
        self._marquee_active = True

      step, delay_ms = self._update_marquee_selection()
      self._draw_marquee_box()
      if step == 0:
        self._cancel_marquee_autoscroll()
      else:
        step_dir = -1 if step < 0 else 1
        if (
            not self._marquee_autoscroll_timer.isActive()
            or step_dir != self._marquee_autoscroll_dir
            or delay_ms < self._marquee_autoscroll_delay
        ):
          self._cancel_marquee_autoscroll()
          self._marquee_autoscroll_step = step
          self._marquee_autoscroll_delay = delay_ms
          self._marquee_autoscroll_dir = step_dir
          self._marquee_autoscroll_timer.start(delay_ms)

    def _on_marquee_release(self, cur_global: QPoint | None):
      if not self._marquee_pending and not self._marquee_active:
        return
      was_active = self._marquee_active
      if was_active and cur_global is not None:
        self._marquee_cur_global = QPoint(cur_global)
        self._update_marquee_selection()
      self._cancel_marquee_selection(restore_prev=False)
      if was_active:
        if self._get_selected_file_indices():
          self.queue_view.setFocus()
        self._sync_selection_preview()

    def eventFilter(self, obj, event):
      etype = event.type()

      if etype == QEvent.Type.WindowDeactivate and obj is self:
        if self._stop_expanded:
          self._collapse_stop_options()
        if self._marquee_pending or self._marquee_active:
          self._cancel_marquee_selection(restore_prev=False)
        return False

      if etype == QEvent.Type.Resize and obj is self and self._stop_expanded:
        self._collapse_stop_options()
        return False

      if etype == QEvent.Type.KeyPress:
        if event.key() == Qt.Key.Key_Escape:
          if self._stop_expanded:
            self._collapse_stop_options()
            event.accept()
            return True
          if self._marquee_pending or self._marquee_active:
            self._cancel_marquee_selection(restore_prev=True)
            event.accept()
            return True
        return False

      if etype == QEvent.Type.Wheel and self._marquee_active:
        if isinstance(obj, QWidget) and obj.window() is self:
          sb = self.queue_view.verticalScrollBar()
          if sb is not None:
            dy = event.angleDelta().y()
            if dy != 0:
              # sb.setValue 會同步觸發 scrollContentsBy -> _on_marquee_scrolled()，勿重複呼叫
              sb.setValue(sb.value() - int(round(dy * 0.5)))
              event.accept()
              return True
        return False

      if etype == QEvent.Type.MouseMove:
        if (
            (self._marquee_pending or self._marquee_active)
            and not self.queue_view._drag_pending
            and not self.queue_view._drag_active
            and not self.queue_view._stop_drag_pending
            and not self.queue_view._stop_drag_active
        ):
          if not (event.buttons() & Qt.MouseButton.LeftButton):
            self._on_marquee_release(None)
            return False
          self._on_marquee_motion(_event_global_pos(event))
          if self._marquee_active:
            event.accept()
            return True
        return False

      if etype == QEvent.Type.MouseButtonRelease:
        if (
            event.button() == Qt.MouseButton.LeftButton
            and (self._marquee_pending or self._marquee_active)
            and not self.queue_view._drag_pending
            and not self.queue_view._drag_active
            and not self.queue_view._stop_drag_pending
            and not self.queue_view._stop_drag_active
        ):
          was_active = self._marquee_active
          self._on_marquee_release(_event_global_pos(event))
          if was_active:
            event.accept()
            return True
        return False

      if etype == QEvent.Type.MouseButtonPress:
        if self._stop_expanded and isinstance(obj, QWidget) and obj.window() is self:
          if not (
              self._is_widget_inside(obj, self.btn_stop)
              or self._is_widget_inside(obj, self._btn_stop_sub)
          ):
            self._collapse_stop_options()
        if (
            event.button() != Qt.MouseButton.LeftButton
            or not isinstance(obj, QWidget)
            or obj.window() is not self
        ):
          return False
        # 清單視圖與其捲軸由 QueueListView 自行處理
        if self._is_widget_inside(obj, self.queue_view):
          return False
        # 分隔線拖拉不取消選取也不啟動框選
        if isinstance(obj, QSplitterHandle):
          self._cancel_marquee_selection(restore_prev=False)
          self.queue_view.cancel_drag()
          return False

        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        can_marquee = self._can_start_marquee_on_widget(obj)
        orig_sel = (
            set(self._get_selected_file_indices()) if can_marquee else None
        )
        in_queue_area = self._is_widget_in_queue_area(obj)
        is_hot = self._is_widget_preview_hot_control(obj)

        self._cancel_marquee_selection(restore_prev=False)
        self.queue_view.cancel_drag()

        if can_marquee:
          fw = QApplication.focusWidget()
          if isinstance(fw, (QLineEdit, QPlainTextEdit)):
            fw.clearFocus()

        if in_queue_area or is_hot:
          if can_marquee and self.queue_items:
            self._begin_marquee_pending(
                _event_global_pos(event),
                ctrl_held=ctrl,
                started_in_listbox=False,
                orig_selected=orig_sel,
            )
          return False

        if not (can_marquee and ctrl):
          self._clear_queue_selection(stop_preview=True)
        if can_marquee and self.queue_items:
          self._begin_marquee_pending(
              _event_global_pos(event),
              ctrl_held=ctrl,
              started_in_listbox=False,
              orig_selected=orig_sel,
          )
        return False

      return super().eventFilter(obj, event)

    def _on_global_select_all(self):
      fw = QApplication.focusWidget()
      if isinstance(fw, (QLineEdit, QPlainTextEdit)):
        fw.selectAll()
        return
      self.select_all_queue_items()

    def select_all_queue_items(self):
      if not self.queue_items:
        return
      self.queue_view.cancel_drag()
      self.queue_view.setFocus()
      self._select_rows(
          list(range(len(self.queue_items))),
          active_row=len(self.queue_items) - 1,
          sync_preview=True,
      )

    def _is_queue_item_movable(self, idx: int) -> bool:
      if not (0 <= idx < len(self.queue_items)):
        return False
      it = self.queue_items[idx]
      if it.status in ("done", "processing"):
        return False
      with self._batch_lock:
        if self._batch_active and not self.stop_event.is_set():
          if it.status != "pending" or it.item_id in self._batch_current_item_ids:
            return False
          return True
      return it.status in ("pending", "failed", "skipped")

    def _is_queue_item_removable(self, idx: int) -> bool:
      if not (0 <= idx < len(self.queue_items)):
        return False
      it = self.queue_items[idx]
      if it.status == "processing":
        return False
      with self._batch_lock:
        if it.item_id in self._batch_current_item_ids:
          return False
      return True

    def _get_min_drop_slot(self, moving_ids_set: set[int]) -> int:
      n = len(self.queue_items)
      with self._batch_lock:
        batch_active = self._batch_active and not self.stop_event.is_set()
        current_ids = set(self._batch_current_item_ids) if batch_active else set()
      last_locked = -1
      for i in range(n):
        it = self.queue_items[i]
        if it.item_id in moving_ids_set:
          continue
        if batch_active:
          is_mov = (
              it.status == "pending"
              and it.item_id not in current_ids
          )
        else:
          is_mov = it.status in ("pending", "failed", "skipped")
        if not is_mov:
          last_locked = i
      return last_locked + 1

    def _on_queue_context_menu(self, pos: QPoint):
      self._cancel_marquee_selection(restore_prev=False)
      self.queue_view.cancel_drag()
      if self.queue_view._hit_stop_divider(pos):
        menu = QMenu(self)
        if self.is_running and not self.stop_event.is_set():
          act_cancel = QAction(self.t("btn_cancel_stop_after"), menu)
          act_cancel.triggered.connect(self._cancel_stop_after_current)
          menu.addAction(act_cancel)
          act_now = QAction(self.t("btn_stop_now"), menu)
          act_now.triggered.connect(self._execute_immediate_stop)
          menu.addAction(act_now)
        else:
          act_rm = QAction(self.t("menu_remove_stop_divider"), menu)
          act_rm.triggered.connect(self._remove_stop_divider_idle)
          menu.addAction(act_rm)
        menu.exec(self.queue_view.viewport().mapToGlobal(pos))
        return
      hit_gid = self.queue_view._hit_merge_border_or_badge(pos)
      if hit_gid is not None and hit_gid in self.merge_groups:
        self._select_merge_group_items(hit_gid)
      else:
        idx = self.queue_view.indexAt(pos)
        if idx.isValid():
          row = idx.row()
          if row not in self._get_selected_file_indices():
            self._select_rows([row], active_row=row, sync_preview=True)

      selected_indices = self._get_selected_file_indices()
      has_files = bool(self.queue_items)
      has_sel = bool(selected_indices)
      has_movable = any(
          self._is_queue_item_movable(i) for i in selected_indices
      )
      has_removable = any(
          self._is_queue_item_removable(i) for i in selected_indices
      )
      has_done = any(it.status == "done" for it in self.queue_items)
      has_resettable = (not self.is_running) and any(
          self.queue_items[i].status in ("done", "failed", "skipped")
          for i in selected_indices
      )
      can_merge = self._can_merge_selected()
      sel_groups = self._get_merge_groups_for_indices(selected_indices)
      can_edit_merge = (not self.is_running) and len(sel_groups) == 1
      can_unmerge = (not self.is_running) and bool(sel_groups)

      menu = QMenu(self)

      def _add(label: str, slot, enabled: bool = True):
        act = QAction(label, menu)
        act.setEnabled(bool(enabled))
        act.triggered.connect(slot)
        menu.addAction(act)

      _add(self.t("menu_open_folder"), self.open_selected_file_folder, has_sel)
      _add(self.t("menu_copy_paths"), self.copy_selected_paths, has_sel)
      menu.addSeparator()
      _add(self.t("menu_move_top"), self.move_selected_to_top, has_movable)
      _add(self.t("menu_move_bottom"), self.move_selected_to_bottom, has_movable)
      menu.addSeparator()
      _add(self.t("menu_merge_selected"), self.merge_selected_in_queue, can_merge)
      if sel_groups:
        _add(
            self.t("menu_edit_merge"),
            lambda _checked=False, gid=sel_groups[0]: self.edit_merge_group(gid),
            can_edit_merge,
        )
        _add(self.t("menu_unmerge"), self.unmerge_selected_in_queue, can_unmerge)
      menu.addSeparator()
      _add(self.t("menu_select_all"), self.select_all_queue_items, has_files)
      _add(
          self.t("menu_clear_sel"),
          lambda: self._clear_queue_selection(stop_preview=True),
          has_sel,
      )
      _add(self.t("menu_reset_pending"), self.reset_selected_to_pending, has_resettable)
      menu.addSeparator()
      _add(self.t("menu_remove_sel"), self.remove_selected_from_queue, has_removable)
      _add(self.t("menu_clear_done"), self.clear_done_from_queue, has_done)
      menu.addSeparator()
      _add(
          self.t("menu_save_queue"),
          self.save_queue_dialog,
          (not self.is_running) and has_files,
      )
      _add(self.t("menu_load_queue"), self.load_queue_dialog, not self.is_running)

      menu.exec(self.queue_view.viewport().mapToGlobal(pos))

    def _open_folder_for_path(self, target: Path):
      def _worker():
        try:
          ensure_path_ready_for_io(
              target,
              require_file=False,
              cancel_check=lambda: self._closing,
              on_waking=lambda drv: self.log(self.t("log_waking_drive", drive=drv)),
          )
          if self._closing:
            return
          if sys.platform == "win32":
            if target.exists():
              subprocess.Popen(["explorer", "/select,", str(target.resolve())])
            elif target.parent.exists():
              os.startfile(str(target.parent.resolve()))
            else:
              self._call_ui(
                  lambda t_p=target: QMessageBox.warning(
                      self,
                      self.t("dlg_title_info"),
                      self.t("msg_not_found_path", target=t_p),
                  )
              )
          elif sys.platform == "darwin":
            if target.exists():
              subprocess.Popen(["open", "-R", str(target)])
            elif target.parent.exists():
              subprocess.Popen(["open", str(target.parent)])
            else:
              self._call_ui(
                  lambda t_p=target: QMessageBox.warning(
                      self,
                      self.t("dlg_title_info"),
                      self.t("msg_not_found_path", target=t_p),
                  )
              )
          else:
            if target.parent.exists():
              subprocess.Popen(["xdg-open", str(target.parent)])
            else:
              self._call_ui(
                  lambda t_p=target: QMessageBox.warning(
                      self,
                      self.t("dlg_title_info"),
                      self.t("msg_not_found_path", target=t_p),
                  )
              )
        except Exception as e:
          err_msg = str(e)
          self._call_ui(
              lambda em=err_msg: QMessageBox.critical(
                  self,
                  self.t("dlg_title_error"),
                  self.t("msg_open_folder_err", err=em),
              )
          )

      threading.Thread(target=_worker, daemon=True).start()

    def _open_file_for_path(self, target: Path):
      def _worker():
        try:
          ensure_path_ready_for_io(
              target,
              require_file=True,
              cancel_check=lambda: self._closing,
              on_waking=lambda drv: self.log(self.t("log_waking_drive", drive=drv)),
          )
          if self._closing:
            return
          if not target.exists():
            self._call_ui(
                lambda t_p=target: QMessageBox.warning(
                    self,
                    self.t("dlg_title_info"),
                    self.t("msg_not_found_path", target=t_p),
                )
            )
            return
          if sys.platform == "win32":
            os.startfile(str(target.resolve()))
          elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
          else:
            subprocess.Popen(["xdg-open", str(target)])
        except Exception as e:
          err_msg = str(e)
          self._call_ui(
              lambda em=err_msg: QMessageBox.critical(
                  self,
                  self.t("dlg_title_error"),
                  self.t("msg_open_file_err", err=em),
              )
          )

      threading.Thread(target=_worker, daemon=True).start()

    def open_selected_file_folder(self):
      selected = self._get_selected_file_indices()
      if not selected:
        return
      self._open_folder_for_path(self.queue_items[selected[0]].path)

    def copy_selected_paths(self):
      selected = self._get_selected_file_indices()
      if not selected:
        return
      paths_text = "\n".join(str(self.queue_items[i].path) for i in selected)
      cb = QApplication.clipboard()
      if cb is not None:
        cb.setText(paths_text)
      self.log(self.t("log_copied_paths", count=len(selected)))

    def move_selected_to_top(self):
      selected = self._get_selected_file_indices()
      if not selected:
        return
      movable_ids = [
          self.queue_items[i].item_id
          for i in selected
          if self._is_queue_item_movable(i)
      ]
      if not movable_ids:
        self.log(self.t("log_cannot_move_locked"))
        return
      self._commit_queue_reorder(
          movable_ids, target_slot=0, had_locked=(len(movable_ids) < len(selected))
      )

    def move_selected_to_bottom(self):
      selected = self._get_selected_file_indices()
      if not selected:
        return
      movable_ids = [
          self.queue_items[i].item_id
          for i in selected
          if self._is_queue_item_movable(i)
      ]
      if not movable_ids:
        self.log(self.t("log_cannot_move_locked"))
        return
      self._commit_queue_reorder(
          movable_ids,
          target_slot=len(self.queue_items),
          had_locked=(len(movable_ids) < len(selected)),
      )

    def reset_selected_to_pending(self):
      if self.is_running:
        return
      selected = self._get_selected_file_indices()
      reset_rows = [
          i
          for i in selected
          if self.queue_items[i].status in ("done", "failed", "skipped")
      ]
      if not reset_rows:
        return
      for gid in self._get_merge_groups_for_indices(selected):
        grp = self.merge_groups.get(gid)
        if grp is not None:
          grp["status"] = "pending"
      for i in reset_rows:
        self.queue_items[i].status = "pending"
        self.queue_items[i].progress_pct = -1.0
        self.queue_items[i].progress_fps = None
        self.queue_items[i].progress_avg_fps = None
      self.queue_model.notify_all_changed()
      self._update_queue_header()
      self._update_queue_toolbar_states()
      self.log(self.t("log_reset_pending", count=len(reset_rows)))

    def _commit_queue_reorder(
        self,
        moving_item_ids: list[int],
        target_slot: int,
        had_locked: bool = False,
        drag_action: str | None = None,
        target_gid: int | None = None,
        insert_above_stop: bool = False,
    ):
      moved_ids: list[int] = []
      skipped_mid_drag = False
      reordered_during_run = False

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
        n = len(self.queue_items)

        valid_moving: list[int] = []
        for iid in moving_item_ids:
          idx = self._find_queue_index_by_id(iid)
          if idx is None:
            continue
          st = self.queue_items[idx].status
          if batch_active:
            is_mov = st == "pending" and iid not in current_ids
          else:
            is_mov = st in ("pending", "failed", "skipped")
          if is_mov:
            valid_moving.append(idx)
          else:
            skipped_mid_drag = True

        if not valid_moving:
          if skipped_mid_drag:
            self.log(self.t("log_cannot_reorder_started"))
          return

        valid_moving.sort()
        moving_set = set(valid_moving)
        remaining = [i for i in range(n) if i not in moving_set]

        locked_rem: list[int] = []
        for i in remaining:
          it = self.queue_items[i]
          if batch_active:
            is_mov = (
                it.status == "pending"
                and it.item_id not in current_ids
            )
          else:
            is_mov = it.status in ("pending", "failed", "skipped")
          if not is_mov:
            locked_rem.append(i)

        min_slot = (max(locked_rem) + 1) if locked_rem else 0
        clamped_slot = max(min_slot, min(n, target_slot))
        if batch_active or drag_action is None:
          clamped_slot = self._snap_drop_slot_around_merge_groups(
              clamped_slot, {self.queue_items[i].item_id for i in valid_moving}
          )
        insert_pos = sum(1 for i in remaining if i < clamped_slot)
        new_order = (
            remaining[:insert_pos] + valid_moving + remaining[insert_pos:]
        )

        moved_ids = [self.queue_items[i].item_id for i in valid_moving]
        old_stop_id = self._stop_marker_after_id
        old_stop_row = (
            self._find_queue_index_by_id(old_stop_id)
            if old_stop_id is not None
            else None
        )
        stop_crossing = (
            insert_above_stop
            and old_stop_id is not None
            and old_stop_row is not None
            and clamped_slot == old_stop_row + 1
            and old_stop_id not in set(moved_ids)
            and bool(moved_ids)
        )
        membership_changing = (not batch_active) and (
            drag_action in ("add_to_group", "remove_from_group")
        )
        if new_order == list(range(n)) and not membership_changing and not stop_crossing:
          return

        if new_order != list(range(n)):
          self.queue_items = [self.queue_items[i] for i in new_order]
          # 若原先錨定的中斷線項目本身被拖走，讓中斷線保留在原本槽位；否則跟隨原錨點
          if (
              old_stop_id is not None
              and old_stop_row is not None
              and old_stop_id in set(moved_ids)
              and self.queue_items
          ):
            kept_row = max(0, min(len(self.queue_items) - 1, old_stop_row))
            self._stop_marker_after_id = self.queue_items[kept_row].item_id
        if stop_crossing:
          # 將拖入「中斷線正上方」的最後一筆設為新錨點，使拖入檔案直接落在中斷線上面那一欄
          self._stop_marker_after_id = moved_ids[-1]

        if batch_active:
          self._batch_tasks = deque(
              (it.item_id, it.path, it.detected_fps, it.frame_durations)
              for it in self.queue_items
              if it.item_id in queued_ids
          )
          if self._stop_after_current:
            self._sync_stop_allowed_ids_locked()
            self._batch_cond.notify_all()
          reordered_during_run = True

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
          id_to_idx_now = {
              it.item_id: i for i, it in enumerate(self.queue_items)
          }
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

      self.queue_model.notify_reset()
      self._select_item_ids(set(moved_ids), sync_preview=not self.is_running)
      self._update_queue_header()
      self._update_queue_toolbar_states()

      if added_to_name is not None:
        self.log(
            self.t("log_merge_drag_added", count=len(moved_ids), name=added_to_name)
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
      total = len(self.queue_items)
      if total == 0 and self._append_scan_count > 0:
        self.queue_group.setTitle(self.t("frame_queue_scanning"))
        return
      done_cnt = sum(1 for it in self.queue_items if it.status == "done")
      suffix = (
          self.t("queue_append_scanning") if self._append_scan_count > 0 else ""
      )
      if done_cnt > 0:
        self.queue_group.setTitle(
            self.t("frame_queue_done", done=done_cnt, total=total, suffix=suffix)
        )
      else:
        self.queue_group.setTitle(
            self.t("frame_queue_count", total=total, suffix=suffix)
        )

    def _update_remove_btn_state(self):
      has_rem = any(
          self._is_queue_item_removable(i)
          for i in self._get_selected_file_indices()
      )
      self.btn_remove_selected.setEnabled(has_rem)

    def _update_clear_done_btn_state(self):
      self.btn_clear_done.setEnabled(
          any(it.status == "done" for it in self.queue_items)
      )

    def _update_save_load_btn_state(self):
      self.btn_save_queue.setEnabled(
          (not self.is_running) and bool(self.queue_items)
      )
      self.btn_load_queue.setEnabled(not self.is_running)

    def _update_queue_toolbar_states(self):
      self._update_remove_btn_state()
      self._update_clear_done_btn_state()
      self._update_save_load_btn_state()
      self._update_merge_btn_state()
      self._update_audio_controls_state()

    # ----------------- 合併群組管理 -----------------
    def _get_queue_item_resolution(self, idx: int) -> tuple[int, int] | None:
      if not (0 <= idx < len(self.queue_items)):
        return None
      it = self.queue_items[idx]
      if it.meta_raw is not None and it.meta_raw[0] and it.meta_raw[1]:
        return int(it.meta_raw[0]), int(it.meta_raw[1])
      first_part = it.info_text.split(" | ", 1)[0].strip()
      if "x" in first_part:
        p0, p1 = first_part.split("x", 1)
        if p0.isdigit() and p1.isdigit() and int(p0) > 0 and int(p1) > 0:
          return int(p0), int(p1)
      return None

    def _get_queue_item_output_resolution(self, idx: int) -> tuple[int, int] | None:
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

    def _find_merge_group_for_item_id(self, item_id: int) -> int | None:
      return self._item_id_to_gid.get(item_id)

    def _get_merge_group_row_indices(self, gid: int) -> tuple[int, ...]:
      return self._gid_to_rows.get(gid, ())

    def _get_merge_groups_for_indices(self, indices: list[int]) -> list[int]:
      gids: list[int] = []
      seen: set[int] = set()
      for i in indices:
        if 0 <= i < len(self.queue_items):
          gid = self._find_merge_group_for_item_id(self.queue_items[i].item_id)
          if gid is not None and gid not in seen:
            seen.add(gid)
            gids.append(gid)
      return gids

    def _get_merge_group_style(self, gid: int) -> tuple[str, str, str, str]:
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

    def _can_merge_selected(self) -> bool:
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
      if not self.merge_groups:
        return None
      selected = self._get_selected_file_indices()
      if not selected:
        return None
      sel_ids = {self.queue_items[i].item_id for i in selected}
      for gid, grp in self.merge_groups.items():
        g_ids = set(grp["item_ids"])
        if g_ids and g_ids == sel_ids:
          return gid
      return None

    def _update_merge_btn_state(self):
      if self._get_exact_selected_merge_group_id() is not None:
        self.btn_merge_selected.setText(self.t("btn_unmerge_selected"))
        self.btn_merge_selected.setEnabled(not self.is_running)
      else:
        self.btn_merge_selected.setText(self.t("btn_merge_selected"))
        self.btn_merge_selected.setEnabled(self._can_merge_selected())

    def on_merge_button_click(self):
      if self.is_running:
        return
      if self._get_exact_selected_merge_group_id() is not None:
        self.unmerge_selected_in_queue()
      else:
        self.merge_selected_in_queue()

    def _get_merge_group_resolution(self, gid: int) -> tuple[int, int] | None:
      grp = self.merge_groups.get(gid)
      if grp is None:
        return None
      id_to_idx = {it.item_id: i for i, it in enumerate(self.queue_items)}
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
      if self.is_running or gid not in self.merge_groups or not item_ids:
        return False, None
      grp = self.merge_groups[gid]
      grp_res = self._get_merge_group_resolution(gid)
      if grp_res is None:
        return False, None
      id_to_idx = {it.item_id: i for i, it in enumerate(self.queue_items)}
      for iid in dict.fromkeys(list(grp["item_ids"]) + list(item_ids)):
        idx = id_to_idx.get(iid)
        if idx is None:
          return False, grp_res
        res = self._get_queue_item_output_resolution(idx)
        if res is None or res != grp_res:
          return False, grp_res
      return True, grp_res

    def _get_other_merge_target_paths(
        self, exclude_group_id: int | None = None
    ) -> set[Path]:
      paths: set[Path] = set()
      for gid, grp in self.merge_groups.items():
        if exclude_group_id is not None and gid == exclude_group_id:
          continue
        paths.add(Path(grp["output_dir"]) / grp["output_name"])
      return paths

    def _refresh_merge_group_default_name(self, gid: int):
      grp = self.merge_groups.get(gid)
      if grp is None or grp.get("custom_name", False):
        return
      id_to_idx = {it.item_id: i for i, it in enumerate(self.queue_items)}
      ordered_paths = [
          self.queue_items[id_to_idx[iid]].path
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
      if not self.merge_groups:
        return target_slot
      for gid, grp in self.merge_groups.items():
        if any(iid in moving_ids for iid in grp["item_ids"]):
          continue
        g_indices = self._get_merge_group_row_indices(gid)
        if len(g_indices) < 2:
          continue
        g_start, g_end = g_indices[0], g_indices[-1]
        if g_start < target_slot <= g_end:
          mid = (g_start + g_end + 1) / 2.0
          target_slot = g_start if target_slot < mid else (g_end + 1)
      return target_slot

    def _sync_merge_groups_after_queue_change(self) -> int:
      if not self.merge_groups:
        self._rebuild_queue_index_cache()
        return 0
      id_to_idx = {it.item_id: i for i, it in enumerate(self.queue_items)}
      to_delete: list[int] = []
      for gid, grp in list(self.merge_groups.items()):
        present = [iid for iid in grp["item_ids"] if iid in id_to_idx]
        if not present:
          to_delete.append(gid)
          continue
        present.sort(key=lambda iid: id_to_idx[iid])
        grp["item_ids"] = present
        first_id = present[0]
        if not grp.get("custom_name", False) and grp.get("_name_first_id") != first_id:
          self._refresh_merge_group_default_name(gid)
        grp["_name_first_id"] = first_id
      for gid in to_delete:
        self.merge_groups.pop(gid, None)
      self._rebuild_queue_index_cache()
      return len(to_delete)

    def _select_merge_group_items(self, group_id: int):
      indices = self._get_merge_group_row_indices(group_id)
      if indices:
        self._select_rows(indices, active_row=indices[0], sync_preview=True)

    def _set_merge_group_status(self, group_id: int, status: str):
      def _apply():
        grp = self.merge_groups.get(group_id)
        if grp is not None:
          grp["status"] = status
          self.queue_view.viewport().update()

      self._call_ui(_apply)

    def _open_merge_dialog(
        self,
        item_ids: list[int],
        resolution: tuple[int, int],
        editing_group_id: int | None = None,
    ) -> dict | None:
      id_to_idx = {it.item_id: i for i, it in enumerate(self.queue_items)}
      ordered_paths = [
          self.queue_items[id_to_idx[iid]].path
          for iid in item_ids
          if iid in id_to_idx
      ]
      ordered_names = [
          self.queue_items[id_to_idx[iid]].display_name
          for iid in item_ids
          if iid in id_to_idx
      ]
      min_req = 1 if editing_group_id is not None else 2
      if len(ordered_paths) < min_req:
        return None

      other_paths = self._get_other_merge_target_paths(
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
            ordered_paths,
            init_dir,
            reserved_paths=other_paths,
            check_disk=is_volume_warm(init_dir),
        )
        init_del = bool(self.merge_delete_parts)

      dlg = MergeGroupDialog(
          self,
          ordered_paths=ordered_paths,
          ordered_names=ordered_names,
          resolution=resolution,
          init_dir=init_dir,
          init_name=init_name,
          init_delete_parts=init_del,
          other_group_paths=other_paths,
          editing_group_id=editing_group_id,
      )
      if dlg.exec() != int(QDialog.DialogCode.Accepted):
        return None
      return dlg.result_data

    def merge_selected_in_queue(self):
      if not self._can_merge_selected():
        return
      selected = self._get_selected_file_indices()
      selected_ids = [self.queue_items[i].item_id for i in selected]
      resolution = self._get_queue_item_output_resolution(selected[0])
      if resolution is None:
        return

      editing_gid: int | None = None
      sel_set = set(selected_ids)
      for gid, grp in self.merge_groups.items():
        if set(grp["item_ids"]) == sel_set:
          editing_gid = gid
          break

      res = self._open_merge_dialog(
          selected_ids, resolution, editing_group_id=editing_gid
      )
      if not res:
        return
      if res.get("action") == "unmerge" and editing_gid is not None:
        self.merge_groups.pop(editing_gid, None)
        self.queue_model.notify_reset()
        self._select_item_ids(sel_set)
        self._update_queue_toolbar_states()
        self.log(self.t("log_merge_group_removed", count=1))
        return

      self.merge_delete_parts = bool(res["delete_parts"])
      out_dir = Path(res["output_dir"])
      out_name = str(res["output_name"])
      is_custom = bool(res.get("custom_name", False))

      if editing_gid is not None and editing_gid in self.merge_groups:
        grp = self.merge_groups[editing_gid]
        grp["output_dir"] = out_dir
        grp["output_name"] = out_name
        grp["delete_parts"] = self.merge_delete_parts
        grp["custom_name"] = is_custom
        grp["status"] = "pending"
        self.queue_view.viewport().update()
        self._save_config()
        self.log(self.t("log_merge_group_updated", name=out_name))
        return

      for gid in list(self.merge_groups.keys()):
        remain = [iid for iid in self.merge_groups[gid]["item_ids"] if iid not in sel_set]
        if not remain:
          self.merge_groups.pop(gid, None)
        else:
          self.merge_groups[gid]["item_ids"] = remain

      n = len(self.queue_items)
      moving = sorted(selected)
      moving_set = set(moving)
      anchor = moving[0]
      remaining = [i for i in range(n) if i not in moving_set]
      ins = sum(1 for i in remaining if i < anchor)
      new_order = remaining[:ins] + moving + remaining[ins:]
      if new_order != list(range(n)):
        self.queue_items = [self.queue_items[i] for i in new_order]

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
          "custom_name": is_custom,
          "_name_first_id": selected_ids[0] if selected_ids else None,
          "color_idx": color_idx,
          "status": "pending",
      }
      self._sync_merge_groups_after_queue_change()
      self.queue_model.notify_reset()
      self._select_item_ids(sel_set)
      self._update_queue_toolbar_states()
      self._save_config()
      self.log(
          self.t("log_merge_group_set", count=len(selected_ids), name=out_name)
      )

    def edit_merge_group(self, group_id: int):
      if self.is_running or group_id not in self.merge_groups:
        return
      grp = self.merge_groups[group_id]
      item_ids = list(grp["item_ids"])
      first_idx = self._find_queue_index_by_id(item_ids[0]) if item_ids else None
      if first_idx is None:
        return
      res_dim = self._get_queue_item_output_resolution(first_idx) or (0, 0)
      dialog_res = self._open_merge_dialog(
          item_ids, res_dim, editing_group_id=group_id
      )
      if not dialog_res:
        return
      if dialog_res.get("action") == "unmerge":
        self.merge_groups.pop(group_id, None)
        self.queue_model.notify_reset()
        self._select_item_ids(set(item_ids))
        self._update_queue_toolbar_states()
        self.log(self.t("log_merge_group_removed", count=1))
        return
      self.merge_delete_parts = bool(dialog_res["delete_parts"])
      grp["output_dir"] = Path(dialog_res["output_dir"])
      grp["output_name"] = str(dialog_res["output_name"])
      grp["delete_parts"] = self.merge_delete_parts
      grp["custom_name"] = bool(dialog_res.get("custom_name", False))
      grp["status"] = "pending"
      self.queue_view.viewport().update()
      self._save_config()
      self.log(self.t("log_merge_group_updated", name=grp["output_name"]))

    def unmerge_selected_in_queue(self):
      if self.is_running:
        return
      selected = self._get_selected_file_indices()
      sel_ids = {self.queue_items[i].item_id for i in selected}
      gids = self._get_merge_groups_for_indices(selected)
      if not gids:
        return
      for gid in gids:
        self.merge_groups.pop(gid, None)
      self.queue_model.notify_reset()
      self._select_item_ids(sel_ids)
      self._update_queue_toolbar_states()
      self.log(self.t("log_merge_group_removed", count=len(gids)))

    # ----------------- 儲存／讀取／自動還原清單 -----------------
    def _serialize_queue_items(self, only_unfinished: bool = False) -> list[dict]:
      items: list[dict] = []
      for it in self.queue_items:
        if only_unfinished and it.status == "done":
          continue
        saved_st = "pending" if it.status == "processing" else it.status
        if saved_st not in ("pending", "done", "failed", "skipped"):
          saved_st = "pending"
        items.append({
            "path": str(it.path),
            "display_name": it.display_name,
            "info_text": it.info_text,
            "detected_fps": it.detected_fps,
            "frame_durations": list(it.frame_durations),
            "meta_raw": list(it.meta_raw) if it.meta_raw is not None else None,
            "media_extra": (
                dict(it.media_extra)
                if isinstance(it.media_extra, dict)
                else None
            ),
            "status": saved_st,
        })
      return items

    def _serialize_merge_groups(self, included_paths: set[str]) -> list[dict]:
      id_to_idx = {it.item_id: i for i, it in enumerate(self.queue_items)}
      out: list[dict] = []
      for grp in self.merge_groups.values():
        member_paths = [
            str(self.queue_items[id_to_idx[iid]].path)
            for iid in grp["item_ids"]
            if iid in id_to_idx
            and str(self.queue_items[id_to_idx[iid]].path) in included_paths
        ]
        if member_paths:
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
      included = {
          it["path"] for it in items if isinstance(it, dict) and "path" in it
      }
      payload = {
          "version": 1,
          "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
          "items": items,
          "merge_groups": self._serialize_merge_groups(included),
      }
      with open(save_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)

    def save_queue_dialog(self):
      if self.is_running:
        return
      if not self.queue_items:
        QMessageBox.information(
            self, self.t("dlg_title_info"), self.t("msg_queue_empty_save")
        )
        return
      flt = f"{self.t('filetype_json')};;{self.t('filetype_all')}"
      save_file, _ = QFileDialog.getSaveFileName(
          self, self.t("dlg_save_queue"), "webp_queue.json", flt
      )
      if not save_file:
        return
      try:
        items = self._serialize_queue_items(only_unfinished=False)
        self._write_queue_file(Path(save_file), items)
        self.log(
            self.t("log_saved_queue", count=len(items), path=Path(save_file).name),
            level="success",
            path=save_file,
        )
      except Exception as e:
        QMessageBox.critical(
            self, self.t("dlg_title_error"), self.t("msg_save_queue_err", err=e)
        )

    def _parse_queue_file_data(
        self, load_path: Path, lang: str | None = None
    ) -> dict:
      eff_lang = lang or self.language
      with open(load_path, "r", encoding="utf-8") as f:
        raw = json.load(f)
      if isinstance(raw, dict) and isinstance(raw.get("items"), list):
        raw_items = raw["items"]
      elif isinstance(raw, list):
        raw_items = raw
      else:
        raise ValueError(tr(eff_lang, "msg_invalid_queue_fmt"))

      cand_paths = [
          Path(e["path"])
          for e in raw_items
          if isinstance(e, dict)
          and isinstance(e.get("path"), str)
          and e["path"].strip()
      ]
      ensure_volumes_ready_for_paths(
          cand_paths, cancel_check=lambda: self._closing
      )

      parsed_items: list[dict] = []
      seen: set[str] = set()
      missing_count = 0

      for entry in raw_items:
        if not isinstance(entry, dict):
          continue
        path_str = entry.get("path")
        if not isinstance(path_str, str) or not path_str.strip():
          continue
        p = Path(path_str)
        try:
          ok_f = p.suffix.lower() in SUPPORTED_MEDIA_EXTENSIONS and p.is_file()
        except OSError:
          ok_f = False
        if not ok_f:
          missing_count += 1
          continue
        rk = _norm_path_key(p)
        if rk in seen:
          continue
        seen.add(rk)

        disp = entry.get("display_name")
        if not isinstance(disp, str) or not disp:
          disp = p.name
        info_text = entry.get("info_text")
        if not isinstance(info_text, str) or not info_text:
          info_text = tr(eff_lang, "meta_no_info")
        det_fps_raw = entry.get("detected_fps")
        det_fps = (
            float(det_fps_raw)
            if isinstance(det_fps_raw, (int, float)) and det_fps_raw > 0
            else None
        )
        durs = [
            int(d)
            for d in (entry.get("frame_durations") or [])
            if isinstance(d, (int, float))
        ]
        m_ex = entry.get("media_extra")
        media_extra = (
            dict(m_ex)
            if isinstance(m_ex, dict)
            else (
                {"kind": "video", "detected_fps": det_fps, "has_audio": True}
                if is_video_media_path(p)
                else None
            )
        )
        mr_entry = entry.get("meta_raw")
        meta_raw = None
        if isinstance(mr_entry, list) and len(mr_entry) == 3:
          mw, mh, mfs = mr_entry
          if isinstance(mfs, (int, float)) and mfs >= 0:
            mw_i = int(mw) if isinstance(mw, (int, float)) else None
            mh_i = int(mh) if isinstance(mh, (int, float)) else None
            meta_raw = (mw_i, mh_i, int(mfs))
            info_text, _ = format_webp_info_line(
                mw_i, mh_i, int(mfs), durs, lang=eff_lang, media_extra=media_extra
            )
        elif len(durs) > 1 and info_text.count(" | ") == 2:
          ca = analyze_vfr_durations(durs)
          if ca["use_vfr"] and ca["duration_sec"] is not None:
            pts = info_text.split(" | ")
            info_text = f"{pts[0]} | {pts[1]} | {ca['duration_sec']:.1f}s | {pts[2]}"

        st = entry.get("status", "pending")
        if st not in ("pending", "done", "failed", "skipped"):
          st = "pending"
        parsed_items.append({
            "path": p,
            "display_name": disp,
            "info_text": info_text,
            "detected_fps": det_fps,
            "frame_durations": durs,
            "meta_raw": meta_raw,
            "media_extra": media_extra,
            "status": st,
        })

      return {
          "items": parsed_items,
          "missing_count": missing_count,
          "raw_groups": raw.get("merge_groups") if isinstance(raw, dict) else None,
      }

    def _apply_parsed_queue_data(
        self, parsed: dict, load_path: Path, is_autosave: bool = False
    ) -> tuple[int, int]:
      self._autoload_pending = False
      self._scan_token += 1
      self._cancel_marquee_selection(restore_prev=False)
      self.queue_view.cancel_drag()
      self._stop_selection_preview(clear_canvas=True)

      new_items: list[QueueItem] = []
      for d in parsed["items"]:
        self._next_queue_item_id += 1
        new_items.append(
            QueueItem(
                item_id=self._next_queue_item_id,
                path=d["path"],
                display_name=d["display_name"],
                info_text=d["info_text"],
                detected_fps=d["detected_fps"],
                frame_durations=list(d["frame_durations"]),
                meta_raw=d["meta_raw"],
                media_extra=d["media_extra"],
                status=d["status"],
            )
        )

      self.queue_items = new_items
      self.merge_groups = {}
      raw_groups = parsed.get("raw_groups")
      if isinstance(raw_groups, list) and new_items:
        path_to_id = {_norm_path_key(it.path): it.item_id for it in new_items}
        for ge in raw_groups:
          if not isinstance(ge, dict):
            continue
          g_paths = ge.get("paths")
          if not isinstance(g_paths, list) or not g_paths:
            continue
          g_ids: list[int] = []
          for gp in g_paths:
            if not isinstance(gp, str):
              continue
            iid = path_to_id.get(_norm_path_key(Path(gp)))
            if iid is not None and iid not in g_ids:
              g_ids.append(iid)
          if g_ids:
            out_name = ge.get("output_name")
            if not isinstance(out_name, str) or not out_name.strip():
              continue
            out_dir_raw = ge.get("output_dir")
            out_dir = (
                Path(out_dir_raw)
                if isinstance(out_dir_raw, str) and out_dir_raw.strip()
                else new_items[0].path.parent
            )
            self._next_merge_group_id += 1
            gid = self._next_merge_group_id
            self.merge_groups[gid] = {
                "id": gid,
                "item_ids": g_ids,
                "output_dir": out_dir,
                "output_name": sanitize_mp4_filename(out_name),
                "delete_parts": bool(ge.get("delete_parts", False)),
                "custom_name": bool(ge.get("custom_name", False)),
                "_name_first_id": g_ids[0],
                "color_idx": int(
                    ge.get("color_idx", (gid - 1) % len(MERGE_GROUP_COLORS))
                ),
                "status": "pending",
            }
        self._sync_merge_groups_after_queue_change()

      self.queue_model.notify_reset()
      self._update_queue_header()
      self._update_queue_toolbar_states()

      if new_items:
        if is_autosave:
          self._set_dir_virtual_text("dir_autoload", count=len(new_items))
        else:
          self._set_dir_virtual_text(
              "dir_loaded_queue", name=load_path.name, count=len(new_items)
          )
      elif not is_autosave:
        self._set_dir_real_text("")
      return len(new_items), int(parsed["missing_count"])

    def load_queue_dialog(self):
      if self.is_running:
        return
      flt = f"{self.t('filetype_json')};;{self.t('filetype_all')}"
      load_file, _ = QFileDialog.getOpenFileName(
          self, self.t("dlg_load_queue"), "", flt
      )
      if not load_file:
        return
      try:
        parsed = self._parse_queue_file_data(Path(load_file), lang=self.language)
        loaded_cnt, miss_cnt = self._apply_parsed_queue_data(
            parsed, Path(load_file), is_autosave=False
        )
        miss_note = (
            self.t("log_miss_note_paren", count=miss_cnt) if miss_cnt > 0 else ""
        )
        self.log(
            self.t(
                "log_loaded_queue",
                count=loaded_cnt,
                miss_note=miss_note,
                path=Path(load_file).name,
            ),
            level="success",
            path=load_file,
        )
        if loaded_cnt == 0:
          QMessageBox.warning(
              self,
              self.t("dlg_title_info"),
              self.t("msg_no_existing_files", miss_note=miss_note),
          )
      except Exception as e:
        QMessageBox.critical(
            self, self.t("dlg_title_error"), self.t("msg_load_queue_err", err=e)
        )

    def _autosave_unfinished_queue(self):
      try:
        if self._autoload_pending and not self.queue_items:
          return
        unfinished = self._serialize_queue_items(only_unfinished=True)
        if unfinished:
          self._write_queue_file(self.autosave_queue_path, unfinished)
        else:
          self.autosave_queue_path.unlink(missing_ok=True)
      except Exception:
        pass

    def _start_autoload_queue_async(self):
      if self._closing or self.is_running or self.queue_items:
        self._autoload_pending = False
        return
      init_token = self._scan_token
      lang_snap = self.language
      autoload_path = self.autosave_queue_path

      def _worker():
        parsed = None
        exists = False
        try:
          if autoload_path.is_file():
            exists = True
            parsed = self._parse_queue_file_data(autoload_path, lang=lang_snap)
        except Exception:
          parsed = None

        def _finish():
          self._autoload_pending = False
          if (
              self._closing
              or self.is_running
              or self.queue_items
              or self._scan_token != init_token
          ):
            return
          if not exists or parsed is None:
            return
          loaded_cnt, miss_cnt = self._apply_parsed_queue_data(
              parsed, autoload_path, is_autosave=True
          )
          if loaded_cnt > 0:
            miss_note = (
                self.t("log_miss_note_comma", count=miss_cnt)
                if miss_cnt > 0
                else ""
            )
            self.log(
                self.t(
                    "log_autoload_done", count=loaded_cnt, miss_note=miss_note
                )
            )
          else:
            autoload_path.unlink(missing_ok=True)

        self._call_ui(_finish)

      threading.Thread(target=_worker, daemon=True).start()

    def remove_selected_from_queue(self):
      selected = self._get_selected_file_indices()
      if not selected:
        return
      removable_rows: list[int] = []
      skipped_proc = 0
      new_overall_pct: float | None = None
      new_overall_eta: float | None = None

      with self._batch_lock:
        batch_active = self._batch_active and not self.stop_event.is_set()
        current_ids = set(self._batch_current_item_ids)
        removable_ids: set[int] = set()
        for r in selected:
          it = self.queue_items[r]
          if it.status == "processing" or it.item_id in current_ids:
            skipped_proc += 1
            continue
          removable_rows.append(r)
          removable_ids.add(it.item_id)

        if removable_ids and batch_active:
          old_len = len(self._batch_tasks)
          self._batch_tasks = deque(
              t for t in self._batch_tasks if t[0] not in removable_ids
          )
          removed_cnt = old_len - len(self._batch_tasks)
          if removed_cnt > 0:
            for rid in removable_ids:
              self._batch_item_weights.pop(rid, None)
              self._batch_active_done_work.pop(rid, None)
              self._batch_item_rate_state.pop(rid, None)
              self._batch_item_meta.pop(rid, None)
              self._batch_item_start_ae.pop(rid, None)
              self._batch_item_tail_ae.pop(rid, None)
            self._batch_total = max(
                self._batch_processed, self._batch_total - removed_cnt
            )
            new_overall_pct, new_overall_eta = (
                self._compute_overall_progress_locked(
                    force_eta=True, snap_eta=True
                )
            )
            self._batch_cond.notify_all()

      if not removable_rows:
        if skipped_proc > 0:
          self.log(self.t("log_cannot_remove_processing"))
        self._update_remove_btn_state()
        return

      self._cancel_marquee_selection(restore_prev=False)
      self.queue_view.cancel_drag()
      rem_set = set(removable_rows)
      keep_sel_ids = {
          self.queue_items[r].item_id for r in selected if r not in rem_set
      }
      if self._stop_marker_after_id is not None:
        cur_stop_row = self._find_queue_index_by_id(self._stop_marker_after_id)
        if cur_stop_row is not None and cur_stop_row in rem_set:
          new_anchor = None
          for k in range(cur_stop_row - 1, -1, -1):
            if k not in rem_set:
              new_anchor = self.queue_items[k].item_id
              break
          self._stop_marker_after_id = new_anchor
      for r in reversed(removable_rows):
        del self.queue_items[r]
      with self._batch_lock:
        if self._batch_active and self._stop_after_current:
          self._sync_stop_allowed_ids_locked()
          new_overall_pct, new_overall_eta = (
              self._compute_overall_progress_locked(
                  force_eta=True, snap_eta=True
              )
          )
          self._batch_cond.notify_all()

      if new_overall_pct is not None:
        self._apply_overall_progress_ui(
            new_overall_pct, new_overall_eta, active=True
        )
      self._sync_merge_groups_after_queue_change()
      self.queue_model.notify_reset()
      self._select_item_ids(keep_sel_ids)
      self._update_queue_header()
      self._update_queue_toolbar_states()
      if self.is_running or skipped_proc > 0:
        skip_note = (
            self.t("log_remove_skip_processing_note") if skipped_proc > 0 else ""
        )
        self.log(
            self.t(
                "log_removed_during_run",
                count=len(removable_rows),
                skip_note=skip_note,
            )
        )

    def clear_done_from_queue(self):
      with self._batch_lock:
        current_ids = set(self._batch_current_item_ids)
      done_rows = [
          i
          for i, it in enumerate(self.queue_items)
          if it.status == "done" and it.item_id not in current_ids
      ]
      if not done_rows:
        self._update_clear_done_btn_state()
        return
      self._cancel_marquee_selection(restore_prev=False)
      self.queue_view.cancel_drag()
      done_set = set(done_rows)
      keep_sel_ids = {
          self.queue_items[r].item_id
          for r in self._get_selected_file_indices()
          if r not in done_set
      }
      if self._stop_marker_after_id is not None:
        cur_stop_row = self._find_queue_index_by_id(self._stop_marker_after_id)
        if cur_stop_row is not None and cur_stop_row in done_set:
          new_anchor = None
          for k in range(cur_stop_row - 1, -1, -1):
            if k not in done_set:
              new_anchor = self.queue_items[k].item_id
              break
          self._stop_marker_after_id = new_anchor
      for r in reversed(done_rows):
        del self.queue_items[r]
      with self._batch_lock:
        if self._batch_active and self._stop_after_current:
          self._sync_stop_allowed_ids_locked()
          self._batch_cond.notify_all()
      self._sync_merge_groups_after_queue_change()
      self.queue_model.notify_reset()
      self._select_item_ids(keep_sel_ids)
      self._update_queue_header()
      self._update_queue_toolbar_states()

    # ----------------- 掃描與拖放追加檔案 -----------------
    def _read_metadata_batch(
        self,
        paths: list[Path],
        lang: str,
        cancel_token: int | None = None,
    ):
      if not paths:
        return []
      if not ensure_volumes_ready_for_paths(
          paths,
          cancel_check=(
              (lambda: self._closing or cancel_token != self._scan_token)
              if cancel_token is not None
              else (lambda: self._closing)
          ),
          on_waking=lambda drv: self.log(self.t("log_waking_drive", drive=drv)),
      ):
        return None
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

    def on_files_dropped(self, dropped_paths: list[str]):
      paths = [Path(p) for p in dropped_paths if isinstance(p, str) and p.strip()]
      if not paths:
        return
      self._append_dropped_items(paths, attach_to_running_batch=self.is_running)

    def _append_dropped_items(
        self, paths: list[Path], attach_to_running_batch: bool
    ):
      with self._batch_lock:
        batch_gen = self._batch_generation
      scan_token = self._scan_token
      sort_mode = (
          self.file_sort_mode
          if self.file_sort_mode in FILE_SORT_MODE_KEYS
          else DEFAULT_FILE_SORT_MODE
      )
      self._append_scan_count += 1
      self._update_queue_header()

      def _finish_cancelled():
        self._append_scan_count = max(0, self._append_scan_count - 1)
        self._update_queue_header()

      def _worker():
        def _is_cancelled() -> bool:
          return self._closing or (
              not attach_to_running_batch and scan_token != self._scan_token
          )

        if not ensure_volumes_ready_for_paths(
            paths,
            cancel_check=_is_cancelled,
            on_waking=lambda drv: self.log(self.t("log_waking_drive", drive=drv)),
        ):
          self._call_ui(_finish_cancelled)
          return

        collected: list[tuple[Path, str]] = []
        seen: set[str] = set()
        sorted_paths = sort_paths_by_mode(paths, sort_mode)
        single_dir = False
        if len(paths) == 1:
          try:
            single_dir = paths[0].is_dir()
          except OSError:
            single_dir = False

        for p in sorted_paths:
          if _is_cancelled():
            self._call_ui(_finish_cancelled)
            return
          try:
            is_media = is_supported_media_file(p)
          except OSError:
            is_media = False
          if is_media:
            rk = _norm_path_key(p)
            if rk not in seen:
              seen.add(rk)
              collected.append((p, p.name))
          else:
            try:
              is_d = p.is_dir()
            except OSError:
              is_d = False
            if is_d:
              dir_items: list[tuple[Path, str]] = []
              for sub in iter_supported_media_in_dir(p):
                if _is_cancelled():
                  self._call_ui(_finish_cancelled)
                  return
                rk = _norm_path_key(sub)
                if rk not in seen:
                  seen.add(rk)
                  try:
                    rel = str(sub.relative_to(p))
                  except ValueError:
                    rel = sub.name
                  dir_items.append((sub, rel))
              collected.extend(sort_path_pairs_by_mode(dir_items, sort_mode))

        meta_batch = self._read_metadata_batch(
            [p for p, _ in collected],
            lang=self.language,
            cancel_token=(None if attach_to_running_batch else scan_token),
        )
        if meta_batch is None:
          self._call_ui(_finish_cancelled)
          return

        results = [
            (p, disp, info_s, det_fps, f_durs, m_raw, m_ex)
            for (p, disp), (info_s, det_fps, f_durs, m_raw, m_ex) in zip(
                collected, meta_batch
            )
        ]

        def _apply():
          self._append_scan_count = max(0, self._append_scan_count - 1)
          if not attach_to_running_batch and scan_token != self._scan_token:
            self._update_queue_header()
            return

          had_existing = bool(self.queue_items)
          had_done = any(
              it.status in ("done", "skipped") for it in self.queue_items
          )
          existing_keys = {_norm_path_key(it.path) for it in self.queue_items}
          new_queue_items: list[QueueItem] = []
          added_tasks: list[tuple[int, Path, float | None, list[int]]] = []
          added_meta: list[tuple] = []
          dup_count = 0
          first_new_row = len(self.queue_items)

          for p, disp, info_s, det_fps, f_durs, m_raw, m_ex in results:
            rk = _norm_path_key(p)
            if rk in existing_keys:
              dup_count += 1
              continue
            existing_keys.add(rk)
            if m_raw is not None:
              info_s, _ = format_webp_info_line(
                  m_raw[0], m_raw[1], m_raw[2], f_durs,
                  lang=self.language, media_extra=m_ex,
              )
            self._next_queue_item_id += 1
            iid = self._next_queue_item_id
            new_queue_items.append(
                QueueItem(
                    item_id=iid,
                    path=p,
                    display_name=disp,
                    info_text=info_s,
                    detected_fps=det_fps,
                    frame_durations=list(f_durs),
                    meta_raw=m_raw,
                    media_extra=m_ex,
                    status="pending",
                )
            )
            added_tasks.append((iid, p, det_fps, list(f_durs)))
            added_meta.append((iid, p, m_raw, list(f_durs), info_s, m_ex))

          if new_queue_items:
            self.queue_model.append_items(new_queue_items)
            if not self.is_running:
              if not had_existing:
                if len(paths) == 1 and single_dir:
                  self._set_dir_real_text(str(paths[0]))
                elif len(self.queue_items) == 1:
                  self._set_dir_real_text(str(self.queue_items[0].path))
                else:
                  self._set_dir_virtual_text(
                      "dir_dropped_files", count=len(self.queue_items)
                  )
              else:
                self._set_dir_virtual_text(
                    "dir_queue_total", count=len(self.queue_items)
                )
              if first_new_row < len(self.queue_items):
                self.queue_view.scrollTo(
                    self.queue_model.index(first_new_row, 0)
                )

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
          new_pct = None
          new_eta = None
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
              for _iid, _p, _f, _d in added_tasks:
                self._batch_source_paths.add(_norm_path_key(_p))
              self._batch_total += len(added_tasks)
              new_total = self._batch_total
              for iid, f_path, m_raw, f_durs, i_str, m_ex in added_meta:
                w_est = estimate_webp_pixel_work(
                    m_raw,
                    f_durs,
                    info_text=i_str,
                    scale_pct=self._batch_scale_pct,
                    media_extra=m_ex,
                    target_res=self._batch_target_res,
                    keep_aspect=self._batch_keep_aspect,
                )
                self._batch_item_weights[iid] = (
                    w_est
                    if w_est is not None
                    else self._batch_default_item_work
                )
                self._batch_item_meta[iid] = build_eta_item_meta(
                    f_path,
                    m_raw,
                    f_durs,
                    info_text=i_str,
                    scale_pct=self._batch_scale_pct,
                    media_extra=m_ex,
                    target_res=self._batch_target_res,
                    keep_aspect=self._batch_keep_aspect,
                    auto_crop=self._batch_auto_crop,
                )
              if self._stop_after_current:
                self._sync_stop_allowed_ids_locked()
              new_pct, new_eta = self._compute_overall_progress_locked(
                  force_eta=True, snap_eta=True
              )
              appended_to_batch = True
              self._batch_cond.notify_all()

          if appended_to_batch:
            if new_pct is not None:
              self._apply_overall_progress_ui(new_pct, new_eta, active=True)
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
          elif had_done:
            self.log(
                self.t(
                    "log_added_after_done",
                    count=len(added_tasks),
                    dup_note=dup_note,
                )
            )
          elif had_existing:
            self.log(
                self.t(
                    "log_added_to_queue",
                    count=len(added_tasks),
                    dup_note=dup_note,
                    total=len(self.queue_items),
                )
            )

        self._call_ui(_apply)

      threading.Thread(target=_worker, daemon=True).start()

    def scan_target_dir(self):
      if self.is_running:
        return
      path_str = self.edit_dir.text().strip()
      self._scan_token += 1
      cur_token = self._scan_token
      if not path_str:
        self._set_queue_data([])
        return

      target_path = Path(path_str)
      sort_mode = (
          self.file_sort_mode
          if self.file_sort_mode in FILE_SORT_MODE_KEYS
          else DEFAULT_FILE_SORT_MODE
      )
      self.queue_group.setTitle(self.t("frame_queue_scanning"))

      def _worker():
        cur_lang = self.language
        rows_data: list[dict] = []
        try:
          wake_st, _ = ensure_path_ready_for_io(
              target_path,
              require_file=False,
              cancel_check=lambda: self._closing or cur_token != self._scan_token,
              on_waking=lambda drv: self.log(
                  self.t("log_waking_drive", drive=drv)
              ),
          )
          if wake_st == "cancelled" or cur_token != self._scan_token:
            return
          if wake_st == "ready" and is_supported_media_file(target_path):
            info_s, det_fps, f_durs, m_raw, m_ex = read_media_metadata(
                target_path, lang=cur_lang
            )
            if cur_token != self._scan_token:
              return
            rows_data = [{
                "path": target_path,
                "display_name": target_path.name,
                "info_text": info_s,
                "detected_fps": det_fps,
                "frame_durations": f_durs,
                "meta_raw": m_raw,
                "media_extra": m_ex,
            }]
          elif wake_st == "ready" and target_path.is_dir():
            pairs: list[tuple[Path, str]] = []
            for p in iter_supported_media_in_dir(target_path):
              if cur_token != self._scan_token:
                return
              try:
                rel = str(p.relative_to(target_path))
              except ValueError:
                rel = p.name
              pairs.append((p, rel))
            pairs = sort_path_pairs_by_mode(pairs, sort_mode)
            meta_batch = self._read_metadata_batch(
                [p for p, _ in pairs], lang=cur_lang, cancel_token=cur_token
            )
            if meta_batch is None:
              return
            rows_data = [
                {
                    "path": p,
                    "display_name": rel,
                    "info_text": m[0],
                    "detected_fps": m[1],
                    "frame_durations": m[2],
                    "meta_raw": m[3],
                    "media_extra": m[4],
                }
                for (p, rel), m in zip(pairs, meta_batch)
            ]
        except Exception:
          rows_data = []

        def _apply():
          if cur_token == self._scan_token and not self.is_running:
            self._set_queue_data(rows_data)

        self._call_ui(_apply)

      threading.Thread(target=_worker, daemon=True).start()

    def _set_queue_data(self, rows_data: list[dict]):
      self._cancel_marquee_selection(restore_prev=False)
      self.queue_view.cancel_drag()
      self._stop_selection_preview(clear_canvas=True)
      new_items: list[QueueItem] = []
      for d in rows_data:
        self._next_queue_item_id += 1
        info_s = d["info_text"]
        mr = d["meta_raw"]
        fd = list(d["frame_durations"])
        me = d["media_extra"]
        if mr is not None:
          info_s, _ = format_webp_info_line(
              mr[0], mr[1], mr[2], fd, lang=self.language, media_extra=me
          )
        new_items.append(
            QueueItem(
                item_id=self._next_queue_item_id,
                path=d["path"],
                display_name=d["display_name"],
                info_text=info_s,
                detected_fps=d["detected_fps"],
                frame_durations=fd,
                meta_raw=mr,
                media_extra=me,
                status="pending",
            )
        )
      self.queue_items = new_items
      self.merge_groups = {}
      self.queue_model.notify_reset()
      self._update_queue_header()
      self._update_queue_toolbar_states()

    # ----------------- 內嵌進度與整體 ETA 進度引擎 -----------------
    def _tick_inline_anim(self):
      any_init = any(
          it.status == "processing" and it.progress_pct < 0.0
          for it in self.queue_items
      )
      if any_init and self.is_running:
        self.queue_delegate.advance_init_phase()
        self.queue_view.viewport().update()
      else:
        self._inline_anim_timer.stop()

    def _set_queue_item_status_by_id(self, item_id: int, status: str):
      def _apply():
        idx = self._find_queue_index_by_id(item_id)
        if idx is None:
          return
        it = self.queue_items[idx]
        it.status = status
        if status == "processing":
          with self._batch_lock:
            pct, fps_v, avg_fps_v = self._item_live_progress.setdefault(
                item_id, (-1.0, None, None)
            )
          it.progress_pct = pct
          it.progress_fps = fps_v
          it.progress_avg_fps = avg_fps_v
          if pct < 0.0 and not self._inline_anim_timer.isActive():
            self._inline_anim_timer.start()
        else:
          it.progress_pct = -1.0
          it.progress_fps = None
          it.progress_avg_fps = None
        self.queue_model.notify_row_changed(idx)
        self._update_queue_header()
        self._update_remove_btn_state()
        self._update_clear_done_btn_state()

      self._call_ui(_apply)

    def _get_batch_active_elapsed_locked(self, now: float) -> float:
      if self._batch_start_ts is None:
        return 0.0
      paused = self._batch_paused_total_sec
      if self._batch_pause_started_ts is not None:
        paused += max(
            0.0, now - max(self._batch_start_ts, self._batch_pause_started_ts)
        )
      return max(0.0, (now - self._batch_start_ts) - paused)

    def _get_batch_wall_elapsed_locked(self, now: float) -> float:
      if self._batch_wall_start_ts is None:
        return 0.0
      paused = self._batch_wall_paused_sec
      if self._batch_pause_started_ts is not None:
        paused += max(
            0.0,
            now - max(self._batch_wall_start_ts, self._batch_pause_started_ts),
        )
      return max(0.0, (now - self._batch_wall_start_ts) - paused)

    def _set_item_actual_work(self, item_id: int, actual_work: float):
      actual_w = max(1.0, float(actual_work))
      with self._batch_lock:
        if not self._batch_active:
          return
        self._batch_item_weights[item_id] = actual_w
        self._batch_active_done_work.setdefault(item_id, 0.0)

    def _advance_worker_clock_locked(self, now: float) -> float:
      active_elapsed = self._get_batch_active_elapsed_locked(now)
      if active_elapsed > self._batch_last_sample_ae:
        dt_ae = active_elapsed - self._batch_last_sample_ae
        encoding_ids = [
            iid
            for iid in self._batch_current_item_ids
            if (
                self._batch_active_done_work.get(iid, 0.0) > 0.0
                and iid not in self._batch_item_tail_ae
            )
        ]
        n_enc = min(max(1, self._batch_worker_count), len(encoding_ids))
        if n_enc > 0:
          self._batch_worker_sec += dt_ae * n_enc
          for iid in encoding_ids:
            st = self._batch_item_rate_state.get(iid)
            if st is not None:
              st["enc_sec"] += dt_ae
              st["conc_sec"] += dt_ae * n_enc
        self._batch_last_sample_ae = active_elapsed
      return active_elapsed

    def _update_item_rate_locked(
        self, item_id: int, clamped_w: float, active_elapsed: float
    ):
      if clamped_w <= 0.0:
        return
      st = self._batch_item_rate_state.get(item_id)
      if st is None:
        self._batch_item_rate_state[item_id] = {
            "first_ae": active_elapsed,
            "first_w": clamped_w,
            "last_ae": active_elapsed,
            "last_w": clamped_w,
            "last_rate_ae": active_elapsed,
            "enc_sec": 0.0,
            "conc_sec": 0.0,
            "samples": deque([(active_elapsed, clamped_w)]),
            "ema_rate": None,
        }
        return
      st["last_ae"] = active_elapsed
      st["last_w"] = clamped_w
      samples: deque[tuple[float, float]] = st["samples"]
      if not samples or (active_elapsed - samples[-1][0]) >= 0.35:
        samples.append((active_elapsed, clamped_w))
        while len(samples) > 2 and (active_elapsed - samples[1][0]) >= 10.0:
          samples.popleft()
      item_dt = active_elapsed - st["first_ae"]
      item_dw = clamped_w - st["first_w"]
      if item_dt < 0.4 or item_dw <= 0.0:
        return
      cum_rate = item_dw / item_dt
      raw_rate = cum_rate
      if len(samples) >= 2:
        t0, w0 = samples[0]
        win_dt = active_elapsed - t0
        win_dw = clamped_w - w0
        if win_dt >= 2.5 and win_dw > 0.0:
          raw_rate = 0.50 * (win_dw / win_dt) + 0.50 * cum_rate
      prev_ema = st["ema_rate"]
      if prev_ema is None:
        st["ema_rate"] = raw_rate
      else:
        dt_step = max(0.05, min(10.0, active_elapsed - st["last_rate_ae"]))
        alpha_i = 1.0 - math.exp(-dt_step / 4.5)
        st["ema_rate"] = alpha_i * raw_rate + (1.0 - alpha_i) * prev_ema
      st["last_rate_ae"] = active_elapsed

    def _record_item_perf_metrics(self, item_id: int, metrics: dict):
      if not isinstance(metrics, dict):
        return
      if metrics.get("had_pause") or metrics.get("had_custom_args"):
        return
      dst_w = int(metrics.get("dst_w", 0) or 0)
      dst_h = int(metrics.get("dst_h", 0) or 0)
      frames = int(metrics.get("frames", 0) or 0)
      if dst_w <= 0 or dst_h <= 0 or frames <= 0:
        return
      enc_key = str(metrics.get("encoder_key", DEFAULT_ENCODER))
      preset_key = str(metrics.get("preset_key", DEFAULT_PRESET))
      enc_bucket = get_perf_encoder_bucket(enc_key, preset_key)
      media_kind = str(metrics.get("media_kind", "video"))
      is_long = bool(metrics.get("is_long", False))
      auto_crop = bool(metrics.get("auto_crop", False))
      head_s = float(metrics.get("head_sec", 0.0) or 0.0)
      enc_s = float(metrics.get("encode_sec", 0.0) or 0.0)
      tail_s = float(metrics.get("tail_sec", 0.0) or 0.0)

      total_mpix = (float(dst_w) * float(dst_h) * float(frames)) / 1_000_000.0
      mpix_per_sec: float | None = None
      if is_long:
        if enc_s >= 1.5 and frames >= 30:
          mpix_per_sec = total_mpix / enc_s
      else:
        if enc_s >= 0.15 and frames >= 5:
          mpix_per_sec = total_mpix / enc_s

      with self._batch_lock:
        self._advance_worker_clock_locked(time.monotonic())
        st = self._batch_item_rate_state.get(item_id)
        if st is not None and st.get("enc_sec", 0.0) >= 0.2:
          eff_conc = max(
              1, min(4, int(round(float(st["conc_sec"]) / float(st["enc_sec"]))))
          )
        else:
          eff_conc = max(
              1,
              min(
                  self._batch_worker_count,
                  max(1, len(self._batch_current_item_ids)),
              ),
          )

        if mpix_per_sec is not None and enc_bucket == self._batch_enc_bucket:
          pred_rate_px, _, _ = lookup_eta_perf_benchmark(
              self._eta_perf_profile,
              enc_bucket=enc_bucket,
              media_kind=media_kind,
              concurrency=eff_conc,
              dst_area=dst_w * dst_h,
              is_long=is_long,
              auto_crop=auto_crop,
          )
          if pred_rate_px is not None and pred_rate_px > 0.0:
            obs_ratio = (mpix_per_sec * 1_000_000.0) / pred_rate_px
            clamped_ratio = max(0.55, min(1.80, obs_ratio))
            if self._batch_session_ratio is None:
              self._batch_session_ratio = 0.35 * clamped_ratio + 0.65
            else:
              self._batch_session_ratio = (
                  0.25 * clamped_ratio + 0.75 * self._batch_session_ratio
              )

        if update_eta_perf_profile(
            self._eta_perf_profile,
            enc_bucket=enc_bucket,
            media_kind=media_kind,
            concurrency=eff_conc,
            dst_w=dst_w,
            dst_h=dst_h,
            is_long=is_long,
            mpix_per_sec=mpix_per_sec,
            head_sec=head_s,
            tail_sec=tail_s,
            auto_crop=auto_crop,
        ):
          self._eta_profile_dirty = True

    def _estimate_item_prior_locked(
        self, iid: int, target_conc: int, v_worker_live: float | None
    ) -> tuple[float | None, float, float, bool]:
      meta = self._batch_item_meta.get(iid)
      if meta is not None:
        mk = meta["media_kind"]
        dst_area = meta["dst_area"]
        is_long = meta["is_long"]
        auto_crop = meta["auto_crop"]
      else:
        mk = "video"
        dst_area = 1920 * 1080
        is_long = False
        auto_crop = self._batch_auto_crop

      prof_rate, prof_head, prof_tail = lookup_eta_perf_benchmark(
          self._eta_perf_profile,
          enc_bucket=self._batch_enc_bucket,
          media_kind=mk,
          concurrency=target_conc,
          dst_area=dst_area,
          is_long=is_long,
          auto_crop=auto_crop,
      )
      default_head = 1.0 if (auto_crop and mk == "video") else 0.4
      est_head = prof_head if prof_head is not None else default_head
      est_tail = prof_tail if prof_tail is not None else 0.2

      if prof_rate is not None and prof_rate > 0.0:
        if (
            self._batch_has_custom_args
            and v_worker_live is not None
            and v_worker_live > 0.0
        ):
          eff_rate = 0.65 * v_worker_live + 0.35 * prof_rate
        else:
          ratio = (
              max(0.75, min(1.35, float(self._batch_session_ratio)))
              if self._batch_session_ratio is not None
              else 1.0
          )
          eff_rate = prof_rate * ratio
        return eff_rate, est_head, est_tail, True
      return v_worker_live, est_head, est_tail, False

    def _compute_overall_progress_locked(
        self,
        now: float | None = None,
        force_eta: bool = False,
        snap_eta: bool = False,
    ) -> tuple[float, float | None]:
      done_work = self._batch_encoded_work + sum(
          self._batch_active_done_work.values()
      )
      if self._stop_after_current:
        allowed_ids = self._batch_stop_allowed_ids or set()
        allowed_queued_ids = [
            t[0] for t in self._batch_tasks if t[0] in allowed_ids
        ]
        rem_work = sum(
            max(
                0.0,
                self._batch_item_weights.get(iid, 0.0)
                - self._batch_active_done_work.get(iid, 0.0),
            )
            for iid in self._batch_current_item_ids
        ) + sum(
            max(0.0, self._batch_item_weights.get(qid, 0.0))
            for qid in allowed_queued_ids
        )
        has_pending_work = (
            rem_work > 0.0
            or bool(allowed_queued_ids)
            or self._active_worker_count > 0
        )
      else:
        rem_work = sum(
            max(0.0, w - self._batch_active_done_work.get(iid, 0.0))
            for iid, w in self._batch_item_weights.items()
        )
        has_pending_work = (
            rem_work > 0.0 or bool(self._batch_tasks) or self._active_worker_count > 0
        )
      total_work = done_work + rem_work
      if total_work > 0.0:
        raw_pct = (done_work * 100.0) / total_work
        pct = min(99.9, max(0.0, raw_pct)) if has_pending_work else 100.0
      else:
        raw_pct = self._batch_processed * 100.0 / max(1, self._batch_total)
        pct = (
            min(99.9, max(0.0, raw_pct))
            if has_pending_work
            else min(100.0, max(0.0, raw_pct))
        )

      if now is None:
        now = time.monotonic()
      if self._batch_pause_started_ts is not None:
        return pct, self._batch_last_eta_sec

      active_elapsed = self._advance_worker_clock_locked(now)
      if active_elapsed > 0.0 and (
          not self._batch_work_samples
          or (active_elapsed - self._batch_work_samples[-1][0]) >= 0.4
      ):
        self._batch_work_samples.append(
            (active_elapsed, self._batch_worker_sec, done_work)
        )
        while (
            len(self._batch_work_samples) > 2
            and (active_elapsed - self._batch_work_samples[1][0]) >= 20.0
        ):
          self._batch_work_samples.popleft()

      if force_eta or snap_eta or (now - self._batch_last_eta_ts) >= 0.5:
        dt_eta = (
            max(0.0, now - self._batch_last_eta_ts)
            if self._batch_last_eta_ts > 0.0
            else 0.5
        )
        self._batch_last_eta_ts = now

        if done_work > 0.0 and self._batch_worker_sec > 0.25:
          cum_rate = done_work / self._batch_worker_sec
          raw_rate = cum_rate
          if active_elapsed >= 5.0 and len(self._batch_work_samples) >= 2:
            t0, ws0, w0 = self._batch_work_samples[0]
            d_t = active_elapsed - t0
            d_ws = self._batch_worker_sec - ws0
            dw = done_work - w0
            if d_t >= 3.0 and d_ws >= 2.0 and dw > 0.0:
              raw_rate = 0.50 * (dw / d_ws) + 0.50 * cum_rate
          if self._batch_ema_rate is None:
            self._batch_ema_rate = raw_rate
          else:
            alpha_r = 1.0 - math.exp(-max(0.05, min(10.0, dt_eta)) / 6.0)
            self._batch_ema_rate = (
                alpha_r * raw_rate + (1.0 - alpha_r) * self._batch_ema_rate
            )

        v_worker = self._batch_ema_rate
        n_act = len(self._batch_current_item_ids)
        n_q = len(self._batch_tasks)
        eff_act_c = min(self._batch_worker_count, max(1, n_act))
        eff_q_c = min(self._batch_worker_count, max(1, n_act + n_q))

        active_rem_secs: list[float] = []
        queued_durations: list[float] = []
        has_any_rate = False
        has_profile_hit = False

        for iid in self._batch_current_item_ids:
          w_tot = self._batch_item_weights.get(iid, self._batch_default_item_work)
          w_done = self._batch_active_done_work.get(iid, 0.0)
          w_rem = max(0.0, w_tot - w_done)
          prior_rate, est_head, est_tail, from_prof = (
              self._estimate_item_prior_locked(iid, eff_act_c, v_worker)
          )
          if from_prof:
            has_profile_hit = True
          if iid in self._batch_item_tail_ae:
            tail_el = max(0.0, active_elapsed - self._batch_item_tail_ae[iid])
            active_rem_secs.append(max(0.0, est_tail - tail_el))
            has_any_rate = True
            continue
          if w_done <= 0.0:
            start_ae = self._batch_item_start_ae.get(iid, active_elapsed)
            head_el = max(0.0, active_elapsed - start_ae)
            rem_head = max(0.15, est_head - head_el) if est_head > 0.0 else 0.0
            if prior_rate is not None and prior_rate > 0.0:
              active_rem_secs.append(rem_head + (w_tot / prior_rate) + est_tail)
              has_any_rate = True
            continue

          st = self._batch_item_rate_state.get(iid)
          eff_rate = prior_rate
          if st is not None and st["ema_rate"] and st["ema_rate"] > 0.0:
            item_dt = max(0.0, active_elapsed - st["first_ae"])
            item_rate = float(st["ema_rate"])
            meta = self._batch_item_meta.get(iid)
            warmup_s = 4.0 if (meta and meta.get("is_long")) else 2.5
            if prior_rate is not None and prior_rate > 0.0 and item_dt < warmup_s:
              b = min(1.0, max(0.0, item_dt / warmup_s))
              eff_rate = 1.0 / ((b / item_rate) + ((1.0 - b) / prior_rate))
            else:
              eff_rate = item_rate
          if eff_rate is not None and eff_rate > 0.0:
            active_rem_secs.append((w_rem / eff_rate) + est_tail)
            has_any_rate = True

        iter_queued = (
            [t for t in self._batch_tasks if t[0] in (self._batch_stop_allowed_ids or set())]
            if self._stop_after_current
            else self._batch_tasks
        )
        for t in iter_queued:
          q_iid = t[0]
          w_q = max(
              0.0,
              self._batch_item_weights.get(q_iid, self._batch_default_item_work),
          )
          q_rate, q_head, q_tail, q_prof = self._estimate_item_prior_locked(
              q_iid, eff_q_c, v_worker
          )
          if q_prof:
            has_profile_hit = True
          if q_rate is not None and q_rate > 0.0:
            queued_durations.append(q_head + (w_q / q_rate) + q_tail)
            has_any_rate = True

        ready_eta = has_any_rate and (
            (has_profile_hit and (done_work > 0.0 or active_elapsed >= 0.5))
            or (active_elapsed >= 1.0 and done_work > 0.0)
        )
        if not ready_eta:
          self._batch_last_eta_sec = None
        else:
          raw_eta = (
              estimate_parallel_makespan(
                  active_rem_secs,
                  queued_durations,
                  worker_count=self._batch_worker_count,
              )
              if (active_rem_secs or queued_durations)
              else 0.0
          )
          self._batch_last_eta_sec = smooth_eta_display(
              self._batch_last_eta_sec, raw_eta, dt_sec=dt_eta, snap=snap_eta
          )
      return pct, self._batch_last_eta_sec

    def _apply_overall_progress_ui(
        self, pct: float, eta_sec: float | None, active: bool = True
    ):
      self._overall_progress_pct = max(0.0, min(100.0, float(pct)))
      self._overall_progress_active = bool(active)
      if active:
        if self._overall_progress_pct <= 0.0:
          lbl = self.t("prog_initializing")
        else:
          pct_str = (
              f"{max(0.1, self._overall_progress_pct):.1f}"
              if self._overall_progress_pct < 1.0
              else str(min(99, int(self._overall_progress_pct)))
          )
          lbl = self.t("prog_eta_fmt", pct=pct_str, eta=format_eta(eta_sec))
        self.progress.set_progress(self._overall_progress_pct, lbl)
      else:
        self.progress.set_progress(self._overall_progress_pct, None)

    def _finish_overall_progress_ui(
        self, completed: bool, elapsed_sec: float | None = None
    ):
      self._eta_timer.stop()
      if completed:
        self._overall_progress_pct = 100.0
        self._overall_progress_active = False
        if elapsed_sec is not None:
          self._batch_last_elapsed_sec = max(0.0, float(elapsed_sec))
          lbl = self.t(
              "prog_done_elapsed_fmt",
              elapsed=format_elapsed(self._batch_last_elapsed_sec),
          )
          self.progress.set_progress(100.0, lbl)
        else:
          self._batch_last_elapsed_sec = None
          self._apply_overall_progress_ui(100.0, None, active=False)
      else:
        self._batch_last_elapsed_sec = None
        self._apply_overall_progress_ui(
            self._overall_progress_pct, None, active=False
        )

    def _eta_tick(self):
      with self._batch_lock:
        if not self._batch_active or self.stop_event.is_set():
          self._eta_timer.stop()
          return
        pct, eta = self._compute_overall_progress_locked()
      self._apply_overall_progress_ui(pct, eta, active=True)

    def _report_item_progress(
        self,
        item_id: int,
        percent: float | int | None = None,
        fps_val: float | None = None,
        completed_work: float | None = None,
        avg_fps_val: float | None = None,
    ):
      schedule = False
      with self._batch_lock:
        work_changed = False
        if completed_work is not None and item_id in self._batch_item_weights:
          clamped_w = max(
              0.0, min(self._batch_item_weights[item_id], float(completed_work))
          )
          if clamped_w > 0.0:
            now_p = time.monotonic()
            if self._batch_start_ts is None:
              self._batch_start_ts = now_p
            ae_now = self._advance_worker_clock_locked(now_p)
            if (
                percent is not None
                and float(percent) >= 100.0
                and item_id not in self._batch_item_tail_ae
            ):
              self._batch_item_tail_ae[item_id] = ae_now
            if clamped_w != self._batch_active_done_work.get(item_id):
              self._batch_active_done_work[item_id] = clamped_w
              self._update_item_rate_locked(item_id, clamped_w, ae_now)
              work_changed = True
          elif clamped_w != self._batch_active_done_work.get(item_id):
            self._batch_active_done_work[item_id] = clamped_w
            work_changed = True

        cur_pct, cur_fps, cur_avg_fps = self._item_live_progress.get(
            item_id, (-1.0, None, None)
        )
        new_pct = (
            cur_pct
            if percent is None
            else max(-1.0, min(100.0, float(percent)))
        )
        new_fps = cur_fps if fps_val is None else float(fps_val)
        new_avg_fps = (
            cur_avg_fps if avg_fps_val is None else float(avg_fps_val)
        )
        if (
            not work_changed
            and (new_pct, new_fps, new_avg_fps) == (cur_pct, cur_fps, cur_avg_fps)
            and item_id in self._item_live_progress
        ):
          return
        self._item_live_progress[item_id] = (new_pct, new_fps, new_avg_fps)
        self._dirty_progress_ids.add(item_id)
        if not self._progress_flush_scheduled:
          self._progress_flush_scheduled = True
          schedule = True

      if schedule:
        self._call_ui_delayed(50, self._flush_queue_progress_ui)

    def _flush_queue_progress_ui(self):
      with self._batch_lock:
        self._progress_flush_scheduled = False
        dirty = list(self._dirty_progress_ids)
        self._dirty_progress_ids.clear()
        snaps = {
            iid: self._item_live_progress.get(iid)
            for iid in dirty
            if iid in self._item_live_progress
        }
        overall_snap = (
            self._compute_overall_progress_locked()
            if (self._batch_active and not self.stop_event.is_set())
            else None
        )

      for iid, snap in snaps.items():
        if snap is None:
          continue
        idx = self._find_queue_index_by_id(iid)
        if idx is None or self.queue_items[idx].status != "processing":
          continue
        self.queue_items[idx].progress_pct = snap[0]
        self.queue_items[idx].progress_fps = snap[1]
        self.queue_items[idx].progress_avg_fps = snap[2]
        self.queue_model.notify_row_changed(idx)

      if overall_snap is not None:
        self._apply_overall_progress_ui(
            overall_snap[0], overall_snap[1], active=True
        )
    # ================= 即時預覽、影片時間軸與待機預覽執行緒 =================
    def _format_display_filename(self, canvas_w: int) -> str:
      max_chars = max(18, min(64, max(200, canvas_w) // 8))
      return truncate_filename_middle(self.preview_filename, max_chars=max_chars)

    def _refresh_preview_info_label(self):
      w = max(120, self.preview_canvas.width())
      if not self.preview_active:
        if self._last_preview_info_text != " \n ":
          self._last_preview_info_text = " \n "
          self.preview_info.setText(" \n ")
        return
      short_name = self._format_display_filename(w)
      fps_label = self.preview_fps_label
      disp_sz = self.preview_canvas.last_display_size
      if (
          self.current_frame_entry is not None
          and self.enable_preview
          and disp_sz is not None
      ):
        _, _, frame_idx, total_frames, _ = self.current_frame_entry
        disp_w, disp_h = disp_sz
        if self._preview_mode == "conversion":
          raw_text = self.t(
              "preview_info_line_conv",
              name=short_name,
              frame=frame_idx,
              total=total_frames,
              w=disp_w,
              h=disp_h,
          )
        else:
          raw_text = self.t(
              "preview_info_line",
              name=short_name,
              frame=frame_idx,
              total=total_frames,
              w=disp_w,
              h=disp_h,
              fps=fps_label,
          )
      else:
        if self._preview_mode == "conversion":
          sub = (
              self.t("preview_waiting_conv")
              if self.enable_preview
              else self.t("preview_off_conv")
          )
        else:
          sub = (
              self.t("preview_waiting", fps=fps_label)
              if self.enable_preview
              else self.t("preview_off_sub", fps=fps_label)
          )
        raw_text = f"{short_name}\n{sub}"

      fm = self._preview_info_fm or QFontMetrics(self.preview_info.font())
      avail_w = max(80, w - 8)
      lines = raw_text.split("\n")
      elided_lines = [
          fm.elidedText(
              ln,
              Qt.TextElideMode.ElideMiddle if idx == 0 else Qt.TextElideMode.ElideRight,
              avail_w,
          )
          for idx, ln in enumerate(lines)
      ]
      final_txt = "\n".join(elided_lines)
      if final_txt != self._last_preview_info_text:
        self._last_preview_info_text = final_txt
        self.preview_info.setText(final_txt)

    def _update_conv_preview_max_size(self):
      """於 UI 主執行緒更新轉檔預覽實體像素上限（供背景解碼執行緒無鎖讀取，避免跨執行緒呼叫 Qt）"""
      if not hasattr(self, "preview_canvas"):
        return
      dpr = max(1.0, float(self.preview_canvas.devicePixelRatioF()))
      if self.exact_preview_size and self.preview_target_size is not None:
        tw, th = self.preview_target_size
        pw = min(PREVIEW_MAX_CACHE[0], max(64, int(round(tw * dpr))))
        ph = min(PREVIEW_MAX_CACHE[1], max(64, int(round(th * dpr))))
      else:
        cw = max(180, self.preview_canvas.width())
        ch = max(140, self.preview_canvas.height())
        pw = min(PREVIEW_MAX_CACHE[0], max(64, int(round(cw * dpr))))
        ph = min(PREVIEW_MAX_CACHE[1], max(64, int(round(ch * dpr))))
      self._conv_preview_max_size = (pw, ph)

    def _on_preview_canvas_resized(self, _w: int, _h: int):
      self._update_conv_preview_max_size()
      self._refresh_preview_info_label()

    def _adjust_window_size_for_preview(self):
      should_resize = (
          self.preview_active
          and self.enable_preview
          and self.exact_preview_size
          and self.preview_target_size is not None
      )
      if not should_resize or self.preview_target_size is None:
        return
      tw, th = self.preview_target_size
      cur_win_w, cur_win_h = self.width(), self.height()
      cur_can_w, cur_can_h = (
          self.preview_canvas.width(),
          self.preview_canvas.height(),
      )
      extra_w = (cur_win_w - cur_can_w) if cur_can_w > 10 else 820
      extra_h = (cur_win_h - cur_can_h) if cur_can_h > 10 else 80
      new_w = max(MIN_WINDOW_WIDTH, tw + extra_w)
      new_h = max(MIN_WINDOW_HEIGHT, th + extra_h)
      if self.last_resized_size == (new_w, new_h) and (cur_win_w, cur_win_h) == (
          new_w,
          new_h,
      ):
        return
      if (cur_win_w, cur_win_h) != (new_w, new_h):
        self.resize(new_w, new_h)
      self.last_resized_size = (new_w, new_h)

    def _refresh_current_preview_display(self):
      if self.current_frame_entry is None or not self.enable_preview or not self.preview_active:
        self.preview_canvas.clear_frame(self.preview_status_text)
        self._refresh_preview_info_label()
        return
      _, _raw_img, _f_idx, _tot, exact_target = self.current_frame_entry
      eff_target = (
          self.preview_target_size
          if (self._preview_mode == "selection" and self.preview_target_size is not None)
          else exact_target
      )
      self.preview_canvas.update_display_options(
          self.exact_preview_size, eff_target, self.upscale_preview
      )
      self._refresh_preview_info_label()

    def _refresh_selection_preview_output_size(self):
      if (
          self.is_running
          or not self.preview_active
          or self._preview_mode != "selection"
      ):
        return
      src_sz = self._sel_preview_src_size
      if src_sz is None and self.current_frame_entry is not None:
        src_sz = self.current_frame_entry[1].orig_size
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
        self.current_frame_entry = (e[0], e[1], e[2], e[3], new_target)
      if self.exact_preview_size and self.enable_preview:
        self._adjust_window_size_for_preview()
        self._refresh_current_preview_display()

    def _push_preview_frame(
        self,
        raw_img: _RawFrameImage,
        frame_idx: int,
        total_frames: int,
        session_id: int,
        exact_target: tuple[int, int] | None = None,
    ):
      with self.preview_lock:
        if session_id != self._preview_session_id:
          return
        self._next_frame_id += 1
        self._latest_preview_frame = (
            self._next_frame_id,
            raw_img,
            frame_idx,
            max(total_frames, frame_idx),
            exact_target,
        )

    def _try_claim_preview(
        self, item_id: int, filename: str, output_size: tuple[int, int]
    ) -> int | None:
      with self.preview_lock:
        if (
            self._preview_owner_item_id is not None
            and self._preview_owner_item_id != item_id
        ):
          return None
        self._preview_owner_item_id = item_id
      return self.start_preview(
          filename, self.t("proc_fps_idle"), output_size, owner_item_id=item_id
      )

    def _release_preview_owner(self, item_id: int):
      with self.preview_lock:
        if self._preview_owner_item_id == item_id:
          self._preview_owner_item_id = None

    def start_preview(
        self,
        filename: str,
        fps_label: str,
        output_size: tuple[int, int],
        owner_item_id: int | None = None,
    ) -> int:
      self._sel_preview_ids = ()
      with self._sel_preview_lock:
        self._sel_preview_token += 1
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
        self._latest_preview_frame = None
        self._next_frame_id = 0

      def _init():
        with self.preview_lock:
          if session_id != self._preview_session_id:
            return
        self._preview_timer.stop()
        self.video_timeline_bar.hide()
        self._preview_mode = "conversion"
        self.preview_active = True
        self.preview_fps_label = fps_label
        self.preview_filename = filename
        self.preview_target_size = output_size
        self.current_frame_entry = None
        self._displayed_frame_id = None
        self._set_preview_status(
            "preview_loading" if self.enable_preview else "preview_disabled"
        )
        self._adjust_window_size_for_preview()
        self._update_conv_preview_max_size()
        self.preview_canvas.clear_frame(self.preview_status_text)
        self._refresh_preview_info_label()
        if self.enable_preview:
          self._preview_timer.start(
              max(16, int(round(1000.0 / CONV_PREVIEW_MAX_FPS)))
          )

      self._call_ui(_init)
      return session_id

    def stop_preview(self):
      with self.preview_lock:
        self._preview_session_id += 1
        session_id = self._preview_session_id
        self._preview_owner_item_id = None
        self._latest_preview_frame = None

      def _clear():
        with self.preview_lock:
          if session_id != self._preview_session_id:
            return
        self._preview_mode = "none"
        self.preview_active = False
        self._preview_timer.stop()
        self.current_frame_entry = None
        self._displayed_frame_id = None
        self.preview_filename = ""
        self.preview_target_size = None
        self.last_resized_size = None
        self._set_preview_status("preview_idle")
        self.preview_canvas.clear_frame(self.preview_status_text)
        self._refresh_preview_info_label()

      self._call_ui(_clear)

    def _stop_selection_preview(self, clear_canvas: bool = True):
      self._sel_preview_ids = ()
      with self._sel_preview_lock:
        self._sel_preview_token += 1
        self._sel_preview_playlist = []
        self._sel_preview_current_id = None
        self._sel_preview_paused = False
        self._sel_preview_dragging = False
        self._sel_preview_seek_target = None
        self._sel_preview_video_dur = None
        self._sel_preview_cond.notify_all()

      self.video_timeline_bar.hide()
      if self._preview_mode != "selection":
        return

      with self.preview_lock:
        self._preview_session_id += 1
        self._latest_preview_frame = None

      self._preview_mode = "none"
      self.preview_active = False
      self._preview_timer.stop()
      self.current_frame_entry = None
      self._displayed_frame_id = None
      self.preview_filename = ""
      self.preview_target_size = None
      self._sel_preview_src_size = None
      self.last_resized_size = None
      self._set_preview_status("preview_idle")
      if clear_canvas:
        self.preview_canvas.clear_frame(self.preview_status_text)
        self._refresh_preview_info_label()

    def _sync_selection_preview(self, force_restart: bool = False):
      if self.is_running:
        return
      selected = self._get_selected_file_indices()
      if not selected:
        self._stop_selection_preview(clear_canvas=True)
        return

      playlist_ids = tuple(self.queue_items[i].item_id for i in selected)
      if (
          not force_restart
          and self._preview_mode == "selection"
          and playlist_ids == self._sel_preview_ids
      ):
        return

      fallback_fps = self._get_effective_output_fps()
      auto_fps = bool(self.chk_auto_fps.isChecked())
      auto_crop_now = bool(self.chk_auto_crop.isChecked())
      playlist = [
          (
              self.queue_items[i].item_id,
              self.queue_items[i].path,
              self.queue_items[i].display_name,
              list(self.queue_items[i].frame_durations),
              self.queue_items[i].detected_fps,
          )
          for i in selected
      ]

      if not force_restart and self._preview_mode == "selection":
        live_updated = False
        new_title = ""
        with self._sel_preview_lock:
          cur_id = self._sel_preview_current_id
          if cur_id is not None and cur_id in playlist_ids:
            speed_ch = (
                fallback_fps != self._sel_preview_fallback_fps
                or auto_fps != self._sel_preview_auto_fps
            )
            crop_ch = auto_crop_now != self._sel_preview_auto_crop
            self._sel_preview_playlist = playlist
            self._sel_preview_fallback_fps = fallback_fps
            self._sel_preview_auto_fps = auto_fps
            self._sel_preview_auto_crop = auto_crop_now
            if speed_ch:
              self._sel_preview_speed_ver += 1
            if crop_ch:
              self._sel_preview_crop_ver += 1
            if speed_ch or crop_ch:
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

      self._sel_preview_ids = playlist_ids
      self._preview_mode = "selection"
      with self.preview_lock:
        self._preview_session_id += 1
        session_id = self._preview_session_id
        self._latest_preview_frame = None
        self._next_frame_id = 0

      self.video_timeline_bar.hide()
      self._preview_timer.stop()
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
      self._displayed_frame_id = None
      self._set_preview_status(
          "preview_loading" if self.enable_preview else "preview_disabled"
      )
      self.preview_canvas.clear_frame(self.preview_status_text)
      self._refresh_preview_info_label()
      self._preview_timer.start(
          max(8, int(round(1000.0 / (PREVIEW_MAX_FPS * 1.5))))
      )

      with self._sel_preview_lock:
        self._sel_preview_token += 1
        self._sel_preview_session_id = session_id
        self._sel_preview_playlist = playlist
        self._sel_preview_current_id = playlist[0][0]
        self._sel_preview_fallback_fps = fallback_fps
        self._sel_preview_auto_fps = auto_fps
        self._sel_preview_auto_crop = auto_crop_now
        self._sel_preview_paused = False
        self._sel_preview_dragging = False
        self._sel_preview_seek_target = None
        self._sel_preview_video_dur = None
        self._sel_preview_cond.notify_all()

    def _tick_preview(self):
      if not self.preview_active or not self.enable_preview or self._window_minimized:
        return
      if self._preview_mode == "selection" or self.resume_event.is_set():
        latest = None
        with self.preview_lock:
          if (
              self._latest_preview_frame is not None
              and self._latest_preview_frame[0] != self._displayed_frame_id
          ):
            latest = self._latest_preview_frame
        if latest is not None:
          self.current_frame_entry = latest
          self._displayed_frame_id = latest[0]
          eff_target = (
              self.preview_target_size
              if (
                  self._preview_mode == "selection"
                  and self.preview_target_size is not None
              )
              else latest[4]
          )
          self.preview_canvas.set_frame(
              latest[1],
              exact=self.exact_preview_size,
              exact_target=eff_target,
              upscale=self.upscale_preview,
          )
          self._refresh_preview_info_label()

    def _show_video_timeline(self, duration_sec: float, current_sec: float = 0.0):
      with self._sel_preview_lock:
        paused = self._sel_preview_paused
      self.video_timeline_bar.configure_media(
          duration_sec=duration_sec, current_sec=current_sec, paused=paused
      )
      self.video_timeline_bar.show()

    def _on_timeline_toggle_play(self):
      with self._sel_preview_lock:
        if self._sel_preview_video_dur is None:
          return
        self._sel_preview_paused = not self._sel_preview_paused
        paused = self._sel_preview_paused
        self._sel_preview_cond.notify_all()
      self.video_timeline_bar.set_paused(paused)

    def _on_timeline_seek_start(self):
      with self._sel_preview_lock:
        self._sel_preview_dragging = True
        self._sel_preview_cond.notify_all()

    def _on_timeline_seek(self, target_sec: float):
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
      with self._sel_preview_lock:
        dur = self._sel_preview_video_dur
        if dur is None or dur <= 0.0:
          return
        step = (
            (1.0 / max(1.0, self._sel_preview_video_fps))
            if self._sel_preview_paused
            else max(0.1, min(1.0, dur / 30.0))
        )
        target = max(
            0.0, min(dur, self._sel_preview_last_rel_sec + (step if direction > 0 else -step))
        )
        self._sel_preview_seek_target = target
        self._sel_preview_last_rel_sec = target
        self._sel_preview_seek_ver += 1
        self._sel_preview_cond.notify_all()
      self.video_timeline_bar.set_position(target, dur)

    def _sleep_selection_preview(
        self,
        seconds: float,
        token: int,
        expected_speed_ver: int | None = None,
        expected_seek_ver: int | None = None,
        expected_crop_ver: int | None = None,
        break_on_pause: bool = False,
    ) -> bool:
      deadline = time.monotonic() + seconds
      with self._sel_preview_lock:
        while True:
          if (
              self._sel_preview_stop
              or token != self._sel_preview_token
              or self.is_running
          ):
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
          if (
              expected_crop_ver is not None
              and self._sel_preview_crop_ver != expected_crop_ver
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

    def _get_preview_video_crop_box(
        self,
        video_path: Path,
        src_w: int,
        src_h: int,
        dur_sec: float | None,
        token: int,
    ) -> tuple[tuple[int, int, int, int] | None, bool]:
      try:
        st = video_path.stat()
        cache_key: object = (_norm_path_key(video_path), st.st_size, st.st_mtime_ns)
      except OSError:
        cache_key = _norm_path_key(video_path)
      with self._preview_crop_cache_lock:
        if cache_key in self._preview_crop_cache:
          return self._preview_crop_cache[cache_key], True

      win = self

      class _CropStopGuard:

        def is_set(self) -> bool:
          return (
              token != win._sel_preview_token
              or win.is_running
              or not win._sel_preview_auto_crop
          )

      guard = _CropStopGuard()
      box = detect_video_black_borders(
          video_path, src_w, src_h, dur_sec=dur_sec,
          stop_event=guard, use_multithread=False,
      )
      if guard.is_set():
        return None, False
      with self._preview_crop_cache_lock:
        if len(self._preview_crop_cache) >= 64:
          try:
            self._preview_crop_cache.pop(next(iter(self._preview_crop_cache)))
          except StopIteration:
            pass
        self._preview_crop_cache[cache_key] = box
      return box, True

    def _selection_preview_worker(self):
      last_run_token = 0
      while True:
        with self._sel_preview_lock:
          while not self._sel_preview_stop:
            cur_token = self._sel_preview_token
            if (
                cur_token != last_run_token
                and bool(self._sel_preview_playlist)
                and not self.is_running
            ):
              cur_sid = self._sel_preview_session_id
              last_run_token = cur_token
              break
            self._sel_preview_cond.wait(timeout=0.2)
          if self._sel_preview_stop:
            return
        try:
          self._run_selection_preview_session(cur_token, cur_sid)
        except Exception:
          pass

    def _run_selection_preview_session(self, token: int, session_id: int):
      last_played_id: int | None = None
      consecutive_failures = 0
      prev_pix_fmt = "bgr0" if sys.byteorder == "little" else "rgb24"
      sel_reformatter = _make_video_reformatter()

      while (
          not self._sel_preview_stop
          and token == self._sel_preview_token
          and not self.is_running
      ):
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
                (k for k, it in enumerate(pl) if it[0] == last_played_id), None
            )
            next_idx = ((prev_idx + 1) % len(pl)) if prev_idx is not None else 0
          iid, webp_path, disp_name, pre_durs, pre_fps = pl[next_idx]
          self._sel_preview_current_id = iid
        last_played_id = iid

        while not self.enable_preview:
          if not self._sleep_selection_preview(0.05, token):
            return

        def _on_preview_waking(drv_label: str):
          def _show_waking():
            if token != self._sel_preview_token or self.is_running:
              return
            self._set_preview_status("preview_waking_drive", drive=drv_label)
            self.current_frame_entry = None
            self.preview_canvas.clear_frame(self.preview_status_text)
            self._refresh_preview_info_label()

          self._call_ui(_show_waking)

        wake_st, woke_slow = ensure_path_ready_for_io(
            webp_path,
            require_file=True,
            cancel_check=lambda: (
                token != self._sel_preview_token
                or self.is_running
                or self._closing
            ),
            on_waking=_on_preview_waking,
        )
        if wake_st == "cancelled":
          return
        file_ready = wake_st == "ready"
        if file_ready:
          try:
            file_ready = webp_path.is_file()
          except OSError:
            file_ready = False

        if woke_slow and file_ready:
          def _restore_loading():
            if token != self._sel_preview_token or self.is_running:
              return
            self._set_preview_status("preview_loading")
            self.preview_canvas.clear_frame(self.preview_status_text)

          self._call_ui(_restore_loading)

        if not file_ready:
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
              self.preview_canvas.clear_frame(self.preview_status_text)
              self._refresh_preview_info_label()

            self._call_ui(_show_missing)
            return
          continue

        try:
          def _apply_fps_ui(t_snap: dict):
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
            def _upd():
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
                  target_res=(
                      self.saved_target_res if self.use_target_res else None
                  ),
                  keep_aspect=self.target_res_keep_aspect,
              )
              if video_dur is not None and video_dur > 0.0:
                self._show_video_timeline(video_dur, 0.0)
              else:
                self.video_timeline_bar.hide()
              self._adjust_window_size_for_preview()
              _apply_fps_ui(t_snap)

            self._call_ui(_upd)

          if is_video_media_path(webp_path):
            with av.open(str(webp_path), mode="r") as v_in:
              if not v_in.streams.video:
                raise RuntimeError("No video stream")
              vs = v_in.streams.video[0]
              try:
                vs.codec_context.thread_count = 1
              except Exception:
                pass
              vw = int(
                  getattr(vs, "width", 0)
                  or getattr(vs.codec_context, "width", 0)
                  or 2
              )
              vh = int(
                  getattr(vs, "height", 0)
                  or getattr(vs.codec_context, "height", 0)
                  or 2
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

              with self._sel_preview_lock:
                cur_auto_crop = self._sel_preview_auto_crop
                crop_ver = self._sel_preview_crop_ver
              detected_crop_ready = False
              detected_crop_box = None
              active_crop = None
              if cur_auto_crop:
                det_box, det_ok = self._get_preview_video_crop_box(
                    webp_path, vw, vh, dur_s, token
                )
                if token != self._sel_preview_token or self.is_running:
                  return
                if det_ok:
                  detected_crop_box = det_box
                  detected_crop_ready = True
                with self._sel_preview_lock:
                  cur_auto_crop = self._sel_preview_auto_crop
                  crop_ver = self._sel_preview_crop_ver
                active_crop = (
                    detected_crop_box
                    if (cur_auto_crop and detected_crop_ready)
                    else None
                )
              eff_vw, eff_vh = (
                  (active_crop[2], active_crop[3])
                  if active_crop is not None
                  else (vw, vh)
              )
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
              _post_item_meta(
                  iid, disp_name, timing, (eff_vw, eff_vh), video_dur=dur_s
              )

              v_tb = vs.time_base or Fraction(1, 90000)
              origin_pts_sec: float | None = None
              last_rel_sec: float | None = None
              play_origin_wall: float | None = None
              play_origin_rel = 0.0
              next_cfr_slot = 0
              next_cap_slot = 0
              last_pushed_wall = 0.0
              last_tl_push_wall = 0.0
              pushed_any = False
              pts_inferred_fps = False
              last_raw_img: _RawFrameImage | None = None
              last_pushed_idx = 1
              last_pushed_tot = max(2, est_n)

              def _post_tl(rel_pos: float, force_tl: bool = False):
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
                self._call_ui(
                    lambda rp=rel_pos, ds=d_snap: (
                        self.video_timeline_bar.set_position(rp, ds)
                        if (token == self._sel_preview_token and not self.is_running)
                        else None
                    )
                )

              def _sync_speed(cur_rel: float | None) -> bool:
                nonlocal speed_ver, auto_fps, fallback_fps, timing
                nonlocal play_origin_wall, play_origin_rel, next_cfr_slot, next_cap_slot
                with self._sel_preview_lock:
                  if self._sel_preview_speed_ver == speed_ver:
                    return False
                  speed_ver = self._sel_preview_speed_ver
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
                self._call_ui(lambda ts=timing: _apply_fps_ui(ts))
                if cur_rel is not None and play_origin_wall is not None:
                  play_origin_wall = time.monotonic()
                  play_origin_rel = cur_rel
                  next_cfr_slot = int(
                      (cur_rel + 1e-6) / max(1e-6, timing["default_delay_sec"])
                  )
                  next_cap_slot = int((cur_rel + 1e-6) * float(PREVIEW_MAX_FPS))
                return True

              def _sync_crop(repush: bool = False) -> bool:
                nonlocal cur_auto_crop, crop_ver, detected_crop_ready
                nonlocal detected_crop_box, active_crop, eff_vw, eff_vh
                with self._sel_preview_lock:
                  if (
                      self._sel_preview_crop_ver == crop_ver
                      and self._sel_preview_auto_crop == cur_auto_crop
                  ):
                    return False
                  crop_ver = self._sel_preview_crop_ver
                  cur_auto_crop = self._sel_preview_auto_crop
                if cur_auto_crop and not detected_crop_ready:
                  det_b, det_ok = self._get_preview_video_crop_box(
                      webp_path, vw, vh, dur_s, token
                  )
                  if token != self._sel_preview_token or self.is_running:
                    return False
                  if det_ok:
                    detected_crop_box = det_b
                    detected_crop_ready = True
                  with self._sel_preview_lock:
                    crop_ver = self._sel_preview_crop_ver
                    cur_auto_crop = self._sel_preview_auto_crop
                active_crop = (
                    detected_crop_box
                    if (cur_auto_crop and detected_crop_ready)
                    else None
                )
                eff_vw, eff_vh = (
                    (active_crop[2], active_crop[3])
                    if active_crop is not None
                    else (vw, vh)
                )
                new_out = compute_output_dimensions(
                    eff_vw,
                    eff_vh,
                    scale_pct=self.scale_pct,
                    target_res=(
                        self.saved_target_res if self.use_target_res else None
                    ),
                    keep_aspect=self.target_res_keep_aspect,
                )

                def _upd_crop(ss=(eff_vw, eff_vh), osz=new_out):
                  if token != self._sel_preview_token or self.is_running:
                    return
                  self._sel_preview_src_size = ss
                  self.preview_target_size = osz
                  if self.exact_preview_size and self.enable_preview:
                    self._adjust_window_size_for_preview()

                self._call_ui(_upd_crop)
                if repush and last_raw_img is not None and self.enable_preview:
                  disp_im = apply_preview_crop_image(
                      last_raw_img, active_crop, vw, vh
                  )
                  self._push_preview_frame(
                      disp_im,
                      last_pushed_idx,
                      last_pushed_tot,
                      session_id,
                      exact_target=new_out,
                  )
                return True

              pending_seek: float | None = None
              active_seek_target: float | None = None
              seek_decoded_count = 0
              last_seek_frame = None
              last_seek_rel = 0.0
              seq_idx = 0

              while token == self._sel_preview_token and not self.is_running:
                if pending_seek is not None:
                  target_rel = max(
                      0.0,
                      min(dur_s, pending_seek)
                      if (dur_s and dur_s > 0.0)
                      else pending_seek,
                  )
                  pending_seek = None
                  base_org = origin_pts_sec if origin_pts_sec is not None else 0.0
                  offset = (
                      0
                      if (target_rel <= 0.005 and base_org <= 0.05)
                      else int(round((base_org + target_rel) / float(v_tb)))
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
                _v_iter = _iter_decoded_frames_safe(v_in, vs)
                try:
                  for vfrm in _v_iter:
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
                      if (
                          eff_pre_fps is None
                          and not pts_inferred_fps
                          and last_rel_sec is not None
                          and (rel_sec - last_rel_sec) > 0.001
                      ):
                        inf = 1.0 / (rel_sec - last_rel_sec)
                        if 0.1 <= inf <= 240.0:
                          eff_pre_fps = float(fps_to_rate(inf))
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
                          self._call_ui(lambda ts=timing: _apply_fps_ui(ts))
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
                            if (eff_pre_fps and eff_pre_fps > 0)
                            else timing["default_delay_sec"]
                        )
                        rel_sec = last_rel_sec + step_fb
                      last_rel_sec = rel_sec

                    fps_i = (
                        eff_pre_fps
                        if (eff_pre_fps and eff_pre_fps > 0)
                        else float(fallback_fps or 30)
                    )
                    seq_idx = max(1, int(round(rel_sec * fps_i)) + 1)

                    just_landed = False
                    if active_seek_target is not None:
                      seek_decoded_count += 1
                      last_seek_frame = vfrm
                      last_seek_rel = rel_sec
                      if rel_sec < active_seek_target - 0.02 and seek_decoded_count < 1500:
                        continue
                      active_seek_target = None
                      last_seek_frame = None
                      just_landed = True
                      play_origin_wall = time.monotonic()
                      play_origin_rel = rel_sec
                      cfr_step = max(1e-6, timing["default_delay_sec"])
                      next_cfr_slot = int((rel_sec + 1e-6) / cfr_step) + 1
                      next_cap_slot = int((rel_sec + 1e-6) * float(PREVIEW_MAX_FPS)) + 1

                    _sync_speed(rel_sec)
                    if not just_landed:
                      if auto_fps:
                        if timing["is_capped"]:
                          cap_slot = int((rel_sec + 1e-6) * float(PREVIEW_MAX_FPS))
                          if pushed_any and cap_slot < next_cap_slot:
                            continue
                          next_cap_slot = cap_slot + 1
                        target_rel = rel_sec
                      else:
                        cfr_step = max(1e-6, timing["default_delay_sec"])
                        slot_i = int((rel_sec + 1e-6) / cfr_step)
                        if pushed_any and slot_i < next_cfr_slot:
                          continue
                        target_rel = slot_i * cfr_step
                        next_cfr_slot = slot_i + 1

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
                          _sync_crop(repush=True)
                          if _sync_speed(rel_sec):
                            target_rel = rel_sec
                            if not auto_fps:
                              cfr_step = max(1e-6, timing["default_delay_sec"])
                              next_cfr_slot = int((rel_sec + 1e-6) / cfr_step) + 1
                            break
                          rem = (
                              play_origin_wall + (target_rel - play_origin_rel)
                          ) - time.monotonic()
                          if rem <= 0.0:
                            break
                          if not self._sleep_selection_preview(
                              min(rem, 0.25),
                              token,
                              expected_speed_ver=speed_ver,
                              expected_seek_ver=seek_ver,
                              expected_crop_ver=crop_ver,
                              break_on_pause=True,
                          ):
                            return
                        if seek_interrupted:
                          break
                        now_after = time.monotonic()
                        lag = now_after - (
                            play_origin_wall + (target_rel - play_origin_rel)
                        )
                        if pushed_any and lag > 0.05:
                          if (now_after - last_pushed_wall) < 0.10:
                            continue
                          play_origin_wall = now_after
                          play_origin_rel = target_rel

                    _sync_crop(repush=False)
                    raw_im = _av_frame_to_raw_image(
                        vfrm,
                        target_fmt=prev_pix_fmt,
                        max_size=PREVIEW_MAX_CACHE,
                        interpolation="BILINEAR",
                        reformatter=sel_reformatter,
                        preserve_stride=True,
                    )
                    last_raw_img = raw_im
                    last_pushed_idx = seq_idx
                    last_pushed_tot = max(est_n, seq_idx)
                    disp_im = apply_preview_crop_image(
                        raw_im, active_crop, vw, vh
                    )
                    cur_out = compute_output_dimensions(
                        eff_vw,
                        eff_vh,
                        scale_pct=self.scale_pct,
                        target_res=(
                            self.saved_target_res if self.use_target_res else None
                        ),
                        keep_aspect=self.target_res_keep_aspect,
                    )
                    self._push_preview_frame(
                        disp_im,
                        last_pushed_idx,
                        last_pushed_tot,
                        session_id,
                        exact_target=cur_out,
                    )
                    with self._sel_preview_lock:
                      if self._sel_preview_seek_target is None:
                        self._sel_preview_last_rel_sec = rel_sec
                    _post_tl(rel_sec, force_tl=just_landed)
                    last_pushed_wall = time.monotonic()
                    pushed_any = True
                    consecutive_failures = 0

                    was_held = False
                    while token == self._sel_preview_token and not self.is_running:
                      _sync_crop(repush=True)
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
                          0.05,
                          token,
                          expected_seek_ver=seek_ver,
                          expected_crop_ver=crop_ver,
                      ):
                        return
                    if seek_interrupted:
                      break
                    if was_held:
                      play_origin_wall = time.monotonic()
                      play_origin_rel = rel_sec
                finally:
                  try:
                    _v_iter.close()
                  except Exception:
                    pass
                if seek_interrupted or pending_seek is not None:
                  continue

                if active_seek_target is not None and last_seek_frame is not None:
                  _sync_crop(repush=False)
                  raw_im = _av_frame_to_raw_image(
                      last_seek_frame,
                      target_fmt=prev_pix_fmt,
                      max_size=PREVIEW_MAX_CACHE,
                      interpolation="BILINEAR",
                      reformatter=sel_reformatter,
                      preserve_stride=True,
                  )
                  last_raw_img = raw_im
                  end_idx = max(est_n, seq_idx)
                  last_pushed_idx = end_idx
                  last_pushed_tot = end_idx
                  disp_im = apply_preview_crop_image(
                      raw_im, active_crop, vw, vh
                  )
                  cur_out = compute_output_dimensions(
                      eff_vw,
                      eff_vh,
                      scale_pct=self.scale_pct,
                      target_res=(
                          self.saved_target_res if self.use_target_res else None
                      ),
                      keep_aspect=self.target_res_keep_aspect,
                  )
                  self._push_preview_frame(
                      disp_im, end_idx, end_idx, session_id, exact_target=cur_out
                  )
                  end_pos = dur_s if (dur_s and dur_s > 0.0) else last_seek_rel
                  with self._sel_preview_lock:
                    self._sel_preview_last_rel_sec = end_pos
                  _post_tl(end_pos, force_tl=True)
                  active_seek_target = None
                  last_seek_frame = None
                  pushed_any = True
                  consecutive_failures = 0

                eof_seek = False
                while token == self._sel_preview_token and not self.is_running:
                  _sync_crop(repush=True)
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
                      0.05,
                      token,
                      expected_seek_ver=seek_ver,
                      expected_crop_ver=crop_ver,
                  ):
                    return
                if eof_seek or pending_seek is not None:
                  continue

                if pushed_any and token == self._sel_preview_token and not self.is_running:
                  tail_d = min(1.0, max(0.016, timing["default_delay_sec"]))
                  if not self._sleep_selection_preview(
                      tail_d,
                      token,
                      expected_speed_ver=speed_ver,
                      expected_seek_ver=seek_ver,
                      expected_crop_ver=crop_ver,
                  ):
                    return
                  _sync_crop(repush=True)
                  with self._sel_preview_lock:
                    if self._sel_preview_seek_target is not None:
                      pending_seek = self._sel_preview_seek_target
                      self._sel_preview_seek_target = None
                      seek_ver = self._sel_preview_seek_ver
                  if pending_seek is not None:
                    continue
                break
            continue

          # 動圖／靜態圖預覽 (WebP / GIF / APNG / PNG)
          img_is_webp = webp_path.suffix.lower() == ".webp"
          img_may_alpha = (
              inspect_webp_alpha_needed(webp_path) if img_is_webp else True
          )
          with _open_pyav_image_container(
              webp_path, is_anim_hint=(len(pre_durs) > 1)
          ) as img_in:
            if not img_in.streams.video:
              raise RuntimeError("No image stream")
            img_vs = img_in.streams.video[0]
            try:
              img_vs.codec_context.thread_count = 1
            except Exception:
              pass
            hdr_n = int(getattr(img_vs, "frames", 0) or 0)
            n_frames = (
                len(pre_durs)
                if len(pre_durs) > 1
                else (hdr_n if hdr_n > 1 else 1)
            )
            strict_n = len(pre_durs) > 1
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

            src_img_sz: tuple[int, int] | None = None
            alpha_graph = None
            alpha_sig = None
            alpha_failed = False
            posted_meta = False
            _img_iter = _iter_decoded_frames_safe(img_in, img_vs)
            try:
              for f_idx, frm in enumerate(_img_iter, start=1):
                if token != self._sel_preview_token or self.is_running:
                  return
                if strict_n and f_idx > n_frames:
                  break
                while not self.enable_preview:
                  if not self._sleep_selection_preview(0.05, token):
                    return
                t0 = time.monotonic()
                if src_img_sz is None:
                  src_img_sz = (int(frm.width), int(frm.height))
                if not posted_meta:
                  _post_item_meta(
                      iid, disp_name, timing, src_img_sz, video_dur=None
                  )
                  posted_meta = True

                raw_fmt_name = str(
                    getattr(getattr(frm, "format", None), "name", "") or ""
                ).lower()
                preview_raw = None
                if img_may_alpha and _is_alpha_pix_fmt(raw_fmt_name):
                  if not alpha_failed:
                    cur_sig = (frm.width, frm.height, raw_fmt_name)
                    try:
                      if alpha_graph is None or alpha_sig != cur_sig:
                        alpha_graph = _create_alpha_black_filter_graph(
                            img_vs, frm
                        )
                        alpha_sig = cur_sig
                      alpha_graph.push(frm)
                      work_frm = alpha_graph.pull()
                    except Exception:
                      alpha_graph = None
                      alpha_failed = True
                      work_frm, preview_raw = _composite_av_frame_over_black(
                          frm, want_rgb=True, preview_fmt=prev_pix_fmt
                      )
                  else:
                    work_frm, preview_raw = _composite_av_frame_over_black(
                        frm, want_rgb=True, preview_fmt=prev_pix_fmt
                    )
                else:
                  work_frm = frm

                if preview_raw is None:
                  preview_raw = _av_frame_to_raw_image(
                      work_frm,
                      target_fmt=prev_pix_fmt,
                      max_size=PREVIEW_MAX_CACHE,
                      interpolation="BILINEAR",
                      reformatter=sel_reformatter,
                      preserve_stride=True,
                  )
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
                    preview_raw,
                    f_idx,
                    max(n_frames, f_idx),
                    session_id,
                    exact_target=cur_out,
                )
                consecutive_failures = 0

                if is_static_item:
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
                      if self._sel_preview_speed_ver != speed_ver:
                        speed_ver = self._sel_preview_speed_ver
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
                        self._call_ui(lambda ts=timing: _apply_fps_ui(ts))
                    delays_s = timing["frame_delays_sec"]
                    dur_f = (
                        delays_s[f_idx - 1]
                        if f_idx - 1 < len(delays_s)
                        else timing["default_delay_sec"]
                    )
                    rem = dur_f - (time.monotonic() - t0)
                    if rem <= 0:
                      break
                    if not self._sleep_selection_preview(
                        rem, token, expected_speed_ver=speed_ver
                    ):
                      return
            finally:
              try:
                _img_iter.close()
              except Exception:
                pass
        except Exception as prev_exc:
          if (
              is_transient_disk_error(prev_exc)
              and token == self._sel_preview_token
              and not self.is_running
              and not self._closing
          ):
            invalidate_volume_awake(webp_path)
            retry_st, _ = ensure_path_ready_for_io(
                webp_path,
                require_file=True,
                force_probe=True,
                cancel_check=lambda: (
                    token != self._sel_preview_token
                    or self.is_running
                    or self._closing
                ),
                on_waking=_on_preview_waking,
            )
            if retry_st == "cancelled":
              return
            if retry_st == "ready":
              last_played_id = None if len(pl) == 1 else last_played_id
              if len(pl) > 1:
                p_pos = next((k for k, it in enumerate(pl) if it[0] == iid), 0)
                last_played_id = pl[(p_pos - 1) % len(pl)][0]
              continue
          consecutive_failures += 1
          if consecutive_failures >= len(pl):
            with self._sel_preview_lock:
              if token == self._sel_preview_token:
                self._sel_preview_current_id = None

            def _show_err():
              if token != self._sel_preview_token or self.is_running:
                return
              self._set_preview_status("preview_error")
              self.current_frame_entry = None
              self.preview_canvas.clear_frame(self.preview_status_text)
              self._refresh_preview_info_label()

            self._call_ui(_show_err)
            return
          continue

    # ================= 轉檔主控、子行程池、輸出預留與合併執行 =================
    def on_start_pause_click(self):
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
        self._priority_guard.pause_conversion()
        self.btn_start_pause.setText(self.t("btn_resume"))
        self.log(self.t("log_paused"))
      else:
        with self._batch_lock:
          if self._batch_pause_started_ts is not None:
            if self._batch_start_ts is not None:
              self._batch_paused_total_sec += max(
                  0.0,
                  now - max(self._batch_start_ts, self._batch_pause_started_ts),
              )
            if self._batch_wall_start_ts is not None:
              self._batch_wall_paused_sec += max(
                  0.0,
                  now
                  - max(self._batch_wall_start_ts, self._batch_pause_started_ts),
              )
            self._batch_pause_started_ts = None
            if self._batch_last_eta_ts > 0.0:
              self._batch_last_eta_ts = now
        self.resume_event.set()
        if self._mp_resume_event is not None:
          try:
            self._mp_resume_event.set()
          except Exception:
            pass
        self._priority_guard.resume_conversion()
        self.btn_start_pause.setText(self.t("btn_pause"))
        self.log(self.t("log_resumed"))

    def _snap_stop_slot_around_merge_groups(
        self,
        slot: int,
        min_slot: int = 1,
        cursor_y: float | None = None,
        group_mid_y_fn=None,
    ) -> int:
      """確保中斷 (Stop) 分隔線絕不落入合併群組內部：遇合併群組時自動越過整組"""
      n = len(self.queue_items)
      if n <= 0:
        return 1
      eff_min = max(1, min(n, int(min_slot)))
      s = max(eff_min, min(n, int(slot)))
      if not self.merge_groups:
        return s

      for gid in self.merge_groups:
        g_indices = self._get_merge_group_row_indices(gid)
        if len(g_indices) < 2:
          continue
        g_start, g_end = g_indices[0], g_indices[-1]
        if g_start < s <= g_end:
          above_slot = g_start
          below_slot = min(n, g_end + 1)
          if above_slot < eff_min:
            s = below_slot
          else:
            go_above = False
            mid_y = (
                group_mid_y_fn(g_start, g_end)
                if (cursor_y is not None and group_mid_y_fn is not None)
                else None
            )
            if mid_y is not None and cursor_y is not None:
              go_above = cursor_y < mid_y
            else:
              go_above = s < ((g_start + g_end + 1) / 2.0)
            s = above_slot if go_above else below_slot
          break
      return max(1, min(n, s))

    def _get_min_stop_marker_slot(self) -> int:
      """計算中斷 (Stop) 分隔線可拖拉之最上界槽位（轉檔中不可高於任何正在轉檔項目，且越過已啟動之合併群）"""
      n = len(self.queue_items)
      if n <= 0:
        return 1
      raw_min = 1
      if self.is_running:
        with self._batch_lock:
          active_ids = set(self._batch_current_item_ids)
        active_rows = [
            i
            for i, it in enumerate(self.queue_items)
            if it.item_id in active_ids or it.status == "processing"
        ]
        if active_rows:
          raw_min = max(active_rows) + 1
        else:
          done_rows = [
              i
              for i, it in enumerate(self.queue_items)
              if it.status in ("done", "skipped", "failed")
          ]
          if done_rows:
            raw_min = max(done_rows) + 1
      raw_min = max(1, min(n, raw_min))
      # 若最上界落於合併群組內部（例如該群組第 1 檔已開始轉檔，或群組位於第 0 列），強制推進至整組結束後
      for gid in self.merge_groups:
        g_indices = self._get_merge_group_row_indices(gid)
        if len(g_indices) >= 2:
          g_start, g_end = g_indices[0], g_indices[-1]
          if g_start < raw_min <= g_end:
            raw_min = min(n, g_end + 1)
            break
      return max(1, min(n, raw_min))

    def _sync_stop_allowed_ids_locked(self) -> None:
      """依目前 _stop_marker_after_id 更新 _batch_stop_allowed_ids（呼叫端須持有 _batch_lock）"""
      if not self._stop_after_current:
        self._batch_stop_allowed_ids = None
        return
      marker_id = self._stop_marker_after_id
      if marker_id is None:
        self._batch_stop_allowed_ids = set(self._batch_current_item_ids)
        return
      marker_row = self._find_queue_index_by_id(marker_id)
      if marker_row is None:
        self._batch_stop_allowed_ids = set(self._batch_current_item_ids)
        return
      allowed = {
          self.queue_items[i].item_id
          for i in range(0, min(len(self.queue_items), marker_row + 1))
      }
      allowed.update(self._batch_current_item_ids)
      self._batch_stop_allowed_ids = allowed

    def _has_runnable_task_locked(self) -> bool:
      """檢查目前佇列中是否仍有允許啟動的待轉項目（呼叫端須持有 _batch_lock）"""
      if not self._batch_tasks:
        return False
      if not self._stop_after_current:
        return True
      allowed = self._batch_stop_allowed_ids
      if not allowed:
        return False
      return any(t[0] in allowed for t in self._batch_tasks)

    def _pop_next_runnable_task_locked(self):
      """依序取出下一筆允許啟動的待轉項目；無可用項目時回傳 None（呼叫端須持有 _batch_lock）"""
      if not self._batch_tasks:
        return None
      if not self._stop_after_current:
        return self._batch_tasks.popleft()
      allowed = self._batch_stop_allowed_ids
      if not allowed:
        return None
      for idx, t in enumerate(self._batch_tasks):
        if t[0] in allowed:
          if idx == 0:
            return self._batch_tasks.popleft()
          del self._batch_tasks[idx]
          return t
      return None

    def _resolve_stop_marker_anchor_id(self, active_ids: set[int]) -> int | None:
      """依目前轉檔中項目（或已完成末項）計算中斷 (Stop) 分隔線應插入之錨點項目 ID（若在合併群組內則自動越過整組）"""
      n = len(self.queue_items)
      if n <= 0:
        return None
      active_rows = [
          i
          for i, it in enumerate(self.queue_items)
          if it.item_id in active_ids or it.status == "processing"
      ]
      if active_rows:
        raw_slot = max(active_rows) + 1
      else:
        done_rows = [
            i
            for i, it in enumerate(self.queue_items)
            if it.status in ("done", "skipped", "failed")
        ]
        if not done_rows:
          return None
        raw_slot = max(done_rows) + 1
      eff_slot = self._snap_stop_slot_around_merge_groups(
          raw_slot, min_slot=raw_slot
      )
      return self.queue_items[max(0, min(n - 1, eff_slot - 1))].item_id

    def _move_stop_marker_to_slot(self, target_slot: int):
      """將清單中的中斷 (Stop) 分隔線移至指定槽位（自動越過合併群並即時同步排程與 ETA）"""
      n = len(self.queue_items)
      if n <= 0 or self._stop_marker_after_id is None:
        return
      min_slot = self._get_min_stop_marker_slot()
      eff_slot = self._snap_stop_slot_around_merge_groups(
          target_slot, min_slot=min_slot
      )
      new_anchor_row = max(0, min(n - 1, eff_slot - 1))
      new_anchor_item = self.queue_items[new_anchor_row]
      if new_anchor_item.item_id == self._stop_marker_after_id:
        return

      self._set_stop_marker_after_id(new_anchor_item.item_id)
      overall_snap: tuple[float, float | None] | None = None
      with self._batch_lock:
        if (
            self._batch_active
            and self._stop_after_current
            and not self.stop_event.is_set()
        ):
          self._sync_stop_allowed_ids_locked()
          overall_snap = self._compute_overall_progress_locked(
              force_eta=True, snap_eta=True
          )
          self._batch_cond.notify_all()
      if overall_snap is not None:
        self._apply_overall_progress_ui(
            overall_snap[0], overall_snap[1], active=True
        )
      self.log(
          self.t("log_stop_divider_moved", name=new_anchor_item.display_name)
      )

    def _remove_stop_divider_idle(self):
      """待機狀態移除清單中保留的中斷 (Stop) 分隔線"""
      if self.is_running or self._stop_marker_after_id is None:
        return
      self._set_stop_marker_after_id(None)
      self.log(self.t("log_stop_divider_removed"))

    def _execute_immediate_stop(self):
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
        self._stop_after_current = False
        self._batch_stop_allowed_ids = None
        if self._batch_pause_started_ts is not None:
          if self._batch_start_ts is not None:
            self._batch_paused_total_sec += max(
                0.0,
                now - max(self._batch_start_ts, self._batch_pause_started_ts),
            )
          if self._batch_wall_start_ts is not None:
            self._batch_wall_paused_sec += max(
                0.0,
                now
                - max(self._batch_wall_start_ts, self._batch_pause_started_ts),
            )
          self._batch_pause_started_ts = None
        self._batch_cond.notify_all()
      self._set_stop_marker_after_id(None)
      self._collapse_stop_options()
      self.btn_start_pause.setEnabled(False)
      self.btn_stop.setEnabled(False)
      self.btn_stop.setText(self.t("btn_stop"))
      self.log(self.t("log_stopping"))

    def _schedule_stop_after_current(self):
      if not self.is_running or self.stop_event.is_set():
        return
      self._collapse_stop_options()
      with self._batch_lock:
        if not self._batch_active:
          return
        active_ids = set(self._batch_current_item_ids)
        active_cnt = max(len(active_ids), self._active_worker_count)
      anchor_id = self._resolve_stop_marker_anchor_id(active_ids)
      self._set_stop_marker_after_id(anchor_id)
      with self._batch_lock:
        if not self._batch_active:
          return
        self._stop_after_current = True
        self._sync_stop_allowed_ids_locked()
        overall_snap = self._compute_overall_progress_locked(
            force_eta=True, snap_eta=True
        )
        self._batch_cond.notify_all()
      self._apply_overall_progress_ui(
          overall_snap[0], overall_snap[1], active=True
      )
      self.btn_stop.setText(self.t("btn_stop_scheduled"))
      self.log(self.t("log_stop_after_current", count=max(1, active_cnt)))

    def _cancel_stop_after_current(self):
      if not self.is_running or self.stop_event.is_set():
        return
      self._collapse_stop_options()
      with self._batch_lock:
        if not self._stop_after_current:
          return
        self._stop_after_current = False
        self._batch_stop_allowed_ids = None
        overall_snap = self._compute_overall_progress_locked(
            force_eta=True, snap_eta=True
        )
        self._batch_cond.notify_all()
      self._set_stop_marker_after_id(None)
      self._apply_overall_progress_ui(
          overall_snap[0], overall_snap[1], active=True
      )
      self.btn_stop.setText(self.t("btn_stop"))
      self.log(self.t("log_stop_after_current_cancelled"))

    def _populate_stop_menu(self):
      self._stop_menu.clear()
      if not self.is_running or self.stop_event.is_set():
        return
      self._stop_menu.setFont(self.btn_stop.font())
      self._stop_menu.setMinimumWidth(max(140, self.btn_stop.width()))
      with self._batch_lock:
        already_scheduled = bool(self._stop_after_current)

      act_now = QAction(f"■ {self.t('btn_stop_now')}", self._stop_menu)
      act_now.triggered.connect(self._execute_immediate_stop)
      self._stop_menu.addAction(act_now)

      if already_scheduled:
        act_alt = QAction(
            f"▶ {self.t('btn_cancel_stop_after')}", self._stop_menu
        )
        act_alt.triggered.connect(self._cancel_stop_after_current)
      else:
        act_alt = QAction(
            f"⏳ {self.t('btn_stop_after_current')}", self._stop_menu
        )
        act_alt.triggered.connect(self._schedule_stop_after_current)
      self._stop_menu.addAction(act_alt)

    def _expand_stop_options(self):
      if not self.is_running or self.stop_event.is_set():
        return
      with self._batch_lock:
        already_scheduled = bool(self._stop_after_current)
      self._stop_expanded = True
      self.btn_stop.setText(f"■ {self.t('btn_stop_now')}")
      sub = self._btn_stop_sub
      sub.setFont(self.btn_stop.font())
      if already_scheduled:
        sub.setText(f"▶ {self.t('btn_cancel_stop_after')}")
      else:
        sub.setText(f"⏳ {self.t('btn_stop_after_current')}")
      btn_pos = self.btn_stop.mapTo(self, QPoint(0, 0))
      btn_w = self.btn_stop.width()
      btn_h = self.btn_stop.height()
      need_w = max(btn_w, sub.sizeHint().width() + 16)
      sub_x = max(8, btn_pos.x() + btn_w - need_w)
      sub_y = btn_pos.y() + btn_h + 2
      sub.setGeometry(sub_x, sub_y, need_w, btn_h)
      sub.show()
      sub.raise_()

    def _collapse_stop_options(self):
      self._stop_expanded = False
      if hasattr(self, "_btn_stop_sub"):
        self._btn_stop_sub.hide()
      if hasattr(self, "btn_stop"):
        self.btn_stop.setText(
            self.t("btn_stop_scheduled")
            if (self.is_running and self._stop_after_current and not self.stop_event.is_set())
            else self.t("btn_stop")
        )

    def on_stop_button_click(self):
      if not self.is_running or self.stop_event.is_set():
        self._collapse_stop_options()
        return
      if self._stop_expanded:
        self._collapse_stop_options()
        self._execute_immediate_stop()
      else:
        self._expand_stop_options()

    def _on_stop_sub_click(self):
      if not self.is_running or self.stop_event.is_set():
        self._collapse_stop_options()
        return
      with self._batch_lock:
        already_scheduled = bool(self._stop_after_current)
      self._collapse_stop_options()
      if already_scheduled:
        self._cancel_stop_after_current()
      else:
        self._schedule_stop_after_current()

    def stop_conversion(self, global_pos: QPoint | None = None):
      if not self.is_running or self.stop_event.is_set():
        return
      if global_pos is not None:
        self._collapse_stop_options()
        self._populate_stop_menu()
        if not self._stop_menu.isEmpty():
          self._stop_menu.exec(global_pos)
      else:
        self.on_stop_button_click()

    def start_conversion(self):
      if self.is_running:
        return
      if not self.queue_items:
        QMessageBox.critical(
            self, self.t("dlg_title_error"), self.t("msg_queue_empty_start")
        )
        return

      selected_for_batch = [
          i for i, it in enumerate(self.queue_items) if it.status != "done"
      ]
      if not selected_for_batch:
        ans = QMessageBox.question(
            self,
            self.t("dlg_title_info"),
            self.t("msg_all_done_reconvert"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if ans != QMessageBox.StandardButton.Yes:
          return
        for it in self.queue_items:
          it.status = "pending"
          it.progress_pct = -1.0
          it.progress_fps = None
          it.progress_avg_fps = None
        for grp in self.merge_groups.values():
          grp["status"] = "pending"
        self.queue_model.notify_all_changed()
        selected_for_batch = list(range(len(self.queue_items)))

      id_to_idx = {it.item_id: i for i, it in enumerate(self.queue_items)}
      sel_set = set(selected_for_batch)
      batch_merge_groups: dict[int, dict] = {}
      batch_item_to_merge: dict[int, int] = {}
      for gid, grp in self.merge_groups.items():
        grp_ids = [iid for iid in grp["item_ids"] if iid in id_to_idx]
        if len(grp_ids) < 2:
          continue
        done_verify = []
        need_run = False
        for iid in grp_ids:
          qi = id_to_idx[iid]
          if qi in sel_set:
            need_run = True
          else:
            it = self.queue_items[qi]
            done_verify.append(
                (iid, it.path, it.detected_fps, list(it.frame_durations))
            )
        if need_run or grp.get("status") != "done":
          grp["status"] = "pending"
          batch_merge_groups[gid] = {
              "id": gid,
              "item_ids": grp_ids,
              "source_paths": [self.queue_items[id_to_idx[iid]].path for iid in grp_ids],
              "source_path_by_id": {
                  iid: self.queue_items[id_to_idx[iid]].path for iid in grp_ids
              },
              "replaced_source_ids": set(),
              "output_dir": Path(grp["output_dir"]),
              "output_name": str(grp["output_name"]),
              "delete_parts": bool(grp.get("delete_parts", False)),
              "part_paths": {},
              "done_members_to_verify": done_verify,
              "failed_ids": set(),
              "aborted_ids": set(),
              "triggered": False,
          }
          for iid in grp_ids:
            batch_item_to_merge[iid] = gid

      selected_for_batch.sort()
      self.queue_view.viewport().update()

      tasks = [
          (
              self.queue_items[i].item_id,
              self.queue_items[i].path,
              self.queue_items[i].detected_fps,
              list(self.queue_items[i].frame_durations),
          )
          for i in selected_for_batch
      ]

      auto_source_fps = bool(self.chk_auto_fps.isChecked())
      try:
        fallback_fps = int(self.edit_fps.text().strip())
        if fallback_fps <= 0:
          raise ValueError
      except ValueError:
        QMessageBox.critical(
            self, self.t("dlg_title_error"), self.t("msg_invalid_fps")
        )
        return

      avg_bitrate_kbps: int | None = None
      if self.chk_avg_bitrate.isChecked():
        try:
          parsed_br = int(self.edit_avg_bitrate.text().strip())
          if not (1 <= parsed_br <= MAX_AVG_BITRATE_KBPS):
            raise ValueError
          avg_bitrate_kbps = parsed_br
          self.saved_avg_bitrate_kbps = str(parsed_br)
        except ValueError:
          QMessageBox.critical(
              self, self.t("dlg_title_error"), self.t("msg_invalid_bitrate")
          )
          return

      audio_mode = str(
          self.combo_audio_mode.currentData() or DEFAULT_AUDIO_MODE
      )
      self.saved_audio_mode = audio_mode
      audio_bitrate_kbps = DEFAULT_AUDIO_BITRATE_KBPS
      if audio_mode == "aac" and self._has_audio_in_queue():
        try:
          parsed_abr = int(self.edit_audio_bitrate.text().strip())
          if not (MIN_AUDIO_BITRATE_KBPS <= parsed_abr <= MAX_AUDIO_BITRATE_KBPS):
            raise ValueError
          audio_bitrate_kbps = parsed_abr
          self.saved_audio_bitrate_kbps = str(parsed_abr)
        except ValueError:
          QMessageBox.critical(
              self,
              self.t("dlg_title_error"),
              self.t("msg_invalid_audio_bitrate"),
          )
          return
      else:
        try:
          parsed_abr = int(self.edit_audio_bitrate.text().strip())
          audio_bitrate_kbps = (
              parsed_abr
              if (MIN_AUDIO_BITRATE_KBPS <= parsed_abr <= MAX_AUDIO_BITRATE_KBPS)
              else int(self.saved_audio_bitrate_kbps)
          )
        except ValueError:
          audio_bitrate_kbps = int(self.saved_audio_bitrate_kbps)

      encoder_key = self._get_selected_encoder_key()
      if encoder_key != "cpu" and encoder_key not in self._available_hw_encoders:
        encoder_key = DEFAULT_ENCODER
        self._set_selected_encoder_key(DEFAULT_ENCODER)
      hw_caps_snap = dict(self._available_hw_encoders)

      preset_code = str(self.combo_preset.currentData() or DEFAULT_PRESET)
      conflict_policy = str(
          self.combo_conflict.currentData() or DEFAULT_CONFLICT_POLICY
      )
      try:
        concurrency = max(1, min(4, int(self.combo_concurrency.currentText())))
      except ValueError:
        concurrency = DEFAULT_CONCURRENCY

      custom_ffmpeg_args = self.edit_ffmpeg_args.text().strip()
      if custom_ffmpeg_args:
        try:
          parse_custom_ffmpeg_args(custom_ffmpeg_args)
        except ValueError as ff_err:
          QMessageBox.critical(
              self,
              self.t("dlg_title_error"),
              self.t("msg_invalid_ffmpeg_args", err=ff_err),
          )
          return
      self.saved_ffmpeg_args = custom_ffmpeg_args

      mp4_tasks = [p for _, p, _, _ in tasks if p.suffix.lower() == ".mp4"]
      if (
          mp4_tasks
          and conflict_policy == "overwrite"
          and not self.chk_delete.isChecked()
      ):
        h265_cnt = sum(
            1 for p in mp4_tasks if is_h265_suffixed_mp4_stem(p.stem)
        )
        h265_note = (
            self.t("msg_mp4_overwrite_already_h265_note", h265_count=h265_cnt)
            if h265_cnt > 0
            else ""
        )
        ans = QMessageBox.question(
            self,
            self.t("dlg_title_info"),
            self.t(
                "msg_mp4_overwrite_h265_notice",
                count=len(mp4_tasks),
                h265_note=h265_note,
            ),
            QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Ok:
          return

      if self.log_box.toPlainText().strip():
        self.log("─" * 48, level="sep")

      self.progress.reset()
      self.is_running = True
      self.auto_source_fps = auto_source_fps
      auto_crop = bool(self.chk_auto_crop.isChecked())
      self.auto_crop = auto_crop
      self.delete_after_convert = bool(self.chk_delete.isChecked())
      self._user_enable_preview = bool(self.chk_preview.isChecked())
      self.exact_preview_size = bool(self.chk_exact_preview.isChecked())
      scale_pct = self.scale_pct
      size_mode = self._get_selected_size_mode()
      self.use_target_res = size_mode in TARGET_RESOLUTION_SPECS
      if self.use_target_res:
        self.saved_target_res = size_mode
      target_res = size_mode if self.use_target_res else None
      keep_aspect = bool(self.chk_keep_aspect.isChecked())
      self.target_res_keep_aspect = keep_aspect
      self.stop_event.clear()
      self.resume_event.set()
      initial_stop_scheduled = False
      initial_stop_anchor_name = ""
      if self._stop_marker_after_id is not None:
        m_row = self._find_queue_index_by_id(self._stop_marker_after_id)
        if m_row is not None:
          snapped_slot = self._snap_stop_slot_around_merge_groups(
              m_row + 1, min_slot=1
          )
          m_row = max(0, min(len(self.queue_items) - 1, snapped_slot - 1))
          has_pending_above = any(r <= m_row for r in selected_for_batch)
          has_pending_below = any(r > m_row for r in selected_for_batch)
          if has_pending_above and has_pending_below:
            self._set_stop_marker_after_id(self.queue_items[m_row].item_id)
            initial_stop_scheduled = True
            initial_stop_anchor_name = self.queue_items[m_row].display_name
      if not initial_stop_scheduled:
        self._set_stop_marker_after_id(None)

      self._cancel_marquee_selection(restore_prev=False)
      self.queue_view.cancel_drag()
      self._stop_selection_preview(clear_canvas=False)

      if concurrency > 1:
        self._preview_forced_off = True
        self.enable_preview = False
        self._preview_timer.stop()
        with self.preview_lock:
          self._preview_session_id += 1
          self._preview_owner_item_id = None
          self._latest_preview_frame = None
        self._preview_mode = "none"
        self.preview_active = False
        self.current_frame_entry = None
        self._displayed_frame_id = None
        self.preview_filename = ""
        self.preview_target_size = None
        self._set_preview_status("preview_parallel_disabled")
        self.preview_canvas.clear_frame(self.preview_status_text)
        self._refresh_preview_info_label()
      else:
        self._preview_forced_off = False
        self.enable_preview = self._user_enable_preview
        self._update_conv_preview_max_size()
        with self.preview_lock:
          self._preview_owner_item_id = None

      raw_weights: list[tuple[int, float | None]] = []
      known_weights: list[float] = []
      batch_item_meta: dict[int, dict] = {}
      for i in selected_for_batch:
        it = self.queue_items[i]
        w_est = estimate_webp_pixel_work(
            it.meta_raw,
            it.frame_durations,
            info_text=it.info_text,
            scale_pct=scale_pct,
            media_extra=it.media_extra,
            target_res=target_res,
            keep_aspect=keep_aspect,
        )
        raw_weights.append((it.item_id, w_est))
        if w_est is not None:
          known_weights.append(w_est)
        batch_item_meta[it.item_id] = build_eta_item_meta(
            it.path,
            it.meta_raw,
            it.frame_durations,
            info_text=it.info_text,
            scale_pct=scale_pct,
            media_extra=it.media_extra,
            target_res=target_res,
            keep_aspect=keep_aspect,
            auto_crop=auto_crop,
        )
      default_work = (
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
        self._batch_default_item_work = default_work
        self._batch_item_weights = {
            iid: (w if w is not None else default_work)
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
        self._batch_worker_count = max(1, min(4, int(concurrency)))
        self._batch_enc_bucket = get_perf_encoder_bucket(
            encoder_key, preset_code
        )
        self._batch_has_custom_args = bool(custom_ffmpeg_args)
        self._batch_auto_crop = bool(auto_crop)
        self._batch_item_meta = batch_item_meta
        self._batch_item_start_ae.clear()
        self._batch_item_tail_ae.clear()
        self._batch_session_ratio = None
        self._batch_worker_sec = 0.0
        self._batch_last_sample_ae = 0.0
        self._batch_item_rate_state.clear()
        self._batch_work_samples.clear()
        self._batch_ema_rate = None
        self._batch_last_eta_ts = 0.0
        self._batch_last_eta_sec = None
        self._stop_after_current = initial_stop_scheduled
        self._sync_stop_allowed_ids_locked()
        self._batch_active = True

      self._apply_overall_progress_ui(0.0, None, active=True)
      self._eta_timer.start()
      self._mp_prewarm_gen += 1
      self.set_controls_state(running=True)
      self._priority_guard.enter_conversion()
      if initial_stop_scheduled and initial_stop_anchor_name:
        self.log(
            self.t(
                "log_start_with_stop_divider",
                name=initial_stop_anchor_name,
            )
        )

      threading.Thread(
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
              hw_caps_snap,
              audio_mode,
              audio_bitrate_kbps,
              target_res,
              keep_aspect,
              custom_ffmpeg_args,
              auto_crop,
          ),
          daemon=True,
      ).start()

    def _shutdown_mp_pool(self, timeout: float = 2.0):
      with self._mp_pool_lock:
        pool = list(self._mp_pool.values())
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
          proc.join(timeout=max(0.05, deadline - time.monotonic()))
          if proc.is_alive():
            proc.terminate()
            proc.join(timeout=0.5)
        except Exception:
          pass

    def _prepare_mp_pool(
        self,
        target_count: int,
        max_keep: int | None = None,
        is_prewarm: bool = False,
        prewarm_gen: int | None = None,
    ) -> bool:
      keep_limit = (
          int(target_count)
          if max_keep is None
          else max(int(target_count), int(max_keep))
      )
      if keep_limit <= 1:
        if not is_prewarm:
          self._shutdown_mp_pool(timeout=1.0)
        return False

      excess: list[tuple] = []
      with self._mp_pool_lock:
        if self._closing:
          return False
        if is_prewarm and (
            self.is_running
            or (prewarm_gen is not None and prewarm_gen != self._mp_prewarm_gen)
        ):
          return False
        try:
          if self._mp_ctx is None:
            self._mp_ctx = multiprocessing.get_context("spawn")
            self._mp_resume_event = self._mp_ctx.Event()
            self._mp_stop_event = self._mp_ctx.Event()
        except Exception:
          self._mp_ctx = None
          return False

        alive: list[tuple] = []
        for _slot, (proc, conn) in sorted(self._mp_pool.items()):
          if proc is not None and conn is not None and proc.is_alive():
            alive.append((proc, conn))
          elif conn is not None:
            try:
              conn.close()
            except Exception:
              pass
        while len(alive) > keep_limit:
          excess.append(alive.pop())
        self._mp_pool = {i: entry for i, entry in enumerate(alive)}

        if is_prewarm:
          self._mp_resume_event.set()
          self._mp_stop_event.clear()
        else:
          if self.resume_event.is_set():
            self._mp_resume_event.set()
          else:
            self._mp_resume_event.clear()
          if self.stop_event.is_set():
            self._mp_stop_event.set()
          else:
            self._mp_stop_event.clear()

        for slot_i in range(target_count):
          if slot_i in self._mp_pool:
            continue
          if self._closing:
            break
          if is_prewarm:
            if self.is_running or (
                prewarm_gen is not None and prewarm_gen != self._mp_prewarm_gen
            ):
              break
          elif self.stop_event.is_set():
            break
          try:
            p_conn, c_conn = self._mp_ctx.Pipe(duplex=True)
            proc = self._mp_ctx.Process(
                target=_mp_conversion_worker_main,
                args=(
                    c_conn,
                    self._mp_resume_event,
                    self._mp_stop_event,
                    None,
                    None,
                ),
                daemon=True,
            )
            proc.start()
            c_conn.close()
            self._mp_pool[slot_i] = (proc, p_conn)
          except Exception:
            break
        has_pool = len(self._mp_pool) > 0

      for proc, conn in excess:
        if conn is not None:
          try:
            conn.send(("shutdown", None))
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
      return has_pool

    def _acquire_mp_worker(self, slot_idx: int) -> tuple | None:
      with self._mp_pool_lock:
        if self._mp_ctx is None or self.stop_event.is_set():
          return None
        existing = self._mp_pool.get(slot_idx)
        if existing is not None:
          proc, conn = existing
          if proc is not None and conn is not None and proc.is_alive():
            return proc, conn
          if conn is not None:
            try:
              conn.close()
            except Exception:
              pass
          self._mp_pool.pop(slot_idx, None)
        try:
          p_conn, c_conn = self._mp_ctx.Pipe(duplex=True)
          proc = self._mp_ctx.Process(
              target=_mp_conversion_worker_main,
              args=(
                  c_conn,
                  self._mp_resume_event,
                  self._mp_stop_event,
                  None,
                  None,
              ),
              daemon=True,
          )
          proc.start()
          c_conn.close()
          self._mp_pool[slot_idx] = (proc, p_conn)
          return proc, p_conn
        except Exception:
          return None

    def _discard_mp_worker(self, slot_idx: int):
      with self._mp_pool_lock:
        entry = self._mp_pool.pop(slot_idx, None)
      if entry is None:
        return
      proc, conn = entry
      if conn is not None:
        try:
          conn.send(("shutdown", None))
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

    def _reserve_output_path(
        self,
        webp_path: Path,
        conflict_policy: str,
        replace_original_mp4: bool = False,
    ) -> tuple[Path | None, Path | None, bool]:
      base_mp4 = get_default_output_mp4_path(webp_path)
      try:
        base_key = base_mp4.resolve()
      except OSError:
        base_key = base_mp4
      src_norm = _norm_path_key(webp_path)
      base_norm = _norm_path_key(base_mp4)

      # 磁碟 exists() 檢查一律置於 _batch_lock 之外，避免磁碟或防毒掃描停頓連帶阻塞 UI 主執行緒
      try:
        base_on_disk = base_mp4.exists()
      except OSError:
        base_on_disk = False

      with self._batch_lock:
        base_is_protected = (
            base_norm == src_norm or base_norm in self._batch_source_paths
        )
        base_reserved = base_key in self._reserved_output_paths
        base_exists = base_on_disk or base_reserved or base_is_protected

        if conflict_policy == "skip":
          if base_exists:
            return None, None, False
          self._reserved_output_paths.add(base_key)
          return base_mp4, base_key, False

        if conflict_policy == "rename" and not base_exists:
          self._reserved_output_paths.add(base_key)
          return base_mp4, base_key, False

        if (
            conflict_policy != "rename"
            and not (replace_original_mp4 and base_exists)
            and not (not replace_original_mp4 and (base_is_protected or base_reserved))
        ):
          self._reserved_output_paths.add(base_key)
          return base_mp4, base_key, False

      need_staging = (
          conflict_policy != "rename" and replace_original_mp4 and base_exists
      )
      num = 1
      while True:
        if need_staging:
          cand = webp_path.parent / f".{webp_path.stem}.replacing_{num}.mp4"
          was_ren = False
        else:
          cand = base_mp4.parent / f"{base_mp4.stem}({num}){base_mp4.suffix}"
          was_ren = True
        try:
          ck = cand.resolve()
        except OSError:
          ck = cand
        cn = _norm_path_key(cand)
        try:
          cand_on_disk = cand.exists()
        except OSError:
          cand_on_disk = False
        if not cand_on_disk:
          with self._batch_lock:
            if (
                ck not in self._reserved_output_paths
                and cn not in self._batch_source_paths
                and (need_staging or cn != src_norm)
            ):
              self._reserved_output_paths.add(ck)
              return cand, ck, was_ren
        num += 1

    def _reserve_merge_output_path(
        self, desired_mp4: Path, conflict_policy: str
    ) -> tuple[Path | None, Path | None, bool]:
      try:
        base_key = desired_mp4.resolve()
      except OSError:
        base_key = desired_mp4
      try:
        base_on_disk = desired_mp4.exists()
      except OSError:
        base_on_disk = False

      with self._batch_lock:
        base_exists = base_on_disk or (base_key in self._reserved_output_paths)
        if conflict_policy == "skip":
          if base_exists:
            return None, None, False
          self._reserved_output_paths.add(base_key)
          return desired_mp4, base_key, False
        if conflict_policy != "rename" or not base_exists:
          self._reserved_output_paths.add(base_key)
          return desired_mp4, base_key, False

      suf = desired_mp4.suffix or ".mp4"
      num = 1
      while True:
        cand = desired_mp4.parent / f"{desired_mp4.stem}({num}){suf}"
        try:
          ck = cand.resolve()
        except OSError:
          ck = cand
        try:
          cand_on_disk = cand.exists()
        except OSError:
          cand_on_disk = False
        if not cand_on_disk:
          with self._batch_lock:
            if ck not in self._reserved_output_paths:
              self._reserved_output_paths.add(ck)
              return cand, ck, True
        num += 1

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
        custom_ffmpeg_args: str = "",
        omit_aspect_ratio: bool = False,
    ):
      gid = group_snap["id"]
      desired_mp4 = Path(group_snap["output_dir"]) / str(group_snap["output_name"])
      out_name = str(group_snap["output_name"])
      item_ids: list[int] = list(group_snap["item_ids"])
      part_paths_map: dict[int, Path] = dict(group_snap["part_paths"])
      failed_ids: set[int] = set(group_snap["failed_ids"])
      aborted_ids: set[int] = set(group_snap["aborted_ids"])

      if self.stop_event.is_set() or aborted_ids:
        self._set_merge_group_status(gid, "pending")
        return
      if failed_ids or any(iid not in part_paths_map for iid in item_ids):
        self._set_merge_group_status(gid, "failed")
        self.log(self.t("log_merge_skipped_failed", name=out_name), level="warn", path=desired_mp4)
        return

      ordered_mp4s = [part_paths_map[iid] for iid in item_ids]
      ensure_volumes_ready_for_paths(
          ordered_mp4s + [desired_mp4],
          cancel_check=self.stop_event.is_set,
          on_waking=lambda drv: self.log(self.t("log_waking_drive", drive=drv)),
      )
      if self.stop_event.is_set():
        self._set_merge_group_status(gid, "pending")
        return
      if any(not p.is_file() for p in ordered_mp4s):
        self._set_merge_group_status(gid, "failed")
        self.log(self.t("log_merge_skipped_failed", name=out_name), level="warn", path=desired_mp4)
        return

      target_mp4, reserved_key, was_renamed = self._reserve_merge_output_path(
          desired_mp4, conflict_policy
      )
      if target_mp4 is None:
        self._set_merge_group_status(gid, "skipped")
        self.log(self.t("log_merge_skipped_exists", name=out_name), level="warn", path=desired_mp4)
        return

      try:
        self._set_merge_group_status(gid, "merging")
        self.log(
            self.t(
                "log_merge_start", count=len(ordered_mp4s), name=target_mp4.name
            ),
            level="header",
            path=target_mp4,
        )
        if was_renamed:
          self.log(self.t("log_merge_renamed_output", name=target_mp4.name), level="detail", path=target_mp4)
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
            on_log=lambda msg, p=target_mp4: self.log(msg, path=p),
            audio_mode=audio_mode,
            audio_bitrate_kbps=audio_bitrate_kbps,
            custom_ffmpeg_args=custom_ffmpeg_args,
            omit_aspect_ratio=omit_aspect_ratio,
        )
        if not ok:
          self._set_merge_group_status(gid, "pending")
          return
        self._set_merge_group_status(gid, "done")
        with self._batch_lock:
          self._batch_merged_count += 1
        self.log(
            self.t("log_merge_done", path=target_mp4.name),
            level="success",
            path=target_mp4,
        )

        if group_snap.get("delete_parts"):
          protected: set[str] = {_norm_path_key(target_mp4)}
          replaced_ids = set(group_snap.get("replaced_source_ids", set()))
          src_by_id = group_snap.get("source_path_by_id")
          if isinstance(src_by_id, dict):
            for sid, sp in src_by_id.items():
              if sid not in replaced_ids:
                protected.add(_norm_path_key(Path(sp)))
          del_cnt = 0
          for part_p in ordered_mp4s:
            if _norm_path_key(part_p) in protected:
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
        self.log(
            self.t("log_merge_failed", name=target_mp4.name, err=exc),
            level="error",
            path=target_mp4,
        )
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
        out_cnt = max(0, success_count - deleted_parts_count + merged_count)
        log_extra = self.t(
            "log_batch_output_summary",
            output=out_cnt,
            success=success_count,
            deleted=deleted_parts_count,
            merged=merged_count,
        )
        msg_extra = self.t(
            "msg_batch_output_summary",
            output=out_cnt,
            success=success_count,
            deleted=deleted_parts_count,
            merged=merged_count,
        )
        log_text = f"{log_text}\n{log_extra}"
        mlines = msg_text.splitlines()
        if len(mlines) >= 2:
          mlines.insert(-1, msg_extra)
          msg_text = "\n".join(mlines)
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
        custom_ffmpeg_args: str = "",
        auto_crop: bool = False,
    ):
      progress_finished = False
      completion_popup: tuple[str, str] | None = None
      try:
        with self._batch_lock:
          init_paths = [t[1] for t in self._batch_tasks]
          mg_verify_list = [
              (gid, list(mg.get("done_members_to_verify", [])))
              for gid, mg in self._batch_merge_groups.items()
              if mg.get("done_members_to_verify")
          ]
          for _gid, members in mg_verify_list:
            for _iid, mp_src, _dfps, _durs in members:
              init_paths.append(mp_src)

        if init_paths:
          woke_ok = ensure_volumes_ready_for_paths(
              init_paths,
              cancel_check=self.stop_event.is_set,
              on_waking=lambda drv: self.log(
                  self.t("log_waking_drive", drive=drv)
              ),
          )
          if not woke_ok or self.stop_event.is_set():
            return

        if mg_verify_list:
          requeued_ids: list[int] = []
          with self._batch_lock:
            for gid, members in mg_verify_list:
              mg = self._batch_merge_groups.get(gid)
              if mg is None:
                continue
              for iid, src_p, det_fps, durs in members:
                ex_mp4 = get_default_output_mp4_path(src_p)
                try:
                  has_out = ex_mp4.is_file()
                except OSError:
                  has_out = False
                if not has_out and src_p.suffix.lower() == ".mp4":
                  try:
                    if src_p.is_file():
                      ex_mp4 = src_p
                      has_out = True
                  except OSError:
                    has_out = False
                if has_out:
                  mg["part_paths"][iid] = ex_mp4
                else:
                  self._batch_tasks.appendleft((iid, src_p, det_fps, durs))
                  self._batch_source_paths.add(_norm_path_key(src_p))
                  self._batch_total += 1
                  self._batch_item_weights[iid] = self._batch_default_item_work
                  requeued_ids.append(iid)
              mg.pop("done_members_to_verify", None)
          for req_iid in requeued_ids:
            self._set_queue_item_status_by_id(req_iid, "pending")

        with self._batch_lock:
          init_total = self._batch_total
        if init_total == 0:
          self.log(self.t("log_no_webp_batch"))
          return

        worker_count = max(1, min(4, int(concurrency)))
        allow_preview = worker_count == 1
        del_status = self.t(
            "state_on" if self.delete_after_convert else "state_off"
        )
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
        size_desc = format_output_size_spec(
            scale_pct, target_res, keep_aspect, lang=self.language, for_batch=True
        )
        ff_note = (
            self.t("log_ffmpeg_args_note", args=custom_ffmpeg_args)
            if custom_ffmpeg_args
            else ""
        )
        _, _, _, eff_opts = build_encoder_config(
            encoder_key,
            preset_key,
            avg_bitrate_kbps,
            worker_count=worker_count,
            hw_caps=hw_caps,
            custom_ffmpeg_args=custom_ffmpeg_args,
        )
        eff_preset_disp = (
            eff_opts.get("preset") or eff_opts.get("quality") or preset_key
        )
        self.log(
            self.t(
                "log_batch_start",
                total=init_total,
                encoder=enc_label,
                preset=eff_preset_disp,
                workers=worker_count,
                fps_desc=fps_desc,
                size_desc=size_desc,
                ffmpeg_note=ff_note,
                del_status=del_status,
                prev_status=prev_status,
            ),
            level="header",
        )

        effective_workers = min(worker_count, init_total)
        use_mp = worker_count > 1 and self._prepare_mp_pool(
            effective_workers, max_keep=worker_count
        )
        if worker_count <= 1:
          self._shutdown_mp_pool(timeout=1.0)

        def _batch_worker(slot_idx: int):
          while True:
            with self._batch_lock:
              while not self.stop_event.is_set() and not self._has_runnable_task_locked():
                if self._active_worker_count > 0:
                  self._batch_cond.wait(timeout=0.2)
                else:
                  break
              if self.stop_event.is_set() or not self._has_runnable_task_locked():
                if self._active_worker_count == 0:
                  self._batch_active = False
                  self._batch_cond.notify_all()
                return
              ae_pop = self._advance_worker_clock_locked(time.monotonic())
              next_task = self._pop_next_runnable_task_locked()
              if next_task is None:
                if self._active_worker_count == 0:
                  self._batch_active = False
                  self._batch_cond.notify_all()
                return
              item_id, webp_path, _det_fps, cached_durs = next_task
              self._batch_current_item_ids.add(item_id)
              self._batch_item_start_ae[item_id] = ae_pop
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
              wake_st, _ = ensure_path_ready_for_io(
                  webp_path,
                  require_file=True,
                  cancel_check=self.stop_event.is_set,
                  on_waking=lambda drv: self.log(
                      self.t("log_waking_drive", drive=drv)
                  ),
              )
              if wake_st == "cancelled" or self.stop_event.is_set():
                item_aborted = True
                self._set_queue_item_status_by_id(item_id, "pending")
                continue
              if wake_st == "timeout":
                _, drv_lbl = get_volume_key(webp_path)
                self._set_queue_item_status_by_id(item_id, "failed")
                self.log(
                    self.t(
                        "log_processing_file",
                        idx=run_idx,
                        total=cur_total,
                        name=webp_path.name,
                    ),
                    level="header",
                    path=webp_path,
                )
                self.log(
                    self.t(
                        "log_drive_wake_timeout", drive=drv_lbl, path=webp_path.name
                    ),
                    level="warn",
                    path=webp_path,
                )
                continue
              try:
                src_exists = wake_st == "ready" and webp_path.exists()
              except OSError:
                src_exists = False
              if not src_exists:
                self._set_queue_item_status_by_id(item_id, "failed")
                self.log(
                    self.t(
                        "log_processing_file",
                        idx=run_idx,
                        total=cur_total,
                        name=webp_path.name,
                    ),
                    level="header",
                    path=webp_path,
                )
                self.log(
                    self.t("log_missing_source", path=webp_path.name),
                    level="error",
                    path=webp_path,
                )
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
                    ),
                    level="header",
                    path=webp_path,
                )
                existing_base = get_default_output_mp4_path(webp_path)
                self.log(
                    self.t("log_skipped_exists", name=existing_base.name),
                    level="warn",
                    path=existing_base,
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
                  ),
                  level="header",
                  path=webp_path,
              )
              if was_renamed:
                self.log(
                    self.t("log_renamed_output", name=output_mp4.name),
                    level="detail",
                    path=output_mp4,
                )
              elif (
                  webp_path.suffix.lower() == ".mp4"
                  and conflict_policy == "overwrite"
                  and not replace_mp4_mode
                  and output_mp4.exists()
              ):
                self.log(
                    self.t("log_overwrite_mp4_target", name=output_mp4.name),
                    level="detail",
                    path=output_mp4,
                )

              try:
                item_avg_fps: list[float | None] = [None]

                def _handle_item_metrics(m: dict):
                  if isinstance(m, dict):
                    af = m.get("avg_fps")
                    if isinstance(af, (int, float)) and af > 0:
                      item_avg_fps[0] = float(af)
                  self._record_item_perf_metrics(item_id, m)

                def _run_one() -> bool:
                  item_avg_fps[0] = None
                  child = self._acquire_mp_worker(slot_idx) if use_mp else None
                  if child is not None:
                    w_proc, p_conn = child
                    p_conn.send((
                        "task",
                        {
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
                            "custom_ffmpeg_args": custom_ffmpeg_args,
                            "auto_crop": auto_crop,
                            "show_internal_params": bool(
                                self.show_internal_params
                            ),
                        },
                    ))
                    ok_f = False
                    w_err: str | None = None
                    while True:
                      if p_conn.poll(0.1):
                        try:
                          evt = p_conn.recv()
                        except (EOFError, OSError, BrokenPipeError) as pe:
                          w_err = str(pe)
                          self._discard_mp_worker(slot_idx)
                          break
                        k = evt[0]
                        if k == "log":
                          self.log(evt[1], path=webp_path)
                        elif k == "actual_work":
                          self._set_item_actual_work(item_id, evt[1])
                        elif k == "progress":
                          self._report_item_progress(
                              item_id,
                              percent=evt[1],
                              fps_val=evt[2],
                              completed_work=evt[3],
                              avg_fps_val=(evt[4] if len(evt) > 4 else None),
                          )
                        elif k == "metrics":
                          _handle_item_metrics(evt[1])
                        elif k == "result":
                          ok_f = bool(evt[1])
                          w_err = evt[2]
                          break
                      elif w_proc is None or not w_proc.is_alive():
                        if not self.stop_event.is_set():
                          w_err = "Worker process exited unexpectedly"
                        self._discard_mp_worker(slot_idx)
                        break
                    if w_err is not None:
                      raise RuntimeError(w_err)
                    return ok_f

                  return _convert_single_webp_core(
                      webp_path=webp_path,
                      output_mp4=output_mp4,
                      fallback_fps=fallback_fps,
                      auto_source_fps=auto_source_fps,
                      scale_pct=scale_pct,
                      preset_key=preset_key,
                      cached_durations=cached_durs,
                      allow_preview=allow_preview,
                      avg_bitrate_kbps=avg_bitrate_kbps,
                      worker_count=worker_count,
                      encoder_key=encoder_key,
                      hw_caps=hw_caps,
                      lang=self.language,
                      resume_event=self.resume_event,
                      stop_event=self.stop_event,
                      on_log=lambda msg, p=webp_path: self.log(msg, path=p),
                      on_actual_work=lambda w: self._set_item_actual_work(
                          item_id, w
                      ),
                      on_progress=lambda pct, fps, work, avg_fps=None: self._report_item_progress(
                          item_id,
                          percent=pct,
                          fps_val=fps,
                          completed_work=work,
                          avg_fps_val=avg_fps,
                      ),
                      is_preview_enabled=lambda: self.enable_preview and not self._window_minimized,
                      on_claim_preview=lambda nm, sz: self._try_claim_preview(
                          item_id, nm, sz
                      ),
                      on_push_preview=lambda raw_im, f_i, tot, sid, sz: (
                          self._push_preview_frame(
                              raw_im, f_i, tot, sid, exact_target=sz
                          )
                      ),
                      on_release_preview=lambda: self._release_preview_owner(
                          item_id
                      ),
                      audio_mode=audio_mode,
                      audio_bitrate_kbps=audio_bitrate_kbps,
                      target_res=target_res,
                      keep_aspect=keep_aspect,
                      custom_ffmpeg_args=custom_ffmpeg_args,
                      auto_crop=auto_crop,
                      show_internal_params=bool(self.show_internal_params),
                      on_metrics=_handle_item_metrics,
                      get_preview_max_size=lambda: self._conv_preview_max_size,
                  )

                try:
                  completed = _run_one()
                except Exception as conv_err:
                  if (
                      is_transient_disk_error(conv_err)
                      and not self.stop_event.is_set()
                  ):
                    invalidate_volume_awake(webp_path)
                    retry_st, _ = ensure_path_ready_for_io(
                        webp_path,
                        require_file=True,
                        force_probe=True,
                        cancel_check=self.stop_event.is_set,
                        on_waking=lambda drv: self.log(
                            self.t("log_waking_drive", drive=drv)
                        ),
                    )
                    if retry_st == "cancelled" or self.stop_event.is_set():
                      completed = False
                    elif retry_st == "ready":
                      completed = _run_one()
                    else:
                      raise
                  else:
                    raise

                if not completed:
                  item_aborted = True
                  self._set_queue_item_status_by_id(item_id, "pending")
                  self.log(
                      self.t("log_aborted_file", name=output_mp4.name),
                      level="warn",
                      path=webp_path,
                  )
                  continue

                item_completed = True
                item_output_mp4 = output_mp4
                is_mp4_src = webp_path.suffix.lower() == ".mp4"
                default_out = get_default_output_mp4_path(webp_path)
                used_staging = replace_mp4_mode and not _is_same_file_path(
                    output_mp4, default_out
                )

                self._set_queue_item_status_by_id(item_id, "done")
                with self._batch_lock:
                  self._batch_success_count += 1

                avg_fps_suffix = ""
                if item_avg_fps[0] is not None and item_avg_fps[0] > 0:
                  af_v = item_avg_fps[0]
                  af_str = f"{af_v:.2f}" if af_v < 0.1 else f"{af_v:.1f}"
                  avg_fps_suffix = self.t("log_avg_fps_note", fps=af_str)

                if self.delete_after_convert:
                  if _is_same_file_path(webp_path, output_mp4):
                    self.log(
                        f"{self.t('log_done_file', path=output_mp4.name)}{avg_fps_suffix}",
                        level="success",
                        path=output_mp4,
                    )
                    self.log(
                        self.t("log_delete_skip_same_file", name=webp_path.name),
                        level="detail",
                        path=webp_path,
                    )
                  else:
                    if not used_staging:
                      self.log(
                          f"{self.t('log_done_file', path=output_mp4.name)}{avg_fps_suffix}",
                          level="success",
                          path=output_mp4,
                      )
                    del_ok = False
                    try:
                      d_mode, d_reason = delete_source_file(
                          webp_path, delete_mode=self.delete_mode
                      )
                      del_ok = True
                      if d_mode == "direct":
                        self.log(
                            self.t("log_deleted_source", name=webp_path.name),
                            level="detail",
                            path=webp_path,
                        )
                      elif d_mode == "permanent":
                        self.log(
                            self.t(
                                "log_deleted_source_virtual",
                                name=webp_path.name,
                                reason=d_reason,
                            ),
                            level="detail",
                            path=webp_path,
                        )
                      else:
                        self.log(
                            self.t(
                                "log_deleted_source_recycle", name=webp_path.name
                            ),
                            level="detail",
                            path=webp_path,
                        )
                    except OSError as e:
                      self.log(
                          self.t("log_delete_warn", name=webp_path.name, err=e),
                          level="warn",
                          path=webp_path,
                      )

                    if del_ok and is_mp4_src and conflict_policy == "overwrite":
                      try:
                        os.replace(output_mp4, webp_path)
                        item_output_mp4 = webp_path
                        item_replaced_source = True
                        rename_suffix = avg_fps_suffix if used_staging else ""
                        self.log(
                            f"{self.t('log_renamed_back_source', path=webp_path.name)}{rename_suffix}",
                            level="success",
                            path=webp_path,
                        )
                      except OSError as e:
                        self.log(
                            self.t(
                                "log_rename_back_warn",
                                name=webp_path.name,
                                err=e,
                            ),
                            level="warn",
                            path=webp_path,
                        )
                        if used_staging:
                          self.log(
                              f"{self.t('log_done_file', path=output_mp4.name)}{avg_fps_suffix}",
                              level="success",
                              path=output_mp4,
                          )
                    elif used_staging:
                      self.log(
                          f"{self.t('log_done_file', path=output_mp4.name)}{avg_fps_suffix}",
                          level="success",
                          path=output_mp4,
                      )
                else:
                  if used_staging:
                    with self._batch_lock:
                      def_is_src = (
                          _norm_path_key(default_out)
                          in self._batch_source_paths
                      )
                    if not def_is_src:
                      try:
                        os.replace(output_mp4, default_out)
                        item_output_mp4 = default_out
                      except OSError:
                        pass
                  self.log(
                      f"{self.t('log_done_file', path=item_output_mp4.name)}{avg_fps_suffix}",
                      level="success",
                      path=item_output_mp4,
                  )
              except Exception as e:
                self._set_queue_item_status_by_id(item_id, "failed")
                self.log(
                    self.t("log_convert_err", err=e),
                    level="error",
                    path=webp_path,
                )
            finally:
              overall_snap: tuple[float, float | None] | None = None
              ready_merge_snap: dict | None = None
              with self._batch_lock:
                if reserved_key is not None:
                  self._reserved_output_paths.discard(reserved_key)
                self._advance_worker_clock_locked(time.monotonic())
                item_w = self._batch_item_weights.pop(item_id, 0.0)
                act_done = self._batch_active_done_work.pop(item_id, 0.0)
                self._batch_item_rate_state.pop(item_id, None)
                self._batch_item_meta.pop(item_id, None)
                self._batch_item_start_ae.pop(item_id, None)
                self._batch_item_tail_ae.pop(item_id, None)
                if item_completed:
                  self._batch_encoded_work += item_w
                elif act_done > 0.0:
                  self._batch_encoded_work += act_done
                self._batch_current_item_ids.discard(item_id)
                self._item_live_progress.pop(item_id, None)
                self._dirty_progress_ids.discard(item_id)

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
                  if not mg["triggered"] and all(
                      iid in done_ids for iid in mg["item_ids"]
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
                  unencoded = (not item_completed) and (act_done <= 0.0)
                  overall_snap = self._compute_overall_progress_locked(
                      force_eta=unencoded, snap_eta=unencoded
                  )
                if ready_merge_snap is None:
                  self._active_worker_count = max(
                      0, self._active_worker_count - 1
                  )
                  self._batch_cond.notify_all()

              if overall_snap is not None:
                self._call_ui(
                    lambda p=overall_snap[0], e=overall_snap[1]: (
                        self._apply_overall_progress_ui(p, e, active=True)
                    )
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
                      custom_ffmpeg_args=custom_ffmpeg_args,
                      omit_aspect_ratio=(bool(target_res) and not keep_aspect),
                  )
                finally:
                  with self._batch_lock:
                    self._active_worker_count = max(
                        0, self._active_worker_count - 1
                    )
                    self._batch_cond.notify_all()

        workers = [
            threading.Thread(target=_batch_worker, args=(i,), daemon=True)
            for i in range(worker_count)
        ]
        for w in workers:
          w.start()
        for w in workers:
          w.join()

        with self._batch_lock:
          stop_after_flag = bool(self._stop_after_current)
          allowed_snap = (
              set(self._batch_stop_allowed_ids)
              if self._batch_stop_allowed_ids is not None
              else None
          )

        if not self.stop_event.is_set():
          leftover: list[dict] = []
          with self._batch_lock:
            for mg in self._batch_merge_groups.values():
              if mg["triggered"]:
                continue
              if stop_after_flag and (
                  allowed_snap is None
                  or not all(iid in allowed_snap for iid in mg["item_ids"])
              ):
                continue
              if True:
                mg["triggered"] = True
                leftover.append({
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
          for snap in leftover:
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
                custom_ffmpeg_args=custom_ffmpeg_args,
                omit_aspect_ratio=(bool(target_res) and not keep_aspect),
            )

        now_done = time.monotonic()
        with self._batch_lock:
          self._batch_active = False
          stop_after_flag = bool(self._stop_after_current)
          remaining_unstarted = len(self._batch_tasks)
          done_work_final = self._batch_encoded_work
          rem_work_final = sum(self._batch_item_weights.values())
          success_cnt = self._batch_success_count
          skipped_cnt = self._batch_skipped_count
          merged_cnt = self._batch_merged_count
          del_parts_cnt = self._batch_deleted_parts_count
          final_total = self._batch_total
          total_elapsed = self._get_batch_wall_elapsed_locked(now_done)

        aborted_b = self.stop_event.is_set()
        stopped_after_cur = (not aborted_b) and stop_after_flag
        elapsed_str = format_elapsed(total_elapsed)
        progress_finished = True
        if stopped_after_cur and remaining_unstarted > 0:
          tot_w_all = done_work_final + rem_work_final
          stopped_pct = (
              min(99.9, max(0.0, (done_work_final * 100.0) / tot_w_all))
              if tot_w_all > 0.0
              else (success_cnt * 100.0 / max(1, final_total))
          )
          self._call_ui(
              lambda sp=stopped_pct: (
                  setattr(self, "_overall_progress_pct", sp),
                  self._finish_overall_progress_ui(False, elapsed_sec=None),
              )
          )
        else:
          self._call_ui(
              lambda done=not aborted_b, el=(
                  None if aborted_b else total_elapsed
              ): self._finish_overall_progress_ui(done, elapsed_sec=el)
          )
        if aborted_b:
          if skipped_cnt > 0:
            self.log(
                self.t(
                    "log_batch_aborted_skip",
                    success=success_cnt,
                    skipped=skipped_cnt,
                    total=final_total,
                )
            )
          else:
            self.log(
                self.t(
                    "log_batch_aborted", success=success_cnt, total=final_total
                )
            )
        elif stopped_after_cur:
          if skipped_cnt > 0:
            self.log(
                self.t(
                    "log_batch_stopped_after_current_skip",
                    success=success_cnt,
                    skipped=skipped_cnt,
                    total=final_total,
                    elapsed=elapsed_str,
                )
            )
          else:
            self.log(
                self.t(
                    "log_batch_stopped_after_current",
                    success=success_cnt,
                    total=final_total,
                    elapsed=elapsed_str,
                )
            )
        else:
          log_done, msg_done = self._format_batch_completion_texts(
              success_count=success_cnt,
              skipped_count=skipped_cnt,
              final_total=final_total,
              elapsed_str=elapsed_str,
              merged_count=merged_cnt,
              deleted_parts_count=del_parts_cnt,
          )
          self.log(log_done)
          if self.completion_notify_mode == "popup":
            completion_popup = (self.t("dlg_title_done"), msg_done)
      finally:
        self._priority_guard.leave_conversion()
        with self._batch_lock:
          self._batch_active = False
          self._stop_after_current = False
          self._batch_stop_allowed_ids = None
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
          self._batch_item_rate_state.clear()
          self._batch_item_meta.clear()
          self._batch_item_start_ae.clear()
          self._batch_item_tail_ae.clear()
          self._batch_session_ratio = None
          self._batch_worker_sec = 0.0
          self._batch_last_sample_ae = 0.0
          self._batch_pause_started_ts = None
          need_save_perf = bool(self._eta_profile_dirty)
          self._batch_cond.notify_all()
        if need_save_perf:
          self._call_ui(self._save_config)
        if self.stop_event.is_set():
          self._shutdown_mp_pool(timeout=2.0)
        if not progress_finished:
          self._call_ui(
              lambda: self._finish_overall_progress_ui(False, elapsed_sec=None)
          )
        self._call_ui(self._eta_timer.stop)
        self._call_ui(self._inline_anim_timer.stop)
        self.stop_preview()
        self.set_controls_state(running=False)
        if completion_popup is not None:
          self._call_ui(
              lambda title=completion_popup[0], body=completion_popup[1]: (
                  QMessageBox.information(self, title, body)
              )
          )


def _resolve_app_icon_path() -> Path | None:
  """依序自 PyInstaller 打包目錄、執行檔目錄與腳本目錄尋找應用程式圖示"""
  search_dirs: list[Path] = []
  meipass = getattr(sys, "_MEIPASS", None)
  if meipass:
    search_dirs.append(Path(meipass))
  try:
    search_dirs.append(Path(sys.executable).resolve().parent)
  except Exception:
    pass
  try:
    search_dirs.append(Path(__file__).resolve().parent)
  except Exception:
    pass

  for fname in ("webp2mp4.ico", "webp2mp4_256.png"):
    for base_dir in search_dirs:
      cand = base_dir / fname
      try:
        if cand.is_file():
          return cand
      except OSError:
        continue
  return None


def main() -> int:
  multiprocessing.freeze_support()
  enable_windows_error_mode()
  if sys.platform == "win32":
    try:
      ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
          "WebP2MP4.App"
      )
    except Exception:
      pass
  crash_path, crash_fh, _crash_logger = _setup_crash_diagnostics()
  try:
    app = QApplication(sys.argv)
    if sys.platform == "win32":
      avail_styles = {k.lower(): k for k in QStyleFactory.keys()}
      if "windowsvista" in avail_styles:
        app.setStyle(avail_styles["windowsvista"])
    app_icon = None
    icon_path = _resolve_app_icon_path()
    if icon_path is not None:
      loaded_icon = QIcon(str(icon_path))
      if not loaded_icon.isNull():
        app_icon = loaded_icon
        app.setWindowIcon(app_icon)
    window = WebPConverterQtWindow(crash_fh=crash_fh)
    if app_icon is not None:
      window.setWindowIcon(app_icon)
    window.show()
    return int(app.exec())
  finally:
    try:
      faulthandler.cancel_dump_traceback_later()
    except Exception:
      pass
    try:
      faulthandler.disable()
    except Exception:
      pass
    if crash_fh is not None:
      try:
        crash_fh.flush()
        size = crash_fh.tell()
        crash_fh.close()
        if size == 0:
          crash_path.unlink(missing_ok=True)
      except Exception:
        pass


if __name__ == "__main__":
  sys.exit(main())
