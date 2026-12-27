"""Loopback OpenAI-compatible forwarding proxy with local token accounting."""

from __future__ import annotations

import hmac
import http.client
import json
import os
import socket
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlsplit

from . import __version__
from .storage import UsageLedger
from .usage import (
    SSEUsageParser,
    extract_usage_json,
    is_inference_path,
)


_HOP_BY_HOP = {
    "connection",
    "proxy-connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}

_SKIP_REQUEST_HEADERS = _HOP_BY_HOP | {
    "host",
    "content-length",
    "authorization",
    "x-api-key",
    "accept-encoding",
}

_SKIP_RESPONSE_HEADERS = _HOP_BY_HOP | {
    "content-length",
    "server",
    "date",
}

_MAX_REQUEST_BYTES = 128 * 1024 * 1024
_UPSTREAM_TIMEOUT = 600.0


class ProxyStartError(RuntimeError):
    pass


class _BadRequest(ValueError):
    pass


class _ProxyHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    # Windows' SO_REUSEADDR semantics allow a second listener to bind the same
    # port. Disable it and request an exclusive bind so a port collision is
    # reported to the user instead of silently splitting traffic.
    allow_reuse_address = False

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address) -> None:
        # Windowed executables have no stderr; never let a client disconnect
        # print a traceback or terminate the desktop process.
        return


