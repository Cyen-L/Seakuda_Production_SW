SEAKUDA POLARITY CHECKER V1.2 - README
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
├── archive.py              # Local archive copy in result/: raw and marked full-frame JPEGs per pass
├── camera.py               # CameraWorker thread: reads frames, runs the model, snapshots pack crops
├── config.ini              # Runtime settings (auto-generated with defaults; edit as needed)
├── config.py               # Loads config.ini, resolves the model path
├── database.py             # PostgreSQL access (ping, employees, unit/work order checks, pc_result + pc_image insert)
├── detection.py            # Pack/row splitting, polarity check, annotation, per-pack crop, JPEG (model-agnostic)
├── detector.py             # Detection backend interface + factory; [detection] method selects one
├── detector_yolo.py        # The YOLO backend: .pt model, confidence thresholds, imgsz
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

   The released revision this copy runs (1, 2, 3 ... per station) is not here: it is
   REVISION in version.txt beside the exe (build.bat writes it), and the window
   title shows it.

   [detection]
   method = yolo           Which detection backend runs. An unknown name stops the
                           station instead of falling back; see detector.py for what
                           a backend is and detector_yolo.py for the one this build
                           ships.
   hold_seconds = 3        How long the detection must stay OK before a pass is recorded
   camera_index = 1        OpenCV camera index
   model_dir = weights     Folder holding the .pt model, relative to the program folder
   weight = <file>.pt      Model file used, looked up inside model_dir
   frame_width/height      Capture mode asked of the camera; 0 = the driver's default
                           (usually 640x480). The driver may refuse it - train.ipynb
                           reports what was actually delivered.
   imgsz = 960             The square size the model resizes each frame to. Raising the
                           capture size without raising this changes nothing per cell: the
                           frame is simply scaled back down. Watch inference time.
   roi = 0.15,0.15,0.85,0.85
                           Keep only this part of the frame, as fractions x0,y0,x1,y1;
                           0,0,1,1 keeps everything. Cropping is the cheapest way to give
                           each cell more pixels - no hardware, no extra time. Keep the
                           packs inside it: a cell outside the crop is never seen, and
                           the station reports no error for it.

Notes:
   - Change the database password in this file; it is not read from anywhere else.
   - "weight" may also be given as a path relative to the program folder
     (e.g. "weights\20260924.pt") or as an absolute path.
   - A missing or unreadable model is reported in the Run tab and nothing can be
     started until it is fixed. This is the YOLO backend's check; another backend
     reports its own missing files through the same error line.

DETECTION BACKENDS
------------------
The station does not know how cells are found. It asks a backend for one
DetectionResult per frame and shows, judges and stores that - the pack rules
(28 cells, 10 + 11 + 7 rows, the polarity pattern) come from detection.py, so a
new method is judged exactly like the YOLO one.

   - detector.py       the interface, DetectionResult, and create_detector()
   - detector_yolo.py  the method this build ships

To try another method (a classical CV pipeline, a different framework):
   1. Add a module with a class that has analyze(frame) -> DetectionResult and
      model_info().
   2. Add its name to detector.METHODS and the static import in
      detector.create_detector(). The import must stay static so PyInstaller
      packs the backend.
   3. Set [detection] method in config.ini. An unknown name stops the station
      rather than falling back, because the revision has to name the method that
      produced a result.

A backend has to return one entry per pack with a "bbox" (x1, y1, x2, y2). The
station stores one cropped image per scanned serial number and pairs the crops to
the serial numbers in top-to-bottom order; a backend that only answers OK / NG
forces every pass to store the whole frame instead. The annotated frame it returns
is what the operator sees, so it should draw the same polarity symbols and red
boxes the YOLO backend does (detection.annotate_frame()).

Each method reads its own settings from [detection]; the YOLO one owns model_dir,
weight and imgsz. The other keys (hold_seconds, camera_index, frame_width/height,
roi) belong to the camera loop and apply to every backend.

MODEL TELEMETRY, CAPTURE AND RETRAINING (train.ipynb)
----------------------------------------------------
None of this is in the station app: the app only checks packs. Debugging the model, grabbing
images for a new training set, training and scoring all live in train.ipynb next to it.

   telemetry  per frame: inference time, loop rate, camera resolution actually delivered,
              boxes kept/returned/dropped, confidence spread, focus measure, and one row per
              tracked cell with its + / - votes and how often it flipped. A cell whose share
              hovers near 50% is the one "changing its mind".
   capture    SPACE saves the current frame to training/images, together with the current
              model's boxes as a draft label (training/labels) and a row in
              training/manifest.csv (status, cell count, whether the count was complete,
              mean confidence). S opens a popup for an interval in minutes and then saves
              one frame on that interval - press S again to stop; the countdown is drawn on
              the preview. q ends the session.
   dataset    seeded train/val split, writes data.yaml
   train      tools/train.py — imgsz 960, fine-tuned from the current weights
   evaluate   tools/evaluate.py — the station's own rule: exact cell count, every polarity
              right, and false passes must be zero

db/ops/export_pc_images.py can still pull historical images out of pc_image, but capture in
the notebook is the primary way in: the frames that fail the count check are never stored by
the station, and those are exactly the ones a new model needs.

Telemetry and capture both cut every frame to the [detection] roi, exactly as the station
does, so what you train on is what the station sees. The dataset therefore carries only the
middle of the frame; do not mix it with images captured under a different roi.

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

LOCAL RESULT ARCHIVE
--------------------
Every completed pass is also kept locally in the "result" folder next to the
executable, whether the database takes the result or not (online or offline):

   - Two full-frame JPEGs of the last analysed camera frame (after the [detection]
     roi crop, so they cover the same area the model saw):
        ..._raw.jpg     the raw camera frame
        ..._marked.jpg  the annotated frame with polarity symbols and red boxes
   - File name: <serial1>_<serial2>_<employee_id>_<yyMMddHHmmss>_raw.jpg and
     ..._marked.jpg. With one serial number entered, the name carries just that
     serial number. A repeat pass in the same second adds _2, _3 ... before the
     kind suffix. A forced pass with no analysed frame has no image to write.
   - The archive is never uploaded or removed. If it cannot be written, the Log
     tab records "Archive failed" and the database/queue save still goes ahead.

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
Everything below lives in the "data" and "result" folders next to the executable,
so the program folder itself stays read-only:

   data\activity_log.csv    Activity log shown in the Log tab
   data\employee.csv        Cached employee list (id, name, access flags, active) for Offline mode
   data\pc_result.csv       Queue of records waiting to be uploaded
   data\offline_images\     Images belonging to the queued records
   result\                  Local archive copy: raw and marked JPEGs for every pass

A release folder does not ship the "data" or "result" folder; each workstation
starts with empty ones.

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
