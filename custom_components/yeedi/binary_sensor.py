"""Binary sensor module."""

from collections.abc import Callable
from dataclasses import dataclass

from deebot_client.capabilities import CapabilityEvent
from deebot_client.device import Device
from deebot_client.events import Event
from deebot_client.events import BatteryEvent, StateEvent
from deebot_client.events.water_info import MopAttachedEvent
from sucks import VacBot

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import EcovacsConfigEntry
from .entity import (
    EcovacsCapabilityEntityDescription,
    EcovacsDescriptionEntity,
    EcovacsEntity,
    EcovacsLegacyEntity,
)
from .util import get_supported_entities


@dataclass(kw_only=True, frozen=True)
class EcovacsBinarySensorEntityDescription[EventT: Event](
    BinarySensorEntityDescription,
    EcovacsCapabilityEntityDescription,
):
    """Class describing Deebot binary sensor entity."""

    value_fn: Callable[[EventT], bool | None]


ENTITY_DESCRIPTIONS: tuple[EcovacsBinarySensorEntityDescription, ...] = (
    EcovacsBinarySensorEntityDescription[MopAttachedEvent](
        capability_fn=lambda caps: caps.water.mop_attached if caps.water else None,
        value_fn=lambda e: e.value,
        key="water_mop_attached",
        translation_key="water_mop_attached",
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)



class EcovacsChargingSensor(
    EcovacsEntity[CapabilityEvent],
    BinarySensorEntity,
):
    """Battery charging binary sensor.

    Uses BatteryEvent.is_charging when available (deebot_client 18.x+).
    Falls back to inferring charging state from State.DOCKED + battery < 100%.
    """

    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    entity_description = BinarySensorEntityDescription(
        key="battery_charging",
        translation_key="battery_charging",
    )

    def __init__(
        self,
        device: Device,
        capability: CapabilityEvent,
    ) -> None:
        """Initialize entity."""
        super().__init__(device, capability)
        self._is_docked: bool = False
        self._battery_pct: int = 100

    async def async_added_to_hass(self) -> None:
        """Set up the event listeners now that hass is ready."""
        await super().async_added_to_hass()

        async def on_battery(event: BatteryEvent) -> None:
            self._battery_pct = event.value
            # Use is_charging field if the installed deebot_client exposes it
            if hasattr(event, "is_charging") and event.is_charging is not None:
                self._attr_is_on = event.is_charging
            else:
                # Fallback: charging = docked and battery not full
                self._attr_is_on = self._is_docked and self._battery_pct < 100
            self.async_write_ha_state()

        async def on_state(event: StateEvent) -> None:
            from deebot_client.models import State  # noqa: PLC0415
            was_docked = self._is_docked
            self._is_docked = event.state == State.DOCKED
            if was_docked != self._is_docked:
                self._attr_is_on = self._is_docked and self._battery_pct < 100
                self.async_write_ha_state()

        self._subscribe(BatteryEvent, on_battery)
        self._subscribe(StateEvent, on_state)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: EcovacsConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add entities for passed config_entry in HA."""
    controller = config_entry.runtime_data

    async_add_entities(
        get_supported_entities(
            config_entry.runtime_data, EcovacsBinarySensor, ENTITY_DESCRIPTIONS
        )
    )

    # Charging sensor — one per MQTT device that has battery + state capabilities
    charging_entities = [
        EcovacsChargingSensor(device, device.capabilities.battery)
        for device in config_entry.runtime_data.devices
        if device.capabilities.battery and device.capabilities.state
    ]
    if charging_entities:
        async_add_entities(charging_entities)

    legacy_entities = []
    for device in controller.legacy_devices:
        if not controller.legacy_entity_is_added(device, "battery_charging"):
            controller.add_legacy_entity(device, "battery_charging")
            legacy_entities.append(EcovacsLegacyBatteryChargingSensor(device))

    if legacy_entities:
        async_add_entities(legacy_entities)


class EcovacsBinarySensor[EventT: Event](
    EcovacsDescriptionEntity[CapabilityEvent[EventT]],
    BinarySensorEntity,
):
    """Ecovacs binary sensor."""

    entity_description: EcovacsBinarySensorEntityDescription

    async def async_added_to_hass(self) -> None:
        """Set up the event listeners now that hass is ready."""
        await super().async_added_to_hass()

        async def on_event(event: EventT) -> None:
            self._attr_is_on = self.entity_description.value_fn(event)
            self.async_write_ha_state()

        self._subscribe(self._capability.event, on_event)


class EcovacsLegacyBatteryChargingSensor(EcovacsLegacyEntity, BinarySensorEntity):
    """Legacy battery charging sensor."""

    _attr_device_class = BinarySensorDeviceClass.BATTERY_CHARGING
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(
        self,
        device: VacBot,
    ) -> None:
        """Initialize the entity."""
        super().__init__(device)
        self._attr_unique_id = f"{device.vacuum['did']}_battery_charging"

    async def async_added_to_hass(self) -> None:
        """Set up the event listeners now that hass is ready."""
        self._event_listeners.append(
            self.device.statusEvents.subscribe(
                lambda _: self.schedule_update_ha_state()
            )
        )

    @property
    def is_on(self) -> bool | None:
        """Return true if the binary sensor is on."""
        if self.device.charge_status is None:
            return None
        return bool(self.device.is_charging)
