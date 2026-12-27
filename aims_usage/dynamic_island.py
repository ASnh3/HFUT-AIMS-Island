"""High-FPS Apple Dynamic Island renderer, spring physics, and Win32 layered surface.

Performance architecture:
- Fixed-size per-pixel alpha layered canvas: zero DIB reallocation and zero
  root.geometry() churn during morph animations; alpha==0 pixels stay 100%
  click-through in Windows DWM.
- 9-patch pre-blurred shell cache: full 2x supersampled rounded obsidian body +
  dual-layer Gaussian drop shadow stitched in ~0.25 ms for any dynamic (W, H, R).
- Cached local 2x supersampled sprites (icons, ring gauges, toggles) + cached
  expanded/settings content layers: morph animations only composite pre-rendered
  layers with fast alpha LUT, keeping total frame time around 1.5-3.0 ms (~100 FPS).
- Zero-copy position-only UpdateLayeredWindow move during drag (~0.03 ms).
"""

from __future__ import annotations

import ctypes
import math
import os
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .sync_status import NO_DATA_COPY, STATUS_LABELS


# --------------------------------------------------------------------------- color palette

ISLAND_BG = (20, 30, 48, 212)
ISLAND_CARD = (38, 54, 82, 168)
ISLAND_CARD_HOVER = (52, 74, 110, 194)
ISLAND_BTN_HOVER = (255, 255, 255, 42)
ISLAND_CLOSE_HOVER = (251, 113, 133, 68)
ISLAND_PIN_ACTIVE_BG = (56, 189, 248, 66)
ISLAND_BORDER_TOP = (255, 255, 255, 118)
ISLAND_INNER_BORDER = (186, 230, 253, 52)
ISLAND_DIVIDER = (255, 255, 255, 32)

TEXT_PRIMARY = (244, 248, 255, 255)
TEXT_SECONDARY = (194, 209, 230, 255)
TEXT_MUTED = (142, 162, 190, 255)

APPLE_BLUE = (71, 163, 255, 255)
APPLE_BLUE_SOFT = (56, 155, 255, 56)
APPLE_BLUE_PILL = (14, 122, 244, 242)
APPLE_BLUE_PILL_HOVER = (72, 168, 255, 248)
APPLE_GREEN = (52, 211, 153, 255)
APPLE_GREEN_SOFT = (52, 211, 153, 52)
APPLE_AMBER = (251, 191, 36, 255)
APPLE_AMBER_SOFT = (251, 191, 36, 52)
APPLE_RED = (251, 113, 133, 255)
APPLE_RED_SOFT = (251, 113, 133, 52)
TRACK_BG = (255, 255, 255, 38)
TOGGLE_OFF = (72, 86, 112, 210)

# Logical padding for soft drop shadow & spring bounce headroom
PAD_LEFT = 26
PAD_RIGHT = 26
PAD_TOP = 12
PAD_BOTTOM = 28

COMPACT_W = 236.0
COMPACT_H = 38.0
COMPACT_PEEK_W = 246.0
COMPACT_PEEK_H = 40.0
PULSE_W = 312.0
PULSE_H = 40.0
EXPANDED_W = 380.0
EXPANDED_H = 248.0
EXPANDED_EMPTY_H = 208.0
SETTINGS_W = 380.0
SETTINGS_H = 290.0

# Fixed logical canvas covers maximum state + spring bounce overshoot
MAX_CANVAS_W = int(SETTINGS_W + PAD_LEFT + PAD_RIGHT + 20)
MAX_CANVAS_H = int(SETTINGS_H + PAD_TOP + PAD_BOTTOM + 20)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def _with_alpha(color: tuple[int, int, int, int], factor: float) -> tuple[int, int, int, int]:
    return (color[0], color[1], color[2], int(round(_clamp(color[3] * factor, 0, 255))))


_ALPHA_LUT_CACHE: dict[int, list[int]] = {}


def _scale_image_alpha(img: Image.Image, alpha: float) -> Image.Image:
    """Fast alpha-only scaling using cached 256-entry LUT (~0.15ms)."""
    if alpha >= 0.995:
        return img
    step = max(0, min(100, int(round(alpha * 100))))
    lut = _ALPHA_LUT_CACHE.get(step)
    if lut is None:
        factor = step / 100.0
        lut = [int(round(i * factor)) for i in range(256)]
        _ALPHA_LUT_CACHE[step] = lut
    out = img.copy()
    a = out.getchannel("A").point(lut)
    out.putalpha(a)
    return out


# --------------------------------------------------------------------------- spring physics


@dataclass
class SpringValue:
    """Critically/under-damped spring for fluid Apple-like motion."""

    value: float
    target: float = 0.0
    velocity: float = 0.0
    stiffness: float = 300.0
    damping: float = 25.0
    epsilon: float = 0.15

    def __post_init__(self) -> None:
        if self.target == 0.0 and self.value != 0.0:
            self.target = self.value

    def snap(self, value: float) -> None:
        self.value = value
        self.target = value
        self.velocity = 0.0

    def step(self, dt: float) -> bool:
        """Advance spring by dt seconds. Returns True if still moving."""
        dt = min(max(dt, 0.001), 0.035)
        sub_dt = dt * 0.5
        for _ in range(2):
            force = (self.target - self.value) * self.stiffness
            accel = force - self.velocity * self.damping
            self.velocity += accel * sub_dt
            self.value += self.velocity * sub_dt
        if abs(self.target - self.value) < self.epsilon and abs(self.velocity) < self.epsilon * 4.0:
            self.value = self.target
            self.velocity = 0.0
            return False
        return True


class IslandAnimator:
    """Manages all morph, toggle, progress, and live-pulse animations."""

    def __init__(self) -> None:
        self.width = SpringValue(COMPACT_W, COMPACT_W, stiffness=330.0, damping=25.0, epsilon=0.20)
        self.height = SpringValue(COMPACT_H, COMPACT_H, stiffness=330.0, damping=25.0, epsilon=0.20)
        self.radius = SpringValue(COMPACT_H / 2.0, COMPACT_H / 2.0, stiffness=330.0, damping=27.0, epsilon=0.18)
        self.expand_t = SpringValue(0.0, 0.0, stiffness=280.0, damping=29.0, epsilon=0.005)
        self.settings_t = SpringValue(0.0, 0.0, stiffness=310.0, damping=31.0, epsilon=0.005)
        self.pulse_t = SpringValue(0.0, 0.0, stiffness=300.0, damping=25.0, epsilon=0.005)
        self.progress = SpringValue(0.0, 0.0, stiffness=180.0, damping=25.0, epsilon=0.001)
        self.toggle_topmost = SpringValue(1.0, 1.0, stiffness=380.0, damping=30.0, epsilon=0.005)
        self.toggle_snap = SpringValue(1.0, 1.0, stiffness=380.0, damping=30.0, epsilon=0.005)
        self.toggle_autostart = SpringValue(0.0, 0.0, stiffness=380.0, damping=30.0, epsilon=0.005)
        self.pos_x = SpringValue(0.0, 0.0, stiffness=360.0, damping=30.0, epsilon=0.25)
        self.pos_y = SpringValue(0.0, 0.0, stiffness=360.0, damping=30.0, epsilon=0.25)
        self.pos_animating = False

    def set_mode_targets(
        self,
        *,
        mode: str,
        has_data: bool,
        hover_peek: bool,
        pulse_active: bool,
    ) -> None:
        if mode == "settings":
            self._configure_morph_feel(expanding=True)
            self.width.target = SETTINGS_W
            self.height.target = SETTINGS_H
            self.radius.target = 28.0
            self.expand_t.target = 1.0
            self.settings_t.target = 1.0
            self.pulse_t.target = 0.0
        elif mode == "expanded":
            self._configure_morph_feel(expanding=True)
            self.width.target = EXPANDED_W
            self.height.target = EXPANDED_H if has_data else EXPANDED_EMPTY_H
            self.radius.target = 28.0
            self.expand_t.target = 1.0
            self.settings_t.target = 0.0
            self.pulse_t.target = 0.0
        else:
            self._configure_morph_feel(expanding=False)
            if pulse_active:
                self.width.target = PULSE_W
                self.height.target = PULSE_H
                self.radius.target = PULSE_H / 2.0
                self.pulse_t.target = 1.0
            elif hover_peek:
                self.width.target = COMPACT_PEEK_W
                self.height.target = COMPACT_PEEK_H
                self.radius.target = COMPACT_PEEK_H / 2.0
                self.pulse_t.target = 0.0
            else:
                self.width.target = COMPACT_W
                self.height.target = COMPACT_H
                self.radius.target = COMPACT_H / 2.0
                self.pulse_t.target = 0.0
            self.expand_t.target = 0.0
            self.settings_t.target = 0.0

    def _configure_morph_feel(self, *, expanding: bool) -> None:
        if expanding:
            self.width.stiffness, self.width.damping = 340.0, 23.5
            self.height.stiffness, self.height.damping = 325.0, 23.0
        else:
            self.width.stiffness, self.width.damping = 370.0, 29.5
            self.height.stiffness, self.height.damping = 370.0, 29.5

    def step(self, dt: float) -> bool:
        moving = False
        for spring in (
            self.width,
            self.height,
            self.radius,
            self.expand_t,
            self.settings_t,
            self.pulse_t,
            self.progress,
            self.toggle_topmost,
            self.toggle_snap,
            self.toggle_autostart,
        ):
            if spring.step(dt):
                moving = True
        if self.pos_animating:
            mx = self.pos_x.step(dt)
            my = self.pos_y.step(dt)
            if mx or my:
                moving = True
            else:
                self.pos_animating = False
        return moving


# --------------------------------------------------------------------------- view model


@dataclass
class IslandViewModel:
    status: str = "starting"
    message: str = "正在连接平台账号…"
    used_compact: str = "…"
    used_exact: str = ""
    limit_compact: str = ""
    limit_exact: str = ""
    percent_text: str = ""
    percent_short: str = ""
    progress_fraction: float = 0.0
    unlimited: bool = False
    requests_text: str = "— 次"
    io_hint: str = ""
    monthly_hint: str = ""
    display_name: str = ""
    last_sync_text: str = ""
    platform_host: str = ""
    has_data: bool = False
    fresh: bool = False
    warn_level: str = "normal"  # "normal" | "warn" | "critical" | "stale"
    pinned: bool = False
    mode: str = "compact"  # "compact" | "expanded" | "settings"
    hover_id: str | None = None
    show_tooltip: bool = False
    delta_text: str = ""
    pulse_active: bool = False
    topmost: bool = True
    snap_to_top: bool = True
    autostart: bool = False
    settings_notice: str = ""
    settings_notice_is_error: bool = False
    breath_phase: float = 0.0
    spin_angle: float = 0.0
    refresh_spin: float = 0.0


