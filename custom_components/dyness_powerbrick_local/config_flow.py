"""Config and options flow for Dyness PowerBrick Local."""

from __future__ import annotations

import socket
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_CLOUD_ALLOW_TOPIC_PREFIXES,
    CONF_CLOUD_FILTER_MODE,
    CONF_LISTEN_HOST,
    CONF_LISTEN_PORT,
    CONF_NOMINAL_PACK_VOLTAGE,
    CONF_PROXY_MODE,
    CONF_STRICT_CHECKSUM,
    CONF_UPSTREAM_HOSTS,
    CONF_UPSTREAM_PORT,
    DEFAULT_CLOUD_ALLOW_TOPIC_PREFIXES,
    DEFAULT_CLOUD_FILTER_MODE,
    DEFAULT_LISTEN_HOST,
    DEFAULT_LISTEN_PORT,
    DEFAULT_NOMINAL_PACK_VOLTAGE,
    DEFAULT_PROXY_MODE,
    DEFAULT_STRICT_CHECKSUM,
    DEFAULT_UPSTREAM_HOSTS,
    DEFAULT_UPSTREAM_PORT,
    DOMAIN,
    FILTER_MODE_ALLOWLIST,
    FILTER_MODE_LOG,
    PROXY_MODE_OFFLINE,
    PROXY_MODE_TEE,
)


def _is_port_available(host: str, port: int) -> bool:
    """Check whether host:port can be bound cleanly."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError:
            return False
    return True


def _build_schema(defaults: dict[str, Any], *, include_bind: bool) -> vol.Schema:
    fields: dict[Any, Any] = {}
    if include_bind:
        fields[
            vol.Required(
                CONF_LISTEN_HOST,
                default=defaults.get(CONF_LISTEN_HOST, DEFAULT_LISTEN_HOST),
            )
        ] = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))
        fields[
            vol.Required(
                CONF_LISTEN_PORT,
                default=defaults.get(CONF_LISTEN_PORT, DEFAULT_LISTEN_PORT),
            )
        ] = NumberSelector(
            NumberSelectorConfig(min=1, max=65535, step=1, mode=NumberSelectorMode.BOX)
        )

    fields[
        vol.Required(
            CONF_PROXY_MODE,
            default=defaults.get(CONF_PROXY_MODE, DEFAULT_PROXY_MODE),
        )
    ] = SelectSelector(
        SelectSelectorConfig(
            options=[PROXY_MODE_TEE, PROXY_MODE_OFFLINE],
            mode=SelectSelectorMode.DROPDOWN,
            translation_key="proxy_mode",
        )
    )
    fields[
        vol.Required(
            CONF_CLOUD_FILTER_MODE,
            default=defaults.get(CONF_CLOUD_FILTER_MODE, DEFAULT_CLOUD_FILTER_MODE),
        )
    ] = SelectSelector(
        SelectSelectorConfig(
            options=[FILTER_MODE_LOG, FILTER_MODE_ALLOWLIST],
            mode=SelectSelectorMode.DROPDOWN,
            translation_key="cloud_filter_mode",
        )
    )
    fields[
        vol.Optional(
            CONF_CLOUD_ALLOW_TOPIC_PREFIXES,
            default=defaults.get(
                CONF_CLOUD_ALLOW_TOPIC_PREFIXES, DEFAULT_CLOUD_ALLOW_TOPIC_PREFIXES
            ),
        )
    ] = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))
    fields[
        vol.Optional(
            CONF_UPSTREAM_HOSTS,
            default=defaults.get(CONF_UPSTREAM_HOSTS, DEFAULT_UPSTREAM_HOSTS),
        )
    ] = TextSelector(TextSelectorConfig(type=TextSelectorType.TEXT))
    fields[
        vol.Optional(
            CONF_UPSTREAM_PORT,
            default=defaults.get(CONF_UPSTREAM_PORT, DEFAULT_UPSTREAM_PORT),
        )
    ] = NumberSelector(
        NumberSelectorConfig(min=1, max=65535, step=1, mode=NumberSelectorMode.BOX)
    )
    fields[
        vol.Optional(
            CONF_STRICT_CHECKSUM,
            default=defaults.get(CONF_STRICT_CHECKSUM, DEFAULT_STRICT_CHECKSUM),
        )
    ] = BooleanSelector()
    fields[
        vol.Optional(
            CONF_NOMINAL_PACK_VOLTAGE,
            default=defaults.get(
                CONF_NOMINAL_PACK_VOLTAGE, DEFAULT_NOMINAL_PACK_VOLTAGE
            ),
        )
    ] = NumberSelector(
        NumberSelectorConfig(min=10.0, max=100.0, step=0.1, mode=NumberSelectorMode.BOX)
    )
    return vol.Schema(fields)


class DynessPowerBrickLocalConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle initial setup of the local MQTT tee/filter proxy."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            listen_host = str(user_input[CONF_LISTEN_HOST]).strip()
            listen_port = int(user_input[CONF_LISTEN_PORT])
            user_input[CONF_LISTEN_HOST] = listen_host
            user_input[CONF_LISTEN_PORT] = listen_port
            user_input[CONF_UPSTREAM_PORT] = int(
                user_input.get(CONF_UPSTREAM_PORT, DEFAULT_UPSTREAM_PORT)
            )
            user_input[CONF_NOMINAL_PACK_VOLTAGE] = float(
                user_input.get(CONF_NOMINAL_PACK_VOLTAGE, DEFAULT_NOMINAL_PACK_VOLTAGE)
            )

            await self.async_set_unique_id(f"port_{listen_port}")
            self._abort_if_unique_id_configured()

            available = await self.hass.async_add_executor_job(
                _is_port_available, listen_host, listen_port
            )
            if not available:
                errors["base"] = "port_in_use"
            else:
                return self.async_create_entry(
                    title=f"Dyness Local Proxy (:{listen_port})",
                    data=user_input,
                )

        return self.async_show_form(
            step_id="user",
            data_schema=_build_schema(user_input or {}, include_bind=True),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return DynessPowerBrickLocalOptionsFlow()


class DynessPowerBrickLocalOptionsFlow(OptionsFlow):
    """Allow changing proxy mode, cloud filter, and upstream settings via UI."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            user_input[CONF_UPSTREAM_PORT] = int(
                user_input.get(CONF_UPSTREAM_PORT, DEFAULT_UPSTREAM_PORT)
            )
            user_input[CONF_NOMINAL_PACK_VOLTAGE] = float(
                user_input.get(CONF_NOMINAL_PACK_VOLTAGE, DEFAULT_NOMINAL_PACK_VOLTAGE)
            )
            return self.async_create_entry(data=user_input)

        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(
            step_id="init",
            data_schema=_build_schema(current, include_bind=False),
        )
