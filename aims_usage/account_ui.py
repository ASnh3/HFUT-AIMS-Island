"""Apple Dynamic Island style desktop widget for real AIMS platform account usage."""

from __future__ import annotations

import ctypes
import json
import math
import os
import sys
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .dynamic_island import (
    PAD_LEFT,
    PAD_TOP,
    HighResTimerGuard,
    IslandAnimator,
    IslandRenderer,
    IslandViewModel,
    LayeredWindowSurface,
    RenderResult,
    get_top_hwnd,
)
from .platform_config import openai_base_url, platform_url
from .storage import _atomic_write_json, data_dir
from .sync_status import sync_snapshot
from .web_session import WebSessionManager


BG = "#08090C"
CARD = "#161922"
BORDER = "#263449"
TEXT = "#F8FAFC"
MUTED = "#94A3B8"
FAINT = "#64748B"
ACCENT = "#38BDF8"
GREEN = "#30D158"
AMBER = "#FF9F0A"
RED = "#FF453A"
FONT = "Microsoft YaHei UI"

DEFAULT_TOP_MARGIN = 10.0
HOVER_EXPAND_DELAY = 0.13
HOVER_COLLAPSE_DELAY = 0.34
TOOLTIP_DELAY = 0.35
PULSE_DURATION = 3.6
DRAG_THRESHOLD_PX = 5


def set_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def format_amount(value: int | float) -> str:
    value = float(value)
    if value >= 100_000_000:
        text = f"{value / 100_000_000:,.2f}".rstrip("0").rstrip(".")
        return f"{text} 亿"
    if value >= 10_000:
        text = f"{value / 10_000:,.2f}".rstrip("0").rstrip(".")
        return f"{text} 万"
    return f"{int(round(value)):,}"


def format_compact_parts(value: int) -> tuple[str, str]:
    """Split compact token count into (number_text, unit_text) for Apple-grade typography."""
    if value >= 100_000_000:
        return f"{value / 100_000_000:,.2f}", "亿"
    if value >= 10_000:
        return f"{value / 10_000:,.2f}", "万"
    return f"{value:,}", ""


def format_amount_parts(value: int | float) -> tuple[str, str]:
    """Split short rounded amount into (number_text, unit_text)."""
    v = float(value)
    if v >= 100_000_000:
        return f"{v / 100_000_000:,.2f}".rstrip("0").rstrip("."), "亿"
    if v >= 10_000:
        return f"{v / 10_000:,.2f}".rstrip("0").rstrip("."), "万"
    return f"{int(round(v)):,}", ""


def format_compact(value: int) -> str:
    """Big-number format: keeps two decimals for 万/亿 like the platform page."""
    num, unit = format_compact_parts(value)
    return f"{num} {unit}" if unit else num


def format_percent_short(fraction: float, used: int) -> str:
    pct = max(0.0, fraction * 100.0)
    if used > 0 and pct < 0.01:
        return "<0.01%"
    if pct >= 99.95:
        return "100%"
    if pct >= 10.0:
        return f"{pct:.1f}%"
    if pct >= 1.0:
        return f"{pct:.1f}%"
    if used == 0:
        return "0%"
    return f"{pct:.2f}%"


def format_time(iso_value: str | None) -> str:
    if not iso_value:
        return ""
    try:
        return datetime.fromisoformat(iso_value).strftime("%H:%M:%S")
    except ValueError:
        return ""


def _age_seconds(iso_value: str | None) -> float | None:
    if not iso_value:
        return None
    try:
        moment = datetime.fromisoformat(iso_value)
        return max(0.0, (datetime.now(moment.tzinfo) - moment).total_seconds())
    except (ValueError, TypeError):
        return None


def _prefs_path() -> Path:
    return data_dir() / "ui_prefs.json"


DEFAULT_GLASS_THEME = "dark"
VALID_GLASS_THEMES = ("dark", "light")


def normalize_glass_theme(value: Any) -> str:
    raw = str(value or "").strip().lower()
    return raw if raw in VALID_GLASS_THEMES else DEFAULT_GLASS_THEME


