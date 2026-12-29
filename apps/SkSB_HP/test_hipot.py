"""Tests for the HiPot command vocabulary, station programs and reply parser.

Pure logic - no Qt and no serial port - so they run with a bare
`python test_hipot.py`.
"""
import hipot
from hipot import (ACW, DCW, GB, KINDS, Measurement, Run, manu_commands,
                   station_program, encode, parse_measure, verdict, identity_matches)

# The two steps this station ships with. The programme is config.ini's, so it is
# carried here as the lines the station would send.
HIPOT_STEP = Run(step=1, kind=ACW, setup_change=False,
                 program=('MANU:ACW:VOLTage 1.500',
                          'MANU:ACW:CHISet 9.00',
                          'MANU:ACW:TTIMe 2.0'))
GROUND_STEP = Run(step=2, kind=GB, setup_change=False,
                  program=('MANU:GB:CURRent 30.00',
                           'MANU:GB:RHISet 100.0',
                           'MANU:GB:TTIMe 1.0'))


# --- the command sequence: switch to MANU, programme the step, start it -------

def test_the_hipot_step_is_selected_and_programmed():
    assert manu_commands(HIPOT_STEP) == [
        'MAIN:FUNCtion MANU',
        'MANU:STEP 1',
        'MANU:EDIT:MODE ACW',
        'MANU:ACW:VOLTage 1.500',
        'MANU:ACW:CHISet 9.00',
        'MANU:ACW:TTIMe 2.0',
    ]


def test_the_ground_step_is_selected_and_programmed():
    assert manu_commands(GROUND_STEP) == [
        'MAIN:FUNCtion MANU',
        'MANU:STEP 2',
        'MANU:EDIT:MODE GB',
        'MANU:GB:CURRent 30.00',
        'MANU:GB:RHISet 100.0',
        'MANU:GB:TTIMe 1.0',
    ]


def test_the_programme_the_step_carries_is_what_goes_out():
    # The programme is config.ini's lines, verbatim and in order - including a
    # parameter this file has never heard of.
    edited = HIPOT_STEP._replace(program=('MANU:ACW:VOLTage 2.200',
                                          'MANU:ACW:CHISet 1.00',
                                          'MANU:ACW:TTIMe 2.0',
                                          'MANU:ACW:RTIMe 1.0'))
    assert manu_commands(edited)[3:] == [
        'MANU:ACW:VOLTage 2.200',
        'MANU:ACW:CHISet 1.00',
        'MANU:ACW:TTIMe 2.0',
        'MANU:ACW:RTIMe 1.0',
    ]


def test_a_dc_step_is_selected_as_such():
    dc = Run(step=1, kind=DCW, setup_change=False,
             program=('MANU:DCW:VOLTage 2.200', 'MANU:DCW:CHISet 1.00',
                      'MANU:DCW:TTIMe 2.0'))
    assert manu_commands(dc)[:3] == ['MAIN:FUNCtion MANU', 'MANU:STEP 1',
                                     'MANU:EDIT:MODE DCW']


def test_the_mode_line_follows_the_run_kind():
    # The tester runs what MANU:EDIT:MODE names, and the result is labelled with
    # run.kind, so the two must not be able to drift apart: the mode line is built
    # from the kind, never from the programme's own lines.
    for run in station_program('hipot', HIPOT_STEP) + station_program('ground', GROUND_STEP):
        assert manu_commands(run)[2] == f'MANU:EDIT:MODE {run.kind}'
        assert manu_commands(run)[1] == f'MANU:STEP {run.step}'


def test_the_commands_are_sent_before_the_test_starts():
    # FUNCtion:TEST ON is the station's, not the programme's, and comes last.
    for run in station_program('hipot', HIPOT_STEP) + station_program('ground', GROUND_STEP):
        assert 'FUNCtion:TEST ON' not in manu_commands(run)


# --- the high limit, read back out of the programme ---------------------------

def test_the_limit_is_taken_from_the_programme():
    # The tester judges against the limit but never echoes it, so this is the only
    # place the recorded limit can come from.
    assert hipot.high_limit(HIPOT_STEP.program) == 9.0
    assert hipot.high_limit(GROUND_STEP.program) == 100.0


def test_the_limit_line_is_recognised_by_its_hiset_suffix():
    # ... whatever the function is called, and however the case is typed: the station
    # does not need a command list per kind to find the limit.
    assert hipot.high_limit(('MANU:DCW:CHISet 1.00',)) == 1.0
    assert hipot.high_limit(('MANU:ACW:chiset 9',)) == 9.0


def test_the_setpoint_and_the_times_are_not_read_as_limits():
    assert hipot.high_limit(('MANU:ACW:VOLTage 1.500', 'MANU:GB:CURRent 30.00',
                             'MANU:ACW:TTIMe 2.0', 'MANU:ACW:RTIMe 1.0')) is None


