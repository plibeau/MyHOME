# What's up?

I'm afraid it's time to be blunt, I cannot maintain this integration any longer, not in any meaningful way at least.

I'm open for someone to take over this and OWNd's repositories.  
I'd strongly prefer someone who has extensive experience with a proper development workflow, since I feel that's something that has been missing from this project.  
I'd love for this to become a core integration one day but I have no idea how much work would be needed to achieve that.

Anyway, If you think you can take over code ownership for this, let me know.

# MyHOME
MyHOME integration for Home-Assistant

## Installation
The integration is able to install the gateway via the Home-Assistant graphical user interface, configuring the different devices needs to be done in YAML files however.

Some common gateways should be auto-discovered, but it is still possible to force the inclusion of a gateway not discovered. One limitation however is that the gateway needs to be in the same network as your Home-Assistant instance.

It is possible that upon first install (and updates), the OWNd listener process crashes and you do not get any status feedback on your devices. If such is the case, a restart of Home Assistant should solve the issue.

## BEWARE

If you've been using this integration in version 0.8 and prior, configuration structure has changed and you need to create and populate the appropriate config file. See below for instructions.


## Configuration and use

Please find the [configuration](https://github.com/anotherjulien/MyHOME/wiki/Configuration) on the project's wiki!  
[Advanced uses](https://github.com/anotherjulien/MyHOME/wiki/Advanced-uses) are also listed in the wiki.

## Enhancements in this fork

This fork adds a few options on top of the upstream integration, aimed at basic
BTicino/Legrand actuators that do **not** report their state on the SCS bus.

### Time-based cover position (`travel_time`)

Basic ON/OFF roller-shutter actuators (e.g. Legrand 067561) only understand
open / stop / close and never publish a position on the bus. Given the full
travel time, the integration estimates the current position and exposes a
position slider (`SET_POSITION`) — no extra hardware or HACS component needed.

```yaml
my_gateway:
  mac: "00:03:50:AA:BB:CC"
  cover:
    living_room:
      where: "1004"
      name: Living room shutter
      advanced: false      # must be false to enable the time-based mode
      travel_time: 16      # seconds for a full open (or close)
```

- Enabled when `advanced: false` **and** `travel_time` is greater than `0`
  (`advanced: true` keeps the native position of advanced actuators).
- The position is driven by the bus movement events, so operating the shutter
  from a physical wall switch or a scenario is tracked too, not only commands
  sent from Home Assistant.
- Intermediate targets stop the motor automatically after the computed time;
  a full open/close lets the actuator's own limit switch finish the travel.
- The estimated position is restored across Home Assistant restarts.
- Accuracy depends on `travel_time`: time a full run once and fine-tune it.

### Momentary / pulse switch (`momentary`)

For a relay driving a pulse load with no bus feedback (e.g. a garage door
opener), `momentary` turns a switch into a pulse button: a turn-on sends ON,
waits, then sends OFF, and the entity returns to off on its own.

```yaml
my_gateway:
  mac: "00:03:50:AA:BB:CC"
  switch:
    garage_door:
      where: "91"
      name: Garage door
      class: outlet
      momentary: 1.5       # pulse length in seconds (omit or 0 = normal switch)
```

### Alarm control panel (WHO=5)

Exposes a BTicino/Legrand burglar-alarm central unit as an
`alarm_control_panel` entity, with real-time monitoring driven by the bus:

- State: `disarmed`, `arming`, `armed_away` / `armed_home` / `armed_night`,
  `pending`, `disarming`, `triggered`.
- Two attributes list the live zones: `engaged_zones` (armed / active) and
  `alarm_zones` (in intrusion or tamper alarm).
- Arm (away / home / night), disarm and a panic `trigger` are exposed; no
  code is required.

```yaml
my_gateway:
  mac: "00:03:50:AA:BB:CC"
  alarm_control_panel:
    house_alarm:
      name: House alarm
      # where: "0"         # optional: central unit (default) or a specific zone
```

> **Note:** real-time monitoring works on all systems, but **arming /
> disarming from Home Assistant depends on the panel model and gateway** —
> some units (e.g. the BTicino 3486) refuse the WHO=5 activation command over
> the bus. On those, arming must be done from a keypad/badge, or through a
> hardware relay wired to the panel's "arming switch" input.
