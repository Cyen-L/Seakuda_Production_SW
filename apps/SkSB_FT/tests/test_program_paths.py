"""How variant.ini (test_type + model) resolves to a step table, its limits and pictures.

No station, no hardware: a temporary app folder stands in for the real one, so the
lookup rules are checked on their own. config.ini is the rig (database, devices, [ui]);
variant.ini is the build, and it is what names the program.

    env\\Scripts\\python.exe -m unittest discover -s apps/SkSB_FT/tests
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

APP_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP_DIR))

import config  # noqa: E402
import loader  # noqa: E402
import paths  # noqa: E402
from runner import TestRunner  # noqa: E402


class _TempApp(unittest.TestCase):
    """A temp folder that stands in for the app folder while a test runs."""

    def setUp(self):
        self._temp = tempfile.TemporaryDirectory(prefix="sksb_ft_config_")
        self.root = Path(self._temp.name)
        self._app_dir = paths.app_dir
        self._config_file = config.CONFIG_FILE
        self._variant_file = config.VARIANT_FILE
        paths.app_dir = lambda: self.root
        config.CONFIG_FILE = self.root / "config.ini"
        config.VARIANT_FILE = self.root / "variant.ini"
        (self.root / "test_step" / "functional").mkdir(parents=True)

    def tearDown(self):
        paths.app_dir = self._app_dir
        config.CONFIG_FILE = self._config_file
        config.VARIANT_FILE = self._variant_file
        self._temp.cleanup()

    def write_variant(self, **build_section):
        """Write a variant.ini with the given [build] keys, e.g. model=... ."""
        lines = ["[build]"]
        lines += [f"{key} = {value}" for key, value in build_section.items()]
        config.VARIANT_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")

    def write_config(self, *sections):
        """Write a config.ini from raw section strings (each already has its header)."""
        config.CONFIG_FILE.write_text("\n".join(sections) + "\n", encoding="utf-8")

    def write_step_table(self, relative_path, rows=("1,1,,SLEEP,0.01,,,RUN,,0,1,,",)):
        """Write a minimal step table with the standard header at `relative_path`."""
        path = self.root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "Step,Enabled,Device,Action,Command,ResponseFormat,RequiredPassedStep,"
            "OnFail,PassCriteria,DelaySec,OnDisplay,TestItem,TestDescription\n"
            + "\n".join(rows) + "\n", encoding="utf-8")
        return path


class ProgramPathTests(_TempApp):
    """variant.ini -> steps file, limits file and test type resolution."""

    def test_a_flat_step_table_is_found_by_model(self):
        self.write_step_table("test_step/functional/905021.csv")
        self.write_variant(model="905021", test_type="functional")

        loaded = config.load_test_config()

        self.assertEqual(loaded["steps_csv"], "test_step/functional/905021.csv")
        self.assertEqual(loaded["limits_csv"], "")

    def test_a_model_folder_holds_its_own_table(self):
        self.write_step_table("test_step/functional/902051/test_step.csv")
        self.write_variant(model="902051", test_type="functional")

        loaded = config.load_test_config()

        self.assertEqual(loaded["steps_csv"],
                         "test_step/functional/902051/test_step.csv")

    def test_one_other_csv_in_the_model_folder_is_accepted(self):
        self.write_step_table("test_step/functional/902051/LCD v1.2.csv")
        self.write_variant(model="902051", test_type="functional")

        loaded = config.load_test_config()

        self.assertEqual(loaded["steps_csv"],
                         "test_step/functional/902051/LCD v1.2.csv")

    def test_two_tables_in_the_model_folder_are_refused(self):
        self.write_step_table("test_step/functional/902051/a.csv")
        self.write_step_table("test_step/functional/902051/b.csv")
        self.write_variant(model="902051", test_type="functional")

        with self.assertRaises(ValueError) as caught:
            config.load_test_config()
        self.assertIn("2 step tables", str(caught.exception))

    def test_limits_come_from_the_nearest_folder_above(self):
        self.write_step_table("test_step/functional/902051/test_step.csv")
        (self.root / "test_step" / "limits.csv").write_text(
            "LimitName,Min,Max\n", encoding="utf-8")
        self.write_variant(model="902051", test_type="functional")

        loaded = config.load_test_config()

        self.assertEqual(loaded["limits_csv"], "test_step/limits.csv")

    def test_a_limit_file_beside_the_table_wins(self):
        self.write_step_table("test_step/functional/902051/test_step.csv")
        (self.root / "test_step" / "limits.csv").write_text(
            "LimitName,Min,Max\n", encoding="utf-8")
        (self.root / "test_step" / "functional" / "902051" / "limits.csv").write_text(
            "LimitName,Min,Max\n", encoding="utf-8")
        self.write_variant(model="902051", test_type="functional")

        loaded = config.load_test_config()

        self.assertEqual(
            loaded["limits_csv"],
            "test_step/functional/902051/limits.csv")

    def test_test_type_is_recorded_in_the_database_spelling(self):
        self.write_step_table("test_step/functional/905021.csv")
        self.write_variant(model="905021", test_type="functional")
        self.assertEqual(config.load_test_config()["test_type"], "Functional")

        os.remove(self.root / "test_step" / "functional" / "905021.csv")
        self.write_step_table("test_step/PCBA/905021.csv")
        self.write_variant(model="905021", test_type="pcba")
        self.assertEqual(config.load_test_config()["test_type"], "PCBA")

    def test_the_final_test_types_resolve_to_their_own_folders(self):
        for folder, canonical in (("final_first", "Final_First"),
                                  ("final_second", "Final_Second")):
            self.write_step_table(f"test_step/{folder}/905021/test_step.csv")
            self.write_variant(model="905021", test_type=folder)

            loaded = config.load_test_config()

            self.assertEqual(loaded["test_type"], canonical)
            self.assertEqual(loaded["steps_csv"],
                             f"test_step/{folder}/905021/test_step.csv")
            self.assertEqual(config.test_type(), canonical)

    def test_the_kind_of_test_is_read_before_the_program_is_found(self):
        """The Run page asks this while it is built, so it cannot need the step table."""
        self.write_variant(model="410028", test_type="pcba")
        self.assertEqual(config.test_type(), "PCBA")

        self.write_variant(model="410028", test_type="burn-in")
        self.assertEqual(config.test_type(), "")

    def test_an_unknown_test_type_is_refused(self):
        self.write_step_table("test_step/burn-in/905021.csv")
        self.write_variant(model="905021", test_type="burn-in")

        with self.assertRaises(ValueError) as caught:
            config.load_test_config()
        self.assertIn("PCBA", str(caught.exception))

    def test_a_missing_program_says_what_it_looked_for(self):
        self.write_variant(model="905021", test_type="functional")

        with self.assertRaises(ValueError) as caught:
            config.load_test_config()
        message = str(caught.exception)
        self.assertIn("test_step/functional/905021.csv", message)
        self.assertIn("test_step/functional/905021/test_step.csv", message)

    def test_an_empty_model_is_refused(self):
        self.write_variant(model="", test_type="functional")

        with self.assertRaises(ValueError) as caught:
            config.load_test_config()
        self.assertIn("model is empty", str(caught.exception))

    def test_a_leftover_test_section_is_refused_rather_than_ignored(self):
        """The program moved into variant.ini; a leftover [test] must not be half-read."""
        self.write_step_table("test_step/functional/905021.csv")
        self.write_variant(model="905021", test_type="functional")
        self.write_config("[test]", "model = 905021", "test_type = functional")

        with self.assertRaises(ValueError) as caught:
            config.load_test_config()
        self.assertIn("variant.ini", str(caught.exception))

    def test_a_missing_variant_is_refused(self):
        self.write_step_table("test_step/functional/905021.csv")

        with self.assertRaises(ValueError) as caught:
            config.load_test_config()
        self.assertIn("variant.ini is missing", str(caught.exception))

    def test_the_revision_comes_from_version_txt(self):
        version_file = self.root / "version.txt"
        version_file.write_text("SkSB_FT\nVERSION = 1.4.0\nREVISION = 7\n", encoding="utf-8")
        self.assertEqual(config.revision(), 7)

        version_file.write_text("SkSB_FT\nVERSION = 1.4.0\nREVISION = v7\n", encoding="utf-8")
        self.assertIsNone(config.revision())

    def test_a_devices_binding_keeps_the_token_spelling(self):
        """configparser lower-cases keys by default; a lower-cased name never matches."""
        self.write_variant(model="905021", test_type="functional")
        config.CONFIG_FILE.write_text(
            "[devices]\nOTH1 = GSC,COM16\n", encoding="utf-8")

        bindings = config.load_device_bindings()

        self.assertEqual(bindings, [{'name': 'OTH1', 'type': 'GSC',
                                     'port': 'COM16', 'params': {}}])


class DeviceFileTests(_TempApp):
    """The optional devices.csv: this program's own rules, over the station's."""

    def write_devices(self, rows):
        """Write a devices.csv for the PCBA 410028 program and return its path."""
        path = self.root / "test_step" / "PCBA" / "410028" / "devices.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Device,Type,Address,Baud\n" + "\n".join(rows) + "\n",
                        encoding="utf-8")
        return path

    def test_a_model_folder_carries_its_own_devices_file(self):
        self.write_step_table("test_step/PCBA/410028/test_step.csv")
        self.write_variant(model="410028", test_type="pcba")
        self.assertEqual(config.load_test_config()["devices_csv"], "")

        self.write_devices(["RLB1,RLB,COM14,"])
        self.assertEqual(config.load_test_config()["devices_csv"],
                         "test_step/pcba/410028/devices.csv")

    def test_each_row_becomes_a_rule(self):
        path = self.write_devices(["RLB1,RLB,COM14,", "GSC,GSC,COM8,9600"])

        devices = loader.load_devices(path)

        self.assertEqual(devices["RLB1"],
                         {'type': 'RLB', 'address': 'COM14', 'baud': None,
                          'deferred': False})
        self.assertEqual(devices["GSC"],
                         {'type': 'GSC', 'address': 'COM8', 'baud': 9600,
                          'deferred': False})

    def test_the_deferred_flag_says_the_run_brings_the_device_up(self):
        path = self.root / "test_step" / "PCBA" / "410028" / "devices.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Device,Type,Address,Baud,Deferred\n"
                        "MCP:0x08,MCP,,,1\n"
                        "DMM1,DMM,,\n", encoding="utf-8")

        devices = loader.load_devices(path)

        self.assertTrue(devices["MCP:0x08"]['deferred'])
        self.assertFalse(devices["DMM1"]['deferred'])

    def test_a_deferred_flag_that_is_not_0_or_1_is_refused(self):
        path = self.root / "test_step" / "PCBA" / "410028" / "devices.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Device,Type,Address,Baud,Deferred\n"
                        "MCP:0x08,MCP,,,yes\n", encoding="utf-8")

        with self.assertRaises(loader.ProgramError) as caught:
            loader.load_devices(path)
        self.assertIn("Deferred", str(caught.exception))

    def test_a_token_declared_twice_is_refused(self):
        path = self.write_devices(["RLB1,RLB", "rlb1,RLB"])

        with self.assertRaises(loader.ProgramError) as caught:
            loader.load_devices(path)
        self.assertIn("already declared", str(caught.exception))

    def test_an_address_that_is_not_a_pair_is_refused(self):
        path = self.write_devices(["DMM1,DMM,1027:24577:1"])

        with self.assertRaises(loader.ProgramError) as caught:
            loader.load_devices(path)
        self.assertIn("Address", str(caught.exception))

    def test_a_vid_pid_row_can_name_the_serial_too(self):
        """Two boards of one model: '<vid>:<pid>@<serial>' picks one of them."""
        path = self.write_devices(["PWA1,PWA,2184:0052@GEZ873356,"])

        devices = loader.load_devices(path)

        self.assertEqual(devices["PWA1"]['address'], "2184:0052@GEZ873356")

    def test_a_serial_on_something_that_is_not_a_pair_is_refused(self):
        path = self.write_devices(["PWA1,PWA,COM19@GEZ873356,"])

        with self.assertRaises(loader.ProgramError) as caught:
            loader.load_devices(path)
        self.assertIn("@", str(caught.exception))


class VisualCheckPictureTests(_TempApp):
    """A picture a step names sits beside its step table."""

    def runner_for(self, program):
        """A TestRunner with no devices but an active run naming `program`."""
        runner = TestRunner(
            device_manager=None,
            log_fn=lambda *_args: None,
            on_step=lambda _result: None,
            on_progress=lambda *_args: None,
            on_finished=lambda _run: None,
        )
        runner._active_run = SimpleNamespace(metadata={"TestStepFile": program})
        return runner

    def test_the_model_folder_is_searched_before_a_folder_of_its_own(self):
        self.write_step_table("test_step/functional/902051/test_step.csv")
        (self.root / "test_step" / "functional" / "902051" / "red.png").write_bytes(b"")

        runner = self.runner_for("test_step/functional/902051/test_step.csv")
        found = runner._find_program_image("red")

        self.assertEqual(found.name, "red.png")
        self.assertEqual(found.parent.name, "902051")

    def test_a_table_on_its_own_keeps_a_picture_folder_of_its_own(self):
        self.write_step_table("test_step/functional/905021.csv")
        self.write_step_table("test_step/functional/905021/red.png")

        runner = self.runner_for("test_step/functional/905021.csv")
        found = runner._find_program_image("red")

        self.assertEqual(found.name, "red.png")
        self.assertEqual(found.parent.name, "905021")

    def test_a_missing_picture_fails_with_the_folders_it_searched(self):
        self.write_step_table("test_step/functional/902051/test_step.csv")
        runner = self.runner_for("test_step/functional/902051/test_step.csv")

        with self.assertRaises(Exception) as caught:
            runner._find_program_image("purple")

        message = str(caught.exception)
        self.assertIn("purple.png", message)
        self.assertIn("902051", message)


class HealthCheckIntervalTests(_TempApp):
    """`[ui] health_check_seconds`: the Connection panel's own rhythm."""

    def write_ui(self, lines):
        """Write a config.ini holding nothing but the given [ui] lines."""
        config.CONFIG_FILE.write_text("[ui]\n" + "\n".join(lines) + "\n",
                                      encoding="utf-8")

    def test_five_seconds_when_the_line_is_absent(self):
        self.write_ui(["start_on_scan = true"])

        self.assertEqual(config.health_check_seconds(), 5.0)

    def test_the_configured_interval_is_read(self):
        self.write_ui(["health_check_seconds = 2.5"])

        self.assertEqual(config.health_check_seconds(), 2.5)

    def test_a_typo_is_refused_rather_than_read_as_five(self):
        self.write_ui(["health_check_seconds = 5s"])

        with self.assertRaises(ValueError) as caught:
            config.health_check_seconds()
        self.assertIn("health_check_seconds", str(caught.exception))

    def test_a_negative_interval_is_refused(self):
        self.write_ui(["health_check_seconds = -1"])

        with self.assertRaises(ValueError) as caught:
            config.health_check_seconds()
        self.assertIn("greater than 0", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
