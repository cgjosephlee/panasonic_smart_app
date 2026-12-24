"""Tests for the local TaiSEIA 101 (SAANET) client."""

import asyncio
from pathlib import Path
import re
import sys
import unittest

INTEGRATION_DIR = Path(__file__).parents[1] / "custom_components" / "panasonic_smart_app"
if str(INTEGRATION_DIR) not in sys.path:
    sys.path.insert(0, str(INTEGRATION_DIR))

from smartApp.taiseia import (  # noqa: E402
    TaiSeiaClient,
    TaiSeiaCommandRejected,
    mac_from_udn,
    make_pdu,
    parse_all_states,
    status_key,
    xml_tag,
    xor_checksum,
)


def _build_frame(body: bytes) -> bytes:
    """Wrap body (starting with type_id) with length prefix and XOR checksum."""
    payload = bytes([len(body) + 2]) + body
    return payload + bytes([xor_checksum(payload)])


def _soap_reply(hex_value: str) -> str:
    return (
        '<?xml version="1.0"?>'
        "<s:Envelope><s:Body><u:SetSaanetResponse>"
        f"<RetSaanetValue>{hex_value}</RetSaanetValue>"
        "</u:SetSaanetResponse></s:Body></s:Envelope>"
    )


class TaiSeiaHelpersTest(unittest.TestCase):
    def test_xor_checksum(self) -> None:
        self.assertEqual(xor_checksum(b"\x06\x00\x08\xFF\xFF"), 0x0E)

    def test_make_pdu_read_and_write(self) -> None:
        read_frame = make_pdu(0x00, 0x08)
        self.assertEqual(read_frame, bytes([0x06, 0x00, 0x08, 0xFF, 0xFF, 0x0E]))

        write_frame = make_pdu(1, 0x03, 25, write=True)
        self.assertEqual(write_frame[2], 0x83)
        self.assertEqual((write_frame[3] << 8) | write_frame[4], 25)
        self.assertEqual(write_frame[-1], xor_checksum(write_frame[:-1]))

        pre_ored_write_frame = make_pdu(1, 0x80, 1, write=True)
        self.assertEqual(pre_ored_write_frame, make_pdu(1, 0x00, 1, write=True))

    def test_status_key(self) -> None:
        self.assertEqual(status_key(0x00), "0x00")
        self.assertEqual(status_key(0x0F), "0x0F")
        self.assertEqual(status_key(0x1B), "0x1B")

    def test_parse_all_states(self) -> None:
        frame = _build_frame(
            bytes(
                [
                    0x00,
                    0x08,
                    0x00,
                    0x00,
                    0x01,
                    0x03,
                    0x00,
                    0x19,
                    0x04,
                    0x00,
                    0x1B,
                    0x21,
                    0xFF,
                    0xFF,
                ]
            )
        )
        self.assertEqual(
            parse_all_states(frame),
            {0x00: 1, 0x03: 25, 0x04: 27, 0x21: 0xFFFF},
        )
        self.assertEqual(parse_all_states(b"\x01\x02\x03"), {})

    def test_xml_tag_and_mac_from_udn(self) -> None:
        xml = "<root><modelName>CZ-T006</modelName><UDN>uuid:abc-0123456789ab</UDN></root>"
        self.assertEqual(xml_tag(xml, "modelname"), "CZ-T006")
        self.assertEqual(xml_tag(xml, "missing"), "")
        self.assertEqual(mac_from_udn("uuid:0F422ECF-1234-5678-0123456789ab"), "0123456789AB")
        self.assertEqual(mac_from_udn("uuid:not-a-mac"), "")


