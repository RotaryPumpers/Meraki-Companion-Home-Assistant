"""Scale and shot sensors. Cache temperatures are optional diagnostic entities."""

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import EntityCategory, UnitOfMass, UnitOfTemperature, UnitOfTime

from .entity import MerakiEntity

FIELDS = (
    ("cup_weight", "Cup weight", ("live", "weight"), UnitOfMass.GRAMS, SensorDeviceClass.WEIGHT, True, False),
    ("cup_flow", "Cup flow", ("flow",), "g/s", None, True, False),
    (
        "brew_boiler",
        "Brew boiler cache reading",
        ("live", "boiler"),
        UnitOfTemperature.CELSIUS,
        SensorDeviceClass.TEMPERATURE,
        True,
        True,
    ),
    (
        "group_head",
        "Group head cache reading",
        ("live", "group"),
        UnitOfTemperature.CELSIUS,
        SensorDeviceClass.TEMPERATURE,
        True,
        True,
    ),
    (
        "target_temperature",
        "Recipe temperature setting",
        ("target",),
        UnitOfTemperature.CELSIUS,
        SensorDeviceClass.TEMPERATURE,
        True,
        True,
    ),
    ("recorder_status", "Recorder status", ("status",), None, None, False, False),
    (
        "last_shot_time",
        "Last shot brew time",
        ("last_shot", "stop_elapsed"),
        UnitOfTime.SECONDS,
        SensorDeviceClass.DURATION,
        False,
        False,
    ),
    (
        "last_shot_yield",
        "Last shot settled yield",
        ("last_shot", "settled_yield"),
        UnitOfMass.GRAMS,
        SensorDeviceClass.WEIGHT,
        False,
        False,
    ),
    ("last_shot_recipe", "Last shot recipe", ("last_shot", "recipe", "name"), None, None, False, False),
    ("shot_count", "Saved shot count", ("count",), None, None, False, False),
)


async def async_setup_entry(hass, entry, async_add_entities):
    from .const import DOMAIN

    coordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([MerakiSensor(coordinator, entry, field) for field in FIELDS])


class MerakiSensor(MerakiEntity, SensorEntity):
    def __init__(self, coordinator, entry, field):
        key, name, self.path, unit, device_class, self.is_live, diagnostic = field
        super().__init__(coordinator, entry, key)
        self._attr_name = name
        self._attr_native_unit_of_measurement = unit
        self._attr_device_class = device_class
        if diagnostic:
            self._attr_entity_category = EntityCategory.DIAGNOSTIC
            self._attr_entity_registry_enabled_default = False
        if self.is_live and unit:
            self._attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def available(self):
        return self.live_available if self.is_live else super().available

    @property
    def native_value(self):
        return self.field(self.path)
