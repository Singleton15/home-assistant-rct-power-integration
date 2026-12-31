# RCT Power integration

[![GitHub Release][releases-shield]][releases]
[![GitHub Activity][commits-shield]][commits]
[![License][license-shield]](LICENSE)

[![pre-commit][pre-commit-shield]][pre-commit]
[![Black][black-shield]][black]

[![hacs][hacsbadge]][hacs]
[![Project Maintenance][maintenance-shield]][user_profile]
[![BuyMeCoffee][buymecoffeebadge]][buymecoffee]

[![Discord][discord-shield]][discord]
[![Community Forum][forum-shield]][forum]

**This component will set up the following platforms.**

| Platform | Description                   |
| -------- | ----------------------------- |
| `sensor` | Show info from RCT Power API. |

## Installation

### Via the HACS integration

1. Install the "RCT Power" integration using [HACS].
2. In the HA UI go to "Configuration" -> "Integrations" click "+" and search for "RCT Power"

### Via manual download

1. Using the tool of choice open the directory (folder) for your HA configuration (where you find `configuration.yaml`).
2. If you do not have a `custom_components` directory (folder) there, you need to create it.
3. In the `custom_components` directory (folder) create a new folder called `rct_power`.
4. Download _all_ the files from the `custom_components/rct_power/` directory (folder) in this repository.
5. Place the files you downloaded in the new directory (folder) you created.
6. Restart Home Assistant
7. In the HA UI go to "Configuration" -> "Integrations" click "+" and search for "RCT Power"

## Configuration

Upon installation the integration accepts the following configuration parameters:

- `Host name`: The local IP address or host name of the inverter.
- `Port`: The port of the inverter's API, defaults to `8899`.
- `Name`: This name is used as a prefix to the entities created by this integration and can be used to disambiguate multiple inverters.

After installation the integration allows for the following configuration parameters to be changed:

- `Very frequent polling interval`: The polling interval in seconds for entities updated very frequently, defaults to `30`.
- `Frequent polling interval`: The polling interval in seconds for entities updated frequently, defaults to `30`.
- `Infrequent polling interval`: The polling interval in seconds for entities updated infrequently, defaults to `180`.
- `Static polling interval`: The polling interval in seconds for entities updated seldomly, defaults to `3600`.
- `Very frequent missed responses tolerated`, `Frequent missed responses tolerated`,
  `Infrequent missed responses tolerated`, and `Static missed responses tolerated`:
  Number of consecutive unanswered polls in that group for which sensors retain
  their previous value before becoming unavailable. This includes failed polling
  requests as well as unanswered individual object reads. Each defaults to `0`,
  which makes a sensor unavailable on its first unanswered poll. Each unanswered
  object read is retried once before it counts as a missed response.
- `Write Access Level`: `None` (default), `Service`, or `Factory`. Service
  access requires the Service password; Factory access requires the Factory
  password and includes Service access.
- `Inverter serial number for communication restart`: Serial number used for HTTP Basic authentication when restarting the communication module. It defaults to the detected inverter serial number.

Polling interval changes take effect without reloading the integration. A poll
already scheduled keeps its current timing; subsequent polls use the new interval.

When `Network Mode` is detected as `Slave`, a changed `Battery State of Charge
Target` reading is requested again, and only the repeated response is used.
This handles cases where the slave occasionally reports the master's SOC target:
the re-request is then answered with the slave's own target.

To manually refresh an entity, use Home Assistant's `homeassistant.update_entity`
action. The integration refreshes the polling coordinator(s) that provide the
selected entity's values. Each such refresh also updates other entities in that
polling group and resets its polling interval; other groups are unaffected.
This lets you use a variable polling rate: set a longer interval for a group,
then use an automation to request updates from any entity in that group at the
desired rate only when needed.

After a polling group has been refreshed successfully and its entities have
been updated, the integration fires the `rct_power_update_complete` event. Its
`update_priority` is `very_frequent`, `frequent`, `infrequent`, or `static`, and
`config_entry_id` identifies the inverter's Home Assistant config entry. It can
be omitted when you have one inverter; include it in the event filter to
distinguish an inverter when you have multiple. To get the ID, listen for the
event in Developer Tools and copy it from the event data. For example:

```yaml
triggers:
  - trigger: event
    event_type: rct_power_update_complete
    event_data:
      config_entry_id: YOUR_CONFIG_ENTRY_ID
      update_priority: very_frequent
```

