"""Tests for reading the station's step out of config.ini.

They write a config.ini of their own into a temporary folder, so they never touch
the one next to the app. Pure logic otherwise - no Qt, no database, no serial port:

    python test_config.py
"""
import tempfile
from pathlib import Path

import config
import hipot

# The real CONFIG_FILE, restored after every test.
_REAL_CONFIG_FILE = config.CONFIG_FILE


def _load(text):
    """Write `text` as config.ini and read the test configuration out of it."""
    with tempfile.TemporaryDirectory() as folder:
        config.CONFIG_FILE = Path(folder) / 'config.ini'
        if text is not None:
            config.CONFIG_FILE.write_text(text, encoding='utf-8')
        try:
            return config.load_test_config()
        finally:
            config.CONFIG_FILE = _REAL_CONFIG_FILE


BASE = """
[database]
host = 192.168.100.2
user = seakuda_hp
password = x

[serial]
idn_match = GPT-9804

[test]
station = {station}
"""

HIPOT_SECTION = """
[hipot]
step = 1
kind = ACW
set_value = 1.500
high_limit = 9.00
test_time = 2.0
"""

GROUND_SECTION = """
[ground]
step = 2
kind = GB
set_value = 30.00
high_limit = 100.0
test_time = 1.0
"""


# --- where the values come from ----------------------------------------------

def test_the_step_comes_from_the_station_s_own_section():
    recipe = _load(BASE.format(station='hipot') + HIPOT_SECTION)
    assert recipe['station'] == 'hipot'
    assert recipe['runs'] == (
        hipot.Run(step=1, kind='ACW', setup_change=False,
                  set_value=1.5, high_limit=9.0, test_time=2.0),
    )


def test_editing_the_section_changes_what_the_station_programmes():
    edited = HIPOT_SECTION.replace('set_value = 1.500', 'set_value = 0.500')
    edited = edited.replace('test_time = 2.0', 'test_time = 5.0')
    run = _load(BASE.format(station='hipot') + edited)['runs'][0]
    assert (run.set_value, run.test_time) == (0.5, 5.0)
    assert hipot.manu_commands(run)[3] == 'MANU:ACW:VOLTage 0.500'


def test_the_ground_section_is_the_one_the_ground_station_runs():
    recipe = _load(BASE.format(station='ground') + HIPOT_SECTION + GROUND_SECTION)
    assert [run.kind for run in recipe['runs']] == ['GB', 'GB']
    assert [run.setup_change for run in recipe['runs']] == [False, True]
    assert recipe['runs'][0].high_limit == 100.0


def test_the_station_name_is_read_case_insensitively():
    recipe = _load(BASE.format(station='  HIPOT  ') + HIPOT_SECTION)
    assert recipe['station'] == 'hipot'
    assert recipe['runs'][0].kind == 'ACW'


def test_the_result_timeout_comes_from_the_test_section():
    # It belongs to [test], so it goes above the station's own section.
    text = BASE.format(station='hipot') + 'result_timeout = 90\n' + HIPOT_SECTION
    assert _load(text)['result_timeout'] == 90.0


# --- a file that says nothing, or something wrong ----------------------------

def test_a_missing_station_section_runs_the_defaults():
    # An older config.ini, from before the sections existed, still runs the station
    # it names - on the values this app ships with.
    recipe = _load(BASE.format(station='ground'))
    assert recipe['runs'][0].step == 2
    assert recipe['runs'][0].set_value == 30.00
    assert recipe['runs'][0].test_time == 1.0


def test_a_missing_key_falls_back_to_its_own_default():
    section = '\n[hipot]\nstep = 4\nset_value = 2.000\n'
    run = _load(BASE.format(station='hipot') + section)['runs'][0]
    assert (run.step, run.set_value) == (4, 2.0)
    assert (run.kind, run.high_limit, run.test_time) == ('ACW', 9.0, 2.0)


def test_a_file_this_app_creates_carries_both_stations():
    with tempfile.TemporaryDirectory() as folder:
        config.CONFIG_FILE = Path(folder) / 'config.ini'
        try:
            recipe = config.load_test_config()        # no config.ini: one is written
            written = config.CONFIG_FILE.read_text(encoding='utf-8')
        finally:
            config.CONFIG_FILE = _REAL_CONFIG_FILE
    assert '[hipot]' in written and '[ground]' in written
    assert 'set_value = 1.500' in written
    assert recipe['runs'][0].set_value == 1.5


def test_an_existing_file_is_not_rewritten_for_the_station_sections():
    # Rewriting it would drop the operator's comments, so an older file is left
    # alone and simply runs the defaults.
    with tempfile.TemporaryDirectory() as folder:
        config.CONFIG_FILE = Path(folder) / 'config.ini'
        config.CONFIG_FILE.write_text(BASE.format(station='hipot')
                                      + '; a comment worth keeping\n', encoding='utf-8')
        try:
            config.load_test_config()
            written = config.CONFIG_FILE.read_text(encoding='utf-8')
        finally:
            config.CONFIG_FILE = _REAL_CONFIG_FILE
    assert '; a comment worth keeping' in written
    assert '[hipot]' not in written


def test_an_unknown_station_is_refused():
    try:
        _load(BASE.format(station='foo'))
    except ValueError as problem:
        assert 'station' in str(problem)
    else:
        raise AssertionError('an unknown station was accepted')


def test_an_unknown_function_is_refused():
    try:
        _load(BASE.format(station='hipot') + '\n[hipot]\nkind = DCW\n')
    except ValueError as problem:
        assert 'DCW' in str(problem) and 'kind' in str(problem)
    else:
        raise AssertionError('an unknown function was accepted')


def test_a_value_that_is_not_a_number_is_refused():
    for key in ('step', 'set_value', 'high_limit', 'test_time'):
        try:
            _load(BASE.format(station='hipot') + f'\n[hipot]\n{key} = very high\n')
        except ValueError as problem:
            assert key in str(problem) and 'not a number' in str(problem)
        else:
            raise AssertionError(f'{key} = very high was accepted')


if __name__ == '__main__':
    test_the_step_comes_from_the_station_s_own_section()
    test_editing_the_section_changes_what_the_station_programmes()
    test_the_ground_section_is_the_one_the_ground_station_runs()
    test_the_station_name_is_read_case_insensitively()
    test_the_result_timeout_comes_from_the_test_section()
    test_a_missing_station_section_runs_the_defaults()
    test_a_missing_key_falls_back_to_its_own_default()
    test_a_file_this_app_creates_carries_both_stations()
    test_an_existing_file_is_not_rewritten_for_the_station_sections()
    test_an_unknown_station_is_refused()
    test_an_unknown_function_is_refused()
    test_a_value_that_is_not_a_number_is_refused()
    print('ALL TESTS PASSED')
