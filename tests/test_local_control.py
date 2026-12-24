"""Tests for local discovery, GWID mapping, and SmartApp Local-First fallback."""

import asyncio
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, patch

INTEGRATION_DIR = Path(__file__).parents[1] / "custom_components" / "panasonic_smart_app"
if str(INTEGRATION_DIR) not in sys.path:
    sys.path.insert(0, str(INTEGRATION_DIR))

from smartApp import SmartApp  # noqa: E402
from smartApp.const import (  # noqa: E402
    LOCAL_REDISCOVER_COOLDOWN,
    LOCAL_REDISCOVER_INTERVAL,
)
from smartApp.exceptions import (  # noqa: E402
    PanasonicExceedRateLimit,
    PanasonicIncompleteUpdate,
)
from smartApp.local_discovery import (  # noqa: E402
    format_local_devices,
    is_local_port_open,
    match_device_for_endpoint,
    normalize_gwid_key,
    normalize_mac_gwid,
    parse_gw_ip,
    parse_local_devices,
)
from smartApp.taiseia import (  # noqa: E402
    LocalDeviceEndpoint,
    TaiSeiaClient,
    TaiSeiaCommandRejected,
)

STATUS_CODES = {
    1: ["0x00", "0x01", "0x03", "0x04", "0x21"],
    2: ["0x00", "0x03"],
    3: ["0x50"],
    4: ["0x00", "0x07"],
    8: ["0x00", "0x50"],
    14: ["0x00", "0x15"],
    17: ["0x70"],
}


def _make_device(
    device_type: int,
    gwid: str,
    auth: str,
    nickname: str = "Device",
) -> dict:
    return {
        "DeviceType": str(device_type),
        "GWID": gwid,
        "Auth": auth,
        "NickName": nickname,
        "ModelType": "TEST",
    }


class LocalDiscoveryHelpersTest(unittest.TestCase):
    def test_normalize_mac_and_gwid_key(self) -> None:
        self.assertEqual(normalize_mac_gwid("aa:bb-cc:dd:ee:ff"), "AABBCCDDEEFF")
        self.assertEqual(normalize_mac_gwid("AbC+/123="), "")
        self.assertEqual(normalize_gwid_key("aa-bb-cc-dd-ee-ff"), "AABBCCDDEEFF")
        self.assertEqual(normalize_gwid_key("  AbC+/123=  "), "AbC+/123=")

    def test_parse_local_devices_valid_inputs(self) -> None:
        self.assertEqual(parse_local_devices(None), {})
        self.assertEqual(parse_local_devices(""), {})
        self.assertEqual(parse_local_devices("   "), {})
        self.assertEqual(parse_local_devices("{}"), {})
        self.assertEqual(
            parse_local_devices(
                '{"aa:bb:cc:dd:ee:ff": "192.168.1.10", "AbC+/123=": " 192.168.1.11 "}'
            ),
            {"AABBCCDDEEFF": "192.168.1.10", "AbC+/123=": "192.168.1.11"},
        )

    def test_parse_local_devices_rejects_invalid_inputs(self) -> None:
        bad_inputs = [
            "{not-json",
            '["192.168.1.10"]',
            '{"": "192.168.1.10"}',
            '{"AABBCCDDEEFF": ""}',
            '{"AABBCCDDEEFF": "192.168.1.10 extra"}',
            '{"AABBCCDDEEFF": "192.168.1.10\\nX"}',
            '{"AABBCCDDEEFF": 123}',
            {123: "192.168.1.10"},
            123,
        ]
        for raw in bad_inputs:
            with self.subTest(raw=raw):
                with self.assertRaises(ValueError):
                    parse_local_devices(raw)

    def test_format_local_devices(self) -> None:
        self.assertEqual(format_local_devices({}), "")
        self.assertEqual(format_local_devices(None), "")
        self.assertEqual(format_local_devices("{bad"), "{bad")
        self.assertEqual(
            format_local_devices({"AABBCCDDEEFF": "192.168.1.10"}),
            '{"AABBCCDDEEFF": "192.168.1.10"}',
        )

    def test_match_device_for_endpoint(self) -> None:
        ac = _make_device(1, "AABBCCDDEEFF", "auth-ac")
        devices_by_gwid = {"AABBCCDDEEFF": ac, "AbC+/123=": _make_device(1, "AbC+/123=", "auth-b64")}
        endpoint = LocalDeviceEndpoint("AABBCCDDEEFF", "CZ-T006", "2.1.2")
        self.assertEqual(match_device_for_endpoint(endpoint, devices_by_gwid), ("AABBCCDDEEFF", ac))
        self.assertIsNone(
            match_device_for_endpoint(
                LocalDeviceEndpoint("", "CZ-T007", "1.0.0"),
                devices_by_gwid,
            )
        )

    def test_parse_gw_ip(self) -> None:
        self.assertEqual(parse_gw_ip("192.168.0.104"), "192.168.0.104")
        self.assertEqual(parse_gw_ip('"192.168.0.104"'), "192.168.0.104")
        self.assertEqual(parse_gw_ip('  "10.0.0.5"  '), "10.0.0.5")
        for raw in (
            None,
            "",
            "   ",
            "0.0.0.0",
            '"0.0.0.0"',
            "EmptyGWID",
            "999.1.1.1",
            '{"IP":"192.168.1.50"}',
        ):
            with self.subTest(raw=raw):
                self.assertIsNone(parse_gw_ip(raw))


