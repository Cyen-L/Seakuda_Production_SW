"""Follow one cell across frames so its verdict can be counted instead of trusted.

The detector classifies every cell from scratch on every frame, so a cell whose two
classes are close together flips between them from frame to frame. That flicker is what
makes the station look unstable: one flipped cell resets the hold timer, and the run
never completes. Counting each cell's verdicts over time turns "it flickers" into a
number - how many frames said +, how many said -, and how often it changed its mind.

Matching is deliberately simple: a cell belongs to the previous frame's track nearest to
it, within a radius derived from the spacing of the cells themselves. The pack does not
move (the jig holds it), so nearest-neighbour is enough - no Kalman filter, no IoU.

Pure logic with no Qt and no camera, so it can be tested on its own
(test_cell_tracker.py).
"""
import statistics


class CellTracker:
    """Cumulative +/− votes and flip count per cell position."""

    def __init__(self, match_factor=0.6, forget_frames=30):
        self._match_factor = match_factor
        self._forget_frames = forget_frames
        self._tracks = {}
        self._next_id = 0
        self._frame = 0

    def reset(self):
        """Drop every track and rewind the frame counter."""
        self._tracks.clear()
        self._frame = 0

    @property
    def frame(self):
        """Number of frames fed to update() since the last reset."""
        return self._frame

    def _spacing(self, cells):
        """Median distance from a cell to its nearest neighbour - the tracker's scale."""
        if len(cells) < 2:
            return 40.0
        gaps = []
        for i, a in enumerate(cells):
            nearest = min(
                ((a['x'] - b['x']) ** 2 + (a['y'] - b['y']) ** 2) ** 0.5
                for j, b in enumerate(cells) if j != i)
            gaps.append(nearest)
        median = statistics.median(gaps)
        return median if median > 1 else 40.0

    def update(self, cells):
        """Feed one frame's cells; returns the current tracks sorted top-to-bottom.

        cells: [{'x', 'y', 'cls', 'conf', ...}] as the detector reports them.
        """
        self._frame += 1
        radius = self._spacing(cells) * self._match_factor

        free = list(self._tracks.values())
        assigned = {}
        for cell in cells:
            best = None
            best_dist = radius
            for track in free:
                dist = ((cell['x'] - track['x']) ** 2 + (cell['y'] - track['y']) ** 2) ** 0.5
                if dist <= best_dist:
                    best, best_dist = track, dist
            if best is None:
                continue
            free.remove(best)
            assigned[id(cell)] = best

        for cell in cells:
            track = assigned.get(id(cell))
            if track is None:
                track = {'id': self._next_id, 'x': cell['x'], 'y': cell['y'],
                         'cls': cell.get('cls'), 'conf': cell.get('conf'),
                         'plus': 0, 'minus': 0, 'flips': 0, 'frames': 0,
                         'first_frame': self._frame, 'seen_frame': self._frame}
                self._next_id += 1
                self._tracks[track['id']] = track
            else:
                cls = cell.get('cls')
                if cls and track['cls'] and cls != track['cls']:
                    track['flips'] += 1
                track['cls'] = cls or track['cls']
            track['x'], track['y'] = cell['x'], cell['y']
            track['conf'] = cell.get('conf')
            track['frames'] += 1
            track['seen_frame'] = self._frame
            track['plus' if cell.get('cls') == 'Positive' else 'minus'] += 1

        for track_id in list(self._tracks):
            if self._frame - self._tracks[track_id]['seen_frame'] > self._forget_frames:
                del self._tracks[track_id]

        return sorted(self._tracks.values(), key=lambda t: (round(t['y'] / 10), t['x']))

    @staticmethod
    def share(track):
        """(positive share, negative share) of the frames this track was seen in."""
        total = track['plus'] + track['minus']
        if not total:
            return 0.0, 0.0
        return track['plus'] / total, track['minus'] / total
