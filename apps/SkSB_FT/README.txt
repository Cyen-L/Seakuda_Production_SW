Seakuda Functional Test (SkSB_FT) V1.0
=======================================

The Functional Test station: it runs one test program against one unit at a
time, and writes the result to the database.

The test program is the tester's own CSV (the BTS step-table format). config.ini
names the file, so the station is set up by editing one file next to the exe.


Running it
----------
From the repository root:

    env\Scripts\python.exe apps\SkSB_FT\main.py


Configuration - config.ini
--------------------------
Copied beside the exe by build.bat. It is not committed because it holds the
database password; config.ini.example shows every setting.

  [database]  host / port / dbname / user / password
  [test]
      steps_csv   the step table to run (relative to the app folder, or absolute)
      limits_csv  the named limits the PassCriteria column refers to
      model       optional: the item model id this program may test
      test_type   what ft_result.test_type records: PCBA or Functional
  [devices]       optional: pin an instrument to a port when it does not answer
                  *IDN? and so cannot be found automatically
  [debug]         optional: `enabled = true` runs the station with no database at
                  all - see "Debug mode" below


The Run page
------------
Three panels:

  Connection           One row per device the loaded program names - green when
                       it is there, red when it is not.
  Current Product &    Who is working (employees with ft_access), the scanned
  Operator Info        unit serial, and what the database says it is.
  Test Steps           The progress bar and the live step table.

Start is refused until every device is green, an operator is picked and the
scanned unit is known. Stop ends the run at the next safe point and still runs
the FINAL (teardown) steps.


The five-second health check
----------------------------
Every five seconds the station brings up any missing device and asks the
connected ones whether they are still there:

  * an instrument that identified itself when it connected must keep answering
    *IDN?; one that is silent is only judged by whether its port still takes a
    write and a read,
  * the MCP2221 is asked to read one byte from each I2C address the program uses
    (0x08 BMS, 0x55 gauge), so a chip that is not on the bus shows red,
  * a device that fails is dropped, so the next pass can pick it up again.

The check is paused while a test runs - probing an instrument mid-step would
fight the step for the same port.

Auto connect recognises an instrument by manufacturer and model (Rigol DM3058E,
ITECH IT6154/IT8702, GWInstek APS7100/GPM8213). Anything else is pinned in
[devices] in config.ini.


Where the result goes
---------------------
One ft_result row per run and one ft_detail row per step - the tester's own log
line, one column per field - written in one transaction. The unit is bound by
item.serial: a serial that is not in the table stops the run before it starts.

A unit may be tested again after repair, so nothing refuses a second run; the
key on ft_result is (item_id, produced_time).


Debug mode - running with no database
-------------------------------------
For a rig that cannot reach the station network, `[debug] enabled = true` in
config.ini switches the database off completely:

  * no employee list, no unit lookup, no upload queue and no flush timer - the
    station never opens a connection, so it starts in seconds instead of timing
    out, and the Log page is not filled with "Database Error" every minute,
  * the operator is always DEBUG and the scanned serial is taken on trust; the
    program's [test] model is recorded as the unit's model,
  * every run is appended to data\debug\ft_result_debug.csv and
    data\debug\ft_detail_debug.csv - the queue's own columns, in a folder
    offline.flush() never reads, so a debug run cannot reach ft_result even by
    accident. The item_id column holds the serial, which is what a hand import
    would have to resolve anyway.

Everything else is unchanged: the same devices must be green, the same steps run,
and the same limits decide PASS/FAIL. The title bar reads "[DEBUG]" and the Run
page carries a red banner, so a debug station cannot be mistaken for a released
one. Anything left in the offline queue by an earlier session stays there until
debug is switched off again.


Logs
----
data\activity_log.csv, written by the Log page. In-memory step detail for the
current run is on the Run page; the durable copy of every step is ft_detail.


Building
--------
From the repository root:

    build.bat ft        (or build.bat, which builds every app)

The release lands in release\Seakuda Functional Test\, with config.ini and the
test-program CSVs beside the exe. Dependencies build from the repository's single
env\; install them once with `env\Scripts\python -m pip install -r requirements.txt`.
