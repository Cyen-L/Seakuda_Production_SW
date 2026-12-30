Seakuda Functional Test (SkSB_FT) V1.4
=======================================

The Functional Test station: it runs one test program against one unit at a
time, and writes the result to the database.

The test program is the tester's own CSV (the BTS step-table format). A release is
built for one program - one test type and one unit model - and carries it in
variant.ini, so a station cannot be pointed at another model by editing a file.


Running it
----------
From the repository root:

    env\Scripts\python.exe apps\SkSB_FT\main.py

A source checkout carries its own variant.ini, standing in for a release.


Releases - one package per program
----------------------------------
apps\SkSB_FT\variants.csv is the list of what gets released:

    release,test_type,model,revision
    Seakuda Functional Test - Functional - 901050 - Rev1,Functional,901050,1
    Seakuda Functional Test - PCBA - 905051 - Rev1,PCBA,905051,1
    Seakuda Functional Test - Final_First - 905021 - Rev1,Final_First,905021,1
    Seakuda Functional Test - Final_Second - 905021 - Rev1,Final_Second,905021,1

    build.bat ft                     every row
    build.bat ft pcba 905051         one variant
    build.bat                        (no argument) also builds the engineer package

A package carries exactly one program - its model folder, the limits above it and
the pictures - and writes results to ft_result. The engineer package is also an FT
release, built by `build.bat eng` (or `ft-eng`): Seakuda Functional Test - Eng
starts main_eng.py, carries every program and never opens a database. Its PyQt5
window is laid out page for page like the old BTS bench tool (Connection,
Configuration, Run, Status, Manual, History, Log) and runs this same FT engine.

A station with `[bench] connection_check = false` is being debugged on the bench:
it takes the operator and the serial on trust and keeps its runs in result\
instead of ft_result. Set it back to true before the station goes into production.

