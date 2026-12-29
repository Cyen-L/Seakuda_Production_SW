"""Tests for reading the station's step out of config.ini.

They write a config.ini of their own into a temporary folder, so they never touch
the one next to the app. Pure logic otherwise - no Qt, no database, no serial port:

    python test_config.py
"""
import tempfile
from pathlib import Path

import config
import hipot
import serials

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
program =
    MANU:ACW:VOLTage 1.500
    MANU:ACW:CHISet 9.00
    MANU:ACW:TTIMe 2.0
"""

GROUND_SECTION = """
[ground]
step = 2
kind = GB
program =
    MANU:GB:CURRent 30.00
    MANU:GB:RHISet 100.0
    MANU:GB:TTIMe 1.0
"""


# --- where the step comes from ----------------------------------------------

def test_the_step_comes_from_the_station_s_own_section():
    recipe = _load(BASE.format(station='hipot') + HIPOT_SECTION)
    assert recipe['station'] == 'hipot'
    assert recipe['runs'] == (
        hipot.Run(step=1, kind='ACW', setup_change=False,
                  program=('MANU:ACW:VOLTage 1.500',
                           'MANU:ACW:CHISet 9.00',
                           'MANU:ACW:TTIMe 2.0')),
    )


def test_the_lines_are_sent_verbatim_and_in_order():
    recipe = _load(BASE.format(station='hipot') + HIPOT_SECTION)
    assert hipot.manu_commands(recipe['runs'][0]) == [
        'MAIN:FUNCtion MANU',
        'MANU:STEP 1',
        'MANU:EDIT:MODE ACW',
        'MANU:ACW:VOLTage 1.500',
        'MANU:ACW:CHISet 9.00',
        'MANU:ACW:TTIMe 2.0',
    ]


def test_editing_the_section_changes_what_the_station_programmes():
    edited = HIPOT_SECTION.replace('MANU:ACW:VOLTage 1.500', 'MANU:ACW:VOLTage 0.500')
    run = _load(BASE.format(station='hipot') + edited)['runs'][0]
    assert hipot.manu_commands(run)[3] == 'MANU:ACW:VOLTage 0.500'


def test_a_setting_the_app_has_never_heard_of_goes_out_too():
    # The point of putting the programme in config.ini: ramp time, fall time, or
    # anything else the tester takes needs no change to the app.
    extra = HIPOT_SECTION.replace('    MANU:ACW:TTIMe 2.0\n',
                                  '    MANU:ACW:TTIMe 2.0\n    MANU:ACW:RTIMe 1.0\n')
    run = _load(BASE.format(station='hipot') + extra)['runs'][0]
    assert run.program[-1] == 'MANU:ACW:RTIMe 1.0'
    assert hipot.manu_commands(run)[-1] == 'MANU:ACW:RTIMe 1.0'


def test_a_dc_step_is_a_step_like_any_other():
    dc = HIPOT_SECTION.replace('kind = ACW', 'kind = DCW').replace('ACW:', 'DCW:')
    recipe = _load(BASE.format(station='hipot') + dc)
    assert recipe['runs'][0].kind == 'DCW'
    assert hipot.manu_commands(recipe['runs'][0])[2] == 'MANU:EDIT:MODE DCW'


def test_the_ground_section_is_the_one_the_ground_station_runs():
    recipe = _load(BASE.format(station='ground') + HIPOT_SECTION + GROUND_SECTION)
    assert [run.kind for run in recipe['runs']] == ['GB', 'GB']
    assert [run.setup_change for run in recipe['runs']] == [False, True]
    assert recipe['runs'][0].program[1] == 'MANU:GB:RHISet 100.0'


def test_the_station_name_is_read_case_insensitively():
    recipe = _load(BASE.format(station='  HIPOT  ') + HIPOT_SECTION)
    assert recipe['station'] == 'hipot'
    assert recipe['runs'][0].kind == 'ACW'


def test_the_result_timeout_comes_from_the_test_section():
    # It belongs to [test], so it goes above the station's own section.
    text = BASE.format(station='hipot') + 'result_timeout = 90\n' + HIPOT_SECTION
    assert _load(text)['result_timeout'] == 90.0


def test_the_limit_that_gets_recorded_comes_from_the_programme():
    # hp_detail.high_limit is filled from the line the station sent, so editing that
    # line changes what is recorded with the pass.
    hipot_run = _load(BASE.format(station='hipot') + HIPOT_SECTION)['runs'][0]
    ground_run = _load(BASE.format(station='ground') + GROUND_SECTION)['runs'][0]
    assert hipot.high_limit(hipot_run.program) == 9.0
    assert hipot.high_limit(ground_run.program) == 100.0

    edited = HIPOT_SECTION.replace('MANU:ACW:CHISet 9.00', 'MANU:ACW:CHISet 3.50')
    run = _load(BASE.format(station='hipot') + edited)['runs'][0]
    assert hipot.high_limit(run.program) == 3.5


# --- serial lengths from [serial] --------------------------------------------

def _serial_rules(text):
    """serial_rules() from config.ini built out of `text` (temp file, real one restored)."""
    with tempfile.TemporaryDirectory() as folder:
        config.CONFIG_FILE = Path(folder) / 'config.ini'
        config.CONFIG_FILE.write_text(text, encoding='utf-8')
        try:
            return serials.line_rules(config.serial_settings())
        finally:
            config.CONFIG_FILE = _REAL_CONFIG_FILE


def test_the_serial_lengths_come_from_the_serial_section():
    text = ('[serial]\nmodel_prefix_length = 4\nproduct_length = 22\n'
            'idn_match = GPT-9804\n')
    assert _serial_rules(text) == (4, {'part': 16, 'battery': 14, 'product': 22})


def test_a_zero_or_missing_serial_length_uses_the_shared_rule():
    assert _serial_rules('[serial]\nproduct_length = 0\n') == serials.line_rules()
    assert _serial_rules('[serial]\nidn_match = GPT-9804\n') == serials.line_rules()


# --- a file that says nothing, or something wrong ----------------------------

def test_a_missing_station_section_runs_the_defaults():
    # An older config.ini, from before the sections existed, still runs the station
    # it names - on the programme this app ships with.
    recipe = _load(BASE.format(station='ground'))
    assert recipe['runs'][0].step == 2
    assert recipe['runs'][0].kind == 'GB'
    assert recipe['runs'][0].program == ('MANU:GB:CURRent 30.00',
                                         'MANU:GB:RHISet 100.0',
                                         'MANU:GB:TTIMe 1.0')


def test_a_key_left_out_falls_back_to_its_own_default():
    section = '\n[hipot]\nstep = 4\nkind = DCW\n'
    run = _load(BASE.format(station='hipot') + section)['runs'][0]
    assert (run.step, run.kind) == (4, 'DCW')
    assert run.program == ('MANU:ACW:VOLTage 1.500',
                           'MANU:ACW:CHISet 9.00',
                           'MANU:ACW:TTIMe 2.0')


def test_a_file_this_app_creates_carries_both_stations():
    # It must also read back the way it was written: the programme is a multi-line
    # value, and configparser indents its continuation lines on the way out.
    with tempfile.TemporaryDirectory() as folder:
        config.CONFIG_FILE = Path(folder) / 'config.ini'
        try:
            recipe = config.load_test_config()        # no config.ini: one is written
            written = config.CONFIG_FILE.read_text(encoding='utf-8')
            again = config.load_test_config()         # read the file just written
        finally:
            config.CONFIG_FILE = _REAL_CONFIG_FILE
    assert '[hipot]' in written and '[ground]' in written
    assert recipe['runs'] == again['runs']
    assert again['runs'][0].program[0] == 'MANU:ACW:VOLTage 1.500'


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
        _load(BASE.format(station='hipot') + '\n[hipot]\nkind = XYZW\n')
    except ValueError as problem:
        assert 'XYZW' in str(problem) and 'kind' in str(problem)
    else:
        raise AssertionError('an unknown function was accepted')


def test_a_step_that_is_not_a_number_is_refused():
    try:
        _load(BASE.format(station='hipot') + '\n[hipot]\nstep = the first one\n')
    except ValueError as problem:
        assert 'step' in str(problem) and 'not a number' in str(problem)
    else:
        raise AssertionError('step = the first one was accepted')


def test_a_setting_the_app_does_not_read_is_refused():
    # Quietly ignoring a test setting is worse than refusing it: the operator would
    # believe the station used it.
    try:
        _load(BASE.format(station='hipot') + HIPOT_SECTION + 'ramp_time = 1.0\n')
    except ValueError as problem:
        assert 'ramp_time' in str(problem)
    else:
        raise AssertionError('ramp_time was quietly ignored')


def test_an_empty_programme_is_refused():
    # Without a programme the station would run whatever the tester happens to hold.
    for section in ('\n[hipot]\nprogram =\n', '\n[hipot]\nprogram =   \n'):
        try:
            _load(BASE.format(station='hipot') + section)
        except ValueError as problem:
            assert 'program' in str(problem)
        else:
            raise AssertionError(f'{section!r} was accepted')


if __name__ == '__main__':
    test_the_step_comes_from_the_station_s_own_section()
    test_the_lines_are_sent_verbatim_and_in_order()
    test_editing_the_section_changes_what_the_station_programmes()
    test_a_setting_the_app_has_never_heard_of_goes_out_too()
    test_a_dc_step_is_a_step_like_any_other()
    test_the_ground_section_is_the_one_the_ground_station_runs()
    test_the_station_name_is_read_case_insensitively()
    test_the_result_timeout_comes_from_the_test_section()
    test_the_limit_that_gets_recorded_comes_from_the_programme()
    test_the_serial_lengths_come_from_the_serial_section()
    test_a_zero_or_missing_serial_length_uses_the_shared_rule()
    test_a_missing_station_section_runs_the_defaults()
    test_a_key_left_out_falls_back_to_its_own_default()
    test_a_file_this_app_creates_carries_both_stations()
    test_an_existing_file_is_not_rewritten_for_the_station_sections()
    test_an_unknown_station_is_refused()
    test_an_unknown_function_is_refused()
    test_a_step_that_is_not_a_number_is_refused()
    test_a_setting_the_app_does_not_read_is_refused()
    test_an_empty_programme_is_refused()
    print('ALL TESTS PASSED')
