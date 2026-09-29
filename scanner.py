# scanner.py
"""Background thread that waits for the next export and uploads it."""
import glob
import os
import shutil
import traceback
from datetime import datetime

from PyQt5.QtCore import QThread, pyqtSignal

from database import TRANSIENT_DB_ERRORS, upload_to_db
from paths import resolve_path
from welding import expected_welding_numbers, process_excel


def _dealt_with_dirs(cfg):
    """Folders inside the scan folder that hold files which were already handled."""
    return [
        os.path.normcase(os.path.abspath(
            resolve_path(cfg.get('Scan', key, fallback=fallback))))
        for key, fallback in (('processed_folder', './processed'),
                              ('failed_folder', './scan/failed'))
    ]


def list_pending(cfg):
    """The export files waiting in the scan folder, in name order.

    Excel temporary files (~$...) and hidden files are skipped, and so is anything
    inside the processed / failed folders: the scan folder only ever holds work
    that is still to be done.
    """
    folder = resolve_path(cfg.get('Scan', 'folder', fallback='./scan'))
    pattern = cfg.get('Scan', 'file_pattern', fallback='*.xls')
    excluded = _dealt_with_dirs(cfg)

    pending = []
    for path in glob.glob(os.path.join(folder, pattern)):
        if os.path.basename(path).startswith(('~$', '.')):
            continue
        full = os.path.normcase(os.path.abspath(path))
        if any(full.startswith(directory + os.sep) for directory in excluded):
            continue
        pending.append(path)
    return sorted(pending)


class ScannerWorker(QThread):
    """Wait for the next file to show up, process it, then end the run.

    One run handles exactly one file: a batch is one exported Excel file plus the
    serial numbers typed before Start. A processed file is archived, a file that
    cannot be used is quarantined, and a file that failed for a transient reason is
    deliberately left in place so the next start retries it.
    """

    sig_log = pyqtSignal(str, str)          # level, message
    sig_done = pyqtSignal(bool)             # True when at least one unit was written

    def __init__(self, cfg, params, units, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._params = params
        self._units = units
        self._running = False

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

        # Anything already here is still waiting to be processed, so say so instead
        # of silently picking it up.
        pending = list_pending(cfg)
        if pending:
            self.sig_log.emit('INFO', f'{len(pending)} file(s) already in the scan folder, '
                                      f'starting with '
                                      + ', '.join(os.path.basename(p) for p in pending[:5]))

        self.sig_log.emit('INFO', f'scanner started | folder: {folder} | '
                                  f'pattern: {pattern} | interval: {interval}s | '
                                  f'waiting for a file')

        while self._running:
            try:
                self._scan_once(cfg)
            except Exception:
                self.sig_log.emit('ERROR', 'scan failed:\n' + traceback.format_exc())

            # interruptible wait so Stop takes effect immediately
            waited = 0.0
            while self._running and waited < interval:
                self.msleep(100)
                waited += 0.1

        self.sig_log.emit('INFO', 'run finished, scanner stopped.')

    # ---- one scan pass ----
    def _scan_once(self, cfg):
        for filepath in list_pending(cfg):
            if not self._running:
                return
            self._process(filepath)
            return                          # one file per run

    # ---- process a single file ----
    def _process(self, filepath):
        name = os.path.basename(filepath)
        self.sig_log.emit('INFO', f'new file found: {name}, processing...')
        try:
            df = process_excel(filepath, self._params, self._units)
            expected = {
                serial: expected_welding_numbers(group)
                for serial, group in zip(self._params['serials'], self._units)
            }
            written, problems, dropped = upload_to_db(df, self._cfg, expected)
        except TRANSIENT_DB_ERRORS:
            # Connection trouble says nothing about the file, so keep it: the next
            # start picks it up again.
            self.sig_log.emit('ERROR', f'processing failed: {name}\n' + traceback.format_exc())
            self.sig_log.emit('WARN', f'{name} was not uploaded and stays in the scan '
                                      f'folder, it will be retried on the next start')
            self._finish(False)
            return
        except Exception:
            # The file itself is unusable; move it out of the way but keep it.
            self.sig_log.emit('ERROR', f'processing failed: {name}\n' + traceback.format_exc())
            dst_dir = self._cfg.get('Scan', 'failed_folder', fallback='./scan/failed')
            self._move(filepath, dst_dir, 'WARN', 'could not be processed, moved aside')
            self._finish(False)
            return

        if dropped:
            self.sig_log.emit('WARN', f'{name}: {dropped} rows did not match any welding '
                                      f'position and were dropped')
        for unit_id, reason in problems:
            self.sig_log.emit('ERROR', f'{name}: unit {unit_id} not written - {reason}')

        if not written:
            self.sig_log.emit('ERROR', f'nothing was written for {name}, it stays in the '
                                       f'scan folder and will be retried on the next start')
            self._finish(False)
            return

        self.sig_log.emit('SUCCESS', f'processed and uploaded: {name} '
                                     f'({len(df)} rows, {len(written)}/{len(self._units)} units)')
        self._post_process(filepath)
        self._finish(True)

    def _finish(self, success):
        self.sig_done.emit(success)
        self._running = False               # one file per run

    # ---- what to do with the file afterwards ----
    def _post_process(self, filepath):
        """Take a processed file out of the scan folder.

        The scan folder has to end up free of files that are already done, because
        whatever is still in it is picked up by the next start; a processed file is
        therefore always either deleted or archived, never left where it is.
        """
        cfg = self._cfg
        name = os.path.basename(filepath)

        if cfg.getboolean('Scan', 'delete_after_process', fallback=False):
            try:
                os.remove(filepath)
                self.sig_log.emit('INFO', f'deleted file: {name}')
            except OSError as e:
                self.sig_log.emit('WARN', f'could not delete {name}: {e}')
            return

        dst_dir = cfg.get('Scan', 'processed_folder', fallback='./processed')
        self._move(filepath, dst_dir, 'INFO', 'archived')

    def _move(self, filepath, dst_dir, level, label):
        """Move a file into dst_dir, never overwriting what is already there."""
        name = os.path.basename(filepath)
        dst_dir = resolve_path(dst_dir)
        try:
            os.makedirs(dst_dir, exist_ok=True)
            dst = os.path.join(dst_dir, name)
            if os.path.exists(dst):
                base, ext = os.path.splitext(name)
                dst = os.path.join(dst_dir, f'{base}_{datetime.now():%Y%m%d%H%M%S}{ext}')
            shutil.move(filepath, dst)
        except OSError as e:
            self.sig_log.emit('WARN', f'could not move {name} to {dst_dir}: {e}')
            return
        self.sig_log.emit(level, f'{label}: {name} -> {dst}')
