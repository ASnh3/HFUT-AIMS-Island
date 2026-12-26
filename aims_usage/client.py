"""Upstream API validation used by the desktop login form."""

from __future__ import annotations

import json
import ssl
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlsplit


def normalize_base_url(value: str) -> str:
    value = value.strip().rstrip("/")
    if value and "://" not in value:
        value = "http://" + value
    return value


def _error_message_from_body(body: bytes) -> str:
    try:
        data = json.loads(body.decode("utf-8", errors="replace"))
    except ValueError:
        return ""
    if isinstance(data, dict):
        error = data.get("error")
        if isinstance(error, dict):
            message = error.get("message")
            if isinstance(message, str):
                return message
        for key in ("message", "detail", "reason"):
            value = data.get(key)
            if isinstance(value, str):
                return value
    return ""


def validate_api(
    base_url: str,
    api_key: str,
    timeout: float = 10.0,
) -> tuple[bool, str, list[str]]:
    """Validate an API key by calling GET {base_url}/models.

    Returns (ok, human-readable message, model ids). The key is never included
    in returned messages or logs.
    """
    base_url = normalize_base_url(base_url)
    api_key = api_key.strip()
    if not api_key:
        return False, "请填写 API Key。", []
    parsed = urlsplit(base_url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, "API 地址格式不正确，应类似 https://aims.example.edu/v1。", []
    if not base_url.rstrip("/").endswith("/v1"):
        # Most OpenAI-compatible clients expect /v1 in the base URL. Do not
        # reject a custom gateway outright, but make a 404 message actionable.
        pass

    request = urllib.request.Request(
        base_url + "/models",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
        },
        method="GET",
    )
    handlers: list[Any] = [urllib.request.ProxyHandler({})]
    if parsed.scheme == "https":
        handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    opener = urllib.request.build_opener(*handlers)
    try:
        with opener.open(request, timeout=timeout) as response:
            status = response.status
            raw = response.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as exc:
        raw = b""
        try:
            raw = exc.read(1024 * 1024)
        except Exception:
            pass
        detail = _error_message_from_body(raw)
        if exc.code == 401:
            message = "API Key 无效、已过期或已删除，请到平台重新生成。"
        elif exc.code == 403:
            message = "该 API Key 无权访问 /models，请检查 Key 权限或平台状态。"
        elif exc.code == 404:
            message = "接口不存在（404）。请确认地址以 /v1 结尾，例如 https://aims.example.edu/v1。"
        elif exc.code == 429:
            message = "请求过于频繁（429），请稍后再试。"
        else:
            message = f"服务器返回 HTTP {exc.code}。"
        if detail:
            message += " " + detail[:240]
        return False, message, []
    except urllib.error.URLError as exc:
        reason = exc.reason
        return (
            False,
            f"无法连接 API：{reason}。请确认已在校园网内或已连接学校 VPN，且地址可访问。",
            [],
        )
    except TimeoutError:
        return False, "连接 API 超时，请检查校园网或 VPN 后重试。", []
    except OSError as exc:
        return False, f"连接 API 失败：{exc}", []

    if status != 200:
        return False, f"服务器返回 HTTP {status}。", []
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError):
        return False, "服务器返回的不是 JSON 模型列表，请检查 API 地址是否正确。", []
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return False, "服务器返回格式不像 OpenAI 兼容接口（缺少 data 列表）。", []
    model_ids = [
        str(item.get("id"))
        for item in data
        if isinstance(item, dict) and item.get("id") is not None
    ]
    return True, f"API 验证成功，发现 {len(model_ids)} 个模型。", model_ids