def test_the_last_limit_line_wins():
    # Later lines overwrite earlier ones on the tester, so the last one is what it
    # ends up judging against.
    assert hipot.high_limit(('MANU:ACW:CHISet 9.00', 'MANU:ACW:CHISet 5.00')) == 5.0


def test_a_programme_without_a_limit_records_none():
    # A step whose limit the station never sent records no limit, rather than one
    # nobody set.
    assert hipot.high_limit(()) is None
    assert hipot.high_limit(('MANU:ACW:VOLTage 1.500', 'MANU:ACW:TTIMe 2.0')) is None


# --- how long a run takes, from the same programme -----------------------------

def test_the_run_s_length_is_its_test_time():
    # The station stops talking to the tester while the test runs, so this is how it
    # knows when to come back and ask for the verdict.
    assert hipot.test_seconds(HIPOT_STEP.program) == 2.0
    assert hipot.test_seconds(GROUND_STEP.program) == 1.0


def test_the_ramp_time_is_part_of_the_test_time_not_extra():
    # RTIMe is a stage within TTIMe, so adding the two would have the station waiting
    # a second longer than the test lasts (and the ramp time on its own says nothing
    # about how long the run takes).
    assert hipot.test_seconds(('MANU:DCW:TTIMe 2.0', 'MANU:DCW:RTIMe 1.0')) == 2.0
    assert hipot.test_seconds(('MANU:DCW:RTIMe 1.0',)) is None


def test_a_programme_that_says_nothing_about_time_gets_none():
    # None, not 0: the caller has to fall back to a length of its own.
    assert hipot.test_seconds(('MANU:ACW:VOLTage 1.500',)) is None
    assert hipot.test_seconds(()) is None


def test_the_time_is_matched_by_suffix_whatever_the_function_is():
    assert hipot.test_seconds(('MANU:XYZ:TTIMe 0.5',)) == 0.5
    assert hipot.test_seconds(('MANU:XYZ:ttime 0.25',)) == 0.25


def test_the_last_test_time_wins():
    # Later lines overwrite earlier ones on the tester, so the last is the run's length.
    assert hipot.test_seconds(('MANU:ACW:TTIMe 9.0', 'MANU:ACW:TTIMe 2.0')) == 2.0


def test_a_command_is_written_with_a_terminator():
    assert encode('FUNCtion:TEST ON') == b'FUNCtion:TEST ON\n'


# --- the two stations ---------------------------------------------------------

def test_the_hipot_station_runs_one_withstand_step():
    program = station_program('hipot', HIPOT_STEP)
    assert program == (HIPOT_STEP,)


def test_the_ground_station_runs_the_step_twice():
    program = station_program('ground', GROUND_STEP)
    assert len(program) == 2
    assert program[0] == GROUND_STEP
    assert program[1] == GROUND_STEP._replace(setup_change=True)


def test_only_the_ground_second_run_asks_for_a_setup_change():
    assert [run.setup_change for run in station_program('hipot', HIPOT_STEP)] == [False]
    assert [run.setup_change for run in station_program('ground', GROUND_STEP)] == [False, True]


def test_a_station_runs_both_its_times_on_the_same_programme():
    # The second ground run is the same step again, not a differently-set one.
    first, second = station_program('ground', GROUND_STEP)
    for field in ('step', 'kind', 'program'):
        assert getattr(first, field) == getattr(second, field), field


def test_the_kinds_are_the_ones_the_result_table_takes():
    # hp_detail.test_kind has a CHECK for exactly these (db/sql/station_roles.sql's
    # neighbour, hp_detail_dcw_kind_migration.sql last touched it).
    assert KINDS == ('ACW', 'DCW', 'GB')


def test_the_station_name_is_case_insensitive():
    assert station_program('HIPOT', HIPOT_STEP) == station_program('hipot', HIPOT_STEP)
    assert station_program(' Ground ', GROUND_STEP) == station_program('ground', GROUND_STEP)


def test_an_unknown_station_is_refused():
    """Empty, unknown or None station names raise ValueError that names the station."""
    for bad in ('', 'foo', None):
        try:
            station_program(bad, HIPOT_STEP)
        except ValueError as problem:
            assert 'station' in str(problem)
        else:
            raise AssertionError(f'{bad!r} was accepted')


# --- parsing what the tester answers ------------------------------------------
# The five-field format from the manual:
#   <function>, <judgment>, <test voltage/current>, <measured>, <time>

def test_an_acw_pass_reply_is_read():
    m = parse_measure('ACW,PASS,1.500kV,0.005 mA ,T=002.0S')
    assert m == Measurement(kind=ACW, passed=True, set_value=1.5, measured=0.005,
                            duration=2.0)


