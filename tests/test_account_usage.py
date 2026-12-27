from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aims_usage.account_ui import (
    format_amount,
    format_amount_parts,
    format_compact,
    format_compact_parts,
    format_percent_short,
    load_prefs,
    save_prefs,
)
from aims_usage.dynamic_island import (
    COMPACT_H,
    COMPACT_W,
    EXPANDED_H,
    EXPANDED_W,
    PULSE_W,
    SETTINGS_H,
    SETTINGS_W,
    IslandAnimator,
    IslandRenderer,
    IslandViewModel,
)
from aims_usage.platform_config import openai_base_url, valid_platform_url
from aims_usage.sync_status import sync_snapshot
from aims_usage.web_session import (
    WebSessionManager,
    build_create_api_key_payload,
    normalize_api_keys_payload,
    normalize_breakdown_payload,
    normalize_quota_payload,
    validate_api_key_id,
)


class AccountUsageTests(unittest.TestCase):
    def test_normalize_flat_quota_payload(self):
        data = normalize_quota_payload(
            {
                "unlimited": False,
                "usage_day": "2026-12-26",
                "daily_token_used": 13_927_500,
                "daily_token_limit": 100_000_000,
                "daily_request_used": 158,
                "monthly_token_used": 15_000_000,
                "monthly_token_limit": 300_000_000,
                "user_identity": {"display_name": "测试用户"},
            }
        )
        self.assertIsNotNone(data)
        self.assertEqual(data["daily_token_used"], 13_927_500)
        self.assertEqual(data["daily_token_limit"], 100_000_000)
        self.assertEqual(data["daily_request_used"], 158)
        self.assertEqual(data["display_name"], "测试用户")

    def test_normalize_wrapped_payload_and_null_limit(self):
        data = normalize_quota_payload(
            {"data": {"daily_token_used": "12345", "daily_token_limit": None}}
        )
        self.assertEqual(data["daily_token_used"], 12345)
        self.assertIsNone(data["daily_token_limit"])
        self.assertFalse(data["unlimited"])

    def test_non_quota_payload_is_rejected(self):
        self.assertIsNone(normalize_quota_payload({"code": 401, "message": "Unauthorized"}))
        self.assertIsNone(normalize_quota_payload("<!DOCTYPE html>"))
        self.assertIsNone(normalize_quota_payload(None))

    def test_normalize_breakdown_payload_variants(self):
        self.assertEqual(
            normalize_breakdown_payload(
                {
                    "summary": {
                        "input_tokens": 12_500_000,
                        "output_tokens": 345_678,
                        "cached_input_tokens": 1_200_000,
                    }
                }
            ),
            {
                "daily_input_tokens": 12_500_000,
                "daily_output_tokens": 345_678,
                "daily_cached_input_tokens": 1_200_000,
            },
        )
        self.assertEqual(
            normalize_breakdown_payload(
                {
                    "items": [
                        {"input_tokens": 100, "output_tokens": 25},
                        {"input_tokens": 50, "output_tokens": 15, "cached_input_tokens": 10},
                    ]
                }
            ),
            {
                "daily_input_tokens": 150,
                "daily_output_tokens": 40,
                "daily_cached_input_tokens": 10,
            },
        )
        self.assertEqual(
            normalize_breakdown_payload({"items": []}),
            {
                "daily_input_tokens": 0,
                "daily_output_tokens": 0,
                "daily_cached_input_tokens": 0,
            },
        )
        self.assertIsNone(normalize_breakdown_payload({"code": 401}))

    def test_normalize_api_keys_payload_and_metrics_merge(self):
        items = normalize_api_keys_payload(
            {
                "items": [
                    {
                        "id": 7,
                        "name": "hfut",
                        "masked_value": "sk-71d5***",
                        "can_reveal": True,
                        "expires_at": None,
                        "scope": ["inference"],
                    },
                    {
                        "id": 8,
                        "name": "readonly",
                        "masked_value": "sk-abcd***",
                        "can_reveal": False,
                        "expires_at": "2027-01-31T00:00:00Z",
                    },
                ]
            },
            metrics_payload=[
                {"api_key_id": 7, "request_count": 205, "total_tokens": 25_800_000}
            ],
        )
        self.assertEqual(len(items), 2)
        self.assertEqual(items[0]["name"], "hfut")
        self.assertEqual(items[0]["requests"], 205)
        self.assertEqual(items[0]["total_tokens"], 25_800_000)
        self.assertTrue(items[0]["can_reveal"])
        self.assertFalse(items[1]["can_reveal"])
        self.assertEqual(items[1]["expires_at"], "2027-01-31T00:00:00Z")

    def test_build_create_api_key_payload_validation(self):
        payload = build_create_api_key_payload(name="  Cursor  ", expires_in_seconds=7 * 86400)
        self.assertEqual(payload["name"], "Cursor")
        self.assertEqual(payload["scope"], ["inference"])
        self.assertEqual(payload["expires_in"], 7 * 86400)
        self.assertEqual(payload["allowed_model_names"], [])
        self.assertEqual(payload["model_payment_priority"], "personal_first")
        with self.assertRaises(ValueError):
            build_create_api_key_payload(name="   ")

    def test_openai_base_url_and_platform_validation(self):
        self.assertTrue(valid_platform_url("http://aims.example.edu/"))
        self.assertFalse(valid_platform_url("ftp://example.com"))
        self.assertEqual(openai_base_url("http://aims.example.edu/"), "http://aims.example.edu/v1")
        self.assertEqual(openai_base_url("http://aims.example.edu/v1"), "http://aims.example.edu/v1")
        self.assertEqual(
            openai_base_url("https://webvpn.example.edu/http/abc123/#/research/models"),
            "https://webvpn.example.edu/http/abc123/v1",
        )

    def test_validate_api_key_id_and_delete_ipc(self):
        self.assertEqual(validate_api_key_id(42), "42")
        self.assertEqual(validate_api_key_id("  key_abc-123  "), "key_abc-123")
        for bad in ("", "   ", None, "../1", "7/reveal", "id?x=1", "a b"):
            with self.assertRaises(ValueError):
                validate_api_key_id(bad)

        with tempfile.TemporaryDirectory() as tmp:
            mgr = WebSessionManager(Path(tmp))
            with mock.patch.object(mgr, "running", return_value=True):
                req_id = mgr.send_api_request("delete_key", {"id": "42"})
                req_data = json.loads(mgr.api_request_path.read_text(encoding="utf-8"))
                self.assertEqual(req_data["id"], req_id)
                self.assertEqual(req_data["action"], "delete_key")
                self.assertEqual(req_data["payload"], {"id": "42"})
                mgr.api_response_path.write_text(
                    json.dumps({"id": req_id, "action": "delete_key", "ok": True, "status": 204, "data": {"id": "42"}}),
                    encoding="utf-8",
                )
                resp = mgr.poll_api_response(req_id)
                self.assertIsNotNone(resp)
                self.assertTrue(resp["ok"])
                self.assertEqual(resp["status"], 204)
                self.assertFalse(mgr.api_response_path.exists())

    def test_api_ipc_request_and_burn_after_read_response(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = WebSessionManager(Path(tmp))
            with mock.patch.object(mgr, "running", return_value=True):
                req_id = mgr.send_api_request("create_key", {"name": "demo", "expires_in": 0})
                req_data = json.loads(mgr.api_request_path.read_text(encoding="utf-8"))
                self.assertEqual(req_data["id"], req_id)
                self.assertEqual(req_data["action"], "create_key")
                mgr.api_response_path.write_text(
                    json.dumps({"id": req_id, "ok": True, "data": {"value": "sk-secret-once"}}),
                    encoding="utf-8",
                )
                resp = mgr.poll_api_response(req_id)
                self.assertIsNotNone(resp)
                self.assertEqual(resp["data"]["value"], "sk-secret-once")
                # Secret response must be removed from disk immediately after reading.
                self.assertFalse(mgr.api_response_path.exists())

    def test_sync_snapshot_freshness_and_no_data(self):
        st, _msg, data, fresh, running = sync_snapshot(
            {
                "status": "logged_in",
                "heartbeat_at": "2026-12-27T00:00:00+08:00",
                "last_success_at": "2026-12-27T00:00:00+08:00",
                "data": {"daily_token_used": 0},
            },
            running=True,
            preview=False,
            local_error="",
            age_seconds=lambda _v: 2.0,
        )
        self.assertEqual(st, "logged_in")
        self.assertTrue(fresh)
        self.assertTrue(running)
        self.assertEqual(data["daily_token_used"], 0)

        st_stale, _m2, _d2, fresh2, _r2 = sync_snapshot(
            {
                "status": "logged_in",
                "heartbeat_at": "2026-12-27T00:00:00+08:00",
                "last_success_at": "2026-12-27T00:00:00+08:00",
                "data": {"daily_token_used": 100},
            },
            running=True,
            preview=False,
            local_error="",
            age_seconds=lambda _v: 35.0,
        )
        self.assertEqual(st_stale, "stale")
        self.assertFalse(fresh2)

    def test_display_formats_match_platform_style(self):
        self.assertEqual(format_compact(13_927_500), "1,392.75 万")
        self.assertEqual(format_compact(488_836), "48.88 万")
        self.assertEqual(format_compact(999), "999")
        self.assertEqual(format_amount(100_000_000), "1 亿")
        self.assertEqual(format_compact_parts(26_019_400), ("2,601.94", "万"))
        self.assertEqual(format_compact_parts(999), ("999", ""))
        self.assertEqual(format_amount_parts(100_000_000), ("1", "亿"))
        self.assertEqual(format_percent_short(0.1393, 13_927_500), "13.9%")
        self.assertEqual(format_percent_short(0.00001, 10), "<0.01%")
        self.assertEqual(format_percent_short(0.0, 0), "0%")

    def test_prefs_backward_compatibility_and_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"LOCALAPPDATA": tmp}):
                legacy_path = Path(tmp) / "AimsUsageWidget" / "ui_prefs.json"
                legacy_path.parent.mkdir(parents=True, exist_ok=True)
                legacy_path.write_text(
                    json.dumps({"topmost": False, "autostart": True}), encoding="utf-8"
                )
                loaded = load_prefs()
                self.assertFalse(loaded["topmost"])
                self.assertTrue(loaded["autostart"])
                self.assertTrue(loaded["snap_to_top"])
                self.assertTrue(loaded["centered"])
                self.assertIn(loaded["glass_theme"], ("dark", "light"))

                loaded["centered"] = False
                loaded["anchor_x"] = 640.5
                loaded["anchor_y"] = 24.0
                loaded["glass_theme"] = "light"
                save_prefs(loaded)
                reloaded = load_prefs()
                self.assertFalse(reloaded["centered"])
                self.assertEqual(reloaded["anchor_x"], 640.5)
                self.assertEqual(reloaded["anchor_y"], 24.0)
                self.assertEqual(reloaded["glass_theme"], "light")


