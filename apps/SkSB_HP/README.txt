Seakuda HiPot Station V1.1 - README
===================================

WHAT THIS STATION DOES
----------------------
Electrically safety-tests a **finished product** (the 20-digit serial BC assigns).

The station programmes each step itself over the serial link: it switches the
tester to MANU, selects the step, writes that step's function, applied voltage or
current, high limit and test time into it, then starts it and reads the verdict.
Nothing is left to what happens to be stored on the tester. The steps run in order;
the first failure stops the pass.

Those values are NOT baked into the app: they are config.ini's [hipot] / [ground]
section - which MANU step, the function, and the lines that programme it - so a
station can be re-parameterised on the machine without rebuilding anything. See
CONFIGURATION.

Three kinds of step are recorded, so a result can be labelled:

    ACW  AC withstand - a high AC voltage across the insulation; leakage current
    DCW  DC withstand - the same, with a DC voltage
    GB   ground bond  - a high current through the earth path; ground resistance

The SAME application runs at two stations; config.ini's [test] station picks which,
and that station's section holds its step:

    hipot    one MANU step: the withstand - ACW 1.500 kV for 2.0 s as shipped
    ground   one MANU step twice: the ground bond, 30.00 A for 1.0 s as shipped,
             with the operator changing the physical setup (the leads) in between -
             the station pauses and waits for OK

RESULTS GO TO THE DATABASE
--------------------------
One pass writes one `hp_result` row (who, which product, when, overall verdict)
and one `hp_detail` row per run: the run's ordinal, the kind (ACW, DCW or GB), the
applied setpoint, the high limit, the measured value, the duration and its verdict.
Everything but the limit is read from the tester's `MEASure?` reply; the limit comes
out of the line the station sent (`...:CHISet` / `...:RHISet`, see hipot.high_limit),
because the tester judges against it but never echoes it - a programme that sets no
limit records NULL rather than a limit nobody set. The reply format is

    <function>, <judgment>, <test voltage/current>, <measured>, <time>
    ACW,PASS,1.500kV,0.005 mA ,T=002.0S
    GB,PASS,30.00A,050.2m ohm,T=001.0S
    ACW,FAIL,1.500kV,0.010 mA ,R=000.5S

so the measured value is the fourth field (the third is the setpoint). A product
may be tested again (a failed unit is repaired and re-run), so the serial is not
unique; the key is (product_serial, produced_time). This is not the "measure once"
rule that BS / PC / WD follow for batteries.

The scanned serial must already be an item: BC registers the finished product, and
this station never creates one. The station is offline-first: with the database
unreachable it checks the serial against a cached list of products, runs the test,
and queues the result locally, uploading it once the database is back.

OFFLINE
-------
Under data/ next to the executable:
    employee.csv / model.csv / product_item.csv
        cache copies (database -> local), refreshed every 5 minutes while online.
        product_item.csv holds the product serials, so "this serial was built" can
        still be checked with the network down.
        The shape of a serial is not cached: it is a constant in shared/serials.py.
    hp_result.csv / hp_detail.csv
        upload queues, drained every minute while online and emptied as they upload.
        hp_result.csv is one row per pass; hp_detail.csv one row per run, linked by
        (product_serial, produced_time).

Under result/ next to the executable:
    <serial>-<yyMMddHHmmss>.csv
        local archive copy, one CSV per pass, kept whether the database took the
        pass or it went to the upload queue. Never uploaded or removed; a second
        pass with the same serial and timestamp gets a _2 suffix instead of
        overwriting the first.

A pass taken offline is stored in those queues; the status line says "Saved locally
- it will upload when the database is back". A row the database refuses for a
permanent reason stays in the queue and is reported in the Log ("Upload rejected").
A station that has never synced has no product cache, so it cannot verify a serial
offline and says so - connect once to fill the cache.

