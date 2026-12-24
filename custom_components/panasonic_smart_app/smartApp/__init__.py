""" Panasonic Smart App API """
import json
import os
from typing import Literal
from datetime import datetime
from collections import defaultdict
from http import HTTPStatus
import asyncio
import logging
import time

from .exceptions import (
    PanasonicRefreshTokenNotFound,
    PanasonicTokenExpired,
    PanasonicInvalidRefreshToken,
    PanasonicLoginFailed,
    PanasonicDeviceOffline,
    PanasonicExceedRateLimit,
    PanasonicIncompleteUpdate,
)
from .const import (
    APP_TOKEN,
    USER_AGENT,
    SECONDS_BETWEEN_REQUEST,
    REQUEST_TIMEOUT,
    EXCEPTION_DEVICE_OFFLINE,
    EXCEPTION_DEVICE_NOT_RESPONDING,
    EXCEPTION_INVALID_REFRESH_TOKEN,
    EXCEPTION_DEVICE_JP_INFO,
    EXCEPTION_DEVICE_JP_FAILED,
    DEHUMIDIFIER_COMMANDTYPES_PARAMETERS_XLATE_LOOKUP,
    LOCAL_REDISCOVER_COOLDOWN,
    LOCAL_REDISCOVER_INTERVAL,
    LOCAL_SUPPORTED_DEVICE_TYPES,
    TAISEIA_INVALID_VALUE,
)
from .local_discovery import (
    is_local_port_open,
    match_device_for_endpoint,
    normalize_gwid_key,
    parse_gw_ip,
    parse_local_devices,
    ssdp_search,
)
from .taiseia import (
    TaiSeiaClient,
    TaiSeiaCommandRejected,
    status_key,
)
from .utils import chunks
from . import urls

_LOGGER = logging.getLogger(__name__)


def tryApiStatus(func, failure_result=dict):
    async def wrapper_call(*args, **kwargs):
        # Remember which credentials this call went out with, so that a stale
        # response can tell whether somebody else has already renewed them
        auth_generation = args[0]._auth_generation
        try:
            return await func(*args, **kwargs)
        except PanasonicTokenExpired:
            await args[0].recover_auth(auth_generation, refresh=True)
            return await func(*args, **kwargs)
        except (PanasonicInvalidRefreshToken, PanasonicLoginFailed):
            await args[0].recover_auth(auth_generation, refresh=False)
            return await func(*args, **kwargs)
        except PanasonicExceedRateLimit:
            """ Fallback to use overview API """
            raise PanasonicExceedRateLimit
        except (
            PanasonicDeviceOffline,
            Exception,
        ) as exception:
            _LOGGER.warning(exception)
            return failure_result()

    return wrapper_call


def tryApiReport(func):
    """ Like tryApiStatus, but a failed call returns None instead of {}, so that
    "the report call failed" can be told apart from "the report is empty" """
    return tryApiStatus(func, failure_result=lambda: None)


def delay(func):
    async def wrapper_call(*args, **kwargs):
        results = await asyncio.gather(
            *[func(*args, **kwargs), asyncio.sleep(SECONDS_BETWEEN_REQUEST)]
        )
        return results[0]

    return wrapper_call


