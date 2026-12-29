"""Controller module."""

import asyncio
from collections.abc import Mapping
from functools import partial
import logging
import ssl
from typing import Any

from deebot_client.api_client import ApiClient
from deebot_client.const import UNDEFINED, UndefinedType
from deebot_client.device import Device
from deebot_client.events import AvailabilityEvent
from deebot_client.exceptions import (
    DeebotError,
    DeviceVerificationRequiredError,
    InvalidAuthenticationError,
)
from deebot_client.mqtt_client import MqttClient, create_mqtt_config
from deebot_client.util import md5
from deebot_client.util.continents import get_continent
from sucks import EcoVacsAPI, VacBot

from homeassistant.const import CONF_COUNTRY, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import aiohttp_client
from homeassistant.util.ssl import get_default_no_verify_context

from .const import (
    CONF_ACCOUNT_TYPE,
    CONF_OVERRIDE_MQTT_URL,
    CONF_OVERRIDE_REST_URL,
    CONF_VERIFY_MQTT_CERTIFICATE,
    AccountType,
)
from .util import get_client_device_id
from .yeedi_auth import create_authenticator
from .yeedi_devices import YEEDI_DEVICES, register_yeedi_devices

_LOGGER = logging.getLogger(__name__)


class EcovacsController:
    """Ecovacs controller."""

    # ── Reconnect watchdog tuning ──────────────────────────────────────────
    RECONNECT_FAILURES_THRESHOLD: int = 1
    RECONNECT_INITIAL_DELAY_S: int = 45
    RECONNECT_BACK_OFF_S: int = 30
    RECONNECT_MAX_ATTEMPTS: int = 3
    # ──────────────────────────────────────────────────────────────────────

    # ── Session hygiene tuning ────────────────────────────────────────────
    # Seconds to wait at startup before sending any commands.
    # The Ecovacs MQTT broker uses QoS-1 (at-least-once delivery) and keeps
    # un-acknowledged messages from the previous HA session in a queue.
    # Without this delay, each HA restart adds to that backlog; after several
    # restarts the robot gets flooded with stale commands and stops responding.
    # 8 seconds is enough for the broker to expire the old session before we
    # open a new one.
    STARTUP_DELAY_S: int = 0

    # Seconds to wait after MQTT disconnect in teardown so the broker has
    # time to process the DISCONNECT packet cleanly before HA fully stops.
    # Without this, a hard/fast shutdown leaves the broker thinking the
    # client is still connected (the "stale session" ghost).
    TEARDOWN_DRAIN_S: int = 2
    # ──────────────────────────────────────────────────────────────────────

    def __init__(self, hass: HomeAssistant, config: Mapping[str, Any]) -> None:
        """Initialize controller."""
        self._hass = hass
        self._devices: list[Device] = []
        self._legacy_devices: list[VacBot] = []
        rest_url = config.get(CONF_OVERRIDE_REST_URL)
        self._device_id = get_client_device_id(hass, rest_url is not None, config)
        country = config[CONF_COUNTRY]
        self._continent = get_continent(country)

        self._account_type = config.get(CONF_ACCOUNT_TYPE, AccountType.YEEDI)
        self._authenticator = create_authenticator(
            aiohttp_client.async_get_clientsession(self._hass),
            account_type=self._account_type,
            device_id=self._device_id,
            alpha_2_country=country,
            override_rest_url=rest_url,
            account_id=config[CONF_USERNAME],
            password_hash=md5(config[CONF_PASSWORD]),
        )
        self._api_client = ApiClient(self._authenticator)

        mqtt_url = config.get(CONF_OVERRIDE_MQTT_URL)
        ssl_context: UndefinedType | ssl.SSLContext = UNDEFINED
        if not config.get(CONF_VERIFY_MQTT_CERTIFICATE, True) and mqtt_url:
            ssl_context = get_default_no_verify_context()

        self._mqtt_config_fn = partial(
            create_mqtt_config,
            device_id=self._device_id,
            country=country,
            override_mqtt_url=mqtt_url,
            ssl_context=ssl_context,
        )
        self._mqtt_client: MqttClient | None = None

        self._added_legacy_entities: set[str] = set()
        self._shutting_down: bool = False
        self._reconnect_tasks: dict[int, asyncio.Task] = {}

    async def initialize(self) -> None:
        """Init controller."""
        try:
            register_yeedi_devices()

            # Wait for the Ecovacs MQTT broker to expire any pending messages
            # that were queued from the previous HA session.  Without this
            # pause, repeated HA restarts accumulate a backlog of unacknowledged
            # QoS-1 commands that eventually overwhelm the robot and cause it
            # to stop responding entirely.
            _LOGGER.debug(
                "Waiting %ds for MQTT session to stabilise before connecting",
                self.STARTUP_DELAY_S,
            )
            await asyncio.sleep(self.STARTUP_DELAY_S)

            devices = await self._api_client.get_devices()
            credentials = await self._authenticator.authenticate()

            mqtt_device_infos = list(devices.mqtt)

            try:
                from deebot_client.models import DeviceInfo as _DeviceInfo

                for raw in devices.not_supported:
                    class_string = raw.get("class", "")
                    if class_string in YEEDI_DEVICES:
                        device_name = raw.get(
                            "deviceName",
                            raw.get("nick", raw.get("class", "Unknown")),
                        )
                        _LOGGER.debug(
                            "Yeedi device '%s' (%s) rescued from not_supported",
                            device_name,
                            class_string,
                        )
                        mqtt_device_infos.append(
                            _DeviceInfo(raw, YEEDI_DEVICES[class_string])
                        )
                    else:
                        device_name = raw.get(
                            "deviceName",
                            raw.get("nick", raw.get("class", "Unknown")),
                        )
                        _LOGGER.warning(
                            (
                                'Device "%s" not supported. More information at '
                                "https://github.com/DeebotUniverse/client.py"
                                "/issues/612: %s"
                            ),
                            device_name,
                            raw,
                        )
            except (ImportError, ModuleNotFoundError):
                for device_config in devices.not_supported:
                    device_name = device_config.get(
                        "deviceName",
                        device_config.get(
                            "nick", device_config.get("class", "Unknown")
                        ),
                    )
                    _LOGGER.warning(
                        (
                            'Device "%s" not supported. More information at '
                            "https://github.com/DeebotUniverse/client.py"
                            "/issues/612: %s"
                        ),
                        device_name,
                        device_config,
                    )

            if mqtt_device_infos:
                mqtt = await self._get_mqtt_client()
                mqtt_devices = [
                    Device(info, self._authenticator)
                    for info in mqtt_device_infos
                ]
                async with asyncio.TaskGroup() as tg:

                    async def _init(device: Device) -> None:
                        """Initialize MQTT device."""
                        await device.initialize(mqtt)
                        try:
                            if hasattr(device, "map") and device.map is not None:
                                map_methods = [
                                    m for m in dir(device.map)
                                    if not m.startswith("_") and callable(
                                        getattr(device.map, m)
                                    )
                                ]
                                _LOGGER.debug(
                                    "Map object methods: %s", map_methods
                                )
                                for method_name in (
                                    "enable", "start", "subscribe",
                                    "request", "refresh",
                                ):
                                    if hasattr(device.map, method_name):
                                        getattr(device.map, method_name)()
                                        _LOGGER.debug(
                                            "Map enabled via %s()", method_name
                                        )
                                        break
                        except Exception as exc:  # noqa: BLE001
                            _LOGGER.debug(
                                "Could not enable device map: %s", exc
                            )
                        self._devices.append(device)
                        self._subscribe_availability(device)

                    for device in mqtt_devices:
                        tg.create_task(_init(device))

            for device_config in devices.xmpp:
                bot = VacBot(
                    credentials.user_id,
                    EcoVacsAPI.REALM,
                    self._device_id[0:8],
                    credentials.token,
                    device_config,
                    self._continent,
                    monitor=True,
                )
                self._legacy_devices.append(bot)

        except DeviceVerificationRequiredError as ex:
            # Starts the reauth flow, which emails a code to verify this client
            raise ConfigEntryAuthFailed("Device verification required") from ex
        except InvalidAuthenticationError as ex:
            raise ConfigEntryAuthFailed("Invalid credentials") from ex
        except DeebotError as ex:
            raise ConfigEntryNotReady("Error during setup") from ex

        if not self._devices and not self._legacy_devices:
            _LOGGER.warning(
                "No supported vacuum found in this %s account. If the vacuum is "
                "linked to the other account type (Yeedi or Ecovacs), remove the "
                "integration entry and add it again with that type",
                str(self._account_type).capitalize(),
            )

        _LOGGER.debug("Controller initialize complete")

    async def teardown(self) -> None:
        """Disconnect controller."""
        self._shutting_down = True
        for task in self._reconnect_tasks.values():
            task.cancel()
        self._reconnect_tasks.clear()
        for device in self._devices:
            await device.teardown()
        for legacy_device in self._legacy_devices:
            await self._hass.async_add_executor_job(legacy_device.disconnect)
        if self._mqtt_client is not None:
            await self._mqtt_client.disconnect()
            # Wait for the broker to process the DISCONNECT packet cleanly.
            # Without this drain, a fast HA shutdown leaves a ghost session on
            # the Ecovacs cloud that accumulates stale commands across restarts.
            await asyncio.sleep(self.TEARDOWN_DRAIN_S)
        await self._authenticator.teardown()

    # ------------------------------------------------------------------
    # Reconnect watchdog
    # ------------------------------------------------------------------

    def _subscribe_availability(self, device: Device) -> None:
        """Subscribe to AvailabilityEvent and schedule a reconnect on drop."""
        device_key = id(device)
        consecutive_failures: list[int] = [0]

        async def _on_availability(event: AvailabilityEvent) -> None:
            if self._shutting_down:
                return
            if event.available:
                consecutive_failures[0] = 0
                if device_key in self._reconnect_tasks:
                    self._reconnect_tasks[device_key].cancel()
                    del self._reconnect_tasks[device_key]
                return

            consecutive_failures[0] += 1
            _LOGGER.debug(
                "Yeedi availability failure %d/%d",
                consecutive_failures[0],
                self.RECONNECT_FAILURES_THRESHOLD,
            )

            if consecutive_failures[0] < self.RECONNECT_FAILURES_THRESHOLD:
                return

            consecutive_failures[0] = 0

            if device_key in self._reconnect_tasks:
                self._reconnect_tasks[device_key].cancel()
            self._reconnect_tasks[device_key] = (
                self._hass.async_create_background_task(
                    self._reconnect_device(device),
                    name=f"yeedi_reconnect_{device_key}",
                )
            )

        device.events.subscribe(AvailabilityEvent, _on_availability)

    async def _reconnect_device(self, device: Device) -> None:
        """Reconnect a device after it goes unavailable."""
        _LOGGER.warning(
            "Yeedi device went unavailable — reconnect in %ds",
            self.RECONNECT_INITIAL_DELAY_S,
        )
        await asyncio.sleep(self.RECONNECT_INITIAL_DELAY_S)

        for attempt in range(1, self.RECONNECT_MAX_ATTEMPTS + 1):
            if self._shutting_down:
                return
            try:
                _LOGGER.debug(
                    "Yeedi reconnect attempt %d/%d", attempt, self.RECONNECT_MAX_ATTEMPTS
                )
                await device.teardown()
                if self._mqtt_client is not None:
                    await self._mqtt_client.disconnect()
                    self._mqtt_client = None
                await asyncio.sleep(5)
                mqtt = await self._get_mqtt_client()
                await device.initialize(mqtt)
                try:
                    if hasattr(device, "map") and device.map is not None:
                        for method_name in (
                            "enable", "start", "subscribe",
                            "request", "refresh",
                        ):
                            if hasattr(device.map, method_name):
                                getattr(device.map, method_name)()
                                break
                except Exception as exc:  # noqa: BLE001
                    _LOGGER.debug("Could not re-enable map after reconnect: %s", exc)
                _LOGGER.info(
                    "Yeedi reconnected successfully (attempt %d)", attempt
                )
                return
            except Exception as exc:  # noqa: BLE001
                _LOGGER.warning(
                    "Yeedi reconnect attempt %d/%d failed: %s",
                    attempt, self.RECONNECT_MAX_ATTEMPTS, exc,
                )
                if attempt < self.RECONNECT_MAX_ATTEMPTS:
                    await asyncio.sleep(self.RECONNECT_BACK_OFF_S)

        _LOGGER.error(
            "Yeedi reconnect failed after %d attempts. "
            "Please reboot the robot manually.",
            self.RECONNECT_MAX_ATTEMPTS,
        )

    # ------------------------------------------------------------------
    # Legacy entity helpers
    # ------------------------------------------------------------------

    def add_legacy_entity(self, device: VacBot, component: str) -> None:
        """Add legacy entity."""
        self._added_legacy_entities.add(f"{device.vacuum['did']}_{component}")

    def legacy_entity_is_added(self, device: VacBot, component: str) -> bool:
        """Check if legacy entity is added."""
        return f"{device.vacuum['did']}_{component}" in self._added_legacy_entities

    async def _get_mqtt_client(self) -> MqttClient:
        """Return validated MQTT client."""
        if self._mqtt_client is None:
            config = await self._hass.async_add_executor_job(self._mqtt_config_fn)
            mqtt = MqttClient(config, self._authenticator)
            await mqtt.verify_config()
            self._mqtt_client = mqtt
        return self._mqtt_client

    @property
    def devices(self) -> list[Device]:
        """Return devices."""
        return self._devices

    @property
    def legacy_devices(self) -> list[VacBot]:
        """Return legacy devices."""
        return self._legacy_devices
