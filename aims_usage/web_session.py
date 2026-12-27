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
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .platform_config import platform_url
from .security import protect_text, unprotect_text
from .storage import _atomic_write_json, china_now, data_dir, today_key


STATE_FILENAME = "web_session_state.json"
REFRESH_SIGNAL = "web_refresh.signal"
SHOW_SIGNAL = "web_show.signal"
RELOGIN_SIGNAL = "web_relogin.signal"
API_REQUEST_FILENAME = "web_api_request.json"
API_RESPONSE_FILENAME = "web_api_response.json"
BREAKDOWN_REFRESH_INTERVAL = 12.0
API_REQUEST_TTL = 12.0
API_RESPONSE_TTL = 30.0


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


def _quota_body(payload: dict[str, Any]) -> dict[str, Any]:
    if "daily_token_used" not in payload and isinstance(payload.get("data"), dict):
        return payload["data"]
    return payload


def _account_marker(body: dict[str, Any]) -> tuple[str, ...]:
    """Compare accounts in memory without persisting platform identifiers."""
    identity = body.get("user_identity")
    if not isinstance(identity, dict):
        identity = {}
    return (
        str(body.get("user_id") or identity.get("user_id") or identity.get("id") or ""),
        str(identity.get("username") or identity.get("display_name") or identity.get("full_name") or ""),
    )


def normalize_quota_payload(payload: Any) -> dict[str, Any] | None:
    """Normalize ``GET /v2/billing/me`` into the small shape the widget needs."""
    if not isinstance(payload, dict):
        return None
    payload = _quota_body(payload)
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


def normalize_breakdown_payload(payload: Any) -> dict[str, int | None] | None:
    """Normalize ``POST /v2/usage/breakdown`` into daily input/output token counts."""
    if not isinstance(payload, dict):
        return None
    body = payload.get("data") if isinstance(payload.get("data"), dict) and "summary" not in payload else payload
    summary = body.get("summary")
    items = body.get("items")
    if not isinstance(items, list) and not isinstance(summary, dict):
        return None

    def total(field: str) -> int | None:
        value = _int_or_none(summary.get(field)) if isinstance(summary, dict) else None
        if value is not None or not isinstance(items, list):
            return value
        if not items and isinstance(summary, dict):
            return None
        values = [_int_or_none(row.get(field)) if isinstance(row, dict) else None for row in items]
        if field != "cached_input_tokens" and None in values:
            return None
        return sum(n for n in values if n is not None)

    inp, out = total("input_tokens"), total("output_tokens")
    if inp is None and out is None:
        return None
    return {
        "daily_input_tokens": inp,
        "daily_output_tokens": out,
        "daily_cached_input_tokens": total("cached_input_tokens"),
    }


def _extract_metrics_map(metrics_payload: Any) -> dict[str, dict[str, int]]:
    """Map api_key id -> {requests, total_tokens} from ``/v2/api-keys/metrics-summary``."""
    result: dict[str, dict[str, int]] = {}
    if isinstance(metrics_payload, dict) and isinstance(metrics_payload.get("data"), (dict, list)):
        metrics_payload = metrics_payload["data"]

    if isinstance(metrics_payload, dict):
        items = metrics_payload.get("items")
        if isinstance(items, list):
            metrics_payload = items
        else:
            for key_id, entry in metrics_payload.items():
                if not isinstance(entry, dict):
                    continue
                reqs = _int_or_none(
                    entry.get("request_count")
                    if "request_count" in entry
                    else entry.get("requests", entry.get("api_requests"))
                )
                toks = _int_or_none(entry.get("total_tokens"))
                if reqs is not None or toks is not None:
                    result[str(key_id)] = {
                        "requests": reqs or 0,
                        "total_tokens": toks or 0,
                    }
            return result

    if isinstance(metrics_payload, list):
        for entry in metrics_payload:
            if not isinstance(entry, dict):
                continue
            key_id = entry.get("api_key_id", entry.get("id", entry.get("key_id")))
            if key_id is None:
                continue
            reqs = _int_or_none(
                entry.get("request_count")
                if "request_count" in entry
                else entry.get("requests", entry.get("api_requests"))
            )
            toks = _int_or_none(entry.get("total_tokens"))
            result[str(key_id)] = {
                "requests": reqs or 0,
                "total_tokens": toks or 0,
            }
    return result