def test_a_gb_pass_reply_is_read():
    m = parse_measure('GB,PASS,30.00A,050.2m ohm,T=001.0S')
    assert m == Measurement(kind=GB, passed=True, set_value=30.0, measured=50.2,
                            duration=1.0)


def test_an_acw_fail_reply_is_read():
    m = parse_measure('ACW,FAIL,1.500kV,0.010 mA ,R=000.5S')
    assert m == Measurement(kind=ACW, passed=False, set_value=1.5, measured=0.01,
                            duration=0.5)


def test_the_measured_value_is_the_fourth_field_not_the_voltage():
    # The third field is the setpoint; reading "the first number" would give 1.5.
    m = parse_measure('ACW,PASS,1.500kV,0.005 mA ,T=002.0S')
    assert m.measured == 0.005


def test_an_in_progress_word_is_not_mistaken_for_ng():
    """An unknown status word such as RUNNING leaves the verdict None, not a failure."""
    m = parse_measure('ACW,RUNNING,1.500kV,0.000 mA,T=000.0S')
    assert m.passed is None


def test_a_loose_reply_falls_back_to_the_first_number():
    """A short '<value>,<status>' reply still yields the measurement from its first number."""
    m = parse_measure('1.234E-03,PASS')
    assert m.passed is True and m.measured == 0.001234 and m.kind is None


def test_an_empty_reply_carries_nothing():
    """Blank or None input parses to an all-None Measurement rather than raising."""
    assert parse_measure('') == Measurement(None, None, None, None, None)
    assert parse_measure(None).passed is None


# --- the verdict is the tester's, and fails closed ---------------------------

def test_only_an_explicit_pass_passes():
    assert verdict(True) is True


def test_a_fail_fails():
    assert verdict(False) is False


def test_no_verdict_fails():
    assert verdict(None) is False


# --- recognising the instrument by its *IDN? reply ---------------------------

def test_the_model_tag_is_found_inside_a_full_identity():
    assert identity_matches('GW INSTEK,GPT-9804,GEB000123,V1.00') is True


def test_the_match_ignores_case():
    assert identity_matches('gw instek,gpt-9804,xxx') is True


def test_a_different_instrument_is_not_a_match():
    assert identity_matches('Applent Instruments,AT526B,XXXX') is False


def test_a_silent_port_is_not_a_match():
    assert identity_matches('') is False
    assert identity_matches(None) is False


def test_the_marker_can_be_overridden():
    assert identity_matches('ACMExxx,GPT-9803,V1.0', 'GPT-9803') is True


if __name__ == '__main__':
    test_the_hipot_step_is_selected_and_programmed()
    test_the_ground_step_is_selected_and_programmed()
    test_the_programme_the_step_carries_is_what_goes_out()
    test_a_dc_step_is_selected_as_such()
    test_the_mode_line_follows_the_run_kind()
    test_the_commands_are_sent_before_the_test_starts()
    test_the_limit_is_taken_from_the_programme()
    test_the_limit_line_is_recognised_by_its_hiset_suffix()
    test_the_setpoint_and_the_times_are_not_read_as_limits()
    test_the_last_limit_line_wins()
    test_a_programme_without_a_limit_records_none()
    test_the_run_s_length_is_its_test_time()
    test_the_ramp_time_is_part_of_the_test_time_not_extra()
    test_a_programme_that_says_nothing_about_time_gets_none()
    test_the_time_is_matched_by_suffix_whatever_the_function_is()
    test_the_last_test_time_wins()
    test_a_command_is_written_with_a_terminator()
    test_the_hipot_station_runs_one_withstand_step()
    test_the_ground_station_runs_the_step_twice()
    test_only_the_ground_second_run_asks_for_a_setup_change()
    test_a_station_runs_both_its_times_on_the_same_programme()
    test_the_kinds_are_the_ones_the_result_table_takes()
    test_the_station_name_is_case_insensitive()
    test_an_unknown_station_is_refused()
    test_an_acw_pass_reply_is_read()
    test_a_gb_pass_reply_is_read()
    test_an_acw_fail_reply_is_read()
    test_the_measured_value_is_the_fourth_field_not_the_voltage()
    test_an_in_progress_word_is_not_mistaken_for_ng()
    test_a_loose_reply_falls_back_to_the_first_number()
    test_an_empty_reply_carries_nothing()
    test_only_an_explicit_pass_passes()
    test_a_fail_fails()
    test_no_verdict_fails()
    test_the_model_tag_is_found_inside_a_full_identity()
    test_the_match_ignores_case()
    test_a_different_instrument_is_not_a_match()
    test_a_silent_port_is_not_a_match()
    test_the_marker_can_be_overridden()
    print('ALL TESTS PASSED')
