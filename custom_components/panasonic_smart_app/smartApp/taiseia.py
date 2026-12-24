"""Async TaiSEIA 101 (SAANET) client for Panasonic local Wi-Fi modules."""

import asyncio
import contextlib
from dataclasses import dataclass
import re

from .const import (
    LOCAL_CONTROL_PATH,
    LOCAL_DEVICE_XML_PATH,
    LOCAL_PORT,
    LOCAL_REQUEST_TIMEOUT,
    LOCAL_SOAP_SERVICE,
    TAISEIA_REG_ALL_STATES,
    TAISEIA_TYPE_REGISTER,
    TAISEIA_UNSUPPORTED_SERVICE,
)

_HTTP_STATUS_RE = re.compile(r"^HTTP/\d+\.\d+\s+(\d{3})")
_MAC_RE = re.compile(r"^[0-9A-Fa-f]{12}$")
_RET_SAANET_RE = re.compile(r"<RetSaanetValue>([^<]*)</RetSaanetValue>")
_SW_VER_RE = re.compile(r"SW_VER\s+([0-9.]+)", re.IGNORECASE)


class TaiSeiaCommandRejected(Exception):
    """Raised when a module replies with a refusal, unsupported service, or invalid frame."""


@dataclass(frozen=True)
class LocalDeviceEndpoint:
    """Identity metadata fetched from a module's /device.xml."""

    mac: str
    model_name: str
    firmware: str


def xor_checksum(data: bytes) -> int:
    """Return the XOR checksum across all bytes in data."""
    checksum = 0
    for byte in data:
        checksum ^= byte
    return checksum


def make_pdu(
    type_id: int,
    service: int,
    data: int = 0xFFFF,
    write: bool = False,
) -> bytes:
    """Build a 6-byte TaiSEIA PDU: [06, typeId, serviceId, dataHi, dataLo, xor]."""
    sid = (0x80 | (service & 0x7F)) if write else (service & 0x7F)
    body = bytes([6, type_id & 0xFF, sid, (data >> 8) & 0xFF, data & 0xFF])
    return body + bytes([xor_checksum(body)])


def status_key(service: int) -> str:
    """Format a TaiSEIA service id as the uppercase cloud CommandType key."""
    return f"0x{service:02X}"


def parse_all_states(resp: bytes) -> dict[int, int]:
    """Parse an ALL_STATES response payload of (serviceId, hi, lo) triples."""
    states: dict[int, int] = {}
    if len(resp) < 4:
        return states
    body = resp[3:-1]
    for index in range(0, len(body) - 2, 3):
        states[body[index]] = (body[index + 1] << 8) | body[index + 2]
    return states


def xml_tag(xml: str, tag: str) -> str:
    """Extract the trimmed text content of the first matching XML tag."""
    match = re.search(rf"<{re.escape(tag)}>([^<]*)</{re.escape(tag)}>", xml, re.IGNORECASE)
    return match.group(1).strip() if match else ""


def mac_from_udn(udn: str) -> str:
    """Extract the upper-case 12-hex MAC address from the tail of a UDN."""
    tail = udn.split("-")[-1] if udn else ""
    return tail.upper() if _MAC_RE.fullmatch(tail) else ""


def _find_header_end(buf: bytearray) -> tuple[int, int]:
    """Locate the earliest CRLFCRLF or bare LFLF header terminator."""
    crlf_pos = buf.find(b"\r\n\r\n")
    lf_pos = buf.find(b"\n\n")
    if crlf_pos != -1 and (lf_pos == -1 or crlf_pos < lf_pos):
        return crlf_pos, 4
    if lf_pos != -1:
        return lf_pos, 2
    return -1, 0


def _decode_chunked(data: bytes) -> bytes:
    """Decode HTTP chunked transfer encoding with CRLF or bare-LF line endings."""
    result = bytearray()
    pos = 0
    length = len(data)
    while pos < length:
        line_end = data.find(b"\n", pos)
        if line_end == -1:
            break
        size_line = data[pos:line_end].rstrip(b"\r").split(b";", 1)[0].strip()
        if not size_line:
            pos = line_end + 1
            continue
        try:
            chunk_size = int(size_line, 16)
        except ValueError as exc:
            raise TaiSeiaCommandRejected(f"Invalid chunk size: {size_line!r}") from exc
        pos = line_end + 1
        if chunk_size == 0:
            break
        result.extend(data[pos : pos + chunk_size])
        pos += chunk_size
        if pos < length and data[pos : pos + 2] == b"\r\n":
            pos += 2
        elif pos < length and data[pos : pos + 1] == b"\n":
            pos += 1
    return bytes(result)