@dataclass
class RenderResult:
    image: Image.Image
    hits: dict[str, tuple[float, float, float, float]] = field(default_factory=dict)
    island_rect: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    logical_width: int = 0
    logical_height: int = 0
    scale: float = 1.0


# --------------------------------------------------------------------------- font & text helpers


class FontBank:
    """Loads crisp Windows Segoe UI (digits/Latin) + Microsoft YaHei (CJK) fonts."""

    def __init__(self) -> None:
        win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        self._latin_regular = self._first_existing(
            [win_fonts / "SegUIVar.ttf", win_fonts / "segoeui.ttf", win_fonts / "arial.ttf"]
        )
        self._latin_bold = self._first_existing(
            [win_fonts / "segoeuib.ttf", win_fonts / "SegUIVar.ttf", win_fonts / "arialbd.ttf"]
        )
        self._latin_semibold = self._first_existing(
            [win_fonts / "seguisb.ttf", win_fonts / "segoeuib.ttf", win_fonts / "SegUIVar.ttf", win_fonts / "segoeui.ttf"]
        )
        self._cjk_regular = self._first_existing(
            [win_fonts / "msyh.ttc", win_fonts / "Deng.ttf", win_fonts / "simhei.ttf"]
        )
        self._cjk_bold = self._first_existing(
            [win_fonts / "msyhbd.ttc", win_fonts / "Dengb.ttf", win_fonts / "msyh.ttc", win_fonts / "simhei.ttf"]
        )
        self._cache: dict[tuple[str, str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}
        self._bbox_cache: dict[tuple[str, str, int], tuple[int, int]] = {}

    @staticmethod
    def _first_existing(candidates: list[Path]) -> Path | None:
        for path in candidates:
            if path.exists():
                return path
        return None

    def get(self, family: str, weight: str, px_size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
        px_size = max(8, int(round(px_size)))
        key = (family, weight, px_size)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        if family == "cjk":
            path = self._cjk_bold if weight in ("bold", "semibold") else self._cjk_regular
        else:
            if weight == "bold":
                path = self._latin_bold
            elif weight == "semibold":
                path = self._latin_semibold
            else:
                path = self._latin_regular
        font: ImageFont.FreeTypeFont | ImageFont.ImageFont
        if path is not None:
            try:
                font = ImageFont.truetype(str(path), px_size)
            except OSError:
                font = ImageFont.load_default()
        else:
            font = ImageFont.load_default()
        self._cache[key] = font
        return font

    def get_ink_bounds(self, family: str, weight: str, px_size: int) -> tuple[int, int]:
        px_size = max(8, int(round(px_size)))
        key = (family, weight, px_size)
        cached = self._bbox_cache.get(key)
        if cached is not None:
            return cached
        font = self.get(family, weight, px_size)
        sample = "万日" if family == "cjk" else "0H"
        try:
            bbox = font.getbbox(sample)
            bounds = (int(bbox[1]), int(bbox[3]))
        except Exception:
            bounds = (0, px_size)
        self._bbox_cache[key] = bounds
        return bounds


def _is_cjk_char(ch: str) -> bool:
    code = ord(ch)
    return (
        0x2E80 <= code <= 0x9FFF
        or 0xF900 <= code <= 0xFAFF
        or 0xFE30 <= code <= 0xFE4F
        or 0xFF00 <= code <= 0xFFEF
        or ch in "·—…“”‘’，。：！？（）【】《》"
    )


def _split_runs(text: str) -> list[tuple[str, str]]:
    if not text:
        return []
    runs: list[tuple[str, str]] = []
    cur_family = "cjk" if _is_cjk_char(text[0]) else "latin"
    buf = [text[0]]
    for ch in text[1:]:
        fam = "cjk" if _is_cjk_char(ch) else "latin"
        if fam == cur_family:
            buf.append(ch)
        else:
            runs.append((cur_family, "".join(buf)))
            cur_family = fam
            buf = [ch]
    runs.append((cur_family, "".join(buf)))
    return runs


def measure_mixed_text(
    fonts: FontBank,
    text: str,
    px_size: float,
    weight: str = "regular",
) -> tuple[float, float]:
    if not text:
        return 0.0, px_size
    total_w = 0.0
    max_h = px_size
    cjk_size = max(8, int(round(px_size * 0.92)))
    latin_size = max(8, int(round(px_size)))
    for fam, chunk in _split_runs(text):
        font = fonts.get(fam, weight, cjk_size if fam == "cjk" else latin_size)
        try:
            total_w += font.getlength(chunk)
        except AttributeError:
            bbox = font.getbbox(chunk)
            total_w += bbox[2] - bbox[0]
    return total_w, max_h


def truncate_mixed_text(
    fonts: FontBank,
    text: str,
    px_size: float,
    max_width: float,
    weight: str = "regular",
) -> str:
    if not text or max_width <= 8:
        return ""
    width, _ = measure_mixed_text(fonts, text, px_size, weight)
    if width <= max_width:
        return text
    ellipsis = "…"
    low, high = 0, len(text)
    best = ellipsis
    while low <= high:
        mid = (low + high) // 2
        candidate = text[:mid].rstrip() + ellipsis
        w, _ = measure_mixed_text(fonts, candidate, px_size, weight)
        if w <= max_width:
            best = candidate
            low = mid + 1
        else:
            high = mid - 1
    return best


def draw_mixed_text(
    draw: ImageDraw.ImageDraw,
    fonts: FontBank,
    xy: tuple[float, float],
    text: str,
    px_size: float,
    fill: tuple[int, int, int, int],
    *,
    weight: str = "regular",
    anchor_x: str = "left",
    anchor_y: str = "top",
    max_width: float | None = None,
) -> float:
    """Draw mixed Latin/digit + CJK text with visually centered ink alignment."""
    if not text or fill[3] <= 2:
        return 0.0
    if max_width is not None:
        text = truncate_mixed_text(fonts, text, px_size, max_width, weight)
    total_w, _ = measure_mixed_text(fonts, text, px_size, weight)
    x, y = xy
    if anchor_x == "center":
        x -= total_w * 0.5
    elif anchor_x == "right":
        x -= total_w

    lat_sz = max(8, int(round(px_size)))
    cjk_sz = max(8, int(round(px_size * 0.92)))
    latin_font = fonts.get("latin", weight, lat_sz)
    cjk_font = fonts.get("cjk", weight, cjk_sz)
    l_top, l_bot = fonts.get_ink_bounds("latin", weight, lat_sz)
    c_top, c_bot = fonts.get_ink_bounds("cjk", weight, cjk_sz)

    l_h = max(1.0, float(l_bot - l_top))
    c_h = max(1.0, float(c_bot - c_top))
    if anchor_y == "center":
        lat_y = y - (l_top + l_bot) * 0.5
        cjk_y = y - (c_top + c_bot) * 0.5
    elif anchor_y == "bottom":
        lat_y = y - l_bot
        cjk_y = y - c_bot
    else:
        lat_y = y - l_top
        cjk_y = y - c_top + (l_h - c_h) * 0.5

    cur_x = x
    for fam, chunk in _split_runs(text):
        font = cjk_font if fam == "cjk" else latin_font
        draw_y = cjk_y if fam == "cjk" else lat_y
        draw.text((cur_x, draw_y), chunk, font=font, fill=fill)
        try:
            cur_x += font.getlength(chunk)
        except AttributeError:
            bbox = font.getbbox(chunk)
            cur_x += bbox[2] - bbox[0]
    return total_w


# --------------------------------------------------------------------------- local 2x vector sprites


def _draw_refresh_icon(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r: float,
    color: tuple[int, int, int, int],
    stroke: float,
    angle_deg: float = 0.0,
) -> None:
    box = (cx - r, cy - r, cx + r, cy + r)
    w = max(1, int(round(stroke)))
    start = -30.0 + angle_deg
    end = 250.0 + angle_deg
    draw.arc(box, start=start, end=end, fill=color, width=w)
    rad = math.radians(start)
    ring_r = r - stroke * 0.5
    ax = cx + ring_r * math.cos(rad)
    ay = cy + ring_r * math.sin(rad)
    tx = -math.sin(rad)
    ty = math.cos(rad)
    nx = math.cos(rad)
    ny = math.sin(rad)
    head = r * 0.56
    p1 = (ax + tx * head * 0.35, ay + ty * head * 0.35)
    p2 = (ax - tx * head * 0.65 + nx * head * 0.55, ay - ty * head * 0.65 + ny * head * 0.55)
    p3 = (ax - tx * head * 0.65 - nx * head * 0.55, ay - ty * head * 0.65 - ny * head * 0.55)
    draw.polygon([p1, p2, p3], fill=color)


def _draw_pin_icon(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r: float,
    color: tuple[int, int, int, int],
    stroke: float,
    filled: bool = False,
) -> None:
    w = max(1, int(round(stroke)))
    draw.line((cx - r * 0.48, cy - r * 0.82, cx + r * 0.48, cy - r * 0.82), fill=color, width=w)
    body = [
        (cx - r * 0.34, cy - r * 0.76),
        (cx + r * 0.34, cy - r * 0.76),
        (cx + r * 0.42, cy - r * 0.08),
        (cx + r * 0.68, cy + r * 0.16),
        (cx - r * 0.68, cy + r * 0.16),
        (cx - r * 0.42, cy - r * 0.08),
    ]
    if filled:
        draw.polygon(body, fill=color)
    else:
        draw.polygon(body, outline=color, width=w)
    draw.line((cx, cy + r * 0.16, cx, cy + r * 0.90), fill=color, width=w)


def _draw_gear_icon(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r: float,
    color: tuple[int, int, int, int],
    stroke: float,
) -> None:
    w = max(1, int(round(stroke)))
    inner = r * 0.42
    mid = r * 0.72
    outer = r * 0.98
    draw.ellipse((cx - inner, cy - inner, cx + inner, cy + inner), outline=color, width=w)
    draw.ellipse((cx - mid, cy - mid, cx + mid, cy + mid), outline=color, width=w)
    for i in range(6):
        ang = math.radians(i * 60.0 + 30.0)
        x1 = cx + mid * 0.92 * math.cos(ang)
        y1 = cy + mid * 0.92 * math.sin(ang)
        x2 = cx + outer * math.cos(ang)
        y2 = cy + outer * math.sin(ang)
        draw.line((x1, y1, x2, y2), fill=color, width=max(w, int(round(stroke * 1.15))))


def _draw_close_icon(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r: float,
    color: tuple[int, int, int, int],
    stroke: float,
) -> None:
    w = max(1, int(round(stroke)))
    d = r * 0.68
    draw.line((cx - d, cy - d, cx + d, cy + d), fill=color, width=w)
    draw.line((cx + d, cy - d, cx - d, cy + d), fill=color, width=w)


def _draw_back_icon(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    r: float,
    color: tuple[int, int, int, int],
    stroke: float,
) -> None:
    w = max(1, int(round(stroke)))
    pts = [
        (cx + r * 0.35, cy - r * 0.68),
        (cx - r * 0.38, cy),
        (cx + r * 0.35, cy + r * 0.68),
    ]
    draw.line(pts, fill=color, width=w, joint="curve")


def _draw_ring_gauge(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    radius: float,
    thickness: float,
    fraction: float,
    accent: tuple[int, int, int, int],
    track: tuple[int, int, int, int],
    *,
    indeterminate: bool = False,
    spin_angle: float = 0.0,
) -> None:
    box = (cx - radius, cy - radius, cx + radius, cy + radius)
    w = max(2, int(round(thickness)))
    draw.ellipse(box, outline=track, width=w)

    if indeterminate:
        start = -90.0 + spin_angle
        end = start + 115.0
        draw.arc(box, start=start, end=end, fill=accent, width=w)
        ring_mid = radius - thickness * 0.5
        cap_r = thickness * 0.48
        for deg in (start, end):
            rad = math.radians(deg)
            px = cx + ring_mid * math.cos(rad)
            py = cy + ring_mid * math.sin(rad)
            draw.ellipse((px - cap_r, py - cap_r, px + cap_r, py + cap_r), fill=accent)
        return

    frac = _clamp(fraction, 0.0, 1.0)
    if frac <= 0.002:
        return
    start = -90.0
    sweep = max(4.0, frac * 360.0)
    end = start + sweep
    draw.arc(box, start=start, end=end, fill=accent, width=w)
    if sweep < 355.0:
        cap_r = thickness * 0.48
        ring_mid = radius - thickness * 0.5
        for deg in (start, end):
            rad = math.radians(deg)
            px = cx + ring_mid * math.cos(rad)
            py = cy + ring_mid * math.sin(rad)
            draw.ellipse((px - cap_r, py - cap_r, px + cap_r, py + cap_r), fill=accent)


def _draw_ios_toggle(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    w: float,
    h: float,
    progress: float,
) -> None:
    t = _clamp(progress, 0.0, 1.0)
    r = h * 0.5
    bg = (
        int(round(_lerp(TOGGLE_OFF[0], APPLE_GREEN[0], t))),
        int(round(_lerp(TOGGLE_OFF[1], APPLE_GREEN[1], t))),
        int(round(_lerp(TOGGLE_OFF[2], APPLE_GREEN[2], t))),
        255,
    )
    draw.rounded_rectangle((x, y, x + w, y + h), radius=r, fill=bg)
    pad = h * 0.11
    knob_d = h - pad * 2.0
    knob_x = _lerp(x + pad, x + w - pad - knob_d, t)
    knob_y = y + pad
    draw.ellipse(
        (knob_x, knob_y + h * 0.05, knob_x + knob_d, knob_y + knob_d + h * 0.05),
        fill=(0, 0, 0, 75),
    )
    draw.ellipse((knob_x, knob_y, knob_x + knob_d, knob_y + knob_d), fill=(255, 255, 255, 255))


# --------------------------------------------------------------------------- 9-patch shell


class _NinePatchShell:
    """Pre-blurred 9-patch template for instant high-quality pill + shadow stitching."""

    def __init__(self, radius_px: int, glow_rgb: tuple[int, int, int], scale: float) -> None:
        self.radius_px = radius_px
        self.pad_l = max(12, int(round(PAD_LEFT * scale)))
        self.pad_r = max(12, int(round(PAD_RIGHT * scale)))
        self.pad_t = max(8, int(round(PAD_TOP * scale)))
        self.pad_b = max(14, int(round(PAD_BOTTOM * scale)))

        # Minimal square master box containing all 4 corners + 4px stretchable center
        inner = max(radius_px * 2 + 4, 24)
        mw = inner + self.pad_l + self.pad_r
        mh = inner + self.pad_t + self.pad_b
        ix0, iy0 = self.pad_l, self.pad_t
        ix1, iy1 = ix0 + inner, iy0 + inner

        master = Image.new("RGBA", (mw, mh), (0, 0, 0, 0))

        # Soft ambient drop shadow
        sh = Image.new("RGBA", (mw, mh), (0, 0, 0, 0))
        sdraw = ImageDraw.Draw(sh)
        sh_off_y = max(2, int(round(6 * scale)))
        sdraw.rounded_rectangle(
            (ix0, iy0 + sh_off_y, ix1, iy1 + sh_off_y),
            radius=radius_px,
            fill=(0, 0, 0, 128),
        )
        sh = sh.filter(ImageFilter.GaussianBlur(radius=max(3.0, 9.0 * scale)))
        master.alpha_composite(sh)

        # Crisp contact shadow
        ct = Image.new("RGBA", (mw, mh), (0, 0, 0, 0))
        cdraw = ImageDraw.Draw(ct)
        c_off = max(1, int(round(2 * scale)))
        cdraw.rounded_rectangle(
            (ix0 + 1, iy0 + c_off, ix1 - 1, iy1 + c_off),
            radius=radius_px,
            fill=(0, 0, 0, 96),
        )
        ct = ct.filter(ImageFilter.GaussianBlur(radius=max(1.5, 2.8 * scale)))
        master.alpha_composite(ct)

        # 2x supersampled frosted ocean-crystal body + dual-layer Fresnel rim
        ss = 2
        body_ss = Image.new("RGBA", (mw * ss, mh * ss), (0, 0, 0, 0))
        bdraw = ImageDraw.Draw(body_ss)
        bx0, by0, bx1, by1 = ix0 * ss, iy0 * ss, ix1 * ss, iy1 * ss
        br = radius_px * ss
        bdraw.rounded_rectangle(
            (bx0, by0, bx1, by1),
            radius=br,
            fill=ISLAND_BG,
            outline=ISLAND_BORDER_TOP,
            width=max(2, int(round(1.15 * scale * ss))),
        )
        inset = max(2, int(round(1.2 * scale * ss)))
        bdraw.rounded_rectangle(
            (bx0 + inset, by0 + inset, bx1 - inset, by1 - inset),
            radius=max(1, br - inset),
            outline=(glow_rgb[0], glow_rgb[1], glow_rgb[2], 46),
            width=max(1, int(round(0.9 * scale * ss))),
        )
        # Subtle top iridescent reflection bar along upper bevel
        top_bar_y = by0 + inset
        bdraw.line(
            (bx0 + br, top_bar_y, bx1 - br, top_bar_y),
            fill=(224, 244, 255, 170),
            width=max(2, int(round(1.0 * scale * ss))),
        )
        master.alpha_composite(body_ss.resize((mw, mh), Image.Resampling.LANCZOS))

        # Slice 9-patch regions
        L = self.pad_l + radius_px + 1
        R = self.pad_r + radius_px + 1
        T = self.pad_t + radius_px + 1
        B = self.pad_b + radius_px + 1
        self.L, self.R, self.T, self.B = L, R, T, B
        mx = L
        my = T
        self.tl = master.crop((0, 0, L, T))
        self.tr = master.crop((mw - R, 0, mw, T))
        self.bl = master.crop((0, mh - B, L, mh))
        self.br = master.crop((mw - R, mh - B, mw, mh))
        self.top_strip = master.crop((mx, 0, mx + 1, T))
        self.bot_strip = master.crop((mx, mh - B, mx + 1, mh))
        self.left_strip = master.crop((0, my, L, my + 1))
        self.right_strip = master.crop((mw - R, my, mw, my + 1))
        # Match exact composited RGBA of the master interior so zero seam is visible
        self.center_fill = master.getpixel((mx, my))

    def stamp_into(
        self,
        canvas: Image.Image,
        ix0: int,
        iy0: int,
        ix1: int,
        iy1: int,
    ) -> None:
        ox0 = ix0 - self.pad_l
        oy0 = iy0 - self.pad_t
        ox1 = ix1 + self.pad_r
        oy1 = iy1 + self.pad_b
        total_w = ox1 - ox0
        total_h = oy1 - oy0
        L, R, T, B = self.L, self.R, self.T, self.B
        mid_w = total_w - L - R
        mid_h = total_h - T - B

        if mid_w >= 0 and mid_h >= 0:
            canvas.paste(self.tl, (ox0, oy0))
            canvas.paste(self.tr, (ox1 - R, oy0))
            canvas.paste(self.bl, (ox0, oy1 - B))
            canvas.paste(self.br, (ox1 - R, oy1 - B))
            if mid_w > 0:
                canvas.paste(self.top_strip.resize((mid_w, T), Image.Resampling.NEAREST), (ox0 + L, oy0))
                canvas.paste(self.bot_strip.resize((mid_w, B), Image.Resampling.NEAREST), (ox0 + L, oy1 - B))
            if mid_h > 0:
                canvas.paste(self.left_strip.resize((L, mid_h), Image.Resampling.NEAREST), (ox0, oy0 + T))
                canvas.paste(self.right_strip.resize((R, mid_h), Image.Resampling.NEAREST), (ox1 - R, oy0 + T))
            if mid_w > 0 and mid_h > 0:
                draw = ImageDraw.Draw(canvas)
                draw.rectangle((ox0 + L, oy0 + T, ox1 - R - 1, oy1 - B - 1), fill=self.center_fill)
        else:
            # Tiny fallback when height == 2*r (full pill): zero vertical mid_h
            # Split horizontally seamlessly using top half & bottom half
            half_t = min(T, total_h // 2)
            half_b = total_h - half_t
            canvas.paste(self.tl.crop((0, 0, L, half_t)), (ox0, oy0))
            canvas.paste(self.tr.crop((0, 0, R, half_t)), (ox1 - R, oy0))
            canvas.paste(self.bl.crop((0, B - half_b, L, B)), (ox0, oy0 + half_t))
            canvas.paste(self.br.crop((0, B - half_b, R, B)), (ox1 - R, oy0 + half_t))
            if mid_w > 0:
                canvas.paste(
                    self.top_strip.crop((0, 0, 1, half_t)).resize((mid_w, half_t), Image.Resampling.NEAREST),
                    (ox0 + L, oy0),
                )
                canvas.paste(
                    self.bot_strip.crop((0, B - half_b, 1, B)).resize((mid_w, half_b), Image.Resampling.NEAREST),
                    (ox0 + L, oy0 + half_t),
                )


# --------------------------------------------------------------------------- renderer


class IslandRenderer:
    """High-FPS anti-aliased Dynamic Island renderer with multi-level caches."""

    def __init__(self) -> None:
        self.fonts = FontBank()
        self._nine_cache: dict[tuple[int, tuple[int, int, int], int], _NinePatchShell] = {}
        self._sprite_cache: dict[tuple[Any, ...], Image.Image] = {}
        self._expanded_cache: tuple[tuple[Any, ...], Image.Image, dict[str, tuple[float, float, float, float]]] | None = None
        self._settings_cache: tuple[tuple[Any, ...], Image.Image, dict[str, tuple[float, float, float, float]]] | None = None

    def _status_colors(
        self, vm: IslandViewModel
    ) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int], tuple[int, int, int, int]]:
        if vm.status == "logged_in":
            dot = APPLE_GREEN
            if vm.warn_level == "critical":
                return dot, APPLE_RED, APPLE_RED_SOFT
            if vm.warn_level == "warn":
                return dot, APPLE_AMBER, APPLE_AMBER_SOFT
            return dot, APPLE_BLUE, APPLE_BLUE_SOFT
        if vm.status in ("starting", "login_required", "stale", "no_data"):
            return APPLE_AMBER, APPLE_AMBER, APPLE_AMBER_SOFT
        return APPLE_RED, APPLE_RED, APPLE_RED_SOFT

    def _get_nine_patch(self, radius_px: int, glow_rgb: tuple[int, int, int], scale: float) -> _NinePatchShell:
        # Quantize radius to even pixels so morph smoothly reuses ~10 tiny cached masters
        q_r = max(8, (int(round(radius_px)) // 2) * 2)
        q_scale = int(round(scale * 100))
        key = (q_r, glow_rgb, q_scale)
        patch = self._nine_cache.get(key)
        if patch is None:
            if len(self._nine_cache) > 64:
                self._nine_cache.clear()
            patch = _NinePatchShell(q_r, glow_rgb, scale)
            self._nine_cache[key] = patch
        return patch

    def _get_icon_sprite(
        self,
        name: str,
        size_px: int,
        color: tuple[int, int, int, int],
        bg: tuple[int, int, int, int] | None,
        scale: float,
        *,
        filled: bool = False,
        angle_step: int = 0,
    ) -> Image.Image:
        key = ("icon", name, size_px, color, bg, int(round(scale * 100)), filled, angle_step)
        cached = self._sprite_cache.get(key)
        if cached is not None:
            return cached
        ss = 2
        sp = max(8, size_px)
        buf = Image.new("RGBA", (sp * ss, sp * ss), (0, 0, 0, 0))
        draw = ImageDraw.Draw(buf)
        if bg is not None:
            draw.ellipse((0, 0, sp * ss - 1, sp * ss - 1), fill=bg)
        cx = sp * ss * 0.5
        cy = sp * ss * 0.5
        ic_r = 6.2 * scale * ss
        stroke = 1.55 * scale * ss
        if name == "refresh":
            _draw_refresh_icon(draw, cx, cy, ic_r, color, stroke, angle_deg=float(angle_step * 15))
        elif name == "pin":
            _draw_pin_icon(draw, cx, cy, ic_r, color, stroke, filled=filled)
        elif name == "settings":
            _draw_gear_icon(draw, cx, cy, ic_r, color, stroke)
        elif name == "close":
            _draw_close_icon(draw, cx, cy, ic_r, color, stroke)
        elif name == "back":
            _draw_back_icon(draw, cx, cy, 5.5 * scale * ss, color, 1.7 * scale * ss)
        out = buf.resize((sp, sp), Image.Resampling.LANCZOS)
        if len(self._sprite_cache) > 256:
            self._sprite_cache.clear()
        self._sprite_cache[key] = out
        return out

    def _get_ring_sprite(
        self,
        diam_px: int,
        thickness_px: float,
        fraction: float,
        accent: tuple[int, int, int, int],
        *,
        indeterminate: bool = False,
        spin_angle: float = 0.0,
    ) -> Image.Image:
        pct_bucket = int(round(_clamp(fraction, 0.0, 1.0) * 200))
        spin_bucket = int(round(spin_angle / 15.0)) % 24 if indeterminate else 0
        key = ("ring", diam_px, int(round(thickness_px * 10)), pct_bucket, accent, indeterminate, spin_bucket)
        cached = self._sprite_cache.get(key)
        if cached is not None:
            return cached
        ss = 2
        d = max(12, diam_px)
        buf = Image.new("RGBA", (d * ss, d * ss), (0, 0, 0, 0))
        draw = ImageDraw.Draw(buf)
        r = (d * 0.5 - 1.5) * ss
        _draw_ring_gauge(
            draw,
            d * ss * 0.5,
            d * ss * 0.5,
            r,
            thickness_px * ss,
            pct_bucket / 200.0,
            accent,
            TRACK_BG,
            indeterminate=indeterminate,
            spin_angle=float(spin_bucket * 15),
        )
        out = buf.resize((d, d), Image.Resampling.LANCZOS)
        if len(self._sprite_cache) > 256:
            self._sprite_cache.clear()
        self._sprite_cache[key] = out
        return out

    def _get_toggle_sprite(self, w_px: int, h_px: int, progress: float) -> Image.Image:
        bucket = int(round(_clamp(progress, 0.0, 1.0) * 24))
        key = ("toggle", w_px, h_px, bucket)
        cached = self._sprite_cache.get(key)
        if cached is not None:
            return cached
        ss = 2
        buf = Image.new("RGBA", (w_px * ss, h_px * ss), (0, 0, 0, 0))
        draw = ImageDraw.Draw(buf)
        _draw_ios_toggle(draw, 0, 0, w_px * ss - 1, h_px * ss - 1, bucket / 24.0)
        out = buf.resize((w_px, h_px), Image.Resampling.LANCZOS)
        if len(self._sprite_cache) > 256:
            self._sprite_cache.clear()
        self._sprite_cache[key] = out
        return out

    def _get_dot_sprite(self, size_px: int, dot_col: tuple[int, int, int, int], breath_step: int, scale: float) -> Image.Image:
        key = ("dot", size_px, dot_col, breath_step, int(round(scale * 100)))
        cached = self._sprite_cache.get(key)
        if cached is not None:
            return cached
        ss = 2
        s = max(12, size_px)
        buf = Image.new("RGBA", (s * ss, s * ss), (0, 0, 0, 0))
        draw = ImageDraw.Draw(buf)
        cx = cy = s * ss * 0.5
        breath = 0.72 + 0.28 * (breath_step / 8.0)
        glow_r = (5.2 + 1.0 * breath) * scale * ss
        draw.ellipse(
            (cx - glow_r, cy - glow_r, cx + glow_r, cy + glow_r),
            fill=(dot_col[0], dot_col[1], dot_col[2], int(72 * breath)),
        )
        dot_r = 3.2 * scale * ss
        draw.ellipse((cx - dot_r, cy - dot_r, cx + dot_r, cy + dot_r), fill=dot_col)
        out = buf.resize((s, s), Image.Resampling.LANCZOS)
        if len(self._sprite_cache) > 256:
            self._sprite_cache.clear()
        self._sprite_cache[key] = out
        return out

    def _get_pill_bg_sprite(
        self,
        w_px: int,
        h_px: int,
        r_px: int,
        fill: tuple[int, int, int, int],
        outline: tuple[int, int, int, int] | None = None,
    ) -> Image.Image:
        key = ("pill", w_px, h_px, r_px, fill, outline)
        cached = self._sprite_cache.get(key)
        if cached is not None:
            return cached
        ss = 2
        buf = Image.new("RGBA", (w_px * ss, h_px * ss), (0, 0, 0, 0))
        draw = ImageDraw.Draw(buf)
        draw.rounded_rectangle(
            (0, 0, w_px * ss - 1, h_px * ss - 1),
            radius=r_px * ss,
            fill=fill,
            outline=outline,
            width=ss if outline else 0,
        )
        out = buf.resize((w_px, h_px), Image.Resampling.LANCZOS)
        if len(self._sprite_cache) > 256:
            self._sprite_cache.clear()
        self._sprite_cache[key] = out
        return out

    # --------------------------------------------------------------- cached expanded card layer

    def _build_expanded_layer(
        self,
        vm: IslandViewModel,
        progress_val: float,
        scale: float,
    ) -> tuple[Image.Image, dict[str, tuple[float, float, float, float]]]:
        dot_col, accent_col, _soft_bg = self._status_colors(vm)
        card_log_w = EXPANDED_W
        card_log_h = EXPANDED_H if vm.has_data else EXPANDED_EMPTY_H
        pw = max(1, int(round(card_log_w * scale)))
        ph = max(1, int(round(card_log_h * scale)))

        prog_bucket = int(round(_clamp(progress_val, 0.0, 1.0) * 200))
        spin_bucket = int(round(vm.refresh_spin / 15.0)) % 24 if vm.refresh_spin > 0.1 else 0
        sig = (
            pw,
            ph,
            int(round(scale * 100)),
            vm.status,
            vm.message,
            vm.used_compact,
            vm.used_exact,
            vm.limit_compact,
            vm.limit_exact,
            vm.percent_short,
            vm.unlimited,
            vm.requests_text,
            vm.io_hint,
            vm.monthly_hint,
            vm.display_name,
            vm.last_sync_text,
            vm.has_data,
            vm.fresh,
            vm.warn_level,
            vm.pinned,
            vm.hover_id,
            vm.show_tooltip,
            prog_bucket,
            spin_bucket,
        )
        if self._expanded_cache is not None and self._expanded_cache[0] == sig:
            return self._expanded_cache[1], self._expanded_cache[2]

        layer = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        hits: dict[str, tuple[float, float, float, float]] = {}
        T = scale

        def add_hit(name: str, lx0: float, ly0: float, lx1: float, ly1: float) -> None:
            hits[name] = (lx0 * T, ly0 * T, lx1 * T, ly1 * T)

        px0 = 20.0
        px1 = card_log_w - 20.0
        py = 16.0
        bar_cy = py + 13.0

        # Top-right icon buttons
        btn_size = 26.0
        btn_px = max(16, int(round(btn_size * T)))
        btn_gap = 6.0
        btn_right = px1
        btn_leftmost = px1
        for name in ("close", "settings", "pin", "refresh"):
            bx0 = btn_right - btn_size
            by0 = bar_cy - btn_size * 0.5
            bx1 = btn_right
            by1 = by0 + btn_size
            btn_leftmost = bx0
            add_hit(name, bx0 - 1, by0 - 1, bx1 + 1, by1 + 1)

            is_hover = vm.hover_id == name
            bg_fill: tuple[int, int, int, int] | None = None
            icon_col = TEXT_SECONDARY
            if name == "pin" and vm.pinned:
                bg_fill = ISLAND_PIN_ACTIVE_BG
                icon_col = APPLE_BLUE
            elif is_hover:
                bg_fill = ISLAND_CLOSE_HOVER if name == "close" else ISLAND_BTN_HOVER
                icon_col = APPLE_RED if name == "close" else TEXT_PRIMARY

            sp = self._get_icon_sprite(
                name,
                btn_px,
                icon_col,
                bg_fill,
                scale,
                filled=(name == "pin" and vm.pinned),
                angle_step=(spin_bucket if name == "refresh" else 0),
            )
            layer.alpha_composite(sp, (int(round(bx0 * T)), int(round(by0 * T))))
            btn_right = bx0 - btn_gap

        title_max_w = max(40.0, btn_leftmost - (px0 + 16.0) - 8.0)
        title_text = f"AIMS · {vm.display_name}" if vm.display_name else "AIMS 今日用量"
        draw_mixed_text(
            draw,
            self.fonts,
            ((px0 + 16.0) * T, bar_cy * T),
            title_text,
            11.5 * T,
            TEXT_PRIMARY,
            weight="semibold",
            anchor_x="left",
            anchor_y="center",
            max_width=title_max_w * T,
        )

        content_y = py + 38.0
        if vm.has_data:
            # Circular ring gauge (2x SS cached sprite)
            gauge_d = 62.0
            gauge_px = max(24, int(round(gauge_d * T)))
            gauge_cx = px1 - gauge_d * 0.5
            gauge_cy = content_y + 30.0
            ring_sp = self._get_ring_sprite(
                gauge_px, 5.2 * T, 0.0 if vm.unlimited else progress_val, accent_col
            )
            layer.alpha_composite(
                ring_sp,
                (int(round(gauge_cx * T - gauge_px * 0.5)), int(round(gauge_cy * T - gauge_px * 0.5))),
            )
            center_pct = "∞" if vm.unlimited else (vm.percent_short or "0%")
            draw_mixed_text(
                draw,
                self.fonts,
                (gauge_cx * T, gauge_cy * T),
                center_pct,
                (16.0 if vm.unlimited else 11.0) * T,
                TEXT_PRIMARY if vm.fresh else TEXT_SECONDARY,
                weight="bold",
                anchor_x="center",
                anchor_y="center",
            )

            hero_max_w = gauge_cx - gauge_d * 0.5 - px0 - 12.0
            draw_mixed_text(
                draw,
                self.fonts,
                (px0 * T, (content_y - 2.0) * T),
                vm.used_compact,
                27.5 * T,
                TEXT_PRIMARY if vm.fresh else TEXT_SECONDARY,
                weight="bold",
                anchor_x="left",
                anchor_y="top",
                max_width=hero_max_w * T,
            )
            subtitle = "今日已用 Token · 平台全渠道账本" if vm.fresh else "上次同步的今日用量（可能已过期）"
            draw_mixed_text(
                draw,
                self.fonts,
                (px0 * T, (content_y + 40.0) * T),
                subtitle,
                9.5 * T,
                TEXT_SECONDARY if vm.fresh else APPLE_AMBER,
                weight="regular",
                anchor_x="left",
                anchor_y="top",
                max_width=hero_max_w * T,
            )

            # Linear progress pill
            bar_y = content_y + 67.0
            bar_h = 5.0
            bar_w = px1 - px0
            draw.rounded_rectangle(
                (px0 * T, bar_y * T, px1 * T, (bar_y + bar_h) * T),
                radius=(bar_h * 0.5) * T,
                fill=TRACK_BG,
            )
            if not vm.unlimited and progress_val > 0.002:
                fw = max(bar_h, bar_w * progress_val)
                draw.rounded_rectangle(
                    (px0 * T, bar_y * T, (px0 + fw) * T, (bar_y + bar_h) * T),
                    radius=(bar_h * 0.5) * T,
                    fill=accent_col,
                )

            exact_line = f"精确值 {vm.used_exact} / {vm.limit_exact}" if vm.limit_exact else f"精确值 {vm.used_exact}"
            draw_mixed_text(
                draw,
                self.fonts,
                (px0 * T, (bar_y + 12.0) * T),
                exact_line,
                9.0 * T,
                TEXT_MUTED,
                weight="regular",
                anchor_x="left",
                anchor_y="top",
                max_width=bar_w * T,
            )

            # Two frosted metric tiles (cached 2x SS card backdrop)
            tile_y = bar_y + 32.0
            tile_h = 50.0
            tile_gap = 10.0
            tile_w = (bar_w - tile_gap) * 0.5
            tile_bg = self._get_pill_bg_sprite(
                max(8, int(round(tile_w * T))),
                max(8, int(round(tile_h * T))),
                max(2, int(round(14.0 * T))),
                ISLAND_CARD,
                ISLAND_INNER_BORDER,
            )

            for idx, (label, value, sub) in enumerate(
                [("今日请求", vm.requests_text, vm.io_hint), ("每日上限", vm.limit_compact or "不限量", vm.monthly_hint)]
            ):
                tx0 = px0 + idx * (tile_w + tile_gap)
                tx1 = tx0 + tile_w
                layer.alpha_composite(tile_bg, (int(round(tx0 * T)), int(round(tile_y * T))))
                draw_mixed_text(
                    draw,
                    self.fonts,
                    ((tx0 + 12.0) * T, (tile_y + 8.0) * T),
                    label,
                    9.0 * T,
                    TEXT_MUTED,
                    weight="regular",
                    anchor_x="left",
                    anchor_y="top",
                )
                if sub:
                    draw_mixed_text(
                        draw,
                        self.fonts,
                        ((tx1 - 11.0) * T, (tile_y + 8.5) * T),
                        sub,
                        8.5 * T,
                        TEXT_MUTED,
                        weight="regular",
                        anchor_x="right",
                        anchor_y="top",
                        max_width=(tile_w * 0.58) * T,
                    )
                draw_mixed_text(
                    draw,
                    self.fonts,
                    ((tx0 + 12.0) * T, (tile_y + 25.0) * T),
                    value,
                    13.5 * T,
                    TEXT_PRIMARY,
                    weight="bold",
                    anchor_x="left",
                    anchor_y="top",
                    max_width=(tile_w - 22.0) * T,
                )
            footer_y = tile_y + tile_h + 13.0
        else:
            card_y = content_y + 2.0
            card_h = 112.0
            card_w = px1 - px0
            card_bg = self._get_pill_bg_sprite(
                max(8, int(round(card_w * T))),
                max(8, int(round(card_h * T))),
                max(2, int(round(18.0 * T))),
                ISLAND_CARD,
                ISLAND_INNER_BORDER,
            )
            layer.alpha_composite(card_bg, (int(round(px0 * T)), int(round(card_y * T))))
            headline, detail, cta_text = self._empty_state_copy(vm)
            draw_mixed_text(
                draw,
                self.fonts,
                ((px0 + 16.0) * T, (card_y + 15.0) * T),
                headline,
                13.5 * T,
                TEXT_PRIMARY,
                weight="bold",
                anchor_x="left",
                anchor_y="top",
                max_width=(card_w - 32.0) * T,
            )
            draw_mixed_text(
                draw,
                self.fonts,
                ((px0 + 16.0) * T, (card_y + 39.0) * T),
                detail,
                9.5 * T,
                TEXT_SECONDARY,
                weight="regular",
                anchor_x="left",
                anchor_y="top",
                max_width=(card_w - 32.0) * T,
            )
            cta_x0 = px0 + 16.0
            cta_y0 = card_y + 66.0
            cta_x1 = px1 - 16.0
            cta_y1 = cta_y0 + 32.0
            cta_bg = APPLE_BLUE_PILL_HOVER if vm.hover_id == "primary_action" else APPLE_BLUE_PILL
            cta_sp = self._get_pill_bg_sprite(
                max(8, int(round((cta_x1 - cta_x0) * T))),
                max(8, int(round((cta_y1 - cta_y0) * T))),
                max(2, int(round(16.0 * T))),
                cta_bg,
            )
            layer.alpha_composite(cta_sp, (int(round(cta_x0 * T)), int(round(cta_y0 * T))))
            draw_mixed_text(
                draw,
                self.fonts,
                (((cta_x0 + cta_x1) * 0.5) * T, ((cta_y0 + cta_y1) * 0.5) * T),
                cta_text,
                10.5 * T,
                TEXT_PRIMARY,
                weight="semibold",
                anchor_x="center",
                anchor_y="center",
            )
            add_hit("primary_action", cta_x0, cta_y0, cta_x1, cta_y1)
            footer_y = card_y + card_h + 13.0

        # Footer Bar
        action_label = self._footer_action_label(vm)
        act_w_px, _ = measure_mixed_text(self.fonts, action_label, 9.0 * T, "semibold")
        act_w = act_w_px / T + 12.0
        act_x0 = px1 - act_w
        act_y0 = footer_y - 3.0
        act_y1 = footer_y + 16.0
        if vm.hover_id == "action":
            draw.rounded_rectangle(
                (act_x0 * T, act_y0 * T, px1 * T, act_y1 * T),
                radius=9.0 * T,
                fill=APPLE_BLUE_SOFT,
            )
        draw_mixed_text(
            draw,
            self.fonts,
            ((px1 - 6.0) * T, (footer_y + 6.0) * T),
            action_label,
            9.0 * T,
            APPLE_BLUE,
            weight="semibold",
            anchor_x="right",
            anchor_y="center",
        )
        add_hit("action", act_x0, act_y0, px1, act_y1)

        draw_mixed_text(
            draw,
            self.fonts,
            (px0 * T, (footer_y + 6.0) * T),
            self._footer_status_text(vm),
            9.0 * T,
            TEXT_MUTED if vm.fresh else dot_col,
            weight="regular",
            anchor_x="left",
            anchor_y="center",
            max_width=max(40.0, act_x0 - px0 - 10.0) * T,
        )

        if vm.show_tooltip and vm.hover_id in hits:
            label = {
                "refresh": "刷新用量",
                "pin": "取消固定" if vm.pinned else "固定展开",
                "settings": "打开设置",
                "close": "退出灵动岛",
            }.get(vm.hover_id)
            if label:
                left, _, right, bottom = hits[vm.hover_id]
                font_px = 11.5 * T
                width = measure_mixed_text(self.fonts, label, font_px, "semibold")[0] + 18 * T
                x = min((left + right - width) * 0.5, pw - width - 10 * T)
                y = bottom + 4 * T
                draw.rounded_rectangle(
                    (x, y, x + width, y + 24 * T), radius=7 * T,
                    fill=(28, 39, 55, 255), outline=(92, 111, 135, 255), width=max(1, round(T)),
                )
                draw_mixed_text(
                    draw, self.fonts, (x + width * 0.5, y + 12 * T), label, font_px,
                    TEXT_PRIMARY, weight="semibold", anchor_x="center", anchor_y="center",
                )

        self._expanded_cache = (sig, layer, hits)
        return layer, hits

    # --------------------------------------------------------------- cached settings layer

    def _build_settings_layer(
        self,
        vm: IslandViewModel,
        animator: IslandAnimator,
        scale: float,
    ) -> tuple[Image.Image, dict[str, tuple[float, float, float, float]]]:
        dot_col, _accent, _soft = self._status_colors(vm)
        pw = max(1, int(round(SETTINGS_W * scale)))
        ph = max(1, int(round(SETTINGS_H * scale)))
        tb = (
            int(round(_clamp(animator.toggle_topmost.value, 0.0, 1.0) * 24)),
            int(round(_clamp(animator.toggle_snap.value, 0.0, 1.0) * 24)),
            int(round(_clamp(animator.toggle_autostart.value, 0.0, 1.0) * 24)),
        )
        sig = (
            pw,
            ph,
            int(round(scale * 100)),
            vm.status,
            vm.hover_id,
            vm.platform_host,
            vm.settings_notice,
            vm.settings_notice_is_error,
            tb,
        )
        if self._settings_cache is not None and self._settings_cache[0] == sig:
            return self._settings_cache[1], self._settings_cache[2]

        layer = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        draw = ImageDraw.Draw(layer)
        hits: dict[str, tuple[float, float, float, float]] = {}
        T = scale

        def add_hit(name: str, lx0: float, ly0: float, lx1: float, ly1: float) -> None:
            hits[name] = (lx0 * T, ly0 * T, lx1 * T, ly1 * T)

        px0 = 20.0
        px1 = SETTINGS_W - 20.0
        py = 16.0
        bar_cy = py + 13.0

        back_x0 = px0
        back_x1 = px0 + 64.0
        back_y0 = bar_cy - 13.0
        back_y1 = bar_cy + 13.0
        if vm.hover_id == "back":
            draw.rounded_rectangle(
                (back_x0 * T, back_y0 * T, back_x1 * T, back_y1 * T),
                radius=13.0 * T,
                fill=ISLAND_BTN_HOVER,
            )
        back_sz = max(14, int(round(20 * T)))
        back_sp = self._get_icon_sprite("back", back_sz, APPLE_BLUE, None, scale)
        layer.alpha_composite(back_sp, (int(round((back_x0 + 12.0) * T - back_sz * 0.5)), int(round(bar_cy * T - back_sz * 0.5))))
        draw_mixed_text(
            draw,
            self.fonts,
            ((back_x0 + 22.0) * T, bar_cy * T),
            "返回",
            10.5 * T,
            APPLE_BLUE,
            weight="semibold",
            anchor_x="left",
            anchor_y="center",
        )
        add_hit("back", back_x0, back_y0, back_x1, back_y1)

        draw_mixed_text(
            draw,
            self.fonts,
            (((px0 + px1) * 0.5) * T, bar_cy * T),
            "灵动岛设置",
            11.5 * T,
            TEXT_PRIMARY,
            weight="semibold",
            anchor_x="center",
            anchor_y="center",
        )

        st_short = STATUS_LABELS.get(vm.status, "同步中")
        draw_mixed_text(
            draw,
            self.fonts,
            (px1 * T, bar_cy * T),
            f"● {st_short}",
            8.5 * T,
            dot_col,
            weight="semibold",
            anchor_x="right",
            anchor_y="center",
        )

        # Settings toggle list card
        card_y = py + 38.0
        row_h = 44.0
        rows = [
            ("toggle_topmost", "始终置顶", "悬浮在其他软件窗口上方", animator.toggle_topmost.value),
            ("toggle_snap", "贴顶自动吸附", "拖动到屏幕顶部附近时自动居中吸附", animator.toggle_snap.value),
            ("toggle_autostart", "开机自动启动", "登录 Windows 后自动启动灵动岛", animator.toggle_autostart.value),
        ]
        card_h = row_h * len(rows)
        card_bg = self._get_pill_bg_sprite(
            max(8, int(round((px1 - px0) * T))),
            max(8, int(round(card_h * T))),
            max(2, int(round(16.0 * T))),
            ISLAND_CARD,
            ISLAND_INNER_BORDER,
        )
        layer.alpha_composite(card_bg, (int(round(px0 * T)), int(round(card_y * T))))

        tog_w = 40.0
        tog_h = 22.0
        tog_wp = max(20, int(round(tog_w * T)))
        tog_hp = max(12, int(round(tog_h * T)))

        for idx, (hit_name, label, desc, prog) in enumerate(rows):
            ry0 = card_y + idx * row_h
            ry1 = ry0 + row_h
            if idx > 0:
                draw.line(
                    ((px0 + 14.0) * T, ry0 * T, (px1 - 14.0) * T, ry0 * T),
                    fill=ISLAND_DIVIDER,
                    width=1,
                )
            if vm.hover_id == hit_name:
                draw.rounded_rectangle(
                    ((px0 + 4.0) * T, (ry0 + 3.0) * T, (px1 - 4.0) * T, (ry1 - 3.0) * T),
                    radius=12.0 * T,
                    fill=(255, 255, 255, 12),
                )
            draw_mixed_text(
                draw,
                self.fonts,
                ((px0 + 14.0) * T, (ry0 + 7.5) * T),
                label,
                10.5 * T,
                TEXT_PRIMARY,
                weight="semibold",
                anchor_x="left",
                anchor_y="top",
            )
            draw_mixed_text(
                draw,
                self.fonts,
                ((px0 + 14.0) * T, (ry0 + 24.5) * T),
                desc,
                8.8 * T,
                TEXT_MUTED,
                weight="regular",
                anchor_x="left",
                anchor_y="top",
                max_width=(px1 - px0 - tog_w - 36.0) * T,
            )
            tx = px1 - 14.0 - tog_w
            ty = ry0 + (row_h - tog_h) * 0.5
            tog_sp = self._get_toggle_sprite(tog_wp, tog_hp, prog)
            layer.alpha_composite(tog_sp, (int(round(tx * T)), int(round(ty * T))))
            add_hit(hit_name, px0 + 4.0, ry0 + 2.0, px1 - 4.0, ry1 - 2.0)

        # Action buttons row
        act_y = card_y + card_h + 12.0
        act_h = 34.0
        act_gap = 10.0
        act_w = (px1 - px0 - act_gap) * 0.5
        for idx, (hit_name, label, base_bg, hover_bg, fg_col) in enumerate(
            [
                ("relogin", "重新登录平台", APPLE_BLUE_SOFT, (56, 189, 248, 62), APPLE_BLUE),
                ("reset_pos", "归位顶部居中", ISLAND_CARD, ISLAND_CARD_HOVER, TEXT_PRIMARY),
            ]
        ):
            bx0 = px0 + idx * (act_w + act_gap)
            bx1 = bx0 + act_w
            bg = hover_bg if vm.hover_id == hit_name else base_bg
            btn_sp = self._get_pill_bg_sprite(
                max(8, int(round(act_w * T))),
                max(8, int(round(act_h * T))),
                max(2, int(round(12.0 * T))),
                bg,
                ISLAND_INNER_BORDER,
            )
            layer.alpha_composite(btn_sp, (int(round(bx0 * T)), int(round(act_y * T))))
            draw_mixed_text(
                draw,
                self.fonts,
                (((bx0 + bx1) * 0.5) * T, (act_y + act_h * 0.5) * T),
                label,
                10.0 * T,
                fg_col,
                weight="semibold",
                anchor_x="center",
                anchor_y="center",
            )
            add_hit(hit_name, bx0, act_y, bx1, act_y + act_h)

        # Bottom row
        bot_y = act_y + act_h + 13.0
        quit_w = 68.0
        qx0 = px1 - quit_w
        qy0 = bot_y - 3.0
        qy1 = bot_y + 18.0
        if vm.hover_id == "quit":
            draw.rounded_rectangle(
                (qx0 * T, qy0 * T, px1 * T, qy1 * T),
                radius=10.0 * T,
                fill=APPLE_RED_SOFT,
            )
        draw_mixed_text(
            draw,
            self.fonts,
            ((px1 - 6.0) * T, (bot_y + 7.5) * T),
            "退出程序",
            9.5 * T,
            APPLE_RED,
            weight="semibold",
            anchor_x="right",
            anchor_y="center",
        )
        add_hit("quit", qx0, qy0, px1, qy1)

        notice_text = vm.settings_notice or f"平台：{vm.platform_host or 'AIMS'}"
        notice_col = APPLE_RED if vm.settings_notice_is_error else TEXT_MUTED
        draw_mixed_text(
            draw,
            self.fonts,
            (px0 * T, (bot_y + 7.5) * T),
            notice_text,
            9.0 * T,
            notice_col,
            weight="regular",
            anchor_x="left",
            anchor_y="center",
            max_width=max(40.0, qx0 - px0 - 10.0) * T,
        )

        self._settings_cache = (sig, layer, hits)
        return layer, hits

    # --------------------------------------------------------------- main render

    def render(
        self,
        vm: IslandViewModel,
        animator: IslandAnimator,
        *,
        scale: float = 1.0,
        fixed_canvas: bool = False,
    ) -> RenderResult:
        iw = max(120.0, animator.width.value)
        ih = max(32.0, animator.height.value)
        ir = _clamp(animator.radius.value, 10.0, ih * 0.5)

        if fixed_canvas:
            log_w = MAX_CANVAS_W
            log_h = MAX_CANVAS_H
        else:
            log_w = int(math.ceil(iw + PAD_LEFT + PAD_RIGHT))
            log_h = int(math.ceil(ih + PAD_TOP + PAD_BOTTOM))

        phys_w = max(1, int(round(log_w * scale)))
        phys_h = max(1, int(round(log_h * scale)))

        ix0_f = (log_w - iw) * 0.5
        iy0_f = float(PAD_TOP)
        ix1_f = ix0_f + iw
        iy1_f = iy0_f + ih

        ix0 = int(round(ix0_f * scale))
        iy0 = int(round(iy0_f * scale))
        ix1 = int(round(ix1_f * scale))
        iy1 = int(round(iy1_f * scale))
        ir_px = max(4, int(round(ir * scale)))

        dot_col, accent_col, soft_bg = self._status_colors(vm)
        glow_rgb = (accent_col[0], accent_col[1], accent_col[2])

        img = Image.new("RGBA", (phys_w, phys_h), (0, 0, 0, 0))
        patch = self._get_nine_patch(ir_px, glow_rgb, scale)
        patch.stamp_into(img, ix0, iy0, ix1, iy1)

        hits: dict[str, tuple[float, float, float, float]] = {}
        T = scale
        expand_t = _clamp(animator.expand_t.value, 0.0, 1.0)
        settings_t = _clamp(animator.settings_t.value, 0.0, 1.0)
        pulse_t = _clamp(animator.pulse_t.value, 0.0, 1.0)
        progress_val = _clamp(animator.progress.value, 0.0, 1.0)

        compact_alpha = _clamp(1.0 - expand_t * 2.2, 0.0, 1.0)
        expanded_alpha = _clamp((expand_t - 0.25) / 0.75, 0.0, 1.0) * _clamp(1.0 - settings_t * 2.0, 0.0, 1.0)
        settings_alpha = _clamp((expand_t - 0.25) / 0.75, 0.0, 1.0) * _clamp((settings_t - 0.25) / 0.75, 0.0, 1.0)

        # ==================== 1. COMPACT PILL CONTENT ====================
        if compact_alpha > 0.02:
            draw = ImageDraw.Draw(img)
            cy = iy0_f + ih * 0.5
            ring_cx = ix0_f + 22.0
            ring_d_px = max(16, int(round(23.0 * T)))
            indeterminate = vm.status in ("starting", "login_required") and not vm.has_data
            ring_sp = self._get_ring_sprite(
                ring_d_px,
                2.5 * T,
                0.0 if vm.unlimited or not vm.has_data else progress_val,
                accent_col,
                indeterminate=indeterminate,
                spin_angle=vm.spin_angle,
            )
            if compact_alpha < 0.99:
                ring_sp = _scale_image_alpha(ring_sp, compact_alpha)
            img.alpha_composite(
                ring_sp,
                (int(round(ring_cx * T - ring_d_px * 0.5)), int(round(cy * T - ring_d_px * 0.5))),
            )

            breath_bucket = int(round((0.5 + 0.5 * math.sin(vm.breath_phase)) * 8))
            dot_sz = max(12, int(round(14 * T)))
            dot_sp = self._get_dot_sprite(dot_sz, dot_col, breath_bucket, scale)
            if compact_alpha < 0.99:
                dot_sp = _scale_image_alpha(dot_sp, compact_alpha)
            img.alpha_composite(
                dot_sp,
                (int(round(ring_cx * T - dot_sz * 0.5)), int(round(cy * T - dot_sz * 0.5))),
            )

            right_edge = ix1_f - 10.0

            if pulse_t > 0.05 and vm.delta_text:
                p_alpha = compact_alpha * pulse_t
                delta_w_px, _ = measure_mixed_text(self.fonts, vm.delta_text, 10.5 * T, "semibold")
                delta_w = delta_w_px / T + 14.0
                delta_h = 22.0
                dx1 = right_edge
                dx0 = dx1 - delta_w
                dy0 = cy - delta_h * 0.5
                p_sp = self._get_pill_bg_sprite(
                    max(12, int(round(delta_w * T))),
                    max(12, int(round(delta_h * T))),
                    max(4, int(round((delta_h * 0.5) * T))),
                    APPLE_GREEN_SOFT,
                    (48, 209, 88, 90),
                )
                if p_alpha < 0.99:
                    p_sp = _scale_image_alpha(p_sp, p_alpha)
                img.alpha_composite(p_sp, (int(round(dx0 * T)), int(round(dy0 * T))))
                draw_mixed_text(
                    draw,
                    self.fonts,
                    ((dx0 + delta_w * 0.5) * T, cy * T),
                    vm.delta_text,
                    10.5 * T,
                    _with_alpha(APPLE_GREEN, p_alpha),
                    weight="semibold",
                    anchor_x="center",
                    anchor_y="center",
                )
                right_edge = dx0 - 6.0

            badge_text = {
                "starting": "同步中",
                "login_required": "待登录",
                "no_data": "重试中",
                "worker_down": "已断开",
                "error": "异常",
                "stale": "延迟",
            }.get(vm.status, vm.percent_short or "AIMS")
            bw_px, _ = measure_mixed_text(self.fonts, badge_text, 10.0 * T, "semibold")
            badge_w = max(46.0, bw_px / T + 14.0)
            badge_h = 21.0
            bx1 = right_edge
            bx0 = bx1 - badge_w
            by0 = cy - badge_h * 0.5
            b_sp = self._get_pill_bg_sprite(
                max(12, int(round(badge_w * T))),
                max(12, int(round(badge_h * T))),
                max(4, int(round((badge_h * 0.5) * T))),
                soft_bg,
            )
            if compact_alpha < 0.99:
                b_sp = _scale_image_alpha(b_sp, compact_alpha)
            img.alpha_composite(b_sp, (int(round(bx0 * T)), int(round(by0 * T))))
            draw_mixed_text(
                draw,
                self.fonts,
                ((bx0 + badge_w * 0.5) * T, cy * T),
                badge_text,
                10.0 * T,
                _with_alpha(accent_col, compact_alpha),
                weight="semibold",
                anchor_x="center",
                anchor_y="center",
            )

            text_left = ix0_f + 40.0
            avail_w = max(20.0, bx0 - 8.0 - text_left)
            if vm.has_data:
                main_text = vm.used_compact
                main_col = TEXT_PRIMARY if vm.fresh else TEXT_SECONDARY
            elif vm.status == "login_required":
                main_text = "请登录平台"
                main_col = APPLE_AMBER
            elif vm.status == "no_data":
                main_text = "暂无数据"
                main_col = APPLE_AMBER
            elif vm.status == "starting":
                main_text = "正在连接…"
                main_col = TEXT_SECONDARY
            elif vm.status == "worker_down":
                main_text = "同步已断开"
                main_col = APPLE_RED
            else:
                main_text = "同步异常"
                main_col = APPLE_RED

            draw_mixed_text(
                draw,
                self.fonts,
                (text_left * T, cy * T),
                main_text,
                13.5 * T,
                _with_alpha(main_col, compact_alpha),
                weight="bold",
                anchor_x="left",
                anchor_y="center",
                max_width=avail_w * T,
            )

        # ==================== 2. EXPANDED CARD (CACHED LAYER) ====================
        if expanded_alpha > 0.02:
            exp_layer, exp_hits = self._build_expanded_layer(vm, progress_val, scale)
            y_slide_px = int(round((1.0 - expanded_alpha) * 6.0 * T))
            dest_x = int(round((ix0 + ix1 - exp_layer.width) * 0.5))
            dest_y = iy0 + y_slide_px
            self._composite_clipped(img, exp_layer, dest_x, dest_y, expanded_alpha, ix0 + 2, iy0 + 2, ix1 - 2, iy1 - 2)
            # Composite breathing status dot separately so dot pulse never invalidates expanded card cache
            breath_bucket = int(round((0.5 + 0.5 * math.sin(vm.breath_phase)) * 8))
            dot_sz = max(14, int(round(16 * T)))
            dot_sp = self._get_dot_sprite(dot_sz, dot_col, breath_bucket, scale)
            if expanded_alpha < 0.99:
                dot_sp = _scale_image_alpha(dot_sp, expanded_alpha)
            dot_dx = dest_x + int(round(25.0 * T - dot_sz * 0.5))
            dot_dy = dest_y + int(round(29.0 * T - dot_sz * 0.5))
            if ix0 + 2 <= dot_dx and dot_dx + dot_sz <= ix1 - 2 and iy0 + 2 <= dot_dy and dot_dy + dot_sz <= iy1 - 2:
                img.alpha_composite(dot_sp, (dot_dx, dot_dy))
            if expanded_alpha > 0.5:
                for name, (hx0, hy0, hx1, hy1) in exp_hits.items():
                    hits[name] = (hx0 + dest_x, hy0 + dest_y, hx1 + dest_x, hy1 + dest_y)

        # ==================== 3. SETTINGS CARD (CACHED LAYER) ====================
        if settings_alpha > 0.02:
            set_layer, set_hits = self._build_settings_layer(vm, animator, scale)
            y_slide_px = int(round((1.0 - settings_alpha) * 6.0 * T))
            dest_x = int(round((ix0 + ix1 - set_layer.width) * 0.5))
            dest_y = iy0 + y_slide_px
            self._composite_clipped(img, set_layer, dest_x, dest_y, settings_alpha, ix0 + 2, iy0 + 2, ix1 - 2, iy1 - 2)
            if settings_alpha > 0.5:
                for name, (hx0, hy0, hx1, hy1) in set_hits.items():
                    hits[name] = (hx0 + dest_x, hy0 + dest_y, hx1 + dest_x, hy1 + dest_y)

        return RenderResult(
            image=img,
            hits=hits,
            island_rect=(float(ix0), float(iy0), float(ix1), float(iy1)),
            logical_width=log_w,
            logical_height=log_h,
            scale=scale,
        )

    @staticmethod
    def _composite_clipped(
        dst: Image.Image,
        src: Image.Image,
        dest_x: int,
        dest_y: int,
        alpha: float,
        clip_x0: int,
        clip_y0: int,
        clip_x1: int,
        clip_y1: int,
    ) -> None:
        sx0 = max(0, clip_x0 - dest_x)
        sy0 = max(0, clip_y0 - dest_y)
        sx1 = min(src.width, clip_x1 - dest_x)
        sy1 = min(src.height, clip_y1 - dest_y)
        if sx1 <= sx0 or sy1 <= sy0:
            return
        piece = src if (sx0 == 0 and sy0 == 0 and sx1 == src.width and sy1 == src.height) else src.crop((sx0, sy0, sx1, sy1))
        if alpha < 0.99:
            piece = _scale_image_alpha(piece, alpha)
        dst.alpha_composite(piece, (dest_x + sx0, dest_y + sy0))

    @staticmethod
    def _empty_state_copy(vm: IslandViewModel) -> tuple[str, str, str]:
        if vm.status == "no_data":
            return NO_DATA_COPY
        if vm.status == "login_required":
            return (
                "需要登录学校平台账号",
                "登录成功后将自动隐藏登录窗并实时显示今日 Token",
                "打开平台登录窗口",
            )
        if vm.status == "worker_down":
            return (
                "平台同步进程未运行",
                vm.message or "点击下方按钮重新启动平台同步组件",
                "重新连接同步进程",
            )
        if vm.status == "error":
            return (
                "读取平台用量遇到问题",
                vm.message or "软件会自动重试，也可手动打开登录窗检查",
                "显示平台登录窗口",
            )
        return (
            "正在连接 AIMS 平台…",
            "已保存登录态会自动恢复，无需重复输入密码",
            "立即刷新同步",
        )

    @staticmethod
    def _footer_action_label(vm: IslandViewModel) -> str:
        if vm.status == "worker_down":
            return "重新连接"
        if vm.status in ("login_required", "error"):
            return "显示登录窗口"
        return "立即同步"

    @staticmethod
    def _footer_status_text(vm: IslandViewModel) -> str:
        if vm.status == "logged_in" and vm.fresh:
            if vm.last_sync_text:
                return f"已登录 · 上次同步 {vm.last_sync_text}"
            return "已登录 · 自动同步中"
        if vm.status == "login_required":
            return "等待完成平台登录…"
        if vm.status == "stale":
            return f"同步延迟（上次 {vm.last_sync_text}）" if vm.last_sync_text else "同步暂时延迟"
        if vm.status == "worker_down":
            return "后台同步进程已停止"
        if vm.status == "error":
            return vm.message or "同步遇到问题，正在重试"
        return vm.message or "正在检查平台登录态…"


# --------------------------------------------------------------------------- Win32 layered surface


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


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


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_byte),
        ("BlendFlags", ctypes.c_byte),
        ("SourceConstantAlpha", ctypes.c_byte),
        ("AlphaFormat", ctypes.c_byte),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class HighResTimerGuard:
    """Enables 1ms Windows multimedia timer only during active animations."""

    def __init__(self) -> None:
        self._active = False
        self._winmm = ctypes.windll.winmm if os.name == "nt" else None

    def set_active(self, active: bool) -> None:
        if self._winmm is None or active == self._active:
            return
        try:
            if active:
                self._winmm.timeBeginPeriod(1)
            else:
                self._winmm.timeEndPeriod(1)
            self._active = active
        except Exception:
            pass

    def close(self) -> None:
        self.set_active(False)


class LayeredWindowSurface:
    """Zero-flicker Win32 per-pixel alpha layered window presenter."""

    GWL_EXSTYLE = -20
    WS_EX_LAYERED = 0x00080000
    WS_EX_TOOLWINDOW = 0x00000080
    WS_EX_APPWINDOW = 0x00040000
    ULW_ALPHA = 0x00000002
    AC_SRC_OVER = 0x00
    AC_SRC_ALPHA = 0x01
    MONITOR_DEFAULTTONEAREST = 2
    SWP_NOZORDER = 0x0004
    SWP_NOACTIVATE = 0x0010
    SWP_NOREDRAW = 0x0008

    def __init__(self, hwnd: int, child_hwnd: int | None = None) -> None:
        self.hwnd = int(hwnd)
        self.child_hwnd = int(child_hwnd) if child_hwnd and int(child_hwnd) != int(hwnd) else None
        self._user32 = ctypes.windll.user32
        self._gdi32 = ctypes.windll.gdi32
        self._setup_signatures()
        self._hdc_screen = self._user32.GetDC(0)
        self._hdc_mem = self._gdi32.CreateCompatibleDC(self._hdc_screen)
        self._hbitmap: int | None = None
        self._old_bitmap: int | None = None
        self._bits = ctypes.c_void_p()
        self._bmp_size = (0, 0)
        self._child_size = (0, 0)
        self._closed = False
        self._apply_layered_style()

    def _setup_signatures(self) -> None:
        self._user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        self._user32.GetWindowLongW.restype = ctypes.c_long
        self._user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        self._user32.SetWindowLongW.restype = ctypes.c_long
        self._user32.GetDC.argtypes = [wintypes.HWND]
        self._user32.GetDC.restype = wintypes.HDC
        self._user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        self._user32.ReleaseDC.restype = ctypes.c_int
        self._user32.GetCursorPos.argtypes = [ctypes.POINTER(_POINT)]
        self._user32.GetCursorPos.restype = wintypes.BOOL
        self._user32.MonitorFromPoint.argtypes = [_POINT, wintypes.DWORD]
        self._user32.MonitorFromPoint.restype = wintypes.HMONITOR
        self._user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]
        self._user32.GetMonitorInfoW.restype = wintypes.BOOL
        self._user32.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        self._user32.SetWindowPos.restype = wintypes.BOOL
        self._user32.UpdateLayeredWindow.argtypes = [
            wintypes.HWND,
            wintypes.HDC,
            ctypes.POINTER(_POINT),
            ctypes.POINTER(_SIZE),
            wintypes.HDC,
            ctypes.POINTER(_POINT),
            wintypes.COLORREF,
            ctypes.POINTER(_BLENDFUNCTION),
            wintypes.DWORD,
        ]
        self._user32.UpdateLayeredWindow.restype = wintypes.BOOL

        self._gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        self._gdi32.CreateCompatibleDC.restype = wintypes.HDC
        self._gdi32.DeleteDC.argtypes = [wintypes.HDC]
        self._gdi32.DeleteDC.restype = wintypes.BOOL
        self._gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        self._gdi32.SelectObject.restype = wintypes.HGDIOBJ
        self._gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        self._gdi32.DeleteObject.restype = wintypes.BOOL
        self._gdi32.CreateDIBSection.argtypes = [
            wintypes.HDC,
            ctypes.POINTER(_BITMAPINFOHEADER),
            wintypes.UINT,
            ctypes.POINTER(ctypes.c_void_p),
            wintypes.HANDLE,
            wintypes.DWORD,
        ]
        self._gdi32.CreateDIBSection.restype = wintypes.HBITMAP

    def _apply_layered_style(self) -> None:
        style = self._user32.GetWindowLongW(self.hwnd, self.GWL_EXSTYLE)
        style = (style | self.WS_EX_LAYERED | self.WS_EX_TOOLWINDOW) & ~self.WS_EX_APPWINDOW
        self._user32.SetWindowLongW(self.hwnd, self.GWL_EXSTYLE, style)

    def get_dpi_scale(self) -> float:
        try:
            dpi = int(self._user32.GetDpiForWindow(self.hwnd))
            if dpi >= 72:
                return dpi / 96.0
        except Exception:
            pass
        return 1.0

    def get_cursor_pos(self) -> tuple[int, int]:
        pt = _POINT()
        if self._user32.GetCursorPos(ctypes.byref(pt)):
            return int(pt.x), int(pt.y)
        return -99999, -99999

    def get_monitor_rect(self, x: int, y: int) -> tuple[int, int, int, int]:
        hmon = self._user32.MonitorFromPoint(_POINT(int(x), int(y)), self.MONITOR_DEFAULTTONEAREST)
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if hmon and self._user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            r = info.rcMonitor
            return int(r.left), int(r.top), int(r.right), int(r.bottom)
        w = self._user32.GetSystemMetrics(0)
        h = self._user32.GetSystemMetrics(1)
        return 0, 0, int(w), int(h)

    def _ensure_dib(self, w: int, h: int) -> None:
        if self._bmp_size == (w, h) and self._hbitmap:
            return
        if self._old_bitmap:
            self._gdi32.SelectObject(self._hdc_mem, self._old_bitmap)
            self._old_bitmap = None
        if self._hbitmap:
            self._gdi32.DeleteObject(self._hbitmap)
            self._hbitmap = None
        bmi = _BITMAPINFOHEADER()
        bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.biWidth = w
        bmi.biHeight = -h
        bmi.biPlanes = 1
        bmi.biBitCount = 32
        bmi.biCompression = 0
        bits = ctypes.c_void_p()
        hbitmap = self._gdi32.CreateDIBSection(
            self._hdc_mem, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0
        )
        if not hbitmap:
            raise OSError("CreateDIBSection failed")
        self._old_bitmap = self._gdi32.SelectObject(self._hdc_mem, hbitmap)
        self._hbitmap = hbitmap
        self._bits = bits
        self._bmp_size = (w, h)

    def move_only(self, x: int, y: int) -> bool:
        """Ultra-fast position-only update (~0.03ms) for zero-latency dragging."""
        if self._closed or not self._hbitmap:
            return False
        pt_dst = _POINT(int(x), int(y))
        return bool(
            self._user32.UpdateLayeredWindow(
                self.hwnd, None, ctypes.byref(pt_dst), None, None, None, 0, None, 0
            )
        )

    def present(self, image: Image.Image, x: int, y: int) -> bool:
        if self._closed:
            return False
        w, h = image.size
        self._ensure_dib(w, h)
        raw = image.convert("RGBa").tobytes("raw", "BGRa")
        ctypes.memmove(self._bits, raw, len(raw))

        pt_dst = _POINT(int(x), int(y))
        pt_src = _POINT(0, 0)
        sz = _SIZE(int(w), int(h))
        bf = _BLENDFUNCTION(self.AC_SRC_OVER, 0, 255, self.AC_SRC_ALPHA)
        ok = bool(
            self._user32.UpdateLayeredWindow(
                self.hwnd,
                self._hdc_screen,
                ctypes.byref(pt_dst),
                ctypes.byref(sz),
                self._hdc_mem,
                ctypes.byref(pt_src),
                0,
                ctypes.byref(bf),
                self.ULW_ALPHA,
            )
        )
        if ok and self.child_hwnd and self._child_size != (w, h):
            self._user32.SetWindowPos(
                self.child_hwnd,
                0,
                0,
                0,
                int(w),
                int(h),
                self.SWP_NOZORDER | self.SWP_NOACTIVATE | self.SWP_NOREDRAW,
            )
            self._child_size = (w, h)
        return ok

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self._old_bitmap and self._hdc_mem:
                self._gdi32.SelectObject(self._hdc_mem, self._old_bitmap)
            if self._hbitmap:
                self._gdi32.DeleteObject(self._hbitmap)
            if self._hdc_mem:
                self._gdi32.DeleteDC(self._hdc_mem)
            if self._hdc_screen:
                self._user32.ReleaseDC(0, self._hdc_screen)
        except Exception:
            pass
        self._hbitmap = None
        self._old_bitmap = None
        self._hdc_mem = None
        self._hdc_screen = None


def get_top_hwnd(tk_root: Any) -> int:
    widget_id = int(tk_root.winfo_id())
    if os.name != "nt":
        return widget_id
    try:
        parent = ctypes.windll.user32.GetParent(widget_id)
        return int(parent) if parent else widget_id
    except Exception:
        return widget_id
