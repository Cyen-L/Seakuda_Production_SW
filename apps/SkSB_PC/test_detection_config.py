"""Tests for the detection settings the Run tab reads out of config.ini.

Run with:  python test_detection_config.py

load_detection_config() is replaced, so no config.ini is needed and the real one is not
touched.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402


def _with_section(values):
    config.load_detection_config = lambda: values


def test_missing_keys_leave_the_driver_and_the_model_alone():
    _with_section({})
    assert config.capture_size() is None
    assert config.inference_size() == 640


def test_a_configured_mode_is_passed_through():
    _with_section({'frame_width': '1280', 'frame_height': '720', 'imgsz': '960'})
    assert config.capture_size() == (1280, 720)
    assert config.inference_size() == 960


def test_zero_means_default():
    _with_section({'frame_width': '0', 'frame_height': '0', 'imgsz': '0'})
    assert config.capture_size() is None
    assert config.inference_size() == 640


def test_half_a_size_is_ignored():
    """A width without a height cannot be requested, so the driver default is kept."""
    _with_section({'frame_width': '1280', 'frame_height': '0'})
    assert config.capture_size() is None


def test_garbage_is_ignored_instead_of_crashing():
    _with_section({'frame_width': 'wide', 'frame_height': '-720', 'imgsz': 'big'})
    assert config.capture_size() is None
    assert config.inference_size() == 640


if __name__ == '__main__':
    test_missing_keys_leave_the_driver_and_the_model_alone()
    test_a_configured_mode_is_passed_through()
    test_zero_means_default()
    test_half_a_size_is_ignored()
    test_garbage_is_ignored_instead_of_crashing()
    print('ALL TESTS PASSED')
