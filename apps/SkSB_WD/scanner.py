# scanner.py
"""Background thread that waits for the next export and uploads it."""
import glob
import os
import re
import shutil
import traceback
from datetime import datetime

from PyQt5.QtCore import QThread, pyqtSignal

import failure_note
import run_log
from database import TRANSIENT_DB_ERRORS, upload_to_db
from paths import resolve_path
from welding import expected_welding_numbers, process_excel

# The welding machine writes its exports into one folder per day. Those folders are
# the only place the tool looks for work, which is what tells an export that is still
# to be done from one that has already been archived.
DAY_FOLDER = re.compile(r'^\d{4}_\d{2}_\d{2}$')


def scan_root(cfg):
    """The folder holding the day folders the welding machine writes into."""
    return resolve_path(cfg.get('Scan', 'folder', fallback='./scan'))


def today_folder_name():
    """Name of the day folder the machine is writing into right now."""
    return datetime.now().strftime('%Y_%m_%d')


def day_folder_names(root):
    """The YYYY_MM_DD folders directly under root, oldest first.

    Anything else in there is not a day folder and is left alone: the archive, the
    failed folder, and folders left over from an older layout.
    """
    if not os.path.isdir(root):
        return []
    return sorted(name for name in os.listdir(root)
                  if DAY_FOLDER.match(name) and os.path.isdir(os.path.join(root, name)))


def list_pending(cfg):
    """The export files waiting in the day folders, oldest day first.

    Excel temporary files (~$...) and hidden files are skipped. Files parked directly
    in the scan folder are not listed either - only the day folders hold work.
    """
    root = scan_root(cfg)
    pattern = cfg.get('Scan', 'file_pattern', fallback='*.xls')

    pending = []
    for name in day_folder_names(root):
        for path in glob.glob(os.path.join(root, name, pattern)):
            if os.path.basename(path).startswith(('~$', '.')):
                continue
            pending.append(path)
    return sorted(pending)


def loose_files(cfg):
    """Export files parked directly in the scan folder instead of a day folder."""
    root = scan_root(cfg)
    pattern = cfg.get('Scan', 'file_pattern', fallback='*.xls')
    return sorted(os.path.basename(path)
                  for path in glob.glob(os.path.join(root, pattern))
                  if not os.path.basename(path).startswith(('~$', '.')))


def remove_empty_day_folders(cfg):
    """Delete the day folders that hold nothing, except the one for today.

    Called once a file has left the scan tree, because leaving is what empties a day
    folder. Today's folder is kept back - the machine may still be writing into it -
    and a folder is only removed when it is empty outright, so a stray file that is
    not an export keeps its folder in place.

    Returns (names removed, [(name, error), ...]).
    """
    root = scan_root(cfg)
    today = today_folder_name()
    removed, errors = [], []
    for name in day_folder_names(root):
        if name == today:
            continue
        folder = os.path.join(root, name)
        try:
            if os.listdir(folder):
                continue
            os.rmdir(folder)
        except OSError as e:
            errors.append((name, str(e)))
            continue
        removed.append(name)
    return removed, errors


def brief(text, limit=600):
    """One line, short enough for a dialog.

    A refusal can name hundreds of welding numbers. The dialog only has to say what
    happened; the note next to the file and the run log keep the whole story.
    """
    text = ' '.join(str(text).split())
    return text if len(text) <= limit else text[:limit - 3] + '...'