def normalize_api_keys_payload(payload: Any, metrics_payload: Any = None) -> list[dict[str, Any]]:
    """Normalize ``GET /v2/api-keys`` (and optional metrics summary) into UI-ready items."""
    raw_items: Any = None
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        if isinstance(payload.get("items"), list):
            raw_items = payload["items"]
        elif isinstance(payload.get("data"), dict) and isinstance(payload["data"].get("items"), list):
            raw_items = payload["data"]["items"]
        elif isinstance(payload.get("data"), list):
            raw_items = payload["data"]
    if not isinstance(raw_items, list):
        return []

    metrics_map = _extract_metrics_map(metrics_payload)
    cleaned: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        key_id = item.get("id")
        if key_id is None:
            continue
        id_str = str(key_id)
        metric = metrics_map.get(id_str, {})
        inline_reqs = _int_or_none(
            item.get("request_count")
            if "request_count" in item
            else item.get("requests", item.get("api_requests"))
        )
        inline_tokens = _int_or_none(item.get("total_tokens"))
        reqs = inline_reqs if inline_reqs is not None else metric.get("requests")
        tokens = inline_tokens if inline_tokens is not None else metric.get("total_tokens")
        scope_val = item.get("scope")
        scopes = [str(s) for s in scope_val] if isinstance(scope_val, list) else []
        cleaned.append(
            {
                "id": key_id,
                "name": str(item.get("name") or "未命名密钥"),
                "description": str(item.get("description") or ""),
                "masked_value": str(item.get("masked_value") or ""),
                "can_reveal": item.get("can_reveal") is not False,
                "expires_at": str(item["expires_at"]) if item.get("expires_at") else None,
                "created_at": str(item["created_at"]) if item.get("created_at") else None,
                "scope": scopes,
                "requests": reqs,
                "total_tokens": tokens,
            }
        )
    return cleaned


