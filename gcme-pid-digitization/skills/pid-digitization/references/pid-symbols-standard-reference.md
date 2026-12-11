# P&ID Symbols, Lines & Signals Standard Reference (ISA 5.1 / ISO 10628-2 / PIP PIC001 / IEC 62424)

Source: `https://deskely.com/resources/pid-symbols` (92 standard symbols across 10 categories). Use as the canonical taxonomy for symbol detection, line classification, and signal detection in `pid-digitization`.

## 1. Valves (12)
- `gate_valve` (plain bow-tie)
- `globe_valve` (bow-tie with solid center dot; also default for control-valve bypass manual valves)
- `ball_valve` (bow-tie with open center circle)
- `check_valve` (directional flow / flapper / arrow)
- `butterfly_valve` (diagonal line / disc across bow-tie or pipe)
- `plug_valve`
- `diaphragm_valve`
- `needle_valve`
- `angle_valve`
- `three_way_valve`
- `four_way_valve`
- `normally_closed_valve` (filled bow-tie or `NC` / `LC` mark)

## 2. Control & Actuated Valves (7)
- `control_valve` (diaphragm actuator dome on bow-tie, e.g. `PV`, `FV`, `LV`, `TV`)
- `motor_operated_valve` (`M` actuator)
- `solenoid_valve` (`S` actuator)
- `piston_actuated_valve`
- `hand_operated_valve` (`HV` / handwheel)
- `pressure_regulator` (self-regulating `PCV` / `PRV`)
- `shutdown_valve` (`ESD` / `SDV` / `XV`)

## 3. Safety Devices (3)
- `pressure_safety_valve` (`PSV` — right-angle triangle, bottom inlet, side outlet, spring slashes `///`)
- `rupture_disc` (`PSE` / `RD`)
- `flame_arrestor`

## 4. Pumps & Compressors (9)
- `centrifugal_pump` (incl. vertical can/barrel pumps: tall upright capsule, motor `M` on top), `positive_displacement_pump`, `gear_pump`, `screw_pump`
- `centrifugal_compressor`, `reciprocating_compressor`, `fan_or_blower`, `turbine`, `agitator` (`M`)

## 5. Vessels & Tanks (8)
- `vertical_vessel`, `horizontal_vessel`, `column`, `cone_roof_tank`, `floating_roof_tank`, `sphere`, `open_tank`, `silo_or_hopper`

## 6. Heat Exchangers (6)
- `shell_and_tube_heat_exchanger`, `plate_heat_exchanger`, `air_cooler`, `fired_heater`, `cooling_tower`, `kettle_reboiler`

## 7. Filters & Strainers (4)
- `filter`, `y_strainer`, `basket_strainer`, `cyclone`

## 8. Instruments & Bubble Location (ISA 5.1, 19)
### Bubble Enclosure → Mounting Location
| Enclosure | Location / Function |
|---|---|
| Circle (plain) | Field-mounted instrument (e.g. `PI`, `PT`, `LT`, `FT`, `TT`) |
| Circle with solid horizontal line | Main control room, front of panel (e.g. `PIC`) |
| Circle with dashed horizontal line | Main control room, behind panel (e.g. `PY`) |
| Circle with double horizontal line | Local panel in the plant (e.g. `LIC`) |
| Circle inside a square | Shared display / DCS (e.g. `FIC`) |
| Diamond inside a square | PLC / safety logic function (e.g. `UY`) |
| Hexagon | Computer function (e.g. `FY`) |
| Diamond (`I`) | Interlock |

### Primary Elements & Gauges
- `pressure_gauge` (`PI`), `pressure_transmitter` (`PT`), `level_transmitter` (`LT`), `flow_transmitter` (`FT`), `temperature_transmitter` (`TT`), `level_gauge` (`LG`), `orifice_plate` (`FE`), `venturi`, `rotameter`, `magnetic_flow_meter` (`M`), `thermowell` (`TW`).
- Floating alarm/note tags (`PAH`, `PAL`, `TAH`, `TAL`, `LAH`, `LAL`, `CRIT`, `FF`, `GWR`, `COR`, `PWHT`) are **annotations**, NOT standalone instrument elements.

## 9. Line & Signal Types (11)
| Line Style | Classification | Process Pipe? |
|---|---|---|
| Heavy solid line | Major process line (`main`) | Yes |
| Thin solid line | Minor / utility process line (`aux`) | Yes |
| Solid line with `ET` / tracing | Heat-traced line (`PWHT` / `ET` / `ST`) | Yes |
| Double/jacketed line | Jacketed line | Yes |
| Dashed line (`- - - -`) | Electrical signal line (`electrical`) | No (`signal`) |
| Line with double slashes (`//`) | Pneumatic signal line (`pneumatic`) | No (`signal`) |
| Line with `L` / cross ticks | Hydraulic signal line (`hydraulic`) | No (`signal`) |
| Line with `X` marks | Capillary tube (`capillary`) | No (`signal`) |
| Dashed line with small circles (`-o-o-`) | Software / data link (`software` / `data_link`) | No (`signal`) |
| Line with circles (`---o---`) | Mechanical link (`mechanical`) | No (`signal`) |
| Sine / wavy line | Electromagnetic / sonic signal | No (`signal`) |

## 10. Piping, Fittings & Off-Page (13)
- `concentric_reducer`, `eccentric_reducer` (`FOT` / `FOB`), `flange`, `blind_flange`, `spectacle_blind` (`●○`/`○●`), `pipe_cap`, `expansion_joint`, `flexible_hose`, `steam_trap` (`T`), `sight_glass`, `drain`, `vent`
- `off_page_connector` (pointed/flat process arrows AND square/rectangular utility boxes: `F`=Flare, `CW`/`CWS`/`CWR`=Cooling Water, `MPS`/`HPS`/`LPS`=Steam, `CD`=Condensate, `PWD`/`WW`/`FD`=Drain, `N2`/`IA`/`PA`=Gas/Air + adjacent drawing number).