class UsageProxy:
    """Listen on loopback and forward /v1 requests to the configured API."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        port: int,
        ledger: UsageLedger,
        host: str = "127.0.0.1",
    ) -> None:
        self.base_url = base_url.strip().rstrip("/")
        parsed = urlsplit(self.base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError("API 地址必须是 http:// 或 https:// 开头的完整地址")
        self.api_key = api_key
        self.port = int(port)
        self.ledger = ledger
        self.host = host
        self._server: _ProxyHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._last_error: str | None = None

    @property
    def running(self) -> bool:
        return self._server is not None and self._thread is not None and self._thread.is_alive()

    @property
    def local_base_url(self) -> str:
        return f"http://{self.host}:{self.port}/v1"

    @property
    def last_error(self) -> str | None:
        return self._last_error

    def start(self) -> None:
        with self._lock:
            if self._server is not None:
                return
            handler_class = self._make_handler()
            try:
                server = _ProxyHTTPServer((self.host, self.port), handler_class)
            except OSError as exc:
                raise ProxyStartError(
                    f"无法监听 127.0.0.1:{self.port}（可能被其他程序占用）：{exc}"
                ) from exc
            self._server = server
            self.port = int(server.server_address[1])
            self._thread = threading.Thread(
                target=server.serve_forever,
                kwargs={"poll_interval": 0.2},
                name="aims-usage-proxy",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            server = self._server
            thread = self._thread
            self._server = None
            self._thread = None
        if server is None:
            return
        try:
            server.shutdown()
        finally:
            server.server_close()
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3.0)

    def _make_handler(self):
        proxy = self

        class Handler(_ProxyRequestHandler):
            usage_proxy = proxy

        return Handler


class _ProxyRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"AimsUsageProxy/{__version__}"
    sys_version = ""
    usage_proxy: UsageProxy

    # BaseHTTPRequestHandler's default logger writes to stderr. A windowed
    # desktop app may not have stderr, so keep this deliberately quiet.
    def log_message(self, format: str, *args: Any) -> None:
        return

    def log_error(self, format: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:
        self._handle()

    def do_POST(self) -> None:
        self._handle()

    def do_PUT(self) -> None:
        self._handle()

    def do_PATCH(self) -> None:
        self._handle()

    def do_DELETE(self) -> None:
        self._handle()

    def do_HEAD(self) -> None:
        self._handle()

    def do_OPTIONS(self) -> None:
        self._send_json(
            405,
            "MethodNotAllowed",
            "本地用量代理不提供浏览器跨域接口，请由桌面客户端或脚本直接调用。",
        )

    # ----- small response helpers -------------------------------------------------

    def _error_payload(self, error_type: str, message: str, code: int) -> dict[str, Any]:
        return {"error": {"message": message, "type": error_type, "code": code, "param": None}}

    def _send_json(
        self,
        status: int,
        error_type: str | None = None,
        message: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        if payload is None:
            payload = self._error_payload(error_type or "Error", message or "", status)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.close_connection = True

    # ----- request authentication and body handling ------------------------------

    def _provided_tokens(self) -> list[str]:
        tokens: list[str] = []
        authorization = self.headers.get("Authorization", "")
        if authorization.lower().startswith("bearer "):
            value = authorization[7:].strip()
            if value:
                tokens.append(value)
        x_api_key = self.headers.get("x-api-key", "").strip()
        if x_api_key:
            tokens.append(x_api_key)
        return tokens

    def _authorized(self) -> bool:
        expected = self.usage_proxy.api_key
        return any(hmac.compare_digest(token, expected) for token in self._provided_tokens())

    def _read_request_body(self) -> bytes:
        transfer_encoding = self.headers.get("Transfer-Encoding", "").lower()
        if "chunked" in transfer_encoding:
            chunks: list[bytes] = []
            total = 0
            while True:
                line = self.rfile.readline(65536)
                if not line:
                    raise _BadRequest("分块请求体不完整")
                try:
                    size = int(line.split(b";", 1)[0].strip(), 16)
                except ValueError as exc:
                    raise _BadRequest("分块请求体格式错误") from exc
                if size == 0:
                    # Consume optional trailer headers.
                    for _ in range(100):
                        trailer = self.rfile.readline(65536)
                        if trailer in (b"\r\n", b"\n", b""):
                            break
                    break
                total += size
                if total > _MAX_REQUEST_BYTES:
                    raise _BadRequest("请求体超过 128 MiB 限制")
                data = self.rfile.read(size)
                if len(data) != size:
                    raise _BadRequest("分块请求体被截断")
                chunks.append(data)
                ending = self.rfile.read(2)
                if ending != b"\r\n":
                    raise _BadRequest("分块请求体结尾格式错误")
            return b"".join(chunks)

        length_header = self.headers.get("Content-Length")
        if not length_header:
            return b""
        try:
            length = int(length_header)
        except ValueError as exc:
            raise _BadRequest("Content-Length 格式错误") from exc
        if length < 0 or length > _MAX_REQUEST_BYTES:
            raise _BadRequest("请求体大小不合法")
        body = self.rfile.read(length) if length else b""
        if len(body) != length:
            raise _BadRequest("请求体被截断")
        return body

    def _prepare_body(self, relative_path: str, raw_body: bytes) -> bytes:
        """Ask OpenAI-compatible streams to include their final usage chunk."""
        clean = relative_path.split("?", 1)[0].strip("/")
        if clean not in ("chat/completions", "completions") or not raw_body:
            return raw_body
        if "json" not in self.headers.get("Content-Type", "").lower():
            return raw_body
        try:
            payload = json.loads(raw_body.decode("utf-8-sig"))
        except (ValueError, UnicodeDecodeError):
            return raw_body
        if not isinstance(payload, dict) or payload.get("stream") is not True:
            return raw_body
        stream_options = payload.get("stream_options")
        if not isinstance(stream_options, dict):
            stream_options = {}
        if stream_options.get("include_usage") is True:
            return raw_body
        stream_options["include_usage"] = True
        payload["stream_options"] = stream_options
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

    def _upstream_headers(self, body: bytes) -> dict[str, str]:
        headers: dict[str, str] = {}
        lower_names: set[str] = set()
        for key, value in self.headers.items():
            lower = key.lower()
            lower_names.add(lower)
            if lower in _SKIP_REQUEST_HEADERS:
                continue
            headers[key] = value
        key = self.usage_proxy.api_key
        if "authorization" in lower_names or "x-api-key" not in lower_names:
            headers["Authorization"] = f"Bearer {key}"
        if "x-api-key" in lower_names:
            headers["x-api-key"] = key
        headers["Accept-Encoding"] = "identity"
        headers["Connection"] = "close"
        if body or self.command in ("POST", "PUT", "PATCH"):
            headers["Content-Length"] = str(len(body))
        return headers

    # ----- main forwarding path ----------------------------------------------------

    def _handle(self) -> None:
        proxy = self.usage_proxy
        parsed = urlsplit(self.path)
        path_only = parsed.path

        if self.command in ("GET", "HEAD") and path_only == "/health":
            self._send_json(
                200,
                payload={
                    "ok": True,
                    "service": "aims-usage-proxy",
                    "version": __version__,
                    "running": proxy.running,
                },
            )
            return

        if not path_only.startswith("/v1/"):
            self._send_json(
                404,
                "NotFound",
                "请把客户端的 Base URL 设置为本地代理地址，例如 http://127.0.0.1:8787/v1。",
            )
            return

        if not self._authorized():
            self._send_json(
                401,
                "Unauthorized",
                "本地代理：请在客户端中使用登录桌面软件时填写的同一个 API Key。",
            )
            return

        relative_path = path_only[len("/v1/") :]
        try:
            raw_body = self._read_request_body()
        except _BadRequest as exc:
            self._send_json(400, "BadRequest", str(exc))
            return
        body = self._prepare_body(relative_path, raw_body)

        upstream = urlsplit(proxy.base_url)
        base_path = upstream.path.rstrip("/")
        upstream_path = f"{base_path}/{relative_path}"
        if not upstream_path.startswith("/"):
            upstream_path = "/" + upstream_path
        if parsed.query:
            upstream_path += "?" + parsed.query
        headers = self._upstream_headers(body)
        method = self.command

        connection: http.client.HTTPConnection
        try:
            if upstream.scheme == "https":
                context = ssl.create_default_context()
                connection = http.client.HTTPSConnection(
                    upstream.hostname,
                    upstream.port or 443,
                    timeout=_UPSTREAM_TIMEOUT,
                    context=context,
                )
            else:
                connection = http.client.HTTPConnection(
                    upstream.hostname,
                    upstream.port or 80,
                    timeout=_UPSTREAM_TIMEOUT,
                )
            connection.request(
                method,
                upstream_path,
                body=body if (body or method in ("POST", "PUT", "PATCH")) else None,
                headers=headers,
            )
            response = connection.getresponse()
        except Exception as exc:
            try:
                connection.close()  # type: ignore[possibly-undefined]
            except Exception:
                pass
            self._send_json(
                502,
                "UpstreamUnavailable",
                f"本地代理无法连接上游 API：{type(exc).__name__}: {exc}",
            )
            return

        try:
            content_type = (response.getheader("Content-Type") or "").lower()
            is_sse = "text/event-stream" in content_type
            inference = is_inference_path(relative_path)
            if is_sse:
                self._relay_sse(response, inference)
            else:
                self._relay_buffered(response, inference)
        finally:
            try:
                response.close()
            except Exception:
                pass
            try:
                connection.close()
            except Exception:
                pass

    def _copy_response_headers(self, response: http.client.HTTPResponse) -> None:
        for key, value in response.getheaders():
            if key.lower() in _SKIP_RESPONSE_HEADERS:
                continue
            self.send_header(key, value)

    def _record_if_needed(
        self,
        *,
        inference: bool,
        status: int,
        usage: tuple[int, int, int] | None,
    ) -> None:
        if not inference or not (200 <= status < 300) or self.command == "HEAD":
            return
        try:
            if usage is None:
                self.usage_proxy.ledger.record(requests=1, uncounted_requests=1)
            else:
                input_tokens, output_tokens, total_tokens = usage
                self.usage_proxy.ledger.record(
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    total_tokens=total_tokens,
                    requests=1,
                )
        except Exception:
            # Accounting failure must never corrupt or drop a model response.
            return

    def _relay_buffered(self, response: http.client.HTTPResponse, inference: bool) -> None:
        try:
            raw = response.read()
        except Exception as exc:
            self._send_json(
                502,
                "UpstreamReadError",
                f"本地代理读取上游响应失败：{type(exc).__name__}: {exc}",
            )
            return

        usage: tuple[int, int, int] | None = None
        if inference and 200 <= response.status < 300 and raw:
            parse_bytes = raw
            encoding = (response.getheader("Content-Encoding") or "").lower()
            try:
                if "gzip" in encoding:
                    import gzip

                    parse_bytes = gzip.decompress(raw)
                elif "deflate" in encoding:
                    import zlib

                    parse_bytes = zlib.decompress(raw)
            except Exception:
                parse_bytes = b""
            try:
                payload = json.loads(parse_bytes.decode("utf-8-sig"))
            except (ValueError, UnicodeDecodeError):
                payload = None
            usage = extract_usage_json(payload)

        self._record_if_needed(inference=inference, status=response.status, usage=usage)

        try:
            self.send_response(response.status, response.reason)
            self._copy_response_headers(response)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            if self.command != "HEAD" and raw:
                self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            self.close_connection = True

    def _relay_sse(self, response: http.client.HTTPResponse, inference: bool) -> None:
        parser = SSEUsageParser()
        client_alive = True
        try:
            self.send_response(response.status, response.reason)
            self._copy_response_headers(response)
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Connection", "close")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            client_alive = False
        self.close_connection = True

        recorded = False

        def record_once() -> None:
            nonlocal recorded
            if recorded:
                return
            recorded = True
            usage = None
            if inference:
                try:
                    usage = parser.finish()
                except Exception:
                    usage = None
            self._record_if_needed(inference=inference, status=response.status, usage=usage)

        try:
            while True:
                try:
                    chunk = response.read1(65536)
                except (OSError, http.client.HTTPException):
                    break
                if not chunk:
                    break
                if inference:
                    try:
                        parser.feed(chunk)
                    except Exception:
                        pass
                if client_alive:
                    try:
                        self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii"))
                        self.wfile.write(chunk)
                        self.wfile.write(b"\r\n")
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                        client_alive = False
            # Persist usage before signalling EOF to the client so immediate
            # post-request ledger reads observe the completed accounting.
            record_once()
            if client_alive:
                try:
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    client_alive = False
        finally:
            record_once()
