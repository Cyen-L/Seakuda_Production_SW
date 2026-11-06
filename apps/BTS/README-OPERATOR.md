# BTS Operator Guide

Practical day-to-day guide for running tests in BTS.

## Quick Navigation
- [Scope](#scope)
- [Shift Start Checklist](#shift-start-checklist)
- [Start The Application](#start-the-application)
- [Standard Test Procedure](#standard-test-procedure)
- [Result Files](#result-files)
- [Meaning Of Common Status Values](#meaning-of-common-status-values)
- [Quick Troubleshooting](#quick-troubleshooting)
- [Good Operating Practices](#good-operating-practices)
- [Escalation Checklist](#escalation-checklist)
- [Screenshot Placeholders](#screenshot-placeholders)

## Scope
This guide is for production operators and technicians.
It focuses on what to do during normal operation, not code internals.

## Shift Start Checklist
Complete this checklist at the start of each shift.

- [ ] Instruments are powered on and warmed up as required.
- [ ] All required cables are connected (USB/GPIB/Serial/power).
- [ ] MCP2221 is available when the selected profile uses MCP_READ or MCP_WRITE steps.
- [ ] Correct BTS configuration files are present.
- [ ] BTS application launches without startup errors.
- [ ] Connection tab can refresh ports successfully.
- [ ] Required slots can connect to expected instruments.
- [ ] Correct test profile is selected for the production lot.

## Before You Start
1. Confirm all required instruments are powered on.
2. Confirm USB/GPIB/Serial cables are connected securely.
3. Confirm the MCP2221 is connected when the selected profile uses MCP steps.
4. Confirm the application starts without error.

## Start The Application
1. Open a terminal in the BTS project folder.
2. Activate your Python environment.
3. Start the app:

```bash
python main.py
```

## Standard Test Procedure

### 1. Connect Devices
1. Open the Connection tab.
2. Click Refresh Ports.
3. For each required device slot, select a port (a Relay Box with 8 channels asks for its board Serial instead of a port).
4. Click Connect.
5. Confirm each connected slot shows the connected state.

Recommended visual check:
- Port table shows expected manufacturer/model/serial where available.
- Slot controls switch from Connect to Disconnect state.
- The MCP row has no port selector; click Enable and wait for Connected when MCP test steps are needed.
- USB relay slots show serial=<board serial> in the Connected Devices table.

If connection fails:
- Recheck cable and power.
- Refresh ports and retry.
- See Log tab for the exact failure reason.

### 2. Load Configuration
1. Open the Configuration tab.
2. Select a test profile in Test Step File.
3. Optionally review previewed steps and limits.
4. Click Load Config.
5. Confirm label shows Current config.

Recommended visual check:
- Step preview table is populated.
- Limit table is populated.

If load fails:
- Check that CSV files exist for selected profile.
- Verify CSV columns are valid.
- Check Log tab for parsing errors.

### 3. Prepare Product Data
1. Open the Run tab.
2. Fill or verify fields:
   - Product ID
   - Work Order
   - Employee ID
   - Product Serial

### 4. Run Test
The Run tab has the metadata on the left and the Test Control Panel on the right (Start Test / Stop Test, Selective Run, Debug Mode).

1. Click Start Test to run the whole profile.
2. Watch the progress bar and the step result table.
3. Monitor the Log tab for warnings/errors.
4. Wait for the completion popup:
   - PASS
   - FAIL
   - ABORTED

Optional controls:
- Selective Run: type a step expression (for example 4-8,11-12) in the box next to it and click Selective Run to run only those steps.
- Debug Mode: tick it and set From Step (default 1) to pause after every step from that step on. The pause dialog offers Next (keep debugging), Stop (abort the run) and Exit Debug Mode (finish the run without further pauses).

Recommended visual check:
- Progress bar advances smoothly.
- Step rows appear with color-coded result tags.

### 5. Stop Test (If Needed)
1. Click Stop Test.
2. Wait until completion popup and log confirm run has finished.

### 6. Review History
1. Open the History tab.
2. Click Refresh History if needed.
3. Confirm new run appears in list.

## Result Files
BTS saves outputs to the results folder:
- history.csv: run summary
- `<YYMMDDhhmmss>-<ProductID>.csv`: full per-step details (the same file name is listed in the File column of history.csv)

## Meaning Of Common Status Values
- PASS: All required criteria passed.
- FAIL: One or more required criteria failed.
- ABORTED: Operator stopped run before normal completion.
- SKIP: Step was skipped due to dependency rules.
- N/A: Step had no pass criteria.

## Quick Troubleshooting

### No Ports Detected
- Reconnect cables.
- Check instrument power.
- Confirm drivers are installed.
- Click Refresh Ports again.

### Device Connect Rejected
- Port may no longer be available.
- Another slot may already hold that port.
- Retry after refresh.

### Start Test Blocked
- No config loaded.
- Config loaded but contains no steps.

### MCP Errors
- Click Enable in the MCP row and wait for Connected.
- Confirm MCP2221 hardware is connected.
- Replug USB, then click Enable again.
- Review Log tab for retry and failure details.

## Good Operating Practices
- Always refresh ports before first connection of a shift.
- Enable MCP before a profile that contains MCP_READ or MCP_WRITE steps.
- Do not unplug active test devices during a run.
- Record and escalate repeated FAIL patterns with run_id and log lines.

## Escalation Checklist
When reporting an issue, include:
1. Time of issue.
2. Config profile name.
3. Device slot and port involved.
4. run_id from history or detail file name.
5. Relevant lines from Log tab.
6. Whether issue is reproducible.

## Screenshot Placeholders
Use this section to store and maintain operator-facing screenshots in your repository docs.

Suggested path:
- docs/images/

Supporting docs note:
- See docs/README.md for naming and markdown reference conventions.

Suggested screenshots:
1. Connection tab with detected ports and connected slots.
2. Configuration tab with loaded profile, step table, and limits table.
3. Run tab before test start (metadata completed).
4. Run tab during execution (progress and step updates).
5. Completion popup examples (PASS, FAIL, ABORTED).
6. History tab with latest run entries.
7. Log tab with typical INFO, WARNING, and ERROR lines.

Markdown template example:

```markdown
### Connection Tab Example
![Connection tab showing connected devices](docs/images/connection-tab-example.png)

### Run Tab During Execution
![Run tab showing progress and step results](docs/images/run-tab-executing.png)
```