FILES
-----
    main.py             Entry point: builds QApplication and MainWindow
    main_window.py      Window: Run + Log tabs, Online/Offline mode, activity log
    tab_run.py          "Run" tab: employee, product serial, Start/Stop, step table, verdict
    tab_log.py          "Log" tab: the activity log (up to 2000 entries), clear button
    tester.py           QThread that runs the station's MANU runs, plus probe(),
                        which re-confirms the tester on the port the station knows,
                        and detect(), which finds it by asking every COM port *IDN?
    hipot.py            The command vocabulary (MANU / MEASURE? / the *IDN? match),
                        how many runs each station makes, and the reply parser
                        (pure logic; what each station programmes is config.ini's)
    offline_store.py    Offline-first data layer: local CSV cache, upload queue,
                        and the result/ archive copy
    store.py            Online/Offline mode, cache/queue timers, background calls
    serials.py          Re-exports the shared serial rules (shared/serials.py)
    config.py           Reads config.ini ([database], [serial], [test] and each
                        station's step: [hipot] / [ground])
    paths.py            Locates config.ini, data/ and result/ next to the exe when frozen
    tasks.py            Runs blocking calls on a background thread
    logger.py           Activity log backed by shared/activity_log.py
    test_hipot.py       Unit tests for hipot.py (run: python test_hipot.py)
    test_config.py      Unit tests for the config.ini step (run: python test_config.py)
    test_offline_store.py  Unit tests for the hp_detail rows, database stubbed
                        (run: python test_offline_store.py)
    config.ini.example  Template; copy to config.ini and edit
    data/               activity_log.csv and the caches/queues live here
    result/             one archived CSV per pass lives here

CONFIGURATION (config.ini, next to the executable)
--------------------------------------------------
    [database]
    host / port / dbname / user / password   PostgreSQL connection (role seakuda)

    [serial]
    idn_match  substring the tester's *IDN? reply must contain (default GPT-9804)
    baudrate   115200
    timeout    0.2
    port       optional hint: a port to try first; leave empty to scan all ports
    Serial number lengths, in digits (0 or a missing key = the shared line rule):
    model_prefix_length   leading digits that name the model (default 6)
    part_length           component serial length (default 16)
    battery_length        battery serial length (default 14)
    product_length        assembled product serial length (default 20)

    [test]
    station         which station this copy runs at: "hipot" or "ground"
    result_timeout  seconds to wait for a run's result before giving up

    [hipot] / [ground]   what that station programmes the tester with. Only the
                         section [test] station names is used; the other is carried
                         so the machine can be moved between stations by editing
                         that one line.
    step        which MANU step on the tester to select and programme
    kind        ACW (AC withstand), DCW (DC withstand) or GB (ground bond): the
                function the step is run as, and what the result is recorded as
    program     the lines that programme the step, one command per line, sent in
                this order - INDENT every line, an unindented one ends the list.
                These are the tester's own SCPI lines, so a setting this app has
                never heard of (a ramp time, say) can be added here, and the
                numbers use the tester's units: kV for the voltage, mA for the
                ACW/DCW leakage-current limit, A for the GB current, mΩ for the GB
                resistance limit, seconds for the times.

                The test time is also how the station knows how long to keep off the
                port while the test runs: it reads the `TTIMe` line (the ramp time
                `RTIMe` is part of that time, not extra - see OPERATION step 6), so a
                longer test there means a longer wait here, with no other setting to
                keep in step.

    The station sends MAIN:FUNCtion MANU, MANU:STEP <step>, MANU:EDIT:MODE <kind>
    (built from `kind`, not listed), then your lines, then FUNCtion:TEST ON.

    Anything but step / kind / program in a station's section stops the station at
    startup and names the key, rather than ignoring it; so does an empty `program`
    (it would leave the tester running whatever it happens to hold).

OPERATION
---------
1. The window shows Online when the database answers, Offline otherwise. This
   station cannot test while Offline.
2. Pick the operator (only employees with hp_access = TRUE and active appear).
3. The tester is found automatically and watched automatically: the station asks
   every COM port *IDN? when it starts, and every 5 seconds after that it either
   re-confirms the port it is using or scans for the tester again. There is no
   "Find Instrument" button and no port setting: the port is never chosen by hand.
   Start stays disabled until a tester answers; the status line says which port it
   is on, and says so when a tester that was connected stops answering.
4. Scan the finished-product serial and press Start (or Enter). The station
   checks the serial's shape (20 digits, product prefix) and that the product is
   already registered, then runs the station program from config.ini. The ground
   station pauses once, for the setup change.
5. Each step's measured value and verdict appear as it finishes; the overall
   PASS / FAIL is shown and saved. Press Stop to abort - an aborted pass is not
   saved.
6. While a test is running the station does not talk to the tester at all: it
   programmes the step, starts it, lets the serial port go, waits the run out and
   then takes the port again to read the verdict. That is not tidiness - writing to
   the tester once the high voltage is up makes the link refuse further writes
   (Windows error 22, "the device does not recognize the command") and swallows the
   tester's answers, so a pass either died or waited for a verdict that never came.
   How long to wait comes from the run's own programme: its test time (the line ending
   `TTIMe`; the ramp time `RTIMe` is a stage inside that time, not extra - see
   hipot.test_seconds), plus a second of cushion. A programme that sets no test time
   gets 5 seconds and then relies on the verdict wait (result_timeout).
7. A run's verdict is the tester's own. If the tester answers but never says PASS or
   FAIL, the pass records the reading it did get, fails, and the Log gets a "No
   verdict" entry with the tester's last raw reply - that is what to look at when a
   run never finishes. A write the port refuses while a step is being programmed
   still stops the pass, and the message names the command it died on.
8. Only one program can have the tester's COM port open - the port is exclusive, so a
   second one is refused with "Access is denied" when it opens. That makes the two
   failures easy to tell apart: an open refused says something else is holding the
   port (a terminal, the tester's own software, another copy of this app, or a
   Jupyter kernel, which holds a port open until the kernel is restarted); a write
   refused halfway through says the link, which is the high voltage - see step 6.
