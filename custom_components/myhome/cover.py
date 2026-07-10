"""Support for MyHome covers."""
import time
from datetime import timedelta

from homeassistant.components.cover import (
    ATTR_POSITION,
    DOMAIN as PLATFORM,
    CoverDeviceClass,
    CoverEntity,
    CoverEntityFeature,
)

from homeassistant.const import (
    CONF_NAME,
    CONF_MAC,
)
from homeassistant.core import callback
from homeassistant.helpers.event import (
    async_call_later,
    async_track_time_interval,
)
from homeassistant.helpers.restore_state import RestoreEntity

from OWNd.message import (
    OWNAutomationEvent,
    OWNAutomationCommand,
)

from .const import (
    CONF_PLATFORMS,
    CONF_ENTITY,
    CONF_ENTITY_NAME,
    CONF_WHO,
    CONF_WHERE,
    CONF_BUS_INTERFACE,
    CONF_MANUFACTURER,
    CONF_DEVICE_MODEL,
    CONF_ADVANCED_SHUTTER,
    CONF_TRAVEL_TIME,
    DOMAIN,
    LOGGER,
)
from .myhome_device import MyHOMEEntity
from .gateway import MyHOMEGatewayHandler

# How often the estimated position is refreshed while the cover is moving.
_TICK = timedelta(seconds=1)


async def async_setup_entry(hass, config_entry, async_add_entities):
    if PLATFORM not in hass.data[DOMAIN][config_entry.data[CONF_MAC]][CONF_PLATFORMS]:
        return True

    _covers = []
    _configured_covers = hass.data[DOMAIN][config_entry.data[CONF_MAC]][CONF_PLATFORMS][PLATFORM]

    for _cover in _configured_covers.keys():
        _cover = MyHOMECover(
            hass=hass,
            device_id=_cover,
            who=_configured_covers[_cover][CONF_WHO],
            where=_configured_covers[_cover][CONF_WHERE],
            interface=_configured_covers[_cover][CONF_BUS_INTERFACE] if CONF_BUS_INTERFACE in _configured_covers[_cover] else None,
            name=_configured_covers[_cover][CONF_NAME],
            entity_name=_configured_covers[_cover][CONF_ENTITY_NAME],
            advanced=_configured_covers[_cover][CONF_ADVANCED_SHUTTER],
            travel_time=_configured_covers[_cover].get(CONF_TRAVEL_TIME, 0),
            manufacturer=_configured_covers[_cover][CONF_MANUFACTURER],
            model=_configured_covers[_cover][CONF_DEVICE_MODEL],
            gateway=hass.data[DOMAIN][config_entry.data[CONF_MAC]][CONF_ENTITY],
        )
        _covers.append(_cover)

    async_add_entities(_covers)


async def async_unload_entry(hass, config_entry):  # pylint: disable=unused-argument
    if PLATFORM not in hass.data[DOMAIN][config_entry.data[CONF_MAC]][CONF_PLATFORMS]:
        return True

    _configured_covers = hass.data[DOMAIN][config_entry.data[CONF_MAC]][CONF_PLATFORMS][PLATFORM]

    for _cover in _configured_covers.keys():
        del hass.data[DOMAIN][config_entry.data[CONF_MAC]][CONF_PLATFORMS][PLATFORM][_cover]