The `Communication Status` sensor reports `online`, `offline`, or `stale`.
Any successful inverter API response sets it to `online`. When all enabled
entities in the very-frequent and frequent polling groups become unavailable
(including after any configured missed-response tolerance), the integration
checks the inverter's HTTP web interface: if it responds, the state is `stale`;
if it does not, the state is `offline`. This check also runs at startup when
those polling groups have no available values, so the sensor can report
`offline` or `stale` before the first successful API response. If initial API
polling fails, the integration remains loaded and retries in the background.
Once the sensor reports `stale`, the integration does not repeat the HTTP
reachability check. If the inverter then goes offline, the sensor remains
`stale` until API communication recovers or the integration is reloaded.

The `rct_power.restart_communication` action can be called from an automation or
script to restart an inverter's communication module. This is the same reboot
operation as pressing **Reboot** in the inverter's web interface, and can be
useful when the communication module occasionally stops responding. The action
unloads the integration entry, sends an HTTP GET to
`http://<inverter-host>/EN/restart.html` using the fixed username `admin` and
configured serial number, waits 30 seconds, then reloads the integration entry.
It succeeds only if the response contains the inverter's `Rebooting`
confirmation. The integration detects stalled communication, but does not
restart it automatically.

```yaml
action: rct_power.restart_communication
data:
  config_entry_id: 01JSC8MAVZW4S14ZJK3NKR5CVF
```

The `rct_power.set_inverter_time` action sets the inverter clock from a
date-time value interpreted in Home Assistant's configured timezone. The action reports a failure if the read-back doesn't match.

For example:

```yaml
action: rct_power.set_inverter_time
data:
  config_entry_id: YOUR_CONFIG_ENTRY_ID
  timestamp: "{{ now().isoformat() }}"
```

The `rct_power.set_polling_interval` action changes and persists a polling
group's interval without reloading the integration. Supported groups are
`very_frequent`, `frequent`, `infrequent`, and `static`. A poll already
scheduled keeps its current timing; subsequent polls use the new interval.
For example, set the very-frequent group to 5 seconds while surplus charging:

```yaml
action: rct_power.set_polling_interval
data:
  config_entry_id: YOUR_CONFIG_ENTRY_ID
  polling_group: very_frequent
  interval_seconds: 5
```

Set `interval_seconds` back to `30` when charging ends.

