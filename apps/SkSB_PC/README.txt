SEAKUDA POLARITY CHECKER V1.0 - README
========================================

WHAT THIS PROGRAM DOES
----------------------
The polarity checker verifies the cell polarity of BAT360-8 battery packs with a
camera and a YOLO detection model, and records every accepted pack in the
"pc_result" table, with the pack image in "pc_image".

Two packs are usually checked in one run. The operator scans the serial number of
the top pack first and the serial number of the bottom pack second; the camera
sees both packs in a single frame, and each serial number is stored together with
the cropped image of its own pack.

Alternatively the operator enters one serial number only and leaves the other
field blank, which checks a single pack on its own. In that case the camera must
find exactly 28 cells; anything else is rejected as a count mismatch.

PROJECT STRUCTURE (DETAILED)
----------------------------
.
├── camera.py               # CameraWorker thread: reads frames, runs the model, snapshots pack crops
├── config.ini              # Runtime settings (auto-generated with defaults; edit as needed)
├── config.py               # Loads config.ini, resolves the model path
├── database.py             # PostgreSQL access (ping, employees, unit/work order checks, pc_result + pc_image insert)
├── detection.py            # Pack/row splitting, polarity check, image annotation, per-pack crop, JPEG encoding
├── hold_timer.py           # Counts how long the detection has stayed continuously OK
├── logger.py               # ActivityLogger: writes entries to data/activity_log.csv
├── main.py                 # Entry point: starts the GUI
├── main_window.py          # Main window with the Run and Log tabs, online/offline handling
├── offline.py              # Local CSV queue, employee cache and image folder used while the database is down
├── paths.py                # Resolves the app folder and the data folder
├── store.py                # DataStore: routes reads/writes to the database or to the offline queue
├── tab_log.py              # "Log" tab: activity table with a Clear button
├── tab_run.py              # "Run" tab: the operator interface
├── tasks.py                # BackgroundTask: runs a blocking call off the GUI thread
└── README.txt              # This documentation file

INSTALLATION AND STARTING THE PROGRAM
-------------------------------------
Packaged build (normal use for operators):
   - Run "build.bat pc" from the repository root to produce
     "release\Seakuda Polarity Checker - YYMMDD\" in the repository root.
   - Copy that whole folder to the workstation and double-click the .exe inside it.
   - No Python installation is required on the workstation.

Running from source (development):
   - The interpreter with all dependencies is the project virtual environment:
         env\Scripts\python.exe main.py
   - Dependencies are listed in requirements.txt (PyQt5, psycopg2-binary, numpy,
     opencv-python, ultralytics).

The application always starts, even when the database cannot be reached; it then
runs in Offline mode (see below).

CONFIGURATION (config.ini)
--------------------------
config.ini sits next to the .exe and is read at start-up. It is created with the
defaults below when it does not exist.

   [database]
   host / port / dbname / user / password   PostgreSQL connection settings

   [app]
   revision = 1            The released revision this copy runs (1, 2, 3 ... per station)
   debug = false           Show the model-telemetry window and write its CSVs (see below)

   [detection]
   hold_seconds = 3        How long the detection must stay OK before a pass is recorded
   camera_index = 1        OpenCV camera index
   model_dir = weights     Folder holding the .pt model, relative to the program folder
   weight = <file>.pt      Model file used, looked up inside model_dir
   frame_width/height      Capture mode asked of the camera; 0 = the driver's default
                           (usually 640x480). The driver may refuse it - the debug panel
                           shows what was actually delivered.
   imgsz = 640             The square size the model resizes each frame to. Raising the
                           capture size without raising this changes nothing per cell: the
                           frame is simply scaled back down. Watch inference time.

Notes:
   - Change the database password in this file; it is not read from anywhere else.
   - "weight" may also be given as a path relative to the program folder
     (e.g. "weights\20260924.pt") or as an absolute path.
   - A missing or unreadable model is reported in the Run tab and nothing can be
     started until it is fixed.

DEBUG MODE (MODEL PERFORMANCE)
------------------------------
Set `debug = true` under [app] and start the app. A second window opens beside the Run
tab; it is read-only telemetry and changes nothing about the check itself.

It shows, once per frame:
   - the model file, its classes, imgsz, and both confidence cuts (the one inference uses
     and the one a detection has to reach to count);
   - what the camera actually delivers (width x height @ fps) - the model input is resized
     to imgsz, so a 640x480 camera caps how many pixels a cell can ever have;
   - inference time and effective loop rate;
   - boxes kept / returned / dropped by the confidence cut, and the min / mean / max
     confidence of the kept ones;
   - a focus measure (Laplacian variance): a low value means the frame is soft;
   - one row per cell: verdict, confidence, how many frames said + and -, how often it
     flipped between them, and its share. Cells that flip 3 or more times are highlighted
     red; cells seen at least 10 frames with a 30-70% share (no majority either way) are
     highlighted yellow.