class SmartApp(object):
    def __init__(
        self,
        session,
        account,
        password,
        proxy=None,
        local_control: bool = True,
        local_devices: dict[str, str] | str | None = None,
    ):
        self.account = account
        self.password = password
        self._proxy = proxy
        self._session = session
        self._devices = []
        self._commands = []
        self.last_request_id = 0
        self._first_update_done = False
        # Bumped every time refresh / login has renewed the tokens
        self._auth_generation = 0
        self._auth_recovery = None
        self._local_control = bool(local_control)
        self._local_devices_override = parse_local_devices(local_devices)
        self._local_clients: dict[str, TaiSeiaClient] = {}
        self._last_local_discovery_at: float | None = None
        self._local_rediscover_needed = False

    def _is_local_supported_device(self, device: dict) -> bool:
        try:
            return int(device.get("DeviceType")) in LOCAL_SUPPORTED_DEVICE_TYPES
        except (TypeError, ValueError):
            return False

    def _should_run_ssdp(self) -> bool:
        if not self._local_control:
            return False
        if self._last_local_discovery_at is None:
            return True
        elapsed = time.monotonic() - self._last_local_discovery_at
        if self._local_rediscover_needed and elapsed >= LOCAL_REDISCOVER_COOLDOWN:
            return True
        return elapsed >= LOCAL_REDISCOVER_INTERVAL

    def _apply_manual_local_clients(
        self, devices: list[dict]
    ) -> dict[str, TaiSeiaClient]:
        clients: dict[str, TaiSeiaClient] = {}
        for device in devices:
            if not self._is_local_supported_device(device):
                continue
            key = normalize_gwid_key(device.get("GWID", ""))
            host = self._local_devices_override.get(key) if key else None
            if host:
                clients[key] = TaiSeiaClient(host, int(device["DeviceType"]))
        return clients

    async def _update_local_clients(
        self, devices: list[dict], ssdp_hosts: set[str] | None
    ) -> None:
        if not self._local_control:
            self._local_clients.clear()
            return

        devices_by_key: dict[str, dict] = {}
        for device in devices:
            if not self._is_local_supported_device(device):
                continue
            key = normalize_gwid_key(device.get("GWID", ""))
            if key:
                devices_by_key[key] = device

        if ssdp_hosts is None:
            clients = {
                key: client
                for key, client in self._local_clients.items()
                if key in devices_by_key
            }
            clients.update(self._apply_manual_local_clients(devices))
            self._local_clients = clients
            return

        self._last_local_discovery_at = time.monotonic()
        self._local_rediscover_needed = False

        clients = self._apply_manual_local_clients(devices)
        override_hosts = {client.host for client in clients.values()}
        candidate_hosts = sorted(ssdp_hosts - override_hosts)

        async def probe_host(host: str) -> None:
            try:
                endpoint = await TaiSeiaClient(host, 0).fetch_device_endpoint()
            except Exception as exception:
                _LOGGER.debug("Local probe failed for %s: %s", host, exception)
                return
            matched = match_device_for_endpoint(endpoint, devices_by_key)
            if matched is None:
                return
            key, device = matched
            if key not in clients:
                clients[key] = TaiSeiaClient(host, int(device["DeviceType"]))

        if candidate_hosts:
            await asyncio.gather(*(probe_host(host) for host in candidate_hosts))

        unmatched = [
            (key, device)
            for key, device in devices_by_key.items()
            if key not in clients
        ]
        for key, device in unmatched:
            try:
                ip = await self.get_gw_ip(device.get("GWID", ""))
            except PanasonicExceedRateLimit:
                _LOGGER.debug(
                    "UserGetGWIP hit rate limit; skipping remaining local IP lookups."
                )
                break
            if ip and await is_local_port_open(ip):
                clients[key] = TaiSeiaClient(ip, int(device["DeviceType"]))

        self._local_clients = clients

    def _get_local_client(self, device: dict) -> TaiSeiaClient | None:
        if not self._local_control or not self._is_local_supported_device(device):
            return None
        key = normalize_gwid_key(device.get("GWID", ""))
        return self._local_clients.get(key) if key else None

    def _handle_local_failure(
        self, device: dict, error: Exception, context: str
    ) -> None:
        if isinstance(error, TaiSeiaCommandRejected):
            _LOGGER.debug(
                "Local %s refused for '%s' (%s); falling back to cloud.",
                context,
                device.get("NickName"),
                error,
            )
            return
        _LOGGER.debug(
            "Local %s failed for '%s' (%s); falling back to cloud.",
            context,
            device.get("NickName"),
            error,
        )
        key = normalize_gwid_key(device.get("GWID", ""))
        if key and self._local_clients.pop(key, None) is not None:
            self._local_rediscover_needed = True

    async def _fetch_device_info_local(
        self, device: dict, options: list[str], client: TaiSeiaClient
    ) -> dict[str, str]:
        states = await client.fetch_all_states()
        info: dict[str, str] = {}
        for option in options:
            service = int(option, 16)
            value = states.get(service)
            if value is not None and value != TAISEIA_INVALID_VALUE:
                info[status_key(service)] = str(value)
        if options and not info:
            raise TaiSeiaCommandRejected(
                f"None of the requested services ({', '.join(options)}) were reported locally."
            )
        return info

    async def recover_auth(self, seen_generation, refresh):
        """ Renew the tokens once for any number of concurrent callers.

        get_device_with_info() fires several requests at the same time, so an
        expired token makes all of them fail together. Only the first one runs
        refresh / login (the others wait for that same attempt, and share its
        result); a caller whose request went out before the tokens were
        renewed just retries with the new ones. """
        if self._auth_generation != seen_generation:
            return
        if self._auth_recovery is None:
            task = asyncio.ensure_future(self._recover_auth(refresh))
            # Nobody may be left waiting for it: don't warn about an unread error
            task.add_done_callback(lambda t: t.cancelled() or t.exception())
            self._auth_recovery = task
        # Shielded, so one waiter being cancelled doesn't cancel it for the rest
        await asyncio.shield(self._auth_recovery)

    async def _recover_auth(self, refresh):
        try:
            if refresh:
                try:
                    await self.refresh_token()
                except (
                    PanasonicRefreshTokenNotFound,
                    PanasonicTokenExpired,
                    PanasonicInvalidRefreshToken,
                    PanasonicLoginFailed,
                ) as exception:
                    _LOGGER.info(f"Refresh token failed ({exception!r}), trying login")
                    await self.login()
            else:
                await self.login()
            self._auth_generation += 1
        finally:
            self._auth_recovery = None

    async def login(self):
        _LOGGER.info("Attemping to login...")
        data = {"MemId": self.account, "PW": self.password, "AppToken": APP_TOKEN}
        response = await self.request(
            method="POST", headers={}, endpoint=urls.login(), data=data, log=False
        )

        self._refresh_token = response["RefreshToken"]
        self._cp_token = response["CPToken"]

    async def refresh_token(self):
        _LOGGER.info("Attemping to refresh token...")
        if self._refresh_token is None:
            raise PanasonicRefreshTokenNotFound

        data = {"RefreshToken": self._refresh_token}
        response = await self.request(
            method="POST", headers={}, endpoint=urls.refresh_token(), data=data
        )

        self._refresh_token = response["RefreshToken"]
        self._cp_token = response["CPToken"]

    @tryApiStatus
    async def get_devices(self):
        headers = {"cptoken": self._cp_token}
        response = await self.request(
            method="GET", headers=headers, endpoint=urls.get_devices()
        )

        self._devices = response["GwList"]
        self._commands = response["CommandList"]

        try:
            # walk through 'CommandList' as an actual list so we can change the contents in-place
            for ci in range(0, len(self._commands)):
                if self._commands[ci]["JSON"][0]["DeviceType"] == 4: #DEVICE_TYPE_DEHUMIDIFIER:
                    # walk through ...['list'] as an actual list so we can change the contents in-place
                    for li in range(0, len(self._commands[ci]["JSON"][0]["list"])):
                        ctype = self._commands[ci]["JSON"][0]["list"][li]["CommandType"]
                        cname = self._commands[ci]["JSON"][0]["list"][li]["CommandName"] # pre-translation name

                        # find the entry in the translation lookup table that matches the 'CommandType'
                        xlate_lookup = next(filter(lambda x: x["type"] == ctype.lower(), DEHUMIDIFIER_COMMANDTYPES_PARAMETERS_XLATE_LOOKUP), None)

                        if (xlate_lookup is not None):
                            # overwrite 'CommandName' with the translation we were able to find
                            self._commands[ci]["JSON"][0]["list"][li]["CommandName"] = xlate_lookup["name"]
                            _LOGGER.debug(f"Translating: type:'{ctype}' name:'{cname}' => '{xlate_lookup['name']}'")

                            # walk through ...['Parameters'] as an actual list so we can change the contents in-place
                            for pi in range(0, len(self._commands[ci]["JSON"][0]["list"][li]["Parameters"])):
                                pvalue = self._commands[ci]["JSON"][0]["list"][li]["Parameters"][pi][0] # pre-translation name for the parameter value
                                penum = self._commands[ci]["JSON"][0]["list"][li]["Parameters"][pi][1]

                                # find the entry in the translation lookup table entry that matched with the 'CommandType' and  'Parameter' enum
                                param_xlate_lookup = next(filter(lambda x: x[1] == penum, xlate_lookup["parameters"]), None)

                                if (param_xlate_lookup is None):
                                    param_xlate_lookup = next(filter(lambda x: x[1] == pvalue, xlate_lookup["parameters"]), None)

                                if (param_xlate_lookup is not None):
                                    # overwrite the name of the parameter value with the translation we were able to find
                                    self._commands[ci]["JSON"][0]["list"][li]["Parameters"][pi][0] = param_xlate_lookup[0]
                                    _LOGGER.debug(f"Translating: parameter:['{pvalue}', '{penum}'] => ['{self._commands[ci]["JSON"][0]["list"][li]["Parameters"][pi][0]}', '{self._commands[ci]["JSON"][0]["list"][li]["Parameters"][pi][1]}']")

            _LOGGER.debug(f"After translating: self._commands={self._commands}")
        except Exception as e:
            _LOGGER.error(f"While trying to translate command and parameter values: {e}")

        return self._devices

    def get_commands(self):

        built_in_commands = []
        try:
            current_dir = os.path.dirname(__file__)
            file_path = os.path.join(current_dir, "..", "commands", "command_list.json")
            with open(file_path, "r", encoding="utf-8") as file:
                built_in_commands = json.load(file).get("CommandList", [])
        except Exception as e:
            _LOGGER.warning(f"Failed to load local commands: {e}")

        existing_model_types = {cmd.get("ModelType") for cmd in self._commands}
        filtered_built_in_commands = [
            cmd for cmd in built_in_commands
            if cmd.get("ModelType") not in existing_model_types
        ]

        return self._commands + filtered_built_in_commands

    @tryApiStatus
    async def get_device_info(
        self, deviceId=None, gwid=None, options=["0x00", "0x01", "0x03", "0x04"]
    ):
        headers = {
          "cptoken": self._cp_token,
          "auth": deviceId,
          "gwid": gwid
        }
        commands = {"CommandTypes": [], "DeviceID": 1}
        for option in options:
            commands["CommandTypes"].append({"CommandType": option})

        response = await self.request(
            method="POST",
            headers=headers,
            endpoint=urls.get_device_info(),
            data=[commands],
        )
        result = {}
        device = response.get("devices")[0]
        for info in device.get("Info"):
            command = info.get("CommandType")
            status = info.get("status")
            result[command] = status
        return result

    async def get_overview(self):
        headers = {"cptoken": self._cp_token}
        response = await self.request(
            method="GET",
            headers=headers,
            endpoint=urls.get_device_overview(),
        )

        result = defaultdict(dict)
        for device in response.get("GwList"):
            for info in device.get("List"):
                command = info.get("CommandType")
                status = info.get("Status")
                result[device.get("GWID")][command] = status
        return result

    async def get_device_with_info(self, status_code_mapping: dict):
        # Call APIs concurrently
        get_device_task = asyncio.create_task(self.get_devices())
        get_energy_report_task = asyncio.create_task(self.get_energy_report())
        get_co2_report_task = asyncio.create_task(self.get_co2_report())
        get_ref_open_door_report_task = asyncio.create_task(self.get_ref_open_door_report())
        ssdp_task = (
            asyncio.create_task(ssdp_search()) if self._should_run_ssdp() else None
        )

        devices = await get_device_task or []
        energy_report = await get_energy_report_task
        co2_report = await get_co2_report_task
        ref_open_door_report = await get_ref_open_door_report_task
        ssdp_hosts = await ssdp_task if ssdp_task is not None else None

        failed_reports = [
            name
            for name, report in (
                ("energy", energy_report),
                ("co2", co2_report),
                ("ref_open_door", ref_open_door_report),
            )
            if report is None
        ]
        if failed_reports and not self._first_update_done:
            # sensor.py only creates the energy / CO2 / open-door sensors if the
            # first update has data for them and never looks again, so let HA
            # retry the setup instead of silently losing those sensors.
            raise PanasonicIncompleteUpdate(
                f"Report API failed during the first update ({', '.join(failed_reports)}), will retry setup"
            )
        await self._update_local_clients(devices, ssdp_hosts)
        energy_report = energy_report or {}
        co2_report = co2_report or {}
        ref_open_door_report = ref_open_door_report or {}

        # The overview API answers for the whole account, so it is fetched once
        # per update and shared by every device that needs the fallback.
        overview = {"data": None, "failed": False, "refetches_left": 3}

        async def fetch_overview():
            try:
                overview["data"] = await self.get_overview() or {}
            except Exception as exception:
                # Includes a second PanasonicExceedRateLimit: keep what we have
                _LOGGER.warning(f"Overview API unavailable: {exception!r}")
                overview["failed"] = True

        async def get_device_overview(gwid: str):
            if overview["data"] is None and not overview["failed"]:
                await fetch_overview()
            device_overview = (overview["data"] or {}).get(gwid, {})
            while (
                device_overview
                and "" in list(dict(device_overview).values())
                and overview["refetches_left"] > 0
                and not overview["failed"]
            ):
                """ Retry if API return empty status for current device """
                overview["refetches_left"] -= 1
                await fetch_overview()
                device_overview = (overview["data"] or {}).get(gwid, {})
            return device_overview

        rate_limited = False
        for device in devices:
            device_type = int(device.get("DeviceType"))
            gwid = device.get("GWID")

            device["energy"] = energy_report.get(gwid)
            device["co2"] = co2_report.get(gwid)
            device["ref_open_door"] = ref_open_door_report.get(gwid)
            # Every device gets a status dict, so one failing device
            # can never leave the others without the key
            device["status"] = {}

            if device_type in status_code_mapping.keys():
                status_codes = status_code_mapping[device_type]
                local_client = self._get_local_client(device)
                if local_client is not None:
                    try:
                        info = await self._fetch_device_info_local(
                            device, status_codes, local_client
                        )
                        device["status"].update(info)
                        continue
                    except Exception as exception:
                        self._handle_local_failure(
                            device, exception, "get_device_info"
                        )
                try:
                    if rate_limited:
                        raise PanasonicExceedRateLimit
                    info = await self.get_device_info(device.get("Auth"), gwid, status_codes)
                    device["status"].update(info or {})
                except PanasonicExceedRateLimit:
                    if not rate_limited:
                        _LOGGER.warning(
                            "超量使用 API，功能將受限制，詳見 https://github.com/osk2/panasonic_smart_app/discussions/31"
                        )
                    rate_limited = True
                    device_overview = await get_device_overview(gwid)
                    _LOGGER.debug(
                        f"[{device.get('NickName')}] overview: {device_overview}"
                    )
                    device["status"].update(device_overview)

        if overview["failed"] and not self._first_update_done:
            raise PanasonicIncompleteUpdate(
                "Overview API failed during the first update, will retry setup"
            )
        self._first_update_done = True
        return devices

    @tryApiReport
    async def get_energy_report(self) -> dict[str, float]:
        headers = {"cptoken": self._cp_token}
        payload = {
            "name": "Power",
            "from": datetime.today().replace(day=1).strftime("%Y/%m/%d"),
            "unit": "day",
            "max_num": 31,
        }
        response = await self.request(
            method="POST",
            headers=headers,
            endpoint=urls.get_info(),
            data=payload,
        )
        result = {}
        for device in response.get("GwList") or []:
            try:
                result[device.get("GwID")] = float(device.get("Total_kwh"))
            except (TypeError, ValueError):
                _LOGGER.info(f"No energy data available for {device.get('GwID')}")
        return result

    @tryApiReport
    async def get_co2_report(self) -> dict[str, float]:
        """Get CO2 report for current month"""
        headers = {"cptoken": self._cp_token}
        payload = {
            "name": "CO2",
            "from": datetime.today().replace(day=1).strftime("%Y/%m/%d"),
            "unit": "day",
            "max_num": 31,
        }
        response = await self.request(
            method="POST",
            headers=headers,
            endpoint=urls.get_info(),
            data=payload,
        )

        try:
            gw_list = response["GwList"]
        except KeyError:
            _LOGGER.info("No CO2 data available")
            return {}

        result = {}
        for index, device in enumerate(gw_list):
            try:
                gw_id = device["GwID"]
            except KeyError:
                _LOGGER.info(f"No CO2 data available for device {index}")
                continue

            try:
                co2 = float(device["Total_kg"])
            except KeyError:
                _LOGGER.info(f"No CO2 data available for device {index}")
                continue
            except ValueError:
                _LOGGER.warning(
                    f"Invalid CO2 data {device['Total_kg']} for device {index}"
                )
                continue

            result[gw_id] = co2

        return result

    @tryApiReport
    async def get_ref_open_door_report(self) -> dict[str, int]:
        """Get refrigerator open door report for current month"""

        # TODO: Response from "Other" may contain reports other than
        #       Ref_OpenDoor_Total. Make it more generic to handle
        #       other reports when we know what they are.

        headers = {"cptoken": self._cp_token}
        payload = {
            "name": "Other",
            "from": datetime.today().replace(day=1).strftime("%Y/%m/%d"),
            "unit": "day",
            "max_num": 31,
        }
        response = await self.request(
            method="POST",
            headers=headers,
            endpoint=urls.get_info(),
            data=payload,
        )

        try:
            gw_list = response["GwList"]
        except KeyError:
            _LOGGER.info("No refrigerator open door data available")
            return {}

        report = {}
        for index, device in enumerate(gw_list):
            try:
                gw_id = device["GwID"]
            except KeyError:
                _LOGGER.info(
                    f"No refrigerator open door data available for device {index}"
                )
                continue

            try:
                open_door = int(device["Ref_OpenDoor_Total"])
            except KeyError:
                _LOGGER.info(
                    f"No refrigerator open door data available for device {index}"
                )
                continue
            except ValueError:
                _LOGGER.warning(
                    "Invalid refrigerator open door data "
                    f"{device['Ref_OpenDoor_Total']} for device {index}"
                )
                continue

            report[gw_id] = open_door

        return report

    @tryApiReport
    async def get_gw_ip(self, gwid: str) -> str | None:
        """Query EMS for a device's last-known LAN IPv4 address."""
        if not gwid:
            return None

        headers = {"cptoken": self._cp_token}
        response = await self.request(
            method="POST",
            headers=headers,
            endpoint=urls.get_gw_ip(),
            data={"GWID": gwid},
            expect_json=False,
        )
        if not isinstance(response, str):
            return None

        ip = parse_gw_ip(response)
        if ip is None and response.strip():
            _LOGGER.debug(
                "UserGetGWIP returned unexpected payload for %s: %r",
                gwid,
                response[:200],
            )
        return ip

    @tryApiStatus
    async def set_command(self, auth=None, command=0, value=0, deviceId=1):
        if deviceId == 1:
            device = next(
                (item for item in self._devices if item.get("Auth") == auth),
                None,
            )
            local_client = (
                self._get_local_client(device) if device is not None else None
            )
            if local_client is not None:
                try:
                    raw_command = (
                        int(command, 0) if isinstance(command, str) else int(command)
                    )
                    service = raw_command & 0x7F
                    numeric_value = int(value)
                except (TypeError, ValueError):
                    self._handle_local_failure(
                        device,
                        TaiSeiaCommandRejected(
                            f"Command '{command}'='{value}' is not a numeric local command."
                        ),
                        f"set_command '{command}'",
                    )
                else:
                    try:
                        await local_client.write(service, numeric_value)
                        return True
                    except Exception as exception:
                        self._handle_local_failure(
                            device, exception, f"set_command '{command}'"
                        )

        headers = {"cptoken": self._cp_token, "auth": auth}
        payload = {"DeviceID": deviceId, "CommandType": command, "Value": value}

        await self.request(
            method="GET", headers=headers, endpoint=urls.set_command(), params=payload
        )
        return True

    @delay
    async def request(
        self,
        method: Literal["GET", "POST"],
        headers,
        endpoint: str,
        params=None,
        data=None,
        log=True,
        expect_json: bool = True,
    ):
        """Shared request method"""

        resp = None
        request_id = self.last_request_id + 1
        self.last_request_id = request_id
        headers["user-agent"] = USER_AGENT
        if log:
            _LOGGER.debug(
                f"Making #{request_id} request to {endpoint} with headers {headers} and data {data}, proxy: {self._proxy}"
            )
        try:
            response = await self._session.request(
                method,
                url=endpoint,
                json=data,
                params=params,
                headers=headers,
                timeout=REQUEST_TIMEOUT,
                proxy=self._proxy,
            )
        except:
            auth = headers.get("auth", None)
            if auth:
                device = list(
                    filter(lambda device: device["Auth"] == auth, self._devices)
                )
                raise PanasonicDeviceOffline(
                    f"無法連線至\"{device[0]['NickName']}\"，將於下輪更新時重試"
                )
            else:
                raise PanasonicDeviceOffline(f"無法連線至裝置，將於下輪更新時重試")

        if response.status == HTTPStatus.OK:
            if not expect_json:
                resp = await response.text()
                if log:
                    _LOGGER.debug(
                        "Succeed to access #%d API. Returned" " %d: %s",
                        request_id,
                        response.status,
                        resp,
                    )
            else:
                try:
                    resp = await response.json()
                    if log:
                        _LOGGER.debug(
                            "Succeed to access #%d API. Returned" " %d: %s",
                            request_id,
                            response.status,
                            await response.text(),
                        )
                except:
                    resp = {}
        elif response.status == HTTPStatus.EXPECTATION_FAILED:
            resp = {}
            try:
                resp = await response.json()
            except:
                """ Invalid CPToken or something else """
                raise PanasonicLoginFailed

            offline_exceptions = [
              EXCEPTION_DEVICE_OFFLINE,
              EXCEPTION_DEVICE_NOT_RESPONDING,
              EXCEPTION_DEVICE_JP_INFO,
              EXCEPTION_DEVICE_JP_FAILED,
            ]
            if resp.get("StateMsg") in offline_exceptions:
                auth = headers.get("auth", None)
                if auth:
                    device = list(
                        filter(lambda device: device["Auth"] == auth, self._devices)
                    )
                    raise PanasonicDeviceOffline(
                        f"無法連線至\"{device[0]['NickName']}\"，將於下輪更新時重試"
                    )
                else:
                    raise PanasonicDeviceOffline(f"無法連線至裝置，將於下輪更新時重試")

            elif resp.get("StateMsg") == EXCEPTION_INVALID_REFRESH_TOKEN:
                raise PanasonicTokenExpired
            else:
                _LOGGER.error(
                    "Failed to access #%d API. Returned" " %d: %s",
                    request_id,
                    response.status,
                    await response.text(),
                )
                raise PanasonicLoginFailed

        elif response.status == HTTPStatus.TOO_MANY_REQUESTS:
            raise PanasonicExceedRateLimit
        else:
            _LOGGER.error(
                "Failed to access #%d API. Returned" " %d: %s",
                request_id,
                response.status,
                await response.text(),
            )

        return resp