class SmartAppLocalControlTest(unittest.IsolatedAsyncioTestCase):
    def _make_client(self, **kwargs) -> SmartApp:
        client = SmartApp(session=None, account="u", password="p", **kwargs)
        client._cp_token = "cp-token"
        client._refresh_token = "refresh-token"
        return client

    def _stub_reports(self, client: SmartApp, *, fail_energy: bool = False) -> None:
        client.get_energy_report = AsyncMock(return_value=None if fail_energy else {})
        client.get_co2_report = AsyncMock(return_value={})
        client.get_ref_open_door_report = AsyncMock(return_value={})

    async def test_local_first_supported_types_skip_cloud_and_filter_invalid_values(self) -> None:
        devices = [
            _make_device(1, "000000000001", "a1", "AC"),
            _make_device(4, "000000000004", "a4", "Dehumidifier"),
            _make_device(8, "000000000008", "a8", "Purifier"),
            _make_device(14, "000000000014", "a14", "ERV"),
        ]
        client = self._make_client()
        client.get_devices = AsyncMock(side_effect=lambda: setattr(client, "_devices", devices) or devices)
        self._stub_reports(client)
        client.get_device_info = AsyncMock(return_value={})

        endpoints = {
            "10.0.0.1": LocalDeviceEndpoint("000000000001", "CZ-T006", "1.0"),
            "10.0.0.4": LocalDeviceEndpoint("000000000004", "CZ-T006", "1.0"),
            "10.0.0.8": LocalDeviceEndpoint("000000000008", "CZ-T006", "1.0"),
            "10.0.0.14": LocalDeviceEndpoint("000000000014", "CZ-T006", "1.0"),
        }
        states_by_host = {
            "10.0.0.1": {0x00: 1, 0x01: 0, 0x03: 26, 0x04: 28, 0x21: 0xFFFF},
            "10.0.0.4": {0x00: 1, 0x07: 55},
            "10.0.0.8": {0x00: 0, 0x50: 12},
            "10.0.0.14": {0x00: 1, 0x15: 2},
        }

        async def fake_endpoint(self_obj: TaiSeiaClient) -> LocalDeviceEndpoint:
            return endpoints[self_obj.host]

        async def fake_states(self_obj: TaiSeiaClient) -> dict[int, int]:
            return states_by_host[self_obj.host]

        with (
            patch("smartApp.ssdp_search", new=AsyncMock(return_value=set(endpoints))),
            patch.object(TaiSeiaClient, "fetch_device_endpoint", new=fake_endpoint),
            patch.object(TaiSeiaClient, "fetch_all_states", new=fake_states),
        ):
            result = await client.get_device_with_info(STATUS_CODES)

        client.get_device_info.assert_not_awaited()
        self.assertEqual(
            result[0]["status"],
            {"0x00": "1", "0x01": "0", "0x03": "26", "0x04": "28"},
        )
        self.assertEqual(result[1]["status"], {"0x00": "1", "0x07": "55"})
        self.assertEqual(result[2]["status"], {"0x00": "0", "0x50": "12"})
        self.assertEqual(result[3]["status"], {"0x00": "1", "0x15": "2"})

    async def test_unsupported_device_types_stay_cloud_only(self) -> None:
        devices = [
            _make_device(2, "000000000002", "a2", "Fridge"),
            _make_device(3, "000000000003", "a3", "Washer"),
            _make_device(17, "000000000017", "a17", "Switch"),
        ]
        client = self._make_client(
            local_devices={
                "000000000002": "10.0.0.2",
                "000000000003": "10.0.0.3",
                "000000000017": "10.0.0.17",
            }
        )
        client.get_devices = AsyncMock(side_effect=lambda: setattr(client, "_devices", devices) or devices)
        self._stub_reports(client)
        client.get_device_info = AsyncMock(return_value={"0x00": "1"})

        with (
            patch("smartApp.ssdp_search", new=AsyncMock(return_value={"10.0.0.2"})),
            patch.object(TaiSeiaClient, "fetch_device_endpoint", new=AsyncMock()) as probe,
            patch.object(TaiSeiaClient, "fetch_all_states", new=AsyncMock()) as local_read,
        ):
            await client.get_device_with_info(STATUS_CODES)

        probe.assert_awaited_once()
        local_read.assert_not_awaited()
        self.assertEqual(client.get_device_info.await_count, 3)

    async def test_manual_override_wins_and_supports_base64_gwid(self) -> None:
        b64_gwid = "AbC+/123="
        devices = [
            _make_device(1, "000000000001", "a1", "AC"),
            _make_device(1, b64_gwid, "a2", "BuiltInAC"),
        ]
        client = self._make_client(
            local_devices={"00:00:00:00:00:01": "10.0.0.50", b64_gwid: "10.0.0.60"}
        )
        client.get_devices = AsyncMock(side_effect=lambda: setattr(client, "_devices", devices) or devices)
        self._stub_reports(client)
        client.get_device_info = AsyncMock(return_value={})

        with (
            patch("smartApp.ssdp_search", new=AsyncMock(return_value={"10.0.0.50"})),
            patch.object(TaiSeiaClient, "fetch_device_endpoint", new=AsyncMock()) as probe,
            patch.object(TaiSeiaClient, "fetch_all_states", new=AsyncMock(return_value={0x00: 1})),
        ):
            await client.get_device_with_info(STATUS_CODES)

        probe.assert_not_awaited()
        client.get_device_info.assert_not_awaited()
        self.assertEqual(client._local_clients[b64_gwid].host, "10.0.0.60")
        self.assertEqual(client._local_clients["000000000001"].host, "10.0.0.50")

    async def test_local_control_false_disables_ssdp_and_uses_cloud(self) -> None:
        devices = [_make_device(1, "000000000001", "a1", "AC")]
        client = self._make_client(
            local_control=False,
            local_devices={"000000000001": "10.0.0.1"},
        )
        client.get_devices = AsyncMock(side_effect=lambda: setattr(client, "_devices", devices) or devices)
        self._stub_reports(client)
        client.get_device_info = AsyncMock(return_value={"0x00": "1"})

        with patch("smartApp.ssdp_search", new=AsyncMock()) as ssdp:
            await client.get_device_with_info(STATUS_CODES)

        ssdp.assert_not_awaited()
        client.get_device_info.assert_awaited_once()

    async def test_all_states_without_requested_codes_falls_back_and_keeps_client(self) -> None:
        devices = [_make_device(1, "000000000001", "a1", "AC")]
        client = self._make_client(local_devices={"000000000001": "10.0.0.1"})
        client.get_devices = AsyncMock(side_effect=lambda: setattr(client, "_devices", devices) or devices)
        self._stub_reports(client)
        client.get_device_info = AsyncMock(return_value={"0x00": "1"})

        with (
            patch("smartApp.ssdp_search", new=AsyncMock(return_value=set())),
            patch.object(TaiSeiaClient, "fetch_all_states", new=AsyncMock(return_value={0x70: 1})),
        ):
            result = await client.get_device_with_info(STATUS_CODES)

        client.get_device_info.assert_awaited_once()
        self.assertEqual(result[0]["status"], {"0x00": "1"})
        self.assertIn("000000000001", client._local_clients)
        self.assertFalse(client._local_rediscover_needed)

    async def test_set_command_normalizes_service_and_bypasses_sub_devices(self) -> None:
        ac = _make_device(1, "000000000001", "auth-ac", "AC")
        client = self._make_client()
        client._devices = [ac]
        client._local_clients["000000000001"] = TaiSeiaClient("10.0.0.1", 1)
        client.request = AsyncMock(return_value={})

        with patch.object(TaiSeiaClient, "write", new=AsyncMock()) as local_write:
            for raw_cmd, expected_service in (
                (128, 0x00),
                (129, 0x01),
                (3, 0x03),
                (0x91, 0x11),
                ("0x80", 0x00),
            ):
                self.assertTrue(await client.set_command("auth-ac", raw_cmd, 1))
                self.assertEqual(local_write.call_args.args, (expected_service, 1))
            client.request.assert_not_awaited()

            self.assertTrue(await client.set_command("auth-ac", 0, 1, deviceId=2))
            client.request.assert_awaited_once()

    async def test_set_command_failure_distinction(self) -> None:
        ac = _make_device(1, "000000000001", "auth-ac", "AC")
        client = self._make_client()
        client._devices = [ac]
        client._local_clients["000000000001"] = TaiSeiaClient("10.0.0.1", 1)
        client.request = AsyncMock(return_value={})

        with patch.object(
            TaiSeiaClient,
            "write",
            new=AsyncMock(side_effect=TaiSeiaCommandRejected("refused")),
        ):
            self.assertTrue(await client.set_command("auth-ac", 128, 1))
        self.assertIn("000000000001", client._local_clients)
        self.assertFalse(client._local_rediscover_needed)
        self.assertEqual(client.request.await_count, 1)

        self.assertTrue(await client.set_command("auth-ac", "bad-cmd", 1))
        self.assertIn("000000000001", client._local_clients)
        self.assertEqual(client.request.await_count, 2)

        with patch.object(
            TaiSeiaClient,
            "write",
            new=AsyncMock(side_effect=OSError("connection refused")),
        ):
            self.assertTrue(await client.set_command("auth-ac", 128, 1))
        self.assertNotIn("000000000001", client._local_clients)
        self.assertTrue(client._local_rediscover_needed)
        self.assertEqual(client.request.await_count, 3)

    async def test_ssdp_rediscovery_cooldown_and_interval(self) -> None:
        client = self._make_client()
        self.assertTrue(client._should_run_ssdp())

        with patch("smartApp.time.monotonic", return_value=100.0):
            client._last_local_discovery_at = 100.0
            client._local_rediscover_needed = False
            self.assertFalse(client._should_run_ssdp())

        with patch("smartApp.time.monotonic", return_value=130.0):
            client._local_rediscover_needed = True
            self.assertFalse(client._should_run_ssdp())

        with patch("smartApp.time.monotonic", return_value=100.0 + LOCAL_REDISCOVER_COOLDOWN):
            client._local_rediscover_needed = True
            self.assertTrue(client._should_run_ssdp())

        with patch("smartApp.time.monotonic", return_value=100.0 + LOCAL_REDISCOVER_INTERVAL):
            client._local_rediscover_needed = False
            self.assertTrue(client._should_run_ssdp())

    async def test_first_update_incomplete_awaits_ssdp_task(self) -> None:
        devices = [_make_device(1, "000000000001", "a1", "AC")]
        client = self._make_client()
        client.get_devices = AsyncMock(side_effect=lambda: setattr(client, "_devices", devices) or devices)
        self._stub_reports(client, fail_energy=True)
        ssdp_finished = False

        async def slow_ssdp() -> set[str]:
            nonlocal ssdp_finished
            await asyncio.sleep(0.01)
            ssdp_finished = True
            return set()

        with patch("smartApp.ssdp_search", new=slow_ssdp):
            with self.assertRaises(PanasonicIncompleteUpdate):
                await client.get_device_with_info(STATUS_CODES)

        self.assertTrue(ssdp_finished)

    async def test_is_local_port_open(self) -> None:
        async def handle(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            writer.close()
            await writer.wait_closed()

        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            self.assertTrue(await is_local_port_open("127.0.0.1", port=port, timeout=1.0))
        finally:
            server.close()
            await server.wait_closed()
        self.assertFalse(await is_local_port_open("127.0.0.1", port=port, timeout=1.0))

    async def test_tier3_user_get_gw_ip_resolves_unmatched_and_base64_gwid(self) -> None:
        b64_gwid = "AbC+/123="
        devices = [_make_device(1, b64_gwid, "a1", "BuiltInAC")]
        client = self._make_client()
        client.get_devices = AsyncMock(side_effect=lambda: setattr(client, "_devices", devices) or devices)
        self._stub_reports(client)
        client.get_device_info = AsyncMock(return_value={})
        client.get_gw_ip = AsyncMock(return_value="10.0.0.60")

        with (
            patch("smartApp.ssdp_search", new=AsyncMock(return_value=set())),
            patch("smartApp.is_local_port_open", new=AsyncMock(return_value=True)) as port_check,
            patch.object(
                TaiSeiaClient,
                "fetch_all_states",
                new=AsyncMock(return_value={0x00: 1, 0x03: 25}),
            ),
        ):
            result = await client.get_device_with_info(STATUS_CODES)

        client.get_gw_ip.assert_awaited_once_with(b64_gwid)
        port_check.assert_awaited_once_with("10.0.0.60")
        client.get_device_info.assert_not_awaited()
        self.assertEqual(client._local_clients[b64_gwid].host, "10.0.0.60")
        self.assertEqual(result[0]["status"], {"0x00": "1", "0x03": "25"})

    async def test_tier3_skipped_when_manual_or_ssdp_matched(self) -> None:
        devices = [
            _make_device(1, "000000000001", "a1", "ManualAC"),
            _make_device(1, "000000000002", "a2", "SsdpAC"),
        ]
        client = self._make_client(local_devices={"000000000001": "10.0.0.1"})
        client.get_devices = AsyncMock(side_effect=lambda: setattr(client, "_devices", devices) or devices)
        self._stub_reports(client)
        client.get_device_info = AsyncMock(return_value={})
        client.get_gw_ip = AsyncMock(return_value="10.0.0.99")

        with (
            patch("smartApp.ssdp_search", new=AsyncMock(return_value={"10.0.0.2"})),
            patch.object(
                TaiSeiaClient,
                "fetch_device_endpoint",
                new=AsyncMock(return_value=LocalDeviceEndpoint("000000000002", "CZ-T006", "1.0")),
            ),
            patch.object(TaiSeiaClient, "fetch_all_states", new=AsyncMock(return_value={0x00: 1})),
        ):
            await client.get_device_with_info(STATUS_CODES)

        client.get_gw_ip.assert_not_awaited()

    async def test_tier3_skips_unreachable_port_or_missing_ip(self) -> None:
        devices = [
            _make_device(1, "000000000001", "a1", "NoIpAC"),
            _make_device(1, "000000000002", "a2", "ClosedPortAC"),
        ]
        client = self._make_client()
        client.get_devices = AsyncMock(side_effect=lambda: setattr(client, "_devices", devices) or devices)
        self._stub_reports(client)
        client.get_device_info = AsyncMock(return_value={"0x00": "1"})
        client.get_gw_ip = AsyncMock(side_effect=[None, "10.0.0.2"])

        with (
            patch("smartApp.ssdp_search", new=AsyncMock(return_value=set())),
            patch("smartApp.is_local_port_open", new=AsyncMock(return_value=False)),
        ):
            await client.get_device_with_info(STATUS_CODES)

        self.assertEqual(client._local_clients, {})
        self.assertEqual(client.get_device_info.await_count, 2)

    async def test_tier3_stops_on_rate_limit(self) -> None:
        devices = [
            _make_device(1, "000000000001", "a1", "FirstAC"),
            _make_device(1, "000000000002", "a2", "SecondAC"),
        ]
        client = self._make_client()
        client.get_devices = AsyncMock(side_effect=lambda: setattr(client, "_devices", devices) or devices)
        self._stub_reports(client)
        client.get_device_info = AsyncMock(return_value={"0x00": "1"})
        client.get_gw_ip = AsyncMock(side_effect=PanasonicExceedRateLimit)

        with patch("smartApp.ssdp_search", new=AsyncMock(return_value=set())):
            await client.get_device_with_info(STATUS_CODES)

        client.get_gw_ip.assert_awaited_once_with("000000000001")
        self.assertEqual(client.get_device_info.await_count, 2)

    async def test_get_gw_ip_uses_plain_text_request_and_logs_unexpected_payload(self) -> None:
        client = self._make_client()
        client.request = AsyncMock(return_value='"192.168.0.104"')
        self.assertEqual(await client.get_gw_ip("000000000001"), "192.168.0.104")
        self.assertEqual(client.request.call_args.kwargs["expect_json"], False)
        self.assertEqual(client.request.call_args.kwargs["data"], {"GWID": "000000000001"})
        self.assertTrue(client.request.call_args.kwargs["endpoint"].endswith("/UserGetGWIP"))

        client.request = AsyncMock(return_value='{"IP":"192.168.1.50"}')
        with self.assertLogs("smartApp", level="DEBUG") as logs:
            self.assertIsNone(await client.get_gw_ip("AbC+/123="))
        self.assertTrue(
            any("UserGetGWIP returned unexpected payload" in line for line in logs.output)
        )


if __name__ == "__main__":
    unittest.main()
