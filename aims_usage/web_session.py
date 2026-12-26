"""Embedded WebView2 worker that reads the real platform account usage.

The platform's ``sk-`` inference keys cannot call management endpoints such as
``/v2/billing/me``.  This worker keeps a persistent WebView2 session instead:
the user signs in on the real platform page once, then the worker evaluates a
same-origin fetch inside that page and publishes the quota payload to a local
state file for the desktop widget.

It is launched as a separate process with ``--web-session-worker`` because
pywebview's WinForms/WebView2 loop must own the main thread.
"""

from __future__ import annotations

import ctypes
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .platform_config import platform_url
from .storage import _atomic_write_json, china_now, data_dir


STATE_FILENAME = "web_session_state.json"
REFRESH_SIGNAL = "web_refresh.signal"
SHOW_SIGNAL = "web_show.signal"
RELOGIN_SIGNAL = "web_relogin.signal"


def _iso_now() -> str:
    return china_now().isoformat(timespec="seconds")


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, str, float)):
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    try:
        number = int(value)
    except (ValueError, OverflowError):
        return None
    return number if number >= 0 else None


def normalize_quota_payload(payload: Any) -> dict[str, Any] | None:
    """Normalize ``GET /v2/billing/me`` into the small shape the widget needs."""
    if not isinstance(payload, dict):
        return None
    if "daily_token_used" not in payload and isinstance(payload.get("data"), dict):
        payload = payload["data"]
    used = _int_or_none(payload.get("daily_token_used"))
    if used is None:
        return None
    data: dict[str, Any] = {
        "usage_day": str(payload.get("usage_day") or ""),
        "daily_token_used": used,
        "daily_token_limit": _int_or_none(payload.get("daily_token_limit")),
        "daily_request_used": _int_or_none(payload.get("daily_request_used")) or 0,
        "daily_request_limit": _int_or_none(payload.get("daily_request_limit")),
        "monthly_token_used": _int_or_none(payload.get("monthly_token_used")) or 0,
        "monthly_token_limit": _int_or_none(payload.get("monthly_token_limit")),
        "monthly_request_used": _int_or_none(payload.get("monthly_request_used")) or 0,
        "unlimited": bool(payload.get("unlimited", False)),
        "warning_threshold_percent": _int_or_none(payload.get("warning_threshold_percent")) or 80,
        "critical_threshold_percent": _int_or_none(payload.get("critical_threshold_percent")) or 95,
    }
    identity = payload.get("user_identity")
    if isinstance(identity, dict):
        data["display_name"] = str(
            identity.get("display_name")
            or identity.get("full_name")
            or identity.get("username")
            or ""
        )
    return data


_same_origin = lambda first, second: (
    urlsplit(first).scheme == urlsplit(second).scheme
    and urlsplit(first).hostname == urlsplit(second).hostname
    and (urlsplit(first).port or (443 if urlsplit(first).scheme == "https" else 80))
    == (urlsplit(second).port or (443 if urlsplit(second).scheme == "https" else 80))
)


def read_web_state(directory: Path | None = None) -> dict[str, Any]:
    path = (directory or data_dir()) / STATE_FILENAME
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _parent_alive(parent_pid: int) -> bool:
    if os.name != "nt":
        try:
            os.kill(parent_pid, 0)
            return True
        except OSError:
            return False
    PROCESS_SYNCHRONIZE = 0x00100000
    WAIT_OBJECT_0 = 0
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel32.WaitForSingleObject.restype = ctypes.c_uint32
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    handle = kernel32.OpenProcess(PROCESS_SYNCHRONIZE, 0, int(parent_pid))
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(handle, 0) != WAIT_OBJECT_0
    finally:
        kernel32.CloseHandle(handle)


