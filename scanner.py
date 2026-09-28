# scanner.py
"""Background thread that waits for the next export and uploads it."""
import glob
import os
import shutil
import traceback
from datetime import datetime

from PyQt5.QtCore import QThread, pyqtSignal

from database import WELDS_PER_POSITION, upload_to_db
from paths import resolve_path
from welding import process_excel


class ScannerWorker(QThread):
    """Wait for the next file to show up, process it, then end the run.

    One run handles exactly one file: a batch is one exported Excel file plus the
    serial numbers typed before Start. Files that were already in the folder when
    Start was pressed belong to an earlier batch and are left alone.
    """

    sig_log = pyqtSignal(str, str)          # level, message
    sig_done = pyqtSignal(bool)             # True when at least one unit was written

    def __init__(self, cfg, params, units, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._params = params
        self._units = units
        self._running = False
        self._preexisting = set()           # files already present when the run started

    # ---- called from outside ----
    def stop(self):
        self._running = False

    # ---- thread body ----
    def run(self):
        self._running = True
        cfg = self._cfg

        folder = resolve_path(cfg.get('Scan', 'folder', fallback='./scan'))
        pattern = cfg.get('Scan', 'file_pattern', fallback='*.xls')
        interval = cfg.getfloat('Scan', 'interval_seconds', fallback=5.0)

        try:
            os.makedirs(folder, exist_ok=True)
        except OSError as e:
            self.sig_log.emit('ERROR', f'cannot create scan folder {folder}: {e}')
            return

        # Snapshot what is already there: only files that turn up later belong to this
        # batch and are processed
        self._preexisting = {
            os.path.abspath(p) for p in glob.glob(os.path.join(folder, pattern))
            if not os.path.basename(p).startswith(('~$', '.'))
        }
        if self._preexisting:
            self.sig_log.emit('WARN', 'ignoring file(s) already in the folder: '
                                      + ', '.join(sorted(os.path.basename(p)
                                                         for p in self._preexisting)))

        self.sig_log.emit('INFO', f'scanner started | folder: {folder} | '
                                  f'pattern: {pattern} | interval: {interval}s | '
                                  f'waiting for a new file')

        while self._running:
            try:
                self._scan_once(folder, pattern)
            except Exception:
                self.sig_log.emit('ERROR', 'scan failed:\n' + traceback.format_exc())

            # interruptible wait so Stop takes effect immediately
            waited = 0.0
            while self._running and waited < interval:
                self.msleep(100)
                waited += 0.1

        self.sig_log.emit('INFO', 'run finished, scanner stopped.')

    # ---- one scan pass ----
    def _scan_once(self, folder, pattern):
        for fp in sorted(glob.glob(os.path.join(folder, pattern))):
            if not self._running:
                return
            name = os.path.basename(fp)
            # skip Excel temporary files, hidden files and leftovers from earlier runs
            if name.startswith('~$') or name.startswith('.'):
                continue
            if os.path.abspath(fp) in self._preexisting:
                continue

            self._process(fp)
            return                          # one file per run

    # ---- process a single file ----
    def _process(self, filepath):
        name = os.path.basename(filepath)
        self.sig_log.emit('INFO', f'new file found: {name}, processing...')
        try:
            df = process_excel(filepath, self._params, self._units)
            expected = {
                serial: len(group) * WELDS_PER_POSITION
                for serial, group in zip(self._params['serials'], self._units)
            }
            written, problems, dropped = upload_to_db(df, self._cfg, expected)
        except Exception:
            self.sig_log.emit('ERROR', f'processing failed: {name}\n' + traceback.format_exc())
            self.sig_done.emit(False)
            self._running = False           # end the run, the file stays in place
            return

        if dropped:
            self.sig_log.emit('WARN', f'{name}: {dropped} rows did not match any welding '
                                      f'position and were dropped')
        for unit_id, reason in problems:
            self.sig_log.emit('ERROR', f'{name}: unit {unit_id} not written - {reason}')

        if not written:
            self.sig_log.emit('ERROR', f'nothing was written for {name}, '
                                       f'the file stays in the folder for inspection')
            self.sig_done.emit(False)
            self._running = False
            return

        self.sig_log.emit('SUCCESS', f'processed and uploaded: {name} '
                                     f'({len(df)} rows, {len(written)}/{len(self._units)} units)')
        self._post_process(filepath)
        self.sig_done.emit(True)
        self._running = False               # one file per run

    # ---- what to do with the file afterwards ----
    def _post_process(self, filepath):
        cfg = self._cfg
        name = os.path.basename(filepath)

        if cfg.getboolean('Scan', 'delete_after_process', fallback=False):
            try:
                os.remove(filepath)
                self.sig_log.emit('INFO', f'deleted file: {name}')
            except OSError as e:
                self.sig_log.emit('WARN', f'could not delete {name}: {e}')

        elif cfg.getboolean('Scan', 'move_after_process', fallback=False):
            dst_dir = resolve_path(cfg.get('Scan', 'processed_folder', fallback='./processed'))
            try:
                os.makedirs(dst_dir, exist_ok=True)
                dst = os.path.join(dst_dir, name)
                if os.path.exists(dst):     # never overwrite an existing archive
                    base, ext = os.path.splitext(name)
                    dst = os.path.join(dst_dir, f"{base}_{datetime.now():%Y%m%d%H%M%S}{ext}")
                shutil.move(filepath, dst)
                self.sig_log.emit('INFO', f'archived: {name} -> {dst}')
            except OSError as e:
                self.sig_log.emit('WARN', f'could not archive {name}: {e}')
