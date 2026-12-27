"""Native Windows WPF (DirectX GPU + DirectWrite) Liquid Glass Dynamic Island UI.

Crafted after the AVTrace Liquid Glass optical design system:
- Dual cohesive Liquid Glass themes: Deep Ocean Crystal (dark) and Frosted Ice
  Crystal (light), switchable live via header pill, settings segmented slider,
  or context menu with instant DynamicResource skinning.
- Multi-layer 155-degree frosted crystal body with crisp outer anti-melt rim,
  dual-lit Fresnel specular edge, top iridescent hairline reflection, bottom
  caustic bounce edge, and slow-drifting internal caustic light orbs.
- Signature hover-activated rotating prismatic rainbow rim + twin-comet white
  specular sweeps + soft outer blur aura (pure GPU BitmapSource + RotateTransform
  animations, zero CPU cost when idle, auto-dimming when hovering inner controls).
- Cursor-following radial liquid sheen across the glass curvature, button
  diagonal specular sweeps, click-origin dual-ring liquid ripples, and spring
  segmented slider controls.
- 100% GPU-driven morph animations up to 240 FPS VSync with zero Python callbacks
  during morph frames.
"""

from __future__ import annotations

import ctypes
import math
import os
import time
from ctypes import wintypes
from typing import Any, Callable
from urllib.parse import urlsplit

from .platform_config import openai_base_url, platform_url
from .storage import data_dir
from .sync_status import NO_DATA_COPY, STATUS_LABELS, sync_snapshot
from .web_session import WebSessionManager


# Logical DIP dimensions (96 DPI baseline; WPF scales vector-sharply to any DPI)
WINDOW_W = 472.0
WINDOW_H = 492.0
ISLAND_TOP_IN_WIN = 18.0
DEFAULT_TOP_MARGIN = 10.0

COMPACT_W = 216.0
COMPACT_H = 36.0
PULSE_W = 296.0
PULSE_H = 38.0
EXPANDED_W = 384.0
EXPANDED_H = 278.0
EXPANDED_EMPTY_H = 212.0
SETTINGS_W = 376.0
SETTINGS_H = 360.0
KEYS_W = 396.0
KEYS_H = 424.0

KEY_TTL_OPTIONS: tuple[tuple[str, str, int], ...] = (
    ("never", "永不过期", 0),
    ("7d", "7 天", 7 * 86400),
    ("1m", "1 个月", 30 * 86400),
    ("6m", "6 个月", 180 * 86400),
)

HOVER_EXPAND_DELAY_MS = 45
HOVER_COLLAPSE_DELAY_MS = 300
PULSE_DURATION_SEC = 3.6
DRAG_THRESHOLD_DIP = 5.0

VALID_GLASS_THEMES = ("dark", "light")


# --------------------------------------------------------------------------- Theme palettes (aligned with AVTrace)

LIQUID_THEMES: dict[str, dict[str, Any]] = {
    "dark": {
        "body_stops": (("#AE243552", 0.0), ("#B2111C30", 0.52), ("#BC1A2942", 1.0)),
        "outer_rim": "#44000000",
        "fresnel_stops": (("#82FFFFFF", 0.0), ("#34FFFFFF", 0.30), ("#20FFFFFF", 0.68), ("#5438BDF8", 1.0)),
        "inner_prism_stops": (("#4C7DD3FC", 0.0), ("#26FFFFFF", 0.48), ("#3CC4B5FD", 1.0)),
        "dome_stops": (("#34FFFFFF", 0.0), ("#12FFFFFF", 0.36), ("#00FFFFFF", 1.0)),
        "top_hairline": (
            ("#00FFFFFF", 0.0),
            ("#F2FFFFFF", 0.22),
            ("#DE60C6FF", 0.44),
            ("#C8C4B5FD", 0.58),
            ("#F2FFFFFF", 0.78),
            ("#00FFFFFF", 1.0),
        ),
        "bottom_caustic": (("#00FFFFFF", 0.0), ("#6638BDF8", 0.5), ("#00FFFFFF", 1.0)),
        "left_sheen": "#3CFFFFFF",
        "sheen_core": "#46FFFFFF",
        "sheen_mid": "#247DD3FC",
        "shadow_color": "#020617",
        "shadow_opacity": 0.34,
        "shadow_blur": 22.0,
        "text_shadow_opacity": 0.38,
        "rim_stroke_opacity": 0.96,
        "rim_aura_opacity": 0.52,
        "rim_child_dim_opacity": 0.32,
        "rim_child_aura_opacity": 0.16,
        "well_stops": (("#22FFFFFF", 0.0), ("#0EFFFFFF", 1.0)),
        "well_hover_stops": (("#32FFFFFF", 0.0), ("#1AFFFFFF", 1.0)),
        "well_border_stops": (("#4CFFFFFF", 0.0), ("#1EFFFFFF", 0.48), ("#2E38BDF8", 1.0)),
        "well_top_line": "#58FFFFFF",
        "pill_stops": (("#34FFFFFF", 0.0), ("#16FFFFFF", 0.55), ("#26FFFFFF", 1.0)),
        "pill_border_stops": (("#56FFFFFF", 0.0), ("#26FFFFFF", 0.5), ("#3638BDF8", 1.0)),
        "seg_track_stops": (("#1EFFFFFF", 0.0), ("#0EFFFFFF", 1.0)),
        "seg_thumb_stops": (("#48FFFFFF", 0.0), ("#26FFFFFF", 0.55), ("#36FFFFFF", 1.0)),
        "seg_thumb_border": "#62FFFFFF",
        "text_primary": "#F4F8FF",
        "text_secondary": "#C2D1E6",
        "text_muted": "#8EA2BE",
        "icon_fg": "#D6E3F4",
        "icon_hover_bg": "#32FFFFFF",
        "icon_press_bg": "#4CFFFFFF",
        "icon_hover_fg": "#FFFFFF",
        "close_hover_bg": "#48FB7185",
        "close_hover_fg": "#FDA4AF",
        "pin_active_bg": "#4438BDF8",
        "pin_active_fg": "#E0F2FE",
        "pin_active_fill": "#BAE6FD",
        "divider": "#24FFFFFF",
        "ring_track": "#28FFFFFF",
        "toggle_off": "#34FFFFFF",
        "toggle_border": "#48FFFFFF",
        "toggle_on": "#E034D399",
        "link_fg": "#7DD3FC",
        "link_hover_bg": "#2A38BDF8",
        "link_hover_fg": "#E0F2FE",
        "danger_fg": "#FB7185",
        "danger_hover_bg": "#32FB7185",
        "danger_hover_fg": "#FECDD3",
        "danger_btn_bg": "#DCE11D48",
        "danger_btn_hover_bg": "#F4F43F5E",
        "danger_btn_border": "#98FDA4AF",
        "danger_card_border": "#88FB7185",
        "tint_btn_stops": (("#4438BDF8", 0.0), ("#2A0A84FF", 1.0)),
        "tint_btn_border": (("#6ABAE6FD", 0.0), ("#2E38BDF8", 1.0)),
        "tint_btn_fg": "#BAE6FD",
        "blue_btn_stops": (("#F248A8FF", 0.0), ("#F20E7AF4", 1.0)),
        "blue_btn_border": (("#80FFFFFF", 0.0), ("#24FFFFFF", 1.0)),
        "menu_stops": (("#EA24324B", 0.0), ("#F2121B2D", 1.0)),
        "menu_border_stops": (("#58FFFFFF", 0.0), ("#24FFFFFF", 0.5), ("#3438BDF8", 1.0)),
        "menu_fg": "#F4F8FF",
        "menu_highlight": "#30FFFFFF",
        "ripple_core": "#52FFFFFF",
        "ripple_mid": "#2E7DD3FC",
        "ripple_stroke": "#CCFFFFFF",
        "orb_opacity": 0.50,
        "ambient_opacity": 0.30,
        "pulse_badge_bg": "#3634D399",
        "pulse_badge_bd": "#7034D399",
        "pulse_badge_fg": "#BBF7D0",
        "copy_ok_fg": "#6EE7B7",
        "stale_fg": "#FCD34D",
        "io_in_dot": "#38BDF8",
        "io_out_dot": "#A78BFA",
        "input_bg": "#36071120",
        "input_border": "#44FFFFFF",
        "input_focus_border": "#B838BDF8",
        "code_bg": "#32071120",
        "success_bg": "#2A34D399",
        "success_border": "#6834D399",
        "scroll_thumb": "#40FFFFFF",
        "status": {
            "normal": {
                "dot": "#34D399",
                "dot_glow": "#5534D399",
                "arc": ("#A5F3FC", "#38BDF8", "#0A84FF"),
                "ring_glow": "#38BDF8",
                "glow": ("#CC47A3FF", "#3A38BDF8"),
                "badge": ("#2C38BDF8", "#4EBAE6FD", "#E0F2FE"),
                "orbs": ("#7A0E8CFF", "#6A14C8B2", "#72705CFF"),
            },
            "warn": {
                "dot": "#FBBF24",
                "dot_glow": "#55FBBF24",
                "arc": ("#FEF08A", "#FBBF24", "#EA580C"),
                "ring_glow": "#FBBF24",
                "glow": ("#CCFBBF24", "#3AF59E0B"),
                "badge": ("#34FBBF24", "#58FDE047", "#FEF08A"),
                "orbs": ("#72F59E0B", "#58FB923C", "#520E8CFF"),
            },
            "critical": {
                "dot": "#FB7185",
                "dot_glow": "#55FB7185",
                "arc": ("#FECDD3", "#FB7185", "#E11D48"),
                "ring_glow": "#FB7185",
                "glow": ("#CCFB7185", "#3AE11D48"),
                "badge": ("#34FB7185", "#5CFDA4AF", "#FFE4E6"),
                "orbs": ("#72F43F5E", "#58EC4899", "#528B5CF6"),
            },
        },
    },
    "light": {
        "body_stops": (("#C4FFFFFF", 0.0), ("#A4EDF7FF", 0.48), ("#B8DFF0FF", 1.0)),
        "outer_rim": "#220F244A",
        "fresnel_stops": (("#FCFFFFFF", 0.0), ("#CEFFFFFF", 0.36), ("#A6FFFFFF", 0.72), ("#9893C5FD", 1.0)),
        "inner_prism_stops": (("#7860A5FA", 0.0), ("#68FFFFFF", 0.50), ("#64A78BFA", 1.0)),
        "dome_stops": (("#96FFFFFF", 0.0), ("#3CFFFFFF", 0.36), ("#00FFFFFF", 1.0)),
        "top_hairline": (
            ("#00FFFFFF", 0.0),
            ("#FFFFFFFF", 0.20),
            ("#E660C6FF", 0.44),
            ("#CCA78BFA", 0.58),
            ("#FFFFFFFF", 0.80),
            ("#00FFFFFF", 1.0),
        ),
        "bottom_caustic": (("#00FFFFFF", 0.0), ("#9293C5FD", 0.5), ("#00FFFFFF", 1.0)),
        "left_sheen": "#A6FFFFFF",
        "sheen_core": "#B8FFFFFF",
        "sheen_mid": "#3E7DD3FC",
        "shadow_color": "#0F244A",
        "shadow_opacity": 0.18,
        "shadow_blur": 20.0,
        "text_shadow_opacity": 0.0,
        "rim_stroke_opacity": 0.96,
        "rim_aura_opacity": 0.50,
        "rim_child_dim_opacity": 0.28,
        "rim_child_aura_opacity": 0.16,
        "well_stops": (("#84FFFFFF", 0.0), ("#52E4F1FF", 1.0)),
        "well_hover_stops": (("#B8FFFFFF", 0.0), ("#84E8F5FF", 1.0)),
        "well_border_stops": (("#EAFFFFFF", 0.0), ("#9EFFFFFF", 0.50), ("#5C93C5FD", 1.0)),
        "well_top_line": "#FAFFFFFF",
        "pill_stops": (("#D4FFFFFF", 0.0), ("#94F2F8FF", 0.54), ("#BEFFFFFF", 1.0)),
        "pill_border_stops": (("#FAFFFFFF", 0.0), ("#BCFFFFFF", 0.55), ("#6893C5FD", 1.0)),
        "seg_track_stops": (("#84FFFFFF", 0.0), ("#54E4F0FF", 1.0)),
        "seg_thumb_stops": (("#F6FFFFFF", 0.0), ("#D0F0F8FF", 0.55), ("#EEFFFFFF", 1.0)),
        "seg_thumb_border": "#FCFFFFFF",
        "text_primary": "#0B1324",
        "text_secondary": "#2B3C54",
        "text_muted": "#4B5E78",
        "icon_fg": "#2B3C54",
        "icon_hover_bg": "#A6FFFFFF",
        "icon_press_bg": "#D8FFFFFF",
        "icon_hover_fg": "#0B1324",
        "close_hover_bg": "#32DC2626",
        "close_hover_fg": "#CF2027",
        "pin_active_bg": "#2E007AFF",
        "pin_active_fg": "#0066D6",
        "pin_active_fill": "#007AFF",
        "divider": "#22122A52",
        "ring_track": "#1C122A52",
        "toggle_off": "#2E122A52",
        "toggle_border": "#B8FFFFFF",
        "toggle_on": "#E60A9450",
        "link_fg": "#007AFF",
        "link_hover_bg": "#24007AFF",
        "link_hover_fg": "#0059C9",
        "danger_fg": "#CF2027",
        "danger_hover_bg": "#24DC2626",
        "danger_hover_fg": "#A8161C",
        "danger_btn_bg": "#E0DC2626",
        "danger_btn_hover_bg": "#F4B91C1C",
        "danger_btn_border": "#96DC2626",
        "danger_card_border": "#88DC2626",
        "tint_btn_stops": (("#30007AFF", 0.0), ("#1A0EA5E9", 1.0)),
        "tint_btn_border": (("#68007AFF", 0.0), ("#340EA5E9", 1.0)),
        "tint_btn_fg": "#0062CC",
        "blue_btn_stops": (("#F63AA2FF", 0.0), ("#F60066E6", 1.0)),
        "blue_btn_border": (("#96FFFFFF", 0.0), ("#30003896", 1.0)),
        "menu_stops": (("#F0FFFFFF", 0.0), ("#E6E8F3FF", 1.0)),
        "menu_border_stops": (("#FCFFFFFF", 0.0), ("#B6FFFFFF", 0.5), ("#6693C5FD", 1.0)),
        "menu_fg": "#0B1324",
        "menu_highlight": "#26007AFF",
        "ripple_core": "#A8FFFFFF",
        "ripple_mid": "#467DD3FC",
        "ripple_stroke": "#F2FFFFFF",
        "orb_opacity": 0.48,
        "ambient_opacity": 0.24,
        "pulse_badge_bg": "#2C10AF60",
        "pulse_badge_bd": "#560A9450",
        "pulse_badge_fg": "#087F43",
        "copy_ok_fg": "#0A9450",
        "stale_fg": "#C76804",
        "io_in_dot": "#0284C7",
        "io_out_dot": "#7C3AED",
        "input_bg": "#DEFFFFFF",
        "input_border": "#9693C5FD",
        "input_focus_border": "#D0007AFF",
        "code_bg": "#1F007AFF",
        "success_bg": "#2410AF60",
        "success_border": "#5A0A9450",
        "scroll_thumb": "#3A122A52",
        "status": {
            "normal": {
                "dot": "#0A9450",
                "dot_glow": "#4410AF60",
                "arc": ("#38BDF8", "#007AFF", "#0056D6"),
                "ring_glow": "#007AFF",
                "glow": ("#9438BDF8", "#30007AFF"),
                "badge": ("#26007AFF", "#4A007AFF", "#0062CC"),
                "orbs": ("#723094FF", "#6818CEAE", "#628A72FF"),
            },
            "warn": {
                "dot": "#C76804",
                "dot_glow": "#44EB860C",
                "arc": ("#FBBF24", "#EA860C", "#C25E00"),
                "ring_glow": "#EA860C",
                "glow": ("#94FBBF24", "#2EEB860C"),
                "badge": ("#2CEB860C", "#52C76804", "#A85500"),
                "orbs": ("#6AF59E0B", "#58FFA880", "#4E3094FF"),
            },
            "critical": {
                "dot": "#CF2027",
                "dot_glow": "#44DC2626",
                "arc": ("#FB7185", "#EF4444", "#B91C1C"),
                "ring_glow": "#DC2626",
                "glow": ("#94FB7185", "#2EDC2626"),
                "badge": ("#28DC2626", "#50CF2027", "#B91C1C"),
                "orbs": ("#6AF43F5E", "#54EC4899", "#4E8A72FF"),
            },
        },
    },
}


# --------------------------------------------------------------------------- Conic spectrum generators

# Exact AVTrace prismatic rainbow & twin-comet specular stops
RAINBOW_CONIC_STOPS: tuple[tuple[float, tuple[int, int, int, int]], ...] = (
    (0.0, (59, 130, 246, 255)),     # #3b82f6
    (48.0, (6, 214, 240, 255)),     # #06d6f0
    (104.0, (16, 232, 152, 255)),   # #10e898
    (166.0, (168, 85, 247, 255)),   # #a855f7
    (228.0, (244, 63, 151, 255)),   # #f43f97
    (288.0, (251, 146, 60, 255)),   # #fb923c
    (326.0, (253, 224, 71, 255)),   # #fde047
    (360.0, (59, 130, 246, 255)),   # #3b82f6
)

COMET_CONIC_STOPS: tuple[tuple[float, tuple[int, int, int, int]], ...] = (
    (0.0, (255, 255, 255, 0)),
    (22.0, (255, 255, 255, 248)),
    (48.0, (165, 243, 252, 186)),   # cyan tail
    (82.0, (165, 243, 252, 0)),
    (180.0, (255, 255, 255, 0)),
    (202.0, (255, 255, 255, 228)),
    (230.0, (249, 168, 212, 168)),  # rose tail
    (264.0, (249, 168, 212, 0)),
    (360.0, (255, 255, 255, 0)),
)


def _sample_conic_lut(
    stops: tuple[tuple[float, tuple[int, int, int, int]], ...],
    steps: int = 720,
) -> list[tuple[int, int, int, int]]:
    """Precompute premultiplied BGRA lookup table across [0, 360) degrees."""
    lut: list[tuple[int, int, int, int]] = []
    idx = 0
    n_stops = len(stops)
    for i in range(steps):
        deg = (i / steps) * 360.0
        while idx + 1 < n_stops and deg > stops[idx + 1][0]:
            idx += 1
        d0, c0 = stops[idx]
        d1, c1 = stops[min(idx + 1, n_stops - 1)]
        t = 0.0 if d1 <= d0 else max(0.0, min(1.0, (deg - d0) / (d1 - d0)))
        r = c0[0] + (c1[0] - c0[0]) * t
        g = c0[1] + (c1[1] - c0[1]) * t
        b = c0[2] + (c1[2] - c0[2]) * t
        a = c0[3] + (c1[3] - c0[3]) * t
        af = a / 255.0
        lut.append((
            int(round(b * af)),
            int(round(g * af)),
            int(round(r * af)),
            int(round(a)),
        ))
    return lut


def build_conic_pbgra_bytes(
    size: int,
    stops: tuple[tuple[float, tuple[int, int, int, int]], ...],
) -> bytes:
    """Generate a square PBGRA32 conic gradient texture matching CSS conic-gradient."""
    steps = 720
    lut = _sample_conic_lut(stops, steps=steps)
    buf = bytearray(size * size * 4)
    half = (size - 1) * 0.5
    inv_2pi = steps / (2.0 * math.pi)
    atan2 = math.atan2
    pi_half = math.pi * 0.5
    pos = 0
    for y in range(size):
        dy = y - half
        for x in range(size):
            dx = x - half
            ang = atan2(dy, dx) + pi_half
            if ang < 0.0:
                ang += 2.0 * math.pi
            bi = int(ang * inv_2pi) % steps
            b, g, r, a = lut[bi]
            buf[pos] = b
            buf[pos + 1] = g
            buf[pos + 2] = r
            buf[pos + 3] = a
            pos += 4
    return bytes(buf)


_CONIC_BITMAP_CACHE: dict[str, Any] = {}


def _get_conic_bitmap(kind: str, size: int = 220) -> Any:
    """Create and freeze a GPU-ready WPF BitmapSource for rainbow or comet conic light."""
    cached = _CONIC_BITMAP_CACHE.get(kind)
    if cached is not None:
        return cached
    import System
    from System.Windows.Media import PixelFormats
    from System.Windows.Media.Imaging import BitmapSource

    stops = RAINBOW_CONIC_STOPS if kind == "rainbow" else COMET_CONIC_STOPS
    raw = build_conic_pbgra_bytes(size, stops)
    arr = System.Array[System.Byte](raw)
    bmp = BitmapSource.Create(size, size, 96.0, 96.0, PixelFormats.Pbgra32, None, arr, size * 4)
    bmp.Freeze()
    _CONIC_BITMAP_CACHE[kind] = bmp
    return bmp


# --------------------------------------------------------------------------- Win32 helpers


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


def _get_cursor_phys() -> tuple[int, int]:
    pt = _POINT()
    if ctypes.windll.user32.GetCursorPos(ctypes.byref(pt)):
        return int(pt.x), int(pt.y)
    return 0, 0