def load_prefs() -> dict[str, Any]:
    prefs: dict[str, Any] = {
        "topmost": True,
        "autostart": False,
        "snap_to_top": True,
        "centered": True,
        "anchor_x": None,
        "anchor_y": None,
        "glass_theme": DEFAULT_GLASS_THEME,
    }
    try:
        loaded = json.loads(_prefs_path().read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            prefs["topmost"] = bool(loaded.get("topmost", True))
            prefs["autostart"] = bool(loaded.get("autostart", False))
            prefs["snap_to_top"] = bool(loaded.get("snap_to_top", True))
            prefs["centered"] = bool(loaded.get("centered", True))
            prefs["glass_theme"] = normalize_glass_theme(loaded.get("glass_theme"))
            if isinstance(loaded.get("anchor_x"), (int, float)):
                prefs["anchor_x"] = float(loaded["anchor_x"])
            if isinstance(loaded.get("anchor_y"), (int, float)):
                prefs["anchor_y"] = float(loaded["anchor_y"])
    except (OSError, ValueError):
        pass
    return prefs


def save_prefs(prefs: dict[str, Any]) -> None:
    payload: dict[str, Any] = {
        "topmost": bool(prefs.get("topmost", True)),
        "autostart": bool(prefs.get("autostart", False)),
        "snap_to_top": bool(prefs.get("snap_to_top", True)),
        "centered": bool(prefs.get("centered", True)),
        "glass_theme": normalize_glass_theme(prefs.get("glass_theme")),
    }
    if prefs.get("anchor_x") is not None:
        payload["anchor_x"] = round(float(prefs["anchor_x"]), 1)
    if prefs.get("anchor_y") is not None:
        payload["anchor_y"] = round(float(prefs["anchor_y"]), 1)
    try:
        _atomic_write_json(_prefs_path(), payload)
    except OSError:
        pass


def apply_autostart(enabled: bool) -> str | None:
    if os.name != "nt":
        return None if not enabled else "开机自启仅支持 Windows。"
    try:
        import winreg

        run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
        value_name = "AimsUsageWidget"
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                if getattr(sys, "frozen", False):
                    command = f'"{Path(sys.executable)}"'
                else:
                    executable = Path(sys.executable)
                    pythonw = executable.with_name("pythonw.exe")
                    if pythonw.exists():
                        executable = pythonw
                    script = Path(__file__).resolve().parent.parent / "main.py"
                    command = f'"{executable}" "{script}"'
                winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, value_name)
                except FileNotFoundError:
                    pass
        return None
    except OSError as exc:
        return str(exc)


def _platform_host() -> str:
    url = platform_url()
    parsed = urlsplit(url)
    return parsed.netloc or url


