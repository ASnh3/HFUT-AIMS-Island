from __future__ import annotations

import http.client
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from aims_usage.client import validate_api
from aims_usage.proxy import ProxyStartError, UsageProxy
from aims_usage.security import protect_text, unprotect_text
from aims_usage.storage import ConfigStore, UsageLedger
from aims_usage.usage import (
    SSEUsageParser,
    UsageAccumulator,
    extract_usage_json,
    is_inference_path,
    normalize_usage,
)


GOOD_KEY = "sk-good-test-key"


class _MockUpstream:
    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.server: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None
        self.port = 0

    def start(self) -> None:
        state = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, fmt, *args):
                return

            def _json(self, status: int, payload: dict) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)
                self.close_connection = True

            def _authorized(self) -> bool:
                authorization = self.headers.get("Authorization", "")
                return authorization == f"Bearer {GOOD_KEY}" or self.headers.get("x-api-key") == GOOD_KEY

            def do_GET(self):
                state.requests.append({"method": "GET", "path": self.path, "headers": dict(self.headers)})
                if not self._authorized():
                    return self._json(401, {"error": {"message": "bad key"}})
                if self.path == "/v1/models":
                    return self._json(200, {"object": "list", "data": [{"id": "mock-model"}]})
                return self._json(404, {"error": {"message": "not found"}})

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    payload = json.loads(raw.decode("utf-8"))
                except ValueError:
                    payload = {}
                state.requests.append(
                    {
                        "method": "POST",
                        "path": self.path,
                        "headers": dict(self.headers),
                        "payload": payload,
                    }
                )
                if not self._authorized():
                    return self._json(401, {"error": {"message": "bad key"}})
                if self.path == "/v1/chat/completions":
                    if payload.get("stream"):
                        usage_enabled = (
                            isinstance(payload.get("stream_options"), dict)
                            and payload["stream_options"].get("include_usage") is True
                        )
                        return self._stream_chat(
                            include_usage=usage_enabled and payload.get("model") != "no-usage"
                        )
                    return self._json(
                        200,
                        {
                            "id": "chatcmpl-mock",
                            "choices": [{"message": {"role": "assistant", "content": "hi"}}],
                            "usage": {
                                "prompt_tokens": 20,
                                "completion_tokens": 7,
                                "total_tokens": 27,
                            },
                        },
                    )
                if self.path == "/v1/completions":
                    usage_enabled = (
                        isinstance(payload.get("stream_options"), dict)
                        and payload["stream_options"].get("include_usage") is True
                    )
                    return self._stream_chat(include_usage=usage_enabled, chunked=True)
                if self.path == "/v1/responses":
                    return self._stream_responses()
                if self.path == "/v1/messages":
                    return self._stream_anthropic(payload)
                return self._json(404, {"error": {"message": "not found"}})

            def _start_stream(self, chunked: bool = False):
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                if chunked:
                    self.send_header("Transfer-Encoding", "chunked")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True

            def _write_event(self, data, chunked: bool = False) -> None:
                if isinstance(data, str):
                    chunk = f"data: {data}\n\n".encode("utf-8")
                else:
                    chunk = f"data: {json.dumps(data)}\n\n".encode("utf-8")
                if chunked:
                    self.wfile.write(f"{len(chunk):X}\r\n".encode("ascii") + chunk + b"\r\n")
                else:
                    self.wfile.write(chunk)
                self.wfile.flush()

            def _stream_chat(self, include_usage: bool, chunked: bool = False):
                self._start_stream(chunked=chunked)
                self._write_event({"choices": [{"delta": {"content": "你"}}]}, chunked=chunked)
                self._write_event({"choices": [{"delta": {"content": "好"}}]}, chunked=chunked)
                if include_usage:
                    self._write_event(
                        {
                            "choices": [],
                            "usage": {
                                "prompt_tokens": 10,
                                "completion_tokens": 5,
                                "total_tokens": 15,
                            },
                        },
                        chunked=chunked,
                    )
                self._write_event("[DONE]", chunked=chunked)
                if chunked:
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()

            def _stream_responses(self):
                self._start_stream()
                self._write_event({"type": "response.output_text.delta", "delta": "hi"})
                self._write_event(
                    {
                        "type": "response.completed",
                        "response": {
                            "usage": {
                                "input_tokens": 9,
                                "output_tokens": 4,
                                "total_tokens": 13,
                            }
                        },
                    }
                )

            def _stream_anthropic(self, payload):
                self._start_stream()
                self._write_event(
                    {
                        "type": "message_start",
                        "message": {
                            "usage": {
                                "input_tokens": 12,
                                "output_tokens": 1,
                            }
                        },
                    }
                )
                self._write_event(
                    {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hi"}}
                )
                self._write_event(
                    {
                        "type": "message_delta",
                        "usage": {"output_tokens": 7},
                    }
                )
                self._write_event({"type": "message_stop"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = int(self.server.server_address[1])
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.server = None


class UsageParserTests(unittest.TestCase):
    def test_normalize_variants(self):
        self.assertEqual(
            normalize_usage({"prompt_tokens": 4, "completion_tokens": 3, "total_tokens": 7}),
            (4, 3, 7),
        )
        self.assertEqual(
            normalize_usage({"input_tokens": 8, "output_tokens": 2}),
            (8, 2, 10),
        )
        self.assertIsNone(normalize_usage({"requests": 1}))
        self.assertEqual(extract_usage_json({"usage": {"total_tokens": 5}}), (0, 0, 5))

    def test_sse_openai_split_across_chunks(self):
        parser = SSEUsageParser()
        raw = (
            'data: {"choices":[{"delta":{"content":"x"}}]}\n\n'
            'data: {"choices":[],"usage":{"prompt_tokens":10,"completion_tokens":5,"total_tokens":15}}\n\n'
            "data: [DONE]\n\n"
        ).encode("utf-8")
        for index in range(0, len(raw), 7):
            parser.feed(raw[index : index + 7])
        self.assertEqual(parser.finish(), (10, 5, 15))

    def test_sse_anthropic_and_responses_shapes(self):
        anthropic = (
            'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":12,"output_tokens":1}}}\n\n'
            'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":7}}\n\n'
        ).encode("utf-8")
        parser = SSEUsageParser()
        parser.feed(anthropic)
        self.assertEqual(parser.finish(), (12, 7, 19))

        parser = SSEUsageParser()
        parser.feed(
            b'data: {"type":"response.completed","response":{"usage":{"input_tokens":9,"output_tokens":4,"total_tokens":13}}}\n\n'
        )
        self.assertEqual(parser.finish(), (9, 4, 13))

    def test_accumulator_uses_cumulative_maximum(self):
        accumulator = UsageAccumulator()
        accumulator.consider({"input_tokens": 12, "output_tokens": 1})
        accumulator.consider({"output_tokens": 7, "total_tokens": 8})
        self.assertEqual(accumulator.result(), (12, 7, 19))

    def test_inference_paths(self):
        self.assertTrue(is_inference_path("chat/completions"))
        self.assertTrue(is_inference_path("responses?foo=1"))
        self.assertTrue(is_inference_path("messages"))
        self.assertFalse(is_inference_path("models"))
        self.assertFalse(is_inference_path("models/gpt-test"))


class StorageTests(unittest.TestCase):
    def test_dpapi_roundtrip(self):
        if os.name != "nt":
            self.skipTest("Windows only")
        token = protect_text("sk-secret-中文-123")
        self.assertNotIn("sk-secret", token)
        self.assertEqual(unprotect_text(token), "sk-secret-中文-123")

    def test_config_persists_dpapi_key(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConfigStore(Path(tmp))
            store.load()
            self.assertFalse(store.has_saved_key)
            store.save_login(
                base_url="https://aims.example.edu/v1/",
                api_key="sk-test-key",
                port=8787,
                topmost=True,
                autostart=False,
            )
            raw = (Path(tmp) / "config.json").read_text(encoding="utf-8")
            self.assertNotIn("sk-test-key", raw)
            again = ConfigStore(Path(tmp))
            config = again.load()
            self.assertEqual(config["base_url"], "https://aims.example.edu/v1")
            self.assertEqual(again.get_api_key(), "sk-test-key")

    def test_ledger_records_days_and_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            day = {"value": "2026-12-26"}
            ledger = UsageLedger(Path(tmp), clock=lambda: day["value"])
            ledger.record(input_tokens=100, output_tokens=20, requests=1, day="2026-12-26")
            ledger.record(input_tokens=50, output_tokens=10, requests=1, day="2026-12-26")
            ledger.record(requests=1, uncounted_requests=1, day="2026-12-26")
            snap = ledger.snapshot()
            self.assertEqual(snap["total_tokens"], 180)
            self.assertEqual(snap["requests"], 3)
            self.assertEqual(snap["uncounted_requests"], 1)
            self.assertIsNotNone(snap["updated_at"])

            day["value"] = "2026-12-27"
            next_day = ledger.snapshot()
            self.assertEqual(next_day["total_tokens"], 0)
            self.assertEqual(next_day["requests"], 0)

            reloaded = UsageLedger(Path(tmp))
            self.assertEqual(reloaded.snapshot("2026-12-26")["total_tokens"], 180)


class ProxyIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.upstream = _MockUpstream()
        self.upstream.start()
        self.ledger = UsageLedger(Path(self.tmp.name))
        self.proxy = UsageProxy(
            base_url=f"http://127.0.0.1:{self.upstream.port}/v1",
            api_key=GOOD_KEY,
            port=0,
            ledger=self.ledger,
        )
        self.proxy.start()

    def tearDown(self) -> None:
        self.proxy.stop()
        self.upstream.stop()
        self.tmp.cleanup()

    def _request(self, method, path, *, body=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.proxy.port, timeout=10)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            data = response.read()
            return response.status, dict(response.getheaders()), data
        finally:
            connection.close()

    def test_health_and_local_auth(self):
        status, _, raw = self._request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["ok"])

        status, _, raw = self._request("GET", "/v1/models")
        self.assertEqual(status, 401)
        self.assertIn("同一个 API Key", json.loads(raw)["error"]["message"])

        status, _, raw = self._request(
            "GET", "/v1/models", headers={"Authorization": "Bearer wrong"}
        )
        self.assertEqual(status, 401)

        status, _, raw = self._request(
            "GET", "/v1/models", headers={"Authorization": f"Bearer {GOOD_KEY}"}
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["data"][0]["id"], "mock-model")
        self.assertEqual(self.ledger.snapshot()["requests"], 0)

    def test_validate_api(self):
        ok, message, models = validate_api(
            f"http://127.0.0.1:{self.upstream.port}/v1", GOOD_KEY
        )
        self.assertTrue(ok, message)
        self.assertEqual(models, ["mock-model"])
        ok, message, models = validate_api(
            f"http://127.0.0.1:{self.upstream.port}/v1", "sk-bad"
        )
        self.assertFalse(ok)
        self.assertIn("API Key", message)

    def test_non_stream_json_counts_exact_usage(self):
        body = json.dumps(
            {"model": "mock-model", "messages": [{"role": "user", "content": "hi"}]}
        ).encode()
        status, _, raw = self._request(
            "POST",
            "/v1/chat/completions",
            body=body,
            headers={
                "Authorization": f"Bearer {GOOD_KEY}",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(raw)["usage"]["total_tokens"], 27)
        snap = self.ledger.snapshot()
        self.assertEqual(snap["input_tokens"], 20)
        self.assertEqual(snap["output_tokens"], 7)
        self.assertEqual(snap["total_tokens"], 27)
        self.assertEqual(snap["requests"], 1)
        self.assertEqual(snap["uncounted_requests"], 0)

    def test_stream_injects_include_usage_and_counts(self):
        body = json.dumps(
            {
                "model": "mock-model",
                "messages": [{"role": "user", "content": "hi"}],
                "stream": True,
            }
        ).encode()
        status, headers, raw = self._request(
            "POST",
            "/v1/chat/completions",
            body=body,
            headers={
                "Authorization": f"Bearer {GOOD_KEY}",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 200)
        self.assertIn(b"data: [DONE]", raw)
        self.assertIn(b"usage", raw)
        upstream_request = self.upstream.requests[-1]
        self.assertEqual(
            upstream_request["payload"]["stream_options"],
            {"include_usage": True},
        )
        snap = self.ledger.snapshot()
        self.assertEqual(snap["total_tokens"], 15)
        self.assertEqual(snap["input_tokens"], 10)
        self.assertEqual(snap["output_tokens"], 5)
        self.assertEqual(snap["requests"], 1)

    def test_upstream_chunked_sse_is_relayed_and_counted(self):
        body = json.dumps(
            {
                "model": "mock-model",
                "prompt": "hi",
                "stream": True,
            }
        ).encode()
        status, _, raw = self._request(
            "POST",
            "/v1/completions",
            body=body,
            headers={
                "Authorization": f"Bearer {GOOD_KEY}",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 200)
        self.assertIn(b"data: [DONE]", raw)
        self.assertIn(b"usage", raw)
        snap = self.ledger.snapshot()
        self.assertEqual(snap["total_tokens"], 15)
        self.assertEqual(snap["requests"], 1)

    def test_stream_without_usage_is_flagged_not_guessed(self):
        # An upstream that ignores include_usage: the proxy must not invent tokens,
        # but should visibly flag the request as uncounted.
        body = json.dumps(
            {
                "model": "no-usage",
                "messages": [],
                "stream": True,
            }
        ).encode()
        status, _, _ = self._request(
            "POST",
            "/v1/chat/completions",
            body=body,
            headers={
                "Authorization": f"Bearer {GOOD_KEY}",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 200)
        snap = self.ledger.snapshot()
        self.assertEqual(snap["total_tokens"], 0)
        self.assertEqual(snap["requests"], 1)
        self.assertEqual(snap["uncounted_requests"], 1)

    def test_anthropic_stream_combines_start_and_delta_usage(self):
        body = json.dumps({"model": "mock-model", "messages": [], "stream": True}).encode()
        status, _, raw = self._request(
            "POST",
            "/v1/messages",
            body=body,
            headers={
                "x-api-key": GOOD_KEY,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 200)
        self.assertIn(b"message_delta", raw)
        snap = self.ledger.snapshot()
        self.assertEqual(snap["input_tokens"], 12)
        self.assertEqual(snap["output_tokens"], 7)
        self.assertEqual(snap["total_tokens"], 19)
        self.assertEqual(snap["requests"], 1)

    def test_responses_stream_usage(self):
        body = json.dumps({"model": "mock-model", "input": "hi", "stream": True}).encode()
        status, _, raw = self._request(
            "POST",
            "/v1/responses",
            body=body,
            headers={
                "Authorization": f"Bearer {GOOD_KEY}",
                "Content-Type": "application/json",
            },
        )
        self.assertEqual(status, 200)
        self.assertIn(b"response.completed", raw)
        snap = self.ledger.snapshot()
        self.assertEqual(snap["total_tokens"], 13)
        self.assertEqual(snap["input_tokens"], 9)
        self.assertEqual(snap["output_tokens"], 4)

    def test_port_conflict_raises(self):
        second = UsageProxy(
            base_url=f"http://127.0.0.1:{self.upstream.port}/v1",
            api_key=GOOD_KEY,
            port=self.proxy.port,
            ledger=self.ledger,
        )
        with self.assertRaises(ProxyStartError):
            second.start()

    def test_proxy_restarts_on_same_port(self):
        port = self.proxy.port
        self.proxy.stop()
        restarted = UsageProxy(
            base_url=f"http://127.0.0.1:{self.upstream.port}/v1",
            api_key=GOOD_KEY,
            port=port,
            ledger=self.ledger,
        )
        restarted.start()
        try:
            status, _, _ = self._request_for(restarted.port, "GET", "/health")
            self.assertEqual(status, 200)
        finally:
            restarted.stop()

    def _request_for(self, port, method, path):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            connection.request(method, path)
            response = connection.getresponse()
            response.read()
            return response.status, {}, b""
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
