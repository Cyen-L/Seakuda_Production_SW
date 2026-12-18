# Traceability Test System (BTS)

Desktop traceability and automated test execution application built with Tkinter.

For day-to-day production usage, see the operator guide: [README-OPERATOR.md](README-OPERATOR.md)

## This build is the engineer package

Since 2026-12-18 the engineer package on the bench IS this application, released as
`Seakuda BTS - Eng` (`build.bat eng`). It keeps the Manual and Configuration pages
and Debug Mode, runs with no database at all, and is the only place a rig is brought
up by hand. Seakuda Functional Test is the operator station and carries no engineer
mode of its own.

`build.bat` also writes a profile for every FT program this runner can execute:

    config/test_steps/<Type>-<Model>.csv
    config/limits/<Type>-<Model>.csv

They are generated from `apps/SkSB_FT/test_step` at build time by
`db/ops/sync_ft_programs.py`, so the bench runs the same step table the station will
run instead of a second copy that drifts. A program that uses an Action this runner
does not implement is skipped, and the build log names the program and the missing
Actions - a profile that cannot load is never shipped.

## Table Of Contents
- [Overview](#overview)
- [Quick Start](#quick-start)
- [Project Structure](#project-structure)
- [Architecture](#architecture)
- [Runtime Flow](#runtime-flow)
- [Configuration Reference](#configuration-reference)
- [Action And Evaluation Semantics](#action-and-evaluation-semantics)
- [Logging And Outputs](#logging-and-outputs)
- [Operator Workflow](#operator-workflow)
- [Troubleshooting](#troubleshooting)
- [Maintenance Notes](#maintenance-notes)
- [Roadmap Ideas](#roadmap-ideas)

## Overview
This project is designed to:
- Detect and connect instruments over Serial and VISA.
- Execute configurable multi-step test flows from CSV profiles.
- Evaluate responses against pass criteria and limits.
- Persist run summaries and detailed per-step results to CSV.

Core design layers:
- app/: Application composition, shared state, event bus, and services.
- ui/: Panels and widgets for operator workflows.
- domain/: Test and evaluation models.
- infrastructure/: Adapter layer for hardware and file I/O.
- config/: Runtime configuration data (devices, steps, limits).

## Quick Start
1. Activate your Python environment.
2. Install the pinned runtime dependencies:

```bash
python -m pip install -r requirements.txt
```

3. Verify configuration files exist:
     - config/devices.json
     - config/test_steps/*.csv
     - config/limits/*.csv
4. Start the app:

```bash
python main.py
```

## Project Structure

```text
BTS/
|- main.py
|- requirements.txt
|- tests/
|  |- test_regressions.py
|- app/
|  |- application.py
|  |- state.py
|  |- events.py
|  |- services/
|     |- device_manager.py
|     |- config_service.py
|     |- test_runner.py
|     |- mcp_service.py
|     |- history_service.py
|     |- expression_evaluator.py
|     |- persistence_api.py
|     |- device_types.py
|- ui/
|  |- main_window.py
|  |- panels/
|  |  |- connection.py
|  |  |- configuration.py
|  |  |- run.py
|  |  |- status.py
|  |  |- history.py
|  |  |- log.py
|  |- widgets/
|     |- connection_dialog.py
|     |- step_table.py
|     |- waiting_dialog.py
|- domain/
|  |- test_step.py
|  |- test_run.py
|  |- step_result.py
|  |- limit.py
|  |- criteria.py
|- infrastructure/
|  |- device_adapter.py
|  |- serial_adapter.py
|  |- visa_adapter.py
|  |- relay_adapter.py
|  |- relay_board.py
|  |- status_decoder.py
|  |- file_io.py
|- scripts/
|  |- example.py
|  |- check_efficiency.py
|- firmware/
|  |- rmc_relay_controller.ino
|- config/
|  |- devices.json
|  |- test_steps/*.csv
|  |- limits/*.csv
|- results/
|  |- history.csv
|  |- YYMMDDhhmmss-<ProductID>.csv
```

## Architecture

### Entry Point
main.py performs:
1. Resolve root directory.
2. Initialize Application(root_dir).
3. Start Tkinter event loop.

### Application Layer
- application.py wires all services, state, event handlers, UI, and shutdown flow.
- state.py holds thread-safe centralized state for:
    - connection
    - configuration
    - run lifecycle
- events.py provides decoupled publish/subscribe event communication.

### Service Layer
- device_manager.py: Port discovery, connection lifecycle, and adapter registry.
- config_service.py: CSV parsing and validation for steps and limits.
- test_runner.py: Worker thread orchestration and step execution.
- mcp_service.py: MCP2221 enable/disable, target probing, and register I/O.
- history_service.py: Save/load history and detailed run artifacts.
- expression_evaluator.py: Safe CALCULATE expression evaluation, step-reference resolution, and byte-packing helpers.

### UI Layer
- main_window.py: Notebook container.
- connection panel: Port table, connected-devices table, and connection controls.
- configuration panel: Profile preview and load.
- run panel: Metadata, start/stop, progress, live step table.
- history panel: Run history table.
- log panel: In-app log viewer by level.

## Runtime Flow

### 1. Startup
- App creates state, event bus, services, and all UI panels.
- App starts UI queue pump for safe cross-thread updates.

### 2. Device Discovery And Connection
- Operator clicks Refresh Ports.
- DeviceManager probes Serial + VISA resources and lists them in the Available Ports table.
- Operator clicks New Connection, picks a device type, and enters its parameters (port, baudrate, timeout, etc.).
- Each connection is auto-numbered (DMM1, DMM2, ...) and listed in the Connected Devices table. MCP is named "MCP".
- Operator may click Auto Connect instead, which refreshes the ports and connects every device whose detected manufacturer/model matches a known rule:

| Manufacturer | Model | Connected as |
| --- | --- | --- |
| ITECH | IT6154 | PSU |
| Arduino | Arduino Nano Every | RMC |
| Rigol Technologies | DM3058E | DMM |
| ITECH Ltd. | IT8702 | ELD |

- Auto Connect also recognises Arduino ports by their USB VID `0x2341` and connects them as `RMC` (`RMC1`, ...). The manufacturer/model of these ports is the OS friendly name (for example `USB Serial Device`), so they do not match the table row above.
- Auto Connect also connects the MCP2221 when its hardware is present, and probes PCAN_USBBUS1..9 for BPS units: command `0x0020` returns the model code — `4400`/`4500`/`4600`/`4700`/`4800` connect the unit as `BPS-48` and `1000`/`1100`/`1200`/`1300`/`1400`/`1500` as `BPS-12`; any other value leaves that channel alone. Duplicates get a `-2`, `-3`, ... suffix. Channels already used by a connected BPS and ports already used by a connected device are skipped, so clicking it again is safe.
- Auto Connect also connects any serial port whose USB descriptor contains `CH343` as an `RLB32` relay box (32 channels), and every attached 8-channel USB HID relay board by its programmed serial as `RLB8-1`, `RLB8-2`, ... (a board whose serial is already connected is skipped). The relay boards need `pyhid_usb_relay`, so nothing is found while it is not installed.
- Unrecognized devices are left alone; connect them with New Connection.

### 3. Configuration Load
- Operator selects a profile in Configuration tab.
- ConfigService parses:
    - config/test_steps/<name>.csv
    - config/limits/global.csv (optional)
    - config/limits/<name>.csv (optional)
- Parsed steps/limits are stored in app state.

### 4. MCP Monitoring
- MCP starts disabled.
- Operator adds a New Connection of type MCP2221 Board - MCP, which enables MCP detection with the configured I2C bus speed and register bytes.
- While connected, BTS periodically probes I2C addresses `0x55` and `0x08`.
- Disconnecting the MCP connection disables monitoring and closes the MCP2221.

### 5. Test Execution
- Operator fills metadata and clicks Start Test.
- Selective Run: type a printer-style step expression in the box next to the Selective Run button (for example `4-8,11-12` to run steps 4, 5, 6, 7, 8, 11 and 12) and click Selective Run. Only the matching steps are part of that run; an empty, malformed or unmatched expression is refused. Dependency checks still apply, so a selected step whose `RequiredPassSteps` were excluded from the run is skipped.
- TestRunnerService starts a single worker thread.
- Worker processes enabled steps:
    - dependency checks
    - action execution
    - response evaluation
    - progress update
    - event emission
- Final status is resolved as PASS, FAIL, or ABORTED.
- HistoryService writes output CSV files.

### 6. Stop And Shutdown
- Stop sets abort flag; worker exits at safe boundaries.
- App shutdown requests stop, closes devices/services, then exits UI.

## Configuration Reference

### devices.json
Fields:
- devices: Known instrument models used for serial-port identification (model, type, baud, timeout, port_type).

### Supported Device Types

The New Connection dialog offers these device types (defined in `app/services/device_types.py`):

| Code | Label | Parameters (defaults) |
|---|---|---|
| DMM | Digital Multimeter | Port, baudrate (9600), timeout (1) |
| UPS | Uninterruptible Power Supply | Port, baudrate (9600), timeout (1) |
| RLB | Relay Box | Serial (8-channel USB HID board) or Port (32-channel Modbus board), channels (8), slave address (1), baudrate (9600), read timeout (0.2), close-port-after-each-call (off) |
| PSU | Power Supply Unit | Port, baudrate (9600), timeout (1) |
| ELD | Electric Load | Port, baudrate (9600), timeout (1) |
| PWA | Power Analyzer | Port, baudrate (9600), timeout (1) |
| MCP | MCP2221 Board | I2C bus speed (100000), register bytes (1) |
| RMC | Relay Module Controller | Port, baudrate (115200), timeout (0.2) |
| BPS | Bidirectional Power Supply | CAN interface (pcan), CAN channel (PCAN_USBBUS1), device address (0), bitrate (250000), timeout (1) |

### RelayBox (RLB)
A RelayBox comes in two flavours, both driven by the same TOGGLE action:

- **8 channels — USB HID board** (dcttech USBRelay8 class, `VID 16c0 / PID 05df`): addressed by the **serial number programmed into the board** (up to 5 characters, for example `SkdR1`), so two boards on one rig stay distinguishable. Set Channels to 8; the Serial field lists the attached boards and also accepts a typed serial.
- **32 channels — Modbus RTU board** over a serial port (for example a CH343 COM port): set Channels to 32 plus slave address, baudrate, read timeout and close-port-after-each-call.

To use TOGGLE steps:

1. Connect the board (USB, or its serial port for the Modbus variant).
2. Open the Connection tab, click Refresh Ports (Modbus variant), then New Connection and choose Relay Box - RLB. Pick Channels, then the Serial (8-channel USB board) or Port (32-channel Modbus board) and the remaining parameters.
3. TOGGLE steps open/close relay channels. `all,ON` / `all,OFF` switches every channel of a USB board in a single frame. The step passes when the command executes successfully and records the read-back channel state as the response; it does not evaluate PassCriteria.

USB relay boards need the `pyhid_usb_relay` / `libusb` packages from `requirements.txt`; when they are missing the app still starts and only the relay connection fails.

### Relay Module Controller (RMC)

The RMC is an Arduino Nano Every that controls a single relay module (high power) and reads a temperature sensor over serial (115200 baud). BTS waits 1 second after connecting for the Arduino's serial port to initialize.

On Refresh Ports, serial ports are identified from their USB descriptor, so an Arduino shows up in the Available Ports table as "Arduino NANO Every" rather than "Unknown". When adding an RMC connection, the Arduino port (USB VID 0x2341) is automatically sorted to the top of the port dropdown and tagged `[Arduino]`.

Control it with existing actions (Device = the RMC connection, for example RMC1):

- `QUERY`, Command `ON<ch>` / `OFF<ch>` — turn relay channel 2-6 on/off (returns `OK <ch> ON` / `OK <ch> OFF`).
- `QUERY`, Command `TEMP` — read calibrated temperature (use PassCriteria like `10-40`).
- `QUERY`, Command `STATUS` — read all channel states.

The Arduino firmware lives at `firmware/rmc_relay_controller.ino`.

### Bidirectional Power Supply (BPS)

The BPS is a MEAN WELL BIC-2200 bidirectional power supply controlled over CANbus (PCAN-USB, 250k bitrate, device address 0-7). Add a New Connection of type BPS and set the CAN interface/channel/address.

Use BPS_WRITE / BPS_READ with raw register values (no scaling factor is applied):

- `BPS_WRITE`, Command `0x0000,1,1` — turn output on (1-byte command).
- `BPS_WRITE`, Command `0x0020,12000,2` — set charge voltage to 120 V (raw 12000, 2 bytes).
- `BPS_READ`, Command `0x0060,2` — read DC voltage (returns raw 12000 = 120 V).

The full command table (command codes and scaling factors) is in the BIC-2200 manual; see `infrastructure/bic2200.py`. The `pcan` interface requires the PCAN-Basic driver from PEAK.

### Scripting
SCRIPTING steps run Python scripts stored in the `scripts/` directory, in-process. The Command column uses the format `scriptname,arg1,arg2` where `scriptname` maps to `scripts/<scriptname>.py` (without the `.py` extension). The script can access the connected adapters through `device_manager`, read its arguments via `args` (or `sys.argv`), and write to the BTS log via `log(msg)`. Exit 0 (via `sys.exit(0)`) means PASS and any other exit code means FAIL. A missing script file fails the step. Because scripts run in-process, a script that hangs blocks the test run.

### Test Steps CSV
Path: config/test_steps/<name>.csv

Expected columns:
- Step: Integer step number.
- Enabled: 1 or 0.
- Device: Connected device name (for example DMM1, UPS1, RLB1) or MCP.
- Action: WRITE, READ, READ_UPS, QUERY, SLEEP, WAIT, WAIT_UPS, MCP_READ, MCP_WRITE, CALCULATE, TO_BYTE, PACK_FLOAT, COMPARE, TOGGLE, SCRIPTING.
- Command: Instrument command string or sleep seconds.
- ResponseFormat: Optional labels/units.
- RequiredPassedStep: Optional dependency step list.
- OnFail: STOP, RUN, or FINAL.
- PassCriteria: Optional criteria list.
- DelaySec: Optional post-step delay (non-SLEEP actions).
- OnDisplay: 1 or 0.
- TestItem, TestDescription: Free-text metadata.

Detailed behavior by column:

| Column | Required | Accepted values / format | Runtime behavior |
|---|---|---|---|
| Step | Yes | Positive integer (for example 1, 2, 3) | Used as step identifier in UI/history and dependency checks. |
| Enabled | Yes | 1 or 0 | 1 executes the step. 0 ignores the step completely. |
| Device | Depends on Action | Connected device name (for example DMM1, UPS1, RLB1) or MCP | Resolved by DeviceManager before READ/QUERY/WRITE and MCP actions. Can be empty for SLEEP, CALCULATE, COMPARE, and SCRIPTING. |
| Action | Yes | WRITE, READ, READ_UPS, QUERY, SLEEP, WAIT, WAIT_UPS, MCP_READ, MCP_WRITE, CALCULATE, TO_BYTE, PACK_FLOAT, COMPARE, TOGGLE, SCRIPTING | Selects executor branch and parsing rules for Command/PassCriteria. READ_UPS and WAIT_UPS require Device=UPS. TOGGLE requires Device=RLB. |
| Command | Usually yes | Action-specific text | WRITE: command to send. QUERY: query command. READ: usually empty. READ_UPS: a raw UPS packet field such as soc or Vac_rms_raw, or a processed field such as ups_ac_v. Raw fields return their signed 16-bit packet word; processed fields return engineering values. SLEEP: seconds (float). WAIT: query_cmd,timeoutSec. WAIT_UPS: field,timeoutSec. MCP_READ: addr,reg,len,reg_byte_order. MCP_WRITE: addr,reg,data,reg_byte_order. CALCULATE: safe expression using prior-step references such as =([4]*2)/[5] or =([64:1]/[63:1]). The optional one-based index selects a numeric measurement from a multi-value step. Supported CALCULATE functions: IF, MIN, MAX, ABS. Supported boolean operators in conditions: AND, OR, NOT. TO_BYTE: data,length,byteorder,signed. PACK_FLOAT: format,data. COMPARE: logical comparison between prior-step references such as [4]<[5]. TOGGLE: channel,ON or channel,OFF (for example 1,ON or 2,OFF) to open/close a RelayBox (RLB) relay channel; response records the channel state (True/False). SCRIPTING: scriptname,arg1,arg2 to run scripts/<scriptname>.py as a subprocess. |
| ResponseFormat | Optional | Comma-separated labels such as Voltage:V,Current:A or Make,Model,Serial | Used as display labels for parsed response values in run table/history. |
| RequiredPassedStep | Optional | Empty, single step number, or comma list (for example 11 or 4,5) | If any required step is missing or not PASS, this step is marked FAIL with dependency message and is not executed. |
| OnFail | Optional | STOP, RUN, or FINAL (default STOP when empty) | STOP: on FAIL terminate early with FAIL status. RUN: continue on FAIL. FINAL: teardown step, runs after the main test regardless of outcome; its FAIL only logs a WARNING and does not affect the run result. |
| PassCriteria | Optional but needed for pass/fail checks | String mode: ==text. Numeric expression mode: >=1, <=2, >=1&<=2, 1-2, 1 to 2, =>1, =<2. Named limit mode: LimitName from limits CSV. Multi-value responses use comma-separated criteria list. COMPARE accepts an optional float tolerance here, such as 0.001 or Tol=0.001. | Empty criteria returns N/A. Otherwise criteria count must match response value count. COMPARE uses the first non-empty PassCriteria token as tolerance and defaults to 0. |
| DelaySec | Optional | Float seconds >= 0 | Extra delay applied after non-SLEEP action completes. |
| OnDisplay | Optional | 1 or 0 | 1 shows this step row in Run table. 0 hides row but step still executes and affects progress/result/history. |
| TestItem | Optional | Free text | Displayed in Run table and saved in details CSV. |
| TestDescription | Optional | Free text | Displayed in Run table and saved in details CSV. |

Processed `READ_UPS` commands are `ups_state`, `ups_ac_v`, `ups_ac_p`, `ups_mb_soc`, `ups_mb_v`, `ups_mb_i`, `ups_bb_v`, `ups_bb_i`, `ups_vlv`, `ups_vhv`, `ups_temp_tf`, `ups_mb_tcell`, `ups_mb_tint`, `ups_mb_vcellmax`, `ups_mb_vcellmin`, `ups_bb_tcell`, `ups_bb_tint`, `ups_bb_vcellmax`, and `ups_bb_vcellmin`. Values with a scale factor are rounded to one decimal place. Every raw field, including `UPS_ST_raw`, remains supported for diagnostic profiles.

Test Steps CSV example header:

Step,Enabled,Device,Action,Command,ResponseFormat,RequiredPassedStep,OnFail,PassCriteria,DelaySec,OnDisplay,TestItem,TestDescription

WAIT example:
- Action: WAIT
- Command: :MEASure:VOLTage:DC?,5
- PassCriteria: >=-1
- Behavior: query every 1 second; PASS when criteria matches; FAIL on timeout.

For `WAIT` and `WAIT_UPS`, set the timeout value to `0` to wait indefinitely until PassCriteria matches or the test run is stopped.

### Writing Rules And Examples

#### Complete example profile

```csv
Step,Enabled,Device,Action,Command,ResponseFormat,RequiredPassedStep,OnFail,PassCriteria,DelaySec,OnDisplay,TestItem,TestDescription
1,1,PSU,WRITE,*RST,,,,RUN,,0.1,1,Reset PSU,Reset the power supply
2,1,PSU,WRITE,VOLT 120,,,,RUN,,0.1,1,Set voltage,Set output to 120V
3,1,DMM1,QUERY,:MEASure:VOLTage:DC?,Voltage:V,,RUN,DC_Voltage,0.1,1,Measure voltage,Read the DC voltage
4,1,UPS,READ_UPS,ups_mb_soc,SOC:%,,RUN,Battery_SOC,0.1,1,Check SOC,Verify battery state of charge
5,1,MCP:0x08,MCP_WRITE,"0x3E,0x01,little",,,RUN,,0.5,1,Write register,Write 0x01 to register 0x3E
6,1,MCP:0x08,MCP_READ,"0x3E,1,little",,,RUN,==1,0.5,1,Read register,Verify register equals 1
7,1,N/A,CALCULATE,=[3]*2,Calculated:V,,RUN,,0.1,1,Calculate,Double the measured voltage
8,1,RLB,TOGGLE,"1,ON",,,RUN,,0.1,1,Relay on,Open relay channel 1
9,1,N/A,SCRIPTING,"example,arg1",,,RUN,,0.1,1,Run script,Execute the example script
```

#### Command formats by action

| Action | Device | Command example | Behavior |
|---|---|---|---|
| WRITE | any connected device | `*RST` | Sends the command verbatim. |
| READ | any connected device | (empty) | Reads one line from the instrument. |
| QUERY | any connected device | `:MEASure:VOLTage:DC?` | Writes the command, then reads one response line. |
| SLEEP | (empty) | `2.5` | Sleeps 2.5 seconds. |
| WAIT | any connected device | `:MEASure:VOLTage:DC?,5` | Polls the query every 1s until PassCriteria matches or 5s elapses. |
| READ_UPS | UPS | `soc` | Reads one field from the UPS binary packet. |
| WAIT_UPS | UPS | `ups_mb_soc,0` | Polls the UPS field until PassCriteria matches (0 = wait forever). |
| MCP_READ | MCP:0x08 | `0x3E,1,little` | Reads 1 byte from register 0x3E. |
| MCP_WRITE | MCP:0x08 | `0x3E,0x01,little` | Writes 0x01 to register 0x3E. |
| WRITE_SERIAL | MCP:0x08 | `TESTING007` or `[4]` | Writes a serial number to the BQ chip. |
| READ_SERIAL | MCP:0x08 | (empty) | Reads the serial number from the BQ chip. |
| CAL_BOARD_OFFSET | MCP:0x08 | (empty) | Runs board offset calibration (0x08 zero-current, 0x55 subcommand). |
| CAL_CC_OFFSET | MCP:0x55 | (empty) | Runs CC offset calibration (BQ34110). |
| CAL_VOL | MCP:0x55 | `3000` | Calibrates the voltage divider (BQ34110). |
| CAL_VOL | MCP:0x08 | `cell_1,3.0` | Calibrates a cell/Pack/TOS/LD voltage (BQ76952). |
| CAL_CURR | MCP:0x55 | `1000` | Calibrates CC gain/delta (BQ34110). |
| GET_RAW_ADC | MCP:0x08 | (empty) | Reads and averages 5 raw ADC counts. |
| GET_ADC | MCP:0x08 | `cell_4,5,1` | Averages the raw ADC of one cell/Pack/TOS/LD sensor. |
| CAL_CCC | MCP:0x08 | `[101]` | Runs CC gain and capacity gain calibration (1A). |
| CAL_TEMP | MCP:0x08 | `TS3,25.5` | Calibrates a temperature sensor. |
| CAL_VOL_NOADC | MCP:0x08 | `cell_4,3.0,[509]` | Calibrates a cell/Pack/TOS/LD voltage from a GET_ADC result. |
| WRITE_OTP | MCP:0x08 | (empty) | Writes OTP data after a pre-check. |
| CHECK_PF | MCP:0x08 | `SOCD` | Checks one Permanent Fail flag (0/1). |
| MCP_WRITE_SUB | MCP:0x08 | `0x0090` | Writes a 16-bit subcommand to 0x3E/0x3F. |
| CHECK_SAFETY_A | MCP:0x08 | `CUV` | Checks one Safety A flag (0/1). |
| CHECK_CONNECTION | MCP:0x08 | (empty) | Checks target chip connection (0/1). |
| SET_GPIO | (empty) | `gp1,GPIO_OUT,True` | Configures an MCP2221 GPIO pin. |
| ACC_MEASURE | any connected device | `MEAS:VOLT?,5,0.5,10` | Repeats a query until stable (RSD ≤ diff) or timeout. |
| FLASH_DSP | (empty) | (empty) | Runs config/dsp_flash/dslite.bat and passes on Success. |
| CALCULATE | (empty) | `=([3]*2)/[4]` | Evaluates a safe expression referencing prior steps. |
| TO_BYTE | (empty) | `100,2,little,False` | Packs the integer into 2 little-endian bytes. |
| PACK_FLOAT | (empty) | `<f,3.14` | Packs 3.14 as a little-endian float. |
| COMPARE | (empty) | `[3]<[4]` | Compares two prior-step values. |
| TOGGLE | RLB | `1,ON` | Opens relay channel 1 (OFF closes it). |
| SCRIPTING | (empty) | `example,arg1` | Runs scripts/example.py with arg1. |
| INPUT | (empty) | `Input multimeter reading (V)` | Prompts the operator for a value. |
| FLASH_IMAGE | MCP:0x08 | `BMS_Battery.ot.fs` | Writes a BQ flash-stream file from config/flash_stream/. |
| CONFIRM | (empty) | `Confirm offset = [4] ?` | Shows a message for operator confirmation. |
| BPS_WRITE | BPS1 | `0x0000,1,1` | Writes a raw value (cmd,value,bytes). |
| BPS_READ | BPS1 | `0x0060,2` | Reads a raw value (cmd,bytes). |
| GET_INFO | (empty) | `ProductID` | Returns a Run-tab metadata field or config name. |

#### RequiredPassedStep (dependency rules)

A step can require earlier steps to PASS before it runs. Use a step number, or a comma-separated list (for example `11` or `4,5`):

```csv
Step,Enabled,Device,Action,Command,RequiredPassedStep,...
1,1,DMM1,QUERY,:MEASure:VOLTage:DC?,,
2,1,N/A,CALCULATE,=[1]*2,1,
```

Here step 2 requires step 1 (its CALCULATE expression references step 1). If step 1 is disabled, skipped, or does not PASS, step 2 is marked FAIL with a dependency message and is not executed. Required steps must appear earlier in the file.

#### ResponseFormat formats

ResponseFormat labels the comma-separated values in a response so they show in the Run table and history with units:

- `Voltage:V,Current:A` — labels `Voltage` (unit V) and `Current` (unit A).
- `Make,Model,Serial` — labels without units.
- `<Voltage V>` — alternate syntax: label `Voltage`, unit `V`.

If a response has more values than labels, extra values get default names (`ValueN`).

#### PassCriteria modes

- Empty → the step result is N/A (no pass/fail judgment).
- `==text` → exact string match (all criteria must use `==` for string mode).
- Numeric expression → `>=1`, `<=2`, `>=1&<=2`, `1-2`, `1 to 2`, `=>1`, `=<2`.
- Named limit → a `LimitName` from the limits CSV (for example `DC_Voltage`).
- Multi-value responses use a comma-separated criteria list whose count matches the response value count.

#### Step references

CALCULATE, COMPARE, TO_BYTE, PACK_FLOAT, and MCP_WRITE can reference earlier steps:

- `[4]` — the single numeric measurement of step 4.
- `[64:1]` — the first numeric measurement of a multi-value step 64 (1-based index).

TO_BYTE and PACK_FLOAT produce a byte payload that MCP_WRITE can write back:

```csv
7,1,N/A,TO_BYTE,100,2,little,False,...,,...
8,1,MCP:0x08,MCP_WRITE,"0x3E,[7],little",...,...
```

Here step 8 writes the byte payload produced by step 7 to register 0x3E.

### Limits CSV
Path: config/limits/*.csv

Expected columns:
- LimitName
- Min
- Max

Detailed behavior by column:

| Column | Required | Accepted values / format | Runtime behavior |
|---|---|---|---|
| LimitName | Yes | Free text key (for example Test_01, Voltage) | Referenced by PassCriteria named-limit mode. |
| Min | Optional | Float or empty | Lower bound. If empty, lower bound is not enforced. |
| Max | Optional | Float or empty | Upper bound. If empty, upper bound is not enforced. |

Limits resolution behavior:
- global.csv is loaded first (if present), then profile-specific limits file is loaded.
- Profile file entries override global entries when LimitName is the same.
- Named limits are resolved by key from loaded limits set.

Limits CSV example:

LimitName,Min,Max
Test_01,-1,1
Voltage,0,5

## Action And Evaluation Semantics

### Supported Actions
- WRITE: Send command to resolved adapter.
- READ: Read response from resolved adapter.
- READ_UPS: Read a field from the UPS binary packet over serial. Command is a raw UPS packet field (for example soc or Vac_rms_raw) or a processed field (for example ups_ac_v). Requires Device=UPS.
- QUERY: Write command then read response.
- SLEEP: Sleep for Command seconds.
- WAIT: Poll a query until PassCriteria matches or the timeout elapses. Command format query_cmd,timeoutSec. Requires PassCriteria.
- MCP_READ: Read an I2C register through the MCP2221. Two command formats are supported: legacy `addr,reg,len,reg_byte_order`, or new `reg,len,reg_byte_order` with the Device column holding the address (for example Device=MCP:0x08). reg_byte_order is little/big.
- MCP_WRITE: Write an I2C register through the MCP2221. Two command formats are supported: legacy `addr,reg,data,reg_byte_order`, or new `reg,data,reg_byte_order` with the Device column holding the address (for example Device=MCP:0x08). data may be an integer literal or a [StepNumber] reference to a TO_BYTE/PACK_FLOAT byte payload or an integer measurement. reg_byte_order is little/big.
- WRITE_SERIAL: Write a serial number to the BQ chip selected by the Device column (`MCP:0x08` for BQ76952, `MCP:0x55` for BQ34110). Command is either a literal serial text (for example `TESTING007`) or a `[StepNumber]` reference to a prior step whose value (text or numeric) supplies the serial. The serial characters are written to registers `0x40`+idx, with a checksum at `0x60` and length at `0x61`.
- READ_SERIAL: Read the serial number from the BQ chip selected by the Device column (`MCP:0x08` for BQ76952, `MCP:0x55` for BQ34110). After the same `0x3E=0x70`/`0x3F=0x00` preamble, it reads the number of bytes given by the Command column (a decimal integer between 1 and 32; leave the Command empty to read the default 11 bytes from registers `0x40`..`0x4A`), stops at the first `0x00`, and stores the concatenated text as the response.
- CAL_BOARD_OFFSET: Run board offset calibration on the BQ chip selected by the Device column. For `MCP:0x08` (BQ76952) it reads and averages 5 ADC counts, computes the board offset from the Coulomb counter offset samples, and writes it back to RAM `0x91C8` with checksum/length (stored as a measurement named BoardOffset). For `MCP:0x55` (BQ34110) it sends the Board Offset subcommand `0x09` and waits up to 120 s for BCA/CCA to clear (the wait also aborts with the run).
- CAL_CC_OFFSET: Run CC offset calibration on the BQ34110 (`MCP:0x55`) selected by the Device column. It sends the CC Offset subcommand `0x0A`, waits up to 120 s for BCA/CCA to clear (the wait also aborts with the run), then sends the CC Offset Save subcommand `0x0B`.
- CAL_VOL: Calibrate a voltage on the BQ chip selected by the Device column; the behaviour depends on the chip address. For `MCP:0x55` (BQ34110) it calibrates the voltage divider: the command is the applied voltage in volts (literal or `[StepNumber]`), it averages 5 raw voltage readings from `0x7C`, reads the current divider from DF `0x4010`, computes `new_divider = current_divider * voltage * 1000 / avg_raw_voltage`, and writes it back with checksum/length. For `MCP:0x08` (BQ76952) it calibrates a cell/Pack/TOS/LD voltage: the command is `sensor,voltage_v` where sensor is `cell_1`..`cell_16`, `pack`, `tos`, or `ld` and voltage_v is a Volts literal or a `[StepNumber]` reference; cell calibration uses a 24-bit ADC read and `(2^24 * mV) / adc` (cells 15/16 use a fixed 12120), Pack/TOS/LD uses a 16-bit ADC read and `(2^16 * V*100) / adc`, and the computed CC gain is written to the sensor's ccgain register with checksum/length. Stores the new voltage divider (0x55) or the cc_gain (0x08) as a measurement.
- CAL_CURR: Calibrate CC gain and CC delta on the BQ34110 (`MCP:0x55`). Command is the applied current in mA (literal or `[StepNumber]`). It averages 5 raw current readings from `0x7A`, reads CC offset (`0x4008`) and board offset (`0x400C`), computes `cc_gain` and `cc_delta = cc_gain * 1193046.0`, then writes both in F4 format to DF `0x4000`/`0x4004`. Stores cc_gain and cc_delta as measurements.
- GET_RAW_ADC: Read and average 5 raw ADC counts from the BQ chip selected by the Device column (`MCP:0x08` for BQ76952, `MCP:0x55` for BQ34110). It writes `0x3E=0x81`/`0x3F=0xF0`, reads 2 bytes from `0x43` as a signed 16-bit value, repeats 5 times, and stores the `// 5` average as a measurement named AvgRawAdc.
- GET_ADC: Read and average the raw ADC of one sensor on the BQ76952 (`MCP:0x08`) selected by the Device column. Command format `sensor,samples,interval_sec` (for example `cell_4,5,1`); the last two fields may be omitted, defaulting to 5 samples and a 1 second interval. The sensor is addressed exactly like CAL_VOL on `MCP:0x08`: `cell_1`..`cell_16` use the 24-bit cell ADC (`0x3E = 0x71 + (n-1)//4`, read 4 bytes from `0x40 + ((n-1)%4)*8`), while `pack`/`tos`/`ld` use the 16-bit ADC after `0x3E=0x81`/`0x3F=0xF0`. The mean is stored as a measurement named after the sensor (e.g. `cell_4`). Intended as the ADC source for a later CAL_VOL_NOADC step.
- CAL_CCC: Run CC gain and capacity gain calibration (1A) on the BQ chip selected by the Device column (`MCP:0x08` for BQ76952, `MCP:0x55` for BQ34110). Command is a `[StepNumber]` reference to a prior avg_raw_adc measurement (current setting 1). It reads the current setting 2 ADC counts, computes `cc_gain = 1000 / adc_counts_diff` and `cap_gain = cc_gain * 298261.6178`, then writes both gains to RAM `0x91A8`/`0x91AC`. Stores cc_gain and cap_gain as measurements.
- CAL_TEMP: Calibrate a temperature sensor on the BQ chip selected by the Device column (`MCP:0x08` for BQ76952, `MCP:0x55` for BQ34110). Command format `sensor,reference_temp` where sensor is a short name (`TS1`, `TS2`, `TS3`, `IntTemp`, `ALERT`, `HDQ`, `CFETOFF`, `DFETOFF`, `DCHG`, `DDSG`) and reference_temp is a Celsius literal or a `[StepNumber]` reference. It reads the sensor, computes the 0.1 °C offset, and writes it to the sensor's calibration register with checksum/length. Stores the calibrated temperature as a measurement.
- CAL_VOL_NOADC: Calibrate a cell/Pack/TOS/LD voltage on the BQ76952 (`MCP:0x08`) exactly like CAL_VOL on `MCP:0x08`, but it does not sample the ADC itself. Command format `sensor,voltage_v[,adc_step]`; adc_step is a `[StepNumber]` reference to a prior GET_ADC step, and when it is omitted the latest GET_ADC step of the run supplies the raw ADC. Stores the cc_gain as a measurement.
- WRITE_OTP: Write OTP data to the BQ chip selected by the Device column (`MCP:0x08` for BQ76952, `MCP:0x55` for BQ34110). It first sends the OTP write check subcommand `0x00A0` and fails if the board is not in a valid OTP state (bit 7 of the status byte is 0); otherwise it sends the OTP write subcommand `0x00A1` and fails if programming did not complete.
- CHECK_PF: Check one BQ76952 Permanent Fail flag. Command is the flag code (`CUDEP`, `SOTF`, `SOT`, `SOCD`, `SOCC`, `SOV`, `SUV`, `SCDL`, `VIMA`, `VIMR`, `2LVL`, `DFETF`, `CFETF`, `CMDF`, `HWMX`, `VSSF`, `VREF`, `LFOF`, `IRMF`, `DRMF`, `OTPF`, `TOSF`). It reads the direct PF status register and outputs 0 (not triggered) or 1 (triggered) as a measurement.
- MCP_WRITE_SUB: Write a 16-bit subcommand to the BQ ManufacturerAccessControl registers. Command is a 4-digit hex value; the low byte is written to `0x3E` and the high byte to `0x3F` (e.g. `0x0090` writes `0x3E=0x90`, `0x3F=0x00`). Device column selects the chip address (`MCP:0x08`/`MCP:0x55`).
- CHECK_SAFETY_A: Check one BQ76952 Safety A flag. Command is the flag code (`CUV`, `COV`, `OCC`, `OCD1`, `OCD2`, `SCD`). It reads Safety Alert A (`0x02`) and Safety Status A (`0x03`) and outputs 1 if either register has the bit set, otherwise 0, as a measurement.
- CHECK_CONNECTION: Check whether the target chip is connected. Device column selects the address (`MCP:0x08`/`MCP:0x55`). It creates a fresh I2C_Slave with force=False; a `No device found at address` error means not connected. Outputs 1 (connected) or 0 (not connected) as a measurement.
- SET_GPIO: Configure an MCP2221 GPIO pin. Command format `pin,function[,value]` where pin is `gp0`/`gp1`/`gp2`/`gp3` and function is `GPIO_OUT`/`GPIO_IN` (or `ADC`/`DAC`/`LED_*`/etc.). For `GPIO_OUT` pass a value (`True`/`False`, `1`/`0`); for `GPIO_IN` the pin is read and its value stored as a measurement.
- ACC_MEASURE: Repeat a query until the readings are stable. Command format `query,n,diff,time` (for example `MEAS:VOLT?,5,0.5,10`). Each round sends the query `n` times; if the relative standard deviation (`stdev*100/mean` in %) is ≤ `diff`, the round is accepted; otherwise the whole round is discarded and a fresh round is taken, until it is stable or `time` seconds have elapsed. The mean is stored as the response and evaluated against PassCriteria (like QUERY).
- FLASH_DSP: Run the DSP flash tool `config/dsp_flash/dslite.bat` as a subprocess. Its stdout/stderr is streamed to the log in real time. The step passes only when the output contains the final uppercase `Success` marker; otherwise it fails.
- CALCULATE: Evaluate a safe numeric expression using prior-step references like [4]. The referenced step must already have exactly one numeric measurement, unless a one-based numeric measurement index is specified, such as [64:1] for the first measurement. Supported arithmetic operators are +, -, *, / with parentheses. Supported conditional/functions are IF(condition,true_value,false_value), MIN(...), MAX(...), ABS(value). Conditions support comparisons (>, >=, <, <=, ==, !=) and AND/OR/NOT. Example: =([64:1]/[63:1]). Compatibility shorthand =IF([4]>=32768),[4]-32768,[4] is also accepted, but the canonical format is recommended. The calculated value is stored as a new measurement on the CALCULATE step and does not overwrite source-step measurements.
- COMPARE: Compare two prior-step references using one logical operator: ==, !=, >, <, >=, <=. Arithmetic is not allowed in COMPARE commands; use CALCULATE first when math is needed. Optional float tolerance comes from PassCriteria.
- WAIT_UPS: Poll a UPS packet field (via read_ups_value) until PassCriteria matches or the timeout elapses. Command format field,timeoutSec. Requires Device=UPS and PassCriteria.
- TO_BYTE: Pack an integer into a byte string (hex output). Command format data,length,byteorder,signed. data is an integer literal or [StepNumber] reference; byteorder is little/big; signed is True/False. The resulting byte payload can be referenced by MCP_WRITE.
- PACK_FLOAT: Pack a float into a byte string via struct.pack (hex output). Command format format,data. format is one of f, <f, >f, =f, !f; data is a numeric literal or [StepNumber] reference. The resulting byte payload can be referenced by MCP_WRITE.
- TOGGLE: Open/close a RelayBox (RLB) relay channel. Command format channel,ON|OFF (for example 1,ON or 2,OFF); `all,ON` / `all,OFF` switches every channel. ON opens the channel, OFF closes it. On the 8-channel USB HID board the read-back is verified, so the step FAILs when the channel does not report the commanded state; on the 32-channel Modbus board the reported state is only recorded (its read-back semantics are unverified). Either way the resulting channel state (True/False) is stored as the response and PassCriteria is not evaluated. RLB must be connected through the Connection panel.
- SCRIPTING: Run a Python script in-process. Command format scriptname,arg1,arg2. The script name maps to scripts/<scriptname>.py. The script can access the connected adapters through device_manager, read its arguments via args (or sys.argv), and write to the BTS log via log(msg). Exit 0 (sys.exit(0)) means PASS, any other exit code means FAIL. A script that hangs blocks the test run.
- INPUT: Prompt the operator for a value via a dialog. Command is the prompt text (for example "Input multimeter reading (V)"). The value is stored as a measurement and can be referenced by CALCULATE/COMPARE. Optional PassCriteria checks the input range.
- FLASH_IMAGE: Write a BQ flash-stream file to the board over MCP. The target chip is selected by the Device column (`MCP:0x08` for BQ76952, `MCP:0x55` for BQ34110). Command is the bare `.fs` file name, looked up under `config/flash_stream/`. The file uses TI BQ flash-stream format: `W: i2c_addr reg data...` (write bytes, the per-line i2c_addr is ignored in favor of the Device address), `C: i2c_addr reg data...` (read back and compare), `X: delay` (milliseconds), `;` (comment). A fixed 0.2 s pause is inserted between processed lines.
- CONFIRM: Show a message (with optional [step] references) and ask the operator to confirm. Command is the message text (for example "Confirm calibration offset = [4] ?"). OK means PASS, Cancel means FAIL.
- BPS_WRITE: Write a raw value to a Bidirectional Power Supply (BIC-2200) over CANbus. Command format cmd_code,value,data_bytes (for example 0x0000,1,1 or 0x0020,12000,2). Requires Device=BPS1.
- BPS_READ: Read a raw value from a BPS (BIC-2200). Command format cmd_code,data_bytes (for example 0x0060,2). Requires Device=BPS1. The raw value is stored as the response.
- GET_INFO: Return a Run-tab metadata field or the loaded Test Step File name. Command is the field name: ProductID, WorkOrder, EmployeeID, ProductSerial, StartingTimestamp, or TestStepFile. The value is stored in both the response and the measurement.

### Pass Criteria Modes
- Empty criteria -> result N/A.
- String mode -> all criteria start with == and compare exact text.
- Numeric mode -> each criterion is either:
    - a named limit from loaded limits, or
    - an expression (for example >=10&<=20 or 5-7).

## Logging And Outputs

### Logging Pipeline
EventBus.LOG_MESSAGE -> Application logger ->
- log.txt
- Log panel (colorized by INFO/WARNING/ERROR)
- Popup dialogs for user-actionable warnings/errors

### Log Format
- Timestamp
- Level
- Module-tagged message (for example [TestRunnerService], [DeviceManager])

### Output Files
- results/history.csv
    - ProductID, ProductSerial, WorkOrder, EmployeeID, StartingTimestamp, Result, File
    - Result is the run status (`PASS`, `FAIL`, `ABORTED`). On a `FAIL` run it also names the first failing step and the reason it failed, for example `FAIL (42, Voltage=3.6 (limit 3.0-3.3) FAIL)`; when several steps fail, only the first is reported.
- `results/YYMMDDhhmmss-<ProductID>.csv`
    - Per-step records with measurement values, units, limits, response, result, and metadata. The name is the run start time plus the Product ID metadata field (empty Product ID leaves a trailing dash); history.csv records the same file name in its File column.

## Operator Workflow
1. Open Connection tab and click Refresh Ports.
2. Add New Connections for the required devices (set port and parameters).
3. Open Configuration tab, preview profile, then Load Config.
4. Add an MCP connection when MCP_READ or MCP_WRITE steps are required.
5. Open Run tab and complete metadata fields. Tick "Debug Mode" and set "From Step" (default 1) to pause after every step from that step number on; the pause dialog offers Next (keep debugging), Stop (abort the run) or Exit Debug Mode (finish the run without further pauses).
6. Click Start Test, or enter a printer-style step expression (for example `4-8,11-12`) and click Selective Run to run only those steps.
7. Monitor progress, results, and logs.
8. Review saved data in History tab.

## Troubleshooting

### No Ports Listed
- Verify cables, drivers, and instrument power.
- Check OS permissions for serial/VISA resources.

### Connect Rejected Or Failed
- Confirm selected port is still available.
- Check Log panel details for device, port, and error.

### Unknown Device In Step
- Ensure Device in CSV matches a connected device name (for example DMM1).

### Config Load Fails
- Validate CSV headers and numeric fields.
- Confirm limits profile names match the test profile.

### MCP Errors
- Add an MCP connection and verify it is listed in the Connected Devices table.
- Verify MCP2221 hardware is connected and stable.
- Review target-probe and retry messages in log output.

### RelayBox (RLB) Errors
- 8-channel USB board: a `USB relay board '<serial>' not found` error means the serial does not match any attached board - check the serial programmed into the board (and that it is a dcttech `USBRelay` product, which is what the library matches). A `pyhid_usb_relay is not installed` error means `requirements.txt` was not installed into the running interpreter.
- 32-channel Modbus board: confirm the board is powered and connected to the selected serial port.
- Select the correct serial or COM port in the New Connection dialog.
- Check the Log tab for the connect/read verification failure.

### Scripting Errors
- Confirm the script file exists in scripts/ and its name (without .py) matches the Command column.
- Check the script's exit code and stderr output in the Log tab.

### History Not Updating
- Check write permissions for results/.
- Inspect history save failure logs.

## Maintenance Notes
- Keep test_steps and limits profiles aligned by profile name.
- Avoid direct cross-thread state mutation; use services/state helpers.
- Keep module tag format consistent in logs for filtering.

## Roadmap Ideas
- Expand regression coverage to hardware-backed and UI integration scenarios.
- Add a bootstrap setup script for fresh operator workstations.
- Add preflight schema validation for CSV configs.
- Add richer report exports beyond CSV.