def run_worker() -> int:
    """Main entry for the WebView2 worker subprocess."""
    directory = data_dir()
    state_path = directory / STATE_FILENAME
    url = platform_url()
    storage_path = directory / "webview2_profile"
    first_launch = not storage_path.is_dir()
    storage_path.mkdir(parents=True, exist_ok=True)
    parent_pid_raw = os.environ.get("AIMS_PARENT_PID", "")
    try:
        parent_pid = int(parent_pid_raw) if parent_pid_raw else 0
    except ValueError:
        parent_pid = 0

    holder: dict[str, Any] = {
        "status": "starting",
        "message": "正在检查平台登录状态…",
        "data": None,
        "last_success_at": None,
        "page_url": "",
    }

    def publish(status: str, message: str) -> None:
        now = _iso_now()
        payload = {
            "status": status,
            "message": message,
            "pid": os.getpid(),
            "heartbeat_at": now,
            "updated_at": now,
            "last_success_at": holder.get("last_success_at"),
            "data": holder.get("data"),
            "page_url": holder.get("page_url", ""),
        }
        try:
            _atomic_write_json(state_path, payload)
        except OSError:
            pass

    publish("starting", "正在检查平台登录状态…")
    try:
        import webview
    except Exception as exc:
        publish("error", f"加载 WebView2 组件失败：{exc}")
        return 1

    try:
        window = webview.create_window(
            "AIMS 平台登录",
            url,
            width=1040,
            height=780,
            min_size=(860, 600),
            hidden=not first_launch,
            text_select=True,
        )
    except Exception as exc:
        publish("error", f"创建登录窗口失败：{exc}")
        return 1

    def evaluate_fetch(timeout: float = 8.0) -> dict[str, Any] | None:
        event = threading.Event()
        result_holder: dict[str, Any] = {}

        def callback(value: Any) -> None:
            result_holder["value"] = value
            event.set()

        script = r"""
        (async () => {
            const candidates = [];
            const add = (value) => {
                try {
                    const u = new URL(value, location.href);
                    if (u.origin === location.origin && !candidates.includes(u.pathname)) {
                        candidates.push(u.pathname);
                    }
                } catch (e) {}
            };
            // When the app is opened through WebVPN (/http/<token>/...), its
            // API normally lives under the same encrypted prefix. Reuse any
            // /v2/ resource the page already loaded, then try the directory
            // relative path and finally the plain root-relative path used by
            // the direct campus address.
            try {
                for (const entry of performance.getEntriesByType('resource')) {
                    try {
                        const u = new URL(entry.name, location.href);
                        if (u.origin !== location.origin) continue;
                        const marker = u.pathname.indexOf('/v2/');
                        if (marker >= 0) add(u.pathname.slice(0, marker) + '/v2/billing/me');
                    } catch (e) {}
                }
            } catch (e) {}
            if (location.pathname.indexOf('/v2/') < 0) {
                const dir = location.pathname.endsWith('/') ? location.pathname : location.pathname + '/';
                add(dir + 'v2/billing/me');
                add('/v2/billing/me');
            }
            if (!candidates.length) add('/v2/billing/me');

            let last = { status: -1, error: 'no candidate endpoint' };
            try {
                for (const endpoint of candidates) {
                    try {
                        const response = await fetch(endpoint, {
                            method: 'GET',
                            credentials: 'include',
                            cache: 'no-store',
                            headers: { 'Accept': 'application/json' }
                        });
                        const text = await response.text();
                        let body = null;
                        try { body = JSON.parse(text); } catch (e) { body = null; }
                        const result = {
                            status: response.status,
                            url: response.url || endpoint,
                            contentType: response.headers.get('content-type') || '',
                            body: body,
                            text: body === null ? text.slice(0, 300) : '',
                            endpoint,
                            candidates
                        };
                        last = result;
                        const candidate = body && typeof body === 'object' ? (body.data && typeof body.data === 'object' && !Array.isArray(body.data) ? body.data : body) : null;
                        if (response.status === 200 && candidate && ('daily_token_used' in candidate || 'daily_token_limit' in candidate)) {
                            return result;
                        }
                    } catch (e) {
                        last = { status: -1, error: String(e), endpoint, candidates };
                    }
                }
                return last;
            } catch (e) {
                return { status: -1, error: String(e), candidates };
            }
        })()
        """
        try:
            window.evaluate_js(script, callback)
            if not event.wait(timeout):
                return None
            value = result_holder.get("value")
            return value if isinstance(value, dict) else None
        except Exception:
            return None

    stop_event = threading.Event()
    signal_paths = {
        "refresh": directory / REFRESH_SIGNAL,
        "show": directory / SHOW_SIGNAL,
        "relogin": directory / RELOGIN_SIGNAL,
    }

    def worker_loop() -> None:
        window_visible = first_launch
        seen_mtimes: dict[str, float] = {}
        for name, path in signal_paths.items():
            try:
                seen_mtimes[name] = path.stat().st_mtime
            except OSError:
                pass

        def show_window() -> None:
            nonlocal window_visible
            if window_visible:
                return
            try:
                window.show()
                window_visible = True
                try:
                    window.focus()
                except Exception:
                    pass
            except Exception:
                pass

        def hide_window() -> None:
            nonlocal window_visible
            if not window_visible:
                return
            try:
                window.hide()
                window_visible = False
            except Exception:
                pass

        status = "starting"
        last_poll = 0.0
        last_publish = 0.0
        while not stop_event.is_set():
            if parent_pid and not _parent_alive(parent_pid):
                break

            # ----- parent signals -------------------------------------------------
            force_poll = False
            for name, path in signal_paths.items():
                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                if seen_mtimes.get(name) == mtime:
                    continue
                seen_mtimes[name] = mtime
                if name == "refresh":
                    force_poll = True
                elif name == "show":
                    show_window()
                elif name == "relogin":
                    try:
                        window.clear_cookies()
                    except Exception:
                        pass
                    try:
                        window.load_url(url)
                        show_window()
                    except Exception:
                        pass
                    status = "login_required"
                    holder["status"] = status
                    holder["message"] = "请在登录窗口重新登录学校平台。"
                    publish(status, holder["message"])

            now = time.monotonic()
            poll_interval = 3.0 if status in ("logged_in", "no_data") else 1.2
            if force_poll or now - last_poll >= poll_interval:
                last_poll = now
                try:
                    current_url = window.get_current_url() or ""
                except Exception:
                    break
                holder["page_url"] = current_url

                if not _same_origin(current_url, url):
                    status = "login_required"
                    message = "请在登录窗口完成学校平台登录（支持平台账号或统一身份认证）。"
                    holder["status"] = status
                    holder["message"] = message
                    show_window()
                else:
                    result = evaluate_fetch(timeout=6.0)
                    if result is None:
                        # Likely a navigation in progress. Keep the previous
                        # status and retry on the next short interval.
                        pass
                    else:
                        code = int(result.get("status", -1))
                        body = result.get("body")
                        normalized = normalize_quota_payload(body) if code == 200 else None
                        if normalized is not None:
                            holder["data"] = normalized
                            holder["last_success_at"] = _iso_now()
                            status = "logged_in"
                            message = "已同步平台账号用量"
                            holder["status"] = status
                            holder["message"] = message
                            hide_window()
                        elif code == 200 and isinstance(body, dict) and str(body.get("code")) != "401":
                            # An incomplete quota response is not a successful zero reading.
                            status = "no_data"
                            holder["status"] = status
                            holder["message"] = "暂无数据：平台未返回有效的今日用量，正在重试。"
                            holder["data"] = None
                        elif code in (401, 200):
                            status = "login_required"
                            if holder.get("last_success_at") or holder.get("data"):
                                message = "登录已过期，请在弹出的登录窗口重新登录学校平台。"
                            else:
                                message = "需要登录学校平台，请在登录窗口完成登录（支持平台账号或统一身份认证）。"
                            holder["status"] = status
                            holder["message"] = message
                            show_window()
                        elif code == 403:
                            status = "error"
                            message = "当前登录账号没有读取用量接口的权限（403）。"
                            holder["status"] = status
                            holder["message"] = message
                            show_window()
                        else:
                            detail = ""
                            if isinstance(body, dict):
                                detail = str(body.get("message") or body.get("detail") or "")
                            if not detail and result.get("error"):
                                detail = str(result.get("error"))
                            status = "error"
                            message = f"读取平台用量失败（{code}）" + (f"：{detail}" if detail else "")
                            holder["status"] = status
                            holder["message"] = message
                            if not holder.get("data"):
                                show_window()
                last_publish = now
                publish(status, holder.get("message", ""))
            elif now - last_publish >= 2.0:
                last_publish = now
                publish(status, holder.get("message", ""))

            time.sleep(0.2)

        stop_event.set()
        try:
            window.destroy()
        except Exception:
            pass

    thread = threading.Thread(target=worker_loop, name="aims-web-session", daemon=True)
    try:
        webview.start(
            thread.start,
            gui="edgechromium",
            private_mode=False,
            storage_path=str(storage_path),
        )
    except Exception as exc:
        stop_event.set()
        publish("error", f"WebView2 启动失败：{exc}")
        return 1
    stop_event.set()
    if not parent_pid or _parent_alive(parent_pid):
        publish("stopped", "平台登录窗口已关闭。")
    return 0


