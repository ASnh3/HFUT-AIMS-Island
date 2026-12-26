"""Tkinter desktop UI for AIMS local usage accounting."""

from __future__ import annotations

import ctypes
import os
import queue
import sys
import threading
import time
import tkinter as tk
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .client import normalize_base_url, validate_api
from .proxy import ProxyStartError, UsageProxy
from .storage import (
    DEFAULT_BASE_URL,
    DEFAULT_PORT,
    ConfigStore,
    UsageLedger,
)


BG = "#0B1220"
CARD = "#111C2E"
FIELD = "#0A1424"
BORDER = "#263449"
TEXT = "#F8FAFC"
MUTED = "#94A3B8"
FAINT = "#64748B"
ACCENT = "#38BDF8"
ACCENT_DARK = "#082F49"
GREEN = "#34D399"
AMBER = "#FBBF24"
RED = "#F87171"
FONT = "Microsoft YaHei UI"
MONO = "Consolas"


def set_dpi_awareness() -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def format_compact(value: int) -> str:
    if value >= 100_000_000:
        text = f"{value / 100_000_000:.2f}".rstrip("0").rstrip(".")
        return f"{text} 亿"
    if value >= 10_000:
        text = f"{value / 10_000:.2f}".rstrip("0").rstrip(".")
        return f"{text} 万"
    return f"{value:,}"


def format_time(iso_value: str | None) -> str:
    if not iso_value:
        return ""
    try:
        return datetime.fromisoformat(iso_value).strftime("%H:%M:%S")
    except ValueError:
        return ""


def apply_autostart(enabled: bool) -> str | None:
    """Add/remove the current user's Run entry. Returns error text or None."""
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
                    executable = Path(sys.executable)
                else:
                    executable = Path(sys.executable)
                    pythonw = executable.with_name("pythonw.exe")
                    if pythonw.exists():
                        executable = pythonw
                if getattr(sys, "frozen", False):
                    command = f'"{executable}"'
                else:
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


class AimsWidgetApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.store = ConfigStore()
        self.config = self.store.load()
        self.ledger = UsageLedger()
        self.proxy: UsageProxy | None = None
        self.events: queue.Queue[tuple[Any, ...]] = queue.Queue()
        self.validating = False
        self.pending: tuple[str, dict[str, Any]] | None = None
        self.editing = False
        self.widget_visible = False
        self._last_render_at = 0.0
        self._last_rendered: tuple[Any, ...] | None = None
        self._copy_reset_job: str | None = None
        self._closed = False

        self.root.configure(bg=BG)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.report_callback_exception = self._report_callback_exception

        self._build_login_frame()
        self._build_widget_frame()
        self.root.after(150, self._startup)
        self.root.after(200, self._heartbeat)

    # ------------------------------------------------------------------ startup

    def _startup(self) -> None:
        if not self.config.get("api_key_protected"):
            self.show_login(editing=False)
            return
        try:
            api_key = self.store.get_api_key()
        except Exception as exc:
            self.show_login(editing=False)
            self.login_status.configure(
                text=f"读取已保存的 API Key 失败（{exc}），请重新填写。", fg=RED
            )
            return
        try:
            proxy = UsageProxy(
                base_url=self.config["base_url"],
                api_key=api_key,
                port=int(self.config["port"]),
                ledger=self.ledger,
            )
            proxy.start()
            self.proxy = proxy
        except Exception as exc:
            self.show_login(editing=True)
            self.login_status.configure(text=f"启动本地代理失败：{exc}", fg=RED)
            return
        self.show_widget()

    # ------------------------------------------------------------------ login UI

    def _entry(self, parent: tk.Misc, variable: tk.StringVar, **kwargs: Any) -> tk.Entry:
        entry = tk.Entry(
            parent,
            textvariable=variable,
            bg=FIELD,
            fg=TEXT,
            insertbackground=TEXT,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            font=(FONT, 10),
            **kwargs,
        )
        return entry

    def _build_login_frame(self) -> None:
        self.login_frame = tk.Frame(self.root, bg=BG)
        wrap = tk.Frame(self.login_frame, bg=BG)
        wrap.pack(fill="both", expand=True, padx=34, pady=26)

        tk.Label(
            wrap,
            text="AIMS  ·  本地用量",
            bg=BG,
            fg=ACCENT,
            font=(FONT, 10, "bold"),
        ).pack(anchor="w")
        tk.Label(
            wrap,
            text="用 API Key 登录",
            bg=BG,
            fg=TEXT,
            font=(FONT, 21, "bold"),
        ).pack(anchor="w", pady=(6, 4))
        tk.Label(
            wrap,
            text="登录后启动本机代理，把客户端的 Base URL 指过来，即可按调用累计今日 Token。",
            bg=BG,
            fg=MUTED,
            font=(FONT, 9),
            justify="left",
            wraplength=450,
        ).pack(anchor="w", pady=(0, 14))

        card = tk.Frame(
            wrap,
            bg=CARD,
            highlightthickness=1,
            highlightbackground=BORDER,
            padx=20,
            pady=18,
        )
        card.pack(fill="x")

        self.base_url_var = tk.StringVar(value=DEFAULT_BASE_URL)
        self.api_key_var = tk.StringVar()
        self.port_var = tk.StringVar(value=str(DEFAULT_PORT))
        self.topmost_var = tk.BooleanVar(value=True)
        self.autostart_var = tk.BooleanVar(value=False)

        tk.Label(
            card, text="API Base URL", bg=CARD, fg=MUTED, font=(FONT, 9)
        ).pack(anchor="w")
        base_entry = self._entry(card, self.base_url_var)
        base_entry.pack(fill="x", ipady=8, pady=(4, 12))

        tk.Label(card, text="API Key", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
        key_row = tk.Frame(card, bg=CARD)
        key_row.pack(fill="x", pady=(4, 12))
        self.key_entry = self._entry(key_row, self.api_key_var, show="•")
        self.key_entry.pack(side="left", fill="x", expand=True, ipady=8)
        self.show_key_button = tk.Button(
            key_row,
            text="显示",
            command=self._toggle_key_visibility,
            bg=FIELD,
            fg=MUTED,
            activebackground=BORDER,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=(FONT, 9),
            cursor="hand2",
            padx=12,
            pady=8,
        )
        self.show_key_button.pack(side="left", padx=(8, 0))

        options = tk.Frame(card, bg=CARD)
        options.pack(fill="x", pady=(0, 12))
        port_box = tk.Frame(options, bg=CARD)
        port_box.pack(side="left")
        tk.Label(port_box, text="本地代理端口", bg=CARD, fg=MUTED, font=(FONT, 9)).pack(
            anchor="w"
        )
        port_entry = self._entry(port_box, self.port_var, width=8, justify="center")
        port_entry.pack(anchor="w", ipady=6, pady=(4, 0))

        checks = tk.Frame(options, bg=CARD)
        checks.pack(side="left", padx=(24, 0), pady=(11, 0))
        for text, variable in (("窗口置顶", self.topmost_var), ("开机自启", self.autostart_var)):
            tk.Checkbutton(
                checks,
                text=text,
                variable=variable,
                bg=CARD,
                fg=TEXT,
                activebackground=CARD,
                activeforeground=TEXT,
                selectcolor=FIELD,
                highlightthickness=0,
                bd=0,
                font=(FONT, 9),
                cursor="hand2",
            ).pack(side="left", padx=(0, 14))

        self.login_status = tk.Label(
            card,
            text="",
            bg=CARD,
            fg=MUTED,
            font=(FONT, 9),
            justify="left",
            anchor="w",
            wraplength=420,
            height=2,
        )
        self.login_status.pack(fill="x", pady=(0, 8))

        self.login_button = tk.Button(
            card,
            text="验证并登录",
            command=self._submit_login,
            bg=ACCENT,
            fg=ACCENT_DARK,
            activebackground="#7DD3FC",
            activeforeground=ACCENT_DARK,
            disabledforeground="#475569",
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=(FONT, 10, "bold"),
            cursor="hand2",
            pady=9,
        )
        self.login_button.pack(fill="x")
        self.back_button = tk.Button(
            card,
            text="返回用量看板",
            command=self._cancel_edit,
            bg=CARD,
            fg=MUTED,
            activebackground=CARD,
            activeforeground=TEXT,
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=(FONT, 9),
            cursor="hand2",
            pady=5,
        )
        self.back_button.pack(fill="x", pady=(5, 0))

        tk.Label(
            wrap,
            text=(
                "口径说明：平台 API Key 只能调用推理接口，不能读取账号账本。"
                "本软件只统计经过本机代理的调用，按上游响应的 usage 记账；"
                "其他设备、网页端和直连平台的调用不会计入。"
            ),
            bg=BG,
            fg=FAINT,
            font=(FONT, 8),
            justify="left",
            wraplength=450,
        ).pack(anchor="w", pady=(14, 4))
        tk.Label(
            wrap,
            text="API Key 使用 Windows DPAPI 加密后保存在当前用户目录，仅本机可解密。",
            bg=BG,
            fg=FAINT,
            font=(FONT, 8),
            justify="left",
            wraplength=450,
        ).pack(anchor="w")

        self.key_entry.bind("<Return>", lambda _event: self._submit_login())
        base_entry.bind("<Return>", lambda _event: self._submit_login())
        port_entry.bind("<Return>", lambda _event: self._submit_login())

    def _toggle_key_visibility(self) -> None:
        if self.key_entry.cget("show"):
            self.key_entry.configure(show="")
            self.show_key_button.configure(text="隐藏")
        else:
            self.key_entry.configure(show="•")
            self.show_key_button.configure(text="显示")

    def _set_login_values(self, config: dict[str, Any], api_key: str = "") -> None:
        self.base_url_var.set(str(config.get("base_url") or DEFAULT_BASE_URL))
        self.api_key_var.set(api_key)
        self.port_var.set(str(config.get("port") or DEFAULT_PORT))
        self.topmost_var.set(bool(config.get("topmost", True)))
        self.autostart_var.set(bool(config.get("autostart", False)))
        self.key_entry.configure(show="•")
        self.show_key_button.configure(text="显示")

    def show_login(self, *, editing: bool) -> None:
        self.editing = editing
        self.widget_visible = False
        self.widget_frame.pack_forget()
        self.login_frame.pack(fill="both", expand=True)
        self.root.title("AIMS 用量 · 设置" if editing else "AIMS 用量 · API 登录")
        self.root.attributes("-topmost", False)
        self.root.resizable(False, False)
        self.login_button.configure(state="normal", text="保存并重启代理" if editing else "验证并登录")
        if editing:
            self.back_button.pack(fill="x", pady=(5, 0))
        else:
            self.back_button.pack_forget()
        self.login_frame.update_idletasks()
        width = 540
        height = max(600, self.login_frame.winfo_reqheight() + 2)
        x = max(0, (self.root.winfo_screenwidth() - width) // 2)
        y = max(0, (self.root.winfo_screenheight() - height) // 2 - 20)
        self.root.geometry(f"{width}x{height}+{x}+{y}")

    def _cancel_edit(self) -> None:
        if self.validating:
            return
        if self.proxy is not None and self.config.get("api_key_protected"):
            self.show_widget()
        else:
            self.close()

    def _read_login_form(self) -> dict[str, Any]:
        base_url = normalize_base_url(self.base_url_var.get())
        api_key = self.api_key_var.get().strip()
        port_text = self.port_var.get().strip()
        if not base_url:
            raise ValueError("请填写 API Base URL。")
        parsed = urlsplit(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("API 地址格式不正确，应类似 https://aims.example.edu/v1。")
        if not api_key:
            raise ValueError("请填写 API Key。")
        if any(character.isspace() for character in api_key):
            raise ValueError("API Key 中不应包含空格或换行。")
        try:
            port = int(port_text)
        except ValueError as exc:
            raise ValueError("本地代理端口必须是整数。") from exc
        if not (1024 <= port <= 65535):
            raise ValueError("本地代理端口建议在 1024–65535 之间。")
        return {
            "base_url": base_url,
            "api_key": api_key,
            "port": port,
            "topmost": bool(self.topmost_var.get()),
            "autostart": bool(self.autostart_var.get()),
        }

    def _submit_login(self) -> None:
        if self.validating:
            return
        try:
            payload = self._read_login_form()
        except ValueError as exc:
            self.login_status.configure(text=str(exc), fg=RED)
            return
        self.validating = True
        self.login_button.configure(state="disabled", text="正在验证 API Key…")
        self.back_button.configure(state="disabled")
        self.login_status.configure(
            text="正在请求 /models 验证 API Key。这一步不消耗模型 Token。", fg=MUTED
        )
        request_id = uuid.uuid4().hex
        self.pending = (request_id, payload)

        def worker() -> None:
            ok, message, models = validate_api(payload["base_url"], payload["api_key"])
            self.events.put(("validated", request_id, ok, message, models))

        threading.Thread(target=worker, name="aims-login-validation", daemon=True).start()

    def _handle_validated(
        self,
        payload: dict[str, Any],
        ok: bool,
        message: str,
        models: list[str],
    ) -> None:
        self.validating = False
        self.login_button.configure(
            state="normal", text="保存并重启代理" if self.editing else "验证并登录"
        )
        self.back_button.configure(state="normal")
        if not ok:
            self.login_status.configure(text=message, fg=RED)
            return
        self.login_status.configure(
            text=message + " 正在启动本地代理…", fg=GREEN
        )
        self.root.update_idletasks()
        self._complete_login(payload, message)

    def _complete_login(self, payload: dict[str, Any], validation_message: str) -> None:
        old_proxy = self.proxy
        old_config = dict(self.config)
        api_key = payload["api_key"]

        # Encrypt first; if DPAPI fails, don't disturb the running proxy.
        try:
            from .security import protect_text

            protected = protect_text(api_key)
        except Exception as exc:
            self.login_status.configure(text=f"无法加密保存 API Key：{exc}", fg=RED)
            return

        new_proxy = UsageProxy(
            base_url=payload["base_url"],
            api_key=api_key,
            port=payload["port"],
            ledger=self.ledger,
        )
        old_port = old_proxy.port if old_proxy is not None else None
        old_stopped = False
        try:
            if old_proxy is not None and old_port == payload["port"]:
                # Same port requires stopping the old listener first.
                old_proxy.stop()
                old_stopped = True
            new_proxy.start()
        except ProxyStartError as exc:
            if old_stopped and old_proxy is not None:
                try:
                    old_proxy.start()
                    self.proxy = old_proxy
                except Exception:
                    self.proxy = None
            self.login_status.configure(text=str(exc), fg=RED)
            return
        except Exception as exc:
            if old_stopped and old_proxy is not None:
                try:
                    old_proxy.start()
                    self.proxy = old_proxy
                except Exception:
                    self.proxy = None
            self.login_status.configure(text=f"启动本地代理失败：{exc}", fg=RED)
            return

        if old_proxy is not None and not old_stopped:
            old_proxy.stop()
        self.proxy = new_proxy

        new_config = {
            "base_url": payload["base_url"],
            "api_key_protected": protected,
            "port": int(payload["port"]),
            "topmost": bool(payload["topmost"]),
            "autostart": bool(payload["autostart"]),
        }
        try:
            self.store.save(new_config)
        except Exception as exc:
            # Extremely unlikely, but report it and keep the proxy usable.
            self.login_status.configure(text=f"代理已启动，但保存配置失败：{exc}", fg=RED)
            self.config = new_config
            return
        self.config = new_config

        autostart_error = None
        if bool(old_config.get("autostart", False)) != bool(new_config["autostart"]):
            autostart_error = apply_autostart(bool(new_config["autostart"]))
        self._last_rendered = None
        self.show_widget()
        if autostart_error:
            self.login_status.configure(text=f"开机自启设置失败：{autostart_error}", fg=RED)
            self.show_login(editing=True)
            self.login_status.configure(text=f"开机自启设置失败：{autostart_error}", fg=RED)
            self.config = self.store.load()

    # ---------------------------------------------------------------- widget UI

    def _flat_button(self, parent: tk.Misc, text: str, command, **kwargs: Any) -> tk.Button:
        return tk.Button(
            parent,
            text=text,
            command=command,
            bg=kwargs.pop("bg", BG),
            fg=kwargs.pop("fg", MUTED),
            activebackground=kwargs.pop("activebackground", CARD),
            activeforeground=kwargs.pop("activeforeground", TEXT),
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=kwargs.pop("font", (FONT, 9)),
            cursor="hand2",
            padx=kwargs.pop("padx", 8),
            pady=kwargs.pop("pady", 4),
            **kwargs,
        )

    def _build_widget_frame(self) -> None:
        self.widget_frame = tk.Frame(self.root, bg=BG)
        wrap = tk.Frame(self.widget_frame, bg=BG)
        wrap.pack(fill="both", expand=True, padx=22, pady=17)

        header = tk.Frame(wrap, bg=BG)
        header.pack(fill="x")
        self.status_dot = tk.Label(
            header, text="●", bg=BG, fg=GREEN, font=(FONT, 11)
        )
        self.status_dot.pack(side="left")
        tk.Label(
            header,
            text="AIMS 今日用量",
            bg=BG,
            fg=TEXT,
            font=(FONT, 11, "bold"),
        ).pack(side="left", padx=(4, 0))
        self._flat_button(header, "刷新", self._manual_refresh).pack(side="right")
        self._flat_button(header, "设置", self._open_settings).pack(side="right", padx=(0, 2))

        self.big_total_label = tk.Label(
            wrap,
            text="0",
            bg=BG,
            fg=TEXT,
            font=(FONT, 31, "bold"),
            anchor="w",
        )
        self.big_total_label.pack(fill="x", pady=(11, 0))
        tk.Label(
            wrap,
            text="今日已用 Token（输入 + 输出）",
            bg=BG,
            fg=MUTED,
            font=(FONT, 9),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))
        self.exact_label = tk.Label(
            wrap,
            text="精确值 0 · 输入 0 / 输出 0",
            bg=BG,
            fg=MUTED,
            font=(FONT, 9),
            anchor="w",
        )
        self.exact_label.pack(fill="x")

        tk.Frame(wrap, bg=BORDER, height=1).pack(fill="x", pady=(13, 12))
        stats = tk.Frame(wrap, bg=BG)
        stats.pack(fill="x")
        self.requests_label = tk.Label(
            stats,
            text="请求 0 次",
            bg=BG,
            fg=TEXT,
            font=(FONT, 9, "bold"),
        )
        self.requests_label.pack(side="left")
        self.updated_label = tk.Label(
            stats,
            text="尚未收到代理请求",
            bg=BG,
            fg=FAINT,
            font=(FONT, 8),
        )
        self.updated_label.pack(side="right")

        proxy_card = tk.Frame(
            wrap,
            bg=CARD,
            highlightthickness=1,
            highlightbackground=BORDER,
            padx=12,
            pady=10,
        )
        proxy_card.pack(fill="x", pady=(12, 9))
        top = tk.Frame(proxy_card, bg=CARD)
        top.pack(fill="x")
        self.proxy_status_label = tk.Label(
            top,
            text="● 本地代理运行中",
            bg=CARD,
            fg=GREEN,
            font=(FONT, 8, "bold"),
        )
        self.proxy_status_label.pack(side="left")
        self.copy_button = self._flat_button(
            top,
            "复制地址",
            self._copy_proxy_url,
            bg=CARD,
            fg=ACCENT,
            activebackground=BORDER,
            font=(FONT, 8, "bold"),
            padx=4,
            pady=1,
        )
        self.copy_button.pack(side="right")
        self.proxy_url_label = tk.Label(
            proxy_card,
            text="",
            bg=CARD,
            fg=TEXT,
            font=(MONO, 11, "bold"),
            anchor="w",
        )
        self.proxy_url_label.pack(fill="x", pady=(5, 0))
        tk.Label(
            proxy_card,
            text="把客户端 Base URL 改成此地址，API Key 保持不变。",
            bg=CARD,
            fg=MUTED,
            font=(FONT, 8),
            anchor="w",
        ).pack(fill="x", pady=(4, 0))

        self.note_label = tk.Label(
            wrap,
            text="仅统计经由本机代理的调用，不计入网页端、其他设备或直连请求。",
            bg=BG,
            fg=FAINT,
            font=(FONT, 8),
            justify="left",
            anchor="w",
            wraplength=336,
            height=2,
        )
        self.note_label.pack(fill="x")

    def show_widget(self) -> None:
        self.editing = False
        self.login_frame.pack_forget()
        self.widget_frame.pack(fill="both", expand=True)
        self.widget_visible = True
        self.root.title("AIMS 今日用量")
        self.root.attributes("-topmost", bool(self.config.get("topmost", True)))
        self.root.resizable(False, False)
        self.widget_frame.update_idletasks()
        width = 380
        height = max(336, self.widget_frame.winfo_reqheight())
        screen_width = self.root.winfo_screenwidth()
        x = max(0, screen_width - width - 28)
        y = 64
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self._last_rendered = None
        self._refresh_widget(force=True)

    def _open_settings(self) -> None:
        if self.validating:
            return
        self.show_login_for_edit()

    def show_login_for_edit(self) -> None:
        try:
            api_key = self.store.get_api_key()
        except Exception:
            api_key = ""
        self._set_login_values(self.config, api_key)
        self.login_status.configure(text="", fg=MUTED)
        self.show_login(editing=True)
        if not api_key:
            self.login_status.configure(text="请重新输入 API Key。", fg=AMBER)

    def _copy_proxy_url(self) -> None:
        if self.proxy is None:
            return
        url = self.proxy.local_base_url
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(url)
            self.root.update_idletasks()
            self.copy_button.configure(text="已复制", fg=GREEN)
            if self._copy_reset_job is not None:
                try:
                    self.root.after_cancel(self._copy_reset_job)
                except tk.TclError:
                    pass
            self._copy_reset_job = self.root.after(1600, self._reset_copy_button)
        except tk.TclError:
            pass

    def _reset_copy_button(self) -> None:
        self._copy_reset_job = None
        try:
            if self.copy_button.winfo_exists():
                self.copy_button.configure(text="复制地址", fg=ACCENT)
        except tk.TclError:
            pass

    def _manual_refresh(self) -> None:
        self._last_rendered = None
        self._refresh_widget(force=True)

    def _refresh_widget(self, force: bool = False) -> None:
        if not self.widget_visible:
            return
        snapshot = self.ledger.snapshot()
        running = self.proxy is not None and self.proxy.running
        url = self.proxy.local_base_url if self.proxy is not None else "—"
        state = (
            snapshot.get("day"),
            snapshot["total_tokens"],
            snapshot["input_tokens"],
            snapshot["output_tokens"],
            snapshot["requests"],
            snapshot["uncounted_requests"],
            snapshot.get("updated_at"),
            running,
            url,
        )
        if not force and state == self._last_rendered:
            return
        self._last_rendered = state
        total = int(snapshot["total_tokens"])
        input_tokens = int(snapshot["input_tokens"])
        output_tokens = int(snapshot["output_tokens"])
        requests = int(snapshot["requests"])
        uncounted = int(snapshot["uncounted_requests"])

        self.big_total_label.configure(text=format_compact(total))
        self.exact_label.configure(
            text=(
                f"精确值 {total:,} · 输入 {input_tokens:,} / 输出 {output_tokens:,}"
            )
        )
        self.requests_label.configure(text=f"请求 {requests} 次")
        stamp = format_time(snapshot.get("updated_at"))
        self.updated_label.configure(
            text=f"更新于 {stamp}" if stamp else "尚未收到代理请求"
        )
        self.proxy_url_label.configure(text=url)
        if running:
            self.status_dot.configure(fg=GREEN)
            self.proxy_status_label.configure(text="● 本地代理运行中", fg=GREEN)
        else:
            self.status_dot.configure(fg=RED)
            self.proxy_status_label.configure(text="● 本地代理未运行", fg=RED)
        if uncounted > 0:
            self.note_label.configure(
                text=(
                    f"有 {uncounted} 次请求上游未返回 usage，未计入 Token。"
                    "仅统计经由本机代理的调用。"
                ),
                fg=AMBER,
            )
        else:
            self.note_label.configure(
                text="仅统计经由本机代理的调用，不计入网页端、其他设备或直连请求。",
                fg=FAINT,
            )

    # ------------------------------------------------------------------ event loop

    def _heartbeat(self) -> None:
        if self._closed:
            return
        try:
            while True:
                event = self.events.get_nowait()
                if event and event[0] == "validated":
                    _, request_id, ok, message, models = event
                    if self.pending is not None and self.pending[0] == request_id:
                        payload = self.pending[1]
                        self.pending = None
                        if self._closed:
                            return
                        self._handle_validated(payload, ok, message, models)
        except queue.Empty:
            pass
        now = time.monotonic()
        if self.widget_visible and now - self._last_render_at >= 0.8:
            self._last_render_at = now
            self._refresh_widget()
        self.root.after(150, self._heartbeat)

    def _report_callback_exception(self, exc_type, exc_value, exc_traceback) -> None:
        # Avoid a Tk traceback dialog with no stderr when packaged as a windowed exe.
        try:
            self.login_status.configure(text=f"界面操作失败：{exc_value}", fg=RED)
        except Exception:
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proxy = self.proxy
        self.proxy = None
        if proxy is not None:
            try:
                proxy.stop()
            except Exception:
                pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def main() -> int:
    set_dpi_awareness()
    root = tk.Tk()
    icon_base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    icon_path = icon_base / "assets" / "aims.ico"
    if icon_path.exists():
        try:
            root.iconbitmap(default=str(icon_path))
        except tk.TclError:
            pass
    root.withdraw()
    try:
        app = AimsWidgetApp(root)
        root.deiconify()
        root.mainloop()
        return 0
    except Exception as exc:
        try:
            from tkinter import messagebox

            messagebox.showerror("AIMS 用量", f"启动失败：{exc}")
        except Exception:
            pass
        return 1