class ScannerWorker(QThread):
    """Wait for the next export in a day folder, process it, then end the run.

    One run handles exactly one file: a batch is one exported Excel file plus the
    serial numbers typed before Start. Only a file that appears after Start can be
    that batch, so whatever is already lying around is moved aside first.

    A file that is accepted is archived and its packs are written. A file that is
    refused - a row outside the layout, a pack count that does not match the serial
    numbers, a pack missing welding data - is quarantined with a note beside it and
    nothing at all is written. Either way, and also when a pack turns out not to pass,
    the run says so in the operator's face: sig_alert fires once, for the outcomes a
    human has to act on. Connection trouble is not one of them - the run holds on to
    the file and retries until it gets through, so it stays quiet.

    Whichever way a file leaves, the day folder it came from is removed once empty.
    """

    sig_log = pyqtSignal(str, str)          # level, message
    sig_alert = pyqtSignal(str, str)        # title, message - for the operator to act on
    sig_done = pyqtSignal(bool)             # True when at least one unit was written

    def __init__(self, cfg, params, units, parent=None):
        super().__init__(parent)
        self._cfg = cfg
        self._params = params
        self._units = units
        self._running = False
        self._earlier_exports = set()        # files that were here before this run
        self._recorded = False               # has this run reached the run log yet?
        self._claimed = None                 # the file this run is working on
        self._db_failure_recorded = False
        self._db_failure_file = None         # a file the database refused to take
        self._interval = 0.0                 # scan interval, for the retry message

    # ---- called from outside ----
    def stop(self):
        """Ask the scan loop (and any database retry) to end after the current pass."""
        self._running = False

    # ---- thread body ----
    def run(self):
        self._running = True
        cfg = self._cfg

        root = scan_root(cfg)
        pattern = cfg.get('Scan', 'file_pattern', fallback='*.xls')
        interval = cfg.getfloat('Scan', 'interval_seconds', fallback=5.0)
        self._interval = interval

        try:
            os.makedirs(root, exist_ok=True)
        except OSError as e:
            self.sig_log.emit('ERROR', f'cannot create scan folder {root}: {e}')
            return

        # An export parked one level too high would never be picked up, so say so
        # rather than leaving it there in silence.
        loose = loose_files(cfg)
        if loose:
            self.sig_log.emit('WARN', f'{len(loose)} export(s) sit directly in {root} and '
                                      f'are ignored, only the YYYY_MM_DD folders are '
                                      f'scanned: ' + ', '.join(loose[:5]))

        days = day_folder_names(root)
        self.sig_log.emit('INFO', f'scanner started | folder: {root} | '
                                  f'pattern: {pattern} | interval: {interval}s | '
                                  f'day folders: {len(days)} | waiting for a file')
        if days:
            self.sig_log.emit('INFO', 'day folders, oldest first: '
                                      + ', '.join(days[:8])
                                      + (f', and {len(days) - 8} more'
                                         if len(days) > 8 else ''))

        self._clear_out_earlier_exports()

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

        if not self._recorded:
            self._record(outcome='no_file',
                         detail='no export appeared before the run was stopped')
        elif self._db_failure_file:
            # Pressing Stop is how the operator gives up on a database that will not
            # answer, and giving up is something only a human can put right.
            self._alert('Database unreachable',
                        f'{self._db_failure_file} was never uploaded: the database could '
                        f'not be reached while the run was going.\n\n'
                        f'The file stays where it is. Leaving the scanner running until it '
                        f'gets through is the way to have it uploaded; the next Start will '
                        f'take the file for an earlier batch and move it aside instead.')
        self.sig_log.emit('INFO', 'run finished, scanner stopped.')

    def _clear_out_earlier_exports(self):
        """Move the exports that were already here out of the scanner's reach.

        A file that predates this run belongs to an earlier batch, and the serial
        numbers of that batch only ever lived in the operator's input fields - they
        are not stored anywhere, so a file can never be mapped to them afterwards.
        Uploading it with the serial numbers of the pack on the fixture now would
        bind the wrong serial numbers to it and is worse than not uploading it at
        all. The file is therefore moved aside for a human to deal with, not deleted.
        """
        cfg = self._cfg
        earlier = list_pending(cfg)
        self._earlier_exports = set(earlier)
        if not earlier:
            return

        self.sig_log.emit('WARN', f'{len(earlier)} export(s) were already here before this '
                                  f'run, so they belong to an earlier batch and cannot be '
                                  f'mapped to serial numbers any more: '
                                  + ', '.join(os.path.basename(p) for p in earlier[:5]))
        dst_dir = cfg.get('Scan', 'orphan_folder', fallback='./scan/orphan')
        for path in earlier:
            moved = self._move(path, dst_dir, 'WARN', 'moved aside, earlier batch')
            self._write_note(
                moved,
                'This export was already in the day folder when Start was pressed, so it '
                'belongs to an earlier batch and has NOT been uploaded. The serial numbers '
                'of that batch were entered by hand at the time and are stored nowhere, so '
                'this file can no longer be mapped to them. The serial numbers below are '
                'the ones entered for the run that found this file and have nothing to do '
                'with it. Somebody has to weld the pack again, or discard this file.',
                outcome='moved_aside',
                serials_entered_now='/'.join(self._params['serials']),
                reason='found before Start, it cannot be mapped to serial numbers any more')
        self._clean_up_day_folders()

        names = ', '.join(os.path.basename(p) for p in earlier)
        self._record(outcome='moved_aside', file=names,
                     detail=f'{len(earlier)} export(s) found before Start, they belong '
                            f'to an earlier batch and were not uploaded')
        self._alert('Exports from an earlier batch',
                    f'{len(earlier)} export(s) were already here before Start. They belong '
                    f'to an earlier batch and can no longer be mapped to serial numbers, so '
                    f'they were NOT uploaded: {brief(names)}.\n\n'
                    f'They were moved to {resolve_path(dst_dir)} with a note beside each '
                    f'one. Weld those packs again, or discard those files.')

    # ---- one scan pass ----
    def _scan_once(self, cfg):
        """Run one scan pass: retry the claimed file, or claim the oldest pending export."""
        # A file this run has claimed stays claimed: retrying it means retrying it with
        # the serial numbers that are in the operator's input fields right now, which are
        # this batch's. Picking up a newer file instead would marry it to the wrong ones.
        if self._claimed is not None:
            if self._running and os.path.exists(self._claimed):
                self._process(self._claimed)
                return
            self._claimed = None            # it left the stage: look for work again

        for filepath in list_pending(cfg):
            if not self._running:
                return
            if filepath in self._earlier_exports:
                continue                    # refused to move aside: never upload it
            self._claimed = filepath
            self._process(filepath)
            return                          # one file per run

    # ---- process a single file ----
    def _process(self, filepath):
        name = os.path.basename(filepath)
        rows = ''
        self.sig_log.emit('INFO', f'new file found: {name}, processing...')
        try:
            df, assignment = process_excel(filepath, self._params, self._units)
            rows = len(df)
            # The file says which group each serial number was welded in, so a pack's
            # expected welding numbers come from that group's positions.
            expected = {
                serial: expected_welding_numbers(self._units[group - 1])
                for group, serial in assignment.items()
            }
            written, problems = upload_to_db(df, self._cfg, expected)
        except TRANSIENT_DB_ERRORS as e:
            # Connection trouble says nothing about the file. Do not give up on it and do
            # not let go of it either: the serial numbers in hand belong to this batch and
            # a file that is still here at the next Start would be taken for an earlier
            # batch and moved aside, never uploaded. So the run stays alive and tries
            # again, which is what the operator wants - the database will come back. No
            # alert either: nothing needs doing yet.
            self.sig_log.emit('ERROR', f'processing failed: {name}\n' + traceback.format_exc())
            self.sig_log.emit('WARN', f'{name} was not uploaded, the database could not be '
                                      f'reached. Retrying every {self._interval}s - leave '
                                      f'the run going until it succeeds; stopping now means '
                                      f'{name} is moved aside as an earlier batch at the '
                                      f'next Start and will never be uploaded.')
            if not self._db_failure_recorded:
                self._db_failure_recorded = True
                self._db_failure_file = name
                self._record(outcome='db_error', file=name,
                             detail=f'{type(e).__name__}: {e}')
            return                          # stay running: the next pass retries this file
        except Exception as e:
            # Every check on the file happens before anything is written, so a refusal
            # here means the database was never touched. A ValueError is one of those
            # deliberate refusals; anything else is a crash and worth its traceback.
            reason = f'{type(e).__name__}: {e}'
            if isinstance(e, ValueError):
                self.sig_log.emit('ERROR', f'{name} refused: {reason}')
            else:
                self.sig_log.emit('ERROR', f'processing failed: {name}\n'
                                           + traceback.format_exc())
            dst_dir = self._cfg.get('Scan', 'failed_folder', fallback='./scan/failed')
            moved = self._move(filepath, dst_dir, 'WARN', 'refused, moved aside')
            self._clean_up_day_folders()
            self._write_note(
                moved,
                'This export has NOT been uploaded and nothing from it is in the database. '
                'The reason below says what was wrong with it. Check that the export really '
                'comes from this product, and that its welding positions sit where the '
                'layout file says they do, before welding the pack again.',
                outcome='rejected', serials='/'.join(self._params['serials']),
                reason=reason)
            self._record(outcome='rejected', file=name, rows=rows, detail=reason)
            self._alert('Export refused',
                        f'{name} was refused and NOT uploaded, so nothing from it is in the '
                        f'database.\n\n{brief(reason)}\n\n'
                        f'The file was moved to {resolve_path(dst_dir)} with a note beside '
                        f'it. Weld the pack again.')
            self._finish(False)
            return

        for battery_id, reason in problems:
            self.sig_log.emit('ERROR', f'{name}: unit {battery_id} not written - {reason}')

        if problems or not written:
            # A pack that refuses leaves the batch unfinished - half of it stored, or none
            # of it - and either way only a human can say what should happen to those
            # packs. Whatever was stored stays stored.
            detail = '; '.join(f'{b}: {r}' for b, r in problems) or 'no unit was stored'
            outcome = 'partly_written' if written else 'nothing_written'
            self.sig_log.emit('ERROR', f'{name}: {len(written)} unit(s) stored, '
                                       f'{len(problems)} refused - moved aside')
            dst_dir = self._cfg.get('Scan', 'failed_folder', fallback='./scan/failed')
            moved = self._move(filepath, dst_dir, 'WARN', 'not fully written, moved aside')
            self._clean_up_day_folders()
            self._write_note(
                moved,
                'This export was NOT fully uploaded. The units listed as refused below are '
                'not in the database; anything else from this file is. A human has to '
                'decide what happens to the refused packs.',
                outcome=outcome, serials='/'.join(self._params['serials']),
                reason=detail)
            self._record(outcome=outcome, file=name, rows=len(df),
                         units=', '.join(battery_id for battery_id, _ in written),
                         detail=detail)
            self._alert('Export not fully uploaded',
                        f'{name}: {len(written)} unit(s) stored, {len(problems)} refused.'
                        f'\n\n{brief(detail)}\n\n'
                        f'The file was moved to {resolve_path(dst_dir)} with a note beside '
                        f'it.')
            self._finish(False)
            return

        # A unit stored with pass=FALSE is easy to miss: the upload as such succeeded, so
        # say which packs did not pass and make the operator look.
        failed = [battery_id for battery_id, passed in written if not passed]
        if failed:
            self.sig_log.emit('WARN', f'{name}: uploaded with pass=FALSE - '
                                      + ', '.join(failed))
            self._alert('Welds did not pass',
                        f'{name} was uploaded, but these packs did not pass: '
                        f'{brief(", ".join(failed))}.\n\n'
                        f'A weld did not report OK, or positions are missing. The record is '
                        f'in the database; the pack itself is for a human to deal with.')

        self.sig_log.emit('SUCCESS', f'processed and uploaded: {name} '
                                     f'({len(df)} rows, {len(written)}/{len(expected)} units)')
        archived = self._post_process(filepath)
        self._db_failure_file = None        # the database is answering again
        self._record(outcome='uploaded', file=name, archived_to=archived or '',
                     units=', '.join(battery_id for battery_id, _ in written),
                     passed='/'.join('pass' if ok else 'fail' for _, ok in written),
                     rows=len(df), detail='; '.join(f'{b}: {r}' for b, r in problems))
        self._finish(True)

    def _alert(self, title, message):
        """Tell the operator something only they can act on."""
        self.sig_alert.emit(title, message)

    def _write_note(self, moved_path, summary, **fields):
        """Leave an explanation next to a file that was moved out of the day folder."""
        if not moved_path:
            self.sig_log.emit('WARN', 'a file was moved aside but ended up nowhere known, '
                                      'so no note could be written beside it')
            return
        fields.setdefault('employee_id', self._params.get('employee_id', ''))
        fields.setdefault('product', self._params.get('product', ''))
        try:
            failure_note.write_note(moved_path, summary, **fields)
        except (OSError, ValueError) as e:
            self.sig_log.emit('WARN', f'could not write a note beside {moved_path}: {e}')

    def _record(self, **record):
        """Append this run to the local run log.

        The serial numbers of a batch exist nowhere else, so this is the only trace of
        what was welded under which serial number. It must never break the run, hence
        the broad catch.
        """
        self._recorded = True
        record.setdefault('serials', '/'.join(self._params['serials']))
        record.setdefault('employee_id', self._params.get('employee_id', ''))
        try:
            run_log.append_run(self._cfg, **record)
        except (OSError, ValueError) as e:
            self.sig_log.emit('WARN', f'could not append to the run log: {e}')

    def _finish(self, success):
        self.sig_done.emit(success)
        self._running = False               # one file per run

    # ---- what to do with the file afterwards ----
    def _post_process(self, filepath):
        """Take a processed file out of its day folder.

        The day folders have to end up free of files that are already done, because
        whatever is still in them is picked up by the next start; a processed file is
        therefore always either deleted or archived, never left where it is.
        Returns where the file ended up, '' when it was deleted.
        """
        cfg = self._cfg
        name = os.path.basename(filepath)

        if cfg.getboolean('Scan', 'delete_after_process', fallback=False):
            try:
                os.remove(filepath)
                self.sig_log.emit('INFO', f'deleted file: {name}')
            except OSError as e:
                self.sig_log.emit('WARN', f'could not delete {name}: {e}')
            archived = ''
        else:
            dst_dir = cfg.get('Scan', 'archive_folder', fallback='./scan/archive')
            archived = self._move(filepath, dst_dir, 'INFO', 'archived') or ''

        self._clean_up_day_folders()
        return archived

    def _clean_up_day_folders(self):
        """A file has just left the scan tree, which may have emptied its day folder."""
        removed, errors = remove_empty_day_folders(self._cfg)
        for name in removed:
            self.sig_log.emit('INFO', f'removed the empty day folder: {name}')
        for name, error in errors:
            self.sig_log.emit('WARN', f'could not remove the empty day folder {name}: {error}')

    def _move(self, filepath, dst_dir, level, label):
        """Move a file into dst_dir, never overwriting what is already there.

        Returns the path it ended up at, or None when it could not be moved.
        """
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
            return None
        self.sig_log.emit(level, f'{label}: {name} -> {dst}')
        return dst