One session writes three CSV files in data\debug\, named with the time the window opened
(frames-YYYYmmdd-HHMMSS.csv, cells-..., tracks-...), so two sessions never mix headers:

   frames   one row per frame: inference time, loop rate, camera resolution, boxes
            raw/kept/dropped, confidence spread, focus measure, status
   cells    one row per *detection*, kept or dropped, with its class, confidence and
            position. Dropped boxes are included on purpose: "which cell fell under the
            confidence cut, and at what value" is the whole question.
   tracks   one row per tracked cell per frame, with its accumulated + and - votes and
            flip count - the numbers the table shows.

Read the cells file when the table and the data disagree: the table tracks positions, the
cells file records what the model actually said. Debug mode is for short tuning sessions -
turn it back off when finished.

RETRAINING THE MODEL
--------------------
The station's images are the training set: db/ops/export_pc_images.py dumps pc_image to
files, tools/prelabel.py drafts YOLO labels with the current model (class order is checked:
0 = Positive, 1 = Negative), tools/train.py fine-tunes, and tools/evaluate.py scores a model
the way the station does - "would this frame pass, and would it ever pass a wrong cell".
The full workflow, including the acceptance numbers, is in db/docs/pc_training.md.

RUN TAB (INSPECTION INTERFACE)
------------------------------
This is the primary screen where operators perform the polarity check.

UI Elements:
1. Serial Number 1 (top)    - text field for the serial number of the top pack.
                              Enter moves the cursor to the second field.
                              May be left blank to check only the bottom pack.
2. Serial Number 2 (bottom) - text field for the serial number of the bottom pack.
                              Enter starts the run.
                              May be left blank to check only the top pack.
3. Employee                 - dropdown of employees with PC_Access = TRUE. Click the
                              dropdown to refresh the list from the database. When
                              two employees share a name they are listed with their
                              ID, and it is always the ID - never the name - that
                              ends up in the record.
4. Timestamp                - read-only field showing the current date and time,
                              updated every second.
5. Camera Preview           - live camera image, on the left. The box follows the
                              aspect ratio of the image, so the image fills it
                              without empty bars. The run state is shown in the
                              middle of the image and by the colour of the border
                              around it:
                                 grey   - no run in progress, no word shown
                                 red    - FAIL: wrong layout, not a full pack, or a
                                          pack count that does not match the
                                          serial numbers
                                 yellow - HOLD: layout OK, hold time not yet reached
                                 green  - OK: hold time reached, or the pass was
                                          forced
                              A failure that the image itself cannot show - a wrong
                              number of cells, or cells that cannot be counted -
                              adds a reason line under the FAIL word. Cells whose
                              polarity is wrong are marked with a red box on the
                              image instead, so FAIL alone is enough there.
                              Every detected cell also carries its polarity symbol
                              on the image, whatever the run state: a red "+" for a
                              cell the model reads as positive and a black "-" for
                              a negative one. The symbol scales with the cell's box,
                              and a cell that fails the expected pattern keeps its
                              symbol and gains the red box.
6. START                    - begins a run, at the top of the right-hand column.
                              While a run is counting, a double-click on START
                              forces the pass without waiting for the hold time,
                              whatever the detection reported.
7. STOP                     - cancels the current run. Nothing is recorded.

Complete Workflow (Step-by-Step):

Step 1 - Launch the application
   - Double-click the .exe file.
   - The window opens maximized, so the camera preview follows whatever screen the
     workstation has; nothing is tied to one resolution. The window can be
     restored or resized down to 1200x800, or to the size of the screen when the
     panel is smaller than that.
   - The program tests the connection to the PostgreSQL database and loads the
     detection model. The window title shows the resulting mode ("Online" or
     "Offline").

Step 2 - Select an employee
   - Click the "Employee" dropdown to load the list of authorized employees.
   - The list comes from the database (pc_access = TRUE and active = TRUE),
     sorted alphabetically by name.

Step 3 - Scan the serial number of the top pack
   - Type or scan it into "Serial Number 1 (top)" and press Enter.

Step 4 - Scan the serial number of the bottom pack
   - Type or scan it into "Serial Number 2 (bottom)" and press Enter.
   - Pressing Enter starts the run immediately; the whole pack must already be
     inside the camera image.
   - To check a single pack, leave one of the two fields blank and press Enter in
     the empty field (or in the field you filled in last). The run then accepts
     exactly one pack.

Step 5 - Wait for the result
   - The program performs the validations below, then watches the camera.
   - Once the detection stays OK for "hold_seconds" (default 3 s) the pass is
     recorded automatically: the border turns green, both fields are cleared and
     the cursor returns to the first field.
   - Double-click START to force the pass when the frame cannot be read as OK.
     The forced pass ignores the detection result, including a pack count that
     does not match the serial numbers (see "Pack count rule" below).
   - Click STOP to cancel a run.