def _get_monitor_rect_phys(x: int, y: int) -> tuple[int, int, int, int]:
    user32 = ctypes.windll.user32
    user32.MonitorFromPoint.argtypes = [_POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    hmon = user32.MonitorFromPoint(_POINT(int(x), int(y)), 2)
    info = _MONITORINFO()
    info.cbSize = ctypes.sizeof(_MONITORINFO)
    if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
        r = info.rcMonitor
        return int(r.left), int(r.top), int(r.right), int(r.bottom)
    return 0, 0, int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def _apply_toolwindow_style(hwnd: int) -> None:
    user32 = ctypes.windll.user32
    GWL_EXSTYLE = -20
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_APPWINDOW = 0x00040000
    style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    style = (style | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)


# --------------------------------------------------------------------------- WPF loader


_WPF_LOADED = False
_FRAMERATE_CONFIGURED = False


def load_wpf_assemblies() -> bool:
    """Load Windows built-in .NET Framework WPF assemblies via pythonnet."""
    global _WPF_LOADED
    if _WPF_LOADED:
        return True
    if os.name != "nt":
        return False
    try:
        import clr

        wpf_dir = os.path.join(
            os.environ.get("WINDIR", r"C:\Windows"),
            r"Microsoft.NET\Framework64\v4.0.30319\WPF",
        )
        for asm in ("WindowsBase", "PresentationCore", "PresentationFramework", "System.Xaml"):
            dll = os.path.join(wpf_dir, asm + ".dll")
            clr.AddReference(dll if os.path.exists(dll) else asm)
        _WPF_LOADED = True
        return True
    except Exception:
        return False


# --------------------------------------------------------------------------- XAML definition

ISLAND_XAML = r"""
<Window xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
        xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
        Title="AIMS 今日用量"
        WindowStyle="None"
        AllowsTransparency="True"
        Background="Transparent"
        ResizeMode="NoResize"
        ShowInTaskbar="False"
        Topmost="True"
        Width="472"
        Height="492"
        UseLayoutRounding="True"
        SnapsToDevicePixels="True"
        TextOptions.TextFormattingMode="Display"
        TextOptions.TextRenderingMode="Auto"
        RenderOptions.BitmapScalingMode="HighQuality">

    <Window.Resources>
        <FontFamily x:Key="NumFont">Segoe UI Variable Display, Segoe UI, Microsoft YaHei UI</FontFamily>
        <FontFamily x:Key="UiFont">Microsoft YaHei UI, Segoe UI Variable Text, Segoe UI</FontFamily>
        <FontFamily x:Key="MonoFont">Cascadia Mono, Consolas, Courier New</FontFamily>

        <!-- Dynamic theme resources (live-swapped between dark & light liquid glass) -->
        <SolidColorBrush x:Key="GlassTextPrimary" Color="#F4F8FF"/>
        <SolidColorBrush x:Key="GlassTextSecondary" Color="#C2D1E6"/>
        <SolidColorBrush x:Key="GlassTextMuted" Color="#8EA2BE"/>
        <SolidColorBrush x:Key="GlassIconFg" Color="#D6E3F4"/>
        <SolidColorBrush x:Key="GlassIconHoverBg" Color="#32FFFFFF"/>
        <SolidColorBrush x:Key="GlassIconPressBg" Color="#4CFFFFFF"/>
        <SolidColorBrush x:Key="GlassIconHoverFg" Color="#FFFFFF"/>
        <SolidColorBrush x:Key="GlassCloseHoverBg" Color="#48FB7185"/>
        <SolidColorBrush x:Key="GlassCloseHoverFg" Color="#FDA4AF"/>
        <SolidColorBrush x:Key="GlassDividerBrush" Color="#22FFFFFF"/>
        <SolidColorBrush x:Key="GlassRingTrackBrush" Color="#28FFFFFF"/>
        <SolidColorBrush x:Key="GlassToggleBorderBrush" Color="#48FFFFFF"/>
        <SolidColorBrush x:Key="GlassLinkFg" Color="#7DD3FC"/>
        <SolidColorBrush x:Key="GlassLinkHoverBg" Color="#2A38BDF8"/>
        <SolidColorBrush x:Key="GlassLinkHoverFg" Color="#E0F2FE"/>
        <SolidColorBrush x:Key="GlassDangerFg" Color="#FB7185"/>
        <SolidColorBrush x:Key="GlassDangerHoverBg" Color="#32FB7185"/>
        <SolidColorBrush x:Key="GlassDangerHoverFg" Color="#FECDD3"/>
        <SolidColorBrush x:Key="GlassDangerBtnBg" Color="#DCE11D48"/>
        <SolidColorBrush x:Key="GlassDangerBtnHoverBg" Color="#F4F43F5E"/>
        <SolidColorBrush x:Key="GlassDangerBtnBorder" Color="#98FDA4AF"/>
        <SolidColorBrush x:Key="GlassDangerCardBorder" Color="#88FB7185"/>
        <SolidColorBrush x:Key="GlassTintBtnFg" Color="#BAE6FD"/>
        <SolidColorBrush x:Key="GlassWellTopLine" Color="#52FFFFFF"/>
        <SolidColorBrush x:Key="GlassSegThumbBorder" Color="#5AFFFFFF"/>
        <SolidColorBrush x:Key="GlassMenuFg" Color="#F4F8FF"/>
        <SolidColorBrush x:Key="GlassMenuHighlight" Color="#30FFFFFF"/>
        <SolidColorBrush x:Key="GlassIoInDot" Color="#38BDF8"/>
        <SolidColorBrush x:Key="GlassIoOutDot" Color="#A78BFA"/>
        <SolidColorBrush x:Key="GlassInputBg" Color="#36071120"/>
        <SolidColorBrush x:Key="GlassInputBorder" Color="#44FFFFFF"/>
        <SolidColorBrush x:Key="GlassInputFocusBorder" Color="#B838BDF8"/>
        <SolidColorBrush x:Key="GlassCodeBg" Color="#32071120"/>
        <SolidColorBrush x:Key="GlassSuccessBg" Color="#2A34D399"/>
        <SolidColorBrush x:Key="GlassSuccessBorder" Color="#6834D399"/>
        <SolidColorBrush x:Key="GlassCopyOkFg" Color="#6EE7B7"/>
        <SolidColorBrush x:Key="GlassScrollThumb" Color="#40FFFFFF"/>

        <LinearGradientBrush x:Key="GlassWellFill" StartPoint="0.1,0" EndPoint="0.9,1">
            <GradientStop Color="#20FFFFFF" Offset="0.0"/>
            <GradientStop Color="#0DFFFFFF" Offset="1.0"/>
        </LinearGradientBrush>
        <LinearGradientBrush x:Key="GlassWellHoverFill" StartPoint="0.1,0" EndPoint="0.9,1">
            <GradientStop Color="#30FFFFFF" Offset="0.0"/>
            <GradientStop Color="#18FFFFFF" Offset="1.0"/>
        </LinearGradientBrush>
        <LinearGradientBrush x:Key="GlassWellBorder" StartPoint="0.5,0" EndPoint="0.5,1">
            <GradientStop Color="#48FFFFFF" Offset="0.0"/>
            <GradientStop Color="#1CFFFFFF" Offset="0.48"/>
            <GradientStop Color="#2A38BDF8" Offset="1.0"/>
        </LinearGradientBrush>

        <LinearGradientBrush x:Key="GlassPillFill" StartPoint="0.5,0" EndPoint="0.5,1">
            <GradientStop Color="#32FFFFFF" Offset="0.0"/>
            <GradientStop Color="#16FFFFFF" Offset="0.55"/>
            <GradientStop Color="#24FFFFFF" Offset="1.0"/>
        </LinearGradientBrush>
        <LinearGradientBrush x:Key="GlassPillBorder" StartPoint="0.5,0" EndPoint="0.5,1">
            <GradientStop Color="#50FFFFFF" Offset="0.0"/>
            <GradientStop Color="#24FFFFFF" Offset="0.5"/>
            <GradientStop Color="#3038BDF8" Offset="1.0"/>
        </LinearGradientBrush>

        <LinearGradientBrush x:Key="GlassSegTrackFill" StartPoint="0.5,0" EndPoint="0.5,1">
            <GradientStop Color="#1CFFFFFF" Offset="0.0"/>
            <GradientStop Color="#0CFFFFFF" Offset="1.0"/>
        </LinearGradientBrush>
        <LinearGradientBrush x:Key="GlassSegThumbFill" StartPoint="0.5,0" EndPoint="0.5,1">
            <GradientStop Color="#44FFFFFF" Offset="0.0"/>
            <GradientStop Color="#24FFFFFF" Offset="0.55"/>
            <GradientStop Color="#34FFFFFF" Offset="1.0"/>
        </LinearGradientBrush>

        <LinearGradientBrush x:Key="GlassTintBtnFill" StartPoint="0.5,0" EndPoint="0.5,1">
            <GradientStop Color="#4238BDF8" Offset="0.0"/>
            <GradientStop Color="#280A84FF" Offset="1.0"/>
        </LinearGradientBrush>
        <LinearGradientBrush x:Key="GlassTintBtnBorder" StartPoint="0.5,0" EndPoint="0.5,1">
            <GradientStop Color="#66BAE6FD" Offset="0.0"/>
            <GradientStop Color="#2A38BDF8" Offset="1.0"/>
        </LinearGradientBrush>

        <LinearGradientBrush x:Key="GlassBlueBtnFill" StartPoint="0.5,0" EndPoint="0.5,1">
            <GradientStop Color="#F248A8FF" Offset="0.0"/>
            <GradientStop Color="#F20E7AF4" Offset="1.0"/>
        </LinearGradientBrush>
        <LinearGradientBrush x:Key="GlassBlueBtnBorder" StartPoint="0.5,0" EndPoint="0.5,1">
            <GradientStop Color="#80FFFFFF" Offset="0.0"/>
            <GradientStop Color="#24FFFFFF" Offset="1.0"/>
        </LinearGradientBrush>

        <LinearGradientBrush x:Key="GlassMenuFill" StartPoint="0.2,0" EndPoint="0.8,1">
            <GradientStop Color="#EA24324B" Offset="0.0"/>
            <GradientStop Color="#F2121B2D" Offset="1.0"/>
        </LinearGradientBrush>
        <LinearGradientBrush x:Key="GlassMenuBorder" StartPoint="0.5,0" EndPoint="0.5,1">
            <GradientStop Color="#58FFFFFF" Offset="0.0"/>
            <GradientStop Color="#24FFFFFF" Offset="0.5"/>
            <GradientStop Color="#3438BDF8" Offset="1.0"/>
        </LinearGradientBrush>

        <!-- Iridescent hover accent border for inner metric tiles & pill controls -->
        <LinearGradientBrush x:Key="GlassHoverPrismBorder" StartPoint="0,0" EndPoint="1,1">
            <GradientStop Color="#DD3B82F6" Offset="0.0"/>
            <GradientStop Color="#DD06D6F0" Offset="0.25"/>
            <GradientStop Color="#DD10E898" Offset="0.50"/>
            <GradientStop Color="#DDA855F7" Offset="0.76"/>
            <GradientStop Color="#DDF43F97" Offset="1.0"/>
        </LinearGradientBrush>

        <!-- Diagonal white specular sweep brush for buttons -->
        <LinearGradientBrush x:Key="SpecularSweepBrush" StartPoint="0,0.5" EndPoint="1,0.5">
            <GradientStop Color="#00FFFFFF" Offset="0.0"/>
            <GradientStop Color="#8CFFFFFF" Offset="0.5"/>
            <GradientStop Color="#00FFFFFF" Offset="1.0"/>
        </LinearGradientBrush>

        <!-- Circular icon button inside top floating glass capsule -->
        <Style x:Key="IconBtn" TargetType="Button">
            <Setter Property="ToolTipService.InitialShowDelay" Value="320"/>
            <Setter Property="ToolTipService.BetweenShowDelay" Value="450"/>
            <Setter Property="ToolTipService.Placement" Value="Bottom"/>
            <Setter Property="ToolTipService.VerticalOffset" Value="5"/>
            <Setter Property="AutomationProperties.Name" Value="{Binding ToolTip, RelativeSource={RelativeSource Self}}"/>
            <Setter Property="Width" Value="24"/>
            <Setter Property="Height" Value="24"/>
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="Foreground" Value="{DynamicResource GlassIconFg}"/>
            <Setter Property="BorderThickness" Value="0"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Focusable" Value="False"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" CornerRadius="12" Background="{TemplateBinding Background}"
                                RenderTransformOrigin="0.5,0.5">
                            <Border.RenderTransform>
                                <ScaleTransform x:Name="BtnScale" ScaleX="1" ScaleY="1"/>
                            </Border.RenderTransform>
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="{DynamicResource GlassIconHoverBg}"/>
                                <Setter Property="Foreground" Value="{DynamicResource GlassIconHoverFg}"/>
                                <Trigger.EnterActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleX" To="1.08" Duration="0:0:0.16"/>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleY" To="1.08" Duration="0:0:0.16"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.EnterActions>
                                <Trigger.ExitActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleX" To="1.0" Duration="0:0:0.16"/>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleY" To="1.0" Duration="0:0:0.16"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.ExitActions>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="{DynamicResource GlassIconPressBg}"/>
                                <Trigger.EnterActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleX" To="0.92" Duration="0:0:0.08"/>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleY" To="0.92" Duration="0:0:0.08"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.EnterActions>
                                <Trigger.ExitActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleX" To="1.0" Duration="0:0:0.14"/>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleY" To="1.0" Duration="0:0:0.14"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.ExitActions>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="CloseIconBtn" TargetType="Button" BasedOn="{StaticResource IconBtn}">
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" CornerRadius="12" Background="{TemplateBinding Background}"
                                RenderTransformOrigin="0.5,0.5">
                            <Border.RenderTransform>
                                <ScaleTransform x:Name="BtnScale" ScaleX="1" ScaleY="1"/>
                            </Border.RenderTransform>
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="{DynamicResource GlassCloseHoverBg}"/>
                                <Setter Property="Foreground" Value="{DynamicResource GlassCloseHoverFg}"/>
                                <Trigger.EnterActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleX" To="1.08" Duration="0:0:0.16"/>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleY" To="1.08" Duration="0:0:0.16"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.EnterActions>
                                <Trigger.ExitActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleX" To="1.0" Duration="0:0:0.16"/>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleY" To="1.0" Duration="0:0:0.16"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.ExitActions>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Trigger.EnterActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleX" To="0.92" Duration="0:0:0.08"/>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleY" To="0.92" Duration="0:0:0.08"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.EnterActions>
                                <Trigger.ExitActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleX" To="1.0" Duration="0:0:0.14"/>
                                            <DoubleAnimation Storyboard.TargetName="BtnScale" Storyboard.TargetProperty="ScaleY" To="1.0" Duration="0:0:0.14"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.ExitActions>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Clickable hero number button (click to copy exact token count) -->
        <Style x:Key="HeroCopyBtn" TargetType="Button">
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="BorderThickness" Value="0"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Focusable" Value="False"/>
            <Setter Property="HorizontalContentAlignment" Value="Left"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" CornerRadius="11" Background="Transparent" Padding="3,0,5,0">
                            <ContentPresenter/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="{DynamicResource GlassWellFill}"/>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Setter TargetName="Bd" Property="Opacity" Value="0.78"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Clickable full-width settings toggle row button -->
        <Style x:Key="ToggleRowBtn" TargetType="Button">
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="BorderThickness" Value="0"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Focusable" Value="False"/>
            <Setter Property="HorizontalContentAlignment" Value="Stretch"/>
            <Setter Property="VerticalContentAlignment" Value="Center"/>
            <Setter Property="Padding" Value="12,8.5"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" CornerRadius="11"
                                Background="{TemplateBinding Background}"
                                BorderBrush="Transparent"
                                BorderThickness="1"
                                Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="{TemplateBinding HorizontalContentAlignment}"
                                              VerticalAlignment="{TemplateBinding VerticalContentAlignment}"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="{DynamicResource GlassWellHoverFill}"/>
                                <Setter TargetName="Bd" Property="BorderBrush" Value="{DynamicResource GlassWellBorder}"/>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Setter TargetName="Bd" Property="Opacity" Value="0.86"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Segmented slider button inside Settings theme switcher -->
        <Style x:Key="SegTabBtn" TargetType="Button">
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="Foreground" Value="{DynamicResource GlassTextSecondary}"/>
            <Setter Property="BorderThickness" Value="0"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Focusable" Value="False"/>
            <Setter Property="FontFamily" Value="{StaticResource UiFont}"/>
            <Setter Property="FontSize" Value="12"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border Background="Transparent" CornerRadius="14" Padding="6,0">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter Property="Foreground" Value="{DynamicResource GlassTextPrimary}"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Liquid Glass pill action button with diagonal specular sweep + prism hover rim -->
        <Style x:Key="GlassPillBtn" TargetType="Button">
            <Setter Property="Foreground" Value="{DynamicResource GlassTextPrimary}"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Focusable" Value="False"/>
            <Setter Property="FontFamily" Value="{StaticResource UiFont}"/>
            <Setter Property="FontSize" Value="12"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Height" Value="35"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Grid RenderTransformOrigin="0.5,0.5">
                            <Grid.RenderTransform>
                                <ScaleTransform x:Name="PillScale" ScaleX="1" ScaleY="1"/>
                            </Grid.RenderTransform>
                            <Border x:Name="Bd" CornerRadius="17.5"
                                    Background="{DynamicResource GlassPillFill}"
                                    BorderBrush="{DynamicResource GlassPillBorder}"
                                    BorderThickness="{TemplateBinding BorderThickness}">
                                <Grid ClipToBounds="True">
                                    <Border Height="1" VerticalAlignment="Top" Margin="14,0,14,0"
                                            Background="{DynamicResource GlassWellTopLine}" IsHitTestVisible="False"/>
                                    <Rectangle x:Name="SweepRect" Width="54" Height="72"
                                               HorizontalAlignment="Left" VerticalAlignment="Center"
                                               Fill="{StaticResource SpecularSweepBrush}"
                                               Opacity="0" IsHitTestVisible="False" RenderTransformOrigin="0.5,0.5">
                                        <Rectangle.RenderTransform>
                                            <TransformGroup>
                                                <SkewTransform AngleX="-20"/>
                                                <TranslateTransform x:Name="SweepX" X="-80"/>
                                            </TransformGroup>
                                        </Rectangle.RenderTransform>
                                    </Rectangle>
                                    <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                </Grid>
                            </Border>
                            <Border x:Name="HoverPrism" CornerRadius="17.5" BorderThickness="1.4"
                                    BorderBrush="{StaticResource GlassHoverPrismBorder}"
                                    Opacity="0" IsHitTestVisible="False"/>
                        </Grid>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="{DynamicResource GlassWellHoverFill}"/>
                                <Trigger.EnterActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="HoverPrism" Storyboard.TargetProperty="Opacity" To="0.92" Duration="0:0:0.20"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleX" To="1.02" Duration="0:0:0.18"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleY" To="1.02" Duration="0:0:0.18"/>
                                            <DoubleAnimation Storyboard.TargetName="SweepRect" Storyboard.TargetProperty="Opacity" From="0.85" To="0.0" BeginTime="0:0:0.35" Duration="0:0:0.22"/>
                                            <DoubleAnimation Storyboard.TargetName="SweepX" Storyboard.TargetProperty="X" From="-80" To="260" Duration="0:0:0.56">
                                                <DoubleAnimation.EasingFunction>
                                                    <CubicEase EasingMode="EaseOut"/>
                                                </DoubleAnimation.EasingFunction>
                                            </DoubleAnimation>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.EnterActions>
                                <Trigger.ExitActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="HoverPrism" Storyboard.TargetProperty="Opacity" To="0" Duration="0:0:0.22"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleX" To="1.0" Duration="0:0:0.18"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleY" To="1.0" Duration="0:0:0.18"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.ExitActions>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Trigger.EnterActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleX" To="0.96" Duration="0:0:0.08"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleY" To="0.96" Duration="0:0:0.08"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.EnterActions>
                                <Trigger.ExitActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleX" To="1.0" Duration="0:0:0.16"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleY" To="1.0" Duration="0:0:0.16"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.ExitActions>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Primary vibrant blue Liquid Glass button with sweep sheen -->
        <Style x:Key="BlueGlassPillBtn" TargetType="Button" BasedOn="{StaticResource GlassPillBtn}">
            <Setter Property="Foreground" Value="#FFFFFF"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Grid RenderTransformOrigin="0.5,0.5">
                            <Grid.RenderTransform>
                                <ScaleTransform x:Name="PillScale" ScaleX="1" ScaleY="1"/>
                            </Grid.RenderTransform>
                            <Border x:Name="Bd" CornerRadius="17.5" BorderThickness="1"
                                    Background="{DynamicResource GlassBlueBtnFill}"
                                    BorderBrush="{DynamicResource GlassBlueBtnBorder}">
                                <Border.Effect>
                                    <DropShadowEffect BlurRadius="16" ShadowDepth="4" Direction="270" Color="#007AFF" Opacity="0.38"/>
                                </Border.Effect>
                                <Grid ClipToBounds="True">
                                    <Border Height="1.2" VerticalAlignment="Top" Margin="18,0,18,0"
                                            Background="#8CFFFFFF" IsHitTestVisible="False"/>
                                    <Rectangle x:Name="SweepRect" Width="64" Height="74"
                                               HorizontalAlignment="Left" VerticalAlignment="Center"
                                               Fill="{StaticResource SpecularSweepBrush}"
                                               Opacity="0" IsHitTestVisible="False" RenderTransformOrigin="0.5,0.5">
                                        <Rectangle.RenderTransform>
                                            <TransformGroup>
                                                <SkewTransform AngleX="-20"/>
                                                <TranslateTransform x:Name="SweepX" X="-90"/>
                                            </TransformGroup>
                                        </Rectangle.RenderTransform>
                                    </Rectangle>
                                    <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                </Grid>
                            </Border>
                        </Grid>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Trigger.EnterActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleX" To="1.02" Duration="0:0:0.18"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleY" To="1.02" Duration="0:0:0.18"/>
                                            <DoubleAnimation Storyboard.TargetName="SweepRect" Storyboard.TargetProperty="Opacity" From="0.95" To="0.0" BeginTime="0:0:0.36" Duration="0:0:0.22"/>
                                            <DoubleAnimation Storyboard.TargetName="SweepX" Storyboard.TargetProperty="X" From="-90" To="360" Duration="0:0:0.58">
                                                <DoubleAnimation.EasingFunction>
                                                    <CubicEase EasingMode="EaseOut"/>
                                                </DoubleAnimation.EasingFunction>
                                            </DoubleAnimation>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.EnterActions>
                                <Trigger.ExitActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleX" To="1.0" Duration="0:0:0.18"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleY" To="1.0" Duration="0:0:0.18"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.ExitActions>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Trigger.EnterActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleX" To="0.96" Duration="0:0:0.08"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleY" To="0.96" Duration="0:0:0.08"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.EnterActions>
                                <Trigger.ExitActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleX" To="1.0" Duration="0:0:0.16"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleY" To="1.0" Duration="0:0:0.16"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.ExitActions>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Tinted blue glass pill button -->
        <Style x:Key="TintGlassPillBtn" TargetType="Button" BasedOn="{StaticResource GlassPillBtn}">
            <Setter Property="Foreground" Value="{DynamicResource GlassTintBtnFg}"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Grid RenderTransformOrigin="0.5,0.5">
                            <Grid.RenderTransform>
                                <ScaleTransform x:Name="PillScale" ScaleX="1" ScaleY="1"/>
                            </Grid.RenderTransform>
                            <Border x:Name="Bd" CornerRadius="17.5" BorderThickness="1"
                                    Background="{DynamicResource GlassTintBtnFill}"
                                    BorderBrush="{DynamicResource GlassTintBtnBorder}">
                                <Grid ClipToBounds="True">
                                    <Border Height="1" VerticalAlignment="Top" Margin="14,0,14,0"
                                            Background="{DynamicResource GlassWellTopLine}" IsHitTestVisible="False"/>
                                    <Rectangle x:Name="SweepRect" Width="54" Height="72"
                                               HorizontalAlignment="Left" VerticalAlignment="Center"
                                               Fill="{StaticResource SpecularSweepBrush}"
                                               Opacity="0" IsHitTestVisible="False" RenderTransformOrigin="0.5,0.5">
                                        <Rectangle.RenderTransform>
                                            <TransformGroup>
                                                <SkewTransform AngleX="-20"/>
                                                <TranslateTransform x:Name="SweepX" X="-80"/>
                                            </TransformGroup>
                                        </Rectangle.RenderTransform>
                                    </Rectangle>
                                    <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                                </Grid>
                            </Border>
                            <Border x:Name="HoverPrism" CornerRadius="17.5" BorderThickness="1.4"
                                    BorderBrush="{StaticResource GlassHoverPrismBorder}"
                                    Opacity="0" IsHitTestVisible="False"/>
                        </Grid>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Trigger.EnterActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="HoverPrism" Storyboard.TargetProperty="Opacity" To="0.94" Duration="0:0:0.20"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleX" To="1.02" Duration="0:0:0.18"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleY" To="1.02" Duration="0:0:0.18"/>
                                            <DoubleAnimation Storyboard.TargetName="SweepRect" Storyboard.TargetProperty="Opacity" From="0.88" To="0.0" BeginTime="0:0:0.35" Duration="0:0:0.22"/>
                                            <DoubleAnimation Storyboard.TargetName="SweepX" Storyboard.TargetProperty="X" From="-80" To="260" Duration="0:0:0.56">
                                                <DoubleAnimation.EasingFunction>
                                                    <CubicEase EasingMode="EaseOut"/>
                                                </DoubleAnimation.EasingFunction>
                                            </DoubleAnimation>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.EnterActions>
                                <Trigger.ExitActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="HoverPrism" Storyboard.TargetProperty="Opacity" To="0" Duration="0:0:0.22"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleX" To="1.0" Duration="0:0:0.18"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleY" To="1.0" Duration="0:0:0.18"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.ExitActions>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Trigger.EnterActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleX" To="0.96" Duration="0:0:0.08"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleY" To="0.96" Duration="0:0:0.08"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.EnterActions>
                                <Trigger.ExitActions>
                                    <BeginStoryboard>
                                        <Storyboard>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleX" To="1.0" Duration="0:0:0.16"/>
                                            <DoubleAnimation Storyboard.TargetName="PillScale" Storyboard.TargetProperty="ScaleY" To="1.0" Duration="0:0:0.16"/>
                                        </Storyboard>
                                    </BeginStoryboard>
                                </Trigger.ExitActions>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="LinkBtn" TargetType="Button">
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="Foreground" Value="{DynamicResource GlassLinkFg}"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Focusable" Value="False"/>
            <Setter Property="FontFamily" Value="{StaticResource UiFont}"/>
            <Setter Property="FontSize" Value="12"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Padding" Value="9,2.5"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" CornerRadius="10" Background="{TemplateBinding Background}" Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="{DynamicResource GlassLinkHoverBg}"/>
                                <Setter Property="Foreground" Value="{DynamicResource GlassLinkHoverFg}"/>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Setter TargetName="Bd" Property="Opacity" Value="0.78"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="DangerLinkBtn" TargetType="Button" BasedOn="{StaticResource LinkBtn}">
            <Setter Property="Foreground" Value="{DynamicResource GlassDangerFg}"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" CornerRadius="10" Background="{TemplateBinding Background}" Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="{DynamicResource GlassDangerHoverBg}"/>
                                <Setter Property="Foreground" Value="{DynamicResource GlassDangerHoverFg}"/>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Setter TargetName="Bd" Property="Opacity" Value="0.78"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Individual AVTrace-style glass metric well tile with hover prism highlight -->
        <Style x:Key="MetricWellBorder" TargetType="Border">
            <Setter Property="CornerRadius" Value="13"/>
            <Setter Property="Background" Value="{DynamicResource GlassWellFill}"/>
            <Setter Property="BorderBrush" Value="{DynamicResource GlassWellBorder}"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="Padding" Value="6,8"/>
            <Style.Triggers>
                <Trigger Property="IsMouseOver" Value="True">
                    <Setter Property="Background" Value="{DynamicResource GlassWellHoverFill}"/>
                    <Setter Property="BorderBrush" Value="{StaticResource GlassHoverPrismBorder}"/>
                </Trigger>
            </Style.Triggers>
        </Style>

        <!-- Liquid Glass ContextMenu (follows active theme via DynamicResource) -->
        <Style x:Key="GlassMenu" TargetType="ContextMenu">
            <Setter Property="Foreground" Value="{DynamicResource GlassMenuFg}"/>
            <Setter Property="HasDropShadow" Value="True"/>
            <Setter Property="Padding" Value="4"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="ContextMenu">
                        <Border CornerRadius="15" BorderThickness="1" Padding="5,6"
                                Background="{DynamicResource GlassMenuFill}"
                                BorderBrush="{DynamicResource GlassMenuBorder}">
                            <StackPanel IsItemsHost="True"/>
                        </Border>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="GlassMenuItem" TargetType="MenuItem">
            <Setter Property="Foreground" Value="{DynamicResource GlassMenuFg}"/>
            <Setter Property="FontFamily" Value="{StaticResource UiFont}"/>
            <Setter Property="FontSize" Value="12.5"/>
            <Setter Property="Padding" Value="12,6.5"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="MenuItem">
                        <Border x:Name="Bd" CornerRadius="9" Background="Transparent" Padding="{TemplateBinding Padding}">
                            <ContentPresenter ContentSource="Header" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsHighlighted" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="{DynamicResource GlassMenuHighlight}"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="GlassSeparator" TargetType="Separator">
            <Setter Property="Margin" Value="8,4"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Separator">
                        <Border Height="1" Background="{DynamicResource GlassDividerBrush}"/>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Compact pill button used inside API Keys panel -->
        <Style x:Key="MiniPillBtn" TargetType="Button">
            <Setter Property="Foreground" Value="{DynamicResource GlassTextPrimary}"/>
            <Setter Property="Background" Value="{DynamicResource GlassWellFill}"/>
            <Setter Property="BorderBrush" Value="{DynamicResource GlassWellBorder}"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Focusable" Value="False"/>
            <Setter Property="FontFamily" Value="{StaticResource UiFont}"/>
            <Setter Property="FontSize" Value="11"/>
            <Setter Property="FontWeight" Value="SemiBold"/>
            <Setter Property="Padding" Value="9,3.5"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" CornerRadius="10"
                                Background="{TemplateBinding Background}"
                                BorderBrush="{TemplateBinding BorderBrush}"
                                BorderThickness="{TemplateBinding BorderThickness}"
                                Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="{DynamicResource GlassWellHoverFill}"/>
                                <Setter TargetName="Bd" Property="BorderBrush" Value="{StaticResource GlassHoverPrismBorder}"/>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Setter TargetName="Bd" Property="Opacity" Value="0.80"/>
                            </Trigger>
                            <Trigger Property="IsEnabled" Value="False">
                                <Setter TargetName="Bd" Property="Opacity" Value="0.45"/>
                                <Setter Property="Cursor" Value="Arrow"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="MiniBluePillBtn" TargetType="Button" BasedOn="{StaticResource MiniPillBtn}">
            <Setter Property="Foreground" Value="#FFFFFF"/>
            <Setter Property="Background" Value="{DynamicResource GlassBlueBtnFill}"/>
            <Setter Property="BorderBrush" Value="{DynamicResource GlassBlueBtnBorder}"/>
        </Style>

        <Style x:Key="MiniDangerPillBtn" TargetType="Button" BasedOn="{StaticResource MiniPillBtn}">
            <Setter Property="Foreground" Value="#FFFFFF"/>
            <Setter Property="Background" Value="{DynamicResource GlassDangerBtnBg}"/>
            <Setter Property="BorderBrush" Value="{DynamicResource GlassDangerBtnBorder}"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" CornerRadius="10"
                                Background="{TemplateBinding Background}"
                                BorderBrush="{TemplateBinding BorderBrush}"
                                BorderThickness="{TemplateBinding BorderThickness}"
                                Padding="{TemplateBinding Padding}">
                            <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="{DynamicResource GlassDangerBtnHoverBg}"/>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Setter TargetName="Bd" Property="Opacity" Value="0.80"/>
                            </Trigger>
                            <Trigger Property="IsEnabled" Value="False">
                                <Setter TargetName="Bd" Property="Opacity" Value="0.50"/>
                                <Setter Property="Cursor" Value="Arrow"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="KeyDeleteBtn" TargetType="Button">
            <Setter Property="Width" Value="24"/>
            <Setter Property="Height" Value="23"/>
            <Setter Property="Background" Value="{DynamicResource GlassWellFill}"/>
            <Setter Property="BorderBrush" Value="{DynamicResource GlassWellBorder}"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="Cursor" Value="Hand"/>
            <Setter Property="Focusable" Value="False"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Button">
                        <Border x:Name="Bd" CornerRadius="10"
                                Background="{TemplateBinding Background}"
                                BorderBrush="{TemplateBinding BorderBrush}"
                                BorderThickness="{TemplateBinding BorderThickness}">
                            <Canvas Width="12" Height="12" HorizontalAlignment="Center" VerticalAlignment="Center">
                                <Path x:Name="TrashPath"
                                      Data="M 1.8,3.2 L 10.2,3.2 M 4.3,3.2 L 4.7,1.6 L 7.3,1.6 L 7.7,3.2 M 3.0,3.2 L 3.6,10.3 L 8.4,10.3 L 9.0,3.2 M 5.0,5.2 L 5.0,8.5 M 7.0,5.2 L 7.0,8.5"
                                      Stroke="{DynamicResource GlassTextMuted}"
                                      StrokeThickness="1.2"
                                      StrokeStartLineCap="Round"
                                      StrokeEndLineCap="Round"
                                      StrokeLineJoin="Round"/>
                            </Canvas>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsMouseOver" Value="True">
                                <Setter TargetName="Bd" Property="Background" Value="{DynamicResource GlassDangerHoverBg}"/>
                                <Setter TargetName="Bd" Property="BorderBrush" Value="{DynamicResource GlassDangerCardBorder}"/>
                                <Setter TargetName="TrashPath" Property="Stroke" Value="{DynamicResource GlassDangerFg}"/>
                            </Trigger>
                            <Trigger Property="IsPressed" Value="True">
                                <Setter TargetName="Bd" Property="Opacity" Value="0.78"/>
                            </Trigger>
                            <Trigger Property="IsEnabled" Value="False">
                                <Setter TargetName="Bd" Property="Opacity" Value="0.40"/>
                                <Setter Property="Cursor" Value="Arrow"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Liquid glass TextBox for creating API key name -->
        <Style x:Key="GlassTextBox" TargetType="TextBox">
            <Setter Property="Foreground" Value="{DynamicResource GlassTextPrimary}"/>
            <Setter Property="CaretBrush" Value="{DynamicResource GlassLinkFg}"/>
            <Setter Property="SelectionBrush" Value="#6638BDF8"/>
            <Setter Property="Background" Value="{DynamicResource GlassInputBg}"/>
            <Setter Property="BorderBrush" Value="{DynamicResource GlassInputBorder}"/>
            <Setter Property="BorderThickness" Value="1"/>
            <Setter Property="FontFamily" Value="{StaticResource UiFont}"/>
            <Setter Property="FontSize" Value="12"/>
            <Setter Property="Padding" Value="9,6"/>
            <Setter Property="VerticalContentAlignment" Value="Center"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="TextBox">
                        <Border x:Name="Bd" CornerRadius="10"
                                Background="{TemplateBinding Background}"
                                BorderBrush="{TemplateBinding BorderBrush}"
                                BorderThickness="{TemplateBinding BorderThickness}">
                            <ScrollViewer x:Name="PART_ContentHost" Margin="0" VerticalAlignment="Center"/>
                        </Border>
                        <ControlTemplate.Triggers>
                            <Trigger Property="IsKeyboardFocused" Value="True">
                                <Setter TargetName="Bd" Property="BorderBrush" Value="{DynamicResource GlassInputFocusBorder}"/>
                            </Trigger>
                        </ControlTemplate.Triggers>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <!-- Slim translucent ScrollBar for keys list -->
        <Style x:Key="GlassScrollBarThumb" TargetType="Thumb">
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="Thumb">
                        <Border CornerRadius="2.5" Background="{DynamicResource GlassScrollThumb}" Margin="1,2"/>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>

        <Style x:Key="GlassScrollBar" TargetType="ScrollBar">
            <Setter Property="Width" Value="6"/>
            <Setter Property="MinWidth" Value="6"/>
            <Setter Property="Background" Value="Transparent"/>
            <Setter Property="Template">
                <Setter.Value>
                    <ControlTemplate TargetType="ScrollBar">
                        <Grid Background="Transparent">
                            <Track x:Name="PART_Track" IsDirectionReversed="True">
                                <Track.Thumb>
                                    <Thumb Style="{StaticResource GlassScrollBarThumb}"/>
                                </Track.Thumb>
                            </Track>
                        </Grid>
                    </ControlTemplate>
                </Setter.Value>
            </Setter>
        </Style>
    </Window.Resources>

    <!-- Root transparent layout -->
    <Grid Background="Transparent">
        <!-- Off-screen GPU conic spectrum source (never bleeds behind translucent glass) -->
        <Canvas Width="0" Height="0" IsHitTestVisible="False" ClipToBounds="False">
            <Grid x:Name="ConicSpectrumSource"
                  Width="560"
                  Height="560"
                  Canvas.Left="-9999"
                  Canvas.Top="-9999"
                  ClipToBounds="True">
                <Image x:Name="RimRainbowImg" Width="800" Height="800" Stretch="Fill" Margin="-120"
                       RenderTransformOrigin="0.5,0.5">
                    <Image.RenderTransform>
                        <RotateTransform x:Name="RimRainbowRotate" Angle="0"/>
                    </Image.RenderTransform>
                </Image>
                <Image x:Name="RimCometImg" Width="800" Height="800" Stretch="Fill" Margin="-120"
                       RenderTransformOrigin="0.5,0.5">
                    <Image.RenderTransform>
                        <RotateTransform x:Name="RimCometRotate" Angle="0"/>
                    </Image.RenderTransform>
                </Image>
            </Grid>
        </Canvas>

        <!-- Layer 0: AVTrace hover-activated outer prismatic blur aura (unclipped in root 452x428 canvas) -->
        <Rectangle x:Name="RimAuraLayer"
                   Width="{Binding ActualWidth, ElementName=IslandHost}"
                   Height="{Binding ActualHeight, ElementName=IslandHost}"
                   HorizontalAlignment="Center"
                   VerticalAlignment="Top"
                   Margin="0,18,0,0"
                   RadiusX="{Binding RadiusX, ElementName=IslandBgRect}"
                   RadiusY="{Binding RadiusY, ElementName=IslandBgRect}"
                   Fill="Transparent"
                   StrokeThickness="6.5"
                   Opacity="0"
                   IsHitTestVisible="False">
            <Rectangle.Stroke>
                <VisualBrush Visual="{Binding ElementName=ConicSpectrumSource}" Stretch="UniformToFill"/>
            </Rectangle.Stroke>
            <Rectangle.Effect>
                <BlurEffect Radius="12"/>
            </Rectangle.Effect>
        </Rectangle>

        <!-- Layer 1a: Crisp outer anti-melt hairline (unclipped in root canvas) -->
        <Rectangle x:Name="IslandOuterRim"
                   Width="{Binding ActualWidth, ElementName=IslandHost}"
                   Height="{Binding ActualHeight, ElementName=IslandHost}"
                   HorizontalAlignment="Center"
                   VerticalAlignment="Top"
                   Margin="0,18,0,0"
                   RadiusX="{Binding RadiusX, ElementName=IslandBgRect}"
                   RadiusY="{Binding RadiusY, ElementName=IslandBgRect}"
                   Fill="Transparent"
                   Stroke="#44000000"
                   StrokeThickness="0.8"
                   IsHitTestVisible="False"/>

        <!-- Layer 1b: AVTrace 155-deg frosted liquid crystal body + unclipped soft DropShadow -->
        <Rectangle x:Name="IslandBgRect"
                   Width="{Binding ActualWidth, ElementName=IslandHost}"
                   Height="{Binding ActualHeight, ElementName=IslandHost}"
                   HorizontalAlignment="Center"
                   VerticalAlignment="Top"
                   Margin="0,18,0,0"
                   RadiusX="18"
                   RadiusY="18"
                   StrokeThickness="1.25"
                   IsHitTestVisible="False">
            <Rectangle.Fill>
                <LinearGradientBrush StartPoint="0.18,0" EndPoint="0.82,1">
                    <GradientStop x:Name="BodyStop0" Color="#AE243552" Offset="0.0"/>
                    <GradientStop x:Name="BodyStop1" Color="#B2111C30" Offset="0.52"/>
                    <GradientStop x:Name="BodyStop2" Color="#BC1A2942" Offset="1.0"/>
                </LinearGradientBrush>
            </Rectangle.Fill>
            <Rectangle.Stroke>
                <LinearGradientBrush StartPoint="0.5,0" EndPoint="0.5,1">
                    <GradientStop x:Name="FresnelStop0" Color="#82FFFFFF" Offset="0.0"/>
                    <GradientStop x:Name="FresnelStop1" Color="#34FFFFFF" Offset="0.30"/>
                    <GradientStop x:Name="FresnelStop2" Color="#20FFFFFF" Offset="0.68"/>
                    <GradientStop x:Name="FresnelStop3" Color="#5438BDF8" Offset="1.0"/>
                </LinearGradientBrush>
            </Rectangle.Stroke>
            <Rectangle.Effect>
                <DropShadowEffect x:Name="IslandShadow" BlurRadius="24" ShadowDepth="5" Direction="270" Color="#020617" Opacity="0.34"/>
            </Rectangle.Effect>
        </Rectangle>

        <!-- Layer 1c: Subtle inner chromatic prism dispersion rim -->
        <Rectangle Width="{Binding ActualWidth, ElementName=IslandHost}"
                   Height="{Binding ActualHeight, ElementName=IslandHost}"
                   HorizontalAlignment="Center"
                   VerticalAlignment="Top"
                   Margin="0,18,0,0"
                   RadiusX="{Binding RadiusX, ElementName=IslandBgRect}"
                   RadiusY="{Binding RadiusY, ElementName=IslandBgRect}"
                   Fill="Transparent"
                   StrokeThickness="0.85"
                   IsHitTestVisible="False">
            <Rectangle.Stroke>
                <LinearGradientBrush StartPoint="0,0" EndPoint="1,1">
                    <GradientStop x:Name="InnerPrismStop0" Color="#4C7DD3FC" Offset="0.0"/>
                    <GradientStop x:Name="InnerPrismStop1" Color="#26FFFFFF" Offset="0.48"/>
                    <GradientStop x:Name="InnerPrismStop2" Color="#3CC4B5FD" Offset="1.0"/>
                </LinearGradientBrush>
            </Rectangle.Stroke>
        </Rectangle>

        <!-- Interactive island host (rounded hit-surface + vector-clipped content) -->
        <Grid x:Name="IslandHost"
              Width="216"
              Height="36"
              HorizontalAlignment="Center"
              VerticalAlignment="Top"
              Margin="0,18,0,0">

            <Grid.ContextMenu>
                <ContextMenu x:Name="IslandContextMenu" Style="{StaticResource GlassMenu}">
                    <MenuItem x:Name="MenuPin" Header="固定展开灵动岛" Style="{StaticResource GlassMenuItem}"/>
                    <MenuItem x:Name="MenuTheme" Header="切换为浅色冰晶液态玻璃" Style="{StaticResource GlassMenuItem}"/>
                    <MenuItem x:Name="MenuRefresh" Header="立即刷新用量" Style="{StaticResource GlassMenuItem}"/>
                    <MenuItem x:Name="MenuCopyExact" Header="复制今日精确 Token 数" Style="{StaticResource GlassMenuItem}"/>
                    <MenuItem x:Name="MenuCopyBaseUrl" Header="复制 API 接入地址 (Base URL)" Style="{StaticResource GlassMenuItem}"/>
                    <MenuItem x:Name="MenuKeys" Header="API 密钥管理（新建 / 复制 / 删除）" Style="{StaticResource GlassMenuItem}"/>
                    <Separator Style="{StaticResource GlassSeparator}"/>
                    <MenuItem x:Name="MenuShowLogin" Header="显示平台登录窗口" Style="{StaticResource GlassMenuItem}"/>
                    <MenuItem x:Name="MenuRelogin" Header="重新登录平台" Style="{StaticResource GlassMenuItem}"/>
                    <Separator Style="{StaticResource GlassSeparator}"/>
                    <MenuItem x:Name="MenuSettings" Header="灵动岛设置" Style="{StaticResource GlassMenuItem}"/>
                    <MenuItem x:Name="MenuResetPos" Header="归位顶部居中" Style="{StaticResource GlassMenuItem}"/>
                    <Separator Style="{StaticResource GlassSeparator}"/>
                    <MenuItem x:Name="MenuQuit" Header="退出 AIMS 灵动岛" Foreground="{DynamicResource GlassDangerFg}" Style="{StaticResource GlassMenuItem}"/>
                </ContextMenu>
            </Grid.ContextMenu>

            <!-- Rounded invisible hit-target matching exact pill/card silhouette -->
            <Rectangle RadiusX="{Binding RadiusX, ElementName=IslandBgRect}"
                       RadiusY="{Binding RadiusY, ElementName=IslandBgRect}"
                       Fill="#01000000"/>

            <!-- Layer 2: Pure-GPU vector clipped content & internal liquid optical effects -->
            <Grid x:Name="ContentViewport" ClipToBounds="True">
                <Grid.Clip>
                    <RectangleGeometry x:Name="IslandClipMask"
                                       Rect="0,0,216,36"
                                       RadiusX="{Binding RadiusX, ElementName=IslandBgRect}"
                                       RadiusY="{Binding RadiusY, ElementName=IslandBgRect}"/>
                </Grid.Clip>

                <!-- Layer 2a: Slow-drifting internal caustic color orbs (AVTrace .orb signature) -->
                <Canvas x:Name="CausticOrbLayer" Opacity="0.42" IsHitTestVisible="False">
                    <Ellipse Width="220" Height="160" Canvas.Left="-55" Canvas.Top="-68">
                        <Ellipse.Fill>
                            <RadialGradientBrush>
                                <GradientStop x:Name="Orb1Stop" Color="#700E8CFF" Offset="0.0"/>
                                <GradientStop Color="#00000000" Offset="1.0"/>
                            </RadialGradientBrush>
                        </Ellipse.Fill>
                        <Ellipse.RenderTransform>
                            <TranslateTransform x:Name="Orb1Trans" X="0" Y="0"/>
                        </Ellipse.RenderTransform>
                    </Ellipse>

                    <Ellipse Width="210" Height="155" Canvas.Left="195" Canvas.Top="-58">
                        <Ellipse.Fill>
                            <RadialGradientBrush>
                                <GradientStop x:Name="Orb2Stop" Color="#6214C8B2" Offset="0.0"/>
                                <GradientStop Color="#00000000" Offset="1.0"/>
                            </RadialGradientBrush>
                        </Ellipse.Fill>
                        <Ellipse.RenderTransform>
                            <TranslateTransform x:Name="Orb2Trans" X="0" Y="0"/>
                        </Ellipse.RenderTransform>
                    </Ellipse>

                    <Ellipse Width="240" Height="175" Canvas.Left="76" Canvas.Top="118">
                        <Ellipse.Fill>
                            <RadialGradientBrush>
                                <GradientStop x:Name="Orb3Stop" Color="#68705CFF" Offset="0.0"/>
                                <GradientStop Color="#00000000" Offset="1.0"/>
                            </RadialGradientBrush>
                        </Ellipse.Fill>
                        <Ellipse.RenderTransform>
                            <TranslateTransform x:Name="Orb3Trans" X="0" Y="0"/>
                        </Ellipse.RenderTransform>
                    </Ellipse>
                </Canvas>

                <!-- Layer 2b: Convex liquid-glass top dome specular reflection -->
                <Rectangle VerticalAlignment="Top" Height="64" IsHitTestVisible="False">
                    <Rectangle.Fill>
                        <LinearGradientBrush StartPoint="0.5,0" EndPoint="0.5,1">
                            <GradientStop x:Name="DomeStop0" Color="#2EFFFFFF" Offset="0.0"/>
                            <GradientStop x:Name="DomeStop1" Color="#10FFFFFF" Offset="0.36"/>
                            <GradientStop x:Name="DomeStop2" Color="#00FFFFFF" Offset="1.0"/>
                        </LinearGradientBrush>
                    </Rectangle.Fill>
                </Rectangle>

                <!-- Layer 2c: Adaptive radial liquid refraction tint (tracks usage status) -->
                <Rectangle x:Name="AmbientGlowRect"
                           Height="128"
                           VerticalAlignment="Top"
                           Opacity="0.28"
                           IsHitTestVisible="False">
                    <Rectangle.Fill>
                        <RadialGradientBrush Center="0.5,-0.15" GradientOrigin="0.5,-0.15" RadiusX="0.72" RadiusY="0.95">
                            <GradientStop x:Name="GlowStopCore" Color="#CC47A3FF" Offset="0.0"/>
                            <GradientStop x:Name="GlowStopMid" Color="#3A38BDF8" Offset="0.52"/>
                            <GradientStop Color="#00000000" Offset="1.0"/>
                        </RadialGradientBrush>
                    </Rectangle.Fill>
                </Rectangle>

                <!-- Layer 2d: Cursor-following specular refraction sheen (AVTrace cursor light) -->
                <Rectangle x:Name="CursorSheenRect"
                           Opacity="0"
                           IsHitTestVisible="False">
                    <Rectangle.Fill>
                        <RadialGradientBrush x:Name="CursorSheenBrush"
                                             Center="0.5,0.5"
                                             GradientOrigin="0.5,0.5"
                                             RadiusX="0.45"
                                             RadiusY="0.65">
                            <GradientStop x:Name="SheenStop0" Color="#3EFFFFFF" Offset="0.0"/>
                            <GradientStop x:Name="SheenStop1" Color="#1E7DD3FC" Offset="0.38"/>
                            <GradientStop Color="#00FFFFFF" Offset="1.0"/>
                        </RadialGradientBrush>
                    </Rectangle.Fill>
                </Rectangle>

                <!-- Layer 2e: Top iridescent hairline reflection (AVTrace .glass-panel::after) -->
                <Rectangle x:Name="TopIridescentLine"
                           Height="1.6"
                           VerticalAlignment="Top"
                           Margin="20,0.8,20,0"
                           Opacity="0.86"
                           RenderTransformOrigin="0.5,0.5"
                           IsHitTestVisible="False">
                    <Rectangle.RenderTransform>
                        <ScaleTransform x:Name="TopLineScale" ScaleX="1.0" ScaleY="1.0"/>
                    </Rectangle.RenderTransform>
                    <Rectangle.Fill>
                        <LinearGradientBrush StartPoint="0,0.5" EndPoint="1,0.5">
                            <GradientStop x:Name="TopLineStop0" Color="#00FFFFFF" Offset="0.0"/>
                            <GradientStop x:Name="TopLineStop1" Color="#EEFFFFFF" Offset="0.24"/>
                            <GradientStop x:Name="TopLineStop2" Color="#D660C6FF" Offset="0.44"/>
                            <GradientStop x:Name="TopLineStop3" Color="#C0C4B5FD" Offset="0.58"/>
                            <GradientStop x:Name="TopLineStop4" Color="#EEFFFFFF" Offset="0.78"/>
                            <GradientStop x:Name="TopLineStop5" Color="#00FFFFFF" Offset="1.0"/>
                        </LinearGradientBrush>
                    </Rectangle.Fill>
                </Rectangle>

                <!-- Layer 2f: Left crisp glass thickness highlight + bottom caustic bounce -->
                <Rectangle x:Name="LeftSheenLine"
                           Width="1"
                           HorizontalAlignment="Left"
                           Margin="1,18,0,18"
                           Fill="#34FFFFFF"
                           IsHitTestVisible="False"/>

                <Rectangle Height="1.1"
                           VerticalAlignment="Bottom"
                           Margin="26,0,26,1"
                           IsHitTestVisible="False">
                    <Rectangle.Fill>
                        <LinearGradientBrush StartPoint="0,0.5" EndPoint="1,0.5">
                            <GradientStop x:Name="BotLineStop0" Color="#00FFFFFF" Offset="0.0"/>
                            <GradientStop x:Name="BotLineStop1" Color="#5638BDF8" Offset="0.5"/>
                            <GradientStop x:Name="BotLineStop2" Color="#00FFFFFF" Offset="1.0"/>
                        </LinearGradientBrush>
                    </Rectangle.Fill>
                </Rectangle>

                <!-- ==================== 1. COMPACT LIQUID GLASS PILL (216x36) ==================== -->
                <Grid x:Name="CompactPanel"
                      Height="36"
                      VerticalAlignment="Center"
                      Margin="9,0,9,0"
                      RenderTransformOrigin="0.5,0.5">
                    <Grid.RenderTransform>
                        <ScaleTransform x:Name="CompactScale" ScaleX="1" ScaleY="1"/>
                    </Grid.RenderTransform>
                    <Grid.ColumnDefinitions>
                        <ColumnDefinition Width="Auto"/>
                        <ColumnDefinition Width="*"/>
                        <ColumnDefinition Width="Auto"/>
                        <ColumnDefinition Width="Auto"/>
                    </Grid.ColumnDefinitions>

                    <!-- Mini glowing ring + status dot + activity ripple -->
                    <Grid Width="22" Height="22" VerticalAlignment="Center" Margin="0,0,7,0">
                        <Ellipse Width="19" Height="19" Stroke="{DynamicResource GlassRingTrackBrush}" StrokeThickness="2.1"/>
                        <Path x:Name="MiniRingArc" StrokeThickness="2.1"
                              StrokeStartLineCap="Round" StrokeEndLineCap="Round"
                              RenderTransformOrigin="0.5,0.5">
                            <Path.Stroke>
                                <LinearGradientBrush StartPoint="0,0" EndPoint="1,1">
                                    <GradientStop x:Name="MiniArcStop1" Color="#A5F3FC" Offset="0.0"/>
                                    <GradientStop x:Name="MiniArcStop2" Color="#38BDF8" Offset="1.0"/>
                                </LinearGradientBrush>
                            </Path.Stroke>
                            <Path.RenderTransform>
                                <RotateTransform x:Name="MiniRingRotate" Angle="0"/>
                            </Path.RenderTransform>
                        </Path>
                        <Ellipse x:Name="CompactRipple" Width="12" Height="12"
                                 Stroke="#34D399" StrokeThickness="1.5" Fill="Transparent"
                                 Opacity="0" RenderTransformOrigin="0.5,0.5">
                            <Ellipse.RenderTransform>
                                <ScaleTransform x:Name="CompactRippleScale" ScaleX="0.7" ScaleY="0.7"/>
                            </Ellipse.RenderTransform>
                        </Ellipse>
                        <Ellipse x:Name="CompactDotGlow" Width="10" Height="10" Fill="#5534D399"/>
                        <Ellipse x:Name="CompactDot" Width="5.8" Height="5.8" Fill="#34D399"/>
                    </Grid>

                    <!-- Crisp Apple-style numeral + softer unit -->
                    <TextBlock Grid.Column="1"
                               VerticalAlignment="Center"
                               TextTrimming="CharacterEllipsis"
                               Margin="0,0,5,0">
                        <TextBlock.Effect>
                            <DropShadowEffect x:Name="CompactTextShadow" BlurRadius="5" ShadowDepth="1" Direction="270" Color="Black" Opacity="0.42"/>
                        </TextBlock.Effect>
                        <Run x:Name="CompactNumRun" Text="连接中…" Foreground="{DynamicResource GlassTextPrimary}"
                             FontFamily="{StaticResource NumFont}" FontSize="14" FontWeight="SemiBold"/>
                        <Run x:Name="CompactUnitRun" Text="" Foreground="{DynamicResource GlassTextSecondary}"
                             FontFamily="{StaticResource UiFont}" FontSize="10.5" FontWeight="Medium"/>
                    </TextBlock>

                    <!-- Inner frosted chip percent badge -->
                    <Border x:Name="CompactBadgeBorder"
                            Grid.Column="2"
                            CornerRadius="10"
                            Background="#2C38BDF8"
                            BorderBrush="#4EBAE6FD"
                            BorderThickness="0.9"
                            Padding="8,1.2"
                            MinWidth="44"
                            VerticalAlignment="Center">
                        <TextBlock x:Name="CompactBadgeText"
                                   Text="同步中"
                                   Foreground="#E0F2FE"
                                   FontFamily="{StaticResource NumFont}"
                                   FontSize="11"
                                   FontWeight="SemiBold"
                                   HorizontalAlignment="Center"
                                   VerticalAlignment="Center"/>
                    </Border>

                    <!-- Live Activity delta pulse glass badge -->
                    <Border x:Name="PulseBadgeBorder"
                            Grid.Column="3"
                            CornerRadius="10"
                            Background="#3634D399"
                            BorderBrush="#7034D399"
                            BorderThickness="0.9"
                            Padding="7.5,1.2"
                            Margin="5,0,0,0"
                            VerticalAlignment="Center"
                            Visibility="Collapsed"
                            Opacity="0"
                            RenderTransformOrigin="0.5,0.5">
                        <Border.RenderTransform>
                            <ScaleTransform x:Name="PulseBadgeScale" ScaleX="0.8" ScaleY="0.8"/>
                        </Border.RenderTransform>
                        <TextBlock x:Name="PulseBadgeText"
                                   Text="+0"
                                   Foreground="#BBF7D0"
                                   FontFamily="{StaticResource NumFont}"
                                   FontSize="11"
                                   FontWeight="SemiBold"
                                   VerticalAlignment="Center"/>
                    </Border>
                </Grid>

                <!-- ==================== 2. EXPANDED LIQUID GLASS CARD (384x278) ==================== -->
                <Grid x:Name="ExpandedPanel"
                      Width="384"
                      HorizontalAlignment="Center"
                      VerticalAlignment="Top"
                      Opacity="0"
                      IsHitTestVisible="False"
                      RenderTransformOrigin="0.5,0.16">
                    <Grid.RenderTransform>
                        <TransformGroup>
                            <ScaleTransform x:Name="ExpandedScale" ScaleX="0.92" ScaleY="0.92"/>
                            <TranslateTransform x:Name="ExpandedTranslate" Y="-6"/>
                        </TransformGroup>
                    </Grid.RenderTransform>

                    <StackPanel Margin="20,15,20,14">
                        <!-- Header: Brand + AVTrace Floating Liquid Glass Control Capsule -->
                        <Grid Height="28">
                            <Grid.ColumnDefinitions>
                                <ColumnDefinition Width="*"/>
                                <ColumnDefinition Width="Auto"/>
                            </Grid.ColumnDefinitions>

                            <StackPanel Orientation="Horizontal" VerticalAlignment="Center">
                                <Grid Width="15" Height="15" Margin="0,0,7,0">
                                    <Ellipse x:Name="HeaderRipple" Width="13" Height="13"
                                             Stroke="#34D399" StrokeThickness="1.4" Fill="Transparent"
                                             Opacity="0" RenderTransformOrigin="0.5,0.5">
                                        <Ellipse.RenderTransform>
                                            <ScaleTransform x:Name="HeaderRippleScale" ScaleX="0.6" ScaleY="0.6"/>
                                        </Ellipse.RenderTransform>
                                    </Ellipse>
                                    <Ellipse x:Name="HeaderDotGlow" Width="13" Height="13" Fill="#5534D399"/>
                                    <Ellipse x:Name="HeaderDot" Width="7" Height="7" Fill="#34D399"/>
                                </Grid>
                                <TextBlock VerticalAlignment="Center" TextTrimming="CharacterEllipsis" MaxWidth="154">
                                    <TextBlock.Effect>
                                        <DropShadowEffect x:Name="HeaderTextShadow" BlurRadius="5" ShadowDepth="1" Direction="270" Color="Black" Opacity="0.42"/>
                                    </TextBlock.Effect>
                                    <Run Text="AIMS" Foreground="{DynamicResource GlassTextPrimary}" FontFamily="{StaticResource NumFont}" FontSize="13.5" FontWeight="Bold"/>
                                    <Run x:Name="HeaderSubRun" Text="  今日用量" Foreground="{DynamicResource GlassTextSecondary}" FontFamily="{StaticResource UiFont}" FontSize="12" FontWeight="Medium"/>
                                </TextBlock>
                            </StackPanel>

                            <!-- Floating liquid-glass control capsule (refresh, keys, theme, pin, settings, close) -->
                            <Border x:Name="ControlCapsule"
                                    Grid.Column="1"
                                    CornerRadius="14"
                                    Background="{DynamicResource GlassPillFill}"
                                    BorderBrush="{DynamicResource GlassPillBorder}"
                                    BorderThickness="1"
                                    Padding="3,1"
                                    VerticalAlignment="Center">
                                <StackPanel Orientation="Horizontal">
                                    <Button x:Name="BtnRefresh" Style="{StaticResource IconBtn}" ToolTip="刷新今日用量">
                                        <Grid Width="13" Height="13" RenderTransformOrigin="0.5,0.5">
                                            <Grid.RenderTransform>
                                                <RotateTransform x:Name="RefreshIconRotate" Angle="0"/>
                                            </Grid.RenderTransform>
                                            <Path Data="M 10.9,4.3 A 4.8,4.8 0 1 0 11.2,7.8"
                                                  Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"
                                                  StrokeThickness="1.6" StrokeStartLineCap="Round" StrokeEndLineCap="Round"/>
                                            <Polygon Points="11.6,1.8 11.7,5.3 8.2,4.7"
                                                     Fill="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"/>
                                        </Grid>
                                    </Button>

                                    <Button x:Name="BtnKeys" Style="{StaticResource IconBtn}" ToolTip="API 配置与密钥管理">
                                        <Canvas Width="13" Height="13">
                                            <Ellipse Width="5.2" Height="5.2" Canvas.Left="1.4" Canvas.Top="1.4"
                                                     Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"
                                                     StrokeThickness="1.45"/>
                                            <Path Data="M 5.8,5.8 L 11.4,11.4 M 9.0,9.0 L 10.5,7.5 M 10.5,10.5 L 11.8,9.2"
                                                  Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"
                                                  StrokeThickness="1.45" StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round"/>
                                        </Canvas>
                                    </Button>

                                    <Button x:Name="BtnThemeToggle" Style="{StaticResource IconBtn}">
                                        <Grid Width="13.5" Height="13.5" RenderTransformOrigin="0.5,0.5">
                                            <Grid.RenderTransform>
                                                <TransformGroup>
                                                    <ScaleTransform x:Name="ThemeIconScale" ScaleX="1" ScaleY="1"/>
                                                    <RotateTransform x:Name="ThemeIconRotate" Angle="0"/>
                                                </TransformGroup>
                                            </Grid.RenderTransform>
                                            <!-- Sun icon (solid radiant core, distinct from hollow gear) -->
                                            <Canvas x:Name="IconThemeSun" Width="13.5" Height="13.5">
                                                <Ellipse Width="5.0" Height="5.0" Canvas.Left="4.25" Canvas.Top="4.25"
                                                         Fill="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"/>
                                                <Path Data="M 6.75,1.1 L 6.75,2.5 M 6.75,11.0 L 6.75,12.4 M 1.1,6.75 L 2.5,6.75 M 11.0,6.75 L 12.4,6.75 M 2.75,2.75 L 3.75,3.75 M 9.75,9.75 L 10.75,10.75 M 10.75,2.75 L 9.75,3.75 M 3.75,9.75 L 2.75,10.75"
                                                      Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"
                                                      StrokeThickness="1.35" StrokeStartLineCap="Round"/>
                                            </Canvas>
                                            <!-- Moon icon (shown in light theme to switch to dark ocean crystal) -->
                                            <Path x:Name="IconThemeMoon"
                                                  Visibility="Collapsed"
                                                  Data="M 11.3,7.9 A 5.0,5.0 0 1 1 5.6,2.2 A 4.0,4.0 0 0 0 11.3,7.9 Z"
                                                  Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"
                                                  StrokeThickness="1.45" StrokeLineJoin="Round" StrokeStartLineCap="Round"/>
                                        </Grid>
                                    </Button>

                                    <Button x:Name="BtnPin" Style="{StaticResource IconBtn}">
                                        <Grid Width="13" Height="13">
                                            <Path x:Name="PinIconPath"
                                                  Data="M 3.9,2.1 L 9.1,2.1 M 4.6,2.3 L 8.4,2.3 L 8.9,6.3 L 10.6,8.0 L 2.4,8.0 L 4.1,6.3 Z M 6.5,8.0 L 6.5,11.9"
                                                  Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"
                                                  StrokeThickness="1.45" StrokeLineJoin="Round" StrokeStartLineCap="Round" StrokeEndLineCap="Round"/>
                                        </Grid>
                                    </Button>

                                    <Button x:Name="BtnSettings" Style="{StaticResource IconBtn}" ToolTip="设置：外观、置顶和自启">
                                        <Grid Width="13" Height="13">
                                            <Path Data="M 6.5,4.2 A 2.3,2.3 0 1 0 6.5,8.8 A 2.3,2.3 0 1 0 6.5,4.2 M 6.5,1.3 L 6.5,2.7 M 6.5,10.3 L 6.5,11.7 M 1.3,6.5 L 2.7,6.5 M 10.3,6.5 L 11.7,6.5 M 2.8,2.8 L 3.8,3.8 M 9.2,9.2 L 10.2,10.2 M 10.2,2.8 L 9.2,3.8 M 3.8,9.2 L 2.8,10.2"
                                                  Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"
                                                  StrokeThickness="1.45" StrokeStartLineCap="Round"/>
                                        </Grid>
                                    </Button>

                                    <Button x:Name="BtnClose" Style="{StaticResource CloseIconBtn}" ToolTip="退出灵动岛">
                                        <Path Data="M 2.8,2.8 L 10.2,10.2 M 10.2,2.8 L 2.8,10.2"
                                              Width="13" Height="13"
                                              Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"
                                              StrokeThickness="1.5" StrokeStartLineCap="Round"/>
                                    </Button>
                                </StackPanel>
                            </Border>
                        </Grid>

                        <!-- Data state body -->
                        <StackPanel x:Name="DataBody" Margin="0,9,0,0">
                            <Grid Height="68">
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="Auto"/>
                                </Grid.ColumnDefinitions>

                                <StackPanel VerticalAlignment="Center" Margin="0,0,10,0">
                                    <Button x:Name="BtnHeroCopy" Style="{StaticResource HeroCopyBtn}" Margin="-3,0,0,0">
                                        <TextBlock TextTrimming="CharacterEllipsis"
                                                   TextOptions.TextFormattingMode="Ideal">
                                            <TextBlock.Effect>
                                                <DropShadowEffect x:Name="HeroTextShadow" BlurRadius="6" ShadowDepth="1" Direction="270" Color="Black" Opacity="0.42"/>
                                            </TextBlock.Effect>
                                            <Run x:Name="HeroNumRun" Text="0" Foreground="{DynamicResource GlassTextPrimary}"
                                                 FontFamily="{StaticResource NumFont}" FontSize="34" FontWeight="SemiBold"/>
                                            <Run x:Name="HeroUnitRun" Text="" Foreground="{DynamicResource GlassTextSecondary}"
                                                 FontFamily="{StaticResource UiFont}" FontSize="14.5" FontWeight="SemiBold"/>
                                        </TextBlock>
                                    </Button>
                                    <TextBlock x:Name="HeroSubLineText"
                                               Text="精确 0 · 平台全渠道账本"
                                               Foreground="{DynamicResource GlassTextSecondary}"
                                               FontFamily="{StaticResource NumFont}"
                                               FontSize="11.5"
                                               Margin="0,3,0,0"
                                               TextTrimming="CharacterEllipsis"/>
                                </StackPanel>

                                <!-- Glowing gradient circular ring gauge -->
                                <Grid Grid.Column="1" Width="66" Height="66" VerticalAlignment="Center">
                                    <Ellipse Width="62" Height="62" Stroke="{DynamicResource GlassRingTrackBrush}" StrokeThickness="5.5"/>
                                    <Path x:Name="BigRingArc" StrokeThickness="5.5"
                                          StrokeStartLineCap="Round" StrokeEndLineCap="Round">
                                        <Path.Stroke>
                                            <LinearGradientBrush StartPoint="0,0" EndPoint="1,1">
                                                <GradientStop x:Name="BigArcStop1" Color="#A5F3FC" Offset="0.0"/>
                                                <GradientStop x:Name="BigArcStop2" Color="#38BDF8" Offset="0.5"/>
                                                <GradientStop x:Name="BigArcStop3" Color="#0A84FF" Offset="1.0"/>
                                            </LinearGradientBrush>
                                        </Path.Stroke>
                                        <Path.Effect>
                                            <DropShadowEffect x:Name="BigRingGlow" BlurRadius="12" ShadowDepth="0" Color="#38BDF8" Opacity="0.56"/>
                                        </Path.Effect>
                                    </Path>
                                    <TextBlock x:Name="BigRingText"
                                               Text="0%"
                                               Foreground="{DynamicResource GlassTextPrimary}"
                                               FontFamily="{StaticResource NumFont}"
                                               FontSize="13"
                                               FontWeight="Bold"
                                               HorizontalAlignment="Center"
                                               VerticalAlignment="Center">
                                        <TextBlock.Effect>
                                            <DropShadowEffect x:Name="RingTextShadow" BlurRadius="5" ShadowDepth="1" Direction="270" Color="Black" Opacity="0.40"/>
                                        </TextBlock.Effect>
                                    </TextBlock>
                                </Grid>
                            </Grid>

                            <!-- Real-time today Input / Output Token breakdown bar -->
                            <Border x:Name="IoSplitBorder"
                                    Style="{StaticResource MetricWellBorder}"
                                    CornerRadius="12"
                                    Padding="11,6.5"
                                    Margin="0,8,0,0">
                                <StackPanel>
                                    <Grid>
                                        <Grid.ColumnDefinitions>
                                            <ColumnDefinition Width="*"/>
                                            <ColumnDefinition Width="Auto"/>
                                            <ColumnDefinition Width="*"/>
                                        </Grid.ColumnDefinitions>

                                        <StackPanel Grid.Column="0" Orientation="Horizontal" VerticalAlignment="Center">
                                            <Ellipse Width="6" Height="6" Fill="{DynamicResource GlassIoInDot}" VerticalAlignment="Center" Margin="0,0,5,0"/>
                                            <TextBlock Text="输入 " Foreground="{DynamicResource GlassTextMuted}"
                                                       FontFamily="{StaticResource UiFont}" FontSize="10.8" FontWeight="SemiBold" VerticalAlignment="Center"/>
                                            <TextBlock VerticalAlignment="Center" TextTrimming="CharacterEllipsis">
                                                <Run x:Name="IoInputNum" Text="—" Foreground="{DynamicResource GlassTextPrimary}"
                                                     FontFamily="{StaticResource NumFont}" FontSize="12.5" FontWeight="SemiBold"/>
                                                <Run x:Name="IoInputUnit" Text="" Foreground="{DynamicResource GlassTextSecondary}"
                                                     FontFamily="{StaticResource UiFont}" FontSize="10" FontWeight="Medium"/>
                                            </TextBlock>
                                        </StackPanel>

                                        <Border Grid.Column="1" Width="1" Height="13" Background="{DynamicResource GlassDividerBrush}" Margin="8,0"/>

                                        <StackPanel Grid.Column="2" Orientation="Horizontal" VerticalAlignment="Center" HorizontalAlignment="Right">
                                            <Ellipse Width="6" Height="6" Fill="{DynamicResource GlassIoOutDot}" VerticalAlignment="Center" Margin="0,0,5,0"/>
                                            <TextBlock Text="输出 " Foreground="{DynamicResource GlassTextMuted}"
                                                       FontFamily="{StaticResource UiFont}" FontSize="10.8" FontWeight="SemiBold" VerticalAlignment="Center"/>
                                            <TextBlock VerticalAlignment="Center" TextTrimming="CharacterEllipsis">
                                                <Run x:Name="IoOutputNum" Text="—" Foreground="{DynamicResource GlassTextPrimary}"
                                                     FontFamily="{StaticResource NumFont}" FontSize="12.5" FontWeight="SemiBold"/>
                                                <Run x:Name="IoOutputUnit" Text="" Foreground="{DynamicResource GlassTextSecondary}"
                                                     FontFamily="{StaticResource UiFont}" FontSize="10" FontWeight="Medium"/>
                                            </TextBlock>
                                        </StackPanel>
                                    </Grid>

                                    <Grid Height="3" Margin="0,5,0,0">
                                        <Border CornerRadius="1.5" Background="{DynamicResource GlassRingTrackBrush}"/>
                                        <Grid>
                                            <Grid.ColumnDefinitions>
                                                <ColumnDefinition x:Name="IoInBarCol" Width="0*"/>
                                                <ColumnDefinition x:Name="IoOutBarCol" Width="0*"/>
                                                <ColumnDefinition x:Name="IoEmptyBarCol" Width="1*"/>
                                            </Grid.ColumnDefinitions>
                                            <Border Grid.Column="0" CornerRadius="1.5,0,0,1.5" Background="{DynamicResource GlassIoInDot}"/>
                                            <Border Grid.Column="1" CornerRadius="0,1.5,1.5,0" Background="{DynamicResource GlassIoOutDot}"/>
                                        </Grid>
                                    </Grid>
                                </StackPanel>
                            </Border>

                            <!-- AVTrace-inspired 3 independent liquid-glass metric wells -->
                            <Grid Margin="0,8,0,0">
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="7"/>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="7"/>
                                    <ColumnDefinition Width="*"/>
                                </Grid.ColumnDefinitions>

                                <Border x:Name="MetricWell1" Grid.Column="0" Style="{StaticResource MetricWellBorder}">
                                    <StackPanel HorizontalAlignment="Center" VerticalAlignment="Center">
                                        <TextBlock Text="今日请求" Foreground="{DynamicResource GlassTextMuted}"
                                                   FontFamily="{StaticResource UiFont}" FontSize="10.8" FontWeight="SemiBold" HorizontalAlignment="Center"/>
                                        <TextBlock HorizontalAlignment="Center" Margin="0,2.5,0,0">
                                            <Run x:Name="MetricReqNum" Text="0" Foreground="{DynamicResource GlassTextPrimary}"
                                                 FontFamily="{StaticResource NumFont}" FontSize="15.5" FontWeight="SemiBold"/>
                                            <Run Text=" 次" Foreground="{DynamicResource GlassTextSecondary}"
                                                 FontFamily="{StaticResource UiFont}" FontSize="10.5" FontWeight="Medium"/>
                                        </TextBlock>
                                    </StackPanel>
                                </Border>

                                <Border x:Name="MetricWell2" Grid.Column="2" Style="{StaticResource MetricWellBorder}">
                                    <StackPanel HorizontalAlignment="Center" VerticalAlignment="Center">
                                        <TextBlock Text="每日上限" Foreground="{DynamicResource GlassTextMuted}"
                                                   FontFamily="{StaticResource UiFont}" FontSize="10.8" FontWeight="SemiBold" HorizontalAlignment="Center"/>
                                        <TextBlock HorizontalAlignment="Center" Margin="0,2.5,0,0">
                                            <Run x:Name="MetricLimitNum" Text="—" Foreground="{DynamicResource GlassTextPrimary}"
                                                 FontFamily="{StaticResource NumFont}" FontSize="15.5" FontWeight="SemiBold"/>
                                            <Run x:Name="MetricLimitUnit" Text="" Foreground="{DynamicResource GlassTextSecondary}"
                                                 FontFamily="{StaticResource UiFont}" FontSize="10.5" FontWeight="Medium"/>
                                        </TextBlock>
                                    </StackPanel>
                                </Border>

                                <Border x:Name="MetricWell3" Grid.Column="4" Style="{StaticResource MetricWellBorder}">
                                    <StackPanel HorizontalAlignment="Center" VerticalAlignment="Center">
                                        <TextBlock x:Name="MetricThirdLabel" Text="本月累计" Foreground="{DynamicResource GlassTextMuted}"
                                                   FontFamily="{StaticResource UiFont}" FontSize="10.8" FontWeight="SemiBold" HorizontalAlignment="Center"/>
                                        <TextBlock HorizontalAlignment="Center" Margin="0,2.5,0,0">
                                            <Run x:Name="MetricThirdNum" Text="—" Foreground="{DynamicResource GlassTextPrimary}"
                                                 FontFamily="{StaticResource NumFont}" FontSize="15.5" FontWeight="SemiBold"/>
                                            <Run x:Name="MetricThirdUnit" Text="" Foreground="{DynamicResource GlassTextSecondary}"
                                                 FontFamily="{StaticResource UiFont}" FontSize="10.5" FontWeight="Medium"/>
                                        </TextBlock>
                                    </StackPanel>
                                </Border>
                            </Grid>
                        </StackPanel>

                        <!-- Empty / Login-required state body -->
                        <Border x:Name="EmptyBody"
                                Visibility="Collapsed"
                                CornerRadius="16"
                                Background="{DynamicResource GlassWellFill}"
                                BorderBrush="{DynamicResource GlassWellBorder}"
                                BorderThickness="1"
                                Padding="15,13"
                                Margin="0,10,0,0">
                            <StackPanel>
                                <TextBlock x:Name="EmptyHeadline"
                                           Text="正在连接 AIMS 平台…"
                                           Foreground="{DynamicResource GlassTextPrimary}"
                                           FontFamily="{StaticResource UiFont}"
                                           FontSize="14.5"
                                           FontWeight="Bold"/>
                                <TextBlock x:Name="EmptyDetail"
                                           Text="已保存登录态会自动恢复，无需重复输入密码"
                                           Foreground="{DynamicResource GlassTextSecondary}"
                                           FontFamily="{StaticResource UiFont}"
                                           FontSize="11.5"
                                           TextWrapping="Wrap"
                                           Margin="0,4,0,11"/>
                                <Button x:Name="BtnPrimaryAction"
                                        Content="打开平台登录窗口"
                                        Style="{StaticResource BlueGlassPillBtn}"
                                        Height="35"/>
                            </StackPanel>
                        </Border>

                        <!-- Minimal footer row -->
                        <Grid Margin="0,10,0,0" Height="24">
                            <Grid.ColumnDefinitions>
                                <ColumnDefinition Width="*"/>
                                <ColumnDefinition Width="Auto"/>
                            </Grid.ColumnDefinitions>
                            <TextBlock x:Name="FooterStatusText"
                                       Text="正在检查平台登录态…"
                                       Foreground="{DynamicResource GlassTextMuted}"
                                       FontFamily="{StaticResource UiFont}"
                                       FontSize="11.5"
                                       VerticalAlignment="Center"
                                       TextTrimming="CharacterEllipsis"
                                       Margin="0,0,8,0"/>
                            <Button x:Name="BtnFooterAction"
                                    Grid.Column="1"
                                    Content="立即同步"
                                    Style="{StaticResource LinkBtn}"
                                    VerticalAlignment="Center"/>
                        </Grid>
                    </StackPanel>
                </Grid>

                <!-- ==================== 3. AVTRACE-STYLE LIQUID GLASS SETTINGS (376x360) ==================== -->
                <Grid x:Name="SettingsPanel"
                      Width="376"
                      HorizontalAlignment="Center"
                      VerticalAlignment="Top"
                      Opacity="0"
                      IsHitTestVisible="False"
                      RenderTransformOrigin="0.5,0.16">
                    <Grid.RenderTransform>
                        <TransformGroup>
                            <ScaleTransform x:Name="SettingsScale" ScaleX="0.94" ScaleY="0.94"/>
                            <TranslateTransform x:Name="SettingsTranslate" Y="6"/>
                        </TransformGroup>
                    </Grid.RenderTransform>

                    <StackPanel Margin="20,15,20,14">
                        <!-- Top navigation bar -->
                        <Grid Height="26">
                            <Button x:Name="BtnSettingsBack"
                                    Style="{StaticResource LinkBtn}"
                                    HorizontalAlignment="Left"
                                    Padding="4,2">
                                <StackPanel Orientation="Horizontal">
                                    <Path Data="M 5.5,1 L 1,5.5 L 5.5,10" Width="7" Height="11"
                                          Stroke="{DynamicResource GlassLinkFg}" StrokeThickness="1.7"
                                          StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round"
                                          VerticalAlignment="Center" Margin="0,0,4,0"/>
                                    <TextBlock Text="返回" Foreground="{DynamicResource GlassLinkFg}"
                                               FontFamily="{StaticResource UiFont}" FontSize="12" FontWeight="SemiBold"/>
                                </StackPanel>
                            </Button>

                            <TextBlock Text="灵动岛设置"
                                       Foreground="{DynamicResource GlassTextPrimary}"
                                       FontFamily="{StaticResource UiFont}"
                                       FontSize="13.5"
                                       FontWeight="Bold"
                                       HorizontalAlignment="Center"
                                       VerticalAlignment="Center"/>

                            <TextBlock x:Name="SettingsStatusText"
                                       Text="● 已连接"
                                       Foreground="#34D399"
                                       FontFamily="{StaticResource UiFont}"
                                       FontSize="11.5"
                                       FontWeight="SemiBold"
                                       HorizontalAlignment="Right"
                                       VerticalAlignment="Center"/>
                        </Grid>

                        <!-- AVTrace segmented liquid-glass theme switcher -->
                        <Border CornerRadius="18"
                                Background="{DynamicResource GlassSegTrackFill}"
                                BorderBrush="{DynamicResource GlassWellBorder}"
                                BorderThickness="1"
                                Height="36"
                                Padding="3"
                                Margin="0,12,0,0">
                            <Grid x:Name="ThemeSegGrid">
                                <Border x:Name="ThemeSegThumb"
                                        Width="163"
                                        HorizontalAlignment="Left"
                                        CornerRadius="14"
                                        Background="{DynamicResource GlassSegThumbFill}"
                                        BorderBrush="{DynamicResource GlassSegThumbBorder}"
                                        BorderThickness="1"
                                        IsHitTestVisible="False">
                                    <Border.RenderTransform>
                                        <TranslateTransform x:Name="ThemeSegThumbX" X="0"/>
                                    </Border.RenderTransform>
                                    <Border.Effect>
                                        <DropShadowEffect BlurRadius="10" ShadowDepth="2" Direction="270" Color="#0F244A" Opacity="0.24"/>
                                    </Border.Effect>
                                </Border>
                                <Grid>
                                    <Grid.ColumnDefinitions>
                                        <ColumnDefinition Width="*"/>
                                        <ColumnDefinition Width="*"/>
                                    </Grid.ColumnDefinitions>
                                    <Button x:Name="BtnThemeDark" Grid.Column="0" Style="{StaticResource SegTabBtn}" Content="深色星海玻璃"/>
                                    <Button x:Name="BtnThemeLight" Grid.Column="1" Style="{StaticResource SegTabBtn}" Content="浅色冰晶玻璃"/>
                                </Grid>
                            </Grid>
                        </Border>

                        <!-- Floating glass toggle card -->
                        <Border CornerRadius="16"
                                Background="{DynamicResource GlassWellFill}"
                                BorderBrush="{DynamicResource GlassWellBorder}"
                                BorderThickness="1"
                                Margin="0,10,0,0"
                                Padding="4,2">
                            <StackPanel>
                                <Button x:Name="RowTopmost" Style="{StaticResource ToggleRowBtn}">
                                    <Grid>
                                        <StackPanel VerticalAlignment="Center" Margin="0,0,52,0">
                                            <TextBlock Text="始终置顶" Foreground="{DynamicResource GlassTextPrimary}"
                                                       FontFamily="{StaticResource UiFont}" FontSize="12.5" FontWeight="SemiBold"/>
                                            <TextBlock Text="悬浮在其他应用窗口上方" Foreground="{DynamicResource GlassTextMuted}"
                                                       FontFamily="{StaticResource UiFont}" FontSize="11" Margin="0,1.5,0,0"/>
                                        </StackPanel>
                                        <Border x:Name="ToggleTopmostTrack" Width="42" Height="23" CornerRadius="11.5"
                                                Background="#E034D399" BorderBrush="{DynamicResource GlassToggleBorderBrush}" BorderThickness="0.8"
                                                HorizontalAlignment="Right" VerticalAlignment="Center">
                                            <Ellipse Width="19" Height="19" Fill="#FFFFFF"
                                                     HorizontalAlignment="Left" VerticalAlignment="Center" Margin="1.5,0,0,0">
                                                <Ellipse.RenderTransform>
                                                    <TranslateTransform x:Name="ToggleTopmostX" X="19"/>
                                                </Ellipse.RenderTransform>
                                            </Ellipse>
                                        </Border>
                                    </Grid>
                                </Button>

                                <Border Height="1" Background="{DynamicResource GlassDividerBrush}" Margin="12,0"/>

                                <Button x:Name="RowSnap" Style="{StaticResource ToggleRowBtn}">
                                    <Grid>
                                        <StackPanel VerticalAlignment="Center" Margin="0,0,52,0">
                                            <TextBlock Text="贴顶自动吸附" Foreground="{DynamicResource GlassTextPrimary}"
                                                       FontFamily="{StaticResource UiFont}" FontSize="12.5" FontWeight="SemiBold"/>
                                            <TextBlock Text="拖近屏幕顶部松手自动居中吸附" Foreground="{DynamicResource GlassTextMuted}"
                                                       FontFamily="{StaticResource UiFont}" FontSize="11" Margin="0,1.5,0,0"/>
                                        </StackPanel>
                                        <Border x:Name="ToggleSnapTrack" Width="42" Height="23" CornerRadius="11.5"
                                                Background="#E034D399" BorderBrush="{DynamicResource GlassToggleBorderBrush}" BorderThickness="0.8"
                                                HorizontalAlignment="Right" VerticalAlignment="Center">
                                            <Ellipse Width="19" Height="19" Fill="#FFFFFF"
                                                     HorizontalAlignment="Left" VerticalAlignment="Center" Margin="1.5,0,0,0">
                                                <Ellipse.RenderTransform>
                                                    <TranslateTransform x:Name="ToggleSnapX" X="19"/>
                                                </Ellipse.RenderTransform>
                                            </Ellipse>
                                        </Border>
                                    </Grid>
                                </Button>

                                <Border Height="1" Background="{DynamicResource GlassDividerBrush}" Margin="12,0"/>

                                <Button x:Name="RowAutostart" Style="{StaticResource ToggleRowBtn}">
                                    <Grid>
                                        <StackPanel VerticalAlignment="Center" Margin="0,0,52,0">
                                            <TextBlock Text="开机自动启动" Foreground="{DynamicResource GlassTextPrimary}"
                                                       FontFamily="{StaticResource UiFont}" FontSize="12.5" FontWeight="SemiBold"/>
                                            <TextBlock Text="登录 Windows 后自动启动灵动岛" Foreground="{DynamicResource GlassTextMuted}"
                                                       FontFamily="{StaticResource UiFont}" FontSize="11" Margin="0,1.5,0,0"/>
                                        </StackPanel>
                                        <Border x:Name="ToggleAutostartTrack" Width="42" Height="23" CornerRadius="11.5"
                                                Background="#34FFFFFF" BorderBrush="{DynamicResource GlassToggleBorderBrush}" BorderThickness="0.8"
                                                HorizontalAlignment="Right" VerticalAlignment="Center">
                                            <Ellipse Width="19" Height="19" Fill="#FFFFFF"
                                                     HorizontalAlignment="Left" VerticalAlignment="Center" Margin="1.5,0,0,0">
                                                <Ellipse.RenderTransform>
                                                    <TranslateTransform x:Name="ToggleAutostartX" X="0"/>
                                                </Ellipse.RenderTransform>
                                            </Ellipse>
                                        </Border>
                                    </Grid>
                                </Button>
                            </StackPanel>
                        </Border>

                        <!-- Liquid glass action buttons -->
                        <Grid Margin="0,10,0,0">
                            <Grid.ColumnDefinitions>
                                <ColumnDefinition Width="*"/>
                                <ColumnDefinition Width="10"/>
                                <ColumnDefinition Width="*"/>
                            </Grid.ColumnDefinitions>
                            <Button x:Name="BtnRelogin" Grid.Column="0" Content="重新登录平台" Style="{StaticResource TintGlassPillBtn}"/>
                            <Button x:Name="BtnResetPos" Grid.Column="2" Content="归位顶部居中" Style="{StaticResource GlassPillBtn}"/>
                        </Grid>

                        <!-- Bottom row -->
                        <Grid Margin="0,10,0,0" Height="24">
                            <Grid.ColumnDefinitions>
                                <ColumnDefinition Width="*"/>
                                <ColumnDefinition Width="Auto"/>
                            </Grid.ColumnDefinitions>
                            <TextBlock x:Name="SettingsNoticeText"
                                       Text="平台：AIMS"
                                       Foreground="{DynamicResource GlassTextMuted}"
                                       FontFamily="{StaticResource UiFont}"
                                       FontSize="11.5"
                                       VerticalAlignment="Center"
                                       TextTrimming="CharacterEllipsis"
                                       Margin="0,0,8,0"/>
                            <Button x:Name="BtnQuit" Grid.Column="1" Content="退出程序"
                                    Style="{StaticResource DangerLinkBtn}" VerticalAlignment="Center"/>
                        </Grid>
                    </StackPanel>
                </Grid>

                <!-- ==================== 4. LIQUID GLASS API KEYS PANEL (396x424) ==================== -->
                <Grid x:Name="KeysPanel"
                      Width="396"
                      Height="424"
                      HorizontalAlignment="Center"
                      VerticalAlignment="Top"
                      Opacity="0"
                      IsHitTestVisible="False"
                      RenderTransformOrigin="0.5,0.14">
                    <Grid.RenderTransform>
                        <TransformGroup>
                            <ScaleTransform x:Name="KeysScale" ScaleX="0.94" ScaleY="0.94"/>
                            <TranslateTransform x:Name="KeysTranslate" Y="6"/>
                        </TransformGroup>
                    </Grid.RenderTransform>

                    <Grid Margin="18,14,18,12">
                        <Grid.RowDefinitions>
                            <RowDefinition Height="26"/>
                            <RowDefinition Height="Auto"/>
                            <RowDefinition Height="Auto"/>
                            <RowDefinition Height="Auto"/>
                            <RowDefinition Height="*"/>
                            <RowDefinition Height="22"/>
                        </Grid.RowDefinitions>

                        <!-- Top navigation bar -->
                        <Grid Grid.Row="0">
                            <Button x:Name="BtnKeysBack"
                                    Style="{StaticResource LinkBtn}"
                                    HorizontalAlignment="Left"
                                    Padding="4,2">
                                <StackPanel Orientation="Horizontal">
                                    <Path Data="M 5.5,1 L 1,5.5 L 5.5,10" Width="7" Height="11"
                                          Stroke="{DynamicResource GlassLinkFg}" StrokeThickness="1.7"
                                          StrokeStartLineCap="Round" StrokeEndLineCap="Round" StrokeLineJoin="Round"
                                          VerticalAlignment="Center" Margin="0,0,4,0"/>
                                    <TextBlock Text="返回" Foreground="{DynamicResource GlassLinkFg}"
                                               FontFamily="{StaticResource UiFont}" FontSize="12" FontWeight="SemiBold"/>
                                </StackPanel>
                            </Button>

                            <TextBlock x:Name="KeysTitleText"
                                       Text="API 密钥"
                                       Foreground="{DynamicResource GlassTextPrimary}"
                                       FontFamily="{StaticResource UiFont}"
                                       FontSize="13.5"
                                       FontWeight="Bold"
                                       HorizontalAlignment="Center"
                                       VerticalAlignment="Center"/>

                            <StackPanel Orientation="Horizontal" HorizontalAlignment="Right" VerticalAlignment="Center">
                                <Button x:Name="BtnKeysRefresh" Style="{StaticResource IconBtn}" Margin="0,0,5,0" ToolTip="刷新 API 密钥列表">
                                    <Grid Width="13" Height="13" RenderTransformOrigin="0.5,0.5">
                                        <Grid.RenderTransform>
                                            <RotateTransform x:Name="KeysRefreshRotate" Angle="0"/>
                                        </Grid.RenderTransform>
                                        <Path Data="M 10.9,4.3 A 4.8,4.8 0 1 0 11.2,7.8"
                                              Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"
                                              StrokeThickness="1.6" StrokeStartLineCap="Round" StrokeEndLineCap="Round"/>
                                        <Polygon Points="11.6,1.8 11.7,5.3 8.2,4.7"
                                                 Fill="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"/>
                                    </Grid>
                                </Button>
                                <Button x:Name="BtnKeysToggleCreate"
                                        Content="+ 新建"
                                        Style="{StaticResource MiniBluePillBtn}"
                                        Padding="10,3.5"/>
                            </StackPanel>
                        </Grid>

                        <!-- OpenAI Base URL bar -->
                        <Border Grid.Row="1"
                                CornerRadius="12"
                                Background="{DynamicResource GlassWellFill}"
                                BorderBrush="{DynamicResource GlassWellBorder}"
                                BorderThickness="1"
                                Padding="10,6"
                                Margin="0,9,0,0">
                            <Grid>
                                <Grid.ColumnDefinitions>
                                    <ColumnDefinition Width="Auto"/>
                                    <ColumnDefinition Width="*"/>
                                    <ColumnDefinition Width="Auto"/>
                                </Grid.ColumnDefinitions>
                                <Border CornerRadius="6" Background="{DynamicResource GlassCodeBg}" Padding="6,2" VerticalAlignment="Center" Margin="0,0,7,0">
                                    <TextBlock Text="Base URL" Foreground="{DynamicResource GlassLinkFg}"
                                               FontFamily="{StaticResource NumFont}" FontSize="10.2" FontWeight="SemiBold"/>
                                </Border>
                                <TextBlock x:Name="KeysBaseUrlText"
                                           Grid.Column="1"
                                           Text="http://172.31.243.207/v1"
                                           Foreground="{DynamicResource GlassTextSecondary}"
                                           FontFamily="{StaticResource MonoFont}"
                                           FontSize="11"
                                           VerticalAlignment="Center"
                                           TextTrimming="CharacterEllipsis"
                                           Margin="0,0,6,0"/>
                                <Button x:Name="BtnCopyBaseUrl"
                                        Grid.Column="2"
                                        Content="复制"
                                        Style="{StaticResource MiniPillBtn}"
                                        Padding="8,2.5"/>
                            </Grid>
                        </Border>

                        <!-- Newly created API key highlight card (visible only right after creation) -->
                        <Border x:Name="CreatedKeyCard"
                                Grid.Row="2"
                                Visibility="Collapsed"
                                CornerRadius="13"
                                Background="{DynamicResource GlassSuccessBg}"
                                BorderBrush="{DynamicResource GlassSuccessBorder}"
                                BorderThickness="1"
                                Padding="10,8"
                                Margin="0,8,0,0">
                            <StackPanel>
                                <Grid>
                                    <TextBlock x:Name="CreatedKeyTitle"
                                               Text="✓ 密钥已创建（请立即复制保存）"
                                               Foreground="{DynamicResource GlassCopyOkFg}"
                                               FontFamily="{StaticResource UiFont}"
                                               FontSize="11.5"
                                               FontWeight="SemiBold"
                                               VerticalAlignment="Center"/>
                                    <Button x:Name="BtnDismissCreatedKey"
                                            ToolTip="关闭新密钥提示"
                                            Style="{StaticResource IconBtn}"
                                            Width="20" Height="20"
                                            HorizontalAlignment="Right">
                                        <Path Data="M 3,3 L 9,9 M 9,3 L 3,9" Width="12" Height="12"
                                              Stroke="{Binding Foreground, RelativeSource={RelativeSource AncestorType=Button}}"
                                              StrokeThickness="1.4" StrokeStartLineCap="Round"/>
                                    </Button>
                                </Grid>
                                <Grid Margin="0,6,0,0">
                                    <Grid.ColumnDefinitions>
                                        <ColumnDefinition Width="*"/>
                                        <ColumnDefinition Width="Auto"/>
                                    </Grid.ColumnDefinitions>
                                    <Border CornerRadius="8" Background="{DynamicResource GlassCodeBg}" Padding="8,4.5" Margin="0,0,7,0">
                                        <TextBlock x:Name="CreatedKeyValueText"
                                                   Text="••••••••"
                                                   Foreground="{DynamicResource GlassTextPrimary}"
                                                   FontFamily="{StaticResource MonoFont}"
                                                   FontSize="11"
                                                   TextTrimming="CharacterEllipsis"/>
                                    </Border>
                                    <Button x:Name="BtnCopyCreatedKey"
                                            Grid.Column="1"
                                            Content="复制密钥"
                                            Style="{StaticResource MiniBluePillBtn}"
                                            Padding="10,4"/>
                                </Grid>
                            </StackPanel>
                        </Border>

                        <!-- Inline create API key form card -->
                        <Border x:Name="CreateKeyCard"
                                Grid.Row="3"
                                Visibility="Collapsed"
                                CornerRadius="14"
                                Background="{DynamicResource GlassWellFill}"
                                BorderBrush="{DynamicResource GlassWellBorder}"
                                BorderThickness="1"
                                Padding="11,9"
                                Margin="0,8,0,0">
                            <StackPanel>
                                <TextBlock Text="新建推理 API 密钥"
                                           Foreground="{DynamicResource GlassTextPrimary}"
                                           FontFamily="{StaticResource UiFont}"
                                           FontSize="12"
                                           FontWeight="SemiBold"/>
                                <Grid Margin="0,7,0,0">
                                    <TextBox x:Name="TxtNewKeyName" Style="{StaticResource GlassTextBox}" MaxLength="80"/>
                                    <TextBlock x:Name="TxtNewKeyNameHint"
                                               Text="输入密钥名称（例如：Cursor / Claude Code）"
                                               Foreground="{DynamicResource GlassTextMuted}"
                                               FontFamily="{StaticResource UiFont}"
                                               FontSize="11.5"
                                               Margin="10,0,10,0"
                                               VerticalAlignment="Center"
                                               IsHitTestVisible="False"/>
                                </Grid>
                                <Grid Margin="0,7,0,0">
                                    <Grid.ColumnDefinitions>
                                        <ColumnDefinition Width="Auto"/>
                                        <ColumnDefinition Width="*"/>
                                    </Grid.ColumnDefinitions>
                                    <TextBlock Text="有效期"
                                               Foreground="{DynamicResource GlassTextMuted}"
                                               FontFamily="{StaticResource UiFont}"
                                               FontSize="11"
                                               VerticalAlignment="Center"
                                               Margin="0,0,8,0"/>
                                    <UniformGrid Grid.Column="1" Rows="1" Columns="4">
                                        <Button x:Name="BtnTtlNever" Content="永不过期" Style="{StaticResource MiniPillBtn}" Margin="0,0,4,0" Padding="4,3"/>
                                        <Button x:Name="BtnTtl7d" Content="7 天" Style="{StaticResource MiniPillBtn}" Margin="0,0,4,0" Padding="4,3"/>
                                        <Button x:Name="BtnTtl1m" Content="1 个月" Style="{StaticResource MiniPillBtn}" Margin="0,0,4,0" Padding="4,3"/>
                                        <Button x:Name="BtnTtl6m" Content="6 个月" Style="{StaticResource MiniPillBtn}" Margin="0" Padding="4,3"/>
                                    </UniformGrid>
                                </Grid>
                                <Grid Margin="0,8,0,0">
                                    <Grid.ColumnDefinitions>
                                        <ColumnDefinition Width="*"/>
                                        <ColumnDefinition Width="8"/>
                                        <ColumnDefinition Width="*"/>
                                    </Grid.ColumnDefinitions>
                                    <Button x:Name="BtnCancelCreate" Grid.Column="0" Content="取消" Style="{StaticResource MiniPillBtn}" Height="29"/>
                                    <Button x:Name="BtnSubmitCreate" Grid.Column="2" Content="创建密钥" Style="{StaticResource MiniBluePillBtn}" Height="29"/>
                                </Grid>
                            </StackPanel>
                        </Border>

                        <!-- Existing API keys list -->
                        <Grid Grid.Row="4" Margin="0,8,0,0">
                            <ScrollViewer x:Name="KeysScrollViewer"
                                          VerticalScrollBarVisibility="Auto"
                                          HorizontalScrollBarVisibility="Disabled"
                                          PanningMode="VerticalOnly">
                                <ScrollViewer.Resources>
                                    <Style TargetType="ScrollBar" BasedOn="{StaticResource GlassScrollBar}"/>
                                </ScrollViewer.Resources>
                                <StackPanel x:Name="KeysListStack"/>
                            </ScrollViewer>

                            <Border x:Name="KeysEmptyBox"
                                    Visibility="Visible"
                                    CornerRadius="13"
                                    Background="{DynamicResource GlassWellFill}"
                                    BorderBrush="{DynamicResource GlassWellBorder}"
                                    BorderThickness="1"
                                    Padding="14,16"
                                    VerticalAlignment="Center">
                                <StackPanel HorizontalAlignment="Center">
                                    <TextBlock x:Name="KeysEmptyTitle"
                                               Text="正在加载 API 密钥…"
                                               Foreground="{DynamicResource GlassTextPrimary}"
                                               FontFamily="{StaticResource UiFont}"
                                               FontSize="12.5"
                                               FontWeight="SemiBold"
                                               HorizontalAlignment="Center"/>
                                    <TextBlock x:Name="KeysEmptySub"
                                               Text="将同步当前登录账号的可用密钥列表"
                                               Foreground="{DynamicResource GlassTextMuted}"
                                               FontFamily="{StaticResource UiFont}"
                                               FontSize="11"
                                               TextWrapping="Wrap"
                                               TextAlignment="Center"
                                               Margin="0,4,0,0"/>
                                </StackPanel>
                            </Border>
                        </Grid>

                        <!-- Bottom notice bar -->
                        <Grid Grid.Row="5" Margin="0,6,0,0">
                            <Grid.ColumnDefinitions>
                                <ColumnDefinition Width="*"/>
                                <ColumnDefinition Width="Auto"/>
                            </Grid.ColumnDefinitions>
                            <TextBlock x:Name="KeysNoticeText"
                                       Text="点击「复制」获取完整密钥，点击右侧图标可删除"
                                       Foreground="{DynamicResource GlassTextMuted}"
                                       FontFamily="{StaticResource UiFont}"
                                       FontSize="11"
                                       VerticalAlignment="Center"
                                       TextTrimming="CharacterEllipsis"
                                       Margin="0,0,8,0"/>
                            <TextBlock x:Name="KeysStatusText"
                                       Grid.Column="1"
                                       Text="● 已连接"
                                       Foreground="#34D399"
                                       FontFamily="{StaticResource UiFont}"
                                       FontSize="11"
                                       FontWeight="SemiBold"
                                       VerticalAlignment="Center"/>
                        </Grid>
                    </Grid>
                </Grid>

                <!-- Layer 2i: Click-origin liquid dual-ring ripple layer -->
                <Canvas x:Name="RippleLayer" IsHitTestVisible="False"/>
            </Grid>
        </Grid>

        <!-- Layer 3: AVTrace hover-activated sharp rotating prismatic rainbow + twin-comet rim (unclipped) -->
        <Rectangle x:Name="RimStrokeLayer"
                   Width="{Binding ActualWidth, ElementName=IslandHost}"
                   Height="{Binding ActualHeight, ElementName=IslandHost}"
                   HorizontalAlignment="Center"
                   VerticalAlignment="Top"
                   Margin="0,18,0,0"
                   RadiusX="{Binding RadiusX, ElementName=IslandBgRect}"
                   RadiusY="{Binding RadiusY, ElementName=IslandBgRect}"
                   Fill="Transparent"
                   StrokeThickness="2.3"
                   Opacity="0"
                   IsHitTestVisible="False">
            <Rectangle.Stroke>
                <VisualBrush Visual="{Binding ElementName=ConicSpectrumSource}" Stretch="UniformToFill"/>
            </Rectangle.Stroke>
        </Rectangle>
    </Grid>
</Window>
"""


# --------------------------------------------------------------------------- controller


def _platform_host() -> str:
    url = platform_url()
    parsed = urlsplit(url)
    return parsed.netloc or url


def _default_compact_parts(value: int) -> tuple[str, str]:
    if value >= 100_000_000:
        return f"{value / 100_000_000:,.2f}", "亿"
    if value >= 10_000:
        return f"{value / 10_000:,.2f}", "万"
    return f"{value:,}", ""


def _default_amount_parts(value: int | float) -> tuple[str, str]:
    v = float(value)
    if v >= 100_000_000:
        return f"{v / 100_000_000:,.2f}".rstrip("0").rstrip("."), "亿"
    if v >= 10_000:
        return f"{v / 10_000:,.2f}".rstrip("0").rstrip("."), "万"
    return f"{int(round(v)):,}", ""


def _normalize_theme_name(raw: Any) -> str:
    val = str(raw or "").strip().lower()
    return val if val in VALID_GLASS_THEMES else "dark"


class WpfDynamicIslandApp:
    """DirectX GPU-accelerated AVTrace Liquid Glass Dynamic Island controller."""

    def __init__(
        self,
        *,
        load_prefs_fn: Callable[[], dict[str, Any]],
        save_prefs_fn: Callable[[dict[str, Any]], None],
        apply_autostart_fn: Callable[[bool], str | None],
        format_compact_fn: Callable[[int], str],
        format_amount_fn: Callable[[int | float], str],
        format_percent_short_fn: Callable[[float, int], str],
        format_time_fn: Callable[[str | None], str],
        age_seconds_fn: Callable[[str | None], float | None],
        format_compact_parts_fn: Callable[[int], tuple[str, str]] | None = None,
        format_amount_parts_fn: Callable[[int | float], tuple[str, str]] | None = None,
        start_worker: bool = True,
        on_ready: Callable[["WpfDynamicIslandApp"], None] | None = None,
    ) -> None:
        self._load_prefs = load_prefs_fn
        self._save_prefs = save_prefs_fn
        self._apply_autostart = apply_autostart_fn
        self._format_compact = format_compact_fn
        self._format_compact_parts = format_compact_parts_fn or _default_compact_parts
        self._format_amount = format_amount_fn
        self._format_amount_parts = format_amount_parts_fn or _default_amount_parts
        self._format_percent_short = format_percent_short_fn
        self._format_time = format_time_fn
        self._age_seconds = age_seconds_fn
        self._start_worker_enabled = start_worker
        self._on_ready = on_ready

        self.directory = data_dir()
        self.manager = WebSessionManager(self.directory)
        self.prefs = self._load_prefs()
        env_theme = os.environ.get("AIMS_GLASS_THEME", "").strip().lower()
        self.theme: str = _normalize_theme_name(env_theme or self.prefs.get("glass_theme"))

        self._closed = False
        self._last_worker_state: dict[str, Any] = {}
        self._local_error = ""
        self._last_data_sig: tuple[Any, ...] | None = None
        self._has_data = False
        self._current_status = "starting"
        self._current_used = 0
        self._current_limit: int | None = None
        self._current_unlimited = False
        self._current_fresh = False
        self._current_warn_bucket = "normal"
        self._current_input_tokens: int | None = None
        self._current_output_tokens: int | None = None
        self._current_cached_input_tokens: int | None = None

        # API Keys panel state
        self._account_epoch = ""
        self._relogin_epoch = ""
        self._keys_items: list[dict[str, Any]] = []
        self._keys_loaded = False
        self._keys_loading = False
        self._create_form_open = False
        self._selected_ttl_key = "never"
        self._created_key_id = ""
        self._created_key_secret = ""
        self._confirm_delete_key_id = ""
        self._deleting_key_id = ""
        self._keys_notice_until = 0.0
        self._base_url_copy_until = 0.0
        self._pending_api_req: dict[str, Any] | None = None
        self._api_poll_timer: Any = None
        self._key_copy_buttons: dict[str, Any] = {}
        self._base_url_text = openai_base_url()

        # Smooth rolling number state
        self._roll_from = 0
        self._roll_to = 0
        self._roll_start = 0.0
        self._roll_duration = 0.48
        self._roll_active = False

        # Copy feedback state
        self._copy_feedback_until = 0.0

        # Mode & interaction state
        self.mode = "compact"  # "compact" | "expanded" | "settings"
        self.pinned = False
        self._menu_open = False
        self._rim_active = False
        self._rim_child_hover_count = 0
        self._footer_hover_override: tuple[str, str] | None = None
        self._footer_normal_text = "正在检查平台登录态…"
        self._footer_normal_color = "#8EA2BE"

        # Live pulse state
        self._seen_usage_key: tuple[str, str, int] | None = None
        self._pulse_active = False
        self._pulse_until = 0.0
        self._pulse_delta_text = ""

        # Settings notice state
        self._settings_notice = ""
        self._settings_notice_color = "#8EA2BE"
        self._settings_notice_until = 0.0

        # Drag state
        self._mouse_down = False
        self._dragging = False
        self._press_cursor_phys = (0, 0)
        self._press_win_pos = (0.0, 0.0)
        self._win_anchor_left = 0.0
        self._win_anchor_top = 0.0

        # WPF references
        self.win: Any = None
        self.wpf_app: Any = None
        self._el: dict[str, Any] = {}
        self._hover_expand_timer: Any = None
        self._hover_collapse_timer: Any = None
        self._poll_timer: Any = None
        self._pulse_end_timer: Any = None
        self._roll_timer: Any = None
        self._indet_story: Any = None
        self._current_target_dims: tuple[float, float, float] = (COMPACT_W, COMPACT_H, COMPACT_H * 0.5)

    def run(self) -> int:
        if not load_wpf_assemblies():
            raise RuntimeError("无法加载 Windows WPF 组件")

        from System.Threading import ApartmentState, Thread, ThreadStart

        exit_holder = [0]
        error_holder: list[BaseException | None] = [None]

        def sta_entry() -> None:
            try:
                exit_holder[0] = self._run_on_sta()
            except BaseException as exc:
                error_holder[0] = exc

        thread = Thread(ThreadStart(sta_entry))
        thread.SetApartmentState(ApartmentState.STA)
        thread.Start()
        thread.Join()

        if error_holder[0] is not None:
            raise error_holder[0]
        return exit_holder[0]

    # --------------------------------------------------------------- STA lifecycle

    def _run_on_sta(self) -> int:
        import System
        from System.Windows import Application
        from System.Windows.Interop import WindowInteropHelper
        from System.Windows.Markup import XamlReader
        from System.Windows.Media import BrushConverter, ColorConverter
        from System.Windows.Media.Animation import Timeline
        from System.Windows.Threading import DispatcherTimer

        global _FRAMERATE_CONFIGURED
        if not _FRAMERATE_CONFIGURED:
            try:
                Timeline.DesiredFrameRateProperty.OverrideMetadata(
                    Timeline,
                    System.Windows.FrameworkPropertyMetadata(240),
                )
            except Exception:
                pass
            _FRAMERATE_CONFIGURED = True

        self._brush_conv = BrushConverter()
        self._color_conv = ColorConverter()

        self.win = XamlReader.Parse(ISLAND_XAML)
        names = [
            "IslandHost", "IslandClipMask", "ConicSpectrumSource",
            "RimAuraLayer", "RimStrokeLayer",
            "RimRainbowImg", "RimRainbowRotate",
            "RimCometImg", "RimCometRotate",
            "IslandOuterRim", "IslandBgRect", "IslandShadow", "ContentViewport",
            "BodyStop0", "BodyStop1", "BodyStop2",
            "FresnelStop0", "FresnelStop1", "FresnelStop2", "FresnelStop3",
            "InnerPrismStop0", "InnerPrismStop1", "InnerPrismStop2",
            "CausticOrbLayer", "Orb1Stop", "Orb2Stop", "Orb3Stop",
            "Orb1Trans", "Orb2Trans", "Orb3Trans",
            "DomeStop0", "DomeStop1", "DomeStop2",
            "AmbientGlowRect", "GlowStopCore", "GlowStopMid",
            "CursorSheenRect", "CursorSheenBrush", "SheenStop0", "SheenStop1",
            "TopIridescentLine", "TopLineScale",
            "TopLineStop0", "TopLineStop1", "TopLineStop2", "TopLineStop3", "TopLineStop4", "TopLineStop5",
            "LeftSheenLine", "BotLineStop0", "BotLineStop1", "BotLineStop2",
            "RippleLayer",
            "IslandContextMenu", "MenuPin", "MenuTheme", "MenuRefresh", "MenuCopyExact",
            "MenuCopyBaseUrl", "MenuKeys",
            "MenuShowLogin", "MenuRelogin", "MenuSettings", "MenuResetPos", "MenuQuit",
            "CompactPanel", "CompactScale", "CompactTextShadow",
            "MiniRingArc", "MiniRingRotate", "MiniArcStop1", "MiniArcStop2",
            "CompactRipple", "CompactRippleScale", "CompactDotGlow", "CompactDot",
            "CompactNumRun", "CompactUnitRun", "CompactBadgeBorder", "CompactBadgeText",
            "PulseBadgeBorder", "PulseBadgeScale", "PulseBadgeText",
            "ExpandedPanel", "ExpandedScale", "ExpandedTranslate",
            "HeaderRipple", "HeaderRippleScale", "HeaderDotGlow", "HeaderDot", "HeaderSubRun", "HeaderTextShadow",
            "ControlCapsule",
            "BtnRefresh", "RefreshIconRotate", "BtnKeys",
            "BtnThemeToggle", "ThemeIconScale", "ThemeIconRotate", "IconThemeSun", "IconThemeMoon",
            "BtnPin", "PinIconPath", "BtnSettings", "BtnClose",
            "DataBody", "BtnHeroCopy", "HeroTextShadow", "HeroNumRun", "HeroUnitRun", "HeroSubLineText",
            "BigRingArc", "BigArcStop1", "BigArcStop2", "BigArcStop3", "BigRingGlow", "BigRingText", "RingTextShadow",
            "IoSplitBorder", "IoInputNum", "IoInputUnit", "IoOutputNum", "IoOutputUnit",
            "IoInBarCol", "IoOutBarCol", "IoEmptyBarCol",
            "MetricWell1", "MetricWell2", "MetricWell3",
            "MetricReqNum", "MetricLimitNum", "MetricLimitUnit",
            "MetricThirdLabel", "MetricThirdNum", "MetricThirdUnit",
            "EmptyBody", "EmptyHeadline", "EmptyDetail", "BtnPrimaryAction",
            "FooterStatusText", "BtnFooterAction",
            "SettingsPanel", "SettingsScale", "SettingsTranslate",
            "BtnSettingsBack", "SettingsStatusText",
            "ThemeSegGrid", "ThemeSegThumb", "ThemeSegThumbX", "BtnThemeDark", "BtnThemeLight",
            "RowTopmost", "ToggleTopmostTrack", "ToggleTopmostX",
            "RowSnap", "ToggleSnapTrack", "ToggleSnapX",
            "RowAutostart", "ToggleAutostartTrack", "ToggleAutostartX",
            "BtnRelogin", "BtnResetPos", "SettingsNoticeText", "BtnQuit",
            "KeysPanel", "KeysScale", "KeysTranslate",
            "BtnKeysBack", "KeysTitleText", "BtnKeysRefresh", "KeysRefreshRotate", "BtnKeysToggleCreate",
            "KeysBaseUrlText", "BtnCopyBaseUrl",
            "CreatedKeyCard", "CreatedKeyTitle", "BtnDismissCreatedKey", "CreatedKeyValueText", "BtnCopyCreatedKey",
            "CreateKeyCard", "TxtNewKeyName", "TxtNewKeyNameHint",
            "BtnTtlNever", "BtnTtl7d", "BtnTtl1m", "BtnTtl6m",
            "BtnCancelCreate", "BtnSubmitCreate",
            "KeysScrollViewer", "KeysListStack", "KeysEmptyBox", "KeysEmptyTitle", "KeysEmptySub",
            "KeysNoticeText", "KeysStatusText",
        ]
        for name in names:
            self._el[name] = self.win.FindName(name)

        self._init_conic_rim_textures()
        self.apply_theme(self.theme, animate=False, persist=False)

        self.win.Topmost = bool(self.prefs.get("topmost", True))
        self._set_toggle_visual("Topmost", bool(self.prefs.get("topmost", True)), animate=False)
        self._set_toggle_visual("Snap", bool(self.prefs.get("snap_to_top", True)), animate=False)
        self._set_toggle_visual("Autostart", bool(self.prefs.get("autostart", False)), animate=False)
        self._el["SettingsNoticeText"].Text = f"平台：{_platform_host()}"
        self._el["KeysBaseUrlText"].Text = self._base_url_text
        self._update_ttl_button_visuals()

        def on_source_initialized(_sender: Any, _args: Any) -> None:
            hwnd = int(WindowInteropHelper(self.win).Handle.ToInt64())
            _apply_toolwindow_style(hwnd)
            self._position_window_initial()
            self._start_breathing_animation()
            self._start_caustic_orb_animations()
            if self._start_worker_enabled:
                self._start_worker()
            self._poll_state(force=True)
            if self._on_ready is not None:
                self._on_ready(self)

        self.win.SourceInitialized += on_source_initialized
        self.win.Closing += lambda _s, _e: self._cleanup()
        self.win.KeyDown += self._on_key_down

        self._bind_events()

        self._hover_expand_timer = DispatcherTimer()
        self._hover_expand_timer.Interval = System.TimeSpan.FromMilliseconds(HOVER_EXPAND_DELAY_MS)
        self._hover_expand_timer.Tick += self._on_hover_expand_tick

        self._hover_collapse_timer = DispatcherTimer()
        self._hover_collapse_timer.Interval = System.TimeSpan.FromMilliseconds(HOVER_COLLAPSE_DELAY_MS)
        self._hover_collapse_timer.Tick += self._on_hover_collapse_tick

        self._pulse_end_timer = DispatcherTimer()
        self._pulse_end_timer.Interval = System.TimeSpan.FromMilliseconds(int(PULSE_DURATION_SEC * 1000))
        self._pulse_end_timer.Tick += self._on_pulse_end_tick

        self._roll_timer = DispatcherTimer()
        self._roll_timer.Interval = System.TimeSpan.FromMilliseconds(14)
        self._roll_timer.Tick += self._on_roll_tick

        self._poll_timer = DispatcherTimer()
        self._poll_timer.Interval = System.TimeSpan.FromMilliseconds(350)
        self._poll_timer.Tick += lambda _s, _e: self._poll_state()
        self._poll_timer.Start()

        self._api_poll_timer = DispatcherTimer()
        self._api_poll_timer.Interval = System.TimeSpan.FromMilliseconds(80)
        self._api_poll_timer.Tick += self._on_api_poll_tick

        self.wpf_app = Application()
        self.wpf_app.Run(self.win)
        return 0

    def _brush(self, hex_color: str) -> Any:
        return self._brush_conv.ConvertFromString(hex_color)

    def _color(self, hex_color: str) -> Any:
        return self._color_conv.ConvertFromString(hex_color)

    def _linear_brush(
        self,
        stops: tuple[tuple[str, float], ...],
        start: tuple[float, float] = (0.5, 0.0),
        end: tuple[float, float] = (0.5, 1.0),
    ) -> Any:
        from System.Windows import Point
        from System.Windows.Media import GradientStop, LinearGradientBrush

        brush = LinearGradientBrush()
        brush.StartPoint = Point(start[0], start[1])
        brush.EndPoint = Point(end[0], end[1])
        for hex_col, offset in stops:
            brush.GradientStops.Add(GradientStop(self._color(hex_col), float(offset)))
        brush.Freeze()
        return brush

    def _solid_brush(self, hex_color: str) -> Any:
        from System.Windows.Media import SolidColorBrush

        b = SolidColorBrush(self._color(hex_color))
        b.Freeze()
        return b

    def _palette(self) -> dict[str, Any]:
        return LIQUID_THEMES[self.theme]

    # --------------------------------------------------------------- Conic prismatic rim engine

    def _init_conic_rim_textures(self) -> None:
        self._el["RimRainbowImg"].Source = _get_conic_bitmap("rainbow")
        self._el["RimCometImg"].Source = _get_conic_bitmap("comet")

    def _set_rim_spin_running(self, running: bool) -> None:
        from System import TimeSpan
        from System.Windows import Duration
        from System.Windows.Media.Animation import DoubleAnimation, RepeatBehavior

        if running:
            r_anim = DoubleAnimation(0.0, 360.0, Duration(TimeSpan.FromSeconds(2.8)))
            r_anim.RepeatBehavior = RepeatBehavior.Forever
            c_anim = DoubleAnimation(0.0, 360.0, Duration(TimeSpan.FromSeconds(2.1)))
            c_anim.RepeatBehavior = RepeatBehavior.Forever
            r_rot = self._el["RimRainbowRotate"]
            c_rot = self._el["RimCometRotate"]
            r_rot.BeginAnimation(r_rot.AngleProperty, r_anim)
            c_rot.BeginAnimation(c_rot.AngleProperty, c_anim)
        else:
            for key in ("RimRainbowRotate", "RimCometRotate"):
                rot = self._el[key]
                rot.BeginAnimation(rot.AngleProperty, None)

    def set_hover_rim_active(self, active: bool, *, instant: bool = False) -> None:
        """Activate or softly fade out AVTrace's rotating prismatic rainbow & twin-comet rim."""
        from System import TimeSpan
        from System.Windows import Duration
        from System.Windows.Media.Animation import CubicEase, DoubleAnimation, EasingMode

        pal = self._palette()
        was_active = self._rim_active
        self._rim_active = active

        if active and not was_active:
            self._set_rim_spin_running(True)

        child_dim = active and self._rim_child_hover_count > 0
        stroke_target = (
            pal["rim_child_dim_opacity"] if child_dim else pal["rim_stroke_opacity"]
        ) if active else 0.0
        aura_target = (
            pal["rim_child_aura_opacity"] if child_dim else pal["rim_aura_opacity"]
        ) if active else 0.0
        sheen_target = 1.0 if active else 0.0
        top_line_op = 1.0 if active else 0.84
        top_line_sx = 1.05 if active else 1.0

        stroke_el = self._el["RimStrokeLayer"]
        aura_el = self._el["RimAuraLayer"]
        sheen_el = self._el["CursorSheenRect"]
        top_el = self._el["TopIridescentLine"]
        top_sc = self._el["TopLineScale"]

        if instant:
            stroke_el.BeginAnimation(stroke_el.OpacityProperty, None)
            aura_el.BeginAnimation(aura_el.OpacityProperty, None)
            sheen_el.BeginAnimation(sheen_el.OpacityProperty, None)
            top_el.BeginAnimation(top_el.OpacityProperty, None)
            top_sc.BeginAnimation(top_sc.ScaleXProperty, None)
            stroke_el.Opacity = stroke_target
            aura_el.Opacity = aura_target
            sheen_el.Opacity = sheen_target
            top_el.Opacity = top_line_op
            top_sc.ScaleX = top_line_sx
            if not active:
                self._set_rim_spin_running(False)
            return

        ease = CubicEase()
        ease.EasingMode = EasingMode.EaseOut
        dur = Duration(TimeSpan.FromMilliseconds(260 if active else 300))

        s_anim = DoubleAnimation(float(stroke_target), dur)
        s_anim.EasingFunction = ease
        if not active:
            def on_fade_done(_s: Any, _e: Any) -> None:
                if not self._rim_active:
                    self._set_rim_spin_running(False)
            s_anim.Completed += on_fade_done

        a_anim = DoubleAnimation(float(aura_target), dur)
        a_anim.EasingFunction = ease
        sh_anim = DoubleAnimation(float(sheen_target), dur)
        sh_anim.EasingFunction = ease
        tl_anim = DoubleAnimation(float(top_line_op), dur)
        tl_anim.EasingFunction = ease
        ts_anim = DoubleAnimation(float(top_line_sx), Duration(TimeSpan.FromMilliseconds(320)))
        ts_anim.EasingFunction = ease

        stroke_el.BeginAnimation(stroke_el.OpacityProperty, s_anim)
        aura_el.BeginAnimation(aura_el.OpacityProperty, a_anim)
        sheen_el.BeginAnimation(sheen_el.OpacityProperty, sh_anim)
        top_el.BeginAnimation(top_el.OpacityProperty, tl_anim)
        top_sc.BeginAnimation(top_sc.ScaleXProperty, ts_anim)

    def _on_child_hover_changed(self, entered: bool) -> None:
        if entered:
            self._rim_child_hover_count += 1
        else:
            self._rim_child_hover_count = max(0, self._rim_child_hover_count - 1)
        if self._rim_active:
            self.set_hover_rim_active(True)

    # --------------------------------------------------------------- Dual theme switching (Dark / Light Liquid Glass)

    def apply_theme(self, theme_name: str, *, animate: bool = True, persist: bool = True) -> None:
        """Apply either 'dark' or 'light' AVTrace Liquid Glass theme across the entire window."""
        from System import TimeSpan
        from System.Windows import Duration, Visibility
        from System.Windows.Media.Animation import BackEase, DoubleAnimation, EasingMode

        target = _normalize_theme_name(theme_name)
        self.theme = target
        self._el["BtnThemeToggle"].ToolTip = "切换到浅色主题" if target == "dark" else "切换到深色主题"
        pal = self._palette()

        if persist:
            self.prefs["glass_theme"] = target
            self._save_prefs(self.prefs)

        res = self.win.Resources
        res["GlassTextPrimary"] = self._solid_brush(pal["text_primary"])
        res["GlassTextSecondary"] = self._solid_brush(pal["text_secondary"])
        res["GlassTextMuted"] = self._solid_brush(pal["text_muted"])
        res["GlassIconFg"] = self._solid_brush(pal["icon_fg"])
        res["GlassIconHoverBg"] = self._solid_brush(pal["icon_hover_bg"])
        res["GlassIconPressBg"] = self._solid_brush(pal["icon_press_bg"])
        res["GlassIconHoverFg"] = self._solid_brush(pal["icon_hover_fg"])
        res["GlassCloseHoverBg"] = self._solid_brush(pal["close_hover_bg"])
        res["GlassCloseHoverFg"] = self._solid_brush(pal["close_hover_fg"])
        res["GlassDividerBrush"] = self._solid_brush(pal["divider"])
        res["GlassRingTrackBrush"] = self._solid_brush(pal["ring_track"])
        res["GlassToggleBorderBrush"] = self._solid_brush(pal["toggle_border"])
        res["GlassLinkFg"] = self._solid_brush(pal["link_fg"])
        res["GlassLinkHoverBg"] = self._solid_brush(pal["link_hover_bg"])
        res["GlassLinkHoverFg"] = self._solid_brush(pal["link_hover_fg"])
        res["GlassDangerFg"] = self._solid_brush(pal["danger_fg"])
        res["GlassDangerHoverBg"] = self._solid_brush(pal["danger_hover_bg"])
        res["GlassDangerHoverFg"] = self._solid_brush(pal["danger_hover_fg"])
        res["GlassDangerBtnBg"] = self._solid_brush(pal["danger_btn_bg"])
        res["GlassDangerBtnHoverBg"] = self._solid_brush(pal["danger_btn_hover_bg"])
        res["GlassDangerBtnBorder"] = self._solid_brush(pal["danger_btn_border"])
        res["GlassDangerCardBorder"] = self._solid_brush(pal["danger_card_border"])
        res["GlassTintBtnFg"] = self._solid_brush(pal["tint_btn_fg"])
        res["GlassWellTopLine"] = self._solid_brush(pal["well_top_line"])
        res["GlassSegThumbBorder"] = self._solid_brush(pal["seg_thumb_border"])
        res["GlassMenuFg"] = self._solid_brush(pal["menu_fg"])
        res["GlassMenuHighlight"] = self._solid_brush(pal["menu_highlight"])
        res["GlassIoInDot"] = self._solid_brush(pal["io_in_dot"])
        res["GlassIoOutDot"] = self._solid_brush(pal["io_out_dot"])
        res["GlassInputBg"] = self._solid_brush(pal["input_bg"])
        res["GlassInputBorder"] = self._solid_brush(pal["input_border"])
        res["GlassInputFocusBorder"] = self._solid_brush(pal["input_focus_border"])
        res["GlassCodeBg"] = self._solid_brush(pal["code_bg"])
        res["GlassSuccessBg"] = self._solid_brush(pal["success_bg"])
        res["GlassSuccessBorder"] = self._solid_brush(pal["success_border"])
        res["GlassCopyOkFg"] = self._solid_brush(pal["copy_ok_fg"])
        res["GlassScrollThumb"] = self._solid_brush(pal["scroll_thumb"])

        res["GlassWellFill"] = self._linear_brush(pal["well_stops"], (0.1, 0.0), (0.9, 1.0))
        res["GlassWellHoverFill"] = self._linear_brush(pal["well_hover_stops"], (0.1, 0.0), (0.9, 1.0))
        res["GlassWellBorder"] = self._linear_brush(pal["well_border_stops"])
        res["GlassPillFill"] = self._linear_brush(pal["pill_stops"])
        res["GlassPillBorder"] = self._linear_brush(pal["pill_border_stops"])
        res["GlassSegTrackFill"] = self._linear_brush(pal["seg_track_stops"])
        res["GlassSegThumbFill"] = self._linear_brush(pal["seg_thumb_stops"])
        res["GlassTintBtnFill"] = self._linear_brush(pal["tint_btn_stops"])
        res["GlassTintBtnBorder"] = self._linear_brush(pal["tint_btn_border"])
        res["GlassBlueBtnFill"] = self._linear_brush(pal["blue_btn_stops"])
        res["GlassBlueBtnBorder"] = self._linear_brush(pal["blue_btn_border"])
        res["GlassMenuFill"] = self._linear_brush(pal["menu_stops"], (0.2, 0.0), (0.8, 1.0))
        res["GlassMenuBorder"] = self._linear_brush(pal["menu_border_stops"])

        # Main glass body, Fresnel edge, outer rim & optical layers
        self._el["IslandOuterRim"].Stroke = self._solid_brush(pal["outer_rim"])
        for i, (col, _off) in enumerate(pal["body_stops"]):
            self._el[f"BodyStop{i}"].Color = self._color(col)
        for i, (col, _off) in enumerate(pal["fresnel_stops"]):
            self._el[f"FresnelStop{i}"].Color = self._color(col)
        for i, (col, _off) in enumerate(pal["inner_prism_stops"]):
            self._el[f"InnerPrismStop{i}"].Color = self._color(col)
        for i, (col, _off) in enumerate(pal["dome_stops"]):
            self._el[f"DomeStop{i}"].Color = self._color(col)
        for i, (col, _off) in enumerate(pal["top_hairline"]):
            self._el[f"TopLineStop{i}"].Color = self._color(col)
        for i, (col, _off) in enumerate(pal["bottom_caustic"]):
            self._el[f"BotLineStop{i}"].Color = self._color(col)
        self._el["LeftSheenLine"].Fill = self._solid_brush(pal["left_sheen"])
        self._el["SheenStop0"].Color = self._color(pal["sheen_core"])
        self._el["SheenStop1"].Color = self._color(pal["sheen_mid"])
        self._el["CausticOrbLayer"].Opacity = float(pal["orb_opacity"])
        self._el["AmbientGlowRect"].Opacity = float(pal["ambient_opacity"])

        sh = self._el["IslandShadow"]
        sh.Color = self._color(pal["shadow_color"])
        sh.Opacity = float(pal["shadow_opacity"])
        sh.BlurRadius = float(pal["shadow_blur"])

        ts_op = float(pal["text_shadow_opacity"])
        for skey in ("CompactTextShadow", "HeaderTextShadow", "HeroTextShadow", "RingTextShadow"):
            self._el[skey].Opacity = ts_op

        # Pulse badge colors
        self._el["PulseBadgeBorder"].Background = self._solid_brush(pal["pulse_badge_bg"])
        self._el["PulseBadgeBorder"].BorderBrush = self._solid_brush(pal["pulse_badge_bd"])
        self._el["PulseBadgeText"].Foreground = self._solid_brush(pal["pulse_badge_fg"])

        # Header theme icon (sun in dark, moon in light)
        self._el["IconThemeSun"].Visibility = Visibility.Visible if target == "dark" else Visibility.Collapsed
        self._el["IconThemeMoon"].Visibility = Visibility.Visible if target == "light" else Visibility.Collapsed
        self._el["MenuTheme"].Header = "切换为浅色冰晶液态玻璃" if target == "dark" else "切换为深色星海液态玻璃"

        # Settings segmented theme slider thumb position + label contrast
        thumb_x = self._el["ThemeSegThumbX"]
        target_x = 0.0 if target == "dark" else 165.0
        if animate:
            ease = BackEase()
            ease.EasingMode = EasingMode.EaseOut
            ease.Amplitude = 0.22
            anim = DoubleAnimation(target_x, Duration(TimeSpan.FromMilliseconds(320)))
            anim.EasingFunction = ease
            thumb_x.BeginAnimation(thumb_x.XProperty, anim)
        else:
            thumb_x.BeginAnimation(thumb_x.XProperty, None)
            thumb_x.X = target_x

        self._el["BtnThemeDark"].Foreground = self._solid_brush(
            pal["text_primary"] if target == "dark" else pal["text_muted"]
        )
        self._el["BtnThemeLight"].Foreground = self._solid_brush(
            pal["link_fg"] if target == "light" else pal["text_muted"]
        )

        # Sync switches, pin button, and status-colored optical layers
        self._update_pin_button_visual()
        self._update_ttl_button_visuals()
        if self._keys_loaded:
            self._render_keys_list()
        self._set_toggle_visual("Topmost", bool(self.prefs.get("topmost", True)), animate=False)
        self._set_toggle_visual("Snap", bool(self.prefs.get("snap_to_top", True)), animate=False)
        self._set_toggle_visual("Autostart", bool(self.prefs.get("autostart", False)), animate=False)

        if self._rim_active:
            self.set_hover_rim_active(True, instant=not animate)

        if self._last_data_sig is not None:
            self._last_data_sig = None
            self._poll_state(force=True)
        else:
            self._apply_status_palette(self._current_warn_bucket)

    def _animate_theme_icon_bounce(self) -> None:
        from System import TimeSpan
        from System.Windows import Duration
        from System.Windows.Media.Animation import BackEase, DoubleAnimation, EasingMode

        rot = self._el["ThemeIconRotate"]
        sc = self._el["ThemeIconScale"]
        ease = BackEase()
        ease.EasingMode = EasingMode.EaseOut
        ease.Amplitude = 0.35
        r_anim = DoubleAnimation(-42.0, 0.0, Duration(TimeSpan.FromMilliseconds(420)))
        r_anim.EasingFunction = ease
        s_anim = DoubleAnimation(0.78, 1.0, Duration(TimeSpan.FromMilliseconds(380)))
        s_anim.EasingFunction = ease
        rot.BeginAnimation(rot.AngleProperty, r_anim)
        sc.BeginAnimation(sc.ScaleXProperty, s_anim)
        sc.BeginAnimation(sc.ScaleYProperty, s_anim)

    def _toggle_theme(self) -> None:
        next_theme = "light" if self.theme == "dark" else "dark"
        self._animate_theme_icon_bounce()
        self.apply_theme(next_theme, animate=True, persist=True)
        label = "已切换为浅色冰晶液态玻璃" if next_theme == "light" else "已切换为深色星海液态玻璃"
        self._show_settings_notice(label, error=False)

    def _apply_status_palette(self, bucket: str) -> None:
        pal = self._palette()
        st = pal["status"].get(bucket, pal["status"]["normal"])
        dot_b = self._solid_brush(st["dot"])
        glow_b = self._solid_brush(st["dot_glow"])
        self._el["CompactDot"].Fill = dot_b
        self._el["CompactDotGlow"].Fill = glow_b
        self._el["HeaderDot"].Fill = dot_b
        self._el["HeaderDotGlow"].Fill = glow_b
        self._el["CompactRipple"].Stroke = dot_b
        self._el["HeaderRipple"].Stroke = dot_b

        arc1, arc2, arc3 = st["arc"]
        self._el["MiniArcStop1"].Color = self._color(arc1)
        self._el["MiniArcStop2"].Color = self._color(arc2)
        self._el["BigArcStop1"].Color = self._color(arc1)
        self._el["BigArcStop2"].Color = self._color(arc2)
        self._el["BigArcStop3"].Color = self._color(arc3)
        self._el["BigRingGlow"].Color = self._color(st["ring_glow"])
        self._el["BigRingGlow"].Opacity = 0.56 if self.theme == "dark" else 0.30

        g_core, g_mid = st["glow"]
        self._el["GlowStopCore"].Color = self._color(g_core)
        self._el["GlowStopMid"].Color = self._color(g_mid)

        b_bg, b_bd, b_fg = st["badge"]
        self._el["CompactBadgeBorder"].Background = self._solid_brush(b_bg)
        self._el["CompactBadgeBorder"].BorderBrush = self._solid_brush(b_bd)
        self._el["CompactBadgeText"].Foreground = self._solid_brush(b_fg)

        o1, o2, o3 = st["orbs"]
        self._el["Orb1Stop"].Color = self._color(o1)
        self._el["Orb2Stop"].Color = self._color(o2)
        self._el["Orb3Stop"].Color = self._color(o3)
        self._el["SettingsStatusText"].Foreground = dot_b
        if self._el.get("KeysStatusText") is not None:
            self._el["KeysStatusText"].Foreground = dot_b

    # --------------------------------------------------------------- monitor & positioning

    def _dpi_scale(self) -> float:
        try:
            from System.Windows import PresentationSource

            src = PresentationSource.FromVisual(self.win)
            if src is not None and src.CompositionTarget is not None:
                val = float(src.CompositionTarget.TransformToDevice.M11)
                if val > 0.25:
                    return val
        except Exception:
            pass
        return 1.0

    def _monitor_dip_rect(self, phys_x: int = 0, phys_y: int = 0) -> tuple[float, float, float, float]:
        left, top, right, bottom = _get_monitor_rect_phys(phys_x, phys_y)
        s = self._dpi_scale()
        return left / s, top / s, right / s, bottom / s

    def _default_win_origin(self, mon_dip: tuple[float, float, float, float] | None = None) -> tuple[float, float]:
        left, top, right, _bottom = mon_dip or self._monitor_dip_rect(0, 0)
        win_left = (left + right - WINDOW_W) * 0.5
        win_top = top + DEFAULT_TOP_MARGIN - ISLAND_TOP_IN_WIN
        return win_left, win_top

    def _position_window_initial(self) -> None:
        if (
            not self.prefs.get("centered", True)
            and self.prefs.get("anchor_x") is not None
            and self.prefs.get("anchor_y") is not None
        ):
            s = self._dpi_scale()
            ax_phys = float(self.prefs["anchor_x"])
            ay_phys = float(self.prefs["anchor_y"])
            left, top, right, bottom = self._monitor_dip_rect(int(ax_phys), int(ay_phys))
            win_left = ax_phys / s - WINDOW_W * 0.5
            win_top = ay_phys / s - ISLAND_TOP_IN_WIN
            win_left = max(left - 100.0, min(right - WINDOW_W + 100.0, win_left))
            win_top = max(top - ISLAND_TOP_IN_WIN + 2.0, min(bottom - 90.0, win_top))
        else:
            win_left, win_top = self._default_win_origin()
        self._win_anchor_left = win_left
        self._win_anchor_top = win_top
        self.win.Left = win_left
        self.win.Top = win_top

    # --------------------------------------------------------------- animations (pure GPU)

    def _start_breathing_animation(self) -> None:
        from System import TimeSpan
        from System.Windows import Duration
        from System.Windows.Media.Animation import DoubleAnimation, EasingMode, RepeatBehavior, SineEase

        anim = DoubleAnimation()
        anim.From = 0.28
        anim.To = 0.85
        anim.Duration = Duration(TimeSpan.FromSeconds(1.5))
        anim.AutoReverse = True
        anim.RepeatBehavior = RepeatBehavior.Forever
        ease = SineEase()
        ease.EasingMode = EasingMode.EaseInOut
        anim.EasingFunction = ease

        self._el["CompactDotGlow"].BeginAnimation(self._el["CompactDotGlow"].OpacityProperty, anim)
        self._el["HeaderDotGlow"].BeginAnimation(self._el["HeaderDotGlow"].OpacityProperty, anim)

    def _start_caustic_orb_animations(self) -> None:
        """Slow organic drift for internal caustic light orbs (AVTrace .orb drift feel)."""
        from System import TimeSpan
        from System.Windows import Duration
        from System.Windows.Media.Animation import DoubleAnimation, EasingMode, RepeatBehavior, SineEase

        ease = SineEase()
        ease.EasingMode = EasingMode.EaseInOut
        specs = (
            ("Orb1Trans", -18.0, 48.0, -10.0, 26.0, 8.8),
            ("Orb2Trans", 14.0, -44.0, -8.0, 30.0, 10.6),
            ("Orb3Trans", -30.0, 38.0, 12.0, -28.0, 12.2),
        )
        for name, x0, x1, y0, y1, sec in specs:
            tr = self._el[name]
            ax = DoubleAnimation(x0, x1, Duration(TimeSpan.FromSeconds(sec)))
            ax.AutoReverse = True
            ax.RepeatBehavior = RepeatBehavior.Forever
            ax.EasingFunction = ease
            ay = DoubleAnimation(y0, y1, Duration(TimeSpan.FromSeconds(sec * 1.13)))
            ay.AutoReverse = True
            ay.RepeatBehavior = RepeatBehavior.Forever
            ay.EasingFunction = ease
            tr.BeginAnimation(tr.XProperty, ax)
            tr.BeginAnimation(tr.YProperty, ay)

    def _spawn_liquid_ripple(self, x: float, y: float) -> None:
        """Emit an AVTrace-inspired dual-ring liquid ripple expanding from click point."""
        from System import TimeSpan
        from System.Windows import Duration, Point
        from System.Windows.Controls import Canvas
        from System.Windows.Media import GradientStop, RadialGradientBrush, ScaleTransform
        from System.Windows.Media.Animation import CubicEase, DoubleAnimation, EasingMode
        from System.Windows.Shapes import Ellipse

        layer = self._el.get("RippleLayer")
        if layer is None:
            return
        pal = self._palette()
        diam = 52.0
        ell = Ellipse()
        ell.Width = diam
        ell.Height = diam
        ell.Stroke = self._solid_brush(pal["ripple_stroke"])
        ell.StrokeThickness = 1.4
        ell.IsHitTestVisible = False
        ell.RenderTransformOrigin = Point(0.5, 0.5)

        rg = RadialGradientBrush()
        rg.GradientStops.Add(GradientStop(self._color(pal["ripple_core"]), 0.0))
        rg.GradientStops.Add(GradientStop(self._color(pal["ripple_mid"]), 0.46))
        rg.GradientStops.Add(GradientStop(self._color("#00FFFFFF"), 1.0))
        rg.Freeze()
        ell.Fill = rg

        sc = ScaleTransform(0.12, 0.12)
        ell.RenderTransform = sc
        Canvas.SetLeft(ell, x - diam * 0.5)
        Canvas.SetTop(ell, y - diam * 0.5)
        layer.Children.Add(ell)

        ease = CubicEase()
        ease.EasingMode = EasingMode.EaseOut
        dur = Duration(TimeSpan.FromMilliseconds(680))
        s_anim = DoubleAnimation(0.12, 3.1, dur)
        s_anim.EasingFunction = ease
        o_anim = DoubleAnimation(0.92, 0.0, dur)
        o_anim.EasingFunction = ease

        def on_done(_s: Any, _e: Any) -> None:
            try:
                layer.Children.Remove(ell)
            except Exception:
                pass

        o_anim.Completed += on_done
        sc.BeginAnimation(ScaleTransform.ScaleXProperty, s_anim)
        sc.BeginAnimation(ScaleTransform.ScaleYProperty, s_anim)
        ell.BeginAnimation(Ellipse.OpacityProperty, o_anim)

    def _trigger_activity_ripple(self) -> None:
        """Emit an expanding status ripple ring + brief glass glow surge when usage rises."""
        from System import TimeSpan
        from System.Windows import Duration
        from System.Windows.Media.Animation import CubicEase, DoubleAnimation, EasingMode

        ease = CubicEase()
        ease.EasingMode = EasingMode.EaseOut
        dur = Duration(TimeSpan.FromMilliseconds(720))

        for rname, sname in (("CompactRipple", "CompactRippleScale"), ("HeaderRipple", "HeaderRippleScale")):
            rip = self._el[rname]
            sc = self._el[sname]
            op = DoubleAnimation(0.90, 0.0, dur)
            op.EasingFunction = ease
            sa = DoubleAnimation(0.65, 2.35, dur)
            sa.EasingFunction = ease
            rip.BeginAnimation(rip.OpacityProperty, op)
            sc.BeginAnimation(sc.ScaleXProperty, sa)
            sc.BeginAnimation(sc.ScaleYProperty, sa)

        base_op = float(self._palette()["ambient_opacity"])
        glow = self._el["AmbientGlowRect"]
        pulse_op = DoubleAnimation(min(0.58, base_op + 0.22), base_op, Duration(TimeSpan.FromMilliseconds(900)))
        pulse_op.EasingFunction = ease
        glow.BeginAnimation(glow.OpacityProperty, pulse_op)

    def _set_indeterminate_ring(self, active: bool) -> None:
        from System import TimeSpan
        from System.Windows import Duration
        from System.Windows.Media.Animation import DoubleAnimation, RepeatBehavior

        rot = self._el["MiniRingRotate"]
        if active:
            if self._indet_story is None:
                self._update_arc_geometry(self._el["MiniRingArc"], 11.0, 11.0, 8.4, 0.30)
                anim = DoubleAnimation(0.0, 360.0, Duration(TimeSpan.FromSeconds(0.95)))
                anim.RepeatBehavior = RepeatBehavior.Forever
                rot.BeginAnimation(rot.AngleProperty, anim)
                self._indet_story = anim
        else:
            if self._indet_story is not None:
                rot.BeginAnimation(rot.AngleProperty, None)
                rot.Angle = 0.0
                self._indet_story = None

    def _animate_shell(self, target_w: float, target_h: float, target_r: float, *, expanding: bool, fast: bool = False) -> None:
        from System import TimeSpan
        from System.Windows import Duration, Rect
        from System.Windows.Media.Animation import (
            BackEase,
            CubicEase,
            DoubleAnimation,
            EasingMode,
            QuinticEase,
            RectAnimation,
        )

        dims = (round(target_w, 1), round(target_h, 1), round(target_r, 1))
        if dims == self._current_target_dims:
            return
        self._current_target_dims = dims

        host = self._el["IslandHost"]
        bg = self._el["IslandBgRect"]
        clip = self._el["IslandClipMask"]

        if fast:
            dur = Duration(TimeSpan.FromMilliseconds(220))
            ease = BackEase()
            ease.EasingMode = EasingMode.EaseOut
            ease.Amplitude = 0.14
            r_ease = CubicEase()
            r_ease.EasingMode = EasingMode.EaseOut
        elif expanding:
            dur = Duration(TimeSpan.FromMilliseconds(360))
            ease = BackEase()
            ease.EasingMode = EasingMode.EaseOut
            ease.Amplitude = 0.11
            r_ease = CubicEase()
            r_ease.EasingMode = EasingMode.EaseOut
        else:
            dur = Duration(TimeSpan.FromMilliseconds(260))
            ease = QuinticEase()
            ease.EasingMode = EasingMode.EaseOut
            r_ease = ease

        w_anim = DoubleAnimation(float(target_w), dur)
        w_anim.EasingFunction = ease
        h_anim = DoubleAnimation(float(target_h), dur)
        h_anim.EasingFunction = ease
        r_anim = DoubleAnimation(float(target_r), dur)
        r_anim.EasingFunction = r_ease
        clip_anim = RectAnimation(Rect(0.0, 0.0, float(target_w), float(target_h)), dur)
        clip_anim.EasingFunction = ease

        host.BeginAnimation(host.WidthProperty, w_anim)
        host.BeginAnimation(host.HeightProperty, h_anim)
        bg.BeginAnimation(bg.RadiusXProperty, r_anim)
        bg.BeginAnimation(bg.RadiusYProperty, r_anim)
        clip.BeginAnimation(clip.RectProperty, clip_anim)

        self._clamp_window_for_size(target_w, target_h)

    def _animate_panel_state(self, new_mode: str) -> None:
        from System import TimeSpan
        from System.Windows import Duration
        from System.Windows.Media.Animation import CubicEase, DoubleAnimation, EasingMode

        ease_out = CubicEase()
        ease_out.EasingMode = EasingMode.EaseOut

        def transition(
            panel: Any,
            scale: Any,
            trans: Any | None,
            *,
            show: bool,
            delay_ms: int,
            dur_ms: int,
            hide_y: float = 0.0,
        ) -> None:
            panel.IsHitTestVisible = show
            op = DoubleAnimation(1.0 if show else 0.0, Duration(TimeSpan.FromMilliseconds(dur_ms)))
            if delay_ms > 0:
                op.BeginTime = TimeSpan.FromMilliseconds(delay_ms)
            op.EasingFunction = ease_out
            sx = DoubleAnimation(1.0 if show else 0.92, Duration(TimeSpan.FromMilliseconds(dur_ms + (35 if show else 0))))
            if delay_ms > 0:
                sx.BeginTime = TimeSpan.FromMilliseconds(delay_ms)
            sx.EasingFunction = ease_out
            panel.BeginAnimation(panel.OpacityProperty, op)
            scale.BeginAnimation(scale.ScaleXProperty, sx)
            scale.BeginAnimation(scale.ScaleYProperty, sx)
            if trans is not None:
                ty = DoubleAnimation(0.0 if show else hide_y, Duration(TimeSpan.FromMilliseconds(dur_ms + (35 if show else 0))))
                if delay_ms > 0:
                    ty.BeginTime = TimeSpan.FromMilliseconds(delay_ms)
                ty.EasingFunction = ease_out
                trans.BeginAnimation(trans.YProperty, ty)

        if new_mode == "compact":
            transition(self._el["ExpandedPanel"], self._el["ExpandedScale"], self._el["ExpandedTranslate"], show=False, delay_ms=0, dur_ms=95, hide_y=-6.0)
            transition(self._el["SettingsPanel"], self._el["SettingsScale"], self._el["SettingsTranslate"], show=False, delay_ms=0, dur_ms=95, hide_y=6.0)
            transition(self._el["KeysPanel"], self._el["KeysScale"], self._el["KeysTranslate"], show=False, delay_ms=0, dur_ms=95, hide_y=6.0)
            transition(self._el["CompactPanel"], self._el["CompactScale"], None, show=True, delay_ms=85, dur_ms=170)
        elif new_mode == "expanded":
            transition(self._el["CompactPanel"], self._el["CompactScale"], None, show=False, delay_ms=0, dur_ms=85)
            transition(self._el["SettingsPanel"], self._el["SettingsScale"], self._el["SettingsTranslate"], show=False, delay_ms=0, dur_ms=100, hide_y=6.0)
            transition(self._el["KeysPanel"], self._el["KeysScale"], self._el["KeysTranslate"], show=False, delay_ms=0, dur_ms=100, hide_y=6.0)
            transition(self._el["ExpandedPanel"], self._el["ExpandedScale"], self._el["ExpandedTranslate"], show=True, delay_ms=35, dur_ms=210)
        elif new_mode == "settings":
            transition(self._el["CompactPanel"], self._el["CompactScale"], None, show=False, delay_ms=0, dur_ms=85)
            transition(self._el["ExpandedPanel"], self._el["ExpandedScale"], self._el["ExpandedTranslate"], show=False, delay_ms=0, dur_ms=100, hide_y=-6.0)
            transition(self._el["KeysPanel"], self._el["KeysScale"], self._el["KeysTranslate"], show=False, delay_ms=0, dur_ms=100, hide_y=6.0)
            transition(self._el["SettingsPanel"], self._el["SettingsScale"], self._el["SettingsTranslate"], show=True, delay_ms=35, dur_ms=210)
        elif new_mode == "keys":
            transition(self._el["CompactPanel"], self._el["CompactScale"], None, show=False, delay_ms=0, dur_ms=85)
            transition(self._el["ExpandedPanel"], self._el["ExpandedScale"], self._el["ExpandedTranslate"], show=False, delay_ms=0, dur_ms=100, hide_y=-6.0)
            transition(self._el["SettingsPanel"], self._el["SettingsScale"], self._el["SettingsTranslate"], show=False, delay_ms=0, dur_ms=100, hide_y=6.0)
            transition(self._el["KeysPanel"], self._el["KeysScale"], self._el["KeysTranslate"], show=True, delay_ms=35, dur_ms=210)

    def _animate_window_pos(self, target_left: float, target_top: float, *, bouncy: bool = True) -> None:
        from System import TimeSpan
        from System.Windows import Duration
        from System.Windows.Media.Animation import BackEase, CubicEase, DoubleAnimation, EasingMode

        dur = Duration(TimeSpan.FromMilliseconds(340 if bouncy else 220))
        if bouncy:
            ease = BackEase()
            ease.EasingMode = EasingMode.EaseOut
            ease.Amplitude = 0.14
        else:
            ease = CubicEase()
            ease.EasingMode = EasingMode.EaseOut

        ax = DoubleAnimation(float(target_left), dur)
        ax.EasingFunction = ease
        ay = DoubleAnimation(float(target_top), dur)
        ay.EasingFunction = ease

        def on_done(_s: Any, _e: Any) -> None:
            self.win.BeginAnimation(self.win.LeftProperty, None)
            self.win.BeginAnimation(self.win.TopProperty, None)
            self.win.Left = target_left
            self.win.Top = target_top

        ay.Completed += on_done
        self.win.BeginAnimation(self.win.LeftProperty, ax)
        self.win.BeginAnimation(self.win.TopProperty, ay)

    def _clamp_window_for_size(self, target_w: float, target_h: float) -> None:
        if self._dragging:
            return
        s = self._dpi_scale()
        cx_phys = int((self._win_anchor_left + WINDOW_W * 0.5) * s)
        ty_phys = int((self._win_anchor_top + ISLAND_TOP_IN_WIN) * s)
        mon_l, mon_t, mon_r, mon_b = self._monitor_dip_rect(cx_phys, ty_phys)

        island_left = self._win_anchor_left + (WINDOW_W - target_w) * 0.5
        island_top = self._win_anchor_top + ISLAND_TOP_IN_WIN
        clamped_il = max(mon_l + 8.0, min(mon_r - target_w - 8.0, island_left))
        clamped_it = max(mon_t + 4.0, min(mon_b - target_h - 8.0, island_top))
        dest_left = clamped_il - (WINDOW_W - target_w) * 0.5
        dest_top = clamped_it - ISLAND_TOP_IN_WIN
        if abs(dest_left - float(self.win.Left)) > 1.0 or abs(dest_top - float(self.win.Top)) > 1.0:
            self._animate_window_pos(dest_left, dest_top, bouncy=False)

    def _set_toggle_visual(self, key: str, enabled: bool, *, animate: bool) -> None:
        from System import TimeSpan
        from System.Windows import Duration
        from System.Windows.Media import SolidColorBrush
        from System.Windows.Media.Animation import ColorAnimation, CubicEase, DoubleAnimation, EasingMode

        pal = self._palette()
        track = self._el[f"Toggle{key}Track"]
        knob_x = self._el[f"Toggle{key}X"]
        target_x = 19.0 if enabled else 0.0
        target_col = self._color(pal["toggle_on"] if enabled else pal["toggle_off"])

        if not animate:
            knob_x.BeginAnimation(knob_x.XProperty, None)
            knob_x.X = target_x
            track.Background = SolidColorBrush(target_col)
            return

        dur = Duration(TimeSpan.FromMilliseconds(200))
        ease = CubicEase()
        ease.EasingMode = EasingMode.EaseOut
        xa = DoubleAnimation(target_x, dur)
        xa.EasingFunction = ease
        knob_x.BeginAnimation(knob_x.XProperty, xa)

        if not isinstance(track.Background, SolidColorBrush) or track.Background.IsFrozen:
            cur_col = track.Background.Color if hasattr(track.Background, "Color") else target_col
            track.Background = SolidColorBrush(cur_col)
        ca = ColorAnimation(target_col, dur)
        ca.EasingFunction = ease
        track.Background.BeginAnimation(SolidColorBrush.ColorProperty, ca)

    def _spin_refresh_icon(self) -> None:
        from System import TimeSpan
        from System.Windows import Duration
        from System.Windows.Media.Animation import CubicEase, DoubleAnimation, EasingMode

        rot = self._el["RefreshIconRotate"]
        anim = DoubleAnimation(0.0, 360.0, Duration(TimeSpan.FromMilliseconds(520)))
        ease = CubicEase()
        ease.EasingMode = EasingMode.EaseInOut
        anim.EasingFunction = ease
        rot.BeginAnimation(rot.AngleProperty, anim)

    def _update_arc_geometry(self, path_el: Any, cx: float, cy: float, r: float, fraction: float) -> None:
        from System.Windows import Point, Size
        from System.Windows.Media import ArcSegment, PathFigure, PathGeometry, SweepDirection

        frac = max(0.0, min(1.0, fraction))
        if frac <= 0.002:
            path_el.Data = None
            return
        sweep_deg = min(359.5, max(4.0, frac * 360.0))
        start_rad = math.radians(-90.0)
        end_rad = math.radians(-90.0 + sweep_deg)
        sx = cx + r * math.cos(start_rad)
        sy = cy + r * math.sin(start_rad)
        ex = cx + r * math.cos(end_rad)
        ey = cy + r * math.sin(end_rad)

        fig = PathFigure()
        fig.StartPoint = Point(sx, sy)
        fig.IsClosed = False
        arc = ArcSegment()
        arc.Point = Point(ex, ey)
        arc.Size = Size(r, r)
        arc.IsLargeArc = sweep_deg > 180.0
        arc.SweepDirection = SweepDirection.Clockwise
        fig.Segments.Add(arc)

        geom = PathGeometry()
        geom.Figures.Add(fig)
        path_el.Data = geom

    # --------------------------------------------------------------- smooth rolling numbers

    def _render_displayed_tokens(self, value: int) -> None:
        pal = self._palette()
        num, unit = self._format_compact_parts(value)
        unit_sp = f" {unit}" if unit else ""
        self._el["CompactNumRun"].Text = num
        self._el["CompactUnitRun"].Text = unit_sp
        self._el["HeroNumRun"].Text = num
        self._el["HeroUnitRun"].Text = unit_sp

        if time.monotonic() >= self._copy_feedback_until:
            if not self._current_fresh:
                self._el["HeroSubLineText"].Text = f"上次同步 {value:,}（可能已过期）"
                self._el["HeroSubLineText"].Foreground = self._solid_brush(pal["stale_fg"])
            elif not self._current_unlimited and self._current_limit:
                self._el["HeroSubLineText"].Text = f"精确 {value:,} / {self._current_limit:,}"
                self._el["HeroSubLineText"].Foreground = self._solid_brush(pal["text_secondary"])
            else:
                self._el["HeroSubLineText"].Text = f"精确 {value:,} · 平台全渠道账本"
                self._el["HeroSubLineText"].Foreground = self._solid_brush(pal["text_secondary"])

        if not self._current_unlimited and self._current_limit and self._current_limit > 0:
            frac = min(1.0, max(0.0, value / self._current_limit))
            pct_short = self._format_percent_short(value / self._current_limit, value)
            self._el["CompactBadgeText"].Text = "延迟" if self._current_status == "stale" else pct_short
            self._el["BigRingText"].Text = pct_short
            if self._indet_story is None:
                self._update_arc_geometry(self._el["MiniRingArc"], 11.0, 11.0, 8.4, frac)
            self._update_arc_geometry(self._el["BigRingArc"], 33.0, 33.0, 28.2, frac)

    def _start_number_roll(self, from_val: int, to_val: int) -> None:
        self._roll_from = int(from_val)
        self._roll_to = int(to_val)
        self._roll_start = time.monotonic()
        self._roll_active = True
        self._roll_timer.Start()

    def _on_roll_tick(self, _sender: Any, _args: Any) -> None:
        if not self._roll_active or self._closed:
            self._roll_timer.Stop()
            return
        t = (time.monotonic() - self._roll_start) / self._roll_duration
        if t >= 1.0:
            self._roll_active = False
            self._roll_timer.Stop()
            self._render_displayed_tokens(self._roll_to)
            return
        eased = 1.0 - (1.0 - t) ** 3
        cur = int(round(self._roll_from + (self._roll_to - self._roll_from) * eased))
        self._render_displayed_tokens(cur)

    # --------------------------------------------------------------- mode switching

    def _apply_current_shell_target(self, *, expanding: bool | None = None, fast: bool = False) -> None:
        if self.mode == "keys":
            self._animate_shell(KEYS_W, KEYS_H, 26.0, expanding=True)
        elif self.mode == "settings":
            self._animate_shell(SETTINGS_W, SETTINGS_H, 26.0, expanding=True)
        elif self.mode == "expanded":
            h = EXPANDED_H if self._has_data else EXPANDED_EMPTY_H
            self._animate_shell(EXPANDED_W, h, 26.0, expanding=True)
        else:
            if self._pulse_active:
                self._animate_shell(PULSE_W, PULSE_H, PULSE_H * 0.5, expanding=True, fast=True)
            else:
                self._animate_shell(
                    COMPACT_W,
                    COMPACT_H,
                    COMPACT_H * 0.5,
                    expanding=(False if expanding is None else expanding),
                    fast=fast,
                )

    def _set_mode(self, new_mode: str) -> None:
        if self.mode == new_mode:
            self._apply_current_shell_target()
            return
        old_mode = self.mode
        if old_mode == "keys":
            self._reset_keys_cache()
        self.mode = new_mode
        if new_mode != "compact":
            self._hide_pulse_badge(animate=False)
        self._hover_expand_timer.Stop()
        self._hover_collapse_timer.Stop()
        self._animate_panel_state(new_mode)
        expanding = new_mode != "compact" and not (old_mode in ("settings", "keys") and new_mode == "expanded")
        self._apply_current_shell_target(expanding=expanding)
        self._update_pin_button_visual()

    def _show_pulse_badge(self, delta_text: str) -> None:
        from System import TimeSpan
        from System.Windows import Duration, Visibility
        from System.Windows.Media.Animation import BackEase, DoubleAnimation, EasingMode

        self._pulse_delta_text = delta_text
        self._pulse_active = True
        self._pulse_until = time.monotonic() + PULSE_DURATION_SEC
        self._trigger_activity_ripple()
        if self.mode != "compact":
            return
        badge = self._el["PulseBadgeBorder"]
        scale = self._el["PulseBadgeScale"]
        self._el["PulseBadgeText"].Text = delta_text
        badge.Visibility = Visibility.Visible
        dur = Duration(TimeSpan.FromMilliseconds(240))
        ease = BackEase()
        ease.EasingMode = EasingMode.EaseOut
        ease.Amplitude = 0.20
        badge.BeginAnimation(badge.OpacityProperty, DoubleAnimation(1.0, dur))
        s_anim = DoubleAnimation(1.0, dur)
        s_anim.EasingFunction = ease
        scale.BeginAnimation(scale.ScaleXProperty, s_anim)
        scale.BeginAnimation(scale.ScaleYProperty, s_anim)
        self._apply_current_shell_target(expanding=True, fast=True)
        self._pulse_end_timer.Stop()
        self._pulse_end_timer.Start()

    def _hide_pulse_badge(self, *, animate: bool = True) -> None:
        from System import TimeSpan
        from System.Windows import Duration, Visibility
        from System.Windows.Media.Animation import DoubleAnimation

        self._pulse_active = False
        self._pulse_end_timer.Stop()
        badge = self._el["PulseBadgeBorder"]
        if not animate:
            badge.BeginAnimation(badge.OpacityProperty, None)
            badge.Opacity = 0.0
            badge.Visibility = Visibility.Collapsed
            return
        dur = Duration(TimeSpan.FromMilliseconds(150))
        anim = DoubleAnimation(0.0, dur)

        def on_done(_s: Any, _e: Any) -> None:
            if not self._pulse_active:
                badge.Visibility = Visibility.Collapsed

        anim.Completed += on_done
        badge.BeginAnimation(badge.OpacityProperty, anim)
        if self.mode == "compact":
            self._apply_current_shell_target(expanding=False)

    def _on_pulse_end_tick(self, _sender: Any, _args: Any) -> None:
        self._hide_pulse_badge(animate=True)

    # --------------------------------------------------------------- events, sheen & drag

    @staticmethod
    def _is_interactive_source(source: Any) -> bool:
        try:
            from System.Windows import DependencyObject
            from System.Windows.Controls import MenuItem
            from System.Windows.Controls.Primitives import ButtonBase, ScrollBar, TextBoxBase, Thumb
            from System.Windows.Media import VisualTreeHelper

            cur = source
            while cur is not None:
                if isinstance(cur, (ButtonBase, MenuItem, TextBoxBase, ScrollBar, Thumb)):
                    return True
                if isinstance(cur, DependencyObject):
                    cur = VisualTreeHelper.GetParent(cur)
                else:
                    break
        except Exception:
            pass
        return False

    def _bind_events(self) -> None:
        host = self._el["IslandHost"]
        host.MouseEnter += self._on_host_mouse_enter
        host.MouseLeave += self._on_host_mouse_leave
        host.PreviewMouseLeftButtonDown += self._on_host_preview_left_down
        host.MouseLeftButtonDown += self._on_host_left_down
        host.MouseMove += self._on_host_mouse_move
        host.MouseLeftButtonUp += self._on_host_left_up

        ctx = self._el["IslandContextMenu"]
        ctx.Opened += self._on_menu_opened
        ctx.Closed += self._on_menu_closed

        # Sub-controls gently dim parent prism rim when hovered (AVTrace hierarchy)
        for child_name in (
            "ControlCapsule", "IoSplitBorder", "MetricWell1", "MetricWell2", "MetricWell3",
            "BtnRelogin", "BtnResetPos", "BtnPrimaryAction",
        ):
            el = self._el[child_name]
            el.MouseEnter += lambda _s, _e: self._on_child_hover_changed(True)
            el.MouseLeave += lambda _s, _e: self._on_child_hover_changed(False)

        # Header buttons
        self._el["BtnRefresh"].Click += lambda _s, _e: self._manual_refresh()
        self._el["BtnKeys"].Click += lambda _s, _e: self._open_keys_panel()
        self._el["BtnThemeToggle"].Click += lambda _s, _e: self._toggle_theme()
        self._el["BtnPin"].Click += lambda _s, _e: self._toggle_pin()
        self._el["BtnSettings"].Click += lambda _s, _e: self._set_mode("settings")
        self._el["BtnClose"].Click += lambda _s, _e: self.close()

        # Hero copy & footer buttons
        self._el["BtnHeroCopy"].Click += lambda _s, _e: self._copy_exact_tokens()
        self._el["BtnFooterAction"].Click += lambda _s, _e: self._action_button()
        self._el["BtnPrimaryAction"].Click += lambda _s, _e: self._action_button()

        self._el["BtnRefresh"].MouseEnter += lambda _s, _e: self._set_footer_hint("点击立即从平台同步最新用量", None)
        self._el["BtnRefresh"].MouseLeave += lambda _s, _e: self._clear_footer_hint()
        self._el["BtnKeys"].MouseEnter += lambda _s, _e: self._set_footer_hint("管理 API 密钥（查看 / 新建 / 复制 / 删除）", "link")
        self._el["BtnKeys"].MouseLeave += lambda _s, _e: self._clear_footer_hint()
        self._el["IoSplitBorder"].MouseEnter += lambda _s, _e: self._on_io_bar_enter()
        self._el["IoSplitBorder"].MouseLeave += lambda _s, _e: self._clear_footer_hint()
        self._el["BtnThemeToggle"].MouseEnter += lambda _s, _e: self._set_footer_hint(
            "切换为浅色冰晶液态玻璃" if self.theme == "dark" else "切换为深色星海液态玻璃",
            None,
        )
        self._el["BtnThemeToggle"].MouseLeave += lambda _s, _e: self._clear_footer_hint()
        self._el["BtnPin"].MouseEnter += lambda _s, _e: self._set_footer_hint(
            "取消固定展开（移开自动收回）" if self.pinned else "固定展开（防止移开自动收回）",
            None,
        )
        self._el["BtnPin"].MouseLeave += lambda _s, _e: self._clear_footer_hint()
        self._el["BtnSettings"].MouseEnter += lambda _s, _e: self._set_footer_hint("打开灵动岛偏好与外观设置", None)
        self._el["BtnSettings"].MouseLeave += lambda _s, _e: self._clear_footer_hint()
        self._el["BtnClose"].MouseEnter += lambda _s, _e: self._set_footer_hint("退出 AIMS 灵动岛程序", "danger")
        self._el["BtnClose"].MouseLeave += lambda _s, _e: self._clear_footer_hint()
        self._el["BtnHeroCopy"].MouseEnter += lambda _s, _e: self._set_footer_hint("点击复制今日精确 Token 数", "link")
        self._el["BtnHeroCopy"].MouseLeave += lambda _s, _e: self._clear_footer_hint()

        # Settings controls
        self._el["BtnSettingsBack"].Click += lambda _s, _e: self._set_mode("expanded")
        self._el["BtnThemeDark"].Click += lambda _s, _e: self._select_theme_from_settings("dark")
        self._el["BtnThemeLight"].Click += lambda _s, _e: self._select_theme_from_settings("light")
        self._el["RowTopmost"].Click += lambda _s, _e: self._toggle_topmost()
        self._el["RowSnap"].Click += lambda _s, _e: self._toggle_snap()
        self._el["RowAutostart"].Click += lambda _s, _e: self._toggle_autostart()
        self._el["BtnRelogin"].Click += lambda _s, _e: self._relogin()
        self._el["BtnResetPos"].Click += lambda _s, _e: self._reset_to_top_center()
        self._el["BtnQuit"].Click += lambda _s, _e: self.close()

        # API Keys panel controls
        self._el["BtnKeysBack"].Click += lambda _s, _e: self._set_mode("expanded")
        self._el["BtnKeysRefresh"].Click += lambda _s, _e: self._refresh_keys_list(spin=True)
        self._el["BtnKeysToggleCreate"].Click += lambda _s, _e: self._toggle_create_form()
        self._el["BtnCopyBaseUrl"].Click += lambda _s, _e: self._copy_base_url()
        self._el["BtnCopyCreatedKey"].Click += lambda _s, _e: self._copy_created_key()
        self._el["BtnDismissCreatedKey"].Click += lambda _s, _e: self._dismiss_created_key_banner()
        self._el["BtnCancelCreate"].Click += lambda _s, _e: self._toggle_create_form(False)
        self._el["BtnSubmitCreate"].Click += lambda _s, _e: self._submit_create_key()
        self._el["BtnTtlNever"].Click += lambda _s, _e: self._select_ttl("never")
        self._el["BtnTtl7d"].Click += lambda _s, _e: self._select_ttl("7d")
        self._el["BtnTtl1m"].Click += lambda _s, _e: self._select_ttl("1m")
        self._el["BtnTtl6m"].Click += lambda _s, _e: self._select_ttl("6m")
        self._el["TxtNewKeyName"].TextChanged += self._on_new_key_name_changed
        self._el["TxtNewKeyName"].KeyDown += self._on_new_key_name_keydown

        # Context menu
        self._el["MenuPin"].Click += lambda _s, _e: self._toggle_pin_from_menu()
        self._el["MenuTheme"].Click += lambda _s, _e: self._toggle_theme()
        self._el["MenuRefresh"].Click += lambda _s, _e: self._manual_refresh()
        self._el["MenuCopyExact"].Click += lambda _s, _e: self._copy_exact_tokens()
        self._el["MenuCopyBaseUrl"].Click += lambda _s, _e: self._copy_base_url()
        self._el["MenuKeys"].Click += lambda _s, _e: self._open_keys_panel()
        self._el["MenuShowLogin"].Click += lambda _s, _e: (
            self.manager.request_show() if self.manager.running() else self._reconnect()
        )
        self._el["MenuRelogin"].Click += lambda _s, _e: self._relogin()
        self._el["MenuSettings"].Click += lambda _s, _e: self._set_mode("settings")
        self._el["MenuResetPos"].Click += lambda _s, _e: self._reset_to_top_center()
        self._el["MenuQuit"].Click += lambda _s, _e: self.close()

    def _select_theme_from_settings(self, target: str) -> None:
        if target == self.theme:
            return
        self.apply_theme(target, animate=True, persist=True)
        label = "已切换为浅色冰晶液态玻璃" if target == "light" else "已切换为深色星海液态玻璃"
        self._show_settings_notice(label, error=False)

    def _set_footer_hint(self, text: str, tone: str | None) -> None:
        pal = self._palette()
        if tone == "danger":
            col = pal["danger_fg"]
        elif tone == "link":
            col = pal["link_fg"]
        else:
            col = pal["text_secondary"]
        self._footer_hover_override = (text, col)
        self._el["FooterStatusText"].Text = text
        self._el["FooterStatusText"].Foreground = self._solid_brush(col)

    def _clear_footer_hint(self) -> None:
        self._footer_hover_override = None
        self._el["FooterStatusText"].Text = self._footer_normal_text
        self._el["FooterStatusText"].Foreground = self._solid_brush(self._footer_normal_color)

    def _update_cursor_sheen(self, pt: Any) -> None:
        from System.Windows import Point

        host = self._el["IslandHost"]
        w = max(1.0, float(host.ActualWidth))
        h = max(1.0, float(host.ActualHeight))
        rx = max(0.0, min(1.0, float(pt.X) / w))
        ry = max(0.0, min(1.0, float(pt.Y) / h))
        brush = self._el["CursorSheenBrush"]
        p = Point(rx, ry)
        brush.Center = p
        brush.GradientOrigin = p
        brush.RadiusX = min(0.95, 160.0 / w)
        brush.RadiusY = min(1.40, 160.0 / h)

    def _on_host_mouse_enter(self, _sender: Any, args: Any) -> None:
        try:
            self._update_cursor_sheen(args.GetPosition(self._el["IslandHost"]))
        except Exception:
            pass
        self.set_hover_rim_active(True)
        if self._dragging or self._menu_open:
            return
        self._hover_collapse_timer.Stop()
        if self.mode == "compact":
            self._hover_expand_timer.Stop()
            self._hover_expand_timer.Start()

    def _on_host_mouse_leave(self, _sender: Any, _args: Any) -> None:
        self._rim_child_hover_count = 0
        self.set_hover_rim_active(False)
        if self._dragging or self._menu_open:
            return
        self._hover_expand_timer.Stop()
        if self.mode == "expanded" and not self.pinned:
            self._hover_collapse_timer.Stop()
            self._hover_collapse_timer.Start()

    def _on_host_preview_left_down(self, _sender: Any, args: Any) -> None:
        try:
            pt = args.GetPosition(self._el["IslandHost"])
            self._spawn_liquid_ripple(float(pt.X), float(pt.Y))
        except Exception:
            pass

    def _on_hover_expand_tick(self, _sender: Any, _args: Any) -> None:
        self._hover_expand_timer.Stop()
        if not self._dragging and self.mode == "compact" and self._el["IslandHost"].IsMouseOver:
            self._set_mode("expanded")

    def _on_hover_collapse_tick(self, _sender: Any, _args: Any) -> None:
        self._hover_collapse_timer.Stop()
        if (
            not self._dragging
            and not self._menu_open
            and not self.pinned
            and self.mode == "expanded"
            and not self._el["IslandHost"].IsMouseOver
        ):
            self._set_mode("compact")

    def _on_host_left_down(self, _sender: Any, args: Any) -> None:
        if self._is_interactive_source(args.OriginalSource):
            return
        self.win.BeginAnimation(self.win.LeftProperty, None)
        self.win.BeginAnimation(self.win.TopProperty, None)
        self._mouse_down = True
        self._dragging = False
        self._press_cursor_phys = _get_cursor_phys()
        self._press_win_pos = (float(self.win.Left), float(self.win.Top))
        self._el["IslandHost"].CaptureMouse()
        args.Handled = True

    def _on_host_mouse_move(self, _sender: Any, args: Any) -> None:
        try:
            self._update_cursor_sheen(args.GetPosition(self._el["IslandHost"]))
        except Exception:
            pass
        if not self._mouse_down:
            return
        cx, cy = _get_cursor_phys()
        s = self._dpi_scale()
        dx = (cx - self._press_cursor_phys[0]) / s
        dy = (cy - self._press_cursor_phys[1]) / s
        if not self._dragging and (abs(dx) + abs(dy)) < DRAG_THRESHOLD_DIP:
            return
        self._dragging = True
        self._hover_expand_timer.Stop()
        self._hover_collapse_timer.Stop()

        new_left = self._press_win_pos[0] + dx
        new_top = self._press_win_pos[1] + dy
        mon_l, mon_t, mon_r, mon_b = self._monitor_dip_rect(cx, cy)
        cur_w = float(self._el["IslandHost"].ActualWidth)
        cur_h = float(self._el["IslandHost"].ActualHeight)
        island_l = new_left + (WINDOW_W - cur_w) * 0.5
        island_t = new_top + ISLAND_TOP_IN_WIN
        island_l = max(mon_l + 4.0, min(mon_r - cur_w - 4.0, island_l))
        island_t = max(mon_t + 2.0, min(mon_b - cur_h - 4.0, island_t))
        final_left = island_l - (WINDOW_W - cur_w) * 0.5
        final_top = island_t - ISLAND_TOP_IN_WIN
        self.win.Left = final_left
        self.win.Top = final_top
        self._win_anchor_left = final_left
        self._win_anchor_top = final_top

    def _on_host_left_up(self, _sender: Any, args: Any) -> None:
        if not self._mouse_down:
            return
        was_dragging = self._dragging
        self._mouse_down = False
        self._dragging = False
        self._el["IslandHost"].ReleaseMouseCapture()
        args.Handled = True

        if was_dragging:
            self._finish_drag_with_snap()
            return

        if self.mode == "compact":
            self.pinned = True
            self._set_mode("expanded")
        elif self.mode == "expanded":
            self.pinned = not self.pinned
            self._update_pin_button_visual()
            if not self.pinned:
                self._set_mode("compact")

    def _finish_drag_with_snap(self) -> None:
        s = self._dpi_scale()
        cx_phys = int((float(self.win.Left) + WINDOW_W * 0.5) * s)
        ty_phys = int((float(self.win.Top) + ISLAND_TOP_IN_WIN) * s)
        mon_l, mon_t, mon_r, _mon_b = self._monitor_dip_rect(cx_phys, ty_phys)

        cur_left = float(self.win.Left)
        cur_top = float(self.win.Top)
        island_top = cur_top + ISLAND_TOP_IN_WIN
        center_left = (mon_l + mon_r - WINDOW_W) * 0.5
        top_snap = mon_t + DEFAULT_TOP_MARGIN - ISLAND_TOP_IN_WIN

        target_left = cur_left
        target_top = cur_top
        centered = False

        if self.prefs.get("snap_to_top", True) and (island_top - mon_t) <= 64.0:
            target_top = top_snap
            if abs(cur_left - center_left) <= 95.0:
                target_left = center_left
                centered = True

        self._win_anchor_left = target_left
        self._win_anchor_top = target_top
        self.prefs["centered"] = centered
        self.prefs["anchor_x"] = (target_left + WINDOW_W * 0.5) * s
        self.prefs["anchor_y"] = (target_top + ISLAND_TOP_IN_WIN) * s
        self._save_prefs(self.prefs)

        if abs(target_left - cur_left) > 0.5 or abs(target_top - cur_top) > 0.5:
            self._animate_window_pos(target_left, target_top, bouncy=True)

    def _reset_to_top_center(self) -> None:
        s = self._dpi_scale()
        cx_phys = int((float(self.win.Left) + WINDOW_W * 0.5) * s)
        ty_phys = int((float(self.win.Top) + ISLAND_TOP_IN_WIN) * s)
        mon_dip = self._monitor_dip_rect(cx_phys, ty_phys)
        target_left, target_top = self._default_win_origin(mon_dip)
        already = abs(target_left - float(self.win.Left)) <= 1.0 and abs(target_top - float(self.win.Top)) <= 1.0
        self._win_anchor_left = target_left
        self._win_anchor_top = target_top
        self.prefs["centered"] = True
        self.prefs["anchor_x"] = (target_left + WINDOW_W * 0.5) * s
        self.prefs["anchor_y"] = (target_top + ISLAND_TOP_IN_WIN) * s
        self._save_prefs(self.prefs)
        if not already:
            self._animate_window_pos(target_left, target_top, bouncy=True)
            self._show_settings_notice("已归位至屏幕顶部居中", error=False)
        else:
            self._show_settings_notice("当前已位于屏幕顶部居中", error=False)

    def _on_key_down(self, _sender: Any, args: Any) -> None:
        from System.Windows.Input import Key

        if args.Key == Key.Escape:
            if self.mode == "keys":
                if self._confirm_delete_key_id:
                    self._cancel_delete_confirm()
                elif self._create_form_open:
                    self._toggle_create_form(False)
                else:
                    self._set_mode("expanded")
            elif self.mode == "settings":
                self._set_mode("expanded")
            elif self.mode == "expanded":
                self.pinned = False
                self._set_mode("compact")

    def _on_menu_opened(self, _sender: Any, _args: Any) -> None:
        self._menu_open = True
        self._hover_expand_timer.Stop()
        self._hover_collapse_timer.Stop()
        self._el["MenuPin"].Header = "取消固定展开" if self.pinned else "固定展开灵动岛"
        self._el["MenuTheme"].Header = "切换为浅色冰晶液态玻璃" if self.theme == "dark" else "切换为深色星海液态玻璃"

    def _on_menu_closed(self, _sender: Any, _args: Any) -> None:
        self._menu_open = False
        if self.mode == "expanded" and not self.pinned and not self._el["IslandHost"].IsMouseOver:
            self._hover_collapse_timer.Start()

    # --------------------------------------------------------------- user actions

    def _on_io_bar_enter(self) -> None:
        inp = self._current_input_tokens
        out = self._current_output_tokens
        cached = self._current_cached_input_tokens
        if inp is None and out is None:
            self._set_footer_hint("等待平台同步今日输入/输出 Token 明细…", None)
            return
        in_text = "—" if inp is None else f"{inp:,}"
        out_text = "—" if out is None else f"{out:,}"
        text = f"今日输入 {in_text} · 输出 {out_text}"
        if cached and cached > 0:
            text += f"（缓存 {cached:,}）"
        self._set_footer_hint(text, "link")

    def _render_io_breakdown(
        self,
        input_tokens: int | None,
        output_tokens: int | None,
        cached_tokens: int | None,
    ) -> None:
        from System.Windows import GridLength, GridUnitType

        self._current_input_tokens = input_tokens
        self._current_output_tokens = output_tokens
        self._current_cached_input_tokens = cached_tokens

        for side, count in (("Input", input_tokens), ("Output", output_tokens)):
            num, unit = ("—", "") if count is None else self._format_amount_parts(count)
            self._el[f"Io{side}Num"].Text = num
            self._el[f"Io{side}Unit"].Text = f" {unit}" if unit else ""

        # A partial breakdown does not imply a 100% share for its known side.
        in_ratio = out_ratio = 0.0
        if input_tokens is not None and output_tokens is not None:
            total = input_tokens + output_tokens
            if total > 0:
                in_ratio = input_tokens / total
                out_ratio = output_tokens / total
        self._el["IoInBarCol"].Width = GridLength(in_ratio, GridUnitType.Star)
        self._el["IoOutBarCol"].Width = GridLength(out_ratio, GridUnitType.Star)
        self._el["IoEmptyBarCol"].Width = GridLength(0.0 if in_ratio or out_ratio else 1.0, GridUnitType.Star)

    # --------------------------------------------------------------- API Keys panel controller

    def _open_keys_panel(self) -> None:
        self._poll_state()
        self._base_url_text = openai_base_url()
        self._el["KeysBaseUrlText"].Text = self._base_url_text
        self._set_mode("keys")
        if not self._keys_loaded or not self._keys_items:
            self._refresh_keys_list(spin=True)

    def _spin_keys_refresh_icon(self) -> None:
        from System import TimeSpan
        from System.Windows import Duration
        from System.Windows.Media.Animation import CubicEase, DoubleAnimation, EasingMode

        rot = self._el["KeysRefreshRotate"]
        anim = DoubleAnimation(0.0, 360.0, Duration(TimeSpan.FromMilliseconds(520)))
        ease = CubicEase()
        ease.EasingMode = EasingMode.EaseInOut
        anim.EasingFunction = ease
        rot.BeginAnimation(rot.AngleProperty, anim)

    def _show_keys_notice(self, text: str, *, tone: str = "info", duration: float = 3.2) -> None:
        pal = self._palette()
        if tone == "error":
            col = pal["danger_fg"]
        elif tone == "ok":
            col = pal["copy_ok_fg"]
        elif tone == "link":
            col = pal["link_fg"]
        else:
            col = pal["text_muted"]
        self._el["KeysNoticeText"].Text = text
        self._el["KeysNoticeText"].Foreground = self._solid_brush(col)
        self._keys_notice_until = time.monotonic() + duration if duration > 0 else 0.0

    def _copy_base_url(self) -> None:
        url_text = openai_base_url()
        self._base_url_text = url_text
        self._el["KeysBaseUrlText"].Text = url_text
        try:
            from System.Windows import Clipboard

            Clipboard.SetText(url_text)
            self._base_url_copy_until = time.monotonic() + 2.0
            self._el["BtnCopyBaseUrl"].Content = "✓ 已复制"
            self._show_keys_notice(f"✓ 已复制 Base URL：{url_text}", tone="ok", duration=2.6)
            if self.mode == "expanded":
                self._set_footer_hint(f"✓ 已复制 Base URL：{url_text}", "link")
        except Exception as exc:
            self._show_keys_notice(f"复制失败：{exc}", tone="error", duration=4.0)

    def _copy_created_key(self) -> None:
        if not self._active_keys_account() or not self._created_key_secret:
            return
        try:
            from System.Windows import Clipboard

            Clipboard.SetText(self._created_key_secret)
            self._el["BtnCopyCreatedKey"].Content = "✓ 已复制"
            self._show_keys_notice("✓ 已复制新建 API 密钥到剪贴板", tone="ok", duration=3.0)
        except Exception as exc:
            self._show_keys_notice(f"复制失败：{exc}", tone="error", duration=4.0)

    def _dismiss_created_key_banner(self) -> None:
        from System.Windows import Visibility

        self._created_key_id = ""
        self._created_key_secret = ""
        if self._el.get("CreatedKeyTitle") is not None:
            self._el["CreatedKeyTitle"].Text = ""
        if self._el.get("CreatedKeyValueText") is not None:
            self._el["CreatedKeyValueText"].Text = ""
        if self._el.get("CreatedKeyCard") is not None:
            self._el["CreatedKeyCard"].Visibility = Visibility.Collapsed
        if self._el.get("BtnCopyCreatedKey") is not None:
            self._el["BtnCopyCreatedKey"].Content = "复制密钥"

    def _toggle_create_form(self, open_state: bool | None = None) -> None:
        from System.Windows import Visibility

        target = (not self._create_form_open) if open_state is None else bool(open_state)
        self._create_form_open = target
        self._el["CreateKeyCard"].Visibility = Visibility.Visible if target else Visibility.Collapsed
        self._el["BtnKeysToggleCreate"].Content = "收起" if target else "+ 新建"
        if target:
            if self._confirm_delete_key_id:
                self._confirm_delete_key_id = ""
                if self._keys_loaded:
                    self._render_keys_list()
            self._el["TxtNewKeyName"].Text = ""
            self._el["TxtNewKeyNameHint"].Visibility = Visibility.Visible
            self._select_ttl("never")
            self._el["BtnSubmitCreate"].IsEnabled = True
            self._el["BtnSubmitCreate"].Content = "创建密钥"
            try:
                self.win.Activate()
                self._el["TxtNewKeyName"].Focus()
            except Exception:
                pass

    def _on_new_key_name_changed(self, _sender: Any, _args: Any) -> None:
        from System.Windows import Visibility

        has_text = bool(self._el["TxtNewKeyName"].Text)
        self._el["TxtNewKeyNameHint"].Visibility = Visibility.Collapsed if has_text else Visibility.Visible

    def _on_new_key_name_keydown(self, _sender: Any, args: Any) -> None:
        from System.Windows.Input import Key

        if args.Key == Key.Enter:
            args.Handled = True
            self._submit_create_key()

    def _select_ttl(self, ttl_key: str) -> None:
        self._selected_ttl_key = ttl_key
        self._update_ttl_button_visuals()

    def _update_ttl_button_visuals(self) -> None:
        mapping = {
            "never": "BtnTtlNever",
            "7d": "BtnTtl7d",
            "1m": "BtnTtl1m",
            "6m": "BtnTtl6m",
        }
        pal = self._palette()
        for key, btn_name in mapping.items():
            btn = self._el.get(btn_name)
            if btn is None:
                continue
            if key == self._selected_ttl_key:
                btn.Background = self._linear_brush(pal["tint_btn_stops"])
                btn.BorderBrush = self._linear_brush(pal["tint_btn_border"])
                btn.Foreground = self._solid_brush(pal["tint_btn_fg"])
            else:
                btn.Background = self._linear_brush(pal["well_stops"], (0.1, 0.0), (0.9, 1.0))
                btn.BorderBrush = self._linear_brush(pal["well_border_stops"])
                btn.Foreground = self._solid_brush(pal["text_secondary"])

    def _active_keys_account(self) -> bool:
        if self._closed or self.mode != "keys":
            return False
        # The account may have changed between a click and the next UI tick.
        previous = self._account_epoch
        self._poll_state()
        return bool(previous and previous == self._account_epoch)

    def _send_worker_api(self, action: str, payload: dict[str, Any] | None = None, *, meta: dict[str, Any] | None = None) -> bool:
        if not self._active_keys_account():
            if self._current_status == "login_required":
                self.manager.request_show()
            self._show_keys_notice("请先登录并等待用量同步，再刷新密钥列表。", tone="info", duration=4.0)
            return False
        if self._pending_api_req is not None:
            self._show_keys_notice("上一项操作仍在处理中，请稍候…", tone="info", duration=2.0)
            return False
        try:
            req_id = self.manager.send_api_request(action, payload, account_epoch=self._account_epoch)
        except Exception as exc:
            self._show_keys_notice(f"发送请求失败：{exc}", tone="error", duration=4.0)
            return False
        self._pending_api_req = {
            "id": req_id,
            "action": action,
            "started_at": time.monotonic(),
            "meta": meta or {},
        }
        self._api_poll_timer.Start()
        return True

    def _refresh_keys_list(self, *, spin: bool = False, quiet: bool = False) -> None:
        if spin:
            self._spin_keys_refresh_icon()
        if self._confirm_delete_key_id:
            self._confirm_delete_key_id = ""
            self._render_keys_list()
        if self._send_worker_api("list_keys", meta={"quiet": quiet}):
            self._keys_loading = True
            if not self._keys_loaded:
                self._el["KeysEmptyTitle"].Text = "正在加载 API 密钥…"
                self._el["KeysEmptySub"].Text = "正在从平台读取当前账号的 API 密钥列表"
            if not quiet:
                self._show_keys_notice("正在同步 API 密钥列表…", tone="info", duration=0)
        elif not self._account_epoch:
            self._el["KeysEmptyTitle"].Text = "等待账号同步"
            self._el["KeysEmptySub"].Text = ""

    def _submit_create_key(self) -> None:
        name = str(self._el["TxtNewKeyName"].Text or "").strip()
        if not name:
            self._show_keys_notice("请先输入 API 密钥名称", tone="error", duration=3.0)
            try:
                self._el["TxtNewKeyName"].Focus()
            except Exception:
                pass
            return
        ttl_seconds = 0
        for key, _label, secs in KEY_TTL_OPTIONS:
            if key == self._selected_ttl_key:
                ttl_seconds = secs
                break
        if self._send_worker_api(
            "create_key",
            {"name": name, "expires_in": ttl_seconds, "description": ""},
            meta={"name": name},
        ):
            self._el["BtnSubmitCreate"].IsEnabled = False
            self._el["BtnSubmitCreate"].Content = "创建中…"
            self._show_keys_notice(f"正在创建密钥「{name}」…", tone="link", duration=0)

    def _request_reveal_and_copy(self, key_id: str, key_name: str, btn: Any) -> None:
        if self._confirm_delete_key_id:
            self._confirm_delete_key_id = ""
            self._render_keys_list()
            btn = self._key_copy_buttons.get(key_id, btn)
        if self._send_worker_api("reveal_key", {"id": key_id}, meta={"id": key_id, "name": key_name, "btn": btn}):
            try:
                btn.IsEnabled = False
                btn.Content = "获取中"
            except Exception:
                pass
            self._show_keys_notice(f"正在获取「{key_name}」完整密钥…", tone="link", duration=0)

    def _arm_delete_key(self, key_id: str, key_name: str) -> None:
        if self._pending_api_req is not None:
            self._show_keys_notice("上一项操作仍在处理中，请稍候…", tone="info", duration=2.0)
            return
        self._confirm_delete_key_id = key_id
        self._render_keys_list()
        self._show_keys_notice(f"确认删除「{key_name}」？请确认或按 Esc 取消", tone="error", duration=0)

    def _cancel_delete_confirm(self) -> None:
        if not self._confirm_delete_key_id:
            return
        self._confirm_delete_key_id = ""
        self._render_keys_list()
        self._show_keys_notice("已取消删除操作", tone="info", duration=2.0)

    def _confirm_delete_key(self, key_id: str, key_name: str) -> None:
        if not key_id or self._confirm_delete_key_id != key_id:
            return
        if self._send_worker_api("delete_key", {"id": key_id}, meta={"id": key_id, "name": key_name}):
            self._confirm_delete_key_id = ""
            self._deleting_key_id = key_id
            self._render_keys_list()
            self._show_keys_notice(f"正在删除密钥「{key_name}」…", tone="error", duration=0)

    def _on_api_poll_tick(self, _sender: Any, _args: Any) -> None:
        req = self._pending_api_req
        if req is None or self._closed:
            self._api_poll_timer.Stop()
            return
        resp = self.manager.poll_api_response(req["id"])
        if resp is None:
            if time.monotonic() - float(req["started_at"]) >= 26.0:
                self.manager.cancel_api_request(req["id"])
                self._pending_api_req = None
                self._api_poll_timer.Stop()
                self._handle_api_result(
                    req["action"],
                    req["meta"],
                    {"ok": False, "error": "请求超时，请先刷新密钥列表确认结果。"},
                )
            return
        self._pending_api_req = None
        self._api_poll_timer.Stop()
        if not self._active_keys_account():
            return
        self._handle_api_result(req["action"], req["meta"], resp)

    def _handle_api_result(self, action: str, meta: dict[str, Any], resp: dict[str, Any]) -> None:
        from System.Windows import Visibility

        ok = bool(resp.get("ok"))
        data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
        err = str(resp.get("error") or "操作失败，请稍后重试。")

        if action == "list_keys":
            self._keys_loading = False
            quiet = bool(meta.get("quiet"))
            if ok:
                items = data.get("items")
                self._keys_items = items if isinstance(items, list) else []
                self._keys_loaded = True
                self._render_keys_list()
                if not quiet:
                    self._show_keys_notice(
                        f"已同步 {len(self._keys_items)} 个 API 密钥" if self._keys_items else "当前暂无 API 密钥，可点击右上角「+ 新建」",
                        tone="info",
                        duration=3.0,
                    )
            else:
                self._el["KeysEmptyTitle"].Text = "读取 API 密钥失败"
                self._el["KeysEmptySub"].Text = err
                self._el["KeysEmptyBox"].Visibility = Visibility.Visible if not self._keys_items else Visibility.Collapsed
                if not quiet:
                    self._show_keys_notice(err, tone="error", duration=5.0)
        elif action == "create_key":
            self._el["BtnSubmitCreate"].IsEnabled = True
            self._el["BtnSubmitCreate"].Content = "创建密钥"
            if ok and data.get("value"):
                secret = str(data.get("value") or "")
                created_name = str(data.get("name") or meta.get("name") or "新密钥")
                self._created_key_id = str(data.get("id") or "")
                self._created_key_secret = secret
                self._toggle_create_form(False)
                self._el["CreatedKeyTitle"].Text = f"✓ 已创建「{created_name}」· 请立即保存"
                self._el["CreatedKeyValueText"].Text = "••••••••"
                self._el["BtnCopyCreatedKey"].Content = "复制密钥"
                self._el["CreatedKeyCard"].Visibility = Visibility.Visible
                self._show_keys_notice("✓ 密钥已创建，请在离开前复制保存", tone="ok", duration=4.5)
                # Refresh list quietly right after creation so the new key appears below
                self._refresh_keys_list(spin=False, quiet=True)
            else:
                self._show_keys_notice(err, tone="error", duration=5.0)
        elif action == "reveal_key":
            btn = meta.get("btn")
            key_name = str(meta.get("name") or "密钥")
            if ok and data.get("value"):
                secret = str(data.get("value") or "")
                try:
                    from System.Windows import Clipboard

                    Clipboard.SetText(secret)
                    if btn is not None:
                        btn.IsEnabled = True
                        btn.Content = "✓ 已复制"
                    self._show_keys_notice(f"✓ 已复制「{key_name}」完整密钥到剪贴板", tone="ok", duration=3.0)
                except Exception as exc:
                    if btn is not None:
                        btn.IsEnabled = True
                        btn.Content = "复制"
                    self._show_keys_notice(f"写入剪贴板失败：{exc}", tone="error", duration=4.0)
            else:
                if btn is not None:
                    btn.IsEnabled = True
                    btn.Content = "复制"
                self._show_keys_notice(err, tone="error", duration=4.5)
        elif action == "delete_key":
            key_id = str(meta.get("id") or "")
            key_name = str(meta.get("name") or "密钥")
            status_code = int(resp.get("status") or 0)
            self._deleting_key_id = ""
            if ok:
                self._keys_items = [item for item in self._keys_items if str(item.get("id") or "") != key_id]
                if self._created_key_id and self._created_key_id == key_id:
                    self._dismiss_created_key_banner()
                self._render_keys_list()
                self._show_keys_notice(f"✓ 已删除密钥「{key_name}」", tone="ok", duration=3.6)
                self._refresh_keys_list(spin=False, quiet=True)
            else:
                if status_code == 404:
                    self._keys_items = [item for item in self._keys_items if str(item.get("id") or "") != key_id]
                    if self._created_key_id and self._created_key_id == key_id:
                        self._dismiss_created_key_banner()
                self._render_keys_list()
                self._show_keys_notice(err, tone="error", duration=4.5)
                if status_code == 404:
                    self._refresh_keys_list(spin=False, quiet=True)

    @staticmethod
    def _format_key_expiry(expires_at: str | None) -> str:
        if not expires_at:
            return "永不过期"
        raw = str(expires_at).strip()
        try:
            dt_str = raw[:-1] + "+00:00" if raw.endswith("Z") else raw
            from datetime import datetime

            moment = datetime.fromisoformat(dt_str)
            now = datetime.now(moment.tzinfo)
            date_label = moment.strftime("%Y-%m-%d")
            if moment < now:
                return f"已过期 ({date_label})"
            return f"至 {date_label}"
        except ValueError:
            return raw[:10]

    def _render_keys_list(self) -> None:
        from System.Windows import (
            CornerRadius,
            FontWeights,
            GridLength,
            GridUnitType,
            HorizontalAlignment,
            TextTrimming,
            Thickness,
            VerticalAlignment,
            Visibility,
        )
        from System.Windows.Controls import Border, Button, ColumnDefinition, Grid, Orientation, StackPanel, TextBlock

        stack = self._el["KeysListStack"]
        stack.Children.Clear()
        self._key_copy_buttons.clear()

        count = len(self._keys_items)
        self._el["KeysTitleText"].Text = f"API 密钥 ({count})" if count > 0 else "API 密钥"

        if count == 0:
            self._el["KeysEmptyTitle"].Text = "当前还没有 API 密钥"
            self._el["KeysEmptySub"].Text = "点击右上角「+ 新建」即可立即创建推理密钥"
            self._el["KeysEmptyBox"].Visibility = Visibility.Visible
            return

        self._el["KeysEmptyBox"].Visibility = Visibility.Collapsed
        res = self.win.Resources
        ui_font = res["UiFont"]
        mono_font = res["MonoFont"]
        mini_btn_style = res["MiniPillBtn"]
        mini_danger_style = res["MiniDangerPillBtn"]
        del_icon_style = res["KeyDeleteBtn"]

        for item in self._keys_items:
            key_id = str(item.get("id") or "")
            name = str(item.get("name") or "未命名密钥")
            masked = str(item.get("masked_value") or "")
            if masked:
                masked = "••••" + (masked[-4:] if len(masked) > 8 else "")
            can_reveal = item.get("can_reveal") is True
            reqs = item.get("requests")
            toks = item.get("total_tokens")
            exp_text = self._format_key_expiry(item.get("expires_at"))
            is_confirming = bool(key_id and key_id == self._confirm_delete_key_id)
            is_deleting = bool(key_id and key_id == self._deleting_key_id)

            card = Border()
            card.CornerRadius = CornerRadius(12)
            card.SetResourceReference(Border.BackgroundProperty, "GlassWellFill")
            card.SetResourceReference(
                Border.BorderBrushProperty,
                "GlassDangerCardBorder" if (is_confirming or is_deleting) else "GlassWellBorder",
            )
            card.BorderThickness = Thickness(1)
            card.Padding = Thickness(10, 8, 10, 8)
            card.Margin = Thickness(0, 0, 0, 7)

            outer = StackPanel()

            top_row = Grid()
            c0 = ColumnDefinition()
            c0.Width = GridLength(1.0, GridUnitType.Star)
            c1 = ColumnDefinition()
            c1.Width = GridLength.Auto
            top_row.ColumnDefinitions.Add(c0)
            top_row.ColumnDefinitions.Add(c1)

            left_stack = StackPanel()
            left_stack.Orientation = Orientation.Horizontal
            left_stack.VerticalAlignment = VerticalAlignment.Center
            left_stack.Margin = Thickness(0, 0, 8, 0)

            name_tb = TextBlock()
            name_tb.Text = name
            name_tb.FontFamily = ui_font
            name_tb.FontSize = 12.2
            name_tb.FontWeight = FontWeights.SemiBold
            name_tb.TextTrimming = TextTrimming.CharacterEllipsis
            name_tb.MaxWidth = 112.0 if is_confirming else 132.0
            name_tb.VerticalAlignment = VerticalAlignment.Center
            name_tb.SetResourceReference(TextBlock.ForegroundProperty, "GlassTextPrimary")
            left_stack.Children.Add(name_tb)

            if masked and not is_confirming:
                badge = Border()
                badge.CornerRadius = CornerRadius(5)
                badge.Padding = Thickness(5, 1.5, 5, 1.5)
                badge.Margin = Thickness(6, 0, 0, 0)
                badge.VerticalAlignment = VerticalAlignment.Center
                badge.SetResourceReference(Border.BackgroundProperty, "GlassCodeBg")
                mask_tb = TextBlock()
                mask_tb.Text = masked
                mask_tb.FontFamily = mono_font
                mask_tb.FontSize = 10.2
                mask_tb.SetResourceReference(TextBlock.ForegroundProperty, "GlassTextSecondary")
                badge.Child = mask_tb
                left_stack.Children.Add(badge)

            Grid.SetColumn(left_stack, 0)
            top_row.Children.Add(left_stack)

            actions_stack = StackPanel()
            actions_stack.Orientation = Orientation.Horizontal
            actions_stack.VerticalAlignment = VerticalAlignment.Center

            if is_deleting:
                busy_btn = Button()
                busy_btn.Style = mini_danger_style
                busy_btn.Padding = Thickness(8, 2.5, 8, 2.5)
                busy_btn.Content = "删除中…"
                busy_btn.IsEnabled = False
                actions_stack.Children.Add(busy_btn)
            elif is_confirming:
                confirm_btn = Button()
                confirm_btn.Style = mini_danger_style
                confirm_btn.Padding = Thickness(8, 2.5, 8, 2.5)
                confirm_btn.Margin = Thickness(0, 0, 5, 0)
                confirm_btn.Content = "确认删除"
                confirm_btn.Click += (
                    lambda _s, _e, _kid=key_id, _kname=name: self._confirm_delete_key(_kid, _kname)
                )
                actions_stack.Children.Add(confirm_btn)

                cancel_btn = Button()
                cancel_btn.Style = mini_btn_style
                cancel_btn.Padding = Thickness(8, 2.5, 8, 2.5)
                cancel_btn.Content = "取消"
                cancel_btn.Click += lambda _s, _e: self._cancel_delete_confirm()
                actions_stack.Children.Add(cancel_btn)
            else:
                copy_btn = Button()
                copy_btn.Style = mini_btn_style
                copy_btn.Padding = Thickness(8, 2.5, 8, 2.5)
                copy_btn.VerticalAlignment = VerticalAlignment.Center
                if can_reveal:
                    copy_btn.Content = "复制"
                    copy_btn.Click += (
                        lambda _s, _e, _kid=key_id, _kname=name, _b=copy_btn: self._request_reveal_and_copy(
                            _kid, _kname, _b
                        )
                    )
                else:
                    copy_btn.Content = "不可查"
                    copy_btn.IsEnabled = False
                actions_stack.Children.Add(copy_btn)
                self._key_copy_buttons[key_id] = copy_btn

                if key_id:
                    del_btn = Button()
                    del_btn.Style = del_icon_style
                    del_btn.Margin = Thickness(5, 0, 0, 0)
                    del_btn.VerticalAlignment = VerticalAlignment.Center
                    del_btn.ToolTip = f"删除密钥「{name}」"
                    del_btn.Click += (
                        lambda _s, _e, _kid=key_id, _kname=name: self._arm_delete_key(_kid, _kname)
                    )
                    actions_stack.Children.Add(del_btn)

            Grid.SetColumn(actions_stack, 1)
            top_row.Children.Add(actions_stack)

            outer.Children.Add(top_row)

            sub_tb = TextBlock()
            sub_tb.FontFamily = ui_font
            sub_tb.FontSize = 10.6
            sub_tb.Margin = Thickness(0, 4, 0, 0)
            sub_tb.TextTrimming = TextTrimming.CharacterEllipsis
            sub_tb.HorizontalAlignment = HorizontalAlignment.Left
            if is_confirming:
                sub_tb.Text = "删除后不可恢复，使用此密钥的客户端将立即失效"
                sub_tb.SetResourceReference(TextBlock.ForegroundProperty, "GlassDangerFg")
            else:
                meta_parts: list[str] = []
                if reqs is not None:
                    meta_parts.append(f"{int(reqs):,} 次请求")
                if toks is not None:
                    meta_parts.append(f"{self._format_amount(int(toks))} Token")
                meta_parts.append(exp_text)
                sub_tb.Text = " · ".join(meta_parts)
                sub_tb.SetResourceReference(TextBlock.ForegroundProperty, "GlassTextMuted")
            outer.Children.Add(sub_tb)

            card.Child = outer
            stack.Children.Add(card)

    def _copy_exact_tokens(self) -> None:
        if not self._has_data:
            return
        try:
            from System.Windows import Clipboard

            Clipboard.SetText(str(self._current_used))
            self._copy_feedback_until = time.monotonic() + 2.0
            self._el["HeroSubLineText"].Text = f"✓ 已复制精确值 {self._current_used:,}"
            self._el["HeroSubLineText"].Foreground = self._solid_brush(self._palette()["copy_ok_fg"])
        except Exception:
            pass

    def _update_pin_button_visual(self) -> None:
        pal = self._palette()
        btn = self._el["BtnPin"]
        btn.ToolTip = "取消固定，移开后收起" if self.pinned else "固定展开，移开后保持显示"
        path = self._el["PinIconPath"]
        if self.pinned:
            btn.Background = self._solid_brush(pal["pin_active_bg"])
            btn.Foreground = self._solid_brush(pal["pin_active_fg"])
            path.Fill = self._solid_brush(pal["pin_active_fill"])
        else:
            btn.Background = self._solid_brush("#00000000")
            btn.Foreground = self._solid_brush(pal["icon_fg"])
            path.Fill = None

    def _toggle_pin(self) -> None:
        self.pinned = not self.pinned
        self._update_pin_button_visual()

    def _toggle_pin_from_menu(self) -> None:
        self.pinned = not self.pinned
        self._update_pin_button_visual()
        self._set_mode("expanded" if self.pinned else "compact")

    def _toggle_topmost(self) -> None:
        val = not bool(self.prefs.get("topmost", True))
        self.prefs["topmost"] = val
        self.win.Topmost = val
        self._save_prefs(self.prefs)
        self._set_toggle_visual("Topmost", val, animate=True)
        self._show_settings_notice("已开启始终置顶" if val else "已关闭始终置顶", error=False)

    def _toggle_snap(self) -> None:
        val = not bool(self.prefs.get("snap_to_top", True))
        self.prefs["snap_to_top"] = val
        self._save_prefs(self.prefs)
        self._set_toggle_visual("Snap", val, animate=True)
        self._show_settings_notice("已开启贴顶自动吸附" if val else "已关闭贴顶自动吸附", error=False)

    def _toggle_autostart(self) -> None:
        desired = not bool(self.prefs.get("autostart", False))
        err = self._apply_autostart(desired)
        if err:
            self._show_settings_notice(f"开机自启失败：{err}", error=True)
        else:
            self.prefs["autostart"] = desired
            self._save_prefs(self.prefs)
            self._set_toggle_visual("Autostart", desired, animate=True)
            self._show_settings_notice("已开启开机自动启动" if desired else "已关闭开机自动启动", error=False)

    def _show_settings_notice(self, text: str, *, error: bool) -> None:
        pal = self._palette()
        self._settings_notice = text
        self._settings_notice_color = pal["danger_fg"] if error else pal["link_fg"]
        self._settings_notice_until = time.monotonic() + (5.0 if error else 2.8)
        self._el["SettingsNoticeText"].Text = text
        self._el["SettingsNoticeText"].Foreground = self._solid_brush(self._settings_notice_color)

    # --------------------------------------------------------------- worker & state sync

    def _start_worker(self) -> None:
        if self._closed:
            return
        try:
            self.manager.start()
            self._local_error = ""
        except Exception as exc:
            self._local_error = f"无法启动平台同步进程：{exc}"

    def _reset_keys_cache(self) -> None:
        from System.Windows import Visibility

        self._keys_items = []
        self._keys_loaded = False
        self._keys_loading = False
        self._confirm_delete_key_id = ""
        self._deleting_key_id = ""
        self._key_copy_buttons.clear()
        if self._pending_api_req is not None:
            self.manager.cancel_api_request(self._pending_api_req["id"])
            self._pending_api_req = None
        if self._api_poll_timer is not None:
            self._api_poll_timer.Stop()
        self._dismiss_created_key_banner()
        if self._closed:
            return
        self._toggle_create_form(False)
        self._el["TxtNewKeyName"].Clear()
        self._el["KeysListStack"].Children.Clear()
        self._el["KeysTitleText"].Text = "API 密钥"
        self._el["KeysEmptyBox"].Visibility = Visibility.Visible
        self._el["KeysEmptyTitle"].Text = "请刷新密钥列表" if self._account_epoch else "等待账号同步"
        self._el["KeysEmptySub"].Text = ""
        self._show_keys_notice("", duration=0)

    def _reconnect(self) -> None:
        self._account_epoch = ""
        self._reset_usage_baseline()
        self._reset_keys_cache()
        self.manager.stop()
        self._start_worker()
        self._poll_state(force=True)

    def _manual_refresh(self) -> None:
        self._spin_refresh_icon()
        if not self.manager.running():
            self._reconnect()
        else:
            self.manager.request_refresh()

    def _relogin(self) -> None:
        self._relogin_epoch = str(self._last_worker_state.get("account_epoch") or self._relogin_epoch)
        self._account_epoch = ""
        self._reset_usage_baseline()
        self._reset_keys_cache()
        if not self.manager.running():
            self._reconnect()
        else:
            self.manager.request_relogin()
        self._show_settings_notice("已打开平台登录窗口，请重新登录", error=False)

    def _action_button(self) -> None:
        status = self._current_status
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

    def _reset_usage_baseline(self) -> None:
        self._seen_usage_key = None
        if self._pulse_active:
            self._hide_pulse_badge()

    def _snapshot(self) -> tuple[str, str, dict[str, Any] | None, bool, bool]:
        self._last_worker_state = self.manager.read_state()
        return sync_snapshot(
            self._last_worker_state,
            running=self.manager.running(),
            preview=not self._start_worker_enabled,
            local_error=self._local_error,
            age_seconds=self._age_seconds,
        )

    def _poll_state(self, *, force: bool = False) -> None:
        from System.Windows import Visibility

        if self._closed:
            return
        pal = self._palette()
        now = time.monotonic()
        if self._settings_notice and now >= self._settings_notice_until:
            self._settings_notice = ""
            self._el["SettingsNoticeText"].Text = f"平台：{_platform_host()}"
            self._el["SettingsNoticeText"].Foreground = self._solid_brush(pal["text_muted"])
        if self._copy_feedback_until > 0 and now >= self._copy_feedback_until:
            self._copy_feedback_until = 0.0
            if self._has_data:
                self._render_displayed_tokens(self._current_used)
        if self._base_url_copy_until > 0 and now >= self._base_url_copy_until:
            self._base_url_copy_until = 0.0
            self._el["BtnCopyBaseUrl"].Content = "复制"
        if self._keys_notice_until > 0 and now >= self._keys_notice_until:
            self._keys_notice_until = 0.0
            self._el["KeysNoticeText"].Text = "点击「复制」获取完整密钥，点击右侧图标可删除"
            self._el["KeysNoticeText"].Foreground = self._solid_brush(pal["text_muted"])

        status, message, data, fresh, _running = self._snapshot()
        epoch = str(self._last_worker_state.get("account_epoch") or "")
        # Until the worker acknowledges re-login, the previous snapshot may still be fresh.
        if _running and epoch and epoch == self._relogin_epoch:
            status, message, data, fresh = "login_required", "正在切换账号…", None, False
        elif epoch:
            self._relogin_epoch = ""
        account = epoch if fresh and status == "logged_in" and _running else ""
        if account != self._account_epoch:
            self._account_epoch = account
            self._reset_keys_cache()
            self._reset_usage_baseline()
        elif not fresh:
            self._reset_usage_baseline()
        self._current_status = status
        self._current_fresh = fresh
        last_sync = self._format_time(self._last_worker_state.get("last_success_at"))
        sig = (
            self.theme,
            status,
            message,
            fresh,
            last_sync,
            account,
            data.get("daily_token_used") if data else None,
            data.get("daily_token_limit") if data else None,
            data.get("daily_request_used") if data else None,
            data.get("monthly_token_used") if data else None,
            data.get("daily_input_tokens") if data else None,
            data.get("daily_output_tokens") if data else None,
            data.get("daily_cached_input_tokens") if data else None,
            data.get("unlimited") if data else None,
            data.get("display_name") if data else None,
            data.get("usage_day") if data else None,
        )
        if not force and sig == self._last_data_sig:
            return
        self._last_data_sig = sig

        has_data = data is not None
        had_data = self._has_data
        self._has_data = has_data

        warn_level = "normal"
        unlimited = False
        used = 0
        display_limit: int | None = None
        if data is not None:
            used = int(data.get("daily_token_used") or 0)
            limit = data.get("daily_token_limit")
            unlimited = bool(data.get("unlimited", False))
            display_limit = None if unlimited or limit is None else int(limit)
            if display_limit is not None and display_limit > 0:
                pct = (used / display_limit) * 100.0
                warn_th = int(data.get("warning_threshold_percent") or 80)
                crit_th = int(data.get("critical_threshold_percent") or 95)
                if not fresh:
                    warn_level = "stale"
                elif pct >= crit_th:
                    warn_level = "critical"
                elif pct >= warn_th:
                    warn_level = "warn"
            else:
                unlimited = True
                warn_level = "normal" if fresh else "stale"

        self._current_used = used
        self._current_limit = display_limit
        self._current_unlimited = unlimited

        if status == "logged_in":
            bucket = "critical" if warn_level == "critical" else ("warn" if warn_level == "warn" else "normal")
        elif status in ("starting", "login_required", "stale", "no_data"):
            bucket = "warn"
        else:
            bucket = "critical"
        self._current_warn_bucket = bucket
        self._apply_status_palette(bucket)

        st_short = STATUS_LABELS.get(status, "同步中")
        self._el["SettingsStatusText"].Text = f"● {st_short}"
        self._el["KeysStatusText"].Text = f"● {st_short}"
        self._el["BtnKeysToggleCreate"].IsEnabled = bool(account)
        resolved_base = openai_base_url()
        if resolved_base != self._base_url_text:
            self._base_url_text = resolved_base
            self._el["KeysBaseUrlText"].Text = resolved_base

        indeterminate = status in ("starting", "login_required") and not has_data
        self._set_indeterminate_ring(indeterminate)

        if data is not None:
            self._el["DataBody"].Visibility = Visibility.Visible
            self._el["EmptyBody"].Visibility = Visibility.Collapsed

            requests = int(data.get("daily_request_used") or 0)
            monthly_used = int(data.get("monthly_token_used") or 0)
            usage_day = str(data.get("usage_day") or "")
            display_name = str(data.get("display_name") or "").strip()

            self._el["HeaderSubRun"].Text = f"  ·  {display_name}" if display_name else "  今日用量"
            num_brush = self._solid_brush(pal["text_primary"] if fresh else pal["text_secondary"])
            self._el["CompactNumRun"].Foreground = num_brush
            self._el["HeroNumRun"].Foreground = num_brush

            rolled = False
            if fresh and self._seen_usage_key is not None:
                prev_day, prev_name, prev_used = self._seen_usage_key
                if prev_day == usage_day and prev_name == display_name and used != prev_used:
                    self._start_number_roll(prev_used, used)
                    rolled = True
                    if used > prev_used:
                        delta = used - prev_used
                        self._show_pulse_badge(f"+{self._format_amount(delta)}")
            if fresh:
                self._seen_usage_key = (usage_day, display_name, used)

            if not rolled:
                self._roll_active = False
                self._roll_timer.Stop()
                self._render_displayed_tokens(used)

            self._render_io_breakdown(
                data.get("daily_input_tokens"),
                data.get("daily_output_tokens"),
                data.get("daily_cached_input_tokens"),
            )

            if unlimited or display_limit is None or display_limit <= 0:
                self._el["CompactBadgeText"].Text = "延迟" if status == "stale" else "不限量"
                self._el["BigRingText"].Text = "∞"
                self._el["BigRingText"].FontSize = 20.0
                self._el["MetricLimitNum"].Text = "不限量"
                self._el["MetricLimitUnit"].Text = ""
                if not indeterminate:
                    self._update_arc_geometry(self._el["MiniRingArc"], 11.0, 11.0, 8.4, 0.0)
                self._update_arc_geometry(self._el["BigRingArc"], 33.0, 33.0, 28.2, 0.0)
            else:
                self._el["BigRingText"].FontSize = 13.0
                lim_num, lim_unit = self._format_amount_parts(display_limit)
                self._el["MetricLimitNum"].Text = lim_num
                self._el["MetricLimitUnit"].Text = f" {lim_unit}" if lim_unit else ""

            self._el["MetricReqNum"].Text = f"{requests:,}"
            if monthly_used > 0:
                m_num, m_unit = self._format_amount_parts(monthly_used)
                self._el["MetricThirdLabel"].Text = "本月累计"
                self._el["MetricThirdNum"].Text = m_num
                self._el["MetricThirdUnit"].Text = f" {m_unit}" if m_unit else ""
            else:
                self._el["MetricThirdLabel"].Text = "同步状态"
                self._el["MetricThirdNum"].Text = "实时" if fresh else st_short
                self._el["MetricThirdUnit"].Text = ""
        else:
            self._roll_active = False
            self._roll_timer.Stop()
            self._render_io_breakdown(None, None, None)
            self._el["DataBody"].Visibility = Visibility.Collapsed
            self._el["EmptyBody"].Visibility = Visibility.Visible
            self._el["HeaderSubRun"].Text = "  今日用量"
            if not indeterminate:
                self._el["MiniRingArc"].Data = None

            compact_copy = {
                "login_required": ("请登录平台", pal["stale_fg"], "待登录"),
                "no_data": ("暂无数据", pal["stale_fg"], "重试中"),
                "starting": ("连接中…", pal["text_secondary"], "同步中"),
                "worker_down": ("同步已断开", pal["danger_fg"], "已断开"),
            }.get(status, ("同步异常", pal["danger_fg"], "异常"))
            self._el["CompactNumRun"].Text = compact_copy[0]
            self._el["CompactNumRun"].Foreground = self._solid_brush(compact_copy[1])
            self._el["CompactUnitRun"].Text = ""
            self._el["CompactBadgeText"].Text = compact_copy[2]

            if status == "login_required":
                h_txt, d_txt, cta = (
                    "需要登录学校平台账号",
                    "登录成功后将自动隐藏登录窗并实时显示今日 Token",
                    "打开平台登录窗口",
                )
            elif status == "no_data":
                h_txt, d_txt, cta = NO_DATA_COPY
            elif status == "worker_down":
                h_txt, d_txt, cta = (
                    "平台同步进程未运行",
                    message or "点击下方按钮重新启动平台同步组件",
                    "重新连接同步进程",
                )
            elif status == "error":
                h_txt, d_txt, cta = (
                    "读取平台用量遇到问题",
                    message or "软件会自动重试，也可手动打开登录窗检查",
                    "显示平台登录窗口",
                )
            else:
                h_txt, d_txt, cta = (
                    "正在连接 AIMS 平台…",
                    "已保存登录态会自动恢复，无需重复输入密码",
                    "立即刷新同步",
                )
            self._el["EmptyHeadline"].Text = h_txt
            self._el["EmptyDetail"].Text = d_txt
            self._el["BtnPrimaryAction"].Content = cta

        if status == "worker_down":
            act_label = "重新连接"
        elif status in ("login_required", "error"):
            act_label = "显示登录窗口"
        else:
            act_label = "立即同步"
        self._el["BtnFooterAction"].Content = act_label

        if status == "logged_in" and fresh:
            f_txt = f"已同步 · {last_sync}" if last_sync else "已登录 · 自动同步中"
            f_col = pal["text_muted"]
        elif status == "login_required":
            f_txt, f_col = "等待完成平台登录…", pal["stale_fg"]
        elif status == "no_data":
            f_txt, f_col = message, pal["stale_fg"]
        elif status == "stale":
            f_txt = f"同步延迟（上次 {last_sync}）" if last_sync else "同步暂时延迟"
            f_col = pal["stale_fg"]
        elif status == "worker_down":
            f_txt, f_col = "后台同步进程已停止", pal["danger_fg"]
        elif status == "error":
            f_txt, f_col = message or "同步遇到问题，正在重试", pal["danger_fg"]
        else:
            f_txt, f_col = message or "正在检查平台登录态…", pal["text_muted"]

        self._footer_normal_text = f_txt
        self._footer_normal_color = f_col
        if self._footer_hover_override is None:
            self._el["FooterStatusText"].Text = f_txt
            self._el["FooterStatusText"].Foreground = self._solid_brush(f_col)

        if had_data != has_data and self.mode == "expanded":
            self._apply_current_shell_target(expanding=True)

    # --------------------------------------------------------------- teardown

    def _cleanup(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._reset_keys_cache()
        for timer in (
            self._hover_expand_timer,
            self._hover_collapse_timer,
            self._pulse_end_timer,
            self._roll_timer,
            self._poll_timer,
            self._api_poll_timer,
        ):
            try:
                if timer is not None:
                    timer.Stop()
            except Exception:
                pass
        try:
            self.manager.stop()
        except Exception:
            pass

    def close(self) -> None:
        self._cleanup()
        try:
            if self.win is not None:
                self.win.Close()
        except Exception:
            pass