class TaiSeiaClientLoopbackTest(unittest.IsolatedAsyncioTestCase):
    async def _start_server(self, handler):
        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        self.addAsyncCleanup(self._close_server, server)
        return port

    @staticmethod
    async def _close_server(server: asyncio.AbstractServer) -> None:
        server.close()
        await server.wait_closed()

    @staticmethod
    async def _read_http_request(reader: asyncio.StreamReader) -> tuple[str, bytes]:
        raw = await reader.readuntil(b"\r\n\r\n")
        header_text = raw.decode("utf-8", errors="replace")
        length_match = re.search(r"Content-Length:\s*(\d+)", header_text, re.IGNORECASE)
        body = b""
        if length_match:
            body = await reader.readexactly(int(length_match.group(1)))
        return header_text, body

    async def test_fetch_all_states_bare_lf_keep_alive(self) -> None:
        release = asyncio.Event()
        frame = _build_frame(bytes([0x00, 0x08, 0x00, 0x00, 0x01, 0x03, 0x00, 0x1A]))
        body = _soap_reply(frame.hex().upper()).encode("utf-8")

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await self._read_http_request(reader)
            writer.write(
                b"HTTP/1.1 200 OK\n"
                b"Content-Type: text/xml\n"
                + f"Content-Length: {len(body)}\n\n".encode("ascii")
                + body
            )
            await writer.drain()
            await release.wait()
            writer.close()
            await writer.wait_closed()

        port = await self._start_server(handle)
        client = TaiSeiaClient("127.0.0.1", 1, port=port, timeout=1.0)
        try:
            states = await client.fetch_all_states()
        finally:
            release.set()
        self.assertEqual(states, {0x00: 1, 0x03: 26})

    async def test_write_sends_expected_soap_envelope(self) -> None:
        captured: dict[str, str] = {}
        reply = make_pdu(1, 0x03, 24, write=True).hex().upper()
        body = _soap_reply(reply).encode("utf-8")

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            headers, req_body = await self._read_http_request(reader)
            captured["headers"] = headers
            captured["body"] = req_body.decode("utf-8")
            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                + f"Content-Length: {len(body)}\r\n\r\n".encode("ascii")
                + body
            )
            await writer.drain()
            writer.close()

        port = await self._start_server(handle)
        client = TaiSeiaClient("127.0.0.1", 1, port=port, timeout=1.0)
        await client.write(0x83, 24)

        expected_hex = make_pdu(1, 0x03, 24, write=True).hex().upper()
        self.assertIn("POST /SmartHome/Control HTTP/1.1", captured["headers"])
        self.assertIn(
            'SOAPACTION: "urn:schemas-upnp-org:service:SwitchPower:1#SetSaanet"',
            captured["headers"],
        )
        self.assertIn(f"<NewSaanetValue>{expected_hex}</NewSaanetValue>", captured["body"])

    async def test_fetch_device_endpoint_parses_device_xml(self) -> None:
        xml = (
            "<root><device>"
            "<modelName>CZ-T006</modelName>"
            "<modelDescription>WiFi with SAANET Module:SW_VER 2.1.2 build</modelDescription>"
            "<UDN>uuid:0F422ECF-1111-2222-aaBbCcDdEeFf</UDN>"
            "</device></root>"
        ).encode("utf-8")

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await self._read_http_request(reader)
            writer.write(
                b"HTTP/1.1 200 OK\n"
                + f"Content-Length: {len(xml)}\n\n".encode("ascii")
                + xml
            )
            await writer.drain()
            writer.close()

        port = await self._start_server(handle)
        client = TaiSeiaClient("127.0.0.1", 0, port=port, timeout=1.0)
        endpoint = await client.fetch_device_endpoint()
        self.assertEqual(endpoint.mac, "AABBCCDDEEFF")
        self.assertEqual(endpoint.model_name, "CZ-T006")
        self.assertEqual(endpoint.firmware, "2.1.2")

    async def test_chunked_bare_lf_response(self) -> None:
        frame = _build_frame(bytes([0x00, 0x08, 0x04, 0x00, 0x1C]))
        body = _soap_reply(frame.hex().upper()).encode("utf-8")
        chunk1 = body[:25]
        chunk2 = body[25:]

        async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            await self._read_http_request(reader)
            writer.write(
                b"HTTP/1.1 200 OK\n"
                b"Transfer-Encoding: chunked\n\n"
                + f"{len(chunk1):x}\n".encode("ascii")
                + chunk1
                + b"\n"
                + f"{len(chunk2):x}\n".encode("ascii")
                + chunk2
                + b"\n0\n\n"
            )
            await writer.drain()
            writer.close()

        port = await self._start_server(handle)
        client = TaiSeiaClient("127.0.0.1", 1, port=port, timeout=1.0)
        self.assertEqual(await client.fetch_all_states(), {0x04: 28})

    async def test_rejection_cases_raise_command_rejected(self) -> None:
        bad_checksum = bytearray(make_pdu(1, 0x00, 1, write=True))
        bad_checksum[-1] ^= 0xFF
        unsupported = _build_frame(bytes([1, 0xFF, 0x00, 0x00]))
        cases = [
            ("all_f", 200, _soap_reply("FFFFFFFFFFFF")),
            ("unsupported_service", 200, _soap_reply(unsupported.hex().upper())),
            ("bad_checksum", 200, _soap_reply(bytes(bad_checksum).hex().upper())),
            ("truncated_frame", 200, _soap_reply("0400080E")),
            ("length_mismatch", 200, _soap_reply("070008FFFF0F")),
            ("invalid_hex", 200, _soap_reply("ZZZZ")),
            ("missing_tag", 200, "<s:Envelope/>"),
            ("http_500", 500, "Internal Server Error"),
        ]

        for name, status_code, reply_text in cases:
            with self.subTest(case=name):
                body = reply_text.encode("utf-8")

                async def handle(
                    reader: asyncio.StreamReader,
                    writer: asyncio.StreamWriter,
                    code: int = status_code,
                    payload: bytes = body,
                ) -> None:
                    await self._read_http_request(reader)
                    writer.write(
                        f"HTTP/1.1 {code} TEST\n".encode("ascii")
                        + f"Content-Length: {len(payload)}\n\n".encode("ascii")
                        + payload
                    )
                    await writer.drain()
                    writer.close()

                port = await self._start_server(handle)
                client = TaiSeiaClient("127.0.0.1", 1, port=port, timeout=1.0)
                with self.assertRaises(TaiSeiaCommandRejected):
                    await client.write(0x00, 1)


if __name__ == "__main__":
    unittest.main()