class TaiSeiaClient:
    """Async TaiSEIA 101 client talking to a module's UPnP SetSaanet endpoint."""

    def __init__(
        self,
        host: str,
        type_id: int,
        port: int = LOCAL_PORT,
        timeout: float = LOCAL_REQUEST_TIMEOUT,
    ) -> None:
        self.host = host
        self.type_id = type_id
        self.port = port
        self.timeout = timeout

    async def _http_request(
        self,
        path: str,
        method: str,
        headers: dict[str, str],
        body: str | None = None,
    ) -> str:
        """Perform an HTTP/1.1 request tolerating bare-LF responses from modules."""
        return await asyncio.wait_for(
            self._do_http_request(path, method, headers, body),
            timeout=self.timeout,
        )

    async def _do_http_request(
        self,
        path: str,
        method: str,
        headers: dict[str, str],
        body: str | None = None,
    ) -> str:
        reader, writer = await asyncio.open_connection(self.host, self.port)
        try:
            request_lines = [
                f"{method} {path} HTTP/1.1",
                f"Host: {self.host}:{self.port}",
                "Connection: close",
            ]
            for name, value in headers.items():
                request_lines.append(f"{name}: {value}")
            payload = body.encode("utf-8") if body is not None else b""
            raw_request = ("\r\n".join(request_lines) + "\r\n\r\n").encode("utf-8") + payload
            writer.write(raw_request)
            await writer.drain()

            buf = bytearray()
            while True:
                header_end, sep_len = _find_header_end(buf)
                if header_end != -1:
                    break
                chunk = await reader.read(4096)
                if not chunk:
                    raise TaiSeiaCommandRejected(
                        f"Incomplete HTTP response from {self.host}{path}"
                    )
                buf.extend(chunk)

            header_raw = bytes(buf[:header_end])
            body_buf = bytearray(buf[header_end + sep_len :])
            header_lines = header_raw.replace(b"\r\n", b"\n").split(b"\n")

            if header_lines:
                status_line = header_lines[0].decode("ascii", errors="replace")
                status_match = _HTTP_STATUS_RE.match(status_line)
                if status_match and int(status_match.group(1)) >= 400:
                    raise TaiSeiaCommandRejected(
                        f"HTTP {status_match.group(1)} from {self.host}{path}"
                    )

            content_length: int | None = None
            is_chunked = False
            for line in header_lines[1:]:
                if b":" not in line:
                    continue
                name, value = line.split(b":", 1)
                lower_name = name.strip().lower()
                lower_value = value.strip().lower()
                if lower_name == b"content-length":
                    try:
                        content_length = int(lower_value)
                    except ValueError as exc:
                        raise TaiSeiaCommandRejected(
                            f"Invalid Content-Length from {self.host}{path}"
                        ) from exc
                elif lower_name == b"transfer-encoding" and b"chunked" in lower_value:
                    is_chunked = True

            if content_length is not None:
                remaining = content_length - len(body_buf)
                if remaining > 0:
                    try:
                        body_buf.extend(await reader.readexactly(remaining))
                    except asyncio.IncompleteReadError as exc:
                        body_buf.extend(exc.partial)
            else:
                body_buf.extend(await reader.read())

            raw_body = bytes(body_buf)
            if is_chunked:
                raw_body = _decode_chunked(raw_body)
            return raw_body.decode("utf-8", errors="replace")
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()

    async def set_saanet(self, frame: bytes) -> bytes:
        """Send one TaiSEIA PDU via SOAP SetSaanet and return the validated reply PDU."""
        hex_value = frame.hex().upper()
        body = (
            '<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            "<s:Body>"
            f'<u:SetSaanet xmlns:u="{LOCAL_SOAP_SERVICE}">'
            f"<NewSaanetValue>{hex_value}</NewSaanetValue>"
            "</u:SetSaanet></s:Body></s:Envelope>"
        )
        headers = {
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPACTION": f'"{LOCAL_SOAP_SERVICE}#SetSaanet"',
            "Content-Length": str(len(body.encode("utf-8"))),
        }
        text = await self._http_request(LOCAL_CONTROL_PATH, "POST", headers, body)
        match = _RET_SAANET_RE.search(text)
        if match is None:
            raise TaiSeiaCommandRejected(
                f"No RetSaanetValue in response from {self.host}"
            )

        ret = match.group(1).strip()
        if ret.upper() == "FFFFFFFFFFFF":
            raise TaiSeiaCommandRejected(
                f"Command rejected by {self.host}: {hex_value}"
            )

        try:
            raw = bytes.fromhex(ret)
        except ValueError as exc:
            raise TaiSeiaCommandRejected(
                f"Invalid TaiSEIA hex response from {self.host}: {ret}"
            ) from exc

        if (
            len(raw) < 6
            or raw[0] != len(raw)
            or xor_checksum(raw[:-1]) != raw[-1]
        ):
            raise TaiSeiaCommandRejected(
                f"Invalid TaiSEIA response from {self.host}: {ret}"
            )

        if (raw[2] & 0x7F) == TAISEIA_UNSUPPORTED_SERVICE:
            raise TaiSeiaCommandRejected(
                f"Service not supported by {self.host}: {ret}"
            )

        return raw

    async def fetch_all_states(self) -> dict[int, int]:
        """Read all reported services in a single ALL_STATES request."""
        resp = await self.set_saanet(
            make_pdu(TAISEIA_TYPE_REGISTER, TAISEIA_REG_ALL_STATES)
        )
        return parse_all_states(resp)

    async def write(self, service: int, value: int) -> None:
        """Write a 16-bit value to a TaiSEIA service register."""
        await self.set_saanet(
            make_pdu(self.type_id, service & 0x7F, value & 0xFFFF, write=True)
        )

    async def fetch_device_endpoint(self) -> LocalDeviceEndpoint:
        """Fetch /device.xml to obtain the module MAC, model name, and firmware."""
        xml = await self._http_request(LOCAL_DEVICE_XML_PATH, "GET", {})
        fw_match = _SW_VER_RE.search(xml_tag(xml, "modelDescription"))
        return LocalDeviceEndpoint(
            mac=mac_from_udn(xml_tag(xml, "UDN")),
            model_name=xml_tag(xml, "modelName"),
            firmware=fw_match.group(1) if fw_match else "",
        )
