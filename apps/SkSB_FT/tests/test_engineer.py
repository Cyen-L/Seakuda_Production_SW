"""Engineer package: program list, config load, run saving and history.

No hardware and no database: runs use the test_engine fakes, and result/
points at a temp folder.
"""
import csv
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP_DIR)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtWidgets import QApplication  # noqa: E402

import loader  # noqa: E402
import paths  # noqa: E402
from engineer.service import EngineerService  # noqa: E402
from test_engine import FakeManager, write_program  # noqa: E402


class EngineerServiceTests(unittest.TestCase):
    """The engineer backend end to end: programs, a real run, the files it leaves."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        # Results go to a temp folder and config.ini needs no real device bindings;
        # the three lists collect the service's signals instead of a GUI.
        self._result_dir = paths.result_dir
        paths.result_dir = lambda: self.root / 'result'
        self._patch = mock.patch.object(__import__('config'), 'load_device_bindings',
                                        return_value=[])
        self._patch.start()
        self.service = EngineerService()
        self._log = []
        self._popups = []
        self._finished = []
        self.service.log_message.connect(
            lambda line, level: self._log.append((line, level)))
        self.service.popup_message.connect(
            lambda level, message: self._popups.append((level, message)))
        self.service.run_finished.connect(lambda run: self._finished.append(run))

    def tearDown(self):
        self.service.shutdown()
        self._patch.stop()
        paths.result_dir = self._result_dir
        self._tmp.cleanup()

    def _wait_for_run(self, timeout=10):
        """Pump the Qt loop until run_finished arrives, or fail after `timeout` s."""
        deadline = time.time() + timeout
        while not self._finished and time.time() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(self._finished, "the run did not finish")

    def test_lists_and_loads_every_program_in_the_tree(self):
        """Both a <type>/<model> folder and a flat table show up and can be loaded."""
        names = self.service.list_programs()
        self.assertIn('functional/905021', names)
        self.assertIn('final_first/901050', names)

        preview = self.service.preview_program('functional/905021')
        self.assertTrue(preview['steps'])

        loaded = []
        self.service.config_loaded.connect(loaded.append)
        self.assertTrue(self.service.load_program('functional/905021'))
        self.assertEqual(loaded, ['functional/905021'])
        self.assertEqual(self.service.current_program, 'functional/905021')
        self.assertTrue(self.service.device_tokens)

    def test_start_without_a_loaded_config_is_blocked(self):
        """No program loaded means no run, one popup and a reason=no_config log line."""
        started = self.service.start_run({'ProductSerial': 'SN-1'})
        self.assertFalse(started)
        self.assertTrue(any('reason=no_config' in line for line, _ in self._log))
        self.assertEqual(len(self._popups), 1)

    def test_engineer_run_writes_result_csv_and_history_row(self):
        steps_path, limits_path = write_program([
            "1,1,,SLEEP,0.01,,,RUN,,0,1,Wait,Wait",
            "2,1,,CALCULATE,=1+1,,,STOP,,0,1,Sum,Calculate",
        ])
        steps, limits, _ = loader.load_program(steps_path, limits_path)
        self.service.manager = FakeManager()
        self.service._steps = steps
        self.service._limits = limits
        self.service._current_name = 'test/prog'

        started = self.service.start_run({
            'ProductID': 'P1',
            'ProductSerial': 'SN-1',
            'WorkOrder': 'WO-1',
            'EmployeeID': 'ENG',
            'StartingTimestamp': '2026-12-21 10:00:00',
        })
        self.assertTrue(started)
        self._wait_for_run()

        run = self._finished[0]
        self.assertEqual(run.metadata.get('RunStatus', 'PASS'), 'PASS')
        detail_files = list((self.root / 'result').glob('SN-1-*.csv'))
        self.assertEqual(len(detail_files), 1)
        with (self.root / 'result' / 'history.csv').open(
                newline='', encoding='utf-8') as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['ProductSerial'], 'SN-1')
        self.assertEqual(rows[0]['Result'], 'PASS')
        self.assertEqual(rows[0]['File'], detail_files[0].name)
        self.assertEqual(self.service.load_history(), rows)

    def test_visual_check_finds_its_picture_beside_the_step_table(self):
        """The run carries the step table path, so a VISUAL_CHECK step can find it."""
        steps_path, limits_path = write_program([
            "1,1,,VISUAL_CHECK,shot,,,STOP,,0,1,Look,Look",
        ])
        picture = Path(steps_path).parent / 'shot.png'
        picture.write_bytes(b'')
        steps, limits, _ = loader.load_program(steps_path, limits_path)
        self.service.manager = FakeManager()
        self.service._steps = steps
        self.service._limits = limits
        self.service._current_name = 'functional/905021'
        self.service._current_info = {'steps_csv': steps_path}
        seen = []
        self.service.prompter = SimpleNamespace(
            visual_check=lambda image_path, prompt_text=None:
                seen.append(image_path) or True)

        self.assertTrue(self.service.start_run({'ProductSerial': 'SN-1'}))
        self._wait_for_run()

        run = self._finished[0]
        self.assertEqual(run.metadata.get('TestStepFile'), str(steps_path))
        self.assertEqual(seen, [picture])
        self.assertEqual(run.results[0].result, 'PASS')

    def test_selective_run_bad_expression_is_blocked(self):
        steps_path, limits_path = write_program([
            "1,1,,SLEEP,0.01,,,RUN,,0,1,Wait,Wait",
        ])
        steps, limits, _ = loader.load_program(steps_path, limits_path)
        self.service._steps = steps
        self.service._limits = limits
        self.service._current_name = 'test/prog'
        self.assertFalse(self.service.start_run({}, selection='9'))
        self.assertTrue(any('reason=no_matching_steps' in line
                            for line, _ in self._log))


if __name__ == '__main__':
    unittest.main()
