"""Adds config flow for Panasonic Smart App"""
from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import callback
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import (
    DOMAIN,
    CONF_LOCAL_CONTROL,
    CONF_LOCAL_DEVICES,
    CONF_PROXY,
    CONF_UPDATE_INTERVAL,
    DEFAULT_LOCAL_CONTROL,
    DEFAULT_UPDATE_INTERVAL,
)
from .smartApp import SmartApp
from .smartApp.exceptions import PanasonicExceedRateLimit
from .smartApp.local_discovery import format_local_devices, parse_local_devices


class SmartAppFlowHandler(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION = 1
    CONNECTION_CLASS = config_entries.CONN_CLASS_CLOUD_POLL

    def __init__(self) -> None:
        self._errors: dict[str, str] = {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowHandler:
        """Return the options flow."""
        return OptionsFlowHandler()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        self._errors = {}

        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")

        if user_input is not None:
            try:
                parsed_local_devices = parse_local_devices(
                    user_input.get(CONF_LOCAL_DEVICES, "")
                )
            except ValueError:
                self._errors[CONF_LOCAL_DEVICES] = "invalid_local_devices"
                return await self._show_config_form(user_input)

            username = user_input[CONF_USERNAME]
            password = user_input[CONF_PASSWORD]
            proxy = user_input.get(CONF_PROXY, '')
            session = async_get_clientsession(self.hass)
            client = SmartApp(
                session=session,
                account=username,
                password=password,
                proxy=proxy,
                local_control=False,
            )

            try:
                await self._test_credentials(client)
                entry_data = {**user_input, CONF_LOCAL_DEVICES: parsed_local_devices}
                return self.async_create_entry(title=username, data=entry_data)
            except PanasonicExceedRateLimit:
                self._errors["base"] = "rate_limit"
            except:
                self._errors["base"] = "auth"

        return await self._show_config_form(user_input)

    async def _show_config_form(
        self, _user_input: dict[str, Any] | None
    ) -> dict[str, Any]:
        """ Show the configuration form. """
        user_input = _user_input or {}
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME): str,
                    vol.Required(CONF_PASSWORD): str,
                    vol.Optional(CONF_PROXY, default=user_input.get(CONF_PROXY, '')): str,
                    vol.Optional(
                        CONF_UPDATE_INTERVAL,
                        default=user_input.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL),
                    ): int,
                    vol.Optional(
                        CONF_LOCAL_CONTROL,
                        default=user_input.get(CONF_LOCAL_CONTROL, DEFAULT_LOCAL_CONTROL),
                    ): bool,
                    vol.Optional(
                        CONF_LOCAL_DEVICES,
                        default=format_local_devices(user_input.get(CONF_LOCAL_DEVICES, "")),
                    ): str,
                }
            ),
            errors=self._errors,
        )

    async def _test_credentials(self, client) -> True:
        await client.login()
        return True

class OptionsFlowHandler(config_entries.OptionsFlow):
    async def async_step_init(
            self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Manage the options."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                parsed_local_devices = parse_local_devices(
                    user_input.get(CONF_LOCAL_DEVICES, "")
                )
            except ValueError:
                errors[CONF_LOCAL_DEVICES] = "invalid_local_devices"
            else:
                username = self.config_entry.data.get(CONF_USERNAME)
                entry_options = {**user_input, CONF_LOCAL_DEVICES: parsed_local_devices}
                return self.async_create_entry(title=username, data=entry_options)

        current = user_input if user_input is not None else self.config_entry.options
        default_proxy = current.get(CONF_PROXY, self.config_entry.options.get(CONF_PROXY, ''))
        default_update_interval = current.get(
            CONF_UPDATE_INTERVAL,
            self.config_entry.options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL),
        )
        default_local_control = current.get(
            CONF_LOCAL_CONTROL,
            self.config_entry.data.get(CONF_LOCAL_CONTROL, DEFAULT_LOCAL_CONTROL),
        )
        default_local_devices = format_local_devices(
            current.get(
                CONF_LOCAL_DEVICES,
                self.config_entry.data.get(CONF_LOCAL_DEVICES, {}),
            )
        )

        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_PROXY, default=default_proxy): str,
                    vol.Optional(CONF_UPDATE_INTERVAL, default=default_update_interval): int,
                    vol.Optional(CONF_LOCAL_CONTROL, default=default_local_control): bool,
                    vol.Optional(CONF_LOCAL_DEVICES, default=default_local_devices): str,
                }
            ),
            errors=errors,
        )
