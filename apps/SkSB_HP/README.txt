Seakuda HiPot Station V1.0 - README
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
section (which MANU step, the function, and the three values), so a station can be
re-parameterised on the machine without rebuilding anything. See CONFIGURATION.

Two kinds of step are recorded, so a result can be labelled:

    ACW  AC withstand - a high AC voltage across the insulation; leakage current
    GB   ground bond  - a high current through the earth path; ground resistance

The SAME application runs at two stations; config.ini's [test] station picks which,
and that station's section holds its step:

    hipot    one MANU step: the AC withstand, 1.500 kV for 2.0 s as shipped
    ground   one MANU step twice: the ground bond, 30.00 A for 1.0 s as shipped,
             with the operator changing the physical setup (the leads) in between -
             the station pauses and waits for OK

RESULTS GO TO THE DATABASE
--------------------------
One pass writes one `hp_result` row (who, which product, when, overall verdict)
and one `hp_detail` row per run: the run's ordinal, the kind (ACW or GB), the
applied setpoint, the measured value, the duration and its verdict - all read from
the tester's `MEASure?` reply. Only the high limit stays NULL: the tester does not
echo it. The reply format is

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
    employee.csv / serial_rule.csv / model.csv / product_item.csv
        cache copies (database -> local), refreshed every 5 minutes while online.
        product_item.csv holds the product serials, so "this serial was built" can
        still be checked with the network down.
    hp_result.csv / hp_detail.csv
        upload queues, drained every minute while online and emptied as they upload.
        hp_result.csv is one row per pass; hp_detail.csv one row per run, linked by
        (product_serial, produced_time).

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
    hipot.py            MANU commands, the SCPI lines each step is programmed with
                        (STEP_COMMANDS), how many runs each station makes, the
                        MEASURE? reply parser and the *IDN? match (pure logic)
    offline_store.py    Offline-first data layer: local CSV cache + upload queue
    store.py            Online/Offline mode, cache/queue timers, background calls
    serials.py          Re-exports the shared serial rules (shared/serials.py)
    config.py           Reads config.ini ([database], [serial], [test] and each
                        station's step: [hipot] / [ground])
    paths.py            Locates config.ini and data/ next to the exe when frozen
    tasks.py            Runs blocking calls on a background thread
    logger.py           Activity log backed by shared/activity_log.py
    test_hipot.py       Unit tests for hipot.py (run: python test_hipot.py)
    test_config.py      Unit tests for the config.ini step (run: python test_config.py)
    config.ini.example  Template; copy to config.ini and edit
    data/               activity_log.csv lives here

CONFIGURATION (config.ini, next to the executable)
--------------------------------------------------
    [database]
    host / port / dbname / user / password   PostgreSQL connection (role seakuda)

    [serial]
    idn_match  substring the tester's *IDN? reply must contain (default GPT-9804)
    baudrate   115200
    timeout    0.2
    port       optional hint: a port to try first; leave empty to scan all ports

    [test]
    station         which station this copy runs at: "hipot" or "ground"
    result_timeout  seconds to wait for a run's result before giving up

    [hipot] / [ground]   what that station programmes the tester with. Only the
                         section [test] station names is used; the other is carried
                         so the machine can be moved between stations by editing
                         that one line.
    step        which MANU step on the tester to select and programme
    kind        ACW (AC withstand) or GB (ground bond): it decides which commands
                the values are written into, and what the result is recorded as
    set_value   ACW: applied voltage in kV.  GB: applied current in A.
    high_limit  ACW: leakage-current limit in mA.  GB: resistance limit in mΩ.
    test_time   the run's length in seconds

    A key left out falls back to the value the app ships with. Something that is
    not a number, or a kind that is not ACW/GB, stops the station at startup and
    names the line at fault.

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