The release folder is the name the station PC shows; the exe inside keeps the
application's own name:

    Seakuda Functional Test - PCBA - 905051 - Rev1\
    ├─ Seakuda Functional Test.exe
    ├─ version.txt        VERSION / REVISION (this program's) / Built date / changelog
    ├─ variant.ini        test_type / model / revision
    ├─ config.ini         this rig's database and devices
    └─ test_step\PCBA\905051\     only this program

The revision is part of the folder name, so a new release does not overwrite the
previous one: release\ keeps each Rev as it was shipped. build.bat refuses an
operator row whose name does not end with " - Rev<revision>". The ledger's station
code stays short and lower-case - ft-pcba-905051 - and is not the folder name.


Configuration - variant.ini and config.ini
------------------------------------------
Two files beside the exe, edited by two different people.

variant.ini is what the release IS. build.bat writes it; a station does not edit
it, and the ledger compares it with what was registered:

    [build]
    test_type   PCBA, Functional, Final_First or Final_Second - the folder
                under test_step\ (in lower case: pcba, functional,
                final_first, final_second) and what ft_result.test_type records
    model       the item model ID this release tests (905021), not the name
                (48V Battery). It names the step table, so it is required.
    revision    1, 2, 3 ... counted per program (ft-pcba-905051 has its own
                sequence) - see db/docs/revision_policy.md

version.txt beside the exe carries VERSION, REVISION (build.bat stamps this
program's number on it from variants.csv), Built date and the changelog. The
station reads its revision from that file, and the window title shows only the
revision ("... Rev1").

config.ini is the RIG: the database and how this PC's instruments are wired. It is
NOT committed because it holds the database password; config.ini.example shows
every setting.

  [database]  host / port / dbname / user / password
  [ui]        start_on_scan, health_check_seconds
  [bench]     connection_check - off means this rig is being debugged on the bench

The step table and the limits are not named in either file; they are found from
the variant's test_type and model:

    test_step\<test_type>\<model>.csv
    test_step\<test_type>\<model>\test_step.csv     a model folder, with its pictures

    test_step\limits.csv                            the named limits every
                                                    PassCriteria column refers to

A station therefore cannot be pointed at another model's program by editing a
setting, the release does not carry one, and a scanned unit of another model is
refused.

What the program needs - devices.csv
------------------------------------
A program may carry its own device rules beside the step table:

    test_step\<test_type>\<model>\devices.csv       a model folder
    test_step\<test_type>\<model>.devices.csv       a table that sits on its own

One row per Device token this program wires differently from the station:

    Device,Type,Address,Baud,Deferred
    RLB1,RLB,1A86:55D3,,
    GSC,GSC,303A:1001,,
    MCP:0x08,MCP,,,1

  Type     DMM, PSU, ELD, PWA, UPS, LCD, RLB, RMC, BPS - or GSC (a plain board
           that only takes commands: it is never sent *IDN?).
  Address  Where the device is, or empty to find it by type. Write the USB id pair
           (1A86:55D3, 303A:1001) rather than a COM number: the port changes when a
           cable is moved, the ids do not. Two instruments of one model report the
           same ids - the 901050 rig's two GPM-8213 are both 2184:0052 - so append
           the serial the port itself reports to name one of them:
           2184:0052@GEZ873356. That serial is compared without regard to case or
           surrounding spaces, and one that is not attached leaves the row red
           instead of connecting the twin. The @serial form needs an id pair in
           front of it; anything else before the @ is refused when the file loads.
           Also accepted: a COM port (COM4), a VISA resource
           (USB0::0x1AB1::...::INSTR), a relay board's serial (SkdR1), or the PCAN
           channel a BPS answers on (PCAN_USBBUS1).
           Either half of an id pair may be left out.
  Baud     Optional; the type's default is used when it is empty.
  Deferred Optional, 1 or 0 (default 0): the run is what brings this device up, so
           Start does not wait for it. The Connection panel shows it as waiting
           instead of missing. Use it for a chip that only answers once the program
           has powered its board - the BUB board's BMS (MCP:0x08) is one, because the
           BPS-12 supply is switched on at step 35, long after Start. It does not
           wait for anything: a program that also has to wait for a board mid-run
           says so with a WAIT_DEVICE step instead, which defers the same way.

The program's file wins over [devices] in config.ini, which wins over auto-connect
and the USB-id rules. A token the file does not mention keeps whatever the station
says, so a program only lists what is different about it - and two programs on one
station can wire the same instrument to different ports.

A PWA and a BPS have to be pinned rather than found: two power analysers answer
*IDN? alike, and a BPS has no port at all. The relay controller is found on its own:
it is an Arduino, and Windows calls its port "USB Serial Device", so the station
matches the Arduino vendor id (0x2341) instead of a model name. It speaks
115200 8-N-1 - the 9600 in its sketch is the sensor side - and needs about a
second after the port opens before it takes a command, because that is when its
reset lets go. Pin one only to override the COM port. List the pinned ones, or the
start gate stays red:

    PWA1 = PWA,USB0::0x0B21::0x0030::91T123456::INSTR
    PWA2 = PWA,USB0::0x0B21::0x0030::91T123457::INSTR
    RMC1 = RMC,COM9
    BPS-48 = BPS,PCAN_USBBUS1

  [devices]       optional: pin a device to a port when it cannot be found
                  automatically; a program's own devices.csv wins over this. A
                  relay box is pinned by the serial programmed into the board
                  (RLB = RLB,SkdR1). A plain board that only takes
                  commands - nothing to ask it - is GSC (general serial
                  controller), pinned here: GSC = GSC,303A:1001
  [ui]
      start_on_scan  true (default) starts the run from the scan; false waits for
                  Start so the unit can be looked at first
  [bench]         connection_check = false means the rig is being debugged on the
                  bench: no device gate, operator BENCH, serial on trust, results in
                  result\ instead of ft_result - see "Bench debugging" below.


The Run page
------------
Three panels:

  Connection           One row per device the loaded program names - green when
                       it is there, red when it is not.
  Current Product &    Who is working (employees with ft_access), the scanned
  Operator Info        unit serial, and what the database says it is.
  Test Steps           The progress bar and the live step table.

Start is refused until every device is green, an operator is picked and the
scanned unit is known. Once that is in place, `[ui] start_on_scan` (the default)
makes the scan itself the order to start: type or scan the serial, press Enter, and
the run begins as soon as the unit resolves. Turn it off to keep the unit on screen
until Start is pressed. Stop ends the run at the next safe point and still runs the
FINAL (teardown) steps.


The health check
----------------
Every `[ui] health_check_seconds` (five by default) the station brings up any
missing device and asks the connected ones whether they are still there:

  * an instrument that identified itself when it connected must keep answering
    *IDN?; one that is silent is only judged by whether its port still takes a
    write and a read,
  * the MCP2221 is asked to read one byte from each I2C address the program uses
    (0x08 BMS, 0x55 gauge), so a chip that is not on the bus shows red,
  * a device that fails is dropped, so the next pass can pick it up again.

The check is paused while a test runs - probing an instrument mid-step would
fight the step for the same port.

The pass is kept short: the devices are asked at the same time rather than one
after another, a port that has already said who it is is not interviewed again
(only silence is retried), and every wait in it is a fraction of a second - an
identification after 0.2 s per baud rate, only 9600 and 115200 tried, and the
*IDN? that follows gets one second. A step's own read is given longer - 5 s -
because a measurement the instrument runs itself (:MEASure:RESistance? on an open
circuit autoranges and integrates for a while) takes seconds, and a shorter wait
fails the step on its first honest answer.

Auto connect recognises an instrument by manufacturer and model (Rigol DM3058E,
ITECH IT6154/IT8702, GWInstek APS7100/GPM8213), the relay controller by the
Arduino vendor id (0x2341 - Windows calls its port "USB Serial Device", so no
model name can be matched), a USB HID relay board by its serial number, and the
LCD module by the USB ids of its adapter (1027:24577 for
the FTDI one, or 1A86:55D3 for a CH343 one - the same CH343 id the PCBA rig's
relay board wears, so the token's own type decides which of the two that port
serves). LCD_DATA, the LCD's own data channel, is an STM32 virtual COM port
(0483:5740). Neither board is an instrument: an LCD or LCD_DATA port is never
sent *IDN?, at any
point, because an unknown line down its port is a command it may try to obey -
the health check only asks the driver whether the port is still there. They speak
9600 8-N-1. Anything else is pinned in [devices] in config.ini, which is also
where a second FTDI or CH343 cable is told apart from the LCD.


Steps that wait for the operator
--------------------------------
Most steps run on their own. Four actions stop the run and wait for the person at
the station, for as long as it takes - none of them has a timeout:

  CONFIRM       Command is the question. OK passes the step, Cancel fails it.
                '[4]' in the question is replaced by step 4's measurement, so the
                operator reads the value and confirms it fits the unit.
  INPUT         Command is the prompt. What the operator types is judged by
                PassCriteria exactly like an instrument reading, so
                PassCriteria can name a limit (Gap_mm) or an interval
                (>=12,<13). Cancel fails the step.
  VISUAL_CHECK  Command is the name of a picture, without the extension, and
                may carry after a comma the sentence to ask the operator. The
                picture and two buttons, Pass and Fail, are shown until one is
                pressed. A GIF loops while the operator decides; any other
                picture stands still. Without a sentence of its own the dialog
                says "Please check the device." Closing the dialog with Esc or
                the window's X counts as Fail, so the run can never continue
                without a verdict.

A VISUAL_CHECK picture is looked up beside its step table. A model folder keeps the
table and its pictures together, which is the tidy way to do it:

    test_step\functional\902051\test_step.csv    the step table
    test_step\functional\902051\red.png          shown by 'VISUAL_CHECK,red'

A table that sits on its own gets a folder of pictures named after it instead
(test_step\functional\905021.csv -> test_step\functional\905021\):

    test_step\functional\905021.csv              the step table
    test_step\functional\905021\red.png          shown by 'VISUAL_CHECK,red'
    test_step\functional\905021\plug_in.gif      shown by 'VISUAL_CHECK,plug_in'

The name is tried as given first, then with .png / .jpg / .jpeg / .bmp / .gif. A
picture that is not there fails the step and says which folders were searched - it
is never skipped.

The asking sentence goes in the Command column after the picture name. A comma in
the Command column splits CSV fields, so a Command that carries a sentence has to
be quoted:

    VISUAL_CHECK,"plug_in,Please plug in the charger."

That sentence replaces "Please check the device." above the picture.

TOGGLE switches a relay on the RLB board named by the Device column: '3,ON',
'3,OFF', or 'all,OFF'. An RLB on a COM port is a Modbus RTU board (CH343 USB-serial,
8 or 32 channels, slave address 1 and 9600 unless [devices] says otherwise); one
addressed by a serial number such as SkdR1 is the dcttech USB HID board. The HID
board reports its real relay state, so a channel that did not switch fails the step;
the Modbus board is recorded as asked, because its read-back has not been proven on
the bench. The HID board is opened per step and closed straight after.


Sending a binary frame
----------------------
A text WRITE is sent as text with a line feed after it, which is right for an
instrument and wrong for a frame of bytes. A frame goes out in two steps:

    HEX2BYTE   Command is the frame in hex. The Device column stays empty - the
               step touches no device, it only builds the bytes. Spaces between
               the bytes are fine and no quotes are needed. The step reports the
               bytes it built, so ft_detail holds exactly what was sent.
    WRITE      Command is '[n]', the HEX2BYTE step that built the frame, and the
               Device column names the panel. The bytes go out as given: no
               terminator, no encoding, the 0x00 bytes are data.

So replaying a captured packet onto the LCD panel looks like this:

    1,1,,HEX2BYTE,00 00 00 00 01 00 ... A0 00,,,RUN,,0,1,UPS frame,Build
    2,1,LCD,WRITE,[1],,,RUN,,0,1,UPS frame,Send

The hex is space-separated on purpose: a comma in the Command column is a CSV
column separator, so a comma-separated frame would be silently cut at the first
comma (quote the value if you really need commas).

The hex deliberately never goes in WRITE's own Command. A WRITE command such as
'12' is a decimal control value in the LCD's own step table, and it is also a
perfectly good hex byte (0x12) - nothing here guesses which one was meant, so
'WRITE,12' keeps sending the text '12' and only a '[n]' reference sends bytes.
A reference to a step that produced no bytes fails the step rather than falling
back to text.


The button check
----------------
BUTTON_CHECK is the LCD panel's own test. It puts a hint on screen - the words
"Please press the button." and a picture of the button, held for one second, then
a second picture of it held for half a second, swapping over and over - while it
waits for the board to report the press:

    1,1,LCD,BUTTON_CHECK,xaaUy,,,RUN,,0,1,Press the button,Firmware reports the press

The Command column is the marker the board prints once the button has been pressed.
The step passes when that marker arrives, and the collected text becomes the step's
response, so ft_detail holds exactly what the board said.

The two pictures are fixed names, looked up beside the step table like a
VISUAL_CHECK picture:

    test_step\functional\902051\press_button_1.png    held 1.0 s
    test_step\functional\902051\press_button_2.png    held 0.5 s

A missing picture fails the step before any hint is shown - there would be nothing
to point at, and an operator staring at an empty box is worse than a clear error.

The hint is not modal: the station stays usable while it is up, and it comes down
by itself however the wait ends - marker, timeout or Stop. It cannot be dismissed
by hand either: there is no close button, and Esc is ignored. A hint that vanishes
while the run still waits would leave the operator with nothing telling them what
the run is waiting for.
Nothing is written to the port at any point: a command in that stream would spoil
the output being watched. By default the wait has no limit; add one with a
semicolon:

    BUTTON_CHECK,xaaUy;5   give up after five seconds and fail the step

The semicolon rather than a comma because a comma in the Command column is a CSV
separator. A comma inside the marker itself is fine either way. A marker split
over two reads is still found, and Stop works while the hint is up.


Reading the LCD's data channel
------------------------------
LCD_QUERY reads one field out of the frame the LCD_DATA board keeps printing. The
board sends its frame on its own, over and over, so the step only listens - like
BUTTON_CHECK, nothing is written to the port:

    1,1,LCD_DATA,LCD_QUERY,VAC_RMS,,,STOP,Mains,0,1,Measure VAC,Read the mains voltage

The Command column is the field name, as it appears in the frame (`VAC_RMS=230.5`).
The value becomes the step's response and its measurement, so PassCriteria judges
it exactly like a QUERY reading - a named limit from limits.csv, or an expression.
With no PassCriteria the step is N/A and the value is still recorded.

A frame is cut out of the stream by its own first and last fields
(`VAC_RMS=...` through `TIME_DISPLAY=...`), one `key=value` per line. The two
markers frame it whatever line ending the panel sends and however many fields the
firmware prints, so an added field or a non-numeric clock reading does not break
the read. A frame that is still arriving has no closing `TIME_DISPLAY` line yet
and is skipped: only the last frame that arrived whole is read, and the step never
picks up half of one.

By default the step waits up to ten seconds for a whole frame and then fails with
what it did receive. Give it another limit, or none at all, with a semicolon:

    LCD_QUERY,VAC_RMS;30   wait thirty seconds
    LCD_QUERY,VAC_RMS;0    wait without a limit (Stop still works)

A field the frame does not carry fails the step and lists the fields it does
carry. LCD_QUERY only runs against the LCD_DATA board: naming any other device
fails the step rather than silently reading the wrong port.


Averaging a reading
-------------------
LCD_QUERY_CAL averages one field over several frames, dropping the tails first. Its
Command column holds four comma-separated values - field, sample count, interval in
seconds, and the share of samples dropped from each end. Quote the cell: its commas
are CSV separators.

    1,1,LCD_DATA,LCD_QUERY_CAL,"POWER_USB,10,0.5,0.05",,,STOP,LCD_Load_Current,0,1,Measure,Average the reading

Ten samples half a second apart; then the lowest 5% and the highest 5% are dropped
and the rest averaged. Any share above zero drops at least one sample from each
end - 0.05 of ten samples is half a sample, and leaving the outliers in place
would defeat the point. Above that the share is taken from the count: 0.05 of a
hundred samples drops five from each end. The average becomes the response and
the measurement, so PassCriteria judges it exactly like an LCD_QUERY reading - a
named limit or an expression.

Each sample comes from a fresh whole frame, the frames are only read (nothing is
written to the port), and Stop works while the step waits between samples. A field
that is missing or not a number fails the step instead of averaging it.


Scripting steps
---------------
SCRIPTING runs a Python file from scripts\ beside the exe, in the station's own
process, so the script can use the instruments the program has already connected:

    1,1,,SCRIPTING,"flash_bootloader,DTG_custome_bootloader_V4.bin",,,RUN,,0,1,Flash,Flash

The Command column is `<script name>[,<arg>,...]`, and the name maps to
`scripts\<name>.py` - no extension in the table. Quote the value: its commas are
CSV separators. The Device column stays empty - the step brings no device of its own
to the start gate.

These names are already set when the script starts:

    args            the arguments from the Command column, as a list of strings
    metadata        the run's own dict (ProductSerial, WorkOrder, ...)
    device_manager  the connected adapters, e.g. device_manager.get_adapter("PSU1")
    log("...")      one line on the Log page

Whatever the script prints becomes the step's response in ft_detail. sys.exit(0)
means PASS; any other exit code means FAIL, and an exception fails the step with
its message. A script that is not there fails the step and names the file it looked
for, and the name may not point outside scripts\.

The script runs on the runner thread and cannot be interrupted: one that never
returns holds the run, and Stop is only acted on once it does. There is no timeout.

build.bat copies scripts\ into the release beside the exe, so giving a station a
new script is a folder copy, not a rebuild. scripts\example.py is a starting point.

Scripts that come with the station:

    "STM32Prog,<bin>[,<address>]"             bootloader, needs the stm32cubeprog package
    "STM32Prog_subprocess,<bin>[,<address>]"  bootloader, needs STM32CubeProgrammer only
    "image_loader[,<image>[,<loader>]]"       LittleFS image into external flash
    "fw_loader[,<app.bin>]"                   main app into internal flash

A relative file name is looked for in scripts\ first, then beside the exe.
image_loader uses img_lfs.hex and BY25Q128_DTG.stldr from beside the script, and
fw_loader uses DTG_App_v_01_15.bin - all three names are set in the scripts
themselves, so neither step needs arguments. image_loader writes at 0x90000000
through the external loader; fw_loader checks its stack pointer and reset vector
and writes at 0x08000000. Both verify and hardware-reset, and neither writes the
SN block in internal flash.


Waiting for a device to be plugged in
-------------------------------------
WAIT_DEVICE holds the run until a serial device with a given USB id is there. The
Device column is not needed - the step is a gate on its own, and it reports the
port it found:

    1,1,,WAIT_DEVICE,1027:24577,,,RUN,,0,1,Wait for the board,Wait for the board to appear

The Command column is `<vid>:<pid>`, with exactly one colon. Either half may be
left empty, and an empty half means "any": `:24577` waits for that product id on
any adapter, `1027:` for that vendor id whatever it reports. Plain digits are
decimal (1027:24577), and an 0x prefix - or a value that only reads as hex - is
taken as hex (0x0403:0x6001, 0403:6001); the base is chosen for the pair, so both
halves always agree.

A hint can be put in front of it, shown while the run waits:

    1,1,,WAIT_DEVICE,Please plug the board in|1066:6451,,,RUN,,0,1,Wait,Wait
    1,1,,WAIT_DEVICE,"Please plug the board in,1066:6451",,,RUN,,0,1,Wait,Wait

'|' is the separator to prefer: a comma in the Command column is a CSV column
separator, so a comma only works when the whole value is quoted. The hint is the
same kind of window BUTTON_CHECK uses - one sentence, no buttons, no close button,
Esc ignored - and the runner takes it down by itself when the device appears, the
wait times out or the run is stopped. Only the video-less version of it: no
picture.

Naming a device in the Device column also connects it, when the later steps need
to talk to it:

    1,1,LCD,WAIT_DEVICE,1027:24577,,,RUN,,0,1,Wait for the board,Connect it too

The port list is polled every half second. A device that is already connected
passes at once, without listing anything. A port that is there but cannot be
opened yet is retried, and the reason is reported if the wait runs out. By default
there is no limit; add one with a semicolon:

    WAIT_DEVICE,1027:24577;30

This is the one place the station looks for a device during a run: its own
health-check scan is paused while a run is in progress, so a step cannot lean on
it. Only the port list is read - nothing is sent to the port to ask who it is.

Note that a device the program names is also part of the start gate: with the
station released, a missing board keeps Start disabled before the run ever
begins. A WAIT_DEVICE step that names the device takes it out of the gate by
itself - that is the program saying "I will connect this one mid-run". A device
the run merely powers up, with nothing to wait for, is declared in the program's
devices.csv with `Deferred = 1` instead (see "What the program needs" above).


Reading the UPS packet
----------------------
A UPS does not answer questions: it streams a fixed binary message, 112 bytes per
frame. Two actions read one value out of it, and both need Device = UPS:

    READ_UPS    <field>                read the field once, judged like QUERY
    WAIT_UPS    <field>,<timeout_sec>[,<gif_name>]
                                       poll until PassCriteria matches or time is up

    22,1,UPS,READ_UPS,ups_mb_soc,,,RUN,ups_mb_soc,0.5,1,Pack SOC,Read the pack SOC
    37,1,UPS,WAIT_UPS,ups_state,3,,RUN,"==1.4",0.2,1,Charging,Wait for the charger to settle

READ_UPS aborts as N/A when the run is stopped; WAIT_UPS needs a PassCriteria and
gives up after the timeout it is given. Neither writes anything to the port - the
station cuts a frame out of the stream and reads the field out of that frame.

The optional third field names a GIF to loop in a hint while the step polls:
'WAIT_UPS,"ups_mb_soc,0,plug_in"' shows plug_in.gif until the value matches, the
timeout runs out or Stop is pressed. The GIF is looked up beside the step table
like a VISUAL_CHECK picture, with .gif as its extension; a missing file fails the
step before the hint comes up. The hint is non-modal and cannot be closed by hand:
the run takes it down when the wait ends.

Field names come in two families. The raw one is what the word holds; the
engineering one has the unit applied. Either can be named:

    ups_mb_soc      the pack SOC, as the integer the frame carries
    soc             the same word, raw

Names are matched without regard to case or surrounding spaces (UPS_MB_SOC,
ups_mb_soc and Ups_Mb_Soc are one field), but the ups_ prefix is part of the
name: TEMP_CN alone is not a field, ups_temp_cn is. A misspelt field fails the
step and lists every name there is.

Words 0-32 (the measurements):

  word  raw field            engineering field      unit, scale
     0  ac_v_raw             ups_ac_v               V  RMS,     x0.1
     1  mb_v_raw             ups_mb_v               V,         /100
     2  mb_fet_on            ups_mb_fet_on          0/1 flag
     3  bb_chg_stat          ups_bb_chg_status      status code
     4  bb_tchg_raw          ups_bb_tchg            degC,      /100
     5  mb_i_raw             ups_mb_i               A,         /100
     6  mb_cell_vmin_raw     ups_mb_vcellmin        V,         /100
     7  sw_fault_code        ups_fault_code         fault code
     8  ac_p_raw             ups_ac_p               W,         x0.1
     9  bb_v_raw             ups_bb_v               V,         /100
    10  bms_ok               ups_bms_ok             0/1 flag
    11  state_raw            ups_state              state,     x0.1
    12  vhv_raw              ups_vhv                V,         x0.00080566x400
    13  bb_i_raw             ups_bb_i               A,         /100
    14  vlv_raw              ups_vlv                V,         /100
    15  mb_cell_vmax_raw     ups_mb_vcellmax        V,         /100
    16  mb_safety_stat       ups_safety_stat        status code
    17  mb_tint_raw          ups_mb_tint            degC,      /100
    18  bb_cell_vmax_raw     ups_bb_vcellmax        V,         /100
    19  bb_cell_vmin_raw     ups_bb_cell_vmin       V,         /100
    20  bb_cell_tmax_raw     ups_bb_tcell           degC,      /100
    21  temp_bat_raw         ups_temp_bat           degC,      /100
    22  fg_ok                ups_fg_ok              0/1 flag
    23  mb_cell_tmax_raw     ups_mb_tcell           degC,      /100
    24  soc                  ups_mb_soc             %,         as is
    25  mb_safety_fault      ups_safety_fault       fault code
    26  bb_tint_raw          ups_bb_tint            degC,      /100
    27  temp_cn_raw          ups_temp_cn            degC,      /100
    28  temp_tf_raw          ups_temp_tf            degC,      /100
    29  p_usb_raw            ups_p_usb              as is
    30  soh                  ups_mb_soh             %,         as is
    31  cycle_count          ups_mb_cycle_cnt       count
    32  time_raw             -                      as is, no engineering name

Words 33-43 and 44-54 are the two serial numbers, 11 words each, ASCII:

    ups_mb_sn          the pack serial, e.g. 905021031112612000101
    ups_ups_sn         the UPS's own, blank (0xFF) on the rigs seen so far

Word 55 is the firmware version, and it is also the frame check:

    ups_sw_version     162 on the bench; a frame is only believed when this word
                       is 160-170, because a window taken mid-message still
                       decodes into 33 plausible numbers

A stream whose version word is outside that range fails the step rather than
reporting a shifted frame as a measurement. The error says what the port actually
sent: nothing at all (silent), text with a short preview (an LCD panel's FTDI port
shares the UPS adapter ids), the repeated 112-byte frames' version word when the
stream is frames this station does not know, or the byte count of anything else.
The station reads a two-frame window and cuts the frame out of it, so it does not
matter where in the stream the read starts.

The frame a read returns is a fresh one. Clearing the port is not enough on its
own: a frame the adapter had already latched keeps arriving after the clear, and on
the bench that frame was read back as the answer one state late (a load switched by
the step before still showed the old current). So a read clears the port, waits
0.25 s - about one frame's time on the wire at 9600 baud - for that frame to land,
clears again to throw it away, then waits 0.5 s for the next frame. The window is
searched from its newest end, so when two frames are in hand the later one wins.

That costs about 1.8 s per step: the 0.25 s settle, the 0.5 s wait, and the read
itself. WAIT_UPS goes through the same read, so each of its polls pays it too; with
the 1 s poll interval a wait asks about every 2.5 s. A wait with no timeout (0) is
unaffected in meaning - it simply takes a little longer to notice a change. What
the waits cannot remove is the UPS's own period: a frame about once a second means
a reading can never describe the state closer than that, however quickly it is
read.

The PCBA programs - BPS, flash streams and calibration
------------------------------------------------------
The two PCBA step tables are the tester's own, so the actions they are written
against are here too. These are the ones a program cannot run without; the step
semantics are BTS's, and the numbers they write were verified on the bench there.

  BPS_WRITE        cmd_code,value,data_bytes      a raw CAN command to a BPS
  BPS_READ         cmd_code,data_bytes            its reply, judged like QUERY

    BPS_WRITE,0x0000,1,1        switch the supply on
    BPS_READ,"0x0020,2"         read the model, compared against a named limit

  A BPS is opened for the step and closed again, because two supplies share one
  PCAN channel. The model a supply reports is what tells them apart: a token
  written BPS-48 takes the channel holding the 48 V unit and BPS-12 the 12 V one,
  so a rig is wired by naming the supplies it has.

  FLASH_IMAGE      <name>.fs      a TI BQ flash-stream file, replayed over I2C

  The file is looked for beside the step table first, then in config\flash_stream\
  beside the station: a program that ships its own image keeps it next to its table
  the way its pictures are kept, and the shared folder is for one several programs
  flash. It holds W (write), C (compare) and X (delay) lines. The I2C address each
  line carries is ignored: the Device column decides which chip is written
  (MCP:0x08 BQ76952, MCP:0x55 BQ34110), so one file can serve either. The BQ34110
  answers at 0x0B while it is in ROM mode, so its writes and compares fall back to
  that address. A byte that does not read back fails the step with the line number
  it came from.

  TOGGLE           channel,ON|OFF  one relay of the board the Device column names

  A relay board is sized by the name the rig gives it: RLB32-1 has 32 channels and
  RLB8-2 has 8, because devices.csv has no column for the count and a command for
  channel 20 is refused by an 8-channel board. A name without a count (RLB, RLB1)
  keeps the type's default of 8.

  CHECK_PF         <code>         one permanent-fail flag: 0 clear, 1 triggered
  CHECK_SAFETY_A   <code>         one safety-A flag across alert (0x02) and status (0x03)

  Only the codes the tables use are known, and an unknown one is refused with the
  list of the rest (CHECK_PF: SUV/SOV/SOCC/SOCD/SOT/SOTF/CUDEP/SCDL/VIMA/2LVL/
  CMDF/VREF/TOSF...; CHECK_SAFETY_A: CUV/COV/OCC/OCD1/OCD2/SCD). Both output 0 or
  1, so a step that writes ==1 in PassCriteria is judged - BTS left that criterion
  unjudged and would pass a triggered flag.

  MCP_WRITE_SUB    0x0000-0xFFFF  a subcommand to 0x3E/0x3F in one I2C transaction
  GET_RAW_ADC                     the current channel's averaged raw counts
  GET_ADC          sensor[,samples,interval]
                                  one cell/Pack/TOS/LD sensor, averaged

  CAL_BOARD_OFFSET   -                zero-current ADC calibration (0x08) or the
                                      BQ34110 board offset subcommand (0x55)
  CAL_CC_OFFSET      -                BQ34110 CC offset, then save
  CAL_CCC          [step]             both gains, from the counts GET_RAW_ADC took
  CAL_TEMP         sensor,temp        one temperature sensor, temp in C or [step]
  CAL_VOL          sensor,voltage     0x08: one sensor's gain; 0x55: the divider
  CAL_CURR         amps               0x55: CC gain and CC delta

    CAL_TEMP,"TS3,25.45"
    CAL_CCC,[67]                      the [67] is the GET_RAW_ADC step before it
    CAL_VOL,"cell_1,[91]"             the applied voltage, read from step 91

  A calibration writes to the chip and reports what it wrote; none of them carries
  a PassCriteria, so they are recorded as PASS once the write went through. What
  they need is time: they sample five times a second apart, and the voltage one
  samples again while its readings scatter by more than 2%.

The limits these programs are judged by came from the tester's own files:
functional\901050, pcba\905021 and pcba\905051 each keep a limits.csv beside their
table. functional\905021 is the one program still unfilled - its MB_ values are in
no file here, and a limit row with neither Min nor Max passes every reading, so it
needs those numbers before it means anything.


Where the result goes
---------------------
One ft_result row per run and one ft_detail row per step - the tester's own log
line, one column per field - written in one transaction. The unit is bound by
item.serial: a serial that is not in the table stops the run before it starts.

A unit may be tested again after repair, so nothing refuses a second run; the
key on ft_result is (item_id, produced_time).


Bench debugging - running with no database
------------------------------------------
A rig being brought up needs a run that is not a production record. Two ways:

  * `[bench] connection_check = false` in config.ini - the station itself stays in
    charge of the GUI, but Start is not held back by the devices, the operator is
    recorded as BENCH, the scanned serial is taken on trust and the run is written
    to result\ instead of ft_result. The Run page says so in a red banner, and the
    health check still paints the real device state. Set it back to true for
    production: a station whose runs are not recorded is not testing anything.
    With the switch off the station also has no database at all: no employee list,
    no unit lookup, no upload queue and no flush timer.
  * the engineer package, Seakuda Functional Test - Eng (build.bat eng / ft-eng) -
    the same FT engine and every program, with its own PyQt5 engineer window: the
    seven pages Connection / Configuration / Run / Status / Manual / History / Log,
    the BTS controls and the BTS Debug Mode (checkbox + From Step, pausing with
    Next / Stop / Exit Debug Mode), and no database at all. Configuration picks any
    program in test_step\; every run keeps result\<serial>-<time>.csv and appends
    result\history.csv. BTS itself stays an independent tool (build.bat bts).

`[bench]` is read by every build. It has nothing to do with the ledger's revision:
a bench run is still stamped with the revision it was made under, it just is not
uploaded.


PCBA mode - testing boards at the supplier's site
-------------------------------------------------
PCBA boards are tested at the supplier's site, and the station network is not
reachable from there. A PCBA variant (variant.ini test_type = PCBA) therefore
switches the station off the database by itself - there is no second switch to set,
and a copy handed to the supplier cannot upload anything:

  * the operator, product id and work order are not recorded: the page shows those
    three fields disabled, and the scanned serial is taken on trust (there is no
    item table to look it up in). The variant's model is the board's model,
  * no employee list, no unit lookup, no upload queue and no flush timer - the
    station never opens a connection, so it starts in seconds and the Log page is
    not filled with "Database Error",
  * each run is written as one CSV beside the boards:
    data\pcba\<model>\<serial>_r<revision>.csv. The columns are the tester's own step
    log (Step, Timestamp, Device, ..., TestDescription), and the revision the run was
    made under rides in the file name - the columns have nowhere to keep it. A board
    tested again keeps its first file: the later run is
    data\pcba\<model>\<timestamp>_<serial>_r<revision>.csv.

Everything else is unchanged: the same devices must be green, the same steps run,
and the same limits decide PASS/FAIL. The title bar reads "[PCBA - OFFLINE]" and the
Run page carries a banner, so a station that never uploads cannot be mistaken for
one that does. PCBA is a variant of this application, not a mode a station can be
switched into by editing a file.


Logs
----
data\activity_log.csv, written by the Log page. In-memory step detail for the
current run is on the Run page; the durable copy of every step is ft_detail.


Building
--------
From the repository root:

    build.bat ft                 every variant in apps\SkSB_FT\variants.csv
    build.bat ft pcba 905051     one variant
    build.bat eng                the engineer package (Seakuda Functional Test - Eng)
    build.bat                    every app (engineer package included)

Each release lands in release\<release name>\ (e.g.
release\Seakuda Functional Test - PCBA - 905051 - Rev1\), with config.ini, variant.ini
and only that program's step table beside the exe.
Dependencies build from the repository's single env\; install them once with
`env\Scripts\python -m pip install -r requirements.txt`.