class AccountUsageApp:
    """Dynamic Island desktop controller backed by WebView2 session state."""

    def __init__(self, root: tk.Tk, *, start_worker: bool = True) -> None:
        self.root = root
        self.directory = data_dir()
        self.manager = WebSessionManager(self.directory)
        self.prefs = load_prefs()
        self._start_worker_enabled = start_worker

        self._closed = False
        self._last_worker_state: dict[str, Any] = {}
        self._local_error = ""
        self._settings_notice = ""
        self._settings_notice_is_error = False
        self._settings_notice_until = 0.0

        # Island UI state
        self.mode = "compact"  # "compact" | "expanded" | "settings"
        self.pinned = False
        self._hover_inside = False
        self._hover_peek = False
        self._hover_entered_at: float | None = None
        self._hover_left_at: float | None = None
        self._hover_id: str | None = None
        self._tooltip_at: float | None = None
        self._menu_open = False

        # Live Activity delta pulse state
        self._seen_usage_key: tuple[str, str, int] | None = None
        self._pulse_delta_text = ""
        self._pulse_until = 0.0

        # Refresh icon spin animation
        self._refresh_spin = 0.0
        self._refresh_spin_until = 0.0

        # Drag state
        self._mouse_down = False
        self._dragging = False
        self._press_cursor = (0, 0)
        self._press_anchor = (0.0, 0.0)
        self._press_hit: str | None = None

        # Geometry & presentation
        self.animator = IslandAnimator()
        self.renderer = IslandRenderer()
        self.surface: LayeredWindowSurface | None = None
        self._hires_timer = HighResTimerGuard()
        self._scale = 1.0
        self._anchor_cx = 0.0
        self._anchor_top = 0.0
        self._win_x = 0
        self._win_y = 0
        self._last_tk_geom: tuple[int, int, int, int] = (0, 0, 0, 0)
        self._last_geom_sync_at = 0.0
        self._last_render: RenderResult | None = None
        self._last_frame_at = time.monotonic()
        self._last_poll_at = 0.0
        self._last_breath_render_at = 0.0
        self._dirty = True
        self._vm = IslandViewModel(platform_host=_platform_host())
        self._context_menu: tk.Menu | None = None

        self._sync_toggle_springs(snap=True)
        self._setup_window()
        self._init_anchor_position()
        self._poll_state(force=True)
        self._render_and_present(force=True, sync_tk=True)
        self.root.deiconify()
        self._render_and_present(force=True, sync_tk=True)
        self.root.after(200, self._prewarm_morph_cache)

        if self._start_worker_enabled:
            self.root.after(120, self._start_worker)
        self.root.after(16, self._tick)

    def _prewarm_morph_cache(self) -> None:
        """Warm up 9-patch shell & card layers asynchronously so first hover is 100fps."""
        if self._closed:
            return
        _dot, accent, _soft = self.renderer._status_colors(self._vm)
        glow_rgb = (accent[0], accent[1], accent[2])
        min_r = max(12, int(round(18 * self._scale)))
        max_r = max(min_r, int(round(30 * self._scale)))
        for r in range(min_r, max_r + 2, 2):
            self.renderer._get_nine_patch(r, glow_rgb, self._scale)
        self.renderer._build_expanded_layer(self._vm, self.animator.progress.value, self._scale)
        self.renderer._build_settings_layer(self._vm, self.animator, self._scale)

    # --------------------------------------------------------------- window setup

    def _setup_window(self) -> None:
        self.root.withdraw()
        self.root.title("AIMS 今日用量")
        self.root.overrideredirect(True)
        self.root.configure(bg=BG)
        self.root.attributes("-topmost", bool(self.prefs.get("topmost", True)))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.report_callback_exception = self._report_callback_exception

        self.root.geometry("300x80+0+0")
        self.root.update_idletasks()

        if os.name == "nt":
            hwnd = get_top_hwnd(self.root)
            child_hwnd = int(self.root.winfo_id())
            self.surface = LayeredWindowSurface(hwnd, child_hwnd=child_hwnd)
            self._scale = self.surface.get_dpi_scale()
        else:
            self._scale = 1.0

        self.root.bind("<ButtonPress-1>", self._on_left_press)
        self.root.bind("<B1-Motion>", self._on_left_drag)
        self.root.bind("<ButtonRelease-1>", self._on_left_release)
        self.root.bind("<ButtonPress-3>", self._on_right_click)
        self.root.bind("<Motion>", self._on_motion)
        self.root.bind("<Escape>", self._on_escape)

        self._context_menu = tk.Menu(
            self.root,
            tearoff=0,
            bg="#151822",
            fg=TEXT,
            activebackground="#2563EB",
            activeforeground="#FFFFFF",
            bd=0,
            relief="flat",
            font=(FONT, 9),
        )

    def _get_monitor_rect(self, x: int | None = None, y: int | None = None) -> tuple[int, int, int, int]:
        if self.surface is not None:
            px = int(self._anchor_cx) if x is None else int(x)
            py = int(self._anchor_top) if y is None else int(y)
            return self.surface.get_monitor_rect(px, py)
        return 0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight()

    def _default_anchor(self, mon_rect: tuple[int, int, int, int] | None = None) -> tuple[float, float]:
        left, top, right, _bottom = mon_rect or self._get_monitor_rect(0, 0)
        cx = (left + right) * 0.5
        ty = top + DEFAULT_TOP_MARGIN * self._scale
        return cx, ty

    def _init_anchor_position(self) -> None:
        if not self.prefs.get("centered", True) and self.prefs.get("anchor_x") is not None and self.prefs.get("anchor_y") is not None:
            ax = float(self.prefs["anchor_x"])
            ay = float(self.prefs["anchor_y"])
            left, top, right, bottom = self._get_monitor_rect(int(ax), int(ay))
            margin_x = 130.0 * self._scale
            ax = max(left + margin_x, min(right - margin_x, ax))
            ay = max(top + 4.0 * self._scale, min(bottom - 60.0 * self._scale, ay))
            self._anchor_cx = ax
            self._anchor_top = ay
        else:
            self._anchor_cx, self._anchor_top = self._default_anchor()
        self.animator.pos_x.snap(self._anchor_cx)
        self.animator.pos_y.snap(self._anchor_top)

    def _sync_toggle_springs(self, *, snap: bool = False) -> None:
        targets = (
            (self.animator.toggle_topmost, 1.0 if self.prefs.get("topmost", True) else 0.0),
            (self.animator.toggle_snap, 1.0 if self.prefs.get("snap_to_top", True) else 0.0),
            (self.animator.toggle_autostart, 1.0 if self.prefs.get("autostart", False) else 0.0),
        )
        for spring, val in targets:
            if snap:
                spring.snap(val)
            else:
                spring.target = val

    # --------------------------------------------------------------- worker control

    def _start_worker(self) -> None:
        if self._closed:
            return
        try:
            self.manager.start()
            self._local_error = ""
        except Exception as exc:
            self._local_error = f"无法启动平台同步进程：{exc}"
        self._dirty = True

    def _reconnect(self) -> None:
        self._reset_usage_baseline()
        self.manager.stop()
        self._start_worker()
        self._poll_state(force=True)
        self._dirty = True

    def _manual_refresh(self) -> None:
        self._refresh_spin_until = time.monotonic() + 0.65
        if not self.manager.running():
            self._reconnect()
        else:
            self.manager.request_refresh()
        self._dirty = True

    def _action_button(self) -> None:
        status, _message, _data, _fresh, _running = self._snapshot()
        if status == "worker_down":
            self._reconnect()
        elif status == "login_required":
            self.manager.request_show()
        elif status in ("logged_in", "starting", "stale", "no_data"):
            self._manual_refresh()
        else:
            if self.manager.running():
                self.manager.request_show()
            else:
                self._reconnect()

    def _relogin(self) -> None:
        self._reset_usage_baseline()
        if not self.manager.running():
            self._reconnect()
        else:
            self.manager.request_relogin()
        self._show_settings_notice("已打开平台登录窗口，请重新登录", error=False)

    def _reset_usage_baseline(self) -> None:
        self._seen_usage_key = None
        self._pulse_delta_text = ""
        self._pulse_until = 0.0

    def _snapshot(self) -> tuple[str, str, dict[str, Any] | None, bool, bool]:
        self._last_worker_state = self.manager.read_state()
        return sync_snapshot(
            self._last_worker_state,
            running=self.manager.running(),
            preview=not self._start_worker_enabled,
            local_error=self._local_error,
            age_seconds=_age_seconds,
        )

    def _poll_state(self, *, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_poll_at < 0.35:
            return
        self._last_poll_at = now
        status, message, data, fresh, _running = self._snapshot()
        if not fresh:
            self._reset_usage_baseline()

        vm = IslandViewModel(
            status=status,
            message=message,
            platform_host=_platform_host(),
            has_data=data is not None,
            fresh=fresh,
            pinned=self.pinned,
            mode=self.mode,
            hover_id=self._hover_id,
            topmost=bool(self.prefs.get("topmost", True)),
            snap_to_top=bool(self.prefs.get("snap_to_top", True)),
            autostart=bool(self.prefs.get("autostart", False)),
            last_sync_text=format_time(self._last_worker_state.get("last_success_at")),
        )

        if data is not None:
            used = int(data.get("daily_token_used") or 0)
            limit = data.get("daily_token_limit")
            unlimited = bool(data.get("unlimited", False))
            requests = int(data.get("daily_request_used") or 0)
            monthly_used = int(data.get("monthly_token_used") or 0)
            usage_day = str(data.get("usage_day") or "")
            display_name = str(data.get("display_name") or "").strip()
            display_limit = None if unlimited or limit is None else int(limit)

            vm.used_compact = format_compact(used)
            vm.used_exact = f"{used:,}"
            vm.requests_text = f"{requests:,} 次"
            in_tok = data.get("daily_input_tokens")
            out_tok = data.get("daily_output_tokens")
            if in_tok is not None or out_tok is not None:
                vm.io_hint = f"入 {format_amount(in_tok or 0)} / 出 {format_amount(out_tok or 0)}"
            vm.display_name = display_name
            vm.unlimited = display_limit is None or display_limit <= 0
            if monthly_used > 0:
                vm.monthly_hint = f"本月 {format_amount(monthly_used)}"

            if not vm.unlimited and display_limit is not None and display_limit > 0:
                fraction = max(0.0, used / display_limit)
                pct = fraction * 100.0
                vm.progress_fraction = min(1.0, fraction)
                vm.percent_text = f"{pct:.2f}%" if pct >= 0.01 or used == 0 else "<0.01%"
                vm.percent_short = format_percent_short(fraction, used)
                vm.limit_compact = format_amount(display_limit)
                vm.limit_exact = f"{display_limit:,}"
                warn = int(data.get("warning_threshold_percent") or 80)
                critical = int(data.get("critical_threshold_percent") or 95)
                if not fresh:
                    vm.warn_level = "stale"
                elif pct >= critical:
                    vm.warn_level = "critical"
                elif pct >= warn:
                    vm.warn_level = "warn"
                else:
                    vm.warn_level = "normal"
            else:
                vm.progress_fraction = 0.0
                vm.percent_text = "不限量"
                vm.percent_short = "不限量"
                vm.limit_compact = "不限量"
                vm.limit_exact = ""
                vm.warn_level = "normal" if fresh else "stale"

            # Trigger Live Activity pulse when today's token usage rises
            if fresh:
                if self._seen_usage_key is not None:
                    prev_day, prev_name, prev_used = self._seen_usage_key
                    if prev_day == usage_day and prev_name == display_name and used > prev_used:
                        delta = used - prev_used
                        self._pulse_delta_text = f"+{format_amount(delta)}"
                        self._pulse_until = now + PULSE_DURATION
                self._seen_usage_key = (usage_day, display_name, used)

            self.animator.progress.target = vm.progress_fraction
        else:
            self.animator.progress.target = 0.0

        prev_sig = (
            self._vm.status,
            self._vm.message,
            self._vm.used_exact,
            self._vm.limit_exact,
            self._vm.requests_text,
            self._vm.io_hint,
            self._vm.monthly_hint,
            self._vm.last_sync_text,
            self._vm.fresh,
            self._vm.warn_level,
            self._vm.has_data,
        )
        new_sig = (
            vm.status,
            vm.message,
            vm.used_exact,
            vm.limit_exact,
            vm.requests_text,
            vm.io_hint,
            vm.monthly_hint,
            vm.last_sync_text,
            vm.fresh,
            vm.warn_level,
            vm.has_data,
        )
        self._vm = vm
        if prev_sig != new_sig:
            self._dirty = True

    # --------------------------------------------------------------- cursor & hit testing

    def _cursor_local(self) -> tuple[float, float]:
        if self.surface is not None:
            cx, cy = self.surface.get_cursor_pos()
        else:
            cx, cy = self.root.winfo_pointerx(), self.root.winfo_pointery()
        return float(cx - self._win_x), float(cy - self._win_y)

    def _hit_test(self, lx: float, ly: float) -> str | None:
        if self._last_render is None:
            return None
        for name, (x0, y0, x1, y1) in self._last_render.hits.items():
            if x0 <= lx <= x1 and y0 <= ly <= y1:
                return name
        return None

    def _is_point_in_island(self, lx: float, ly: float, *, slop: float = 0.0) -> bool:
        if self._last_render is None:
            return False
        x0, y0, x1, y1 = self._last_render.island_rect
        return (x0 - slop) <= lx <= (x1 + slop) and (y0 - slop) <= ly <= (y1 + slop)

    def _update_hover_state(self, now: float) -> None:
        if self._dragging or self._menu_open:
            return
        lx, ly = self._cursor_local()
        slop = 6.0 * self._scale if self.mode != "compact" else 2.0 * self._scale
        inside = self._is_point_in_island(lx, ly, slop=slop)

        new_hit = self._hit_test(lx, ly) if inside else None
        if new_hit != self._hover_id:
            self._hover_id = new_hit
            self._tooltip_at = now + TOOLTIP_DELAY if self.mode == "expanded" and new_hit else None
            self._dirty = True
            try:
                self.root.configure(cursor="hand2" if new_hit else "")
            except tk.TclError:
                pass

        if self._tooltip_at is not None and now >= self._tooltip_at and not self._vm.show_tooltip:
            self._dirty = True

        if inside:
            self._hover_left_at = None
            if not self._hover_inside:
                self._hover_inside = True
                self._hover_entered_at = now
                if self.mode == "compact":
                    self._hover_peek = True
                    self._dirty = True
            elif self.mode == "compact" and self._hover_entered_at is not None:
                if now - self._hover_entered_at >= HOVER_EXPAND_DELAY:
                    self._set_mode("expanded")
        else:
            self._hover_entered_at = None
            if self._hover_peek:
                self._hover_peek = False
                self._dirty = True
            if self._hover_inside:
                self._hover_inside = False
                self._hover_left_at = now
            if (
                self.mode == "expanded"
                and not self.pinned
                and self._hover_left_at is not None
                and now - self._hover_left_at >= HOVER_COLLAPSE_DELAY
            ):
                self._set_mode("compact")

    def _set_mode(self, new_mode: str) -> None:
        if self.mode == new_mode:
            return
        self.mode = new_mode
        if new_mode != "compact":
            self._hover_peek = False
        self._hover_id = None
        self._tooltip_at = None
        self._dirty = True

    # --------------------------------------------------------------- mouse & key events

    def _on_motion(self, _event: tk.Event) -> None:
        if not self._dragging:
            self._update_hover_state(time.monotonic())

    def _on_left_press(self, _event: tk.Event) -> None:
        if self.surface is not None:
            cx, cy = self.surface.get_cursor_pos()
        else:
            cx, cy = self.root.winfo_pointerx(), self.root.winfo_pointery()
        lx = float(cx - self._win_x)
        ly = float(cy - self._win_y)
        if not self._is_point_in_island(lx, ly, slop=2.0 * self._scale):
            return
        self._mouse_down = True
        self._tooltip_at = None
        self._dirty = True
        self._dragging = False
        self._press_cursor = (cx, cy)
        self._press_anchor = (self._anchor_cx, self._anchor_top)
        self._press_hit = self._hit_test(lx, ly)
        self.animator.pos_animating = False
        try:
            self.root.focus_force()
        except tk.TclError:
            pass

    def _on_left_drag(self, _event: tk.Event) -> None:
        if not self._mouse_down:
            return
        # Never drag when user started pressing directly on an interactive control
        if self._press_hit is not None:
            return
        if self.surface is not None:
            cx, cy = self.surface.get_cursor_pos()
        else:
            cx, cy = self.root.winfo_pointerx(), self.root.winfo_pointery()
        dx = cx - self._press_cursor[0]
        dy = cy - self._press_cursor[1]
        if not self._dragging and (abs(dx) + abs(dy)) < DRAG_THRESHOLD_PX:
            return
        self._dragging = True
        self._hover_peek = False
        self._hover_entered_at = None
        new_cx = self._press_anchor[0] + dx
        new_top = self._press_anchor[1] + dy
        left, top, right, bottom = self._get_monitor_rect(cx, cy)
        half_w = self.animator.width.value * self._scale * 0.5
        cur_h = self.animator.height.value * self._scale
        self._anchor_cx = max(left + half_w + 4, min(right - half_w - 4, new_cx))
        self._anchor_top = max(top + 2, min(bottom - cur_h - 4, new_top))
        self.animator.pos_x.snap(self._anchor_cx)
        self.animator.pos_y.snap(self._anchor_top)

        if self._last_render is not None and self.surface is not None:
            ix0, iy0, ix1, iy1 = self._last_render.island_rect
            island_w = ix1 - ix0
            island_h = iy1 - iy0
            margin_x = 8.0 * self._scale
            margin_y = 4.0 * self._scale
            clamped_x = max(left + margin_x, min(right - island_w - margin_x, self._anchor_cx - island_w * 0.5))
            clamped_y = max(top + margin_y, min(bottom - island_h - margin_y, self._anchor_top))
            self._win_x = int(round(clamped_x - ix0))
            self._win_y = int(round(clamped_y - iy0))
            self.surface.move_only(self._win_x, self._win_y)
        else:
            self._dirty = True
            self._render_and_present(force=True)

    def _on_left_release(self, _event: tk.Event) -> None:
        if not self._mouse_down:
            return
        was_dragging = self._dragging
        press_hit = self._press_hit
        self._mouse_down = False
        self._dragging = False
        self._press_hit = None

        if was_dragging:
            self._finish_drag_with_snap()
            return

        lx, ly = self._cursor_local()
        release_hit = self._hit_test(lx, ly)
        if press_hit and release_hit == press_hit:
            self._dispatch_control_click(press_hit)
            return

        # Clicking neutral island body toggles expand/pin cleanly
        if self._is_point_in_island(lx, ly, slop=2.0 * self._scale):
            if self.mode == "compact":
                self.pinned = True
                self._set_mode("expanded")
            elif self.mode == "expanded":
                self.pinned = not self.pinned
                if not self.pinned:
                    self._set_mode("compact")
                self._dirty = True

    def _finish_drag_with_snap(self) -> None:
        mon = self._get_monitor_rect(int(self._anchor_cx), int(self._anchor_top))
        left, top, right, _bottom = mon
        center_x = (left + right) * 0.5
        top_snap_y = top + DEFAULT_TOP_MARGIN * self._scale

        target_x = self._anchor_cx
        target_y = self._anchor_top
        centered = False

        if self.prefs.get("snap_to_top", True) and (self._anchor_top - top) <= 64.0 * self._scale:
            target_y = top_snap_y
            if abs(self._anchor_cx - center_x) <= 95.0 * self._scale:
                target_x = center_x
                centered = True

        self.prefs["centered"] = centered
        self.prefs["anchor_x"] = target_x
        self.prefs["anchor_y"] = target_y
        save_prefs(self.prefs)

        if abs(target_x - self._anchor_cx) > 0.5 or abs(target_y - self._anchor_top) > 0.5:
            self.animator.pos_x.snap(self._anchor_cx)
            self.animator.pos_y.snap(self._anchor_top)
            self.animator.pos_x.target = target_x
            self.animator.pos_y.target = target_y
            self.animator.pos_animating = True
            self._dirty = True
        else:
            self._render_and_present(force=True, sync_tk=True)

    def _reset_to_top_center(self) -> None:
        mon = self._get_monitor_rect(int(self._anchor_cx), int(self._anchor_top))
        target_x, target_y = self._default_anchor(mon)
        self.prefs["centered"] = True
        self.prefs["anchor_x"] = target_x
        self.prefs["anchor_y"] = target_y
        save_prefs(self.prefs)
        self.animator.pos_x.snap(self._anchor_cx)
        self.animator.pos_y.snap(self._anchor_top)
        self.animator.pos_x.target = target_x
        self.animator.pos_y.target = target_y
        self.animator.pos_animating = True
        self._show_settings_notice("已归位至屏幕顶部居中", error=False)
        self._dirty = True

    def _dispatch_control_click(self, hit: str) -> None:
        if hit == "refresh":
            self._manual_refresh()
        elif hit == "pin":
            self.pinned = not self.pinned
            self._dirty = True
        elif hit == "settings":
            self._set_mode("settings")
        elif hit in ("close", "quit"):
            self.close()
        elif hit in ("action", "primary_action"):
            self._action_button()
        elif hit == "back":
            self._set_mode("expanded")
        elif hit == "relogin":
            self._relogin()
        elif hit == "reset_pos":
            self._reset_to_top_center()
        elif hit == "toggle_topmost":
            self.prefs["topmost"] = not bool(self.prefs.get("topmost", True))
            self.root.attributes("-topmost", bool(self.prefs["topmost"]))
            save_prefs(self.prefs)
            self._sync_toggle_springs()
            self._dirty = True
        elif hit == "toggle_snap":
            self.prefs["snap_to_top"] = not bool(self.prefs.get("snap_to_top", True))
            save_prefs(self.prefs)
            self._sync_toggle_springs()
            self._dirty = True
        elif hit == "toggle_autostart":
            desired = not bool(self.prefs.get("autostart", False))
            err = apply_autostart(desired)
            if err:
                self._show_settings_notice(f"开机自启失败：{err}", error=True)
            else:
                self.prefs["autostart"] = desired
                save_prefs(self.prefs)
                self._sync_toggle_springs()
                self._show_settings_notice(
                    "已开启开机自动启动" if desired else "已关闭开机自动启动", error=False
                )
            self._dirty = True

    def _show_settings_notice(self, text: str, *, error: bool) -> None:
        self._settings_notice = text
        self._settings_notice_is_error = error
        self._settings_notice_until = time.monotonic() + (5.0 if error else 2.8)
        self._dirty = True

    def _on_escape(self, _event: tk.Event) -> None:
        if self.mode == "settings":
            self._set_mode("expanded")
        elif self.mode == "expanded":
            self.pinned = False
            self._set_mode("compact")

    def _on_right_click(self, _event: tk.Event) -> None:
        if self._context_menu is None:
            return
        if self.surface is not None:
            cx, cy = self.surface.get_cursor_pos()
        else:
            cx, cy = self.root.winfo_pointerx(), self.root.winfo_pointery()
        menu = self._context_menu
        menu.delete(0, "end")
        menu.add_command(
            label="取消固定展开" if self.pinned else "固定展开灵动岛",
            command=self._toggle_pin_from_menu,
        )
        menu.add_command(label="立即刷新用量", command=self._manual_refresh)
        menu.add_command(label="复制 API 接入地址 (Base URL)", command=self._copy_base_url_tk)
        menu.add_command(label="显示平台登录窗口", command=lambda: self.manager.request_show() if self.manager.running() else self._reconnect())
        menu.add_command(label="重新登录平台", command=self._relogin)
        menu.add_separator()
        menu.add_command(label="灵动岛设置", command=lambda: self._set_mode("settings"))
        menu.add_command(label="归位顶部居中", command=self._reset_to_top_center)
        menu.add_separator()
        menu.add_command(label="退出 AIMS 灵动岛", command=self.close)

        self._tooltip_at = None
        self._dirty = True
        self._menu_open = True
        try:
            menu.tk_popup(cx, cy)
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass
            self._menu_open = False
            self._hover_left_at = time.monotonic()

    def _copy_base_url_tk(self) -> None:
        try:
            url_text = openai_base_url()
            self.root.clipboard_clear()
            self.root.clipboard_append(url_text)
            self.root.update()
            self._show_settings_notice(f"已复制 Base URL：{url_text}", error=False)
        except Exception:
            pass

    def _toggle_pin_from_menu(self) -> None:
        self.pinned = not self.pinned
        if self.pinned:
            self._set_mode("expanded")
        else:
            self._set_mode("compact")
        self._dirty = True

    # --------------------------------------------------------------- frame loop

    def _render_and_present(self, *, force: bool = False, sync_tk: bool = False) -> None:
        now = time.monotonic()
        pulse_active = (
            self.mode == "compact"
            and not self._hover_peek
            and bool(self._pulse_delta_text)
            and now < self._pulse_until
        )
        self.animator.set_mode_targets(
            mode=self.mode,
            has_data=self._vm.has_data,
            hover_peek=self._hover_peek and self.mode == "compact",
            pulse_active=pulse_active,
        )

        # Sync dynamic visual fields into view model
        self._vm.mode = self.mode
        self._vm.pinned = self.pinned
        self._vm.hover_id = self._hover_id
        self._vm.show_tooltip = self._tooltip_at is not None and now >= self._tooltip_at and not self._mouse_down
        self._vm.pulse_active = pulse_active
        self._vm.delta_text = self._pulse_delta_text if pulse_active else ""
        self._vm.topmost = bool(self.prefs.get("topmost", True))
        self._vm.snap_to_top = bool(self.prefs.get("snap_to_top", True))
        self._vm.autostart = bool(self.prefs.get("autostart", False))
        self._vm.breath_phase = now * 2.4
        self._vm.spin_angle = (now * 260.0) % 360.0
        self._vm.refresh_spin = self._refresh_spin
        if self._settings_notice and now < self._settings_notice_until:
            self._vm.settings_notice = self._settings_notice
            self._vm.settings_notice_is_error = self._settings_notice_is_error
        else:
            self._vm.settings_notice = ""
            self._vm.settings_notice_is_error = False

        if self.surface is not None:
            new_scale = self.surface.get_dpi_scale()
            if abs(new_scale - self._scale) > 0.01:
                self._scale = new_scale

        result = self.renderer.render(self._vm, self.animator, scale=self._scale, fixed_canvas=True)
        self._last_render = result

        # Compute viewport-clamped window origin anchored to fixed-canvas island top-center
        ix0, iy0, ix1, iy1 = result.island_rect
        island_w = ix1 - ix0
        island_h = iy1 - iy0
        mon_left, mon_top, mon_right, mon_bottom = self._get_monitor_rect(
            int(self._anchor_cx), int(self._anchor_top)
        )
        margin_x = 8.0 * self._scale
        margin_y = 4.0 * self._scale

        target_island_x = self._anchor_cx - island_w * 0.5
        target_island_y = self._anchor_top
        clamped_island_x = max(
            mon_left + margin_x,
            min(mon_right - island_w - margin_x, target_island_x),
        )
        clamped_island_y = max(
            mon_top + margin_y,
            min(mon_bottom - island_h - margin_y, target_island_y),
        )
        self._win_x = int(round(clamped_island_x - ix0))
        self._win_y = int(round(clamped_island_y - iy0))

        w, h = result.image.size
        geom = (w, h, self._win_x, self._win_y)
        if geom != self._last_tk_geom and sync_tk:
            try:
                self.root.geometry(f"{w}x{h}+{self._win_x}+{self._win_y}")
                self.root.update_idletasks()
                self._last_tk_geom = geom
                self._last_geom_sync_at = now
            except tk.TclError:
                pass

        if self.surface is not None:
            self.surface.present(result.image, self._win_x, self._win_y)
        self._dirty = False

    def _tick(self) -> None:
        if self._closed:
            return
        frame_start = time.monotonic()
        dt = frame_start - self._last_frame_at
        self._last_frame_at = frame_start

        self._poll_state()
        self._update_hover_state(frame_start)

        pulse_active = (
            self.mode == "compact"
            and not self._hover_peek
            and bool(self._pulse_delta_text)
            and frame_start < self._pulse_until
        )
        self.animator.set_mode_targets(
            mode=self.mode,
            has_data=self._vm.has_data,
            hover_peek=self._hover_peek and self.mode == "compact",
            pulse_active=pulse_active,
        )
        animating = self.animator.step(dt)
        if self.animator.pos_animating:
            self._anchor_cx = self.animator.pos_x.value
            self._anchor_top = self.animator.pos_y.value

        spinning = False
        if frame_start < self._refresh_spin_until:
            self._refresh_spin = (self._refresh_spin + dt * 560.0) % 360.0
            spinning = True
        elif self._refresh_spin != 0.0:
            self._refresh_spin = 0.0
            self._dirty = True

        indeterminate = (
            self.mode == "compact"
            and self._vm.status in ("starting", "login_required")
            and not self._vm.has_data
        )
        breath_tick = False
        if not animating and not spinning and not indeterminate:
            breath_interval = 0.14 if self.mode == "compact" else 0.22
            if frame_start - self._last_breath_render_at >= breath_interval:
                self._last_breath_render_at = frame_start
                breath_tick = True

        settled_sync = (
            not self.animator.pos_animating
            and not self._dragging
            and self._last_render is not None
            and (
                self._last_render.image.size[0],
                self._last_render.image.size[1],
                self._win_x,
                self._win_y,
            )
            != self._last_tk_geom
        )

        # Position-only snap animation doesn't need redrawing pixels unless also morphing
        if self.animator.pos_animating and not self._dirty and not (
            abs(self.animator.width.target - self.animator.width.value) >= self.animator.width.epsilon
            or abs(self.animator.height.target - self.animator.height.value) >= self.animator.height.epsilon
        ) and self._last_render is not None and self.surface is not None:
            ix0, iy0, ix1, iy1 = self._last_render.island_rect
            island_w = ix1 - ix0
            island_h = iy1 - iy0
            mon_left, mon_top, mon_right, mon_bottom = self._get_monitor_rect(
                int(self._anchor_cx), int(self._anchor_top)
            )
            clamped_x = max(mon_left + 8.0 * self._scale, min(mon_right - island_w - 8.0 * self._scale, self._anchor_cx - island_w * 0.5))
            clamped_y = max(mon_top + 4.0 * self._scale, min(mon_bottom - island_h - 4.0 * self._scale, self._anchor_top))
            self._win_x = int(round(clamped_x - ix0))
            self._win_y = int(round(clamped_y - iy0))
            self.surface.move_only(self._win_x, self._win_y)
        elif (
            self._dirty
            or animating
            or spinning
            or indeterminate
            or pulse_active
            or breath_tick
            or settled_sync
        ):
            self._render_and_present(sync_tk=settled_sync)

        high_fps = animating or spinning or indeterminate or self._dragging or pulse_active
        self._hires_timer.set_active(high_fps)
        if high_fps:
            elapsed_ms = (time.monotonic() - frame_start) * 1000.0
            # Target ~120 FPS (8ms budget) so 60Hz/90Hz/120Hz displays feel liquid-smooth
            next_ms = max(1, int(round(8.0 - elapsed_ms)))
        else:
            next_ms = 32
        self.root.after(next_ms, self._tick)

    def _report_callback_exception(self, exc_type, exc_value, exc_traceback) -> None:
        self._local_error = f"界面操作失败：{exc_value}"
        self._dirty = True

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._hires_timer.close()
        except Exception:
            pass
        try:
            self.manager.stop()
        except Exception:
            pass
        try:
            if self.surface is not None:
                self.surface.close()
        except Exception:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def _show_native_message(title: str, text: str, *, error: bool = False) -> None:
    if os.name == "nt":
        try:
            flags = 0x10 if error else 0x40
            ctypes.windll.user32.MessageBoxW(0, str(text), str(title), flags)
            return
        except Exception:
            pass
    try:
        from tkinter import messagebox

        shadow = tk.Tk()
        shadow.withdraw()
        if error:
            messagebox.showerror(title, text)
        else:
            messagebox.showinfo(title, text)
        shadow.destroy()
    except Exception:
        pass


def main() -> int:
    set_dpi_awareness()
    mutex_handle = None
    if os.name == "nt":
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            mutex_handle = kernel32.CreateMutexW(None, False, "Local\\AimsUsageWidgetAccountV2")
            already_running = kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
            if already_running:
                _show_native_message("AIMS 用量", "AIMS 今日用量灵动岛已经在运行。")
                return 0
        except Exception:
            mutex_handle = None

    try:
        # Prefer native Windows WPF DirectX GPU renderer for 120fps VSync animations & DirectWrite typography
        if os.name == "nt" and os.environ.get("AIMS_UI_BACKEND", "").lower() != "tk":
            from .wpf_island import WpfDynamicIslandApp, load_wpf_assemblies

            if load_wpf_assemblies():
                wpf_app = WpfDynamicIslandApp(
                    load_prefs_fn=load_prefs,
                    save_prefs_fn=save_prefs,
                    apply_autostart_fn=apply_autostart,
                    format_compact_fn=format_compact,
                    format_compact_parts_fn=format_compact_parts,
                    format_amount_fn=format_amount,
                    format_amount_parts_fn=format_amount_parts,
                    format_percent_short_fn=format_percent_short,
                    format_time_fn=format_time,
                    age_seconds_fn=_age_seconds,
                    start_worker=True,
                )
                return wpf_app.run()

        # Fallback: Tkinter layered surface renderer
        root = tk.Tk()
        icon_base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
        icon_path = icon_base / "assets" / "aims.ico"
        if icon_path.exists():
            try:
                root.iconbitmap(default=str(icon_path))
            except tk.TclError:
                pass
        app = AccountUsageApp(root)
        _ = app
        root.mainloop()
        return 0
    except Exception as exc:
        _show_native_message("AIMS 用量", f"启动失败：{exc}", error=True)
        return 1
    finally:
        # Keep the mutex handle referenced until the process exits.
        _ = mutex_handle