class WebSessionManager:
    """Parent-side controller for the WebView2 worker subprocess."""

    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or data_dir()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.state_path = self.directory / STATE_FILENAME
        self.refresh_signal = self.directory / REFRESH_SIGNAL
        self.show_signal = self.directory / SHOW_SIGNAL
        self.relogin_signal = self.directory / RELOGIN_SIGNAL
        self.proc: subprocess.Popen | None = None

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _worker_command(self) -> list[str]:
        if getattr(sys, "frozen", False):
            return [sys.executable, "--web-session-worker"]
        executable = Path(sys.executable)
        pythonw = executable.with_name("pythonw.exe")
        if pythonw.exists() and not os.environ.get("AIMS_WORKER_CONSOLE"):
            executable = pythonw
        main_script = Path(__file__).resolve().parent.parent / "main.py"
        return [str(executable), str(main_script), "--web-session-worker"]

    def start(self) -> None:
        if self.running():
            return
        for path in (self.state_path, self.refresh_signal, self.show_signal, self.relogin_signal):
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass
        env = os.environ.copy()
        env["AIMS_PARENT_PID"] = str(os.getpid())
        env["AIMS_PLATFORM_URL"] = platform_url()
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            self._worker_command(),
            env=env,
            cwd=str(Path(__file__).resolve().parent.parent),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )

    def stop(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=4)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
            except OSError:
                pass
        except OSError:
            pass

    def _touch(self, path: Path) -> None:
        if not self.running():
            return
        try:
            path.write_text(str(time.time()), encoding="utf-8")
        except OSError:
            pass

    def request_refresh(self) -> None:
        self._touch(self.refresh_signal)

    def request_show(self) -> None:
        self._touch(self.show_signal)

    def request_relogin(self) -> None:
        self._touch(self.relogin_signal)

    def read_state(self) -> dict[str, Any]:
        return read_web_state(self.directory)