def build_create_api_key_payload(
    *,
    name: str,
    expires_in_seconds: int = 0,
    description: str = "",
) -> dict[str, Any]:
    """Construct a platform-compatible ``POST /v2/api-keys`` payload."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("请输入 API 密钥名称")
    if len(clean_name) > 100:
        clean_name = clean_name[:100]
    try:
        ttl = max(0, int(expires_in_seconds))
    except (TypeError, ValueError):
        ttl = 0
    return {
        "name": clean_name,
        "description": description.strip()[:300],
        "scope": ["inference"],
        "expires_in": ttl,
        "allowed_model_names": [],
        "model_payment_priority": "personal_first",
        "model_payment_group_ids": [],
        "rate_limit": None,
        "rpm_limit": None,
        "tpm_limit": None,
        "max_concurrency": None,
        "allowed_cidrs": [],
        "budget_limit": None,
        "token_limit": None,
    }


def validate_api_key_id(raw_id: Any) -> str:
    """Validate an API key identifier before interpolating into a ``/v2/api-keys/{id}`` path."""
    key_id = str(raw_id or "").strip()
    if not key_id or any(ch not in "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ_-" for ch in key_id):
        raise ValueError("无效的密钥 ID。")
    return key_id


def _extract_error_detail(body: Any, fallback: str = "") -> str:
    if isinstance(body, dict):
        for field in ("message", "detail", "reason"):
            val = body.get(field)
            if isinstance(val, str) and val.strip():
                return val.strip()
        err = body.get("error")
        if isinstance(err, dict):
            msg = err.get("message")
            if isinstance(msg, str) and msg.strip():
                return msg.strip()
    return fallback.strip()


def _v2_prefix_from_endpoint(endpoint: str | None) -> str:
    if not endpoint:
        return ""
    marker = endpoint.find("/v2/")
    return endpoint[:marker] if marker >= 0 else ""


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
        "account_epoch": "",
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
            "account_epoch": holder["account_epoch"],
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

    def evaluate_api_call(
        path_suffix: str,
        *,
        method: str = "GET",
        json_body: dict[str, Any] | None = None,
        timeout: float = 8.0,
        v2_prefix: str | None = None,
    ) -> dict[str, Any] | None:
        event = threading.Event()
        result_holder: dict[str, Any] = {}

        def callback(value: Any) -> None:
            result_holder["value"] = value
            event.set()

        cfg_json = json.dumps(
            {
                "suffix": path_suffix,
                "method": method.upper(),
                "body": json_body,
                "prefix": v2_prefix,
            },
            ensure_ascii=False,
        )
        script = (
            "(async () => {"
            f"const cfg = {cfg_json};"
            r"""
            const normalizePrefix = (raw) => {
                if (!raw || typeof raw !== 'string') return '';
                return raw.endsWith('/') ? raw.slice(0, -1) : raw;
            };
            const resolvePrefix = () => {
                if (typeof cfg.prefix === 'string' && cfg.prefix !== '') {
                    return normalizePrefix(cfg.prefix);
                }
                try {
                    for (const entry of performance.getEntriesByType('resource')) {
                        try {
                            const u = new URL(entry.name, location.href);
                            if (u.origin !== location.origin) continue;
                            const marker = u.pathname.indexOf('/v2/');
                            if (marker >= 0) return normalizePrefix(u.pathname.slice(0, marker));
                        } catch (e) {}
                    }
                } catch (e) {}
                if (location.pathname.indexOf('/v2/') < 0 && location.pathname !== '/') {
                    const dir = location.pathname.endsWith('/') ? location.pathname.slice(0, -1) : location.pathname;
                    if (dir.startsWith('/http/') || dir.startsWith('/https/')) {
                        return dir;
                    }
                }
                return '';
            };
            const suffix = cfg.suffix.startsWith('/') ? cfg.suffix : ('/' + cfg.suffix);
            const endpoint = resolvePrefix() + suffix;
            try {
                const headers = { 'Accept': 'application/json' };
                const opts = {
                    method: cfg.method || 'GET',
                    credentials: 'include',
                    cache: 'no-store',
                    headers,
                };
                if (cfg.body !== null && cfg.body !== undefined) {
                    headers['Content-Type'] = 'application/json';
                    opts.body = JSON.stringify(cfg.body);
                }
                const response = await fetch(endpoint, opts);
                const text = await response.text();
                let body = null;
                try { body = JSON.parse(text); } catch (e) { body = null; }
                return {
                    status: response.status,
                    url: response.url || endpoint,
                    contentType: response.headers.get('content-type') || '',
                    body,
                    text: body === null ? text.slice(0, 300) : '',
                    endpoint,
                };
            } catch (e) {
                return { status: -1, error: String(e), endpoint };
            }
            })()
            """
        )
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
    api_request_path = directory / API_REQUEST_FILENAME
    api_response_path = directory / API_RESPONSE_FILENAME
    response_deadline = 0.0

    def _cleanup_api_files() -> None:
        for p in (api_request_path, api_response_path):
            try:
                p.unlink()
            except OSError:
                pass

    def _write_api_response(
        req_id: str,
        action: str,
        *,
        ok: bool,
        status_code: int,
        data: Any = None,
        error: str = "",
    ) -> None:
        nonlocal response_deadline
        payload = {
            "id": req_id,
            "action": action,
            "ok": ok,
            "status": status_code,
            "data": data,
            "error": error,
            "updated_at": _iso_now(),
        }
        try:
            sealed = protect_text(json.dumps(payload, ensure_ascii=False))
            response = {"id": req_id, "protected": sealed}
        except (OSError, RuntimeError, ValueError):
            # The platform may already have completed a write. Never retry it automatically.
            response = {"id": req_id, "ok": False, "error": "无法保护返回数据，请刷新列表确认操作结果。"}
        try:
            _atomic_write_json(api_response_path, response)
            response_deadline = time.monotonic() + API_RESPONSE_TTL
        except OSError:
            pass

    def worker_loop() -> None:
        nonlocal response_deadline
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

        v2_prefix = ""
        account_marker: tuple[str, ...] | None = None
        breakdown_cache: dict[str, Any] = {}
        handled_request_id = ""

        def clear_account() -> None:
            nonlocal account_marker, v2_prefix
            account_marker = None
            v2_prefix = ""
            breakdown_cache.clear()
            holder.update(data=None, last_success_at=None, account_epoch="")
            _cleanup_api_files()

        def fetch_today_breakdown(usage_day: str) -> dict[str, int | None] | None:
            day = usage_day.strip() or today_key()
            res = evaluate_api_call(
                "/v2/usage/breakdown",
                method="POST",
                json_body={
                    "start_date": day,
                    "end_date": day,
                    "scope": "self",
                    "metric": "total_tokens",
                    "group_by": ["date"],
                    "granularity": "day",
                    "filters": {},
                    "page": -1,
                },
                timeout=6.0,
                v2_prefix=v2_prefix,
            )
            if not res or int(res.get("status", -1)) != 200:
                return None
            return normalize_breakdown_payload(res.get("body"))

        def process_api_request() -> None:
            nonlocal handled_request_id
            if not api_request_path.exists():
                return
            try:
                raw_req = json.loads(api_request_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                return
            finally:
                try:
                    api_request_path.unlink()
                except OSError:
                    pass
            if not isinstance(raw_req, dict):
                return
            req_id = str(raw_req.get("id") or "")
            action = str(raw_req.get("action") or "")
            req_payload = raw_req.get("payload") if isinstance(raw_req.get("payload"), dict) else {}
            if not req_id or req_id == handled_request_id:
                return
            handled_request_id = req_id
            if (
                holder["status"] != "logged_in"
                or not holder["account_epoch"]
                or raw_req.get("account_epoch") != holder["account_epoch"]
            ):
                _write_api_response(req_id, action, ok=False, status_code=401, error="账号状态已变化，请重新打开密钥管理。")
                return
            created_at = raw_req.get("created_at")
            if not isinstance(created_at, (int, float)) or not 0 <= time.time() - created_at < API_REQUEST_TTL:
                _write_api_response(req_id, action, ok=False, status_code=408, error="请求已过期，请刷新后再操作。")
                return

            try:
                cur_url = window.get_current_url() or ""
            except Exception:
                _write_api_response(req_id, action, ok=False, status_code=-1, error="平台窗口不可用，请重新连接。")
                return
            if not _same_origin(cur_url, url):
                show_window()
                _write_api_response(req_id, action, ok=False, status_code=401, error="请先在登录窗口完成平台登录。")
                return

            if action == "list_keys":
                res = evaluate_api_call(
                    "/v2/api-keys?page=1&perPage=50",
                    method="GET",
                    timeout=8.0,
                    v2_prefix=v2_prefix,
                )
                if not res:
                    _write_api_response(req_id, action, ok=False, status_code=-1, error="读取 API 密钥超时，请稍后重试。")
                    return
                code = int(res.get("status", -1))
                body = res.get("body")
                if code == 200:
                    metrics_res = evaluate_api_call(
                        "/v2/api-keys/metrics-summary",
                        method="GET",
                        timeout=4.0,
                        v2_prefix=v2_prefix,
                    )
                    metrics_body = (
                        metrics_res.get("body")
                        if metrics_res and int(metrics_res.get("status", -1)) == 200
                        else None
                    )
                    items = normalize_api_keys_payload(body, metrics_body)
                    _write_api_response(req_id, action, ok=True, status_code=200, data={"items": items})
                elif code == 401:
                    show_window()
                    _write_api_response(req_id, action, ok=False, status_code=401, error="平台登录已过期，请重新登录。")
                else:
                    detail = _extract_error_detail(body, str(res.get("error") or ""))
                    _write_api_response(
                        req_id,
                        action,
                        ok=False,
                        status_code=code,
                        error=f"读取 API 密钥失败（{code}）" + (f"：{detail}" if detail else ""),
                    )
            elif action == "create_key":
                try:
                    body_to_send = build_create_api_key_payload(
                        name=str(req_payload.get("name") or ""),
                        expires_in_seconds=int(req_payload.get("expires_in", 0) or 0),
                        description=str(req_payload.get("description") or ""),
                    )
                except ValueError as exc:
                    _write_api_response(req_id, action, ok=False, status_code=400, error=str(exc))
                    return
                res = evaluate_api_call(
                    "/v2/api-keys",
                    method="POST",
                    json_body=body_to_send,
                    timeout=10.0,
                    v2_prefix=v2_prefix,
                )
                if not res:
                    _write_api_response(req_id, action, ok=False, status_code=-1, error="创建 API 密钥超时，请刷新列表确认。")
                    return
                code = int(res.get("status", -1))
                body = res.get("body")
                if code in (200, 201) and isinstance(body, dict):
                    created = body.get("data") if isinstance(body.get("data"), dict) and "value" not in body else body
                    val = str(created.get("value") or "")
                    if not val:
                        _write_api_response(req_id, action, ok=False, status_code=code, error="平台已响应，但未返回密钥明文。")
                        return
                    _write_api_response(
                        req_id,
                        action,
                        ok=True,
                        status_code=code,
                        data={
                            "id": created.get("id"),
                            "name": str(created.get("name") or body_to_send["name"]),
                            "value": val,
                            "masked_value": str(created.get("masked_value") or ""),
                            "expires_at": created.get("expires_at"),
                        },
                    )
                elif code == 401:
                    show_window()
                    _write_api_response(req_id, action, ok=False, status_code=401, error="平台登录已过期，请重新登录后再创建。")
                else:
                    detail = _extract_error_detail(body, str(res.get("error") or ""))
                    _write_api_response(
                        req_id,
                        action,
                        ok=False,
                        status_code=code,
                        error=f"创建密钥失败（{code}）" + (f"：{detail}" if detail else ""),
                    )
            elif action == "reveal_key":
                try:
                    key_id = validate_api_key_id(req_payload.get("id"))
                except ValueError as exc:
                    _write_api_response(req_id, action, ok=False, status_code=400, error=str(exc))
                    return
                res = evaluate_api_call(
                    f"/v2/api-keys/{key_id}/reveal",
                    method="POST",
                    timeout=8.0,
                    v2_prefix=v2_prefix,
                )
                if not res:
                    _write_api_response(req_id, action, ok=False, status_code=-1, error="读取密钥明文超时，请重试。")
                    return
                code = int(res.get("status", -1))
                body = res.get("body")
                if code == 200 and isinstance(body, dict):
                    inner = body.get("data") if isinstance(body.get("data"), dict) and "value" not in body else body
                    val = str(inner.get("value") or "")
                    if val:
                        _write_api_response(
                            req_id,
                            action,
                            ok=True,
                            status_code=200,
                            data={"id": key_id, "value": val},
                        )
                    else:
                        _write_api_response(req_id, action, ok=False, status_code=200, error="该密钥不支持再次查看明文。")
                elif code == 401:
                    show_window()
                    _write_api_response(req_id, action, ok=False, status_code=401, error="平台登录已过期，请重新登录。")
                else:
                    detail = _extract_error_detail(body, str(res.get("error") or ""))
                    _write_api_response(
                        req_id,
                        action,
                        ok=False,
                        status_code=code,
                        error=detail or f"无法获取密钥明文（{code}）",
                    )
            elif action == "delete_key":
                try:
                    key_id = validate_api_key_id(req_payload.get("id"))
                except ValueError as exc:
                    _write_api_response(req_id, action, ok=False, status_code=400, error=str(exc))
                    return
                res = evaluate_api_call(
                    f"/v2/api-keys/{key_id}",
                    method="DELETE",
                    timeout=8.0,
                    v2_prefix=v2_prefix,
                )
                if not res:
                    _write_api_response(req_id, action, ok=False, status_code=-1, error="删除 API 密钥超时，请刷新列表确认。")
                    return
                code = int(res.get("status", -1))
                body = res.get("body")
                if code in (200, 204):
                    _write_api_response(
                        req_id,
                        action,
                        ok=True,
                        status_code=code,
                        data={"id": key_id},
                    )
                elif code == 401:
                    show_window()
                    _write_api_response(req_id, action, ok=False, status_code=401, error="平台登录已过期，请重新登录后再删除。")
                elif code == 404:
                    _write_api_response(req_id, action, ok=False, status_code=404, error="该密钥不存在或已被删除。")
                else:
                    detail = _extract_error_detail(body, str(res.get("error") or ""))
                    _write_api_response(
                        req_id,
                        action,
                        ok=False,
                        status_code=code,
                        error=f"删除密钥失败（{code}）" + (f"：{detail}" if detail else ""),
                    )
            else:
                _write_api_response(req_id, action, ok=False, status_code=400, error=f"不支持的命令：{action}")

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
                    clear_account()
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

            if response_deadline and time.monotonic() >= response_deadline:
                try:
                    api_response_path.unlink(missing_ok=True)
                except OSError:
                    pass
                response_deadline = 0.0
            process_api_request()

            now = time.monotonic()
            poll_interval = 3.0 if status in ("logged_in", "no_data") else 1.2
            if force_poll or now - last_poll >= poll_interval:
                last_poll = now
                try:
                    current_url = window.get_current_url() or ""
                except Exception:
                    break
                if not _same_origin(current_url, url):
                    clear_account()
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
                            current_account = _account_marker(_quota_body(body))
                            if account_marker != current_account:
                                clear_account()
                                account_marker = current_account
                                holder["account_epoch"] = uuid.uuid4().hex
                            v2_prefix = _v2_prefix_from_endpoint(result.get("endpoint"))
                            usage_day = str(normalized.get("usage_day") or today_key())
                            normalized["usage_day"] = usage_day
                            usage_sig = (usage_day, normalized["daily_token_used"], normalized["daily_request_used"])
                            same_totals = breakdown_cache.get("sig") == usage_sig
                            need_breakdown = (
                                force_poll
                                or not same_totals
                                or time.monotonic() - breakdown_cache.get("fetched_at", 0) >= BREAKDOWN_REFRESH_INTERVAL
                            )
                            status = "logged_in"
                            holder.update(status=status, message="已同步平台账号用量",
                                          data=normalized, last_success_at=_iso_now())
                            hide_window()
                            if need_breakdown:
                                # Show the new total immediately. Never label old details as current.
                                if not same_totals:
                                    publish(status, holder["message"])
                                bd = fetch_today_breakdown(usage_day)
                                if bd is not None and normalized["daily_token_used"] > 0:
                                    if bd["daily_input_tokens"] == bd["daily_output_tokens"] == 0:
                                        bd = None
                                breakdown_cache.update(sig=usage_sig, fetched_at=time.monotonic(), data=bd)
                            normalized.update(breakdown_cache.get("data") or {})
                        elif code == 200 and isinstance(body, dict) and str(body.get("code")) != "401":
                            # An incomplete quota response is not a successful zero reading.
                            breakdown_cache.clear()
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
                            clear_account()
                            holder["status"] = status
                            holder["message"] = message
                            show_window()
                        elif code == 403:
                            clear_account()
                            status = "error"
                            message = "当前登录账号没有读取用量接口的权限（403）。"
                            holder["status"] = status
                            holder["message"] = message
                            show_window()
                        else:
                            status = "error"
                            message = f"读取平台用量失败（{code}），正在重试。"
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
        _cleanup_api_files()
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
        _cleanup_api_files()
        publish("error", f"WebView2 启动失败：{exc}")
        return 1
    stop_event.set()
    _cleanup_api_files()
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
        self.api_request_path = self.directory / API_REQUEST_FILENAME
        self.api_response_path = self.directory / API_RESPONSE_FILENAME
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

    def _cleanup_ipc_files(self, *, include_state: bool = False) -> None:
        targets = [
            self.refresh_signal,
            self.show_signal,
            self.relogin_signal,
            self.api_request_path,
            self.api_response_path,
        ]
        if include_state:
            targets.append(self.state_path)
        for path in targets:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError:
                pass

    def start(self) -> None:
        if self.running():
            return
        self._cleanup_ipc_files(include_state=True)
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
        if proc is not None and proc.poll() is None:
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
        self._cleanup_ipc_files(include_state=True)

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

    def send_api_request(
        self, action: str, payload: dict[str, Any] | None = None, *, account_epoch: str | None = None
    ) -> str:
        """Send an asynchronous API command to the WebView2 worker and return its request ID."""
        if not self.running():
            raise RuntimeError("平台同步进程未运行，请先重新连接。")
        state = self.read_state()
        if account_epoch is not None and (
            not account_epoch
            or state.get("account_epoch") != account_epoch
            or state.get("status") != "logged_in"
        ):
            raise RuntimeError("账号状态已变化，请重新打开密钥管理。")
        req_id = uuid.uuid4().hex
        try:
            self.api_response_path.unlink()
        except OSError:
            pass
        _atomic_write_json(
            self.api_request_path,
            {
                "id": req_id,
                "action": action,
                "payload": payload or {},
                "account_epoch": account_epoch or state.get("account_epoch", ""),
                "created_at": time.time(),
            },
        )
        return req_id

    @staticmethod
    def _consume_matching(path: Path, expected_id: str) -> dict[str, Any] | None:
        if not expected_id or not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict) or str(data.get("id") or "") != expected_id:
            return None
        try:
            path.unlink()
        except OSError:
            pass
        return data

    def cancel_api_request(self, req_id: str) -> None:
        """Discard pending files for this request. Already submitted operations cannot be undone."""
        for path in (self.api_request_path, self.api_response_path):
            self._consume_matching(path, req_id)

    def poll_api_response(self, expected_id: str) -> dict[str, Any] | None:
        response = self._consume_matching(self.api_response_path, expected_id)
        if response is None or "protected" not in response:
            return response
        try:
            data = json.loads(unprotect_text(response["protected"]))
            if isinstance(data, dict) and data.get("id") == expected_id:
                return data
        except (OSError, RuntimeError, ValueError, TypeError, AttributeError):
            pass
        return {"id": expected_id, "ok": False, "error": "无法读取加密响应，请刷新列表确认操作结果。"}

    def read_state(self) -> dict[str, Any]:
        return read_web_state(self.directory)
