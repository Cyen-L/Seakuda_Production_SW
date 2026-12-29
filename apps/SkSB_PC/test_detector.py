"""Tests for the detection backend interface and the method setting.

Run with:  python test_detector.py

No model is loaded and no camera is opened: the factory, the method setting and
the result shape are what the camera loop depends on, so they are tested without
either. The backend's own inference is covered by tools/evaluate.py against a
labelled dataset.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
import detector  # noqa: E402
from detector_yolo import YoloDetector  # noqa: E402


def _with_detection_section(values):
    """Replace the [detection] section reader with a fixed dict for the test."""
    config.load_detection_config = lambda: values


def test_the_build_ships_the_yolo_backend():
    assert detector.METHODS == ('yolo',)


def test_an_unknown_method_is_refused_not_ignored():
    """A name outside METHODS must stop the station: falling back would run a
    different method than the revision names."""
    try:
        detector.create_detector('template-match')
    except ValueError as error:
        assert 'template-match' in str(error)
        assert 'yolo' in str(error)
    else:
        raise AssertionError("an unknown method must not be created")


def test_the_configured_method_names_the_backend():
    original = config.detector_method
    config.detector_method = lambda: 'not-installed'
    try:
        try:
            detector.create_detector()
        except ValueError as error:
            assert 'not-installed' in str(error)
        else:
            raise AssertionError("the configured method must be used")
    finally:
        config.detector_method = original


def test_a_missing_method_key_means_yolo():
    _with_detection_section({})
    assert config.detector_method() == 'yolo'


def test_the_method_is_case_and_space_insensitive():
    _with_detection_section({'method': '  YOLO '})
    assert config.detector_method() == 'yolo'


def test_an_empty_method_means_yolo():
    _with_detection_section({'method': '   '})
    assert config.detector_method() == 'yolo'


def test_the_yolo_backend_refuses_to_start_without_a_weight():
    _with_detection_section({'weight': ''})
    try:
        YoloDetector()
    except ValueError as error:
        assert 'weight' in str(error)
    else:
        raise AssertionError("a missing weight must stop the backend")


def test_the_yolo_backend_refuses_a_missing_model_file():
    _with_detection_section({'weight': 'definitely-not-here.pt', 'model_dir': 'models'})
    try:
        YoloDetector()
    except FileNotFoundError as error:
        assert 'definitely-not-here.pt' in str(error)
    else:
        raise AssertionError("a missing model file must stop the backend")


def test_the_yolo_backend_reads_its_own_settings():
    """imgsz belongs to the backend, not to the camera loop: a different method
    must not have to understand it."""
    _with_detection_section({'imgsz': '960'})
    assert config.inference_size() == 960
    _with_detection_section({'imgsz': ''})
    assert config.inference_size() == 640


def test_a_result_carries_no_packs_until_a_backend_fills_them():
    result = detector.DetectionResult(annotated=None, status='No cells detected',
                                      is_ok=False)
    assert result.packs == []
    assert result.cell_count == 0
    assert result.bad_count == 0
    assert result.debug is None


if __name__ == '__main__':
    test_the_build_ships_the_yolo_backend()
    test_an_unknown_method_is_refused_not_ignored()
    test_the_configured_method_names_the_backend()
    test_a_missing_method_key_means_yolo()
    test_the_method_is_case_and_space_insensitive()
    test_an_empty_method_means_yolo()
    test_the_yolo_backend_refuses_to_start_without_a_weight()
    test_the_yolo_backend_refuses_a_missing_model_file()
    test_the_yolo_backend_reads_its_own_settings()
    test_a_result_carries_no_packs_until_a_backend_fills_them()
    print('ALL TESTS PASSED')
