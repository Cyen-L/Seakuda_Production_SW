"""Tests for the cell tracker behind the PC debug panel.

Run with:  python test_cell_tracker.py

The tracker is what turns "this cell flickers" into numbers: per cell, how many frames
said Positive, how many said Negative, and how often it changed its mind.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from cell_tracker import CellTracker  # noqa: E402


def _cells(*classes, x0=100, y=200, step=40):
    """Build detection dicts in one horizontal row, one cell per class name."""
    return [{'x': x0 + i * step, 'y': y, 'cls': cls, 'conf': 0.9}
            for i, cls in enumerate(classes)]


def test_a_stable_frame_keeps_one_track_per_cell():
    tracker = CellTracker()
    for _ in range(5):
        tracks = tracker.update(_cells('Positive', 'Negative', 'Positive'))
    assert len(tracks) == 3
    assert [t['flips'] for t in tracks] == [0, 0, 0]
    assert [t['plus'] for t in tracks] == [5, 0, 5]
    assert [t['minus'] for t in tracks] == [0, 5, 0]


def test_a_flickering_cell_counts_its_flips():
    tracker = CellTracker()
    for frame in range(10):
        cls = 'Positive' if frame % 2 == 0 else 'Negative'
        tracker.update(_cells(cls, 'Negative'))
    flip_flipper = [t for t in tracker.update(_cells('Positive', 'Negative')) if t['flips']]
    assert len(flip_flipper) == 1, "only the alternating cell should have flipped"
    assert flip_flipper[0]['flips'] == 10
    assert flip_flipper[0]['plus'] == 6 and flip_flipper[0]['minus'] == 5


def test_a_cell_drifting_a_little_keeps_its_track():
    tracker = CellTracker()
    cells = _cells('Positive', 'Negative')
    first = tracker.update(cells)
    for offset in (2, 4, 6):          # a few pixels of box jitter
        shifted = [dict(cell, x=cell['x'] + offset) for cell in cells]
        tracks = tracker.update(shifted)
    assert len(tracks) == 2, f"drift created new tracks: {len(tracks)}"
    assert [t['id'] for t in sorted(tracks, key=lambda t: t['x'])] == \
           [t['id'] for t in sorted(first, key=lambda t: t['x'])]
    assert all(t['frames'] == 4 for t in tracks)


def test_a_new_cell_gets_a_new_track():
    tracker = CellTracker()
    tracker.update(_cells('Positive', 'Negative'))
    tracks = tracker.update(_cells('Positive', 'Negative', 'Positive'))
    assert len(tracks) == 3


def test_a_missing_cell_is_forgotten_after_a_while():
    tracker = CellTracker(forget_frames=2)
    tracker.update(_cells('Positive', 'Negative'))
    for _ in range(3):
        tracker.update(_cells('Negative'))       # the first cell is gone
    assert len(tracker.update(_cells('Negative'))) == 1


def test_share_reads_the_votes():
    tracker = CellTracker()
    for frame in range(8):
        tracker.update(_cells('Positive' if frame < 6 else 'Negative'))
    track = tracker.update(_cells('Positive'))[0]
    share, other = CellTracker.share(track)
    assert round(share, 3) == round(7 / 9, 3) and round(other, 3) == round(2 / 9, 3)


if __name__ == '__main__':
    test_a_stable_frame_keeps_one_track_per_cell()
    test_a_flickering_cell_counts_its_flips()
    test_a_cell_drifting_a_little_keeps_its_track()
    test_a_new_cell_gets_a_new_track()
    test_a_missing_cell_is_forgotten_after_a_while()
    test_share_reads_the_votes()
    print('ALL TESTS PASSED')