class DynamicIslandTests(unittest.TestCase):
    def _advance(self, animator: IslandAnimator, steps: int = 120, dt: float = 0.016) -> None:
        for _ in range(steps):
            if not animator.step(dt):
                break

    def test_animator_converges_across_all_modes(self):
        anim = IslandAnimator()
        self.assertAlmostEqual(anim.width.value, COMPACT_W)
        self.assertAlmostEqual(anim.height.value, COMPACT_H)

        # Compact -> Expanded
        anim.set_mode_targets(mode="expanded", has_data=True, hover_peek=False, pulse_active=False)
        self._advance(anim)
        self.assertAlmostEqual(anim.width.value, EXPANDED_W, places=1)
        self.assertAlmostEqual(anim.height.value, EXPANDED_H, places=1)
        self.assertAlmostEqual(anim.expand_t.value, 1.0, places=2)
        self.assertAlmostEqual(anim.settings_t.value, 0.0, places=2)

        # Expanded -> Settings
        anim.set_mode_targets(mode="settings", has_data=True, hover_peek=False, pulse_active=False)
        self._advance(anim)
        self.assertAlmostEqual(anim.width.value, SETTINGS_W, places=1)
        self.assertAlmostEqual(anim.height.value, SETTINGS_H, places=1)
        self.assertAlmostEqual(anim.settings_t.value, 1.0, places=2)

        # Settings -> Compact with Live Pulse
        anim.set_mode_targets(mode="compact", has_data=True, hover_peek=False, pulse_active=True)
        self._advance(anim)
        self.assertAlmostEqual(anim.width.value, PULSE_W, places=1)
        self.assertAlmostEqual(anim.pulse_t.value, 1.0, places=2)
        self.assertAlmostEqual(anim.expand_t.value, 0.0, places=2)

    def test_renderer_produces_valid_hits_inside_island_bounds(self):
        renderer = IslandRenderer()
        base_vm = IslandViewModel(
            status="logged_in",
            has_data=True,
            fresh=True,
            used_compact="1,392.75 万",
            used_exact="13,927,500",
            limit_compact="1 亿",
            limit_exact="100,000,000",
            percent_text="13.93%",
            percent_short="13.9%",
            progress_fraction=0.1393,
            requests_text="158 次",
            monthly_hint="本月 2,850 万",
            last_sync_text="20:55:23",
            platform_host="aims.example.edu",
        )

        # Compact render
        anim = IslandAnimator()
        anim.progress.snap(0.1393)
        compact_res = renderer.render(base_vm, anim, scale=1.25)
        self.assertEqual(compact_res.image.mode, "RGBA")
        self.assertEqual(compact_res.hits, {})

        # Expanded with data
        anim.set_mode_targets(mode="expanded", has_data=True, hover_peek=False, pulse_active=False)
        self._advance(anim)
        base_vm.mode = "expanded"
        exp_res = renderer.render(base_vm, anim, scale=1.25)
        for expected in ("refresh", "pin", "settings", "close", "action"):
            self.assertIn(expected, exp_res.hits)
            x0, y0, x1, y1 = exp_res.hits[expected]
            ix0, iy0, ix1, iy1 = exp_res.island_rect
            self.assertGreater(x1, x0)
            self.assertGreater(y1, y0)
            self.assertGreaterEqual(x0, ix0)
            self.assertGreaterEqual(y0, iy0)
            self.assertLessEqual(x1, ix1)
            self.assertLessEqual(y1, iy1)

        # Expanded empty (login required) has primary CTA
        empty_vm = IslandViewModel(status="login_required", has_data=False, mode="expanded")
        empty_res = renderer.render(empty_vm, anim, scale=1.25)
        self.assertIn("primary_action", empty_res.hits)

        # Settings view has all controls inside bounds
        anim.set_mode_targets(mode="settings", has_data=True, hover_peek=False, pulse_active=False)
        self._advance(anim)
        base_vm.mode = "settings"
        set_res = renderer.render(base_vm, anim, scale=1.25)
        for expected in ("back", "toggle_topmost", "toggle_snap", "toggle_autostart", "relogin", "reset_pos", "quit"):
            self.assertIn(expected, set_res.hits)
            x0, y0, x1, y1 = set_res.hits[expected]
            ix0, iy0, ix1, iy1 = set_res.island_rect
            self.assertGreater(x1, x0)
            self.assertGreater(y1, y0)
            self.assertGreaterEqual(x0, ix0)
            self.assertLessEqual(x1, ix1)
            self.assertGreaterEqual(y0, iy0)
            self.assertLessEqual(y1, iy1)

    def test_wpf_xaml_and_assemblies_are_valid(self):
        if os.name != "nt":
            return
        from aims_usage.wpf_island import (
            COMET_CONIC_STOPS,
            ISLAND_XAML,
            LIQUID_THEMES,
            RAINBOW_CONIC_STOPS,
            build_conic_pbgra_bytes,
            load_wpf_assemblies,
        )

        self.assertTrue(load_wpf_assemblies())
        self.assertIn("IslandHost", ISLAND_XAML)
        self.assertIn("IslandBgRect", ISLAND_XAML)
        self.assertIn("IslandClipMask", ISLAND_XAML)
        self.assertIn("AmbientGlowRect", ISLAND_XAML)
        self.assertIn("RimStrokeLayer", ISLAND_XAML)
        self.assertIn("RimAuraLayer", ISLAND_XAML)
        self.assertIn("CursorSheenRect", ISLAND_XAML)
        self.assertIn("CausticOrbLayer", ISLAND_XAML)
        self.assertIn("BtnThemeToggle", ISLAND_XAML)
        self.assertNotIn("BtnThemeObsidian", ISLAND_XAML)

        # Verify both dark & light AVTrace-inspired liquid glass theme palettes exist
        for theme_key in ("dark", "light"):
            self.assertIn(theme_key, LIQUID_THEMES)
            pal = LIQUID_THEMES[theme_key]
            for status_key in ("normal", "warn", "critical"):
                self.assertIn(status_key, pal["status"])

        # Verify conic gradient texture generation
        rainbow = build_conic_pbgra_bytes(64, RAINBOW_CONIC_STOPS)
        comet = build_conic_pbgra_bytes(64, COMET_CONIC_STOPS)
        self.assertEqual(len(rainbow), 64 * 64 * 4)
        self.assertEqual(len(comet), 64 * 64 * 4)
        self.assertTrue(any(rainbow[3::4]))
        self.assertTrue(any(comet[3::4]))

        # Parse full XAML on an STA thread to guarantee zero XAML markup errors
        from System.Threading import ApartmentState, Thread, ThreadStart
        from System.Windows.Markup import XamlReader

        err_box: list[BaseException | None] = [None]
        parsed_ok = [False]

        def parse_on_sta() -> None:
            try:
                win = XamlReader.Parse(ISLAND_XAML)
                self.assertIsNotNone(win.FindName("IslandHost"))
                self.assertIsNotNone(win.FindName("RimStrokeLayer"))
                self.assertIsNotNone(win.FindName("CursorSheenBrush"))
                self.assertIsNotNone(win.FindName("ThemeSegThumbX"))
                self.assertIsNotNone(win.FindName("IoSplitBorder"))
                self.assertIsNotNone(win.FindName("IoInputNum"))
                self.assertIsNotNone(win.FindName("IoOutputNum"))
                self.assertIsNotNone(win.FindName("BtnKeys"))
                self.assertIsNotNone(win.FindName("KeysPanel"))
                self.assertIsNotNone(win.FindName("CreateKeyCard"))
                self.assertIsNotNone(win.FindName("CreatedKeyCard"))
                self.assertIsNotNone(win.FindName("TxtNewKeyName"))
                self.assertIsNotNone(win.FindName("KeysBaseUrlText"))
                self.assertIsNotNone(win.Resources["MiniDangerPillBtn"])
                self.assertIsNotNone(win.Resources["KeyDeleteBtn"])
                parsed_ok[0] = True
            except BaseException as exc:
                err_box[0] = exc

        t = Thread(ThreadStart(parse_on_sta))
        t.SetApartmentState(ApartmentState.STA)
        t.Start()
        t.Join()
        if err_box[0] is not None:
            raise err_box[0]
        self.assertTrue(parsed_ok[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