Only lower the very frequent polling interval (for example, to `5` seconds) after
disabling entities you do not need. See [Reducing communication
load](#reducing-communication-load). For a PV-surplus EV charging setup, use
the action above to switch between 5 seconds while charging and 30 seconds when
inactive.

## Usage with the built-in energy dashboard

You can use the entities provided by this integration on Home Assistant's
built-in energy dashboard. For that purpose, navigate to "Configuration" ->
"Energy" and choose the following entities.

Please note that the entity names in your installation are prefixed with the
inverter name chosen during installation of the integration, so interpret the
entity names mentioned below to be entity name suffixes.

Also note that after configuration the energy dashboard might take several hours
to show any data, because Home Assistant calculates the underlying statistics
only on an hourly basis.

Grid Energy, Consumer Energy Consumption, and other Energy Production
entities for Day, Month, and Year are disabled by default. Grid Energy
Production Total is also disabled; its Absolute Total variant remains enabled.
Other Total entities remain enabled. You can enable these from Settings >
Devices & services > Entities if you need them. Generator A and B voltage
entities are also disabled by default and can be enabled there.

### Electricity grid

| Configuration item | Entity name                             | Note                                                   |
| ------------------ | --------------------------------------- | ------------------------------------------------------ |
| Grid consumption   | `Grid Energy Consumption Total`         |                                                        |
| Return to grid     | `Grid Energy Production Absolute Total` | Make sure to use the "Absolute" variant of this entity |

### Solar panels

You can configure the two generator strings A and B separately or combined
depending on your preference.

#### Separate generator strings

| Configuration item | Entity name                           |
| ------------------ | ------------------------------------- |
| Solar Production   | `Generator A Energy Production Total` |
| Solar Production   | `Generator B Energy Production Total` |

#### Combined generator strings

| Configuration item | Entity name                              |
| ------------------ | ---------------------------------------- |
| Solar Production   | `All Generators Energy Production Total` |

### Home Battery Storage

| Configuration item                                 | Entity name             |
| -------------------------------------------------- | ----------------------- |
| Battery systems - Energy going into the battery    | `Battery Stored Energy` |
| Battery systems - Energy coming out of the battery | `Battery Used Energy`   |

## Most commonly used entities

:warning: The interpretations might be incorrect due to a lack of official documentation.

### Polling configuration

These read-only diagnostic sensors show the configured polling interval for
each group in seconds. They update when an interval option changes. A poll
already scheduled keeps its current timing; subsequent polls use the new interval.

| Entity name                       | Unit | Description                                         | Polling frequency |
| --------------------------------- | ---- | --------------------------------------------------- | ----------------- |
| Very Frequent Polling Interval    | s    | configured interval for the very-frequent group    | configuration     |
| Frequent Polling Interval         | s    | configured interval for the frequent group         | configuration     |
| Infrequent Polling Interval       | s    | configured interval for the infrequent group       | configuration     |
| Static Polling Interval           | s    | configured interval for the static group           | configuration     |

### Communication

| Entity name          | Unit | Description                                                       | Polling frequency |
| -------------------- | ---- | ----------------------------------------------------------------- | ----------------- |
| Communication Status |      | `online`, `offline`, or `stale`; derived from API and HTTP checks | derived           |

### Grid

| Entity name                                  | Unit | Description                                                                                      | Polling frequency |
| -------------------------------------------- | ---- | ------------------------------------------------------------------------------------------------ | ----------------- |
| Island Flag                                  |      | the raw numeric flag reported by the inverter; value meanings are not yet established            | frequent          |
| Grid Frequency                               | Hz   | the instantaneous overall grid frequency                                                         | frequent          |
| Grid Frequency P1/P2/P3                      | Hz   | the instantaneous grid frequency on phase 1/2/3                                                  | frequent          |
| Grid Power                                   | W    | the instantaneous power consumed from (`> 0`) or fed into (`< 0`) the grid                       | very frequent     |
| Grid Power (External Sensors)                | W    | the external-sensor grid-power reading used by the RCT App; disabled by default                  | very frequent     |
| Grid Power P1/P2/P3                          | W    | the instantaneous power consumed from or fed into the grid on phase 1/2/3                        | frequent          |
| Grid Voltage P1/P2/P3                        | W    | the instantaneous grid voltage on phase 1/2/3                                                    | frequent          |
| Grid Energy Consumption Day/Month/Year/Total | Wh   | the cumulative energy consumed from the grid                                                     | infrequent        |
| Grid Energy Production Day/Month/Year/Total  | Wh   | the cumulative energy fed into the grid; all periods and non-absolute Total disabled by default  | infrequent        |
| Grid Energy Production Absolute Total        | kWh  | the absolute value of the cumulative energy fed into the grid since installation                 | infrequent        |
| Grid Maximum Feed Power                      | W    | the maximum power the inverter is configured to feed into the grid                               | static            |
| Max. Battery to Grid Power                   | W    | the configured maximum battery power to the grid                                                 | infrequent        |
| Max. Compensation Power                      | W    | the configured compensation power limit; Factory-level access only                               | static            |
| Required Compensation Power                  | W    | the compensation power requested by the inverter; Factory-level access only; disabled by default | frequent          |
| Available Compensation Power                 | W    | the compensation power available to the inverter; Factory-level access only; disabled by default | frequent          |
| Grid Power Offset                            | W    | the configured grid power offset; Factory-level access only                                      | static            |

### Battery

Battery management details, charge/discharge totals, charge capacity, cycles,
efficiency, and state of health are in Home Assistant's **Diagnostic** section.

| Entity name                                | Unit | Description                                                                   | Polling frequency |
| ------------------------------------------ | ---- | ----------------------------------------------------------------------------- | ----------------- |
| Battery Management System Serial Number    |      | the serial number reported by the battery management system                   | static            |
| Battery Management System Software Version |      | the software version reported by the battery management system                | static            |
| Battery Charge Total                       | Ah   | the cumulative amp-hours charged into the battery                             | infrequent        |
| Battery Discharge Total                    | Ah   | the cumulative amp-hours discharged from the battery                          | infrequent        |
| Battery Power                              | W    | the instantaneous power consumed from (`> 0`) or fed into (`< 0`) the battery | very frequent     |
| Battery Current                            | A    | the instantaneous current flowing from or to the battery                      | frequent          |
| Battery Voltage                            | V    | the instantaneous voltage of the battery; disabled by default                 | frequent          |
| Battery Maximum Charging Voltage           | V    | the maximum charging voltage reported by the battery; disabled by default     | frequent          |
| Battery Minimum Discharging Voltage        | V    | the minimum discharging voltage reported by the battery; disabled by default  | frequent          |
| Battery Maximum Discharging Current        | A    | the maximum discharging current reported by the battery                       | frequent          |
| Battery Temperature                        | °C   | the instantaneous temperature of the battery                                  | frequent          |
| Battery Charge Capacity                    | Ah   | the battery's charge capacity                                                 | infrequent        |
| Battery Cycles                             |      | the recorded full charge/discharge cycles of the battery                      | infrequent        |
| Battery State of Charge                    | %    | the instantaneous state of charge of the battery                              | frequent          |
| Battery State of Health                    | %    | the estimated state of health of the battery; disabled by default             | infrequent        |
| Battery Stored Energy                      | Wh   | the cumulative energy fed into the battery                                    | frequent          |
| Battery Used Energy                        | Wh   | the cumulative energy consumed from the battery                               | frequent          |
| Battery Maximum Charging Current           | A    | the charging current currently allowed by the BMS                             | frequent          |
| Battery Efficiency                         | %    | the ratio of used to stored energy                                            | infrequent        |

### Battery towers, modules and cells

An inverter can have two battery towers. The second tower shows up as a
separate device called "Battery Tower 2". Entities of the second tower are
prefixed with `Battery Tower 2` instead of `Battery`.

The second tower additionally has its own pack values: `Battery Tower 2 State
of Charge`, `Voltage`, `Current`, `Temperature`, `Charge Capacity`, `State of
Health` and `Maximum Charging/Discharging Current`.

The battery connection sensors, tower-level cell-health summaries below, and
all entities listed per module are in **Diagnostic**.
All module-specific entities are disabled by default. Tower-level cell voltage
spread, max cell resistance, and weakest cell deviation are also disabled by
default. State of Health for both towers is disabled by default.

| Entity name                           | Unit | Description                                                                        | Polling frequency |
| ------------------------------------- | ---- | ---------------------------------------------------------------------------------- | ----------------- |
| Battery Max/Min Cell Voltage          | V    | the highest/lowest cell voltage of the tower as reported by its BMS                | frequent          |
| Battery Max/Min Cell Temperature      | °C   | the highest/lowest cell temperature of the tower as reported by its BMS            | frequent          |
| Battery Module N Serial Number        |      | the serial number of module N; second-tower names use the `Battery Tower 2` prefix | static            |
| Battery Module N Cycles               |      | the recorded cycles of module N                                                    | infrequent        |
| Battery Module N Max Cell Voltage     | V    | the highest cell voltage of module N, all cells in the attributes                  | infrequent        |
| Battery Module N Min Cell Voltage     | V    | the lowest cell voltage of module N                                                | infrequent        |
| Battery Module N Mean Cell Voltage    | V    | the mean cell voltage of module N                                                  | infrequent        |
| Battery Module N Cell Voltage Spread  | mV   | the difference between the highest and lowest cell voltage of module N             | infrequent        |
| Battery Module N Max Cell Temperature | °C   | the highest cell temperature of module N                                           | infrequent        |
| Battery Module N Min Cell Temperature | °C   | the lowest cell temperature of module N                                            | infrequent        |
| Battery Module N Max Cell Resistance  | mΩ   | the highest internal cell resistance of module N, all cells in attributes          | static            |
| Battery Module N Mean Cell Resistance | mΩ   | the mean internal cell resistance of module N                                      | static            |

Each tower also has five sensors summarizing all of its cells, meant for
tracking cell health over months (they keep long-term statistics):

| Entity name                           | Unit | Description                                                                          | Polling frequency |
| ------------------------------------- | ---- | ------------------------------------------------------------------------------------ | ----------------- |
| Battery Cell Voltage Spread           | mV   | the difference between the highest and lowest cell of the tower; disabled by default | infrequent        |
| Battery Weakest Cell Deviation        | mV   | how far the lowest cell is below the tower's median cell; disabled by default        | infrequent        |
| Battery Max Cell Resistance           | mΩ   | the highest internal cell resistance of the tower; disabled by default               | static            |
| Battery Max Cell Resistance Deviation | %    | how much the highest cell resistance exceeds the tower's median; disabled by default | static            |
| Battery Flagged Cells                 |      | how many cells report a non-zero status byte, see below                              | infrequent        |

Their attributes `module_cell_voltages` and `module_cell_resistances` hold all
cells of the tower (one list per module), which is enough to draw a heatmap
with a markdown card.

#### Tower connection, balancing and calibration

The balancing and calibration status, calibration schedule, and SOC targets
apply to the inverter's complete battery setup, so their entities belong to the
inverter device rather than an individual battery tower.

| Entity name                  | Type          | Description                                                                                            | Polling frequency |
| ---------------------------- | ------------- | ------------------------------------------------------------------------------------------------------ | ----------------- |
| Battery (Tower 2) Connection | binary sensor | off when the tower voltage differs from the battery voltage measured by the inverter by 10 V or more   | frequent          |
| Battery Balancing            | binary sensor | the balancing bit of the battery status; associated with the inverter device                           | frequent          |
| Battery Calibration          | binary sensor | on during either calibration phase reported by the battery status; associated with the inverter device | frequent          |

All towers of an inverter sit on the same DC bus, so a connected tower has
practically the bus voltage. When the BMS opens the contactor of a tower (for
example because it is deeply discharged) the tower keeps reporting its own
voltage, which then drifts away from the bus, and its cell data usually reads
as zeros. The `tower_voltage`, `bus_voltage` and `voltage_difference`
attributes show the values behind the decision. Without a reading the
connection is unknown.

The meaning of the per-cell status byte is not documented. It was 0 for every
cell in all snapshots so far, which were all taken on the flat part of the LFP
curve. It is expected to flag cells the BMS is balancing near the top of the
charge, e.g. during the calibration charge (`Next Battery Calibration Date`).
`Battery Flagged Cells` counts those cells and keeps long-term statistics, the
`flagged_cells` attribute lists their positions and raw status bytes.

The per-cell values (`cell_voltages`, `cell_temperatures`, `cell_status`,
`cell_resistances`) are exposed as attributes and are not recorded in the
history database. The lists are indexed by cell position, a cell without a
valid reading is `null`.

### Household consumers and producers

| Entity name                                      | Unit | Description                                                                    | Polling frequency |
| ------------------------------------------------ | ---- | ------------------------------------------------------------------------------ | ----------------- |
| Consumer Energy Consumption Day/Month/Year/Total | Wh   | the signed cumulative energy reported for household consumption (any source)   | infrequent        |
| Consumer Power                                   | W    | the instantaneous power consumed by the household                              | frequent          |
| Consumer Power P1/P2/P3                          | W    | the instantaneous power consumed by the household on phase 1/2/3               | frequent          |
| External Energy Production Day/Month/Year/Total  | Wh   | the signed cumulative energy reported for the external producer (if installed) | infrequent        |
| External Generator S0 Power                      | W    | the instantaneous power produced by external device connected to S0 in         | frequent          |

### Photovoltaic generators

| Entity name                                        | Unit | Description                                                           | Polling frequency |
| -------------------------------------------------- | ---- | --------------------------------------------------------------------- | ----------------- |
| Generator A/B Connected                            |      | whether the corresponding generator input is reported as connected    | frequent          |
| Generator A/B MPP Fixed Voltage                    | V    | the fixed voltage configured for the corresponding MPP tracker        | frequent          |
| Generator A/B MPP Search Step                      |      | the search step reported by the corresponding MPP tracker             | frequent          |
| Generator A/B MPP Rescan Correction                |      | the correction reported for the corresponding MPP rescan              | frequent          |
| Generator A Energy Production Day/Month/Year/Total | Wh   | the cumulative energy produced by generator string A                  | infrequent        |
| Generator B Energy Production Day/Month/Year/Total | Wh   | the cumulative energy produced by generator string B                  | infrequent        |
| All Generators Energy Production Total             | Wh   | the sum of the cumulative energy produced by both generator strings   | infrequent        |
| Generator A Power                                  | W    | the instantaneous power produced by generator string A                | frequent          |
| Generator B Power                                  | W    | the instantaneous power produced by generator string B                | frequent          |
| All Generators Power                               | W    | the sum of the instantaneous power produced by both generator strings | frequent          |
| Generator A Voltage                                | V    | the instantaneous voltage produced by generator string A              | frequent          |
| Generator B Voltage                                | V    | the instantaneous voltage produced by generator string B              | frequent          |
| Generator Maximum Power                            | W    | the configured combined maximum power of both generator strings       | static            |
| Insulation Resistance                              | Ohm  | disabled by default                                                   | frequent          |
| Insulation Resistance Positive/Negative Input      | Ohm  | disabled by default                                                   | frequent          |
| Minimum Insulation Resistance                      | Ohm  | disabled by default                                                   | frequent          |

### Inverter

Home Assistant places these inverter status and information entities in the
**Diagnostic** section: Inverter Status, Battery State of Charge Low/High Target
(disabled by default), Battery Converter Maximum Charging/Discharging Current,
Battery External Power, Next Battery Calibration Date, Inverter Device Name,
Generator Maximum Power, Grid Maximum Feed Power, Max. Battery to Grid Power,
External Power Reduction, Core Temperature, both heat-sink temperatures,
Generator A/B connection and MPP settings (disabled by default), Inverter DC
Start Voltage (disabled by default), all insulation-resistance entities
(disabled by default), Inverter Serial Number, Inverter Software Version, Date
of Last Update (disabled by default), Faults, Battery Status, Network Mode, and
Master IP Address (available only when Network Mode is Slave). The Allow
External Power binary sensor and Battery Balancing/Calibration binary sensors
are also in **Diagnostic**. Writable switch and number controls remain in
**Configuration**.

| Entity name                                     | Unit | Description                                                                                                                                           | Polling frequency |
| ----------------------------------------------- | ---- | ----------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------- |
| Inverter Battery Voltage                        | V    | the instantaneous battery voltage measured by the inverter; disabled by default                                                                       | frequent          |
| Inverter Device Name                            |      | the device name reported by the inverter                                                                                                              | static            |
| Inverter Status                                 |      | the inverter operating state reported by `prim_sm.state`                                                                                              | frequent          |
| Network Mode                                    |      | the network mode: Standalone, Master, or Slave                                                                                                        | static            |
| Master IP Address                               |      | the IP address of the master unit; available only when Network Mode is Slave                                                                          | static            |
| Inverter AC Power                               | W    | the low-pass-filtered AC power transmitted by the inverter                                                                                            | frequent          |
| Inverter Energy Production Day/Month/Year/Total | Wh   | the signed cumulative energy reported for inverter production                                                                                       | infrequent        |
| Inverter Power P1/P2/P3                         | W    | the low-pass-filtered power consumed or generated by the inverter                                                                                     | frequent          |
| Maintenance charge power                        | W    | the configured maintenance charge power; Factory-level write access only (default: 100 W)                                                             | infrequent        |
| Power Sensor Phase 1/2/3 Offset Correction      |      | the power sensor offset correction reported for the corresponding phase                                                                               | static            |
| Power Sensor Phase 1/2/3 Gain Correction        |      | the power sensor gain correction factor for the corresponding phase                                                                                   | static            |
| Inverter Serial Number                          |      | the serial number of the inverter                                                                                                                     | static            |
| Inverter Software Version                       |      | the software version reported by the inverter                                                                                                         | infrequent        |
| RS485 Modbus Mode                               |      | whether RS485 is configured as Modbus master or slave                                                                                                 | infrequent        |
| Date of Last Update                             |      | the date and time of the inverter's last update; disabled by default                                                                                  | infrequent        |
| Inverter DC Start Voltage                       | V    | the configured DC voltage at which the inverter starts; disabled by default                                                                           | static            |
| Faults                                          |      | a bitmask of the failures reported by the inverter                                                                                                    | frequent          |
| Core Temperature                                | °C   | the instantaneous temperature of the invertor core                                                                                                    | frequent          |
| Heat Sink Temperature                           | °C   | the instantaneous temperature of the invertor heat sink                                                                                               | frequent          |
| Heat Sink (battery actuator) Temperature        | °C   | the instantaneous temperature of the battery actuator heat sink                                                                                       | frequent          |
| Battery Minimum State of Charge                 | %    | the configured minimum state of charge for regular operation                                                                                          | frequent          |
| Battery Minimum State of Charge (Island)        | %    | the minimum state of charge to maintain as an island backup                                                                                           | frequent          |
| Battery Maximum State of Charge                 | %    | the configured maximum state of charge for battery-life optimization                                                                                  | frequent          |
| Battery Status                                  |      | the current battery status; associated with the inverter device                                                                                       | frequent          |
| Battery State of Charge Target                  | %    | the state of charge of the battery aimed for by the system; when Network Mode is Slave, changed readings are re-requested and only the repeat is used | frequent          |
| Battery State of Charge Low Target              | %    | the lower state-of-charge target reported by the battery; disabled by default                                                                         | frequent          |
| Battery State of Charge High Target             | %    | the upper state-of-charge target reported by the battery; disabled by default                                                                         | frequent          |
| Battery State of Charge Strategy                |      | the inverter-reported SOC strategy as an enum label, including modes not offered for selection                                                        | infrequent        |
| Battery State of Charge Constant Target         | %    | the configured SOC target while the strategy is Constant                                                                                              | frequent          |
| Battery External Power                          | W    | the configured battery power while the strategy is External                                                                                           | infrequent        |
| Next Battery Calibration Date                   |      | the date and time of the next planned battery calibration                                                                                             | infrequent        |
| Battery Calibration Interval                    | d    | how often the inverter runs a calibration charge                                                                                                      | static            |
| Battery Calibration Charge Power                | W    | the charging power used for the calibration; configurable from 0 to 6,000 W                                                                           | static            |
| Battery Converter Maximum Charging Current      | A    | the configured converter charge-current limit; Factory-level write access only                                                                        | infrequent        |
| Battery Converter Maximum Discharging Current   | A    | the configured converter discharge-current limit; Factory-level write access only                                                                     | infrequent        |

### Reducing communication load

When you disable a sensor in Home Assistant, the integration stops requesting
the corresponding value from the inverter after it is reloaded, unless another
enabled entity also needs that value. Some entities combine or derive their
data from values used by other entities, so those requests remain while they
are still needed.

The inverter's communication unit is known to be not very robust. Too many
requests can cause communication to freeze. Disabling sensors you do not use
reduces the communication load and may make shorter polling intervals
practical.

After disabling sensors, reload the integration for the change to take effect:

1. In Home Assistant, open **Settings** > **Devices & services** > **Integrations**.
2. Find the RCT Power integration entry for the inverter and open its three-dot menu.
3. Select **Reload**.

### Limiting the inverter output

The integration only reads from the inverter when its Write Access Level is
`None`. To limit the output, open the options of the inverter that controls the
plant and has the grid power meter attached (the master in a master/slave setup)
and select `Service`. You will be asked for the Service password when changing
the access level.
This adds the entity `number.<prefix>_external_power_reduction`
(`buf_v_control.power_reduction`), which limits the inverter to a percentage of
the solar plant peak power ("Generator Maximum Power"); 100 % means no
reduction.

Writing the feed-in limit in W (`buf_v_control.power_reduction_max_solar_grid`)
is not offered: the inverter accepts the value but it has no effect on the
output. It is still shown as the "Grid Maximum Feed Power" sensor.

The value is only written when it changes and the value read back from the
inverter is shown in the entity and the "External Power Reduction" sensor.
Avoid changing it every few seconds from an automation.

The `sensor.<prefix>_max_battery_to_grid_power` entity reports
`p_rec_lim[1]`. Select `Service` write access to add the matching
`number.<prefix>_max_battery_to_grid_power` entity, which sets the limit from
-6,000 to 6,000 W in 1 W steps.

The `sensor.<prefix>_rs485_modbus_mode` entity reports whether the inverter's
RS485 interface is configured as `Modbus master` or `Modbus slave`. To change
the mode, select `Service` write access. This adds
`select.<prefix>_rs485_modbus_mode`.

### Factory-level settings

Factory-level write access adds the
`number.<prefix>_power_sensor_phase_1_offset_correction`,
`number.<prefix>_power_sensor_phase_2_offset_correction`, and
`number.<prefix>_power_sensor_phase_3_offset_correction` entities. They set
the corresponding phase power offsets from 0 to 50 in steps of 1. The phase
power gain correction sensors remain read-only.

It also adds the `sensor.<prefix>_grid_power_offset` and
`number.<prefix>_grid_power_offset` entities for `grid_power_offset`. The
number sets the offset from -50 to 50 W in 1 W steps; positive values charge
the battery from the grid.

Factory-level write access also exposes
`sensor.<prefix>_max_compensation_power` and
`number.<prefix>_max_compensation_power` for `p_rec_lim[0]`. Both are polled
statically; the number sets the limit from 0 to 10,100 W in 1 W steps.

The Factory-level-only `sensor.<prefix>_required_compensation_power` and
`sensor.<prefix>_available_compensation_power` entities report
`p_rec_req[0]` and `p_rec_available[0]`. They are polled frequently and
disabled by default; enable either sensor in Home Assistant to use it.

### Controlling the battery

With Factory-level write access selected, the inverter-owned battery converter
charge and discharge current limit sensors report `acc_conv.i_charge_max` and
`acc_conv.i_discharge_max`.
Their corresponding `number.<prefix>_battery_converter_maximum_charging_current`
and `number.<prefix>_battery_converter_maximum_discharging_current` entities
set the limits from 1 to 25 A in 1 A steps (default: 25 A). These sensors are
polled infrequently.

With Factory-level write access selected,
`sensor.<prefix>_maintenance_charge_power` reports
`power_mng.soc_charge_power`, and
`number.<prefix>_maintenance_charge_power` sets it in W (100–4,000 W, 100 W
steps). When the battery's SOC falls below 5%, the inverter charges it at
least at this power. If solar power is insufficient, it draws the difference
from the grid, regardless of whether external power is enabled.

Every inverter keeps its own battery settings, a slave does not take them
from the master. Select `Service` write access in the options of each inverter
with a battery to get:

- `number.<prefix>_battery_calibration_charge_power`
  (`power_mng.calib_charge_power`) sets battery calibration charge power from
  0 to 6,000 W in 1 W steps.
- `select.<prefix>_battery_state_of_charge_strategy` (`power_mng.soc_strategy`)
  chooses how the inverter sets the battery SOC target: `Internal` (the
  default, based on the solar forecast), `Constant`, `External`, `Schedule` or
  the undocumented `SOC target = SOC`. `Middle battery voltage` is reported by
  the read-only sensor but is not offered by the select; the select shows
  `unknown` when the inverter is set to this mode.
- `number.<prefix>_battery_state_of_charge_constant_target`
  (`power_mng.soc_target_set`) is the SOC target in % while the strategy is
  `Constant`.
- `number.<prefix>_battery_minimum_state_of_charge` (`power_mng.soc_min`)
  sets the minimum SOC in % for regular operation.
- `number.<prefix>_battery_maximum_state_of_charge` (`power_mng.soc_max`)
  sets the maximum SOC in %.
- `number.<prefix>_battery_external_power` (`power_mng.battery_power_extern`)
  is the battery power in W while the strategy is `External`; positive values
  discharge and negative values charge the battery. Charging from the grid with
  more than the maintenance charge power also requires
  `switch.<prefix>_allow_external_power` (`power_mng.use_grid_power_enable`) to
  be on. This switch is available on the master with `Service` write access.

The inverter keeps the strategy until it is changed again, so switch
back to `Internal` to return control to the inverter. Calibration and balancing
still charge the battery to 100 % regardless of the strategy.

## Contributions are welcome!

If you want to contribute to this please read the [Contribution guidelines](CONTRIBUTING.md)

## Credits

The initial integration was created by [@weltenwort](https://github.com/weltenwort). This repository is based on [@kubrtcb](https://github.com/kubrtcb)'s [fork](https://github.com/kubrtcb/home-assistant-rct-power-integration), which I chose because it already included write support and supports dual battery tower setups.

This would have been a lot more difficult if not for [@svalouch](https://github.com/svalouch)'s [`python-rctclient`](https://github.com/svalouch/python-rctclient) library. Thank you!

This project was generated from [@oncleben31](https://github.com/oncleben31)'s [Home Assistant Custom Component Cookiecutter](https://github.com/oncleben31/cookiecutter-homeassistant-custom-component) template.

Code template was mainly taken from [@Ludeeus](https://github.com/ludeeus)'s [integration_blueprint][integration_blueprint] template

---

[integration_blueprint]: https://github.com/custom-components/integration_blueprint
[black]: https://github.com/psf/black
[black-shield]: https://img.shields.io/badge/code%20style-black-000000.svg?style=for-the-badge
[buymecoffee]: https://www.buymeacoffee.com/weltenwort
[buymecoffeebadge]: https://img.shields.io/badge/buy%20me%20a%20coffee-donate-yellow.svg?style=for-the-badge
[commits-shield]: https://img.shields.io/github/commit-activity/y/weltenwort/home-assistant-rct-power-integration.svg?style=for-the-badge
[commits]: https://github.com/weltenwort/home-assistant-rct-power-integration/commits/main
[hacs]: https://hacs.xyz
[hacsbadge]: https://img.shields.io/badge/HACS-Default-orange.svg?style=for-the-badge
[discord]: https://discord.gg/Qa5fW2R
[discord-shield]: https://img.shields.io/discord/330944238910963714.svg?style=for-the-badge
[exampleimg]: example.png
[forum-shield]: https://img.shields.io/badge/community-forum-brightgreen.svg?style=for-the-badge
[forum]: https://community.home-assistant.io/
[license-shield]: https://img.shields.io/github/license/weltenwort/home-assistant-rct-power-integration.svg?style=for-the-badge
[maintenance-shield]: https://img.shields.io/badge/maintainer-%40weltenwort-blue.svg?style=for-the-badge
[pre-commit]: https://github.com/pre-commit/pre-commit
[pre-commit-shield]: https://img.shields.io/badge/pre--commit-enabled-brightgreen?style=for-the-badge
[releases-shield]: https://img.shields.io/github/release/weltenwort/home-assistant-rct-power-integration.svg?style=for-the-badge
[releases]: https://github.com/weltenwort/home-assistant-rct-power-integration/releases
[user_profile]: https://github.com/weltenwort
