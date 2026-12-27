"""Configuration and local daily token ledger."""

from __future__ import annotations

import json
import os
import threading
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .security import protect_text, unprotect_text


DEFAULT_BASE_URL = ""
DEFAULT_PORT = 8787
CHINA_TZ = timezone(timedelta(hours=8))


def data_dir() -> Path:
    override = os.environ.get("AIMS_WIDGET_DATA_DIR")
    if override:
        path = Path(override)
    else:
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            path = Path(base) / "AimsUsageWidget"
        else:
            path = Path.home() / ".aims-usage-widget"
    path.mkdir(parents=True, exist_ok=True)
    return path


def china_now() -> datetime:
    return datetime.now(CHINA_TZ)


def today_key() -> str:
    return china_now().date().isoformat()


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with temp.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def default_config() -> dict[str, Any]:
    return {
        "base_url": DEFAULT_BASE_URL,
        "api_key_protected": "",
        "port": DEFAULT_PORT,
        "topmost": True,
        "autostart": False,
    }


class ConfigStore:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or data_dir()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "config.json"
        self._config = default_config()

    def load(self) -> dict[str, Any]:
        config = default_config()
        if self.path.exists():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    for key in config:
                        if key in loaded:
                            config[key] = loaded[key]
            except (OSError, ValueError):
                pass
        config["base_url"] = str(config.get("base_url") or DEFAULT_BASE_URL).strip()
        try:
            config["port"] = int(config.get("port") or DEFAULT_PORT)
        except (TypeError, ValueError):
            config["port"] = DEFAULT_PORT
        if not (1 <= config["port"] <= 65535):
            config["port"] = DEFAULT_PORT
        config["topmost"] = bool(config.get("topmost", True))
        config["autostart"] = bool(config.get("autostart", False))
        config["api_key_protected"] = str(config.get("api_key_protected") or "")
        self._config = config
        return deepcopy(config)

    def save(self, config: dict[str, Any]) -> None:
        persisted = default_config()
        for key in persisted:
            if key in config:
                persisted[key] = config[key]
        _atomic_write_json(self.path, persisted)
        self._config = persisted

    @property
    def has_saved_key(self) -> bool:
        return bool(self._config.get("api_key_protected"))

    def get_api_key(self) -> str:
        token = str(self._config.get("api_key_protected") or "")
        if not token:
            raise ValueError("尚未保存 API Key")
        return unprotect_text(token)

    def save_login(
        self,
        *,
        base_url: str,
        api_key: str,
        port: int,
        topmost: bool,
        autostart: bool,
    ) -> dict[str, Any]:
        config = {
            "base_url": base_url.strip().rstrip("/"),
            "api_key_protected": protect_text(api_key.strip()),
            "port": int(port),
            "topmost": bool(topmost),
            "autostart": bool(autostart),
        }
        self.save(config)
        return deepcopy(config)


def empty_day() -> dict[str, Any]:
    return {
        "input_tokens": 0,
        "output_tokens": 0,
        "total_tokens": 0,
        "requests": 0,
        "uncounted_requests": 0,
        "updated_at": None,
    }


class UsageLedger:
    """Thread-safe daily counters, persisted as JSON."""

    def __init__(self, directory: Path | None = None, clock=today_key) -> None:
        self.directory = directory or data_dir()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "ledger.json"
        self._clock = clock
        self._lock = threading.Lock()
        self._days: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            loaded = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(loaded, dict):
            return
        clean: dict[str, dict[str, Any]] = {}
        for day, values in loaded.items():
            if not isinstance(day, str) or not isinstance(values, dict):
                continue
            entry = empty_day()
            for field in (
                "input_tokens",
                "output_tokens",
                "total_tokens",
                "requests",
                "uncounted_requests",
            ):
                try:
                    entry[field] = max(0, int(values.get(field, 0) or 0))
                except (TypeError, ValueError):
                    entry[field] = 0
            if isinstance(values.get("updated_at"), str):
                entry["updated_at"] = values["updated_at"]
            clean[day] = entry
        self._days = clean

    def _persist_locked(self) -> None:
        # Keep six months of local history; plenty for a small desktop ledger.
        cutoff = (china_now() - timedelta(days=186)).date().isoformat()
        self._days = {day: value for day, value in self._days.items() if day >= cutoff}
        _atomic_write_json(self.path, self._days)

    def record(
        self,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        total_tokens: int | None = None,
        requests: int = 1,
        uncounted_requests: int = 0,
        day: str | None = None,
    ) -> dict[str, Any]:
        input_tokens = max(0, int(input_tokens or 0))
        output_tokens = max(0, int(output_tokens or 0))
        if total_tokens is None:
            total_tokens = input_tokens + output_tokens
        total_tokens = max(0, int(total_tokens or 0))
        with self._lock:
            key = day or self._clock()
            entry = self._days.setdefault(key, empty_day())
            entry["input_tokens"] += input_tokens
            entry["output_tokens"] += output_tokens
            entry["total_tokens"] += total_tokens
            entry["requests"] += max(0, int(requests or 0))
            entry["uncounted_requests"] += max(0, int(uncounted_requests or 0))
            entry["updated_at"] = china_now().isoformat(timespec="seconds")
            self._persist_locked()
            return deepcopy(entry)

    def snapshot(self, day: str | None = None) -> dict[str, Any]:
        with self._lock:
            key = day or self._clock()
            entry = self._days.get(key)
            if entry is None:
                result = empty_day()
                result["day"] = key
                return result
            result = deepcopy(entry)
            result["day"] = key
            return result

    def history(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return deepcopy(self._days)
