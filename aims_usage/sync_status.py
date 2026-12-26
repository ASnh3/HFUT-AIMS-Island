"""Display state shared by the WPF and Tkinter account widgets."""

from typing import Any, Callable


FRESHNESS_SECONDS = 20
STATUS_LABELS = {
    "logged_in": "已连接",
    "starting": "连接中",
    "login_required": "待登录",
    "no_data": "暂无数据",
    "stale": "延迟",
    "worker_down": "未运行",
    "error": "异常",
}
NO_DATA_COPY = ("今日用量暂无数据", "平台暂未返回有效的今日 Token 用量，将自动重试。", "立即刷新")


def sync_snapshot(
    state: dict[str, Any],
    *,
    running: bool,
    preview: bool,
    local_error: str,
    age_seconds: Callable[[str | None], float | None],
) -> tuple[str, str, dict[str, Any] | None, bool, bool]:
    """Return (visual_status, message, data, fresh, worker_running)."""
    status = str(state.get("status") or "starting")
    message = str(state.get("message") or "")
    data = state.get("data") if isinstance(state.get("data"), dict) else None
    if data is not None and data.get("daily_token_used") is None:
        data = None

    if local_error:
        return "worker_down", local_error, data, False, False
    if not running and not (preview and status in ("logged_in", "no_data")):
        if status == "error" and message:
            return "error", message, data, False, False
        if status == "stopped" and message:
            return "worker_down", "登录窗口已关闭，点击“重新连接”再次打开。", data, False, False
        if state:
            return "worker_down", "平台同步进程已退出，点击“重新连接”恢复。", data, False, False
        return "starting", "正在启动平台同步组件…", data, False, False

    if status == "no_data" or (status == "logged_in" and data is None):
        return "no_data", "暂无数据，正在等待下次同步。", None, False, True
    if status == "logged_in":
        # The worker can keep heartbeating while every request times out.
        if running:
            for key in ("heartbeat_at", "last_success_at"):
                age = age_seconds(state.get(key))
                if age is None or age > FRESHNESS_SECONDS:
                    return "stale", "同步延迟，显示的是上次成功同步的数据。", data, False, True
        return "logged_in", message or "已同步平台账号用量", data, True, True
    if status == "login_required":
        message = message or "请在登录窗口完成学校平台登录。"
    elif status == "starting":
        message = message or "正在检查平台登录状态…"
    elif status == "error":
        message = message or "读取平台用量失败，正在重试。"
    return status, message, data, False, True