Validations performed when a run starts (every entered serial number):
   a) At least one of the two fields is filled; when both are filled, the two
      serial numbers must be different.
   b) An employee is selected.
   c) Detection is available (model loaded and camera opened).
   d) The serial number exists in the "item" table (serial column).
   e) That item's model is battery model "BAT360-8" (EXPECTED_BATTERY_MODEL in
      config.py).
   f) That work order is in state "PROCESSING" (EXPECTED_WORK_ORDER_STATUS).
   g) That battery model has 28 cells (EXPECTED_CELL_COUNT), the
      number the detector's pattern is built for.
   h) The unit already has a BS result (a row in "bs_result").
   i) The unit has no "pc_result" row yet (it has not been checked before).
   A rejected run is logged in the Log tab with the reason (for example
   "Unit not found", "Wrong product code", "Work order not open",
   "Cell count mismatch", "No BS result", "Already passed").
   In Offline mode checks d) to g) are skipped, because the database cannot
   be reached; check i) then uses the local offline queue.
   These checks and the saving of a pass run in the background, so a slow network
   cannot freeze the window: START and STOP stay disabled until the call has come
   back, and while a pass is being saved the preview already shows OK.

Pack count rule:
   A normal pass needs exactly one pack per entered serial number - two packs for
   two serial numbers, and therefore exactly 28 cells for a single serial number.
   If the number of packs in the frame does not match, the border stays red and
   the hold never completes: the preview shows FAIL with the reason under it (for
   example "Expected 1 pack, detected 2 (56 cells)"), and no automatic pass is
   recorded.

   A forced pass is accepted in that case too. The packs cannot be matched to the
   serial numbers, so every serial number is recorded with the whole camera frame
   instead of its own crop - or with no image at all when no frame has been
   analysed. The Log tab keeps a "Pass forced / Pack count mismatch" entry and the
   row is still written with force_pass = TRUE.

What is recorded:
   One "pc_result" row per entered serial number, all with the same check time,
   and one "pc_image" row carrying its image:
       - employee_id   the selected employee
       - battery_id    the serial number
       - produced_time the time the pass was recorded
       - force_pass    TRUE when the pass was forced with a double-click
   The image itself goes into "pc_image" (pc_result_id, image_bytes), one row per
   "pc_result" row, both inserted in one transaction: a JPEG image of that serial
   number's pack (see below), or the whole frame for a forced pass whose pack
   count did not match, or NULL when no image was available.

IMAGE CROPPING
--------------
Each pack is cropped out of the frame before it is stored, so the image of a
serial number shows its own pack and not the whole camera view:

   1. The cells of a pack are grouped by their position, and the pack's bounding
      box is taken from the boxes of all its cells.
   2. That box is expanded by CROP_MARGIN_PX pixels on every side (5 by default,
      defined in detection.py) and clamped to the frame edges.
   3. The result is encoded as JPEG.

Increase CROP_MARGIN_PX if the stored images cut into the cells at the border of
a pack.

A forced pass whose pack count does not match has no crop to store: it keeps the
whole camera frame instead, so the image shows both packs and is not tied to one
serial number.

OFFLINE MODE
------------
The application keeps working while the database is unreachable:

   - The window title shows "Offline" and the Log tab records the state.
   - Records are written to "data\pc_result.csv" and the images to
     "data\offline_images\"; the CSV stores the image file name.
   - The program retries the connection once a minute. As soon as the database is
     reachable again, the queued rows are uploaded one by one and removed from the
     queue only after their insert is confirmed. The retry and the upload also run
     in the background, so the window never freezes while the database is down.
   - The employee dropdown falls back to "data\employee.csv", which is refreshed
     from the database whenever the list is read online. Only employees with
     pc_access and active set are offered, and the local fallback employee uses
     the id "LOCAL" so its records still refer to a real employee row.

LOG TAB
-------
   - Shows the activity log ("data\activity_log.csv") with the columns
     Time, Category, Event, Details.
   - The most recent 2000 entries are displayed.
   - The "Clear" button deletes all entries from both the table and the CSV file
     (the header row is kept).

FILES CREATED AT RUNTIME
------------------------
Everything below lives in the "data" folder next to the executable, so the
program folder itself stays read-only:

   data\activity_log.csv    Activity log shown in the Log tab
   data\employee.csv        Cached employee list (id, name, access flags, active) for Offline mode
   data\pc_result.csv       Queue of records waiting to be uploaded
   data\offline_images\     Images belonging to the queued records

A release folder does not ship the "data" folder; each workstation starts with
an empty one.

ADDITIONAL NOTES FOR OPERATORS
------------------------------
   - The serial numbers must match the database exactly (case-sensitive).
   - Scan the top pack first: serial number 1 always belongs to the pack at the
     top of the camera image.
   - Fill in both fields to check the pair, or one field to check a single pack.
     With a single serial number the camera must see exactly 28 cells, so keep the
     other pack out of the image.
   - Keep the packs fully inside the camera image, and keep them apart, so the
     camera can see two separate packs.
   - The "Timestamp" field is for operator reference only; the program records its
     own time when a pass is saved.
   - If the preview shows FAIL while the packs look right, press STOP and start
     the run again with the right number of packs in view.

--- End of README ---
