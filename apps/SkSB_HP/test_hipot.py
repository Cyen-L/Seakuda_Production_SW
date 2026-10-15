"""Tests for the HiPot command vocabulary, station programs and reply parser.

Pure logic - no Qt and no serial port - so they run with a bare
`python test_hipot.py`.
"""
import hipot
from hipot import (ACW, GB, KINDS, STEP_COMMANDS, Measurement, Run, manu_commands,
                   station_program, encode, parse_measure, verdict, identity_matches)

# The two steps this station ships with; config.py reads the same values out of
# config.ini's [hipot] / [ground] sections.
HIPOT_STEP = Run(step=1, kind=ACW, setup_change=False,
                 set_value=1.500, high_limit=9.00, test_time=2.0)
GROUND_STEP = Run(step=2, kind=GB, setup_change=False,
                  set_value=30.00, high_limit=100.0, test_time=1.0)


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


def test_the_values_come_from_the_step_it_is_given():
    # What config.ini says is what goes out: the same command, a different value.
    changed = HIPOT_STEP._replace(set_value=2.0, high_limit=3.5, test_time=60.0)
    assert manu_commands(changed)[3:] == [
        'MANU:ACW:VOLTage 2.000',
        'MANU:ACW:CHISet 3.50',
        'MANU:ACW:TTIMe 60.0',
    ]


def test_a_value_is_written_the_tester_s_way():
    # config.ini says 1.5; the tester is told 1.500, as its own display shows it.
    assert manu_commands(HIPOT_STEP._replace(set_value=1.5))[3] == 'MANU:ACW:VOLTage 1.500'
    assert manu_commands(GROUND_STEP._replace(high_limit=50))[4] == 'MANU:GB:RHISet 50.0'


def test_the_mode_line_follows_the_run_kind():
    # The tester runs what MANU:EDIT:MODE names, and the result is labelled with
    # run.kind, so the two must not be able to drift apart.
    for run in station_program('hipot', HIPOT_STEP) + station_program('ground', GROUND_STEP):
        assert f'MANU:EDIT:MODE {run.kind}' in manu_commands(run)
        assert manu_commands(run)[1] == f'MANU:STEP {run.step}'


def test_each_kind_is_programmed_with_its_own_commands():
    for kind in KINDS:
        run = HIPOT_STEP._replace(kind=kind, set_value=1.0, high_limit=2.0, test_time=3.0)
        lines = manu_commands(run)
        assert f'MANU:EDIT:MODE {kind}' in lines
        assert all(any(line.startswith(command) for line in lines)
                   for command, _fmt in STEP_COMMANDS[kind])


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


def test_a_station_runs_both_its_times_on_the_same_values():
    # The second ground run is the same step again, not a differently-set one.
    first, second = station_program('ground', GROUND_STEP)
    for field in ('step', 'kind', 'set_value', 'high_limit', 'test_time'):
        assert getattr(first, field) == getattr(second, field), field


def test_the_station_name_is_case_insensitive():
    assert station_program('HIPOT', HIPOT_STEP) == station_program('hipot', HIPOT_STEP)
    assert station_program(' Ground ', GROUND_STEP) == station_program('ground', GROUND_STEP)


def test_an_unknown_station_is_refused():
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
    m = parse_measure('ACW,RUNNING,1.500kV,0.000 mA,T=000.0S')
    assert m.passed is None


def test_a_loose_reply_falls_back_to_the_first_number():
    m = parse_measure('1.234E-03,PASS')
    assert m.passed is True and m.measured == 0.001234 and m.kind is None


def test_an_empty_reply_carries_nothing():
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
    test_the_values_come_from_the_step_it_is_given()
    test_a_value_is_written_the_tester_s_way()
    test_the_mode_line_follows_the_run_kind()
    test_each_kind_is_programmed_with_its_own_commands()
    test_a_command_is_written_with_a_terminator()
    test_the_hipot_station_runs_one_withstand_step()
    test_the_ground_station_runs_the_step_twice()
    test_only_the_ground_second_run_asks_for_a_setup_change()
    test_a_station_runs_both_its_times_on_the_same_values()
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