class MyHOMECover(MyHOMEEntity, RestoreEntity, CoverEntity):
    device_class = CoverDeviceClass.SHUTTER

    def __init__(
        self,
        hass,
        name: str,
        entity_name: str,
        device_id: str,
        who: str,
        where: str,
        interface: str,
        advanced: bool,
        travel_time: float,
        manufacturer: str,
        model: str,
        gateway: MyHOMEGatewayHandler,
    ):
        super().__init__(
            hass=hass,
            name=name,
            platform=PLATFORM,
            device_id=device_id,
            who=who,
            where=where,
            manufacturer=manufacturer,
            model=model,
            gateway=gateway,
        )

        self._attr_name = entity_name

        self._interface = interface
        self._full_where = f"{self._where}#4#{self._interface}" if self._interface is not None else self._where

        # Time-based position estimation: enabled for non-advanced actuators
        # (e.g. simple ON/OFF relays like the Legrand 067561) when a full
        # travel time is configured. The bus does not report a position for
        # these, so we estimate it from the elapsed movement time.
        self._advanced = advanced
        self._travel_time = float(travel_time) if travel_time else 0.0
        self._time_based = (not advanced) and self._travel_time > 0

        self._attr_supported_features = CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
        if advanced or self._time_based:
            self._attr_supported_features |= CoverEntityFeature.SET_POSITION
        if self._time_based:
            self._attr_assumed_state = True
        self._gateway_handler = gateway

        self._attr_extra_state_attributes = {
            "A": where[: len(where) // 2],
            "PL": where[len(where) // 2 :],
        }
        if self._interface is not None:
            self._attr_extra_state_attributes["Int"] = self._interface

        self._attr_current_cover_position = None
        self._attr_is_opening = None
        self._attr_is_closing = None
        self._attr_is_closed = None

        # Internal state for the time-based estimator.
        self._position = None  # float 0..100 (100 = fully open) or None if unknown
        self._dir = None  # "open" | "close" | None
        self._move_start_ts = None  # time.monotonic() at movement start
        self._move_start_pos = None  # float position at movement start
        self._target = None  # target position for an auto-stop, or None for free run
        self._managed = False  # True while HA drives the movement (ignore bus echoes)
        self._unsub_tick = None
        self._unsub_stop = None

    async def async_added_to_hass(self):
        """Register with the gateway and restore the last known position."""
        await super().async_added_to_hass()
        if self._time_based:
            last = await self.async_get_last_state()
            if last is not None and last.state not in (None, "unknown", "unavailable"):
                pos = last.attributes.get("current_position")
                if pos is not None:
                    self._position = float(pos)
                    self._attr_current_cover_position = int(pos)
                    self._attr_is_closed = int(pos) == 0
                    self._attr_is_opening = False
                    self._attr_is_closing = False
                    self.async_write_ha_state()

    async def async_will_remove_from_hass(self):
        """Cancel any running timers when the entity is removed."""
        self._stop_tick()
        self._cancel_stop()
        await super().async_will_remove_from_hass()

    # -- time-based helpers ------------------------------------------------

    def _start_tick(self):
        if self._unsub_tick is None:
            self._unsub_tick = async_track_time_interval(self.hass, self._async_tick, _TICK)

    def _stop_tick(self):
        if self._unsub_tick is not None:
            self._unsub_tick()
            self._unsub_tick = None

    def _cancel_stop(self):
        if self._unsub_stop is not None:
            self._unsub_stop()
            self._unsub_stop = None

    def _settle(self):
        """Update the estimated position from the elapsed movement time."""
        if self._dir is not None and self._move_start_ts is not None:
            elapsed = time.monotonic() - self._move_start_ts
            delta = elapsed / self._travel_time * 100 if self._travel_time else 0
            if self._dir == "open":
                self._position = min(100.0, self._move_start_pos + delta)
            else:
                self._position = max(0.0, self._move_start_pos - delta)
            self._attr_current_cover_position = int(round(self._position))

    def _begin(self, direction):
        """Start (or keep) tracking a movement in the given direction."""
        if self._dir == direction:
            return
        self._settle()
        self._dir = direction
        self._move_start_ts = time.monotonic()
        base = self._position
        if base is None:
            base = 0.0 if direction == "open" else 100.0
        self._move_start_pos = base
        self._position = base
        self._attr_current_cover_position = int(round(base))
        self._attr_is_opening = direction == "open"
        self._attr_is_closing = direction == "close"
        self._attr_is_closed = False
        self._start_tick()

    def _end(self, final=None):
        """Stop tracking and freeze the estimated position."""
        self._settle()
        if final is not None:
            self._position = float(final)
        self._dir = None
        self._move_start_ts = None
        self._move_start_pos = None
        self._target = None
        self._managed = False
        self._stop_tick()
        self._cancel_stop()
        if self._position is not None:
            self._attr_current_cover_position = int(round(self._position))
            self._attr_is_closed = self._attr_current_cover_position == 0
        self._attr_is_opening = False
        self._attr_is_closing = False

    @callback
    def _async_tick(self, now):
        """Refresh the estimated position and auto-finish at the end stops."""
        self._settle()
        if self._dir == "open" and self._position >= 100.0:
            self._end(100)
        elif self._dir == "close" and self._position <= 0.0:
            self._end(0)
        self.async_write_ha_state()

    async def _async_reached_target(self, now):
        """Stop the motor once the requested position has been reached."""
        self._unsub_stop = None
        target = self._target
        await self._gateway_handler.send(OWNAutomationCommand.stop_shutter(self._full_where))
        self._end(target)
        self.async_write_ha_state()

    # -- entity API --------------------------------------------------------

    async def async_update(self):
        """Update the entity.

        Only used by the generic entity update service.
        """
        await self._gateway_handler.send_status_request(OWNAutomationCommand.status(self._full_where))

    async def async_open_cover(self, **kwargs):  # pylint: disable=unused-argument
        """Open the cover."""
        await self._gateway_handler.send(OWNAutomationCommand.raise_shutter(self._full_where))
        if self._time_based:
            self._cancel_stop()
            self._target = None
            self._managed = True
            self._begin("open")
            self.async_write_ha_state()

    async def async_close_cover(self, **kwargs):  # pylint: disable=unused-argument
        """Close cover."""
        await self._gateway_handler.send(OWNAutomationCommand.lower_shutter(self._full_where))
        if self._time_based:
            self._cancel_stop()
            self._target = None
            self._managed = True
            self._begin("close")
            self.async_write_ha_state()

    async def async_set_cover_position(self, **kwargs):
        """Move the cover to a specific position."""
        if ATTR_POSITION not in kwargs:
            return
        position = int(kwargs[ATTR_POSITION])

        if not self._time_based:
            await self._gateway_handler.send(OWNAutomationCommand.set_shutter_level(self._full_where, position))
            return

        # No known reference yet: drive to the matching end stop to sync.
        if self._position is None:
            if position >= 50:
                await self.async_open_cover()
            else:
                await self.async_close_cover()
            return

        current = self._position
        if abs(position - current) < 1:
            return

        self._cancel_stop()
        self._target = position
        self._managed = True
        if position > current:
            await self._gateway_handler.send(OWNAutomationCommand.raise_shutter(self._full_where))
            self._begin("open")
        else:
            await self._gateway_handler.send(OWNAutomationCommand.lower_shutter(self._full_where))
            self._begin("close")

        # For intermediate targets we stop the motor ourselves; for the end
        # stops (0 / 100) we let the actuator's limit switch do it.
        if 0 < position < 100:
            duration = abs(position - current) / 100.0 * self._travel_time
            self._unsub_stop = async_call_later(self.hass, duration, self._async_reached_target)
        self.async_write_ha_state()

    async def async_stop_cover(self, **kwargs):  # pylint: disable=unused-argument
        """Stop the cover."""
        await self._gateway_handler.send(OWNAutomationCommand.stop_shutter(self._full_where))
        if self._time_based:
            self._end()
            self.async_write_ha_state()

    def handle_event(self, message: OWNAutomationEvent):
        """Handle an event message."""
        LOGGER.info(
            "%s %s",
            self._gateway_handler.log_id,
            message.human_readable_log,
        )

        if self._time_based:
            if message.current_position is not None:
                self._position = float(message.current_position)
                self._attr_current_cover_position = int(message.current_position)
            # While HA drives the movement, trust our own timer and ignore bus
            # echoes: the actuator emits a transient stop (`*2*0*`) right after a
            # command, which would otherwise cancel our scheduled auto-stop.
            if not self._managed:
                # Track wall-switch / scenario operations from bus events.
                if message.is_opening:
                    self._begin("open")
                elif message.is_closing:
                    self._begin("close")
                elif self._dir is not None:
                    # Debounce spurious stop echoes that appear right at start.
                    if self._move_start_ts is None or (time.monotonic() - self._move_start_ts) >= 1.5:
                        self._end()
                elif message.is_closed is not None:
                    self._attr_is_closed = message.is_closed
            self.async_schedule_update_ha_state()
            return

        self._attr_is_opening = message.is_opening
        self._attr_is_closing = message.is_closing
        if message.is_closed is not None:
            self._attr_is_closed = message.is_closed
        if message.current_position is not None:
            self._attr_current_cover_position = message.current_position

        self.async_schedule_update_ha_state()
