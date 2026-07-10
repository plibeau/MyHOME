"""Support for MyHome alarm control panel (WHO=5)."""
from homeassistant.components.alarm_control_panel import (
    DOMAIN as PLATFORM,
    AlarmControlPanelEntity,
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.const import (
    CONF_NAME,
    CONF_MAC,
)

from OWNd.message import OWNAlarmEvent

from .const import (
    CONF_PLATFORMS,
    CONF_ENTITY,
    CONF_ENTITY_NAME,
    CONF_WHO,
    CONF_WHERE,
    CONF_MANUFACTURER,
    CONF_DEVICE_MODEL,
    DOMAIN,
    LOGGER,
)
from .myhome_device import MyHOMEEntity
from .gateway import MyHOMEGatewayHandler


async def async_setup_entry(hass, config_entry, async_add_entities):
    if PLATFORM not in hass.data[DOMAIN][config_entry.data[CONF_MAC]][CONF_PLATFORMS]:
        return True

    _alarms = []
    _configured_alarms = hass.data[DOMAIN][config_entry.data[CONF_MAC]][CONF_PLATFORMS][PLATFORM]

    for _alarm in _configured_alarms.keys():
        _alarm = MyHOMEAlarm(
            hass=hass,
            device_id=_alarm,
            who=_configured_alarms[_alarm][CONF_WHO],
            where=_configured_alarms[_alarm][CONF_WHERE],
            name=_configured_alarms[_alarm][CONF_NAME],
            entity_name=_configured_alarms[_alarm][CONF_ENTITY_NAME],
            manufacturer=_configured_alarms[_alarm][CONF_MANUFACTURER],
            model=_configured_alarms[_alarm][CONF_DEVICE_MODEL],
            gateway=hass.data[DOMAIN][config_entry.data[CONF_MAC]][CONF_ENTITY],
        )
        _alarms.append(_alarm)

    async_add_entities(_alarms)


async def async_unload_entry(hass, config_entry):
    if PLATFORM not in hass.data[DOMAIN][config_entry.data[CONF_MAC]][CONF_PLATFORMS]:
        return True

    _configured_alarms = hass.data[DOMAIN][config_entry.data[CONF_MAC]][CONF_PLATFORMS][PLATFORM]

    for _alarm in _configured_alarms.keys():
        del hass.data[DOMAIN][config_entry.data[CONF_MAC]][CONF_PLATFORMS][PLATFORM][_alarm]


class MyHOMEAlarm(MyHOMEEntity, AlarmControlPanelEntity):
    """Representation of a MyHome alarm control panel."""

    def __init__(
        self,
        hass,
        name: str,
        entity_name: str,
        device_id: str,
        who: str,
        where: str,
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
        self._attr_code_format = CodeFormat.NUMBER
        self._attr_code_arm_required = False  # Code not required for arming
        self._attr_supported_features = (
            AlarmControlPanelEntityFeature.ARM_AWAY
            | AlarmControlPanelEntityFeature.ARM_HOME
            | AlarmControlPanelEntityFeature.ARM_NIGHT
            | AlarmControlPanelEntityFeature.TRIGGER
        )
        self._attr_alarm_state = AlarmControlPanelState.DISARMED
        self._engaged_zones = set()  # Zones that are currently armed/active
        self._alarm_zones = set()  # Zones that are in alarm state
        self._attr_extra_state_attributes = {
            "engaged_zones": [],
            "alarm_zones": [],
        }

    async def async_update(self):
        """Update the entity.

        Only used by the generic entity update service.
        Requests status from the central unit (WHERE=0).
        """
        await self._gateway_handler.send_status_request(f"*#5*{self._where}##")

    async def async_alarm_disarm(self, code=None):
        """Send disarm command."""
        # WHAT=2: DISACTIVATION
        LOGGER.debug(
            "%s Sending disarm command: *5*2*%s##",
            self._gateway_handler.log_id,
            self._where,
        )
        await self._gateway_handler.send(f"*5*2*{self._where}##")

    async def async_alarm_arm_away(self, code=None):
        """Send arm away command."""
        # WHAT=1: ACTIVATION
        LOGGER.debug(
            "%s Sending arm away command: *5*1*%s##",
            self._gateway_handler.log_id,
            self._where,
        )
        await self._gateway_handler.send(f"*5*1*{self._where}##")

    async def async_alarm_arm_home(self, code=None):
        """Send arm home command."""
        # WHAT=1: ACTIVATION (same as away, system determines mode)
        LOGGER.debug(
            "%s Sending arm home command: *5*1*%s##",
            self._gateway_handler.log_id,
            self._where,
        )
        await self._gateway_handler.send(f"*5*1*{self._where}##")

    async def async_alarm_arm_night(self, code=None):
        """Send arm night command."""
        # WHAT=1: ACTIVATION (same as away, system determines mode)
        LOGGER.debug(
            "%s Sending arm night command: *5*1*%s##",
            self._gateway_handler.log_id,
            self._where,
        )
        await self._gateway_handler.send(f"*5*1*{self._where}##")

    async def async_alarm_trigger(self, code=None):
        """Send trigger command."""
        # WHAT=17: ANTI-PANIC ALARM
        LOGGER.debug(
            "%s Sending trigger command: *5*17*%s##",
            self._gateway_handler.log_id,
            self._where,
        )
        await self._gateway_handler.send(f"*5*17*{self._where}##")

    def _handle_zone_event(self, zone_num: int, state_code: int) -> None:
        """Handle zone-specific events.

        Args:
            zone_num: Zone number
            state_code: State code from OWNAlarmEvent
        """
        if state_code == 8:  # ENGAGE
            self._engaged_zones.add(zone_num)
            if self._attr_alarm_state == AlarmControlPanelState.DISARMED:
                self._attr_alarm_state = AlarmControlPanelState.ARMED_AWAY
        elif state_code == 9:  # DISENGAGE
            self._engaged_zones.discard(zone_num)
            if not self._engaged_zones:
                self._attr_alarm_state = AlarmControlPanelState.DISARMED
        elif state_code == 11:  # ACTIVE ZONE
            self._engaged_zones.add(zone_num)
        elif state_code == 15:  # INTRUSION ALARM
            self._attr_alarm_state = AlarmControlPanelState.TRIGGERED
            self._alarm_zones.add(zone_num)
        elif state_code == 16:  # ALARM 24h / TAMPERING
            self._attr_alarm_state = AlarmControlPanelState.TRIGGERED
            self._alarm_zones.add(zone_num)
        elif state_code == 18:  # NON-ACTIVE ZONE
            self._engaged_zones.discard(zone_num)
            self._alarm_zones.discard(zone_num)

    def handle_event(self, message):
        """Handle an event message."""
        if not isinstance(message, OWNAlarmEvent):
            return

        LOGGER.info(
            "%s Alarm event: %s",
            self._gateway_handler.log_id,
            message.human_readable_log,
        )

        # Get state code and zone from OWNAlarmEvent
        state_code = message._what
        zone = message.zone
        is_system = message.general

        # Update state based on state_code
        if is_system or zone is None:
            # System/central unit messages
            if state_code == 0:  # MAINTENANCE
                self._attr_alarm_state = AlarmControlPanelState.DISARMED
            elif state_code == 1:  # ACTIVATION
                # If already armed, keep current state, otherwise set to arming
                if self._attr_alarm_state not in [AlarmControlPanelState.ARMED_AWAY, AlarmControlPanelState.ARMED_HOME, AlarmControlPanelState.ARMED_NIGHT]:
                    self._attr_alarm_state = AlarmControlPanelState.ARMING
            elif state_code == 2:  # DISACTIVATION
                self._attr_alarm_state = AlarmControlPanelState.DISARMING
            elif state_code == 3:  # DELAY END
                self._attr_alarm_state = AlarmControlPanelState.PENDING
            elif state_code == 8:  # ENGAGE
                self._attr_alarm_state = AlarmControlPanelState.ARMED_AWAY
            elif state_code == 9:  # DISENGAGE
                self._attr_alarm_state = AlarmControlPanelState.DISARMED
            elif state_code == 17:  # ANTI-PANIC ALARM
                self._attr_alarm_state = AlarmControlPanelState.TRIGGERED
        else:
            # Zone-specific messages
            # Convert zone to integer if possible
            zone_num = None
            if isinstance(zone, int):
                zone_num = zone
            elif isinstance(zone, str):
                # Handle special zones like "c" or "f"
                if zone in ["c", "f"]:
                    if state_code == 12:  # TECHNICAL ALARM
                        self._attr_alarm_state = AlarmControlPanelState.TRIGGERED
                        self._alarm_zones.add(zone)
                elif zone.isdigit():
                    zone_num = int(zone)

            # Process numeric zones
            if zone_num is not None:
                self._handle_zone_event(zone_num, state_code)

        # Update attributes - sort zones with integers first, then strings
        engaged_zones_list = sorted([z for z in self._engaged_zones if isinstance(z, int)])
        engaged_zones_list.extend(sorted([z for z in self._engaged_zones if isinstance(z, str)]))

        alarm_zones_list = sorted([z for z in self._alarm_zones if isinstance(z, int)])
        alarm_zones_list.extend(sorted([z for z in self._alarm_zones if isinstance(z, str)]))

        self._attr_extra_state_attributes["engaged_zones"] = engaged_zones_list
        self._attr_extra_state_attributes["alarm_zones"] = alarm_zones_list

        self.async_schedule_update_ha_state()
